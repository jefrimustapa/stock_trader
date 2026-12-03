"""
BVA & Regression Test Suite for Dynamic Portfolio Buying Ceiling,
Strict Pause Gate, and L4 Pre-Dispatch Verification (HOM-439 / Issue #44).
"""

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline

NY_TZ = ZoneInfo("America/New_York")


class TestDynamicBuyingCeilingAndPauseBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hom439.sqlite"
        self.mock_moomoo = MagicMock()
        self.mock_moomoo.trd_env = "SIMULATE"
        self.mock_moomoo.is_connected.return_value = True
        self.mock_moomoo.get_connection_status.return_value = "CONNECTED"
        self.mock_moomoo.get_account_equity.return_value = 500.0
        self.mock_moomoo.query_positions.return_value = []
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_moomoo)
        self.pipeline.get_pause_buying_status = MagicMock(return_value=False)
        self.pipeline.get_max_buying_power_limit = MagicMock(return_value=500.0)

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def _sample_candidate(self, symbol="US.AAPL", price=25.0):
        return {
            "symbol": symbol,
            "price": price,
            "adv_20": 10_000_000.0,
            "lane": "BREAKOUT",
            "lane_score": 88.0,
            "rs_spy": 1.25,
            "setup_metrics": {"dist_to_52w_high_pct": 2.0, "atr_14_pct": 2.5},
            "trading_mode": "DAY",
        }

    # =========================================================================
    # 1. BVA: Dynamic Portfolio-Aware Buying Ceiling Calculation
    # =========================================================================
    def test_bva_dynamic_buying_limit_boundaries(self):
        """BVA: $0, partial ($300), saturated ($500), over-saturated ($550) against $500 ceiling."""
        # 0 / 500 -> 500.0
        res_zero = self.pipeline.calculate_dynamic_buying_limit(active_positions=[], max_buying_power=500.0)
        self.assertEqual(res_zero["current_portfolio_value"], 0.0)
        self.assertEqual(res_zero["new_stock_buying_limit"], 500.0)

        # 300 / 500 -> 200.0
        res_partial = self.pipeline.calculate_dynamic_buying_limit(
            active_positions=[{"code": "US.MSFT", "qty": 10, "market_price": 30.0}],
            max_buying_power=500.0,
        )
        self.assertEqual(res_partial["current_portfolio_value"], 300.0)
        self.assertEqual(res_partial["new_stock_buying_limit"], 200.0)

        # 500 / 500 -> 0.0
        res_sat = self.pipeline.calculate_dynamic_buying_limit(
            active_positions=[{"code": "US.MSFT", "qty": 10, "market_price": 50.0}],
            max_buying_power=500.0,
        )
        self.assertEqual(res_sat["current_portfolio_value"], 500.0)
        self.assertEqual(res_sat["new_stock_buying_limit"], 0.0)

        # 550 / 500 -> 0.0 (clamped)
        res_over = self.pipeline.calculate_dynamic_buying_limit(
            active_positions=[{"code": "US.MSFT", "qty": 11, "market_price": 50.0}],
            max_buying_power=500.0,
        )
        self.assertEqual(res_over["current_portfolio_value"], 550.0)
        self.assertEqual(res_over["new_stock_buying_limit"], 0.0)

        # Fallback to cost_price when market_price is missing or 0
        res_fallback = self.pipeline.calculate_dynamic_buying_limit(
            active_positions=[{"code": "US.NVDA", "qty": 4, "market_price": 0.0, "cost_price": 75.0}],
            max_buying_power=500.0,
        )
        self.assertEqual(res_fallback["current_portfolio_value"], 300.0)
        self.assertEqual(res_fallback["new_stock_buying_limit"], 200.0)

    # =========================================================================
    # 2. Haziq L2 Sizing Bounded by Dynamic Buying Limit
    # =========================================================================
    def test_haziq_l2_sizing_respects_dynamic_buying_limit(self):
        """Haziq L2 must cap allocated_shares by new_stock_buying_limit / price and fail when 0."""
        cand = self._sample_candidate(price=50.0)
        tariq_ok = {"s_tech": 85.0, "passed": True, "atr_14": 1.25}
        nawwar_ok = {"s_sent_norm": 90.0, "passed": True, "s_sent_raw": 80.0}

        # Partial limit $120 at $50/share -> max 2 shares (even if 20% of $5000 = $1000 would allow 20)
        res_partial = self.pipeline.evaluate_haziq_synthesis(
            candidate=cand,
            tariq_res=tariq_ok,
            nawwar_res=nawwar_ok,
            account_equity=5000.0,
            trading_mode="DAY",
            new_stock_buying_limit=120.0,
        )
        self.assertLessEqual(res_partial["allocated_shares"], 2)
        self.assertLessEqual(res_partial["position_value"], 120.0)
        self.assertTrue(res_partial["passed"])

        # Saturated limit $0 -> 0 shares and passed == False
        res_zero = self.pipeline.evaluate_haziq_synthesis(
            candidate=cand,
            tariq_res=tariq_ok,
            nawwar_res=nawwar_ok,
            account_equity=5000.0,
            trading_mode="DAY",
            new_stock_buying_limit=0.0,
        )
        self.assertEqual(res_zero["allocated_shares"], 0)
        self.assertFalse(res_zero["passed"])

    # =========================================================================
    # 3. Danial L3 Hard Reject on Ceiling Breach & Pause Mode
    # =========================================================================
    def test_danial_l3_hard_reject_ceiling_and_pause(self):
        """Danial L3 must reject orders exceeding new_stock_buying_limit and reject when pause_buying is active."""
        cand = self._sample_candidate(price=25.0)
        haziq_res = {
            "entry_price": 25.0,
            "stop_loss_price": 24.0,
            "allocated_shares": 10,  # $250 order value
            "risk_per_trade_pct": 1.0,
        }
        now_ny = datetime(2026, 12, 1, 10, 30, 0, tzinfo=NY_TZ)

        # Ceiling breach: order $250 > remaining limit $200
        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=self.mock_moomoo):
            res_breach = self.pipeline.evaluate_danial_compliance(
                candidate=cand,
                haziq_res=haziq_res,
                account_equity=5000.0,
                now_ny=now_ny,
                mock_market_window=True,
                force_simulation=True,
                trading_mode="DAY",
                new_stock_buying_limit=200.0,
            )
        self.assertFalse(res_breach["passed"])
        self.assertIn("Portfolio Ceiling Violation", res_breach["rejection_reason"])

        # Pause mode active -> exact rejection reason
        self.pipeline.get_pause_buying_status = MagicMock(return_value=True)
        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=self.mock_moomoo):
            res_paused = self.pipeline.evaluate_danial_compliance(
                candidate=cand,
                haziq_res=haziq_res,
                account_equity=5000.0,
                now_ny=now_ny,
                mock_market_window=True,
                force_simulation=True,
                trading_mode="DAY",
                new_stock_buying_limit=500.0,
            )
        self.assertFalse(res_paused["passed"])
        self.assertEqual(res_paused["rejection_reason"], "REJECT: New buys paused by user (Watch Mode Only)")

    # =========================================================================
    # 4. L4 Dispatcher Pre-Dispatch Pause Abort
    # =========================================================================
    def test_l4_dispatcher_aborts_if_pause_buying_active_at_dispatch(self):
        """L4 fail-safe must abort client.submit_order if pause_buying turns True before dispatch."""
        cand = self._sample_candidate(symbol="US.NVDA", price=25.0)
        # False during cycle start & Danial L3, then True right at L4 pre-dispatch check
        self.pipeline.get_pause_buying_status = MagicMock(side_effect=[False, False, True])

        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=self.mock_moomoo):
            with patch.object(self.pipeline, "evaluate_tariq_technical", return_value={"s_tech": 90.0, "passed": True, "atr_14": 1.0}):
                with patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"s_sent_norm": 90.0, "passed": True, "s_sent_raw": 80.0}):
                    cycle_res = self.pipeline.run_simulation_cycle(
                        candidates=[cand],
                        force_simulation=True,
                        mock_market_window=True,
                        trading_mode="DAY",
                        wake_agents=False,
                    )

        self.mock_moomoo.submit_order.assert_not_called()
        self.assertEqual(cycle_res["summary"]["orders_placed"], 0)
        self.assertEqual(len(cycle_res["orders"]), 0)
        self.assertEqual(cycle_res["deliberations"][0]["stage_reached"], "L4_PAUSE_ABORT")
        self.assertEqual(cycle_res["deliberations"][0]["final_decision"], "ABORTED_L4_PAUSE_BUYING_ACTIVE")

    # =========================================================================
    # 5. End-to-End Cycle Saturated Portfolio Blocks All New Buys
    # =========================================================================
    def test_e2e_saturated_portfolio_blocks_new_buys(self):
        """When held portfolio is $500/$500, run_simulation_cycle must block new buy orders."""
        self.mock_moomoo.query_positions.return_value = [
            {"code": "US.MSFT", "qty": 10, "market_price": 50.0, "cost_price": 48.0}
        ]
        cand = self._sample_candidate(symbol="US.AAPL", price=25.0)

        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=self.mock_moomoo):
            with patch.object(self.pipeline, "evaluate_tariq_technical", return_value={"s_tech": 90.0, "passed": True, "atr_14": 1.0}):
                with patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"s_sent_norm": 90.0, "passed": True, "s_sent_raw": 80.0}):
                    cycle_res = self.pipeline.run_simulation_cycle(
                        candidates=[cand],
                        force_simulation=True,
                        mock_market_window=True,
                        trading_mode="DAY",
                        wake_agents=False,
                    )

        self.mock_moomoo.submit_order.assert_not_called()
        self.assertEqual(cycle_res["summary"]["orders_placed"], 0)
        self.assertEqual(len(cycle_res["orders"]), 0)


if __name__ == "__main__":
    unittest.main()
