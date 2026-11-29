"""
Unit & Boundary Value Analysis (BVA) Test Suite for Nawwar External News Feed & Corporate Buyout Screening (Issue #41 / HOM-428 / HOM-429)

Test Coverage:
- BVA 1: External News Integration (Yahoo Finance RSS - Tier 2) with confidence tagging (HIGH/MEDIUM)
- BVA 2: External News Integration (Finnhub API - Tier 4 optional)
- BVA 3: External API failure, timeout, and XML parse resilience (fails safely to LOW_HEURISTIC_ONLY)
- BVA 4: Fallback sentiment capping at neutral 50.0 (prevents false bullish momentum pass on zero news)
- BVA 5: Corporate buyout keyword recognition (go private, buyout, cash tender, acquisition agreement, etc.)
- BVA 6: Corporate buyout price ceiling boundary value analysis ($P < P_{ceiling}$, $P = P_{ceiling}$, $P > P_{ceiling}$, $P = P_{offer}$)
- BVA 7: Corporate buyout with substantial upside remaining ($P \ll P_{ceiling}$)
- BVA 8: Ambiguous buyout keyword without explicit offer price (downgraded to NEUTRAL)
- BVA 9: FastAPI endpoints /api/v1/agents/deliberations & /api/v1/agents/activity exposing news source, confidence, and buyout status
- BVA 10: Full simulation cycle dry-run on US.DSGR candidate verifying hard block rejection
"""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.config import BridgeConfig
from bridge.src.agent_pipeline import AgentPipeline, normalize_sentiment
from bridge.src.routes.agents import router
from bridge.src.security import authenticate_request
from fastapi import FastAPI
from fastapi.testclient import TestClient


class TestNawwarNewsAndBuyoutBVA(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.shared_dir = Path(self.temp_dir.name)
        BridgeConfig.SHARED_DATA_DIR = self.shared_dir
        BridgeConfig.AGENT_ACTIVITY_DB = self.shared_dir / "agent_activity.sqlite"
        BridgeConfig.BUYOUT_PRICE_CEILING_MARGIN_PCT = 0.02

        # Create dummy screener_config.sqlite with pause_buying = 0
        cfg_db = self.shared_dir / "screener_config.sqlite"
        with sqlite3.connect(str(cfg_db)) as c:
            c.execute("CREATE TABLE screener_config (id INTEGER PRIMARY KEY, pause_buying INTEGER, updated_at TEXT, updated_by TEXT)")
            c.execute("INSERT INTO screener_config (id, pause_buying, updated_at, updated_by) VALUES (1, 0, '2026-11-29T00:00:00Z', 'setup')")
            c.commit()

        self.pipeline = AgentPipeline()

        # Set up FastAPI TestClient with authenticated override
        self.app = FastAPI()
        self.app.include_router(router)
        self.app.dependency_overrides[authenticate_request] = lambda: "test-analyst"
        self.client = TestClient(self.app)

    def tearDown(self):
        self.temp_dir.cleanup()

    # =========================================================================
    # 1. BVA: External News Integration (Yahoo Finance RSS - Tier 2)
    # =========================================================================
    def test_bva_yahoo_finance_rss_integration_and_confidence(self):
        """When Moomoo news is unavailable, pipeline fetches Yahoo Finance RSS and assigns confidence."""
        mock_rss_xml = """<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0">
          <channel>
            <title>Yahoo Finance RSS</title>
            <item>
              <title>Company Reports Record Profit and Strong Revenue Expansion</title>
              <link>https://finance.yahoo.com/news/article-1.html</link>
              <pubDate>Fri, 28 Nov 2026 14:00:00 GMT</pubDate>
            </item>
            <item>
              <title>Analysts Upgrade Stock Following Growth Beats</title>
              <link>https://finance.yahoo.com/news/article-2.html</link>
              <pubDate>Fri, 28 Nov 2026 12:00:00 GMT</pubDate>
            </item>
            <item>
              <title>Firm Expands Global Market Reach in Tech Surge</title>
              <link>https://finance.yahoo.com/news/article-3.html</link>
              <pubDate>Fri, 28 Nov 2026 10:00:00 GMT</pubDate>
            </item>
          </channel>
        </rss>""".encode("utf-8")

        mock_resp = MagicMock()
        mock_resp.read.return_value = mock_rss_xml
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = None

        with patch("urllib.request.urlopen", return_value=mock_resp):
            candidate = {"symbol": "US.TECH", "price": 100.0, "change_pct": 2.0}
            res = self.pipeline.evaluate_nawwar_sentiment(candidate)

            self.assertEqual(res["news_count"], 3)
            self.assertEqual(res["news_confidence"], "HIGH")
            self.assertEqual(res["news_source"], "YAHOO_RSS")
            self.assertTrue(res["passed"])
            self.assertGreaterEqual(res["s_sent_raw"], 60.0)
            self.assertEqual(res["sentiment_label"], "BULLISH")

    # =========================================================================
    # 2. BVA: External News Integration (Finnhub API - Tier 4)
    # =========================================================================
    def test_bva_finnhub_api_integration(self):
        """When FINNHUB_API_KEY is configured, Finnhub company news is queried."""
        BridgeConfig.FINNHUB_API_KEY = "test_finnhub_key"

        mock_finnhub_json = json.dumps([
            {"headline": "Finnhub Article 1: Surge in Sales", "url": "https://finnhub.io/1", "datetime": 1700000000},
            {"headline": "Finnhub Article 2: Upgrade Confirmed", "url": "https://finnhub.io/2", "datetime": 1700000100}
        ]).encode("utf-8")

        mock_resp = MagicMock()
        mock_resp.read.return_value = mock_finnhub_json
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = None

        try:
            with patch("urllib.request.urlopen", return_value=mock_resp):
                candidate = {"symbol": "US.FINN", "price": 50.0, "change_pct": 1.5}
                res = self.pipeline.evaluate_nawwar_sentiment(candidate)
                self.assertGreater(res["news_count"], 0)
        finally:
            BridgeConfig.FINNHUB_API_KEY = ""

    # =========================================================================
    # 3. BVA: External API Failure & Resilience (Safe Failover)
    # =========================================================================
    def test_bva_external_network_failure_resilience(self):
        """When external news API times out or throws URLError, pipeline fails safely to LOW_HEURISTIC_ONLY."""
        import urllib.error

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Network unreachable")):
            candidate = {"symbol": "US.FAIL", "price": 50.0, "change_pct": 3.0}
            res = self.pipeline.evaluate_nawwar_sentiment(candidate)

            self.assertEqual(res["news_count"], 0)
            self.assertEqual(res["news_confidence"], "LOW_HEURISTIC_ONLY")
            self.assertEqual(res["news_source"], "HEURISTIC_FALLBACK")
            self.assertEqual(res["s_sent_raw"], 50.0)  # Capped at neutral 50.0
            self.assertFalse(res["passed"])  # Fails 60.0 gate safely

    # =========================================================================
    # 4. BVA: Fallback Sentiment Capping at Neutral 50.0
    # =========================================================================
    def test_bva_fallback_sentiment_capped_at_neutral_50(self):
        """Zero news items strictly caps sentiment at neutral 50.0, preventing false momentum pass."""
        # Scenario A: High positive momentum (+15% change) with 0 news
        cand_high_momentum = {"symbol": "US.PUMP", "change_pct": 15.0, "news_items": []}
        res_a = self.pipeline.evaluate_nawwar_sentiment(cand_high_momentum)
        self.assertEqual(res_a["s_sent_raw"], 50.0)
        self.assertEqual(res_a["s_sent_norm"], 75.0)  # (50 + 100) / 2 = 75.0 (< 80.0 threshold)
        self.assertFalse(res_a["passed"])
        self.assertEqual(res_a["news_confidence"], "LOW_HEURISTIC_ONLY")

        # Scenario B: Flat momentum (0% change) with 0 news
        cand_flat = {"symbol": "US.FLAT", "change_pct": 0.0, "news_items": []}
        res_b = self.pipeline.evaluate_nawwar_sentiment(cand_flat)
        self.assertEqual(res_b["s_sent_raw"], 50.0)
        self.assertFalse(res_b["passed"])

        # Scenario C: Negative momentum (-5% change) with 0 news
        cand_neg = {"symbol": "US.DUMP", "change_pct": -5.0, "news_items": []}
        res_c = self.pipeline.evaluate_nawwar_sentiment(cand_neg)
        self.assertEqual(res_c["s_sent_raw"], 42.5)  # 50.0 + (-5.0 * 1.5) = 42.5
        self.assertFalse(res_c["passed"])

    # =========================================================================
    # 5. BVA: Corporate Buyout Keyword Detection
    # =========================================================================
    def test_bva_buyout_keywords_detection(self):
        """Screens diverse M&A and corporate buyout keyword phrases."""
        keywords_to_test = [
            ("Consortium announces go private transaction for ticker", "go private"),
            ("Board approves definitive agreement to be acquired for $40", "to be acquired for"),
            ("Major firm launches cash tender offer for all outstanding shares", "cash tender"),
            ("Company enters into merger agreement with strategic partner", "merger agreement"),
            ("Shareholders approve buyout offer of $22 per share", "buyout"),
            ("Acquisition agreement signed with private equity consortium", "acquisition agreement"),
            ("Management proposes all-cash transaction to take private", "all-cash transaction"),
        ]

        for text, kw in keywords_to_test:
            news = [{"title": text, "url": "https://example.com/news"}]
            buyout_res = self.pipeline._screen_corporate_buyout("US.TEST", news, current_price=10.0)
            self.assertTrue(buyout_res["buyout_detected"], f"Failed to detect keyword: {kw} in '{text}'")
            self.assertIn(kw, buyout_res["keywords_found"])

    # =========================================================================
    # 6. BVA: Corporate Buyout Price Ceiling Boundary Analysis
    # =========================================================================
    def test_bva_buyout_price_ceiling_boundaries(self):
        """
        Offer price P_offer = $35.00, Margin = 2.0% -> Ceiling P_ceiling = $34.30.
        Boundary tests:
        - $34.29 (< 34.30): NOT hard blocked (upside remaining)
        - $34.30 (= 34.30): HARD BLOCKED (ceiling reached)
        - $34.85 (> 34.30): HARD BLOCKED (e.g. US.DSGR real scenario)
        - $35.00 (= offer): HARD BLOCKED
        - $35.10 (> offer): HARD BLOCKED
        """
        headline = "SunOpta to be acquired for $35.00 per share in cash agreement"
        news = [{"title": headline, "url": "https://example.com/dsgr"}]

        # 1. P = 34.29 (< ceiling 34.30)
        res_below = self.pipeline._screen_corporate_buyout("US.DSGR", news, current_price=34.29)
        self.assertTrue(res_below["buyout_detected"])
        self.assertFalse(res_below["buyout_hard_block"])
        self.assertEqual(res_below["offer_price"], 35.0)
        self.assertEqual(res_below["ceiling_price"], 34.30)
        self.assertIn("below ceiling", res_below["reason"])

        # 2. P = 34.30 (exact boundary = ceiling)
        res_exact = self.pipeline._screen_corporate_buyout("US.DSGR", news, current_price=34.30)
        self.assertTrue(res_exact["buyout_detected"])
        self.assertTrue(res_exact["buyout_hard_block"])
        self.assertIn("HARD BLOCK", res_exact["reason"])

        # 3. P = 34.85 (inside margin zone / real DSGR case)
        res_dsgr = self.pipeline._screen_corporate_buyout("US.DSGR", news, current_price=34.85)
        self.assertTrue(res_dsgr["buyout_hard_block"])
        self.assertIn("HARD BLOCK", res_dsgr["reason"])

        # 4. P = 35.00 (at offer price)
        res_offer = self.pipeline._screen_corporate_buyout("US.DSGR", news, current_price=35.00)
        self.assertTrue(res_offer["buyout_hard_block"])

        # 5. P = 35.50 (above offer price)
        res_above = self.pipeline._screen_corporate_buyout("US.DSGR", news, current_price=35.50)
        self.assertTrue(res_above["buyout_hard_block"])

    # =========================================================================
    # 7. BVA: Corporate Buyout with Substantial Upside Remaining
    # =========================================================================
    def test_bva_buyout_with_substantial_upside(self):
        """When cash buyout offer is far above current price (substantial spread), hard block is not triggered."""
        headline = "Target to be acquired for $50.00 per share in all-cash transaction"
        news = [{"title": headline, "url": "https://example.com/mna"}]
        # Current price $30.00 vs $50.00 offer (ceiling $49.00)
        cand = {"symbol": "US.TGT", "price": 30.0, "change_pct": 5.0, "news_items": news}
        res = self.pipeline.evaluate_nawwar_sentiment(cand)

        self.assertTrue(res["buyout_detected"])
        self.assertFalse(res["buyout_hard_block"])
        self.assertEqual(res["buyout_offer_price"], 50.0)
        self.assertTrue(res["passed"])
        self.assertEqual(res["sentiment_label"], "BULLISH")

    # =========================================================================
    # 8. BVA: Ambiguous Buyout Keyword without Parsed Offer Price
    # =========================================================================
    def test_bva_ambiguous_buyout_downgrades_to_neutral(self):
        """Buyout keyword without parsed cash offer price downgrades sentiment to NEUTRAL."""
        headline = "Company evaluates strategic buyout alternatives and potential restructuring"
        news = [{"title": headline, "url": "https://example.com/news"}]
        cand = {"symbol": "US.SPEC", "price": 15.0, "change_pct": 4.0, "news_items": news}
        res = self.pipeline.evaluate_nawwar_sentiment(cand)

        self.assertTrue(res["buyout_detected"])
        self.assertFalse(res["buyout_hard_block"])
        self.assertIsNone(res["buyout_offer_price"])
        self.assertLessEqual(res["s_sent_raw"], 45.0)  # Downgraded
        self.assertFalse(res["passed"])  # Fails 60.0 gate
        self.assertEqual(res["sentiment_label"], "NEUTRAL")

    # =========================================================================
    # 9. BVA: FastAPI Deliberations & Activity Endpoints
    # =========================================================================
    def test_bva_api_deliberations_and_activity_exposure(self):
        """Verifies /api/v1/agents/deliberations and /activity endpoints expose news confidence and buyout details."""
        # Run a simulated cycle with a candidate that has news and buyout
        cand = {
            "symbol": "US.DSGR",
            "price": 34.85,
            "lane": "MOMENTUM",
            "lane_score": 85.0,
            "change_pct": 3.0,
            "news_items": [{
                "title": "Consortium Agrees to Acquire SunOpta (DSGR) for $35.00 Per Share in Cash",
                "url": "https://finance.yahoo.com/news/dsgr-buyout.html"
            }]
        }
        cycle_res = self.pipeline.run_simulation_cycle(candidates=[cand], force_simulation=True, mock_market_window=True)
        self.assertEqual(cycle_res["status"], "COMPLETED_NO_ORDERS")

        # 1. Query /api/v1/agents/deliberations
        delib_resp = self.client.get("/api/v1/agents/deliberations?symbol=US.DSGR")
        self.assertEqual(delib_resp.status_code, 200)
        delib_data = delib_resp.json()
        self.assertEqual(delib_data["status"], "OK")
        self.assertGreaterEqual(delib_data["count"], 1)

        d = delib_data["deliberations"][0]
        self.assertEqual(d["symbol"], "US.DSGR")
        self.assertEqual(d["final_decision"], "REJECTED_NAWWAR_BUYOUT_HARD_BLOCK")
        self.assertTrue(d["nawwar"]["buyout_detected"])
        self.assertTrue(d["nawwar"]["buyout_hard_block"])
        self.assertEqual(d["nawwar"]["buyout_offer_price"], 35.0)
        self.assertIn("news_confidence", d["nawwar"])

        # 2. Query /api/v1/agents/activity
        act_resp = self.client.get("/api/v1/agents/activity")
        self.assertEqual(act_resp.status_code, 200)
        act_data = act_resp.json()
        self.assertIn("deliberations", act_data)
        self.assertTrue(any(delib["symbol"] == "US.DSGR" for delib in act_data["deliberations"]))

    # =========================================================================
    # 10. BVA: Real Candidate US.DSGR Dry-Run Validation
    # =========================================================================
    def test_bva_candidate_us_dsgr_dry_run_rejection(self):
        """End-to-end simulation cycle with US.DSGR candidate must be hard-rejected by Nawwar buyout gate."""
        dsgr_candidate = {
            "symbol": "US.DSGR",
            "price": 34.85,
            "lane": "MOMENTUM",
            "lane_score": 90.0,
            "rs_spy": 1.45,
            "change_pct": 2.8,
            "setup_metrics": {"dist_to_52w_high_pct": 0.5},
            "news_items": [
                {
                    "title": "SunOpta Enters Definitive Agreement to Be Acquired for $35.00 Per Share in Cash",
                    "url": "https://finance.yahoo.com/news/sunopta-buyout-35.html"
                }
            ]
        }

        sim_result = self.pipeline.run_simulation_cycle(
            candidates=[dsgr_candidate],
            force_simulation=True,
            mock_market_window=True
        )

        delibs = sim_result["deliberations"]
        self.assertEqual(len(delibs), 1)
        dsgr_delib = delibs[0]

        # Verify Tariq passed on technicals
        self.assertTrue(dsgr_delib["tariq"]["passed"])
        # Verify Nawwar HARD BLOCKED on buyout cash ceiling
        self.assertFalse(dsgr_delib["nawwar"]["passed"])
        self.assertTrue(dsgr_delib["nawwar"]["buyout_hard_block"])
        self.assertEqual(dsgr_delib["nawwar"]["buyout_offer_price"], 35.0)
        self.assertEqual(dsgr_delib["stage_reached"], "L1_SENTIMENT")
        self.assertEqual(dsgr_delib["final_decision"], "REJECTED_NAWWAR_BUYOUT_HARD_BLOCK")

        # Verify ZERO orders were dispatched for US.DSGR
        self.assertEqual(len(sim_result["orders"]), 0)
        self.assertEqual(sim_result["summary"]["orders_placed"], 0)


if __name__ == "__main__":
    unittest.main()
