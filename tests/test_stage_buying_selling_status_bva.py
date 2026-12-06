"""
BVA & Branch Coverage Test Suite for L1-L4 Buying & Selling Stage Status (HOM-533).
Covers SDLC Step 3:
- trading_enabled=False -> all L1-L4 buying and selling statuses are DISABLED
- trading_enabled=True, pause_buying=True, held_count=0 -> buying PAUSED, selling IDLE (L3 SKIPPED)
- trading_enabled=True, pause_buying=True, held_count=2 -> buying PAUSED, selling ACTIVE (L3 SKIPPED)
- trading_enabled=True, pause_buying=False with cycle deliberations & BUY/SELL orders -> ACTIVE counts & timestamps
- get_recent_activity() integration returning trading_enabled and stage_status
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline


class TestStageBuyingSellingStatusBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_stage_status.sqlite"
        self.mock_moomoo = MagicMock()
        self.mock_moomoo.is_connected.return_value = False
        self.mock_moomoo.query_positions.return_value = []
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_moomoo)
        self.pipeline.sync_broker_orders = MagicMock()
        self.pipeline.reconcile_positions_with_orders = MagicMock()
        self.pipeline.load_watchlist_candidates = MagicMock(return_value=[])

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def test_bva_trading_disabled_all_stages_disabled(self):
        """When trading_enabled=False, every L1-L4 buying & selling status is DISABLED."""
        stage_status = self.pipeline._build_stage_status(
            trading_enabled=False,
            pause_buying=False,
            held_count=3,
            watchlist_count=5,
            latest_cycle={"created_at": "2026-12-06T10:00:00Z", "passed_l1": 2},
            deliberations=[],
            orders=[{"order_side": "BUY", "created_at": "2026-12-06T10:01:00Z"}],
        )
        for stage in ("l1", "l2", "l3", "l4"):
            self.assertEqual(stage_status[stage]["buying"]["status"], "DISABLED")
            self.assertEqual(stage_status[stage]["selling"]["status"], "DISABLED")
            self.assertEqual(stage_status[stage]["buying"]["count"], 0)
            self.assertEqual(stage_status[stage]["selling"]["count"], 0)

    def test_bva_pause_buying_zero_held_positions(self):
        """When trading_enabled=True, pause_buying=True, held_count=0 -> buying PAUSED, selling IDLE (L3 SKIPPED)."""
        stage_status = self.pipeline._build_stage_status(
            trading_enabled=True,
            pause_buying=True,
            held_count=0,
            watchlist_count=4,
            latest_cycle=None,
            deliberations=[],
            orders=[],
        )
        for stage in ("l1", "l2", "l3", "l4"):
            self.assertEqual(stage_status[stage]["buying"]["status"], "PAUSED")
        self.assertEqual(stage_status["l1"]["selling"]["status"], "IDLE")
        self.assertEqual(stage_status["l2"]["selling"]["status"], "IDLE")
        self.assertEqual(stage_status["l3"]["selling"]["status"], "SKIPPED")
        self.assertEqual(stage_status["l4"]["selling"]["status"], "IDLE")

    def test_bva_pause_buying_with_held_positions(self):
        """When trading_enabled=True, pause_buying=True, held_count=2 -> buying PAUSED, selling ACTIVE (L3 SKIPPED)."""
        stage_status = self.pipeline._build_stage_status(
            trading_enabled=True,
            pause_buying=True,
            held_count=2,
            watchlist_count=4,
            latest_cycle={"created_at": "2026-12-06T10:05:00Z"},
            deliberations=[],
            orders=[],
        )
        for stage in ("l1", "l2", "l3", "l4"):
            self.assertEqual(stage_status[stage]["buying"]["status"], "PAUSED")
        self.assertEqual(stage_status["l1"]["selling"]["status"], "ACTIVE")
        self.assertEqual(stage_status["l1"]["selling"]["count"], 2)
        self.assertEqual(stage_status["l2"]["selling"]["status"], "ACTIVE")
        self.assertEqual(stage_status["l3"]["selling"]["status"], "SKIPPED")
        self.assertEqual(stage_status["l4"]["selling"]["status"], "ACTIVE")

    def test_bva_active_buying_and_selling_with_deliberations_and_orders(self):
        """When trading_enabled=True, pause_buying=False with deliberations & BUY/SELL orders -> accurate counts & timestamps."""
        delibs = [
            {
                "timestamp": "2026-12-06T10:10:00Z",
                "stage_reached": "L4_DISPATCHED",
                "final_decision": "APPROVED",
                "tariq": {"passed": True},
                "nawwar": {"passed": True},
                "haziq": {"passed": True},
                "danial": {"passed": True},
            },
            {
                "timestamp": "2026-12-06T10:11:00Z",
                "stage_reached": "L2_EARLY_EXIT",
                "final_decision": "AGENT_EARLY_EXIT_DISPATCHED",
                "tariq": {"passed": True},
                "nawwar": {"passed": True},
                "haziq": {"passed": True, "held_action": "EXIT_REQUEST"},
                "danial": {"status": "MONITORING_ONLY", "passed": True},
            },
        ]
        orders = [
            {"order_side": "SELL", "created_at": "2026-12-06T10:12:00Z"},
            {"order_side": "BUY", "created_at": "2026-12-06T10:10:30Z"},
        ]
        stage_status = self.pipeline._build_stage_status(
            trading_enabled=True,
            pause_buying=False,
            held_count=1,
            watchlist_count=2,
            latest_cycle={"created_at": "2026-12-06T10:10:00Z"},
            deliberations=delibs,
            orders=orders,
        )
        for stage in ("l1", "l2", "l3", "l4"):
            self.assertEqual(stage_status[stage]["buying"]["status"], "ACTIVE")
            self.assertEqual(stage_status[stage]["buying"]["count"], 1)
        self.assertEqual(stage_status["l4"]["buying"]["last_activity"], "2026-12-06T10:10:30Z")

        self.assertEqual(stage_status["l1"]["selling"]["status"], "ACTIVE")
        self.assertEqual(stage_status["l1"]["selling"]["count"], 1)
        self.assertEqual(stage_status["l2"]["selling"]["status"], "ACTIVE")
        self.assertEqual(stage_status["l2"]["selling"]["count"], 1)
        self.assertEqual(stage_status["l3"]["selling"]["status"], "SKIPPED")
        self.assertEqual(stage_status["l4"]["selling"]["status"], "ACTIVE")
        self.assertEqual(stage_status["l4"]["selling"]["count"], 1)
        self.assertEqual(stage_status["l4"]["selling"]["last_activity"], "2026-12-06T10:12:00Z")

    def test_get_recent_activity_includes_stage_status_and_trading_enabled(self):
        """get_recent_activity() exposes trading_enabled and stage_status for L1-L4."""
        self.pipeline.get_trading_enabled_status = MagicMock(return_value=True)
        self.pipeline.get_pause_buying_status = MagicMock(return_value=True)
        self.mock_moomoo.is_connected.return_value = True
        self.mock_moomoo.query_positions.return_value = [{"symbol": "US.AAPL", "qty": 10}]

        res = self.pipeline.get_recent_activity(limit=5)
        self.assertEqual(res["status"], "OK")
        self.assertTrue(res["trading_enabled"])
        self.assertTrue(res["pause_buying"])
        self.assertIn("stage_status", res)
        self.assertEqual(res["stage_status"]["l1"]["buying"]["status"], "PAUSED")
        self.assertEqual(res["stage_status"]["l1"]["selling"]["status"], "ACTIVE")
        self.assertEqual(res["stage_status"]["l3"]["selling"]["status"], "SKIPPED")


if __name__ == "__main__":
    unittest.main()
