"""
Unit & Boundary Value Analysis (BVA) Test Suite for Moomoo US Market Status (HOM-547)
Covers SDLC Step 3:
- BVA & Branch Coverage for MoomooClient.map_us_market_state() across all US MarketState variants
- Boundary / invalid inputs: empty string, None, unknown state string, enum prefix, whitespace
- Branch coverage for MoomooClient.get_us_market_status():
  - Missing quote_ctx (OpenD offline)
  - Non-RET_OK return code or non-dict payload
  - qot_logined == '0' / False
  - Raised exception from OpenD SDK
  - 10-second TTL cache hit vs expiry and force_refresh=True
- Integration with AgentPipeline.get_recent_activity()
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.moomoo_client import MoomooClient, RET_OK
from bridge.src.agent_pipeline import AgentPipeline


class TestMoomooMarketStatusBVA(unittest.TestCase):

    def setUp(self):
        self.client = MoomooClient(host="127.0.0.1", port=11111, trd_env="SIMULATE", is_encrypt=False)
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_market_status.sqlite"

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_map_us_market_state_all_valid_variants(self):
        cases = [
            ("MORNING", "Regular", "regular", True),
            ("AFTERNOON", "Regular", "regular", True),
            ("PRE_MARKET_BEGIN", "Pre-Market", "extended", True),
            ("PRE_MARKET_END", "Pre-Market", "extended", True),
            ("AFTER_HOURS_BEGIN", "After-Hours", "extended", True),
            ("AFTER_HOURS_END", "After-Hours", "extended", True),
            ("OVERNIGHT", "Overnight", "extended", True),
            ("NIGHT", "Overnight", "extended", True),
            ("NIGHT_OPEN", "Overnight", "extended", True),
            ("WAITING_OPEN", "Waiting Open", "waiting", False),
            ("AUCTION", "Waiting Open", "waiting", False),
            ("CLOSED", "Closed", "closed", False),
            ("REST", "Closed", "closed", False),
            ("NONE", "Closed", "closed", False),
            ("NIGHT_END", "Closed", "closed", False),
        ]
        for raw, expected_label, expected_cat, expected_open in cases:
            with self.subTest(raw=raw):
                res = MoomooClient.map_us_market_state(raw)
                self.assertEqual(res["raw_state"], raw)
                self.assertEqual(res["label"], expected_label)
                self.assertEqual(res["category"], expected_cat)
                self.assertEqual(res["is_open"], expected_open)
                self.assertEqual(res["source"], "moomoo_opend")
                self.assertTrue(res["updated_at"])

    def test_map_us_market_state_boundaries_and_invalid_inputs(self):
        # None / empty / whitespace / explicit UNAVAILABLE
        for raw in (None, "", "   ", "UNAVAILABLE"):
            with self.subTest(raw=raw):
                res = MoomooClient.map_us_market_state(raw)
                self.assertEqual(res["raw_state"], "UNAVAILABLE")
                self.assertEqual(res["label"], "Unavailable")
                self.assertEqual(res["category"], "unavailable")
                self.assertFalse(res["is_open"])
                self.assertEqual(res["source"], "unavailable")

        # Lowercase, whitespace, and MarketState. prefix normalization
        res_enum = MoomooClient.map_us_market_state("  MarketState.pre_market_begin  ")
        self.assertEqual(res_enum["raw_state"], "PRE_MARKET_BEGIN")
        self.assertEqual(res_enum["label"], "Pre-Market")
        self.assertTrue(res_enum["is_open"])

        # Unknown state string
        res_unknown = MoomooClient.map_us_market_state("UNKNOWN_FUTURE_STATE")
        self.assertEqual(res_unknown["raw_state"], "UNKNOWN_FUTURE_STATE")
        self.assertEqual(res_unknown["label"], "Unavailable")
        self.assertEqual(res_unknown["category"], "unavailable")
        self.assertFalse(res_unknown["is_open"])
        self.assertEqual(res_unknown["source"], "unavailable")

    def test_get_us_market_status_missing_quote_ctx(self):
        with patch.object(self.client, "get_quote_context", return_value=None):
            res = self.client.get_us_market_status()
            self.assertEqual(res["raw_state"], "UNAVAILABLE")
            self.assertEqual(res["label"], "Unavailable")
            self.assertFalse(res["is_open"])

    def test_get_us_market_status_non_ok_or_invalid_payload(self):
        mock_ctx = MagicMock()
        mock_ctx.get_global_state.return_value = (-1, "Timeout")
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            res = self.client.get_us_market_status()
            self.assertEqual(res["raw_state"], "UNAVAILABLE")
            self.assertEqual(res["source"], "unavailable")

        mock_ctx.get_global_state.return_value = (RET_OK, "not_a_dict")
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            res = self.client.get_us_market_status()
            self.assertEqual(res["raw_state"], "UNAVAILABLE")

    def test_get_us_market_status_qot_not_logged_in(self):
        mock_ctx = MagicMock()
        for qot_val in ("0", 0, False):
            with self.subTest(qot_logined=qot_val):
                mock_ctx.get_global_state.return_value = (
                    RET_OK,
                    {"market_us": "MORNING", "qot_logined": qot_val},
                )
                with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
                    res = self.client.get_us_market_status(force_refresh=True)
                    self.assertEqual(res["raw_state"], "UNAVAILABLE")
                    self.assertFalse(res["is_open"])

    def test_get_us_market_status_exception_fallback(self):
        mock_ctx = MagicMock()
        mock_ctx.get_global_state.side_effect = RuntimeError("Socket closed")
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            res = self.client.get_us_market_status()
            self.assertEqual(res["raw_state"], "UNAVAILABLE")
            self.assertEqual(res["label"], "Unavailable")

    def test_get_us_market_status_ttl_cache_hit_expiry_and_force_refresh(self):
        mock_ctx = MagicMock()
        mock_ctx.get_global_state.side_effect = [
            (RET_OK, {"market_us": "PRE_MARKET_BEGIN", "qot_logined": "1"}),
            (RET_OK, {"market_us": "MORNING", "qot_logined": True}),
            (RET_OK, {"market_us": "AFTER_HOURS_BEGIN", "qot_logined": True}),
        ]
        clock = [100.0]
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx), \
             patch("bridge.src.moomoo_client.time.monotonic", side_effect=lambda: clock[0]):
            # First call populates cache
            first = self.client.get_us_market_status()
            self.assertEqual(first["label"], "Pre-Market")
            self.assertEqual(mock_ctx.get_global_state.call_count, 1)

            # Second call within 10s hits cache
            clock[0] = 105.0
            cached = self.client.get_us_market_status()
            self.assertEqual(cached["label"], "Pre-Market")
            self.assertEqual(mock_ctx.get_global_state.call_count, 1)

            # Third call after 10s expiry refreshes
            clock[0] = 111.0
            refreshed = self.client.get_us_market_status()
            self.assertEqual(refreshed["label"], "Regular")
            self.assertEqual(mock_ctx.get_global_state.call_count, 2)

            # Fourth call with force_refresh=True bypasses cache
            clock[0] = 112.0
            forced = self.client.get_us_market_status(force_refresh=True)
            self.assertEqual(forced["label"], "After-Hours")
            self.assertEqual(mock_ctx.get_global_state.call_count, 3)

    def test_agent_pipeline_get_recent_activity_includes_market_status(self):
        mock_moomoo = MagicMock()
        mock_moomoo.is_connected.return_value = False
        mock_moomoo.query_positions.return_value = []
        mock_moomoo.get_us_market_status.return_value = {
            "raw_state": "AFTER_HOURS_BEGIN",
            "label": "After-Hours",
            "category": "extended",
            "is_open": True,
            "source": "moomoo_opend",
            "updated_at": "2026-12-07T21:05:00+00:00",
        }
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=mock_moomoo)
        activity = pipeline.get_recent_activity(limit=5)
        self.assertEqual(activity["status"], "OK")
        self.assertIn("market_status", activity)
        self.assertEqual(activity["market_status"]["label"], "After-Hours")
        self.assertEqual(activity["market_status"]["category"], "extended")

        # Fallback when get_us_market_status raises
        mock_moomoo.get_us_market_status.side_effect = RuntimeError("OpenD down")
        activity_err = pipeline.get_recent_activity(limit=5)
        self.assertEqual(activity_err["status"], "OK")
        self.assertEqual(activity_err["market_status"]["label"], "Unavailable")
        self.assertEqual(activity_err["market_status"]["category"], "unavailable")

    def test_health_get_status_includes_market_status_and_fallback(self):
        from bridge.src.routes import health

        mock_moomoo = MagicMock()
        mock_moomoo.get_account_info.return_value = {
            "env": "SIMULATE",
            "status": "CONNECTED",
            "account_id": "123456",
            "cash_balance": 100000.0,
            "total_equity": 100000.0,
            "buying_power": 100000.0,
        }

        valid_states = [
            ("MORNING", "Regular", "regular", True),
            ("PRE_MARKET_BEGIN", "Pre-Market", "extended", True),
            ("CLOSED", "Closed", "closed", False),
            ("UNAVAILABLE", "Unavailable", "unavailable", False),
        ]
        with patch.object(health, "get_moomoo_client", return_value=mock_moomoo):
            for raw_state, label, category, is_open in valid_states:
                mock_moomoo.get_us_market_status.side_effect = None
                mock_moomoo.get_us_market_status.return_value = {
                    "raw_state": raw_state,
                    "label": label,
                    "category": category,
                    "is_open": is_open,
                    "source": "moomoo_opend",
                    "updated_at": "2026-12-07T15:00:00+00:00",
                }
                res = health.get_status(caller="test-caller")
                self.assertIn("market_status", res)
                self.assertEqual(res["market_status"]["raw_state"], raw_state)
                self.assertEqual(res["market_status"]["label"], label)
                self.assertEqual(res["market_status"]["category"], category)

            # Non-dict return value falls back safely
            mock_moomoo.get_us_market_status.return_value = "invalid-non-dict"
            res_invalid = health.get_status(caller="test-caller")
            self.assertEqual(res_invalid["market_status"]["label"], "Unavailable")
            self.assertEqual(res_invalid["market_status"]["category"], "unavailable")

            # Exception raised falls back safely
            mock_moomoo.get_us_market_status.side_effect = RuntimeError("OpenD timeout")
            res_err = health.get_status(caller="test-caller")
            self.assertEqual(res_err["market_status"]["label"], "Unavailable")
            self.assertEqual(res_err["market_status"]["category"], "unavailable")
            self.assertFalse(res_err["market_status"]["is_open"])


if __name__ == "__main__":
    unittest.main()
