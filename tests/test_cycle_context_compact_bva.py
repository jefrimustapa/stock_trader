"""
Unit, Boundary Value Analysis (BVA), and E2E tests for compact cycle-context payloads and L3 Danial spec.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.paperclip_dispatcher import PaperclipDispatcher
from bridge.src.routes.agents import (
    _build_danial_hard_rules_guide,
    _compact_sentiment_entry,
    _compact_technical_entry,
    authenticate_request,
    router as agents_router,
)


class TestCycleContextCompactBVA(unittest.TestCase):

    def setUp(self):
        app = FastAPI()
        app.include_router(agents_router)
        app.dependency_overrides[authenticate_request] = lambda: "test-caller"
        self.client = TestClient(app)

    def _sample_kline(self, sym: str, trailing_bars: int = 0):
        candles = [
            {"time": f"2026-12-18 10:0{i}:00", "open": 10.0, "high": 10.5, "low": 9.9, "close": 10.2, "volume": 100000}
            for i in range(trailing_bars)
        ]
        return {
            "symbol": sym,
            "data_source": "REAL",
            "kline_fresh": True,
            "stale_reason": None,
            "pause_buying_active": False,
            "candles_count": 60,
            "support_levels": [9.8, 10.0],
            "resistance_levels": [10.6, 11.0],
            "atr_14": 0.42,
            "indicators": {"latest_close": 10.2, "rsi_14": 58.0, "ema_9": 10.1, "ema_20": 9.95, "vwap": 10.05},
            "caller": "test-caller",
            "timestamp": "2026-12-18T15:00:00+00:00",
            "recent_candles": candles,
        }

    def _sample_sentiment(self, sym: str, news_count: int = 4):
        long_title = "A" * 130
        return {
            "symbol": sym,
            "news_count": news_count,
            "news": [{"title": long_title, "source": "Finnhub"} for _ in range(news_count)],
            "earnings": {"has_upcoming": False, "hard_gate_pass": True},
            "hard_gate_pass": True,
            "caller": "test-caller",
            "timestamp": "2026-12-18T15:00:00+00:00",
        }

    # =========================================================================
    # 1. BVA: Compact Technical & Sentiment Helpers
    # =========================================================================
    def test_bva_compact_technical_strips_redundant_and_respects_trailing(self):
        # trailing_bars=0 -> omits recent_candles, caller, timestamp, symbol
        c0 = _compact_technical_entry(self._sample_kline("US.RNW", trailing_bars=0), summary_only=False)
        self.assertNotIn("recent_candles", c0)
        self.assertNotIn("caller", c0)
        self.assertNotIn("timestamp", c0)
        self.assertNotIn("symbol", c0)

        # trailing_bars=2 -> preserves 2 bars
        c2 = _compact_technical_entry(self._sample_kline("US.RNW", trailing_bars=2), summary_only=False)
        self.assertEqual(len(c2["recent_candles"]), 2)

        # summary_only=True (haziq) -> only sizing fields
        cs = _compact_technical_entry(self._sample_kline("US.RNW", trailing_bars=0), summary_only=True)
        self.assertEqual(set(cs.keys()), {"kline_fresh", "atr_14", "latest_close"})

    def test_bva_compact_sentiment_caps_news_at_3_and_title_at_120(self):
        # Boundary: 3 items kept as 3, 4 items capped to 3; title 130 -> 120 chars
        s3 = _compact_sentiment_entry(self._sample_sentiment("US.JAN", news_count=3))
        self.assertEqual(len(s3["news"]), 3)
        self.assertEqual(len(s3["news"][0]["title"]), 120)
        self.assertTrue(s3["news"][0]["title"].endswith("..."))
        self.assertNotIn("caller", s3)
        self.assertNotIn("timestamp", s3)

        s4 = _compact_sentiment_entry(self._sample_sentiment("US.JAN", news_count=4))
        self.assertEqual(len(s4["news"]), 3)
        self.assertEqual(s4["news_count"], 4)

    # =========================================================================
    # 2. Branch: Danial L3 Spec & Hard Rules Guide
    # =========================================================================
    def test_danial_l3_spec_includes_rule_checks_schema_and_no_repo_read(self):
        dispatcher = PaperclipDispatcher()
        _, desc = dispatcher._build_l3_task_spec(
            symbol="US.XERS",
            order_proposal={"symbol": "US.XERS", "quantity": 10, "entry_price": 5.5},
            cycle_id="CYC-TEST-L3",
        )
        self.assertIn("hard_rules_guide", desc)
        self.assertIn("do NOT search or read repository source files", desc)
        from bridge.src.config import BridgeConfig
        self.assertIn(BridgeConfig.format_rule1_name(), desc)

        guide = _build_danial_hard_rules_guide()
        self.assertEqual(len(guide["rules"]), 10)
        self.assertIn("rule_checks_item_schema", guide)

    # =========================================================================
    # 3. E2E: FastAPI TestClient cycle-context for 10 symbols across all 4 roles
    # =========================================================================
    def test_e2e_cycle_context_10_symbols_under_6kb_for_tariq(self):
        symbols = [f"US.STK{i}" for i in range(10)]
        mock_pipeline = MagicMock()
        mock_pipeline.get_pending_candidates.return_value = {
            "cycle_id": "CYC-E2E-10",
            "candidates": [{"symbol": s, "flow_type": "BUY"} for s in symbols],
        }
        mock_pipeline.get_deliberations.return_value = []

        with patch("bridge.src.routes.agents.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.build_candidate_kline_payload", side_effect=lambda symbol, num, caller, include_candles, trailing_bars: self._sample_kline(symbol, trailing_bars)), \
             patch("bridge.src.routes.market.build_candidate_sentiment_payload", side_effect=lambda symbol, caller: self._sample_sentiment(symbol, news_count=4)), \
             patch("bridge.src.routes.trade.get_positions", return_value=[]), \
             patch("bridge.src.routes.trade.get_accounts_list", return_value=[]):

            # Tariq: < 6 KB for 10 symbols
            r_tariq = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-E2E-10&agent=tariq")
            self.assertEqual(r_tariq.status_code, 200)
            self.assertLess(len(r_tariq.content), 6144)
            tariq_data = r_tariq.json()
            self.assertIn("technicals", tariq_data)
            self.assertNotIn("sentiments", tariq_data)

            # Nawwar: sentiments capped at 3 news items
            r_nawwar = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-E2E-10&agent=nawwar")
            self.assertEqual(r_nawwar.status_code, 200)
            self.assertEqual(len(r_nawwar.json()["sentiments"]["US.STK0"]["news"]), 3)

            # Haziq: compact technicals, no raw sentiments
            r_haziq = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-E2E-10&agent=haziq")
            self.assertEqual(r_haziq.status_code, 200)
            haziq_data = r_haziq.json()
            self.assertNotIn("sentiments", haziq_data)
            self.assertEqual(set(haziq_data["technicals"]["US.STK0"].keys()), {"kline_fresh", "atr_14", "latest_close"})

            # Danial: includes hard_rules_guide
            r_danial = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-E2E-10&agent=danial")
            self.assertEqual(r_danial.status_code, 200)
            self.assertIn("hard_rules_guide", r_danial.json())


if __name__ == "__main__":
    unittest.main()
