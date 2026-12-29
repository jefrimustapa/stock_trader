"""Regression, BVA, and E2E tests for DAY max RSI_14 guardrail and Nawwar news entity filter."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from unittest.mock import MagicMock, patch

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig


class TestDayMaxRsiConfig(unittest.TestCase):
    def test_default_and_scoring_rules(self) -> None:
        with patch.object(BridgeConfig, "DAY_MAX_RSI_14", 75.0):
            self.assertEqual(BridgeConfig.get_day_max_rsi_14(), 75.0)
            self.assertEqual(BridgeConfig.get_mode_scoring_rules("DAY")["day_max_rsi_14"], 75.0)
            self.assertIsNone(BridgeConfig.get_mode_scoring_rules("SWING")["day_max_rsi_14"])

    def test_dynamic_override_and_invalid_fallbacks(self) -> None:
        with patch.object(BridgeConfig, "DAY_MAX_RSI_14", 70.0):
            self.assertEqual(BridgeConfig.get_day_max_rsi_14(), 70.0)
            self.assertEqual(BridgeConfig.get_mode_scoring_rules("DAY")["day_max_rsi_14"], 70.0)

        for bad in (50.0, 49.9, 100.1, 0.0, -5.0, float("nan"), float("inf"), float("-inf"), True, False, "bad", None):
            with patch.object(BridgeConfig, "DAY_MAX_RSI_14", bad):
                self.assertEqual(BridgeConfig.get_day_max_rsi_14(), 70.0, msg=f"bad={bad!r}")

        with patch.object(BridgeConfig, "DAY_MAX_RSI_14", 100.0):
            self.assertEqual(BridgeConfig.get_day_max_rsi_14(), 100.0)


class TestOverboughtRsiGuardrail(unittest.TestCase):
    def _make_pipeline(self) -> AgentPipeline:
        pipeline = AgentPipeline.__new__(AgentPipeline)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        pipeline.db_path = Path(tmpdir.name) / "test.sqlite"
        pipeline._init_db()
        pipeline.moomoo_client = MagicMock()
        pipeline.moomoo_client.is_connected.return_value = True
        pipeline.moomoo_client.get_connection_status.return_value = "CONNECTED"
        pipeline.moomoo_client.submit_order.return_value = {
            "status": "SUBMITTED",
            "order_id": "TEST-ORDER-1",
            "env": "SIMULATE",
            "message": "ok",
        }
        pipeline._buy_submit_lock = None
        pipeline._fetch_live_broker_state = MagicMock(return_value=([], []))
        pipeline.get_max_buying_power_limit = MagicMock(return_value=1000.0)
        pipeline.hard_rules_engine = MagicMock()
        pipeline.hard_rules_engine.validate_order.return_value = (True, [])
        return pipeline

    def _base_candidate(self, **overrides) -> dict:
        cand = {
            "symbol": "US.MAAS",
            "price": 25.24,
            "volume_ratio_20": 2.56,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "earnings_today": False,
        }
        cand.update(overrides)
        return cand

    def _run_submit(
        self,
        *,
        mode: str = "DAY",
        indicators: dict | None = None,
        candidate_overrides: dict | None = None,
    ) -> dict:
        pipeline = self._make_pipeline()
        now_iso = datetime.now(timezone.utc).isoformat()
        cand = self._base_candidate(**(candidate_overrides or {}))
        tariq = {"indicators": indicators} if indicators is not None else {}
        order_req = {
            "client_order_id": "ORD-TEST-MAAS",
            "symbol": "US.MAAS",
            "order_side": "BUY",
            "quantity": 10,
            "entry_price": 25.24,
            "stop_loss_price": 24.24,
        }
        return pipeline._submit_approved_buy_order(
            cycle_id="CYC-TEST",
            symbol="US.MAAS",
            order_req_data=order_req,
            take_profit_price=27.24,
            candidate=cand,
            mode=mode,
            tariq_analysis=tariq,
            nawwar_analysis={"earnings_today": False},
            candidate_created_at=now_iso,
        )

    def test_regression_us_maas_day_rsi_79_15_rejected(self) -> None:
        res = self._run_submit(mode="DAY", indicators={"rsi_14": 79.15, "volume_ratio_20": 2.56})
        self.assertFalse(res.get("success", True))
        self.assertEqual(res.get("status"), "REJECTED")
        self.assertIn("OVERBOUGHT_RSI", str(res.get("message") or ""))

    def test_bva_rsi_boundaries_and_fallback(self) -> None:
        # 70.01 rejected (default DAY_MAX_RSI_14=70.0)
        res_hi = self._run_submit(mode="DAY", indicators={"rsi_14": 70.01, "volume_ratio_20": 1.2})
        self.assertIn("OVERBOUGHT_RSI", str(res_hi.get("message") or ""))

        # 70.00 and 69.99 and 0.0 NOT rejected by OVERBOUGHT_RSI
        for ok_rsi in (70.0, 69.99, 0.0):
            res_ok = self._run_submit(mode="DAY", indicators={"rsi_14": ok_rsi, "volume_ratio_20": 1.2})
            self.assertNotIn("OVERBOUGHT_RSI", str(res_ok.get("message") or ""))

        # Non-finite rejected
        for nf in (float("nan"), float("inf"), float("-inf")):
            res_nf = self._run_submit(mode="DAY", indicators={"rsi_14": nf, "volume_ratio_20": 1.2})
            self.assertIn("OVERBOUGHT_RSI", str(res_nf.get("message") or ""))

        # Fallback from missing rsi_14=None or blank string to rsi=79.15 rejected
        for missing_primary in (None, "   "):
            res_fb = self._run_submit(mode="DAY", indicators={"rsi_14": missing_primary, "rsi": 79.15, "volume_ratio_20": 1.2})
            self.assertIn("OVERBOUGHT_RSI", str(res_fb.get("message") or ""), msg=f"missing_primary={missing_primary!r}")

        # Malformed non-missing primary RSI fails closed even if a stale lower-precedence value exists
        for bad_primary in ("N/A", "79.15%", True, False):
            res_stale = self._run_submit(
                mode="DAY",
                indicators={"rsi_14": bad_primary, "rsi": 55.0, "volume_ratio_20": 1.2},
            )
            self.assertIn("OVERBOUGHT_RSI", str(res_stale.get("message") or ""), msg=f"bad_primary={bad_primary!r}")

        # Negative RSI rejected
        res_neg = self._run_submit(mode="DAY", indicators={"rsi_14": -5.0, "volume_ratio_20": 1.2})
        self.assertIn("OVERBOUGHT_RSI", str(res_neg.get("message") or ""))

        # Fallback to candidate["rsi_14"] when indicators empty
        res_cand = self._run_submit(
            mode="DAY",
            indicators={},
            candidate_overrides={"rsi_14": 79.15},
        )
        self.assertIn("OVERBOUGHT_RSI", str(res_cand.get("message") or ""))

        # None/missing across all RSI fields fails closed for DAY BUY
        res_missing = self._run_submit(
            mode="DAY",
            indicators={"rsi_14": None, "volume_ratio_20": 1.2},
        )
        self.assertFalse(res_missing.get("success", True))
        self.assertEqual(res_missing.get("status"), "REJECTED")
        self.assertIn("OVERBOUGHT_RSI: missing rsi_14", str(res_missing.get("message") or ""))

        # Malformed-only non-missing RSI values fail closed
        for bad_only in (True, False, "N/A", "79.15%"):
            res_bad_only = self._run_submit(
                mode="DAY",
                indicators={"rsi_14": bad_only, "volume_ratio_20": 1.2},
            )
            self.assertIn("OVERBOUGHT_RSI", str(res_bad_only.get("message") or ""), msg=f"bad_only={bad_only!r}")

        # Dynamic override DAY_MAX_RSI_14=70.0
        with patch.object(BridgeConfig, "DAY_MAX_RSI_14", 70.0):
            res_ov = self._run_submit(mode="DAY", indicators={"rsi_14": 70.5, "volume_ratio_20": 1.2})
            self.assertIn("OVERBOUGHT_RSI", str(res_ov.get("message") or ""))

        # SWING mode ignores DAY OVERBOUGHT_RSI cap
        res_sw = self._run_submit(mode="SWING", indicators={"rsi_14": 85.0, "volume_ratio_20": 1.2})
        self.assertNotIn("OVERBOUGHT_RSI", str(res_sw.get("message") or ""))


class TestNewsEntityFilter(unittest.TestCase):
    def test_regression_maas_group_collision_filtered(self) -> None:
        items = [
            {"title": "Maas Group Committee Says Founder's Offer Undervalues Company", "source": "YAHOO_RSS"},
            {"title": "MAAS GROUP OFFER REACHES $900M", "source": "FINNHUB"},
            {"title": "Maase Inc. beats quarterly revenue expectations", "source": "YAHOO_RSS"},
            {"title": "$MAAS surges on strong volume", "source": "GOOGLE_NEWS_RSS"},
            {"title": "Analysts upgrade (NASDAQ: MAAS) target", "source": "FINNHUB"},
            {"title": "SEC 6-K: Foreign Issuer Filing", "source": "SEC_EDGAR"},
        ]
        kept, filtered_out_count, applied = AgentPipeline._filter_news_by_entity(items, "MAAS", "Maase Inc.")
        self.assertTrue(applied)
        self.assertEqual(filtered_out_count, 2)
        titles = [it["title"] for it in kept]
        self.assertNotIn("Maas Group Committee Says Founder's Offer Undervalues Company", titles)
        self.assertNotIn("MAAS GROUP OFFER REACHES $900M", titles)
        self.assertEqual(len(kept), 4)

    def test_bva_missing_company_title_and_empty_ticker(self) -> None:
        items = [{"title": "Unrelated market note", "source": "YAHOO_RSS"}]
        kept, filtered_out, applied = AgentPipeline._filter_news_by_entity(items, "MAAS", None)
        self.assertFalse(applied)
        self.assertEqual(filtered_out, 0)
        self.assertEqual(len(kept), 1)

        kept_e, filtered_e, applied_e = AgentPipeline._filter_news_by_entity(
            [{"title": "General market news", "source": "YAHOO_RSS"}],
            "US.",
            "Maase Inc.",
        )
        self.assertTrue(applied_e)
        self.assertEqual(filtered_e, 1)
        self.assertEqual(kept_e, [])

        # Short-name US equity (HP Inc.) retains legitimate headline mentioning HP
        kept_hp, filtered_hp, applied_hp = AgentPipeline._filter_news_by_entity(
            [
                {"title": "HP announces new enterprise laptop lineup", "source": "YAHOO_RSS"},
                {"title": "Unrelated macro market wrap", "source": "YAHOO_RSS"},
            ],
            "HPQ",
            "HP Inc.",
        )
        self.assertTrue(applied_hp)
        self.assertEqual(filtered_hp, 1)
        self.assertEqual(len(kept_hp), 1)
        self.assertIn("HP", kept_hp[0]["title"])

        # Generic corporate descriptor ("Energy") must not allow unrelated headline
        kept_gen, filtered_gen, applied_gen = AgentPipeline._filter_news_by_entity(
            [
                {"title": "Global energy prices jump today", "source": "YAHOO_RSS"},
                {"title": "QuantumX Energy reports strong Q4", "source": "YAHOO_RSS"},
            ],
            "QXE",
            "QuantumX Energy Holdings Inc.",
        )
        self.assertTrue(applied_gen)
        self.assertEqual(filtered_gen, 1)
        self.assertEqual(len(kept_gen), 1)
        self.assertIn("QuantumX", kept_gen[0]["title"])

        # Common 2-letter function words ("on", "at", "us") and accented names ("Estée")
        # plus punctuation/phrase retention for AT&T, On Holding, and U.S. Bancorp
        kept_on, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "Markets rally on Fed news", "source": "YAHOO_RSS"},
                {"title": "On Holding reports record Q4 sales", "source": "YAHOO_RSS"},
            ],
            "ONON",
            "On Holding AG",
        )
        self.assertEqual([x["title"] for x in kept_on], ["On Holding reports record Q4 sales"])
        kept_at, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "Buyout offer at $26.00 per share", "source": "YAHOO_RSS"},
                {"title": "AT&T raises dividend and beats Q4 estimates", "source": "YAHOO_RSS"},
            ],
            "T",
            "AT&T Inc.",
        )
        self.assertEqual([x["title"] for x in kept_at], ["AT&T raises dividend and beats Q4 estimates"])
        kept_usb, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "Regional bancorp lowers outlook", "source": "YAHOO_RSS"},
                {"title": "DE court issues ruling on trade", "source": "YAHOO_RSS"},
                {"title": "U.S. Bancorp beats Q4 earnings", "source": "YAHOO_RSS"},
            ],
            "USB",
            "U.S. BANCORP \\DE\\",
        )
        self.assertEqual([x["title"] for x in kept_usb], ["U.S. Bancorp beats Q4 earnings"])
        kept_nd, filtered_nd, _ = AgentPipeline._filter_news_by_entity(
            ["bad-non-dict", {"title": "Maase Inc. beats", "source": "YAHOO_RSS"}],
            "MAAS",
            "Maase Inc.",
        )
        self.assertEqual(len(kept_nd), 1)
        self.assertEqual(filtered_nd, 1)
        kept_el, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "Data release at 10:00 EST today", "source": "YAHOO_RSS"},
                {"title": "Estée Lauder lifts full-year guidance", "source": "YAHOO_RSS"},
                {"title": "Estee Lauder opens flagship store", "source": "YAHOO_RSS"},
            ],
            "EL",
            "Estée Lauder Companies Inc.",
        )
        self.assertEqual(
            [x["title"] for x in kept_el],
            ["Estée Lauder lifts full-year guidance", "Estee Lauder opens flagship store"],
        )

        # SEC qualifiers ((DE), - Class A) and $T-Mobile hyphen collision
        kept_qual, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "On Holding reports record Q4 sales", "source": "YAHOO_RSS"},
                {"title": "Markets rally on Fed news", "source": "YAHOO_RSS"},
            ],
            "ONON",
            "On Holding AG - Class A",
        )
        self.assertEqual([x["title"] for x in kept_qual], ["On Holding reports record Q4 sales"])
        kept_tmob, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "$T-Mobile expands 5G network", "source": "YAHOO_RSS"},
                {"title": "Class (T) shares mentioned", "source": "YAHOO_RSS"},
                {"title": "AT&T raises dividend", "source": "YAHOO_RSS"},
            ],
            "T",
            "AT&T Inc. (DE)",
        )
        self.assertEqual([x["title"] for x in kept_tmob], ["AT&T raises dividend"])

        # Multi-word generic brands keep headline without trailing GROUP/HOLDINGS suffix
        kept_aal, _, _ = AgentPipeline._filter_news_by_entity(
            [
                {"title": "American Airlines Q4 profit surges", "source": "YAHOO_RSS"},
                {"title": "Airlines face winter weather delays", "source": "YAHOO_RSS"},
            ],
            "AAL",
            "AMERICAN AIRLINES GROUP INC.",
        )
        self.assertEqual([x["title"] for x in kept_aal], ["American Airlines Q4 profit surges"])

        kept_ual, _, _ = AgentPipeline._filter_news_by_entity(
            [{"title": "United Airlines expands transatlantic routes", "source": "YAHOO_RSS"}],
            "UAL",
            "UNITED AIRLINES HOLDINGS, INC.",
        )
        self.assertEqual([x["title"] for x in kept_ual], ["United Airlines expands transatlantic routes"])

        # En-dash without spaces before Class A must not corrupt company token
        kept_dash, _, _ = AgentPipeline._filter_news_by_entity(
            [{"title": "AcmeCorp reports beat", "source": "YAHOO_RSS"}],
            "ACME",
            "AcmeCorp\u2013Class A",
        )
        self.assertEqual([x["title"] for x in kept_dash], ["AcmeCorp reports beat"])

        # Non-list news_items without company_name must not crash evaluate_nawwar_sentiment
        pipeline = AgentPipeline.__new__(AgentPipeline)
        pipeline.moomoo_client = None
        pipeline._earnings_cache = {}
        res_bad = pipeline.evaluate_nawwar_sentiment(
            {"symbol": "US.MAAS", "price": 25.24, "news_items": "not-a-list"},
            trading_mode="DAY",
        )
        self.assertEqual(res_bad["news_count"], 0)
        self.assertTrue(res_bad["zero_news_fallback"])
        self.assertFalse(res_bad["passed"])

        # COF, AIG, stacked Class A Common Stock, and non-dict payload without company_name
        kept_cof, _, _ = AgentPipeline._filter_news_by_entity(
            [{"title": "Capital One beats Q4 earnings", "source": "YAHOO_RSS"}],
            "COF",
            "Capital One Financial Corp",
        )
        self.assertEqual([x["title"] for x in kept_cof], ["Capital One beats Q4 earnings"])

        kept_aig, _, _ = AgentPipeline._filter_news_by_entity(
            [{"title": "AIG posts strong Q4 underwriting profit", "source": "YAHOO_RSS"}],
            "AIG",
            "American International Group, Inc.",
        )
        self.assertEqual([x["title"] for x in kept_aig], ["AIG posts strong Q4 underwriting profit"])

        kept_aal_stack, _, _ = AgentPipeline._filter_news_by_entity(
            [{"title": "American Airlines Q4 profit surges", "source": "YAHOO_RSS"}],
            "AAL",
            "American Airlines Group Inc. Class A Common Stock",
        )
        self.assertEqual([x["title"] for x in kept_aal_stack], ["American Airlines Q4 profit surges"])

        res_nd_nocn = pipeline.evaluate_nawwar_sentiment(
            {"symbol": "US.MAAS", "price": 25.24, "news_items": ["bad-item"]},
            trading_mode="DAY",
        )
        self.assertEqual(res_nd_nocn["news_count"], 0)
        self.assertTrue(res_nd_nocn["zero_news_fallback"])
        self.assertFalse(res_nd_nocn["passed"])

    def test_nawwar_e2e_mixed_and_all_colliding_headlines(self) -> None:
        pipeline = AgentPipeline.__new__(AgentPipeline)
        pipeline.moomoo_client = None
        pipeline._earnings_cache = {}

        # Mixed headlines: colliding buyout headline must be dropped
        res_mixed = pipeline.evaluate_nawwar_sentiment(
            {
                "symbol": "US.MAAS",
                "company_name": "Maase Inc.",
                "price": 25.24,
                "change_pct": 4.0,
                "news_items": [
                    {"title": "Maas Group buyout offer at $26.00 per share in cash", "source": "YAHOO_RSS"},
                    {"title": "Maase Inc. reports strong growth and expansion", "source": "FINNHUB"},
                ],
            },
            trading_mode="DAY",
        )
        self.assertTrue(res_mixed["entity_filter_applied"])
        self.assertEqual(res_mixed["filtered_out_count"], 1)
        self.assertFalse(res_mixed["buyout_detected"])
        self.assertFalse(res_mixed["buyout_hard_block"])
        self.assertFalse(res_mixed["zero_news_fallback"])
        self.assertEqual(res_mixed["news_count"], 1)
        self.assertIn("Maase Inc.", res_mixed["news_headline"])

        # All-colliding headlines: zero_news_fallback=True, passed=False, stale url/source cleared
        res_all = pipeline.evaluate_nawwar_sentiment(
            {
                "symbol": "US.MAAS",
                "company_name": "Maase Inc.",
                "price": 25.24,
                "change_pct": 2.0,
                "news_source": "YAHOO_RSS",
                "news_url": "https://example.com/colliding-maas-group",
                "news_headline": "Maas Group Committee Says Founder's Offer Undervalues Company",
                "news_items": [
                    {"title": "Maas Group Committee Says Founder's Offer Undervalues Company", "source": "YAHOO_RSS"},
                ],
            },
            trading_mode="DAY",
        )
        self.assertTrue(res_all["entity_filter_applied"])
        self.assertEqual(res_all["filtered_out_count"], 1)
        self.assertEqual(res_all["news_count"], 0)
        self.assertTrue(res_all["zero_news_fallback"])
        self.assertFalse(res_all["passed"])
        self.assertEqual(res_all["news_source"], "HEURISTIC_FALLBACK")
        self.assertNotIn("colliding-maas-group", res_all["news_url"])
        self.assertNotIn("Maas Group", res_all["news_headline"])

        # Live path (news_items=None) with all headlines filtered out also clears stale news_* fields
        with patch.object(
            pipeline,
            "fetch_all_news_sources",
            return_value={
                "items": [],
                "sources": {},
                "filtered_out_count": 1,
                "entity_filter_applied": True,
            },
        ):
            res_live = pipeline.evaluate_nawwar_sentiment(
                {
                    "symbol": "US.MAAS",
                    "price": 25.24,
                    "change_pct": 1.0,
                    "news_source": "FINNHUB",
                    "news_url": "https://example.com/stale-colliding",
                    "news_headline": "Maas Group stale headline",
                },
                trading_mode="DAY",
            )
        self.assertTrue(res_live["zero_news_fallback"])
        self.assertEqual(res_live["filtered_out_count"], 1)
        self.assertEqual(res_live["news_source"], "HEURISTIC_FALLBACK")
        self.assertNotIn("stale-colliding", res_live["news_url"])
        self.assertNotIn("Maas Group", res_live["news_headline"])


class TestTariqPromptRsiParity(unittest.TestCase):
    def test_tariq_prompt_reflects_day_max_rsi_override_and_swing_omission(self) -> None:
        from bridge.src.paperclip_dispatcher import PaperclipDispatcher

        disp = PaperclipDispatcher.__new__(PaperclipDispatcher)
        disp.bridge_base_url = "http://bridge:8000"
        disp._build_execution_instructions = lambda **kwargs: kwargs.get("payload_example", "")

        with (
            patch.object(BridgeConfig, "get_trading_mode", return_value="DAY"),
            patch.object(BridgeConfig, "DAY_MAX_RSI_14", 70.0),
        ):
            spec_day = disp._build_l1_task_spec("tariq", "CYC-1", ["US.MAAS"], "BUY")
            body_day = spec_day[1] if isinstance(spec_day, tuple) else str(spec_day)
            self.assertIn("DAY max rsi_14 <= 70.0", body_day)
            self.assertIn('"rsi_14":', body_day)

        with patch.object(BridgeConfig, "get_trading_mode", return_value="SWING"):
            spec_swing = disp._build_l1_task_spec("tariq", "CYC-2", ["US.MAAS"], "BUY")
            body_swing = spec_swing[1] if isinstance(spec_swing, tuple) else str(spec_swing)
            self.assertNotIn("DAY max rsi_14", body_swing)


if __name__ == "__main__":
    unittest.main()
