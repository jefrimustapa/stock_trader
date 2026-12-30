"""Unit and BVA tests for GET /api/v1/market/company-info."""
import io
import json
import sqlite3
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from bridge.src.routes import market


class _FakeDataFrame:
    def __init__(self, row):
        self._row = row
        self.empty = row is None

    @property
    def iloc(self):
        return [self._row]


class _FakeResp:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestCompanyInfoApi(unittest.TestCase):
    def setUp(self):
        with market._COMPANY_PROFILE_CACHE_LOCK:
            market._COMPANY_PROFILE_CACHE.clear()

    def test_invalid_or_empty_symbol_raises_400(self):
        for bad in ["", "   ", "US.", "NVDA!@#", "A" * 13]:
            with self.subTest(symbol=bad):
                with self.assertRaises(HTTPException) as ctx:
                    market._validate_clean_ticker(bad)
                self.assertEqual(ctx.exception.status_code, 400)

    def test_valid_symbol_normalization(self):
        self.assertEqual(market._validate_clean_ticker("nvda"), "NVDA")
        self.assertEqual(market._validate_clean_ticker("US.aapl"), "AAPL")
        self.assertEqual(market._validate_clean_ticker("brk.b"), "BRK.B")

    def test_partial_sources_unavailable_returns_honest_nulls(self):
        fake_pipeline = MagicMock()
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE symbol_sector_cache (symbol TEXT, industry TEXT, theme TEXT, company_name TEXT, updated_at TEXT)"
        )
        fake_pipeline._get_connection.return_value = conn

        fake_client = MagicMock()
        fake_client.get_connection_status.return_value = "DISCONNECTED"

        with patch.object(market, "get_agent_pipeline", return_value=fake_pipeline), \
             patch.object(market, "get_moomoo_client", return_value=fake_client), \
             patch.object(market.BridgeConfig, "get_finnhub_api_key", return_value=""):
            res = market.build_company_info_payload("NVDA", caller="test")

        self.assertEqual(res["symbol"], "US.NVDA")
        self.assertEqual(res["ticker"], "NVDA")
        self.assertIsNone(res["profile"]["name"])
        self.assertIsNone(res["profile"]["market_cap_usd"])
        self.assertIsNone(res["snapshot"]["last_price"])
        self.assertEqual(res["sources"]["sector_cache"]["status"], "EMPTY")
        self.assertEqual(res["sources"]["finnhub"]["status"], "UNCONFIGURED")
        self.assertEqual(res["sources"]["moomoo_snapshot"]["status"], "DISCONNECTED")

    def test_idle_opend_does_not_open_quote_context(self):
        fake_pipeline = MagicMock()
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE symbol_sector_cache (symbol TEXT, industry TEXT, theme TEXT, company_name TEXT, updated_at TEXT)"
        )
        fake_pipeline._get_connection.return_value = conn

        fake_client = MagicMock()
        fake_client.get_connection_status.return_value = "IDLE"

        with patch.object(market, "get_agent_pipeline", return_value=fake_pipeline), \
             patch.object(market, "get_moomoo_client", return_value=fake_client), \
             patch.object(market.BridgeConfig, "get_finnhub_api_key", return_value=""):
            res = market.build_company_info_payload("NVDA", caller="test")

        fake_client.get_quote_context.assert_not_called()
        self.assertEqual(res["sources"]["moomoo_snapshot"]["status"], "DISCONNECTED")
        self.assertEqual(res["sources"]["moomoo_snapshot"]["opend_status"], "IDLE")

    def test_full_sources_merged_and_finnhub_cached(self):
        fake_pipeline = MagicMock()
        def _make_conn():
            c = sqlite3.connect(":memory:")
            c.row_factory = sqlite3.Row
            c.execute(
                "CREATE TABLE symbol_sector_cache (symbol TEXT, industry TEXT, theme TEXT, company_name TEXT, updated_at TEXT)"
            )
            c.execute(
                "INSERT INTO symbol_sector_cache VALUES (?, ?, ?, ?, ?)",
                ("NVDA", "Semiconductors", "ai,gpu", "NVIDIA Corp (cached)", "2026-12-30T00:00:00+00:00"),
            )
            return c

        fake_pipeline._get_connection.side_effect = _make_conn

        fake_ctx = MagicMock()
        fake_ctx.get_market_snapshot.return_value = (
            0,
            _FakeDataFrame({
                "last_price": 140.5,
                "prev_close_price": 135.0,
                "open_price": 136.0,
                "high_price": 142.0,
                "low_price": 135.5,
                "volume": 50_000_000,
                "turnover": 7_000_000_000,
                "pe_ratio": 52.3,
                "pb_ratio": 41.2,
                "dividend_ttm": 0.04,
                "lot_size": 1,
                "sec_status": "NORMAL",
                "stock_status": "NORMAL",
                "highest52weeks_price": 152.0,
                "lowest52weeks_price": 75.0,
                "total_market_val": 3_400_000_000_000,
                "name": "NVIDIA",
            }),
        )
        fake_client = MagicMock()
        fake_client.get_connection_status.return_value = "CONNECTED"
        fake_client.get_quote_context.return_value = fake_ctx

        finnhub_payload = {
            "name": "NVIDIA Corporation",
            "finnhubIndustry": "Semiconductors",
            "exchange": "NASDAQ NMS - GLOBAL MARKET",
            "country": "US",
            "currency": "USD",
            "ipo": "1999-01-22",
            "weburl": "https://www.nvidia.com/",
            "logo": "https://static.finnhub.io/logo/nvda.png",
            "marketCapitalization": 3450000.0,
            "shareOutstanding": 24500.0,
        }

        with patch.object(market, "get_agent_pipeline", return_value=fake_pipeline), \
             patch.object(market, "get_moomoo_client", return_value=fake_client), \
             patch.object(market.BridgeConfig, "get_finnhub_api_key", return_value="test-key"), \
             patch.object(market.urllib.request, "urlopen", return_value=_FakeResp(finnhub_payload)) as mock_urlopen:
            first = market.build_company_info_payload("US.NVDA", caller="test")
            second = market.build_company_info_payload("NVDA", caller="test")

        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertEqual(first["sources"]["finnhub"]["status"], "OK")
        self.assertEqual(second["sources"]["finnhub"]["status"], "CACHE_HIT")
        self.assertEqual(first["profile"]["name"], "NVIDIA Corporation")
        self.assertEqual(first["profile"]["themes"], ["ai", "gpu"])
        self.assertAlmostEqual(first["profile"]["market_cap_usd"], 3_450_000_000_000.0)
        self.assertAlmostEqual(first["snapshot"]["change_pct"], 4.07)
        self.assertEqual(first["sources"]["moomoo_snapshot"]["status"], "OK")

    def test_unsafe_urls_and_nan_values_stripped(self):
        fake_pipeline = MagicMock()
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE symbol_sector_cache (symbol TEXT, industry TEXT, theme TEXT, company_name TEXT, updated_at TEXT)"
        )
        fake_pipeline._get_connection.return_value = conn

        fake_ctx = MagicMock()
        fake_ctx.get_market_snapshot.return_value = (
            0,
            _FakeDataFrame({
                "last_price": float("nan"),
                "prev_close_price": float("inf"),
                "pe_ratio": -float("inf"),
                "sec_status": "N/A",
            }),
        )
        fake_client = MagicMock()
        fake_client.get_connection_status.return_value = "CONNECTED"
        fake_client.get_quote_context.return_value = fake_ctx

        finnhub_payload = {
            "weburl": "javascript:alert(1)",
            "logo": "data:text/html,<script>",
            "marketCapitalization": -5,
        }
        with patch.object(market, "get_agent_pipeline", return_value=fake_pipeline), \
             patch.object(market, "get_moomoo_client", return_value=fake_client), \
             patch.object(market.BridgeConfig, "get_finnhub_api_key", return_value="test-key"), \
             patch.object(market.urllib.request, "urlopen", return_value=_FakeResp(finnhub_payload)):
            res = market.build_company_info_payload("TEST", caller="test")

        self.assertIsNone(res["profile"]["weburl"])
        self.assertIsNone(res["profile"]["logo"])
        self.assertIsNone(res["profile"]["market_cap_usd"])
        self.assertIsNone(res["snapshot"]["last_price"])
        self.assertIsNone(res["snapshot"]["prev_close"])
        self.assertIsNone(res["snapshot"]["pe_ratio"])
        self.assertIsNone(res["snapshot"]["sec_status"])


if __name__ == "__main__":
    unittest.main()
