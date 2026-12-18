"""
Regression & BVA tests for the 5 L1/L2/L3 trigger edge-case bugfixes.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.paperclip_dispatcher import PaperclipDispatcher, TARIQ_AGENT_ID
from bridge.src.routes.agents import authenticate_request, router as agents_router


class TestTriggerEdgeCasesBVA(unittest.TestCase):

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

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    # =========================================================================
    # Bug #1: Batch pre-validation prevents partial commits on mid-batch error
    # =========================================================================
    def test_bug1_batch_prevalidation_prevents_partial_commit(self):
        app = FastAPI()
        app.include_router(agents_router)
        app.dependency_overrides[authenticate_request] = lambda: "test-caller"
        client = TestClient(app)

        with patch("bridge.src.routes.agents.get_agent_pipeline", return_value=self.pipeline):
            resp = client.post(
                "/api/v1/agents/deliberations/batch",
                json={
                    "cycle_id": "CYC-EDGE-1",
                    "agent": "tariq",
                    "items": [
                        {"symbol": "US.RNW", "analysis": {"passed": True, "s_tech": 85.0}},
                        {"symbol": "   ", "analysis": {"passed": True, "s_tech": 80.0}},
                    ],
                    "wake_next": True,
                },
            )
        self.assertEqual(resp.status_code, 400)
        with self.pipeline._get_connection() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM agent_deliberations WHERE cycle_id = 'CYC-EDGE-1'").fetchone()[0]
        self.assertEqual(cnt, 0)

    # =========================================================================
    # Bug #2: Both L1 SKIPPED_RUNNING keeps DISPATCHED_TO_PAPERCLIP for reconciler
    # =========================================================================
    def test_bug2_both_l1_skipped_running_keeps_cycle_active_for_reconciler(self):
        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SKIPPED_RUNNING", "remote_status": "running"},
            "l1_nawwar": {"status": "SKIPPED_RUNNING", "remote_status": "running"},
        }
        res = self.pipeline.dispatch_pipeline_cycle(
            candidates=[{"symbol": "US.RNW", "price": 15.0}],
            include_active_positions=False,
            wake_agents=True,
        )
        self.assertEqual(res["status"], "DISPATCHED_TO_PAPERCLIP")

    # =========================================================================
    # Bug #3: _build_l1_task_spec includes SELL / MIXED instructions
    # =========================================================================
    def test_bug3_l1_task_spec_includes_sell_and_mixed_instructions(self):
        disp = PaperclipDispatcher()
        _, desc_sell = disp._build_l1_task_spec("tariq", "CYC-S", "SELL", ["US.RNW"])
        self.assertIn("SELL", desc_sell)
        self.assertIn("exit", desc_sell.lower())

        _, desc_mixed = disp._build_l1_task_spec("nawwar", "CYC-M", "MIXED", ["US.RNW", "US.JAN"])
        self.assertIn("MIXED", desc_mixed)

    # =========================================================================
    # Bug #4: Danial order_request missing entry_price uses safe fallback
    # =========================================================================
    def test_bug4_danial_missing_entry_price_uses_candidate_fallback(self):
        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "SUCCESS"},
        }
        cyc = self.pipeline.dispatch_pipeline_cycle(
            candidates=[{"symbol": "US.RNW", "price": 20.0, "rvol": 2.0, "adv20": 2000000}],
            include_active_positions=False,
            wake_agents=True,
        )["cycle_id"]

        with patch.object(
            self.pipeline,
            "_submit_approved_buy_order",
            return_value={"order_id": "ORD-SAFE", "client_order_id": "CID-SAFE", "status": "SUBMITTED"},
        ) as mock_submit:
            res = self.pipeline.record_agent_deliberation(
                cyc,
                "US.RNW",
                "danial",
                {"passed": True, "order_request": {"symbol": "US.RNW", "quantity": 1, "stop_loss_price": 18.0}},
                wake_next=False,
            )
        self.assertEqual(res["status"], "OK")
        self.assertAlmostEqual(mock_submit.call_args.kwargs["take_profit_price"], 23.0)

    # =========================================================================
    # Bug #5: create_agent_task sets local paperclip_status='queued'
    # =========================================================================
    def test_bug5_create_agent_task_sets_paperclip_status_queued(self):
        disp = PaperclipDispatcher(api_key="test-key", company_id="comp-1")
        mock_resp = MagicMock()
        mock_resp.status = 201
        mock_resp.length = 42
        mock_resp.read.return_value = json.dumps({"id": "iss-1", "identifier": "HOM-999"}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        with patch("urllib.request.urlopen", return_value=mock_resp):
            out = disp.create_agent_task(TARIQ_AGENT_ID, "Title", "Desc", cycle_id="CYC-Q")
        self.assertEqual(out["status"], "SUCCESS")
        states = disp.get_agent_states(refresh_remote=False, cycle_id="CYC-Q")
        self.assertEqual(states["tariq"]["paperclip_status"], "queued")


if __name__ == "__main__":
    unittest.main()
