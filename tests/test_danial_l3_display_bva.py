"""
Regression & BVA Tests for HOM-481:
- Backend `danial_res` structured object in `is_held and not allow_scale_in` branches
  (`ACTIVE_WATCH` and `L2_EARLY_EXIT`), instead of `None` / `"null"`.
- New entry (`is_held=False`) and scale-in (`is_held=True, allow_scale_in=True`)
  continue to run full `evaluate_danial_compliance`.
"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bridge.src.agent_pipeline import AgentPipeline


class TestDanialL3DisplayBVA(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_danial_l3.sqlite"
        self.mock_moomoo = MagicMock()
        self.mock_moomoo.is_connected.return_value = True
        self.mock_moomoo.get_account_equity.return_value = 100000.0
        self.mock_moomoo.query_positions.return_value = []

        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.mock_moomoo,
            dispatcher=None,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _base_candidate(self, symbol="US.AAPL", is_held=True, allow_scale_in=False):
        return {
            "symbol": symbol,
            "price": 150.0,
            "volume": 2000000,
            "adv_20": 5000000.0,
            "change_pct": 2.5,
            "is_held": is_held,
            "is_monitoring_only": is_held and not allow_scale_in,
            "allow_scale_in": allow_scale_in,
            "held_qty": 10 if is_held else 0,
            "trading_mode": "SWING",
        }

    def test_active_watch_held_position_populates_structured_danial_res(self):
        """
        Regression (HOM-481): ACTIVE_WATCH held position (is_held=True, allow_scale_in=False)
        must produce a structured danial dict with skipped=True, passed=None,
        status='MONITORING_ONLY', rule_checks=[], and non-null SQLite danial_audit.
        """
        candidate = self._base_candidate(symbol="US.NVDA", is_held=True, allow_scale_in=False)
        with patch.object(
            self.pipeline,
            "evaluate_haziq_synthesis",
            return_value={
                "agent": "Haziq",
                "passed": True,
                "s_total": 75.0,
                "held_action": "HOLD",
                "notes": "Position healthy",
            },
        ):
            res = self.pipeline.run_simulation_cycle(
                candidates=[candidate],
                force_simulation=True,
                mock_market_window=True,
                trading_mode="SWING",
            )

        delibs = res.get("deliberations", [])
        self.assertEqual(len(delibs), 1)
        d = delibs[0]
        self.assertEqual(d["stage_reached"], "ACTIVE_WATCH")
        self.assertEqual(d["final_decision"], "HOLD_POSITION_MAINTAINED")

        danial = d.get("danial")
        self.assertIsNotNone(danial, "danial must not be None for ACTIVE_WATCH")
        self.assertIsInstance(danial, dict)
        self.assertEqual(danial.get("agent"), "Danial")
        self.assertEqual(danial.get("role"), "L3 Risk & Compliance Officer")
        self.assertEqual(danial.get("symbol"), "US.NVDA")
        self.assertIsNone(danial.get("passed"))
        self.assertTrue(danial.get("skipped"))
        self.assertEqual(danial.get("status"), "MONITORING_ONLY")
        self.assertEqual(danial.get("rule_checks"), [])
        self.assertTrue(danial.get("notes"))

        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT danial_audit FROM agent_deliberations WHERE symbol = ?",
                ("US.NVDA",),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertNotEqual(row[0], "null")
        parsed = json.loads(row[0])
        self.assertTrue(parsed.get("skipped"))
        self.assertEqual(parsed.get("status"), "MONITORING_ONLY")

    def test_l2_early_exit_held_position_populates_structured_danial_res(self):
        """
        Branch coverage: L2_EARLY_EXIT held position (is_held=True, allow_scale_in=False,
        held_action='EXIT_REQUEST') must also produce structured danial dict with skipped=True.
        """
        candidate = self._base_candidate(symbol="US.TSLA", is_held=True, allow_scale_in=False)
        with patch.object(
            self.pipeline,
            "evaluate_haziq_synthesis",
            return_value={
                "agent": "Haziq",
                "passed": False,
                "s_total": 30.0,
                "held_action": "EXIT_REQUEST",
                "notes": "Exit triggered by L2",
            },
        ), patch.object(
            self.pipeline,
            "execute_position_exit",
            return_value={
                "success": True,
                "order_id": 999,
                "client_order_id": "EXIT-999",
                "quantity": 10,
                "exit_price": 148.0,
                "order_side": "SELL",
                "status": "SUBMITTED",
            },
        ):
            res = self.pipeline.run_simulation_cycle(
                candidates=[candidate],
                force_simulation=True,
                mock_market_window=True,
                trading_mode="SWING",
            )

        delibs = res.get("deliberations", [])
        self.assertEqual(len(delibs), 1)
        d = delibs[0]
        self.assertEqual(d["stage_reached"], "L2_EARLY_EXIT")
        self.assertEqual(d["final_decision"], "AGENT_EARLY_EXIT_DISPATCHED")

        danial = d.get("danial")
        self.assertIsNotNone(danial)
        self.assertIsNone(danial.get("passed"))
        self.assertTrue(danial.get("skipped"))
        self.assertEqual(danial.get("status"), "MONITORING_ONLY")
        self.assertEqual(danial.get("rule_checks"), [])
        self.assertIn("L2_EARLY_EXIT", danial.get("notes", ""))

    def test_new_entry_runs_full_danial_compliance(self):
        """
        Branch coverage: Non-held new entry (is_held=False) continues to run
        evaluate_danial_compliance and populates rule_checks.
        """
        candidate = self._base_candidate(symbol="US.MSFT", is_held=False, allow_scale_in=False)
        res = self.pipeline.run_simulation_cycle(
            candidates=[candidate],
            force_simulation=True,
            mock_market_window=True,
            trading_mode="SWING",
        )
        delibs = res.get("deliberations", [])
        self.assertEqual(len(delibs), 1)
        danial = delibs[0].get("danial")
        self.assertIsNotNone(danial)
        self.assertFalse(danial.get("skipped", False))
        self.assertIsInstance(danial.get("passed"), bool)
        self.assertGreaterEqual(len(danial.get("rule_checks", [])), 8)

    def test_held_scale_in_runs_full_danial_compliance(self):
        """
        Branch coverage: Held position with allow_scale_in=True runs
        evaluate_danial_compliance instead of skipping.
        """
        candidate = self._base_candidate(symbol="US.AMZN", is_held=True, allow_scale_in=True)
        res = self.pipeline.run_simulation_cycle(
            candidates=[candidate],
            force_simulation=True,
            mock_market_window=True,
            trading_mode="SWING",
        )
        delibs = res.get("deliberations", [])
        self.assertEqual(len(delibs), 1)
        danial = delibs[0].get("danial")
        self.assertIsNotNone(danial)
        self.assertFalse(danial.get("skipped", False))
        self.assertIsInstance(danial.get("passed"), bool)
        self.assertGreaterEqual(len(danial.get("rule_checks", [])), 8)


if __name__ == "__main__":
    unittest.main()
