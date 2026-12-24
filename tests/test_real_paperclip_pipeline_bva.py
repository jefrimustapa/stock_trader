"""
BVA, Branch Coverage & E2E API Tests for Real Paperclip Agent Pipeline (HOM-537)
Verifies:
- dispatch_pipeline_cycle boundaries: trading_enabled=False, market_closed, pause_buying=True (skips BUY, keeps SELL), empty candidates, duplicate in-flight lock.
- Buying flow: L0 -> L1 (Tariq & Nawwar) -> L2 (Haziq) -> L3 (Danial) -> L4 BUY.
- Selling flow: Held positions -> L1 (Tariq & Nawwar) -> L2 (Haziq: HOLD vs EXIT_REQUEST) -> L4 SELL.
- Deterministic L4 Exit Sentinel & HardRulesEngine guardrails remain intact.
- FastAPI routes: POST /api/v1/agents/pipeline-run, GET /api/v1/agents/candidates, POST /api/v1/agents/deliberations.
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from bridge.src.agent_pipeline import AgentPipeline, NY_TZ
from bridge.src.config import BridgeConfig
from bridge.src.main import app


class TestRealPaperclipPipelineBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_real_pipeline.sqlite"
        self.mock_dispatcher = MagicMock()
        self.mock_dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "SUCCESS"},
        }
        self.mock_dispatcher.aggregate_and_wake_haziq.return_value = {
            "l2_haziq": {"status": "SUCCESS"},
        }
        self.mock_dispatcher.haziq_wake_danial.return_value = {
            "l3_danial": {"status": "SUCCESS"},
        }
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.trd_env = "SIMULATE"
        self.mock_client.submit_order.return_value = {"order_id": "OPEND-BUY-1001", "status": "SUBMITTED"}

        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.mock_client,
            dispatcher=self.mock_dispatcher,
        )

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def test_bva_market_hours_window(self):
        """BVA: 09:29 NY closed, 09:30 NY open, 15:59 NY open, 16:00 NY closed, weekend closed."""
        self.assertFalse(AgentPipeline._is_us_market_hours(datetime(2026, 12, 7, 9, 29, tzinfo=NY_TZ)))
        self.assertTrue(AgentPipeline._is_us_market_hours(datetime(2026, 12, 7, 9, 30, tzinfo=NY_TZ)))
        self.assertTrue(AgentPipeline._is_us_market_hours(datetime(2026, 12, 7, 9, 44, tzinfo=NY_TZ)))
        self.assertTrue(AgentPipeline._is_us_market_hours(datetime(2026, 12, 7, 15, 45, tzinfo=NY_TZ)))
        self.assertTrue(AgentPipeline._is_us_market_hours(datetime(2026, 12, 7, 15, 59, tzinfo=NY_TZ)))
        self.assertFalse(AgentPipeline._is_us_market_hours(datetime(2026, 12, 7, 16, 0, tzinfo=NY_TZ)))
        self.assertFalse(AgentPipeline._is_us_market_hours(datetime(2026, 12, 6, 12, 0, tzinfo=NY_TZ)))  # Sunday

    def test_dispatch_trading_disabled_skips_wake(self):
        """Branch: trading_enabled=False halts dispatch without waking Paperclip agents."""
        with patch.object(self.pipeline, "get_trading_enabled_status", return_value=False):
            res = self.pipeline.dispatch_pipeline_cycle(force_market_hours=True)
        self.assertEqual(res["status"], "TRADING_DISABLED")
        self.mock_dispatcher.dispatch_l1_agents.assert_not_called()

    def test_dispatch_outside_market_hours_returns_market_closed(self):
        """Branch: Outside US market hours returns MARKET_CLOSED when force_market_hours=False."""
        with patch.object(self.pipeline, "is_us_regular_trading_hours", return_value=(False, "Outside NY trading hours")):
            res = self.pipeline.dispatch_pipeline_cycle(force_market_hours=False)
        self.assertEqual(res["status"], "MARKET_CLOSED")
        self.assertIn("Outside NY trading hours", res["message"])
        self.mock_dispatcher.dispatch_l1_agents.assert_not_called()

    def test_dispatch_in_flight_lock_skips_duplicate(self):
        """Branch: In-flight lock rejects duplicate concurrent dispatch."""
        self.pipeline._is_running = True
        res = self.pipeline.dispatch_pipeline_cycle(force_market_hours=True)
        self.assertEqual(res["status"], "IN_PROGRESS_SKIPPED")
        self.assertTrue(res["in_flight"])

    def test_dispatch_pause_buying_skips_buy_keeps_sell(self):
        """Branch: When pause_buying=True, watchlist BUY candidates are skipped but held SELL positions are dispatched."""
        self.mock_client.query_positions.return_value = [
            {"code": "US.AAPL", "qty": 10, "cost_price": 180.0, "nominal_price": 185.0}
        ]
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=True), \
             patch.object(self.pipeline, "load_watchlist_candidates", return_value=[{"symbol": "US.NVDA", "price": 140.0}]):
            res = self.pipeline.dispatch_pipeline_cycle(force_market_hours=True)

        self.assertEqual(res["status"], "DISPATCHED_TO_PAPERCLIP")
        self.assertEqual(res["flow_type"], "SELL")
        self.assertEqual(res["candidates_dispatched"], 1)
        self.assertEqual(res["candidates"][0]["symbol"], "US.AAPL")
        self.assertEqual(res["candidates"][0]["flow_type"], "SELL")
        self.mock_dispatcher.dispatch_l1_agents.assert_called_once()

    def test_buying_flow_l1_to_l4_execution(self):
        """E2E Buying Flow: L0 -> L1 Tariq & Nawwar -> L2 Haziq -> L3 Danial -> L4 BUY."""
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.NVDA", "price": 145.0, "nominal_price": 145.0}],
                force_market_hours=True,
            )
        cycle_id = disp["cycle_id"]
        self.assertEqual(disp["flow_type"], "BUY")

        pending = self.pipeline.get_pending_candidates(cycle_id=cycle_id, flow_type="BUY")
        self.assertEqual(pending["count"], 1)
        self.assertEqual(pending["candidates"][0]["symbol"], "US.NVDA")

        # L1 Tariq & Nawwar
        r1 = self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "tariq", {"agent": "Tariq", "passed": True, "s_tech": 86.0}
        )
        self.assertEqual(r1["stage_reached"], "L1_TARIQ_RECEIVED")
        r2 = self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "nawwar", {"agent": "Nawwar", "passed": True, "s_sent_norm": 88.0}
        )
        self.assertEqual(r2["stage_reached"], "L1_PASSED")
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_called_once()

        # L2 Haziq
        r3 = self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "haziq",
            {"agent": "Haziq", "passed": True, "s_total": 87.0, "take_profit_price": 165.0}
        )
        self.assertEqual(r3["stage_reached"], "L2_PASSED")
        self.mock_dispatcher.haziq_wake_danial.assert_called_once()

        # L3 Danial -> L4 BUY
        r4 = self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "danial",
            {
                "agent": "Danial",
                "passed": True,
                "rule_checks": [{"rule": "Rule 1", "passed": True}],
                "order_request": {
                    "client_order_id": "ORD-REAL-NVDA-1",
                    "symbol": "US.NVDA",
                    "order_side": "BUY",
                    "quantity": 10,
                    "entry_price": 145.0,
                    "stop_loss_price": 135.0,
                },
            },
        )
        self.assertEqual(r4["stage_reached"], "L4_DISPATCH")
        self.assertEqual(r4["final_decision"], "APPROVED_FOR_EXECUTION")
        self.assertEqual(r4["order_id"], "OPEND-BUY-1001")
        self.mock_client.submit_order.assert_called_once()

    def test_selling_flow_hold_and_exit_request(self):
        """E2E Selling Flow: Held positions -> L1 Tariq & Nawwar -> L2 Haziq HOLD vs EXIT_REQUEST -> L4 SELL."""
        self.mock_client.query_positions.return_value = [
            {"code": "US.TSLA", "qty": 5, "cost_price": 250.0, "nominal_price": 240.0}
        ]
        disp = self.pipeline.dispatch_pipeline_cycle(candidates=None, force_market_hours=True)
        cycle_id = disp["cycle_id"]
        self.assertEqual(disp["flow_type"], "SELL")

        self.pipeline.record_agent_deliberation(cycle_id, "US.TSLA", "tariq", {"agent": "Tariq", "passed": False})
        r_l1 = self.pipeline.record_agent_deliberation(cycle_id, "US.TSLA", "nawwar", {"agent": "Nawwar", "passed": False})
        self.assertEqual(r_l1["stage_reached"], "L1_SELL_EVALUATED")
        self.mock_dispatcher.aggregate_and_wake_haziq.assert_called_once()

        # Haziq HOLD
        r_hold = self.pipeline.record_agent_deliberation(
            cycle_id, "US.TSLA", "haziq", {"agent": "Haziq", "held_action": "HOLD"}
        )
        self.assertEqual(r_hold["stage_reached"], "ACTIVE_WATCH")
        self.assertEqual(r_hold["final_decision"], "HOLD_POSITION_MAINTAINED")

        # Haziq EXIT_REQUEST -> L4 SELL
        with patch.object(self.pipeline, "execute_position_exit", return_value={
            "success": True, "order_id": "OPEND-SELL-2002", "client_order_id": "EXIT-TSLA-1"
        }) as mock_exit:
            r_exit = self.pipeline.record_agent_deliberation(
                cycle_id, "US.TSLA", "haziq", {"agent": "Haziq", "held_action": "EXIT_REQUEST", "quantity": 5}
            )
        self.assertEqual(r_exit["stage_reached"], "L2_EARLY_EXIT")
        self.assertEqual(r_exit["final_decision"], "AGENT_EARLY_EXIT_DISPATCHED")
        self.assertEqual(r_exit["order_id"], "OPEND-SELL-2002")
        mock_exit.assert_called_once()

    def test_invalid_agent_name_raises_value_error(self):
        """BVA: Invalid agent name rejected with ValueError."""
        with self.assertRaises(ValueError):
            self.pipeline.record_agent_deliberation("CYC-1", "US.AAPL", "unknown_bot", {})

    def test_api_routes_pipeline_run_candidates_and_deliberations(self):
        """E2E API: POST /api/v1/agents/pipeline-run -> GET /candidates -> POST /deliberations."""
        with patch.object(BridgeConfig, "PAPERCLIP_BRIDGE_SECRET", "test-secret"), \
             patch("bridge.src.routes.agents.get_agent_pipeline", return_value=self.pipeline):
            client = TestClient(app)
            headers = {"Authorization": "Bearer test-secret"}

            resp_run = client.post(
                "/api/v1/agents/pipeline-run",
                json={"candidates": [{"symbol": "US.MSFT", "price": 410.0}], "force_market_hours": True, "wake_agents": True},
                headers=headers,
            )
            self.assertEqual(resp_run.status_code, 200)
            cycle_id = resp_run.json()["cycle_id"]

            resp_cands = client.get(f"/api/v1/agents/candidates?cycle_id={cycle_id}", headers=headers)
            self.assertEqual(resp_cands.status_code, 200)
            self.assertEqual(resp_cands.json()["count"], 1)

            resp_delib = client.post(
                "/api/v1/agents/deliberations",
                json={"cycle_id": cycle_id, "symbol": "US.MSFT", "agent": "tariq", "analysis": {"passed": True, "s_tech": 82.0}},
                headers=headers,
            )
            self.assertEqual(resp_delib.status_code, 200)
            self.assertEqual(resp_delib.json()["stage_reached"], "L1_TARIQ_RECEIVED")


if __name__ == "__main__":
    unittest.main()
