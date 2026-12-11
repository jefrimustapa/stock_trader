"""
Regression, BVA, Branch, and E2E tests for HOM-702 (HOM-701):
1. Buy-time fee floor for MODE_B_FULL_TARGET (1-3 shares where partial fee drag > 30%):
   tp1_price covers round-trip fees + minimum net profit margin across total_qty.
2. evaluate_exit_sentinel full-position exit in MODE_B_FULL_TARGET when take_profit_price
   is hit (LONG & SHORT), plus net P&L guard when gross_pnl <= roundtrip_fee.
3. execute_position_exit persists 0.0 for stop_loss_price and take_profit_price in
   paper_orders instead of fake +-5% / +-10% placeholder values.
"""

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import pydantic
except ImportError:
    class _StubBaseModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    mock_pydantic = MagicMock()
    mock_pydantic.BaseModel = _StubBaseModel
    mock_pydantic.Field = lambda *args, **kwargs: None
    sys.modules["pydantic"] = mock_pydantic

from bridge.src.agent_pipeline import AgentPipeline, MoomooFeeModel
from bridge.src.config import BridgeConfig


class TestModeBFullTargetBVA(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_mode_b.db"
        self._orig_eq_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmpdir.name) / "hard_rules.db"
        self.pipeline = AgentPipeline(db_path=self.db_path)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self._orig_eq_db
        self.tmpdir.cleanup()

    def _make_mock_client(self, positions):
        client = MagicMock()
        client.is_connected.return_value = True
        client.get_connection_status.return_value = "CONNECTED"
        client.query_positions.return_value = positions
        client.get_account_info.return_value = {"cash": 10000.0, "total_assets": 10000.0}
        client.get_stock_quote.return_value = None
        client.submit_order.return_value = {"order_id": "ORD-EXIT-702", "status": "SUBMITTED"}
        return client

    def _insert_entry_order(self, symbol, order_side, qty, entry_price, sl_price, tp_price, mode="DAY"):
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"ENTRY-{symbol}",
                    f"ORD-ENTRY-{symbol}",
                    "CYC-702",
                    symbol,
                    order_side,
                    qty,
                    entry_price,
                    entry_price,
                    sl_price,
                    tp_price,
                    "FILLED",
                    "CONNECTED",
                    "Test entry",
                    "DAY",
                    mode,
                    "AGENT_PIPELINE",
                    now_iso,
                ),
            )
            conn.commit()

    def test_regression_buy_time_mode_b_fee_floor_3_shares(self):
        """
        BVA qty=3 (Mode B, tp_qty=1, 1-share fee drag > 30%):
        Nominal tp1_price below total_qty fee floor must be raised to cover
        round-trip fees + min net profit margin across total_qty=3.
        """
        price = 33.93
        # Small ATR -> SL distance 0.30 -> nominal DAY 1.5x RR target = 33.93 + 0.45 = 34.38
        # For 1 share at $33.93, roundtrip fee is ~$3.98 (> $0.45 gain -> >30% fee drag -> Mode B).
        # Across 3 shares, roundtrip fee is ~$4.01 => $1.34/share => floor > 34.38!
        candidate = {"symbol": "US.LOW", "price": price, "setup_metrics": {"atr_14_pct": 0.6}}
        tariq_res = {"score": 85.0, "atr_14": 0.20, "s_tech": 85.0}
        nawwar_res = {"score": 90.0, "s_sent": 90.0, "sentiment_score": 90.0}

        res = self.pipeline.evaluate_haziq_synthesis(
            candidate=candidate,
            tariq_res=tariq_res,
            nawwar_res=nawwar_res,
            account_equity=1000.0,
            trading_mode="DAY",
            new_stock_buying_limit=105.0,  # caps allocated_shares to 3 (3 * 33.93 = 101.79)
        )
        self.assertEqual(res["allocated_shares"], 3)
        self.assertEqual(res["tp1_mode"], "MODE_B_FULL_TARGET")
        self.assertFalse(res["tp1_partial_eligible"])

        expected_be = MoomooFeeModel.calculate_breakeven_sl(entry_price=price, quantity=3)
        expected_min_margin = max(
            self.pipeline.TP1_MIN_NET_PROFIT_MARGIN_PER_SHARE,
            round(0.10 / 3, 2),
        )
        expected_floor = round(expected_be + expected_min_margin, 2)
        self.assertGreaterEqual(res["take_profit_price"], expected_floor)

    def test_bva_buy_time_mode_b_fee_floor_1_share(self):
        """BVA qty=1 (qty_lt_2 Mode B): tp1_price must cover 1-share roundtrip fee + $0.10 margin."""
        price = 50.00
        candidate = {"symbol": "US.ONE", "price": price, "setup_metrics": {"atr_14_pct": 1.0}}
        tariq_res = {"score": 85.0, "atr_14": 0.50, "s_tech": 85.0}
        nawwar_res = {"score": 90.0, "s_sent": 90.0, "sentiment_score": 90.0}

        res = self.pipeline.evaluate_haziq_synthesis(
            candidate=candidate,
            tariq_res=tariq_res,
            nawwar_res=nawwar_res,
            account_equity=500.0,
            trading_mode="DAY",
            new_stock_buying_limit=60.0,  # 1 share
        )
        self.assertEqual(res["allocated_shares"], 1)
        self.assertEqual(res["tp1_mode"], "MODE_B_FULL_TARGET")

        expected_be = MoomooFeeModel.calculate_breakeven_sl(entry_price=price, quantity=1)
        expected_floor = round(expected_be + 0.10, 2)
        self.assertGreaterEqual(res["take_profit_price"], expected_floor)

    def test_regression_exit_sentinel_mode_b_long_full_exit(self):
        """
        Regression: LONG qty=3 in MODE_B_FULL_TARGET hitting take_profit_price
        must execute a full-position SELL (exit_qty=3), not skip with continue.
        """
        self._insert_entry_order("US.LOW", "BUY", 3, 33.93, 31.00, 38.15)
        self.pipeline.moomoo_client = self._make_mock_client(
            [{"code": "US.LOW", "qty": 3, "cost_price": 33.93, "nominal_price": 38.15}]
        )

        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.LOW": 38.15},
            atrs={"US.LOW": 1.0},
            now_ny=datetime(2026, 12, 11, 10, 30),
        )
        self.assertEqual(len(exits), 1)
        self.assertTrue(exits[0]["success"])
        self.assertEqual(exits[0]["quantity"], 3)
        self.assertEqual(exits[0]["order_side"], "SELL")
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_FULL_TARGET")

    def test_regression_exit_sentinel_mode_b_short_full_exit(self):
        """
        Regression: SHORT qty=-3 in MODE_B_FULL_TARGET dropping to take_profit_price
        must execute a full-position BUY-to-cover (exit_qty=3).
        """
        self._insert_entry_order("US.SHRT", "SELL", 3, 33.93, 36.50, 29.71)
        self.pipeline.moomoo_client = self._make_mock_client(
            [{"code": "US.SHRT", "qty": -3, "cost_price": 33.93, "nominal_price": 29.71}]
        )

        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.SHRT": 29.71},
            atrs={"US.SHRT": 1.0},
            now_ny=datetime(2026, 12, 11, 10, 30),
        )
        self.assertEqual(len(exits), 1)
        self.assertTrue(exits[0]["success"])
        self.assertEqual(exits[0]["quantity"], 3)
        self.assertEqual(exits[0]["order_side"], "BUY")
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_FULL_TARGET")

    def test_bva_mode_b_net_pnl_guard_blocks_negative_net_exit(self):
        """BVA: Mode B exit where gross_pnl <= total_qty roundtrip_fee must be blocked."""
        self._insert_entry_order("US.GUARD", "BUY", 1, 50.00, 45.00, 51.00)
        self.pipeline.moomoo_client = self._make_mock_client(
            [{"code": "US.GUARD", "qty": 1, "cost_price": 50.00, "nominal_price": 51.00}]
        )

        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.GUARD": 51.00},
            atrs={"US.GUARD": 1.0},
            now_ny=datetime(2026, 12, 11, 10, 30),
        )
        self.assertEqual(len(exits), 0)

    def test_regression_exit_order_stores_zero_sl_tp_in_paper_orders(self):
        """
        Regression: execute_position_exit must store 0.0 (not fake +-5% / +-10%)
        for stop_loss_price and take_profit_price in paper_orders.
        """
        self.pipeline.moomoo_client = self._make_mock_client(
            [{"code": "US.CLEAN", "qty": 3, "cost_price": 33.93, "nominal_price": 38.15}]
        )
        res = self.pipeline.execute_position_exit(
            symbol="US.CLEAN",
            quantity=3,
            reason="EXIT_SENTINEL_FULL_TARGET",
            exit_price=38.15,
        )
        self.assertTrue(res["success"])

        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT order_side, stop_loss_price, take_profit_price, source FROM paper_orders WHERE client_order_id = ?",
                (res["client_order_id"],),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["order_side"], "SELL")
        self.assertEqual(float(row["stop_loss_price"]), 0.0)
        self.assertEqual(float(row["take_profit_price"]), 0.0)

    def test_e2e_mode_b_entry_to_full_target_exit_lifecycle(self):
        """
        E2E: Haziq plans 3-share MODE_B_FULL_TARGET entry -> entry stored in paper_orders ->
        price hits tp1_price -> evaluate_exit_sentinel exits all 3 shares with 0.0 SL/TP.
        """
        price = 33.93
        haziq = self.pipeline.evaluate_haziq_synthesis(
            candidate={"symbol": "US.E2E", "price": price, "setup_metrics": {"atr_14_pct": 0.6}},
            tariq_res={"score": 85.0, "atr_14": 0.20, "s_tech": 85.0},
            nawwar_res={"score": 90.0, "s_sent": 90.0, "sentiment_score": 90.0},
            account_equity=1000.0,
            trading_mode="DAY",
            new_stock_buying_limit=105.0,
        )
        qty = haziq["allocated_shares"]
        tp1 = haziq["take_profit_price"]
        sl = haziq["stop_loss_price"]
        self.assertEqual(qty, 3)

        self._insert_entry_order("US.E2E", "BUY", qty, price, sl, tp1, mode="DAY")
        self.pipeline.moomoo_client = self._make_mock_client(
            [{"code": "US.E2E", "qty": qty, "cost_price": price, "nominal_price": tp1}]
        )

        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.E2E": tp1},
            atrs={"US.E2E": 0.20},
            now_ny=datetime(2026, 12, 11, 10, 30),
        )
        self.assertEqual(len(exits), 1)
        self.assertTrue(exits[0]["success"])
        self.assertEqual(exits[0]["quantity"], 3)

        with self.pipeline._get_connection() as conn:
            exit_row = conn.execute(
                "SELECT order_side, quantity, stop_loss_price, take_profit_price, source FROM paper_orders WHERE symbol = 'US.E2E' AND order_side = 'SELL'"
            ).fetchone()
        self.assertIsNotNone(exit_row)
        self.assertEqual(exit_row["quantity"], 3)
        self.assertEqual(float(exit_row["stop_loss_price"]), 0.0)
        self.assertEqual(float(exit_row["take_profit_price"]), 0.0)
        self.assertEqual(exit_row["source"], "EXIT_SENTINEL_FULL_TARGET")


if __name__ == "__main__":
    unittest.main()
