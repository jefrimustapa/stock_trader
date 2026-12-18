"""
Regression, BVA, and E2E tests for L1, L2, L3 trigger & handoff bugfixes.
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.paperclip_dispatcher import DANIAL_AGENT_ID, HAZIQ_AGENT_ID, PaperclipDispatcher
from bridge.src.routes.agents import authenticate_request, router as agents_router


class TestTriggerHandoffBugsBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_agent_activity.sqlite"
        self.mock_moomoo = MagicMock()
        self.mock_moomoo.is_connected.return_value = False
        self.mock_moomoo.query_positions.return_value = []
        self.mock_moomoo.get_account_equity.return_value = 100000.0

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_moomoo)
        self.pipeline.get_pause_buying_status = MagicMock(return_value=False)
        self.pipeline.get_new_stock_buying_limit = MagicMock(return_value=5000.0)
        self.pipeline.get_max_buying_power_limit = MagicMock(return_value=100000.0)

        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "SUCCESS"},
        }
        self.pipeline.dispatcher.aggregate_and_wake_haziq.return_value = {
            "l2_haziq": {"status": "SUCCESS"},
        }
        self.pipeline.dispatcher.haziq_wake_danial.return_value = {
            "l3_danial": {"status": "SUCCESS"},
        }

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def _seed_cycle_with_candidates(self, symbols):
        res = self.pipeline.dispatch_pipeline_cycle(
            candidates=[{"symbol": s, "price": 20.0, "rvol": 2.0, "adv20": 2000000} for s in symbols],
            include_active_positions=False,
            wake_agents=True,
        )
        return res["cycle_id"]

    # =========================================================================
    # Bug #1: Haziq batch POST /deliberations/batch must wake Danial for passed items
    # =========================================================================
    def test_bug1_haziq_batch_wakes_danial_even_when_last_item_rejected(self):
        cycle_id = self._seed_cycle_with_candidates(["US.RNW", "US.JAN"])
        app = FastAPI()
        app.include_router(agents_router)
        app.dependency_overrides[authenticate_request] = lambda: "test-caller"
        client = TestClient(app)

        with patch("bridge.src.routes.agents.get_agent_pipeline", return_value=self.pipeline):
            resp = client.post(
                "/api/v1/agents/deliberations/batch",
                json={
                    "cycle_id": cycle_id,
                    "agent": "haziq",
                    "items": [
                        {"symbol": "US.RNW", "analysis": {"passed": True, "s_total": 85.0}},
                        {"symbol": "US.JAN", "analysis": {"passed": False, "s_total": 40.0}},
                    ],
                    "wake_next": True,
                },
            )
        self.assertEqual(resp.status_code, 200)
        self.pipeline.dispatcher.haziq_wake_danial.assert_called_once()
        call_args = self.pipeline.dispatcher.haziq_wake_danial.call_args
        self.assertEqual(call_args[0][0]["symbol"], "US.RNW")

    # =========================================================================
    # Bug #2: L3 reconciler wakes Danial for stuck L2_PASSED candidate
    # =========================================================================
    def test_bug2_l3_reconciler_wakes_danial_when_idle(self):
        cycle_id = self._seed_cycle_with_candidates(["US.RNW", "US.JAN"])
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "tariq", {"passed": True, "s_tech": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "nawwar", {"passed": True, "s_sent_norm": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "tariq", {"passed": True, "s_tech": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "nawwar", {"passed": True, "s_sent_norm": 85}, wake_next=False)

        # Simulate US.RNW passed L2 (Danial woken), US.JAN passed L2 but skipped/deferred
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "haziq", {"passed": True, "s_total": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "haziq", {"passed": True, "s_total": 85}, wake_next=False)

        self.pipeline.dispatcher.get_agent_status.return_value = {"status": "idle"}
        self.pipeline.dispatcher.haziq_wake_danial.reset_mock()

        reconcile_res = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertIsNotNone(reconcile_res)
        self.assertTrue(reconcile_res.get("reconciled_l3_handoff"))
        self.pipeline.dispatcher.haziq_wake_danial.assert_called_once()

    # =========================================================================
    # Bug #3: simulation_cycles must NOT turn COMPLETED on 1st order if 2nd is pending
    # =========================================================================
    def test_bug3_cycle_stays_active_until_all_candidates_terminal(self):
        cycle_id = self._seed_cycle_with_candidates(["US.RNW", "US.JAN"])
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "tariq", {"passed": True, "s_tech": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "nawwar", {"passed": True, "s_sent_norm": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "tariq", {"passed": True, "s_tech": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "nawwar", {"passed": True, "s_sent_norm": 85}, wake_next=False)

        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "haziq", {"passed": True, "take_profit_price": 25.0}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "haziq", {"passed": True, "take_profit_price": 25.0}, wake_next=False)

        with patch.object(
            self.pipeline,
            "_submit_approved_buy_order",
            return_value={"order_id": "ORD-1", "client_order_id": "CID-1", "status": "SUBMITTED"},
        ):
            self.pipeline.record_agent_deliberation(
                cycle_id,
                "US.RNW",
                "danial",
                {"passed": True, "order_request": {"symbol": "US.RNW", "quantity": 1, "entry_price": 20.0, "stop_loss_price": 18.0}},
                wake_next=False,
            )

        with self.pipeline._get_connection() as conn:
            row = conn.execute("SELECT status FROM simulation_cycles WHERE cycle_id = ?", (cycle_id,)).fetchone()
        self.assertEqual(row["status"], "DISPATCHED_TO_PAPERCLIP")

        # Now US.JAN finishes -> cycle becomes COMPLETED
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "danial", {"passed": False, "rejection_reason": "TEST"}, wake_next=False)
        with self.pipeline._get_connection() as conn:
            row2 = conn.execute("SELECT status FROM simulation_cycles WHERE cycle_id = ?", (cycle_id,)).fetchone()
        self.assertEqual(row2["status"], "COMPLETED")

    # =========================================================================
    # Bug #4 & #7: L1 re-submit is idempotent (no passed_l1 double count)
    # =========================================================================
    def test_bug7_l1_resubmit_does_not_double_increment_passed_l1(self):
        cycle_id = self._seed_cycle_with_candidates(["US.RNW"])
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "tariq", {"passed": True, "s_tech": 85}, wake_next=True)
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "nawwar", {"passed": True, "s_sent_norm": 85}, wake_next=True)

        # Re-submit tariq for same symbol
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "tariq", {"passed": True, "s_tech": 86}, wake_next=True)

        with self.pipeline._get_connection() as conn:
            row = conn.execute("SELECT passed_l1 FROM simulation_cycles WHERE cycle_id = ?", (cycle_id,)).fetchone()
        self.assertEqual(row["passed_l1"], 1)

    # =========================================================================
    # Bug #8: _skip_if_remote_active is fail-safe when remote status is 'unknown'
    # =========================================================================
    def test_bug8_skip_if_remote_active_treats_unknown_as_busy(self):
        disp = PaperclipDispatcher(api_key="test-key")
        disp.get_agent_status = MagicMock(return_value={"status": "unknown", "error": "timeout"})
        res = disp._skip_if_remote_active(DANIAL_AGENT_ID, cycle_id="CYC-1", ticker="US.RNW")
        self.assertIsNotNone(res)
        self.assertEqual(res["status"], "SKIPPED_RUNNING")

    # =========================================================================
    # Bug #6: L1 reconciler only sends symbols missing that specific L1 agent
    # =========================================================================
    def test_bug6_l1_reconciler_sends_only_missing_symbols_per_agent(self):
        cycle_id = self._seed_cycle_with_candidates(["US.RNW", "US.JAN"])
        # Tariq done with US.RNW; Nawwar done with US.JAN
        self.pipeline.record_agent_deliberation(cycle_id, "US.RNW", "tariq", {"passed": True, "s_tech": 85}, wake_next=False)
        self.pipeline.record_agent_deliberation(cycle_id, "US.JAN", "nawwar", {"passed": True, "s_sent_norm": 85}, wake_next=False)

        self.pipeline.dispatcher.get_agent_status.return_value = {"status": "idle"}
        self.pipeline.dispatcher.dispatch_l1_agents.reset_mock()

        self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        calls = self.pipeline.dispatcher.dispatch_l1_agents.call_args_list
        self.assertEqual(len(calls), 2)
        sent_by_target = {
            tuple(c.kwargs["target_agents"]): [x["symbol"] for x in c.args[0]]
            for c in calls
        }
        self.assertEqual(sent_by_target[("tariq",)], ["US.JAN"])
        self.assertEqual(sent_by_target[("nawwar",)], ["US.RNW"])


if __name__ == "__main__":
    unittest.main()
