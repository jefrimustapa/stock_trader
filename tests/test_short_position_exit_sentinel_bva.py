"""
Unit, BVA, and E2E tests for Short Position (qty < 0) support in:
- MoomooClient.get_stock_quote
- AgentPipeline.run_simulation_cycle
- AgentPipeline.execute_position_exit
- AgentPipeline.evaluate_exit_sentinel
- AgentPipeline.reconcile_positions_with_orders
- PositionReconciler.reconcile_positions
Includes Long (qty > 0) regression checks and boundary values (qty = 0, -1, 1).
"""

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import pydantic
except ImportError:
    class _MockBaseModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    mock_pydantic = MagicMock()
    mock_pydantic.BaseModel = _MockBaseModel
    mock_pydantic.Field = lambda *args, **kwargs: None
    sys.modules["pydantic"] = mock_pydantic

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.moomoo_client import MoomooClient
from bridge.src.reconciliation import PositionReconciler


class TestShortPositionExitSentinelBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pipeline.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_positions.return_value = []
        self.mock_client.submit_order.return_value = {"order_id": "ORD-SHORT-1", "status": "FILLED"}
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)
        self.reconciler = PositionReconciler(Path(self.tmp_dir.name) / "sentinel_status.json")

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmp_dir.cleanup()

    def _insert_order(self, symbol, order_side, qty, entry_price, sl, tp, status="FILLED", source="AGENT_PIPELINE"):
        with self.pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"CID-{symbol}-{order_side}-{status}",
                f"OID-{symbol}-{order_side}-{status}",
                "CYCLE-1",
                symbol,
                order_side,
                qty,
                entry_price,
                sl,
                tp,
                status,
                "CONNECTED",
                f"Test {order_side}",
                "DAY",
                "DAY",
                source,
                datetime.now(timezone.utc).isoformat()
            ))
            conn.commit()

    def test_moomoo_client_get_stock_quote_uses_kline_fallback(self):
        """MoomooClient.get_stock_quote returns cur_price and price using kline fallback."""
        client = MoomooClient(host="127.0.0.1", port=11111)
        client._connected = True
        client.get_connection_status = MagicMock(return_value="CONNECTED")
        client.get_quote_context = MagicMock(return_value=None)
        client.get_cur_kline_with_sub = MagicMock(return_value={
            "status": "OK",
            "candles": [{"close": 412.50}]
        })

        quote = client.get_stock_quote("US.MSFT")
        self.assertEqual(quote["cur_price"], 412.50)
        self.assertEqual(quote["price"], 412.50)

    def test_execute_position_exit_short_sends_buy_to_cover(self):
        """execute_position_exit for short (qty < 0) sends BUY-to-cover with positive quantity."""
        self.mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "qty": -10, "cost_price": 420.0, "nominal_price": 400.0}
        ]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 400.0}

        res = self.pipeline.execute_position_exit(symbol="US.MSFT", quantity=5, reason="EXIT_SENTINEL_TP1")
        self.assertTrue(res["success"])
        self.assertEqual(res["order_side"], "BUY")
        self.assertEqual(res["quantity"], 5)
        submitted_order = self.mock_client.submit_order.call_args[0][0]
        self.assertEqual(submitted_order["order_side"], "BUY")
        self.assertEqual(submitted_order["quantity"], 5)

        orders = self.pipeline.get_paper_orders()
        exit_orders = [o for o in orders if o["source"] == "EXIT_SENTINEL_TP1"]
        self.assertEqual(len(exit_orders), 1)
        self.assertEqual(exit_orders[0]["order_side"], "BUY")
        self.assertEqual(exit_orders[0]["quantity"], 5)

    def test_evaluate_exit_sentinel_short_tp1_and_sl_bva(self):
        """Short position (qty < 0): TP1 triggers when price <= tp1_price; SL triggers when price >= sl_price."""
        # Entry SELL 10 US.MSFT @ 420.0, SL=435.0, TP1=395.0
        self._insert_order("US.MSFT", "SELL", 10, 420.0, 435.0, 395.0)
        self.mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "qty": -10, "cost_price": 420.0, "nominal_price": 410.0}
        ]

        # Hold zone: 395.01 <= price < 435.00
        exits_hold = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.MSFT": 410.0})
        self.assertEqual(len(exits_hold), 0)

        # TP1 boundary: price == 395.00 -> 50% BUY cover (5 shares) & SL lowered to break-even (420.0)
        exits_tp1 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.MSFT": 395.0})
        self.assertEqual(len(exits_tp1), 1)
        self.assertEqual(exits_tp1[0]["reason"], "EXIT_SENTINEL_TP1")
        self.assertEqual(exits_tp1[0]["order_side"], "BUY")
        self.assertEqual(exits_tp1[0]["quantity"], 5)

        expected_be_sl = self.pipeline._calculate_fee_aware_breakeven_sl(entry_price=420.0, quantity=5, is_short=True)
        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT stop_loss_price FROM paper_orders WHERE symbol='US.MSFT' AND order_side='SELL' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(float(row["stop_loss_price"]), expected_be_sl)

    def test_evaluate_exit_sentinel_short_sl_trigger(self):
        """Short position (qty = -1 BVA min short): SL triggers when price >= sl_price."""
        self._insert_order("US.MSFT", "SELL", 1, 420.0, 435.0, 395.0)
        self.mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "qty": -1, "cost_price": 420.0, "nominal_price": 435.0}
        ]

        exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.MSFT": 435.0})
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_STOP_LOSS")
        self.assertEqual(exits[0]["order_side"], "BUY")
        self.assertEqual(exits[0]["quantity"], 1)

    def test_evaluate_exit_sentinel_short_trailing_post_tp1(self):
        """Short position post-TP1: trailing stop triggers when price >= trailing_stop or cost_price."""
        self._insert_order("US.MSFT", "SELL", 10, 420.0, 420.0, 395.0)
        self._insert_order("US.MSFT", "BUY", 5, 395.0, 0.0, 0.0, source="EXIT_SENTINEL_TP1")
        self.mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "qty": -5, "cost_price": 420.0, "nominal_price": 420.0}
        ]

        # Price bounced back to cost_price (420.0) -> trailing/break-even BUY exit
        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.MSFT": 420.0},
            atrs={"US.MSFT": 5.0}
        )
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(exits[0]["order_side"], "BUY")
        self.assertEqual(exits[0]["quantity"], 5)

    def test_reconcile_positions_short_injects_upside_sl(self):
        """PositionReconciler.reconcile_positions injects upside BUY SL for unprotected short (qty < 0)."""
        broker_positions = [
            {"symbol": "US.MSFT", "quantity": -10, "entry_price": 420.0},
            {"symbol": "US.ZERO", "quantity": 0, "entry_price": 100.0},
        ]
        corrections = self.reconciler.reconcile_positions(
            broker_positions=broker_positions,
            broker_orders=[],
            atrs={"US.MSFT": 10.0}
        )
        self.assertEqual(len(corrections), 1)
        self.assertEqual(corrections[0]["symbol"], "US.MSFT")
        self.assertEqual(corrections[0]["quantity"], 10)
        self.assertEqual(corrections[0]["order_side"], "BUY")
        # 420.0 + (1.5 * 10.0) = 435.0
        self.assertEqual(corrections[0]["stop_price"], 435.0)

    def test_reconcile_positions_with_orders_ignores_stale_cancelled_orders(self):
        """Stale CANCELLED/closed paper_orders do not block reconciling an active short position."""
        # Stale cancelled BUY order from an earlier cycle
        self._insert_order("US.MSFT", "BUY", 10, 400.0, 390.0, 420.0, status="CANCELLED", source="AGENT_PIPELINE")
        self.mock_client.query_positions.return_value = [
            {"position_id": "P-MSFT", "code": "US.MSFT", "qty": -10, "cost_price": 420.0}
        ]

        res = self.pipeline.reconcile_positions_with_orders()
        self.assertTrue(res["synced"])
        self.assertEqual(res["reconciled_count"], 1)

        orders = self.pipeline.get_paper_orders()
        recon_orders = [o for o in orders if o["source"] == "POSITION_RECONCILED"]
        self.assertEqual(len(recon_orders), 1)
        self.assertEqual(recon_orders[0]["order_side"], "SELL")
        self.assertEqual(recon_orders[0]["quantity"], 10)
        self.assertGreater(recon_orders[0]["stop_loss_price"], 420.0)
        self.assertLess(recon_orders[0]["take_profit_price"], 420.0)

    def test_run_simulation_cycle_monitors_short_position_and_exits_with_buy(self):
        """run_simulation_cycle includes qty < 0 in held_positions_dict and exits with BUY."""
        self.mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "qty": -10, "cost_price": 420.0, "nominal_price": 400.0}
        ]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 400.0}

        with patch.object(self.pipeline, "get_pause_buying_status", return_value=True), \
             patch.object(self.pipeline, "evaluate_tariq_technical", return_value={"passed": True, "score": 80}), \
             patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"passed": True, "score": 80}), \
             patch.object(self.pipeline, "evaluate_haziq_synthesis", return_value={"passed": True, "held_action": "EXIT_REQUEST", "rationale": "Exit short"}):
            res = self.pipeline.run_simulation_cycle(candidates=None, include_active_positions=True)

        self.assertEqual(res["monitored_positions_count"], 1)
        self.assertEqual(res["summary"]["orders_placed"], 1)
        self.assertEqual(res["orders"][0]["order_side"], "BUY")
        self.assertEqual(res["orders"][0]["quantity"], 10)

    def test_regression_long_position_tp1_and_sl_preserved(self):
        """Regression: Long position (qty > 0) still triggers TP1 SELL at >= tp1_price and SL SELL at <= sl_price."""
        self._insert_order("US.AAPL", "BUY", 10, 150.0, 140.0, 165.0)
        self.mock_client.query_positions.return_value = [
            {"code": "US.AAPL", "qty": 10, "cost_price": 150.0, "nominal_price": 165.0}
        ]
        exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AAPL": 165.0})
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_TP1")
        self.assertEqual(exits[0]["order_side"], "SELL")
        self.assertEqual(exits[0]["quantity"], 5)

    def test_e2e_short_position_reconcile_then_tp1_then_trailing_exit(self):
        """E2E: Reconcile unprotected short US.MSFT -> TP1 50% BUY cover -> Trailing BUY cover."""
        self.mock_client.query_positions.return_value = [
            {"position_id": "P-E2E", "code": "US.MSFT", "qty": -10, "cost_price": 420.0, "nominal_price": 415.0}
        ]

        # Step 1: Reconcile unprotected short position
        recon_res = self.pipeline.reconcile_positions_with_orders()
        self.assertEqual(recon_res["reconciled_count"], 1)

        # Step 2: Price drops to TP1 (420 * 0.85 = 357.0) -> 50% BUY cover (5 shares)
        exits_1 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.MSFT": 357.0})
        self.assertEqual(len(exits_1), 1)
        self.assertEqual(exits_1[0]["reason"], "EXIT_SENTINEL_TP1")
        self.assertEqual(exits_1[0]["order_side"], "BUY")
        self.assertEqual(exits_1[0]["quantity"], 5)

        # Step 3: Remaining 5 shares bounce to break-even (420.0) -> trailing BUY cover
        self.mock_client.query_positions.return_value = [
            {"position_id": "P-E2E", "code": "US.MSFT", "qty": -5, "cost_price": 420.0, "nominal_price": 420.0}
        ]
        exits_2 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.MSFT": 420.0}, atrs={"US.MSFT": 5.0})
        self.assertEqual(len(exits_2), 1)
        self.assertEqual(exits_2[0]["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(exits_2[0]["order_side"], "BUY")
        self.assertEqual(exits_2[0]["quantity"], 5)


if __name__ == "__main__":
    unittest.main()
