import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.fee_model import MoomooFeeModel


class TestFeeAwareTP1BVA(unittest.TestCase):
    """BVA, Branch, and E2E regression tests for Hybrid Dynamic Fee-Aware TP1 (HOM-492)."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_fee_tp1.db"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmpdir.name) / "test_baseline.db"
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = False
        self.mock_client.get_connection_status.return_value = "DISCONNECTED"
        self.mock_client.submit_order.return_value = {"success": True, "order_id": "ORD-TP1", "status": "FILLED"}
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmpdir.cleanup()

    def _insert_order(
        self,
        symbol: str,
        side: str,
        qty: int,
        entry_price: float,
        sl_price: float,
        tp1_price: float,
    ) -> None:
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'FILLED', 'SIMULATE', '2026-12-04 00:00:00')
                """,
                (f"CID-{symbol}", f"OID-{symbol}", "CYC-492", symbol, side, qty, entry_price, sl_price, tp1_price),
            )
            conn.commit()

    def test_e2e_us_lcln_single_share_skips_negative_net_tp1(self):
        """E2E Regression (HOM-491/HOM-492): US.LCLN qty=1, entry=$27.47, price=$29.45 skips TP1 (Mode B)."""
        self._insert_order("US.LCLN", "BUY", 1, 27.47, 25.50, 29.45)
        self.mock_client.query_positions.return_value = [
            {"code": "US.LCLN", "qty": 1, "cost_price": 27.47, "nominal_price": 29.45}
        ]

        with patch.object(self.pipeline, "execute_position_exit") as mock_exec:
            exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.LCLN": 29.45})
            self.assertEqual(len(exits), 0)
            mock_exec.assert_not_called()

    def test_mode_b_high_fee_drag_skips_tp1_for_multi_share(self):
        """BVA: abs_qty >= 2 with roundtrip fee > 30% of nominal TP1 gain skips TP1 (Mode B)."""
        # qty=2 -> tp_qty=1, entry=$10.00, tp1=$10.50 -> nominal gross=$0.50, fee~$2.44 (drag ~488% > 30%)
        self._insert_order("US.DRAG", "BUY", 2, 10.00, 9.50, 10.50)
        self.mock_client.query_positions.return_value = [
            {"code": "US.DRAG", "qty": 2, "cost_price": 10.00}
        ]

        with patch.object(self.pipeline, "execute_position_exit") as mock_exec:
            exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.DRAG": 10.50})
            self.assertEqual(len(exits), 0)
            mock_exec.assert_not_called()

    def test_mode_a_net_pnl_guard_blocks_tp1_when_gross_le_fee(self):
        """Branch: Even if Mode B is bypassed, gross_pnl <= roundtrip_fee blocks TP1."""
        # qty=4 -> tp_qty=2, entry=$50.00, tp1=$50.50 -> nominal gross=$1.00
        self._insert_order("US.GUARD", "BUY", 4, 50.00, 48.00, 50.50)
        self.mock_client.query_positions.return_value = [
            {"code": "US.GUARD", "qty": 4, "cost_price": 50.00}
        ]

        with patch.object(
            self.pipeline,
            "_evaluate_tp1_fee_eligibility",
            return_value={"eligible": True, "mode": "MODE_A_FEE_AWARE_TP1", "tp_qty": 2, "fee_drag_ratio": 0.1},
        ), patch.object(self.pipeline, "execute_position_exit") as mock_exec:
            exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.GUARD": 50.50})
            self.assertEqual(len(exits), 0)
            mock_exec.assert_not_called()

    def test_mode_a_long_executes_tp1_and_updates_sl_to_fee_breakeven(self):
        """BVA: Eligible LONG (qty=10, entry=$100, tp1=$108) executes 50% TP1 and sets SL to calculate_breakeven_sl."""
        self._insert_order("US.LONG_OK", "BUY", 10, 100.00, 95.00, 108.00)
        self.mock_client.query_positions.return_value = [
            {"code": "US.LONG_OK", "qty": 10, "cost_price": 100.00}
        ]

        self.mock_client.is_connected.return_value = True
        exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.LONG_OK": 108.00})
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_TP1")
        self.assertEqual(exits[0]["quantity"], 5)

        expected_sl = MoomooFeeModel.calculate_breakeven_sl(entry_price=100.00, quantity=5)
        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT stop_loss_price FROM paper_orders WHERE symbol='US.LONG_OK' AND order_side='BUY'"
            ).fetchone()
            self.assertEqual(float(row["stop_loss_price"]), expected_sl)
            self.assertGreater(float(row["stop_loss_price"]), 100.00)

    def test_mode_a_short_executes_tp1_and_updates_sl_to_fee_breakeven(self):
        """BVA: Eligible SHORT (qty=-10, entry=$200, tp1=$185) executes 50% TP1 cover and sets fee-aware SL < entry."""
        self._insert_order("US.SHORT_OK", "SELL", 10, 200.00, 210.00, 185.00)
        self.mock_client.query_positions.return_value = [
            {"code": "US.SHORT_OK", "qty": -10, "cost_price": 200.00}
        ]

        self.mock_client.is_connected.return_value = True
        exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SHORT_OK": 185.00})
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_TP1")
        self.assertEqual(exits[0]["quantity"], 5)
        self.assertEqual(exits[0]["order_side"], "BUY")

        expected_sl = self.pipeline._calculate_fee_aware_breakeven_sl(
            entry_price=200.00, quantity=5, is_short=True
        )
        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT stop_loss_price FROM paper_orders WHERE symbol='US.SHORT_OK' AND order_side='SELL'"
            ).fetchone()
            self.assertEqual(float(row["stop_loss_price"]), expected_sl)
            self.assertLess(float(row["stop_loss_price"]), 200.00)

    def test_haziq_synthesis_floors_tp1_above_fee_breakeven_and_flags_mode_b(self):
        """BVA: evaluate_haziq_synthesis returns Mode A floor for eligible >=2 shares and Mode B for 1 share."""
        tariq = {"passed": True, "s_tech": 80.0, "atr_14": 1.0}
        nawwar = {"s_sent_norm": 75.0, "s_sent_raw": 20.0}

        # Case 1: 1 share -> Mode B
        res_one = self.pipeline.evaluate_haziq_synthesis(
            {"symbol": "US.ONE", "price": 500.0, "atr_pct": 1.0},
            tariq,
            nawwar,
            account_equity=10000.0,
            new_stock_buying_limit=600.0,
        )
        self.assertEqual(res_one["allocated_shares"], 1)
        self.assertEqual(res_one["tp1_mode"], "MODE_B_FULL_TARGET")
        self.assertFalse(res_one["tp1_partial_eligible"])

        # Case 2: >= 2 shares with tight ATR where raw R:R TP1 would be near/below fee breakeven + margin -> floored
        res_two = self.pipeline.evaluate_haziq_synthesis(
            {"symbol": "US.FLOOR", "price": 100.0, "atr_pct": 0.2},
            {"passed": True, "s_tech": 80.0, "atr_14": 0.20},
            nawwar,
            account_equity=5000.0,
            new_stock_buying_limit=250.0,
            trading_mode="DAY",
        )
        # allocated_shares = 2, tp_qty = 1, risk_per_share = 0.30, raw tp1 = 100.45 -> fee_be(100,1) ~ 102.50 -> Mode B due to high fee drag on 0.45 gain
        self.assertEqual(res_two["allocated_shares"], 2)
        self.assertEqual(res_two["tp1_mode"], "MODE_B_FULL_TARGET")

        # Case 3: >= 2 shares with healthy gain (low fee drag) -> Mode A
        res_mode_a = self.pipeline.evaluate_haziq_synthesis(
            {"symbol": "US.GOOD", "price": 100.0, "atr_pct": 5.0},
            {"passed": True, "s_tech": 80.0, "atr_14": 5.0},
            nawwar,
            account_equity=50000.0,
            trading_mode="DAY",
        )
        self.assertGreaterEqual(res_mode_a["allocated_shares"], 2)
        self.assertEqual(res_mode_a["tp1_mode"], "MODE_A_FEE_AWARE_TP1")
        self.assertTrue(res_mode_a["tp1_partial_eligible"])
        tp_qty = res_mode_a["allocated_shares"] // 2
        self.assertGreater(
            res_mode_a["take_profit_price"],
            MoomooFeeModel.calculate_breakeven_sl(100.0, tp_qty),
        )


if __name__ == "__main__":
    unittest.main()
