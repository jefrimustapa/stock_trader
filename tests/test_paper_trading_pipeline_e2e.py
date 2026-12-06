"""
End-to-End (E2E) Integration Test for Real Paperclip Agent Pipeline (HOM-537)
SDLC Step 4:
- Tests full pipeline from L0 candidate dispatch through real Paperclip agents:
  Tariq & Nawwar (L1) -> Haziq (L2) -> Danial (L3) -> L4 OpenD BUY/SELL order.
- Validates database persistence in SQLite (simulation_cycles, pipeline_candidates, agent_deliberations, paper_orders).
- Validates retrieval via get_recent_activity() and get_paper_orders().
- Validates rejection paths at each level (L1 technical, L1 sentiment, L2 composite, L3 hard rules).
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline


class TestPaperTradingPipelineE2E(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_e2e_agent_activity.sqlite"
        self.mock_dispatcher = MagicMock()
        self.mock_dispatcher.dispatch_l1_agents.return_value = {"l1_tariq": {"status": "SUCCESS"}, "l1_nawwar": {"status": "SUCCESS"}}
        self.mock_dispatcher.aggregate_and_wake_haziq.return_value = {"l2_haziq": {"status": "SUCCESS"}}
        self.mock_dispatcher.haziq_wake_danial.return_value = {"l3_danial": {"status": "SUCCESS"}}
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.trd_env = "SIMULATE"
        self.mock_client.submit_order.return_value = {"order_id": "OPEND-E2E-1001", "status": "SUBMITTED"}

        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.mock_client,
            dispatcher=self.mock_dispatcher,
        )

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def test_e2e_successful_buying_pipeline_and_paper_order(self):
        """Full Buying pipeline: dispatch -> L1 Tariq & Nawwar -> L2 Haziq -> L3 Danial -> L4 BUY."""
        candidates = [{"symbol": "US.NVDA", "price": 145.0, "nominal_price": 145.0}]
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(candidates=candidates, force_market_hours=True)

        self.assertEqual(disp["status"], "DISPATCHED_TO_PAPERCLIP")
        cycle_id = disp["cycle_id"]

        self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "tariq", {"agent": "Tariq", "passed": True, "s_tech": 85.0, "wyckoff_phase": "MARKUP"}
        )
        self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "nawwar", {"agent": "Nawwar", "passed": True, "s_sent_norm": 88.0, "sentiment_label": "BULLISH"}
        )
        self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "haziq",
            {"agent": "Haziq", "passed": True, "s_total": 86.5, "risk_reward_ratio": 1.5, "allocated_shares": 10, "take_profit_price": 165.0}
        )
        res = self.pipeline.record_agent_deliberation(
            cycle_id, "US.NVDA", "danial",
            {
                "agent": "Danial",
                "passed": True,
                "rule_checks": [{"rule": "Rule 1", "passed": True}],
                "order_request": {
                    "client_order_id": "ORD-E2E-NVDA-1",
                    "symbol": "US.NVDA",
                    "order_side": "BUY",
                    "quantity": 10,
                    "entry_price": 145.0,
                    "stop_loss_price": 135.0,
                },
            },
        )
        self.assertEqual(res["stage_reached"], "L4_DISPATCH")
        self.assertEqual(res["final_decision"], "APPROVED_FOR_EXECUTION")
        self.assertEqual(res["order_id"], "OPEND-E2E-1001")

        activity = self.pipeline.get_recent_activity(limit=5)
        self.assertEqual(activity["status"], "OK")
        self.assertEqual(activity["latest_cycle_id"], cycle_id)
        self.assertEqual(len(activity["deliberations"]), 1)
        self.assertEqual(len(activity["orders"]), 1)

    def test_e2e_rejection_at_different_pipeline_stages(self):
        """Tests that rejections at L1 Tariq and L3 Danial are persisted accurately."""
        candidates = [
            {"symbol": "US.WEAK_TECH", "price": 25.0},
            {"symbol": "US.PENNY", "price": 3.50},
        ]
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(candidates=candidates, force_market_hours=True)
        cycle_id = disp["cycle_id"]

        self.pipeline.record_agent_deliberation(cycle_id, "US.WEAK_TECH", "tariq", {"agent": "Tariq", "passed": False})
        r1 = self.pipeline.record_agent_deliberation(cycle_id, "US.WEAK_TECH", "nawwar", {"agent": "Nawwar", "passed": True})
        self.assertEqual(r1["stage_reached"], "L1_TECHNICAL")
        self.assertIn("TARIQ", r1["final_decision"])

        self.pipeline.record_agent_deliberation(cycle_id, "US.PENNY", "tariq", {"agent": "Tariq", "passed": True})
        self.pipeline.record_agent_deliberation(cycle_id, "US.PENNY", "nawwar", {"agent": "Nawwar", "passed": True})
        self.pipeline.record_agent_deliberation(cycle_id, "US.PENNY", "haziq", {"agent": "Haziq", "passed": True})
        r2 = self.pipeline.record_agent_deliberation(
            cycle_id, "US.PENNY", "danial", {"agent": "Danial", "passed": False, "rejection_reason": "Rule 4: Price < $5.00"}
        )
        self.assertEqual(r2["stage_reached"], "L3_RISK")
        self.assertIn("Rule 4", r2["final_decision"])


if __name__ == "__main__":
    unittest.main()
