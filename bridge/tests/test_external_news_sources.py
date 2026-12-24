import io
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from bridge.src.main import app
from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.security import authenticate_request


class _FakeHTTPResp:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestExternalNewsSources(unittest.TestCase):
    def setUp(self) -> None:
        AgentPipeline._SEC_TICKERS_MAP = {}
        AgentPipeline._SEC_TICKERS_FETCHED_AT = 0.0

    def test_sec_edgar_parses_recent_material_filings_and_filters_old(self) -> None:
        recent_date = (datetime.now(timezone.utc).date() - timedelta(days=2)).strftime("%Y-%m-%d")
        old_date = (datetime.now(timezone.utc).date() - timedelta(days=30)).strftime("%Y-%m-%d")
        tickers_json = json.dumps({
            "0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"}
        }).encode("utf-8")
        submissions_json = json.dumps({
            "filings": {
                "recent": {
                    "form": ["8-K", "10-Q", "4", "S-3"],
                    "filingDate": [recent_date, recent_date, recent_date, old_date],
                    "accessionNumber": ["0001045810-26-000111", "0001045810-26-000112", "0001045810-26-000113", "0001045810-26-000001"],
                    "primaryDocument": ["nvda8k.htm", "nvda10q.htm", "form4.xml", "s3.htm"],
                    "primaryDocDescription": ["Current report", "Quarterly", "Insider", "Shelf"],
                }
            }
        }).encode("utf-8")

        def fake_urlopen(req, timeout=5.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "company_tickers.json" in url:
                return _FakeHTTPResp(tickers_json)
            if "CIK0001045810.json" in url:
                return _FakeHTTPResp(submissions_json)
            raise AssertionError(f"Unexpected URL: {url}")

        pipeline = AgentPipeline.__new__(AgentPipeline)
        with patch("bridge.src.agent_pipeline.urllib.request.urlopen", side_effect=fake_urlopen):
            items, status_str, err = pipeline._fetch_sec_edgar_filings("NVDA")

        self.assertEqual(status_str, "ok")
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)
        self.assertIn("SEC 8-K: NVIDIA CORP", items[0]["title"])
        self.assertEqual(items[0]["url"], "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000111/nvda8k.htm")
        self.assertIn("SEC 4: NVIDIA CORP", items[1]["title"])

    def test_google_news_rss_valid_empty_and_malformed(self) -> None:
        pipeline = AgentPipeline.__new__(AgentPipeline)
        valid_rss = (
            b'<?xml version="1.0"?><rss><channel>'
            b"<item><title>NVIDIA launches new chip</title><link>https://example.com/nvda</link><pubDate>Sat, 19 Dec 2026 10:00:00 GMT</pubDate></item>"
            b"</channel></rss>"
        )
        with patch("bridge.src.agent_pipeline.urllib.request.urlopen", return_value=_FakeHTTPResp(valid_rss)):
            items, st, err = pipeline._fetch_google_news_rss("NVDA", "NVIDIA CORP")
        self.assertEqual(st, "ok")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "GOOGLE_NEWS_RSS")
        self.assertEqual(items[0]["url"], "https://example.com/nvda")

        empty_rss = b'<?xml version="1.0"?><rss><channel></channel></rss>'
        with patch("bridge.src.agent_pipeline.urllib.request.urlopen", return_value=_FakeHTTPResp(empty_rss)):
            items_e, st_e, _ = pipeline._fetch_google_news_rss("NVDA", None)
        self.assertEqual(st_e, "empty")
        self.assertEqual(items_e, [])

        with patch("bridge.src.agent_pipeline.urllib.request.urlopen", return_value=_FakeHTTPResp(b"<not-xml")):
            items_bad, st_bad, err_bad = pipeline._fetch_google_news_rss("NVDA", None)
        self.assertEqual(st_bad, "error")
        self.assertEqual(items_bad, [])
        self.assertTrue(err_bad)

    def test_fetch_all_news_sources_merges_dedupes_and_handles_errors(self) -> None:
        pipeline = AgentPipeline.__new__(AgentPipeline)
        pipeline.moomoo_client = MagicMock()
        pipeline.moomoo_client.is_connected.return_value = True
        pipeline.moomoo_client.get_news_for_symbol.return_value = {
            "status": "OK",
            "items": [{"title": "NVIDIA Shared Headline", "url": "https://example.com/shared", "pub_date": "2026-12-19"}],
        }

        with (
            patch.object(pipeline, "_get_sec_company_info", return_value={"cik": "0001045810", "title": "NVIDIA CORP"}),
            patch.object(pipeline, "_fetch_yahoo_rss_news", return_value=([{"title": "NVIDIA Shared Headline", "url": "https://example.com/shared", "pub_date": "2026-12-19", "source": "YAHOO_RSS"}], "ok", None)),
            patch.object(pipeline, "_fetch_sec_edgar_filings", return_value=([{"title": "SEC 8-K: NVIDIA CORP", "url": "https://www.sec.gov/Archives/edgar/data/1045810/x/y.htm", "pub_date": "2026-12-19", "source": "SEC_EDGAR"}], "ok", None)),
            patch.object(pipeline, "_fetch_google_news_rss", return_value=([], "error", "timeout")),
            patch.object(pipeline, "_fetch_finnhub_news", return_value=([], "not_configured", None)),
        ):
            res = pipeline.fetch_all_news_sources("NVDA", include_moomoo=True)

        self.assertEqual(res["symbol"], "US.NVDA")
        self.assertEqual(res["company_name"], "NVIDIA CORP")
        self.assertEqual(res["total_count"], 2)
        self.assertEqual(res["sources"]["MOOMOO_OPEND"]["status"], "ok")
        self.assertEqual(res["sources"]["GOOGLE_NEWS_RSS"]["status"], "error")
        self.assertEqual(res["sources"]["FINNHUB"]["status"], "not_configured")

    def test_market_news_search_endpoint_bva(self) -> None:
        app.dependency_overrides[authenticate_request] = lambda: "test-user"
        try:
            client = TestClient(app)
            bad = client.get("/api/v1/market/news/search?symbol=!!!")
            self.assertEqual(bad.status_code, 400)

            empty = client.get("/api/v1/market/news/search?symbol=%20")
            self.assertEqual(empty.status_code, 400)

            mock_payload = {
                "symbol": "US.IQMX",
                "ticker": "IQMX",
                "company_name": "IQM CORP",
                "total_count": 1,
                "items": [{"title": "IQMX 8-K", "url": "https://www.sec.gov/x", "pub_date": "2026-12-19", "source": "SEC_EDGAR"}],
                "sources": {"SEC_EDGAR": {"status": "ok", "count": 1, "error": None}},
            }
            fake_pipeline = MagicMock()
            fake_pipeline.fetch_all_news_sources.return_value = mock_payload
            with patch("bridge.src.routes.market.get_agent_pipeline", return_value=fake_pipeline):
                ok = client.get("/api/v1/market/news/search?symbol=iqmx")
            self.assertEqual(ok.status_code, 200)
            body = ok.json()
            self.assertEqual(body["symbol"], "US.IQMX")
            self.assertEqual(body["total_count"], 1)
        finally:
            app.dependency_overrides.pop(authenticate_request, None)

    def test_get_finnhub_api_key_sqlite_override_and_env_fallback(self) -> None:
        import sqlite3
        import tempfile
        from pathlib import Path
        from bridge.src.config import BridgeConfig

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            db_path = tmp_path / "screener_config.sqlite"
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE screener_config (id INTEGER PRIMARY KEY, finnhub_api_key TEXT)")
            conn.execute("INSERT INTO screener_config (id, finnhub_api_key) VALUES (1, 'db-finnhub-9999')")
            conn.commit()
            conn.close()

            with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmp_path), patch.object(BridgeConfig, "FINNHUB_API_KEY", "env-key-1111"):
                self.assertEqual(BridgeConfig.get_finnhub_api_key(), "db-finnhub-9999")

            conn = sqlite3.connect(str(db_path))
            conn.execute("UPDATE screener_config SET finnhub_api_key = '' WHERE id = 1")
            conn.commit()
            conn.close()

            with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmp_path), patch.object(BridgeConfig, "FINNHUB_API_KEY", "env-key-1111"):
                self.assertEqual(BridgeConfig.get_finnhub_api_key(), "env-key-1111")

            with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmp_path / "missing"), patch.object(BridgeConfig, "FINNHUB_API_KEY", ""):
                self.assertEqual(BridgeConfig.get_finnhub_api_key(), "")


if __name__ == "__main__":
    unittest.main()
