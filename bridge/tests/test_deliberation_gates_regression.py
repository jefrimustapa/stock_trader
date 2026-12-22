"""Regression & BVA tests for Nawwar/Haziq deliberation gates and rejection codes."""
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.agent_pipeline import AgentPipeline, _classify_haziq_rejection_reason


class TestHaziqRejectionClassifier(unittest.TestCase):
    """BVA & precedence tests for _classify_haziq_rejection_reason."""

    def test_us_flo_swing_fails_sentiment_sub_gate(self):
        reason = _classify_haziq_rejection_reason(
            analysis={"s_total": 76.7, "passed": False},
            tariq_data={"s_tech": 76.0, "passed": True},
            nawwar_data={"s_sent_norm": 78.0, "passed": True},
            mode="SWING",
        )
        self.assertEqual(reason, "REJECTED_HAZIQ_SENTIMENT_THRESHOLD")

    def test_composite_bva_and_precedence(self):
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 64.9}, {"s_tech": 50.0}, {"s_sent_norm": 40.0}, "SWING"
            ),
            "REJECTED_HAZIQ_COMPOSITE_THRESHOLD",
        )
        # At boundary 65.0, composite passes -> check technical next
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 65.0}, {"s_tech": 59.9}, {"s_sent_norm": 40.0}, "SWING"
            ),
            "REJECTED_HAZIQ_TECHNICAL_THRESHOLD",
        )
        # At boundary 60.0, technical passes -> check sentiment next
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 65.0}, {"s_tech": 60.0}, {"s_sent_norm": 79.9}, "SWING"
            ),
            "REJECTED_HAZIQ_SENTIMENT_THRESHOLD",
        )
        # In DAY mode, 50.0 passes sentiment, 49.9 fails
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 65.0}, {"s_tech": 60.0}, {"s_sent_norm": 49.9}, "DAY"
            ),
            "REJECTED_HAZIQ_SENTIMENT_THRESHOLD",
        )
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 65.0}, {"s_tech": 60.0}, {"s_sent_norm": 50.0}, "DAY"
            ),
            "REJECTED_HAZIQ_COMPOSITE_THRESHOLD",
        )
        # Unknown mode fails closed to strict SWING threshold (80.0)
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 65.0}, {"s_tech": 60.0}, {"s_sent_norm": 79.9}, "UNKNOWN"
            ),
            "REJECTED_HAZIQ_SENTIMENT_THRESHOLD",
        )
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 65.0}, {"s_tech": 60.0}, {"s_sent_norm": 80.0}, "UNKNOWN"
            ),
            "REJECTED_HAZIQ_COMPOSITE_THRESHOLD",
        )

    def test_zero_shares_and_fee_drag_gates(self):
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 80.0, "allocated_shares": 0, "fee_drag_gate": {"passed": False}},
                {"s_tech": 80.0},
                {"s_sent_norm": 85.0},
                "SWING",
                is_held=False,
            ),
            "REJECTED_HAZIQ_ZERO_SHARES",
        )
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 80.0, "allocated_shares": 1, "fee_drag_gate": {"passed": False}},
                {"s_tech": 80.0},
                {"s_sent_norm": 85.0},
                "SWING",
                is_held=False,
            ),
            "REJECTED_HAZIQ_FEE_DRAG",
        )
        # Held without scale_in skips zero-shares / fee-drag branches
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 80.0, "allocated_shares": 0, "fee_drag_gate": {"passed": False}},
                {"s_tech": 80.0},
                {"s_sent_norm": 85.0},
                "SWING",
                is_held=True,
                allow_scale_in=False,
            ),
            "REJECTED_HAZIQ_COMPOSITE_THRESHOLD",
        )
        # Held with scale_in checks zero-shares / fee-drag branches
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 80.0, "allocated_shares": 0},
                {"s_tech": 80.0},
                {"s_sent_norm": 85.0},
                "SWING",
                is_held=True,
                allow_scale_in=True,
            ),
            "REJECTED_HAZIQ_ZERO_SHARES",
        )

    def test_missing_sub_scores_fall_back_to_composite(self):
        self.assertEqual(
            _classify_haziq_rejection_reason({}, {}, {}, "SWING"),
            "REJECTED_HAZIQ_COMPOSITE_THRESHOLD",
        )

    def test_fallback_to_analysis_scores_when_l1_empty(self):
        self.assertEqual(
            _classify_haziq_rejection_reason(
                {"s_total": 76.7, "s_tech": 76.0, "s_sent_norm": 78.0},
                {},
                {},
                "SWING",
            ),
            "REJECTED_HAZIQ_SENTIMENT_THRESHOLD",
        )


class TestRecordAgentDeliberationRegression(unittest.TestCase):
    """Integration regression tests against _record_agent_deliberation_body."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "paper_trades.sqlite"
        self.pipeline = AgentPipeline(db_path=self.db_path)
        self.cycle_id = "CYCLE-TEST-DELIB"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO simulation_cycles (cycle_id, created_at, status, trading_mode) VALUES (?, datetime('now'), 'RUNNING', 'SWING')",
                (self.cycle_id,),
            )
            conn.commit()

    def tearDown(self):
        self.tmpdir.cleanup()

    def _get_delib_row(self, symbol):
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(
                "SELECT * FROM agent_deliberations WHERE cycle_id = ? AND symbol = ?",
                (self.cycle_id, symbol),
            ).fetchone()

    def test_nawwar_passed_overridden_when_below_mode_threshold(self):
        cases = [
            ("US.SW1", "SWING", 78.0, True, False),
            ("US.SW2", "SWING", 79.9, True, False),
            ("US.SW3", "SWING", 80.0, True, True),
            ("US.DY1", "DAY", 49.9, True, False),
            ("US.DY2", "DAY", 50.0, True, True),
            ("US.UNK", "UNKNOWN", 79.9, True, False),
            ("US.UNKP", "UNKNOWN", 80.0, True, True),
        ]
        for sym, mode, score, submitted_passed, expected_passed in cases:
            with self.subTest(sym=sym, mode=mode, score=score):
                self.pipeline.record_agent_deliberation(
                    cycle_id=self.cycle_id,
                    symbol=sym,
                    agent="nawwar",
                    analysis={"s_sent_norm": score, "passed": submitted_passed, "trading_mode": mode},
                    wake_next=False,
                )
                row = self._get_delib_row(sym)
                nawwar = json.loads(row["nawwar_analysis"])
                self.assertEqual(nawwar["passed"], expected_passed)
                if not expected_passed:
                    self.assertTrue(nawwar.get("fail_fast"))

    def test_haziq_rejection_sets_sentiment_threshold_reason(self):
        self.pipeline.record_agent_deliberation(
            cycle_id=self.cycle_id,
            symbol="US.FLO",
            agent="tariq",
            analysis={"s_tech": 76.0, "passed": True, "trading_mode": "SWING"},
            wake_next=False,
        )
        self.pipeline.record_agent_deliberation(
            cycle_id=self.cycle_id,
            symbol="US.FLO",
            agent="nawwar",
            analysis={"s_sent_norm": 78.0, "passed": True, "trading_mode": "SWING"},
            wake_next=False,
        )
        self.pipeline.record_agent_deliberation(
            cycle_id=self.cycle_id,
            symbol="US.FLO",
            agent="haziq",
            analysis={"s_total": 76.7, "passed": False, "trading_mode": "SWING"},
            wake_next=False,
        )
        row = self._get_delib_row("US.FLO")
        self.assertEqual(row["final_decision"], "REJECTED_HAZIQ_SENTIMENT_THRESHOLD")

    def test_danial_rule1_default_risk_fallback_is_1_0(self):
        res = self.pipeline.evaluate_danial_compliance(
            candidate={"symbol": "US.TST", "trading_mode": "DAY"},
            haziq_res={
                "entry_price": 10.0,
                "stop_loss_price": 9.5,
                "take_profit_price": 11.0,
                "allocated_shares": 10,
                "position_value": 100.0,
                "account_equity_used": 10000.0,
            },
            now_ny=datetime(2026, 12, 22, 10, 30, 0, tzinfo=ZoneInfo("America/New_York")),
            account_equity=10000.0,
            trading_mode="DAY",
        )
        rule1 = res["rule_checks"][0]
        self.assertIn("1.00% equity", rule1["detail"])


if __name__ == "__main__":
    unittest.main()
