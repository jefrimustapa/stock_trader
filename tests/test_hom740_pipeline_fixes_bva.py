"""
BVA & regression tests for HOM-740 (HOM-736 RCA fixes):
1. Batch L1 -> L2 handoff barrier (BUY + SELL = MIXED).
2. SKIPPED_RUNNING reconciler/retry when Haziq is idle vs running.
3. Immediate COMPLETED transition when all candidates reach terminal states.
4. DISPATCH_FAILED transition when both L1 dispatches fail/skip or raise.
5. 09:30-16:00 NY pipeline gate vs 09:45-15:45 NY DAY new-entry hard rule.
"""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline, NY_TZ
from bridge.src.hard_rules import HardRuleViolation, HardRulesEngine, OrderRequest
from bridge.src.paperclip_dispatcher import HAZIQ_AGENT_ID, PaperclipDispatcher


class TestHom740PipelineFixesBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hom740.sqlite"
        self.mock_dispatcher = MagicMock()
        self.mock_dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "SUCCESS"},
        }
        self.mock_dispatcher.aggregate_and_wake_haziq.return_value = {
            "l2_haziq": {"status": "SUCCESS"},
        }
        self.mock_dispatcher.get_agent_status.return_value = {"status": "idle"}

        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.trd_env = "SIMULATE"

        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.mock_client,
            dispatcher=self.mock_dispatcher,
        )

    def tearDown(self):
        self.pipeline.close()
        self.tmp_dir.cleanup()

    def test_l1_to_l2_batch_barrier_mixed_buy_and_sell(self):
        """Haziq is called once with all L1-ready symbols only after every symbol completes L1."""
        self.mock_client.query_positions.return_value = [
            {"code": "US.BOW", "qty": 10, "cost_price": 20.0, "nominal_price": 21.0}
        ]
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[
                    {"symbol": "US.VTMX", "price": 15.0},
                    {"symbol": "US.LYCA", "price": 12.0},
                    {"symbol": "US.CON", "price": 18.0},
                    {"symbol": "US.BOW", "price": 21.0, "is_held": True, "held_qty": 10},
                ],
                include_active_positions=True,
                force_market_hours=True,
            )
        self.assertEqual(disp["status"], "DISPATCHED_TO_PAPERCLIP")
        cycle_id = disp["cycle_id"]

        # US.VTMX finishes L1 first -> must NOT wake Haziq yet
        self.pipeline.record_agent_deliberation(cycle_id, "US.VTMX", "tariq", {"passed": True, "s_tech": 82})
        self.pipeline.record_agent_deliberation(cycle_id, "US.VTMX", "nawwar", {"passed": True, "s_sent_norm": 80})
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_not_called()

        # US.LYCA rejected at L1 -> still waiting for US.CON and US.BOW
        self.pipeline.record_agent_deliberation(cycle_id, "US.LYCA", "tariq", {"passed": False, "s_tech": 40})
        self.pipeline.record_agent_deliberation(cycle_id, "US.LYCA", "nawwar", {"passed": True, "s_sent_norm": 70})
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_not_called()

        # US.CON passes L1 -> still waiting for US.BOW
        self.pipeline.record_agent_deliberation(cycle_id, "US.CON", "tariq", {"passed": True, "s_tech": 85})
        self.pipeline.record_agent_deliberation(cycle_id, "US.CON", "nawwar", {"passed": True, "s_sent_norm": 84})
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_not_called()

        # US.BOW (SELL) finishes L1 last -> triggers ONE batched Haziq wake with VTMX, CON, BOW (not rejected LYCA)
        self.pipeline.record_agent_deliberation(cycle_id, "US.BOW", "tariq", {"passed": False, "s_tech": 50})
        self.pipeline.record_agent_deliberation(cycle_id, "US.BOW", "nawwar", {"passed": False, "s_sent_norm": 45})
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_called_once()

        batch_arg = self.mock_dispatcher.aggregate_and_wake_haziq.call_args[0][0]
        kwargs = self.mock_dispatcher.aggregate_and_wake_haziq.call_args[1]
        self.assertEqual([item["symbol"] for item in batch_arg], ["US.VTMX", "US.CON", "US.BOW"])
        self.assertEqual(kwargs["cycle_id"], cycle_id)
        self.assertEqual(kwargs["flow_type"], "MIXED")

    def test_reconciler_retries_l2_handoff_when_haziq_idle_and_skips_when_running(self):
        """Stalled DISPATCHED_TO_PAPERCLIP cycle with L1_PASSED symbols retries L2 when Haziq is idle."""
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[
                    {"symbol": "US.AAA", "price": 50.0},
                    {"symbol": "US.BBB", "price": 60.0},
                ],
                include_active_positions=False,
                force_market_hours=True,
            )
        cycle_id = disp["cycle_id"]

        # Simulate prior L2 SKIPPED_RUNNING: both symbols finished L1_PASSED, Haziq never got task
        self.mock_dispatcher.aggregate_and_wake_haziq.return_value = {
            "l2_haziq": {"status": "SKIPPED_RUNNING"}
        }
        for sym in ("US.AAA", "US.BBB"):
            self.pipeline.record_agent_deliberation(cycle_id, sym, "tariq", {"passed": True, "s_tech": 85})
            self.pipeline.record_agent_deliberation(cycle_id, sym, "nawwar", {"passed": True, "s_sent_norm": 86})

        self.mock_dispatcher.aggregate_and_wake_haziq.reset_mock()
        self.mock_dispatcher.aggregate_and_wake_haziq.return_value = {"l2_haziq": {"status": "SUCCESS"}}

        # While Haziq is running -> reconciler must NOT re-trigger
        self.mock_dispatcher.get_agent_status.return_value = {"status": "running"}
        res_busy = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_busy["status"], "CYCLE_PENDING_SKIPPED")
        self.assertNotIn("reconciled_l2_handoff", res_busy)
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_not_called()

        # Once Haziq is idle -> reconciler MUST re-trigger L2 with both stalled symbols
        self.mock_dispatcher.get_agent_status.return_value = {"status": "idle"}
        res_idle = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_idle["status"], "CYCLE_PENDING_SKIPPED")
        self.assertTrue(res_idle["reconciled_l2_handoff"])
        self.mock_dispatcher.get_agent_status.assert_called_with(HAZIQ_AGENT_ID, cycle_id=cycle_id)
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_called_once()
        reconciled_syms = [x["symbol"] for x in self.mock_dispatcher.aggregate_and_wake_haziq.call_args[0][0]]
        self.assertEqual(reconciled_syms, ["US.AAA", "US.BBB"])

    def test_reconciler_marks_cycle_completed_when_all_candidates_terminal(self):
        """Active cycle stuck as DISPATCHED_TO_PAPERCLIP with all terminal candidates flips to COMPLETED immediately."""
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.ZZZ", "price": 100.0}],
                include_active_positions=False,
                force_market_hours=True,
            )
        cycle_id = disp["cycle_id"]

        # Simulate terminal candidate state while cycle row stayed DISPATCHED_TO_PAPERCLIP
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "UPDATE pipeline_candidates SET status = 'ACTIVE_WATCH' WHERE cycle_id = ?",
                (cycle_id,),
            )
            conn.commit()

        res = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertIsNone(res)

        with sqlite3.connect(str(self.db_path)) as conn:
            status = conn.execute(
                "SELECT status FROM simulation_cycles WHERE cycle_id = ?",
                (cycle_id,),
            ).fetchone()[0]
        self.assertEqual(status, "COMPLETED")

    def test_dispatch_failed_when_both_l1_fail_or_skip_or_raise(self):
        """Both ERROR, both SKIPPED, or exception -> DISPATCH_FAILED with error detail and no 30m lockout."""
        cases = [
            (
                {"l1_tariq": {"status": "ERROR", "reason": "HTTP 500"}, "l1_nawwar": {"status": "ERROR", "reason": "timeout"}},
                "HTTP 500",
            ),
            (
                {"l1_tariq": {"status": "SKIPPED", "reason": "No API key"}, "l1_nawwar": {"status": "SKIPPED_RUNNING", "reason": "busy"}},
                "No API key",
            ),
        ]
        for dispatch_return, expected_substr in cases:
            self.mock_dispatcher.dispatch_l1_agents.return_value = dispatch_return
            with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
                res = self.pipeline.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 140.0}],
                    include_active_positions=False,
                    force_market_hours=True,
                )
            self.assertEqual(res["status"], "DISPATCH_FAILED")
            self.assertIn(expected_substr, res["dispatch_error"])
            with sqlite3.connect(str(self.db_path)) as conn:
                row = conn.execute(
                    "SELECT status, dispatch_error FROM simulation_cycles WHERE cycle_id = ?",
                    (res["cycle_id"],),
                ).fetchone()
            self.assertEqual(row[0], "DISPATCH_FAILED")
            self.assertIn(expected_substr, row[1])

        # Exception case
        self.mock_dispatcher.dispatch_l1_agents.side_effect = RuntimeError("paperclip unreachable")
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            res_exc = self.pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.AAPL", "price": 180.0}],
                include_active_positions=False,
                force_market_hours=True,
            )
        self.assertEqual(res_exc["status"], "DISPATCH_FAILED")
        self.assertIn("paperclip unreachable", res_exc["dispatch_error"])

        # Partial success (one L1 succeeds, one errors) -> stays DISPATCHED_TO_PAPERCLIP
        self.mock_dispatcher.dispatch_l1_agents.side_effect = None
        self.mock_dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "ERROR", "reason": "timeout"},
        }
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            res_partial = self.pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.MSFT", "price": 410.0}],
                include_active_positions=False,
                force_market_hours=True,
            )
        self.assertEqual(res_partial["status"], "DISPATCHED_TO_PAPERCLIP")

    def test_market_hours_gate_vs_day_entry_hard_rule(self):
        """Pipeline allows 09:30-16:00 NY while hard_rules.py keeps 09:45-15:45 NY strictly for DAY entries."""
        t_0929 = datetime(2026, 12, 14, 9, 29, tzinfo=NY_TZ)
        t_0930 = datetime(2026, 12, 14, 9, 30, tzinfo=NY_TZ)
        t_0945 = datetime(2026, 12, 14, 9, 45, tzinfo=NY_TZ)
        t_1545 = datetime(2026, 12, 14, 15, 45, tzinfo=NY_TZ)
        t_1559 = datetime(2026, 12, 14, 15, 59, tzinfo=NY_TZ)
        t_1600 = datetime(2026, 12, 14, 16, 0, tzinfo=NY_TZ)
        t_sun = datetime(2026, 12, 13, 12, 0, tzinfo=NY_TZ)

        self.assertFalse(AgentPipeline._is_us_market_hours(t_0929))
        self.assertTrue(AgentPipeline._is_us_market_hours(t_0930))
        self.assertTrue(AgentPipeline._is_us_market_hours(t_0945))
        self.assertTrue(AgentPipeline._is_us_market_hours(t_1545))
        self.assertTrue(AgentPipeline._is_us_market_hours(t_1559))
        self.assertFalse(AgentPipeline._is_us_market_hours(t_1600))
        self.assertFalse(AgentPipeline._is_us_market_hours(t_sun))

        rules = HardRulesEngine(db_path=self.db_path)
        sell_order = OrderRequest(
            client_order_id="SELL-1",
            symbol="US.BOW",
            order_side="SELL",
            quantity=5,
            entry_price=20.0,
            stop_loss_price=19.0,
            trading_mode="DAY",
        )
        # 09:30 and 15:45 reject DAY BUY, allow SWING BUY and SELL exit
        sched = {
            "date": t_0930.date().isoformat(),
            "is_trading_day": True,
            "trade_date_type": "WHOLE",
            "regular_open": "09:30:00",
            "regular_close": "16:00:00",
            "day_eod_cutoff": "15:50:00",
            "source": "moomoo_opend",
        }
        with self.assertRaises(HardRuleViolation):
            rules.validate_rule6_trading_window(t_0930, trading_mode="DAY", session_schedule=sched)
        with self.assertRaises(HardRuleViolation):
            rules.validate_rule6_trading_window(t_1545, trading_mode="DAY", session_schedule=sched)
        rules.validate_rule6_trading_window(t_0930, trading_mode="SWING", session_schedule=sched)
        rules.validate_rule6_trading_window(t_1545, trading_mode="SWING", session_schedule=sched)
        rules.validate_rule6_trading_window(t_0930, order=sell_order, session_schedule=sched)
        rules.validate_rule6_trading_window(t_1559, order=sell_order, session_schedule=sched)

    def test_mixed_l2_task_spec_includes_buy_and_sell_instructions(self):
        """MIXED batch L2 task spec clearly instructs Haziq on both BUY and SELL schemas."""
        disp = PaperclipDispatcher(api_key="", company_id="test-co", bridge_base_url="http://localhost:8000")
        title, desc = disp._build_l2_task_spec("CYC-MIX-1", "MIXED", ["US.VTMX", "US.BOW"], [])
        self.assertIn("MIXED", title)
        self.assertIn("BUY", desc)
        self.assertIn("held_action", desc)
        self.assertIn("EXIT_REQUEST", desc)


if __name__ == "__main__":
    unittest.main()
