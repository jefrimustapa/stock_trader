"""
Regression, Unit & Boundary Value Analysis (BVA) Test Suite for HOM-513:
1. SHORT-cover (BUY) trade_rationale re-synthesis in AgentPipeline._match_trades_and_enrich_orders()
2. Branch coverage: Early Threat Exit, STOP_LOSS, TAKE_PROFIT, MANUAL_LIQUIDATION, generic BUY cover
3. BVA: positive/negative/zero P&L%, zero cost_price boundary, non-FILLED peek, LONG regression
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline


class TestShortTradeRationaleBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_short_rationale.sqlite"
        mock_moomoo = MagicMock()
        mock_moomoo.is_connected.return_value = False
        mock_moomoo.query_positions.return_value = []
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=mock_moomoo)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _insert_order(
        self,
        order_id: str,
        symbol: str,
        order_side: str,
        quantity: int,
        entry_price: float,
        status: str = "FILLED",
        source: str = "AGENT_PIPELINE",
        message: str = "OK",
        created_at: str = "2026-12-01T15:00:00+00:00",
    ):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, created_at, time_in_force, trading_mode, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"CLI-{order_id}",
                    order_id,
                    "CYC-TEST",
                    symbol,
                    order_side,
                    quantity,
                    entry_price,
                    0.0,
                    0.0,
                    status,
                    "CONNECTED",
                    message,
                    created_at,
                    "DAY",
                    "DAY",
                    source,
                ),
            )
            conn.commit()

    def _run_matching(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            return self.pipeline._match_trades_and_enrich_orders(conn)

    def test_regression_short_early_threat_exit_rationale(self):
        """Regression (HOM-513): BUY covering SHORT via AGENT_EARLY_EXIT includes entry price, P&L%, and cover copy."""
        self._insert_order(
            "ORD-S1", "US.DSGR", "SELL", 10, 100.00,
            created_at="2026-12-01T14:00:00+00:00",
        )
        self._insert_order(
            "ORD-B1", "US.DSGR", "BUY", 10, 90.00,
            source="AGENT_EARLY_EXIT",
            message="Early Threat Exit",
            created_at="2026-12-01T15:00:00+00:00",
        )
        enriched, closed = self._run_matching()

        self.assertEqual(len(closed), 1)
        trade = closed[0]
        self.assertEqual(trade["side"], "SHORT")
        rationale = trade["trade_rationale"]
        self.assertIn("Covered short at $90.00", rationale)
        self.assertIn("from original short entry of $100.00", rationale)
        self.assertIn("(+10.00%)", rationale)
        self.assertIn("Buying to cover", rationale)
        self.assertNotIn("Selling now", rationale)

        # Order entry and thesis_detail must match closed trade rationale
        cover_order = [o for o in enriched.values() if o["order_id"] == "ORD-B1"][0]
        self.assertEqual(cover_order["trade_rationale"], rationale)
        self.assertEqual(cover_order["executive_summary"], rationale)
        self.assertEqual(cover_order["thesis_detail"]["trade_rationale"], rationale)

    def test_bva_short_early_exit_negative_and_zero_pnl(self):
        """BVA: negative P&L (-5.00%) and zero P&L (+0.00%) on SHORT Early Threat Exit."""
        self._insert_order("ORD-S-NEG", "US.AAPL", "SELL", 10, 100.00, created_at="2026-12-01T14:00:00+00:00")
        self._insert_order(
            "ORD-B-NEG", "US.AAPL", "BUY", 10, 105.00,
            source="AGENT_EARLY_EXIT", message="Early Threat Exit",
            created_at="2026-12-01T15:00:00+00:00",
        )
        self._insert_order("ORD-S-ZERO", "US.MSFT", "SELL", 5, 200.00, created_at="2026-12-01T14:00:00+00:00")
        self._insert_order(
            "ORD-B-ZERO", "US.MSFT", "BUY", 5, 200.00,
            source="EARLY_EXIT", message="Early Threat Exit",
            created_at="2026-12-01T15:00:00+00:00",
        )
        _, closed = self._run_matching()
        by_sym = {t["symbol"]: t for t in closed}

        self.assertIn("(-5.00%)", by_sym["US.AAPL"]["trade_rationale"])
        self.assertIn("(+0.00%)", by_sym["US.MSFT"]["trade_rationale"])

    def test_short_stop_loss_take_profit_manual_and_generic_cover_branches(self):
        """Branch coverage: STOP_LOSS, TAKE_PROFIT, MANUAL_LIQUIDATION, and generic BUY SHORT cover."""
        cases = [
            ("US.SL", "STOP_LOSS", "Stop Loss", 100.00, 104.00, "Stop Loss triggered on short cover at $104.00 against entry $100.00 (-4.00%)"),
            ("US.TP", "TAKE_PROFIT", "Take Profit", 100.00, 92.00, "Take Profit target reached on short cover at $92.00 from entry $100.00 (+8.00%)"),
            ("US.ML", "MANUAL_LIQUIDATION", "MANUAL_LIQUIDATION", 50.00, 45.00, "Manual short cover executed at $45.00 from short entry $50.00 (+10.00%)"),
            ("US.GEN", "AGENT_PIPELINE", "OK", 80.00, 76.00, "Short position covered at $76.00 from short entry $80.00 (+5.00%)"),
        ]
        for idx, (sym, src, msg, s_px, b_px, _) in enumerate(cases):
            self._insert_order(f"S-{idx}", sym, "SELL", 10, s_px, created_at="2026-12-01T14:00:00+00:00")
            self._insert_order(f"B-{idx}", sym, "BUY", 10, b_px, source=src, message=msg, created_at="2026-12-01T15:00:00+00:00")

        _, closed = self._run_matching()
        by_sym = {t["symbol"]: t for t in closed}
        for sym, _, _, _, _, expected_substr in cases:
            rationale = by_sym[sym]["trade_rationale"]
            self.assertIn(expected_substr, rationale)
            self.assertNotIn("Selling now", rationale)

    def test_bva_zero_cost_price_and_non_filled_peek(self):
        """BVA: zero entry_price on SHORT entry avoids division/formatting errors; CANCELLED BUY peek updates order rationale."""
        self._insert_order("S-Z", "US.ZERO", "SELL", 10, 0.0, created_at="2026-12-01T14:00:00+00:00")
        self._insert_order(
            "B-Z", "US.ZERO", "BUY", 10, 12.50,
            status="CANCELLED", source="AGENT_EARLY_EXIT", message="Early Threat Exit",
            created_at="2026-12-01T15:00:00+00:00",
        )
        enriched, closed = self._run_matching()
        self.assertEqual(len(closed), 0)
        b_order = [o for o in enriched.values() if o["order_id"] == "B-Z"][0]
        self.assertIn("Covered short at $12.50 to protect capital.", b_order["trade_rationale"])
        self.assertNotIn("Selling now", b_order["trade_rationale"])

    def test_long_early_exit_retains_long_wording(self):
        """Regression guard: LONG SELL Early Threat Exit still uses LONG exit copy."""
        self._insert_order("B-L", "US.NVDA", "BUY", 10, 100.00, created_at="2026-12-01T14:00:00+00:00")
        self._insert_order(
            "S-L", "US.NVDA", "SELL", 10, 108.00,
            source="AGENT_EARLY_EXIT", message="Early Threat Exit",
            created_at="2026-12-01T15:00:00+00:00",
        )
        _, closed = self._run_matching()
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["side"], "LONG")
        rationale = closed[0]["trade_rationale"]
        self.assertIn("Exited at $108.00 from original entry of $100.00 (+8.00%)", rationale)
        self.assertIn("Selling now prevents funds from being trapped", rationale)


if __name__ == "__main__":
    unittest.main()
