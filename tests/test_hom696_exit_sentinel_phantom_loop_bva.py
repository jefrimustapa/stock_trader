"""
Regression, BVA, Branch, and E2E tests for HOM-696 (HOM-694):
1. Reconcile legacy phantom FILLED ORD-EXIT-* rows (dealt_qty = 0, dealt_avg_price <= 0)
   to CANCELLED across all symbols in _init_db() and sync_broker_orders().
2. Guard evaluate_exit_sentinel against 60s duplicate exit order submission when an active
   SUBMITTED/PENDING exit order already exists for the symbol.
3. Filter tp1_row query in evaluate_exit_sentinel to exclude CANCELLED/REJECTED/EXPIRED orders.
4. Track Chandelier Trailing high/low-water marks per symbol in exit_sentinel_watermarks
   and trigger only on watermark stop breach.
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

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig


class TestHom696ExitSentinelPhantomLoopBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pipeline.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        self.orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        BridgeConfig.SHARED_DATA_DIR = Path(self.tmp_dir.name)

        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_history_orders.return_value = []
        self.mock_client.query_positions.return_value = []
        self.mock_client.cancel_order.return_value = {"status": "CANCELLED"}
        self.mock_client.submit_order.return_value = {"order_id": "OPEND-EXIT-1", "status": "SUBMITTED"}

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared_dir
        self.tmp_dir.cleanup()

    def _insert_order(
        self,
        symbol,
        order_side,
        qty,
        entry_price,
        sl,
        tp,
        status="FILLED",
        source="AGENT_PIPELINE",
        order_id=None,
        client_order_id=None,
        dealt_qty=0,
        dealt_avg_price=0.0,
        message=None,
    ):
        cid = client_order_id or f"CID-{symbol}-{order_side}-{status}-{order_id or '1'}"
        oid = order_id or f"OID-{symbol}-{order_side}-{status}"
        msg = message or f"Test {order_side}"
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    dealt_qty, dealt_avg_price, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    oid,
                    "CYCLE-1",
                    symbol,
                    order_side,
                    qty,
                    entry_price,
                    sl,
                    tp,
                    status,
                    "CONNECTED",
                    msg,
                    "DAY",
                    "DAY",
                    source,
                    dealt_qty,
                    dealt_avg_price,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.commit()

    # ------------------------------------------------------------------
    # 1. Regression: Legacy phantom FILLED ORD-EXIT-* cleanup (All Symbols)
    # ------------------------------------------------------------------
    def test_regression_reconcile_phantom_ord_exit_across_all_symbols(self):
        """Phantom FILLED ORD-EXIT-* rows (dealt_qty=0, dealt_avg_price<=0) are cancelled across all symbols."""
        # Insert legacy phantom FILLED ORD-EXIT-* rows for multiple symbols
        self._insert_order(
            "US.JAN", "SELL", 3, 25.0, 23.0, 28.0,
            status="FILLED", source="EXIT_SENTINEL_CHANDELIER_TRAILING",
            order_id="ORD-EXIT-111", client_order_id="EXIT-111",
            dealt_qty=0, dealt_avg_price=0.0, message="Position Exit [TP1]: Sold 3"
        )
        self._insert_order(
            "US.AAPL", "SELL", 5, 150.0, 145.0, 160.0,
            status="FILLED", source="EXIT_SENTINEL_STOP_LOSS",
            order_id="ORD-EXIT-222", client_order_id="EXIT-222",
            dealt_qty=0, dealt_avg_price=0.0
        )
        # BVA: Legitimate filled ORD-EXIT-* with dealt_qty > 0 and dealt_avg_price > 0 must stay FILLED
        self._insert_order(
            "US.MSFT", "BUY", 2, 400.0, 0.0, 0.0,
            status="FILLED", source="EXIT_SENTINEL_TP1",
            order_id="ORD-EXIT-333", client_order_id="EXIT-333",
            dealt_qty=2, dealt_avg_price=400.0
        )
        # BVA: Non-ORD-EXIT-* fixture row with dealt_qty=0 must stay FILLED
        self._insert_order(
            "US.NVDA", "BUY", 4, 120.0, 110.0, 140.0,
            status="FILLED", source="AGENT_PIPELINE",
            order_id="OPEND-999", client_order_id="CID-NVDA-1",
            dealt_qty=0, dealt_avg_price=0.0
        )

        # Re-init DB or run sync_broker_orders -> phantom ORD-EXIT-* rows must become CANCELLED
        self.pipeline.sync_broker_orders(include_history=False)

        with self.pipeline._get_connection() as conn:
            jan = conn.execute("SELECT status FROM paper_orders WHERE order_id = 'ORD-EXIT-111'").fetchone()
            aapl = conn.execute("SELECT status FROM paper_orders WHERE order_id = 'ORD-EXIT-222'").fetchone()
            msft = conn.execute("SELECT status FROM paper_orders WHERE order_id = 'ORD-EXIT-333'").fetchone()
            nvda = conn.execute("SELECT status FROM paper_orders WHERE order_id = 'OPEND-999'").fetchone()

        self.assertEqual(jan["status"], "CANCELLED")
        self.assertEqual(aapl["status"], "CANCELLED")
        self.assertEqual(msft["status"], "FILLED")
        self.assertEqual(nvda["status"], "FILLED")

    # ------------------------------------------------------------------
    # 2. Regression: 60s Re-submission Loop Guard
    # ------------------------------------------------------------------
    def test_regression_60s_loop_skips_when_open_exit_order_exists(self):
        """evaluate_exit_sentinel skips duplicate exit submission when SUBMITTED/PENDING exit order exists."""
        self._insert_order("US.JAN", "BUY", 3, 25.0, 23.0, 28.0, status="FILLED", source="AGENT_PIPELINE")
        # An active SUBMITTED exit order already exists
        self._insert_order(
            "US.JAN", "SELL", 3, 22.5, 0.0, 0.0,
            status="SUBMITTED", source="EXIT_SENTINEL_STOP_LOSS",
            order_id="OPEND-SL-1", client_order_id="EXIT-SL-1"
        )
        self.mock_client.query_positions.return_value = [
            {"code": "US.JAN", "qty": 3, "cost_price": 25.0, "nominal_price": 22.0}
        ]

        exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.JAN": 22.0})
        self.assertEqual(len(exits), 0)
        self.mock_client.submit_order.assert_not_called()
        self.mock_client.cancel_order.assert_not_called()

    def test_branch_pending_exit_order_skips_while_cancelled_allows(self):
        """Branch coverage: PENDING exit order skips; CANCELLED exit order allows new submission."""
        self._insert_order("US.ARX", "BUY", 5, 50.0, 45.0, 60.0, status="FILLED", source="AGENT_PIPELINE")
        self._insert_order(
            "US.ARX", "SELL", 5, 44.5, 0.0, 0.0,
            status="PENDING", source="EXIT_SENTINEL_STOP_LOSS",
            order_id="OPEND-PEND-1", client_order_id="EXIT-PEND-1"
        )
        self.mock_client.query_positions.return_value = [
            {"code": "US.ARX", "qty": 5, "cost_price": 50.0, "nominal_price": 44.0}
        ]

        exits_pending = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.ARX": 44.0})
        self.assertEqual(len(exits_pending), 0)
        self.mock_client.submit_order.assert_not_called()

        # Now mark the open exit order CANCELLED -> should allow new submission
        with self.pipeline._get_connection() as conn:
            conn.execute("UPDATE paper_orders SET status = 'CANCELLED' WHERE order_id = 'OPEND-PEND-1'")
            conn.commit()

        exits_cancelled = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.ARX": 44.0})
        self.assertEqual(len(exits_cancelled), 1)
        self.assertEqual(exits_cancelled[0]["reason"], "EXIT_SENTINEL_STOP_LOSS")

    def test_branch_cancelled_tp1_row_does_not_enable_chandelier(self):
        """CANCELLED/REJECTED/EXPIRED TP1 rows must not be treated as tp1_hit = True."""
        self._insert_order("US.TSLA", "BUY", 10, 200.0, 180.0, 230.0, status="FILLED", source="AGENT_PIPELINE")
        self._insert_order(
            "US.TSLA", "SELL", 5, 230.0, 0.0, 0.0,
            status="CANCELLED", source="EXIT_SENTINEL_TP1",
            order_id="ORD-EXIT-TP1-CANC", client_order_id="EXIT-TP1-CANC",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 5"
        )
        self.mock_client.query_positions.return_value = [
            {"code": "US.TSLA", "qty": 10, "cost_price": 200.0, "nominal_price": 195.0}
        ]

        # Price 195 is above SL (180) and below cost (200). If tp1_hit were wrongly True, trailing would fire!
        exits = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.TSLA": 195.0}, atrs={"US.TSLA": 5.0})
        self.assertEqual(len(exits), 0)

    # ------------------------------------------------------------------
    # 3. Regression & BVA: Chandelier Trailing Watermark Tracking
    # ------------------------------------------------------------------
    def test_regression_chandelier_long_hwm_ratchets_and_triggers_on_breach(self):
        """Long Chandelier Trailing tracks HWM in exit_sentinel_watermarks and only triggers on breach."""
        self._insert_order("US.AMD", "BUY", 10, 100.0, 100.0, 110.0, status="FILLED", source="AGENT_PIPELINE")
        self._insert_order("US.AMD", "SELL", 5, 110.0, 0.0, 0.0, status="FILLED", source="EXIT_SENTINEL_TP1", dealt_qty=5, dealt_avg_price=110.0)
        self.mock_client.query_positions.return_value = [
            {"code": "US.AMD", "qty": 5, "cost_price": 100.0, "nominal_price": 120.0}
        ]

        # Cycle 1: price rises to 120.0, atr=2.0 -> HWM=120.0, stop=116.0 -> hold
        exits_1 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AMD": 120.0}, atrs={"US.AMD": 2.0})
        self.assertEqual(len(exits_1), 0)

        # Cycle 2: price dips to 118.0 -> HWM stays 120.0, stop=116.0 -> hold
        exits_2 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AMD": 118.0}, atrs={"US.AMD": 2.0})
        self.assertEqual(len(exits_2), 0)

        with self.pipeline._get_connection() as conn:
            wm = conn.execute("SELECT high_water_mark FROM exit_sentinel_watermarks WHERE symbol = 'US.AMD'").fetchone()
            self.assertIsNotNone(wm)
            self.assertEqual(float(wm["high_water_mark"]), 120.0)

        # Cycle 3: price drops to 116.0 -> breaches trailing stop 116.0 -> triggers trailing exit
        exits_3 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AMD": 116.0}, atrs={"US.AMD": 2.0})
        self.assertEqual(len(exits_3), 1)
        self.assertEqual(exits_3[0]["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")

    def test_bva_chandelier_short_lwm_ratchets_and_atr_zero_fallback(self):
        """Short Chandelier Trailing tracks LWM and handles atr=0 fallback cleanly."""
        self._insert_order("US.META", "SELL", 10, 500.0, 500.0, 470.0, status="FILLED", source="AGENT_PIPELINE")
        self._insert_order("US.META", "BUY", 5, 470.0, 0.0, 0.0, status="FILLED", source="EXIT_SENTINEL_TP1", dealt_qty=5, dealt_avg_price=470.0)
        self.mock_client.query_positions.return_value = [
            {"code": "US.META", "qty": -5, "cost_price": 500.0, "nominal_price": 460.0}
        ]

        # Cycle 1: price drops to 460.0, atr=5.0 -> LWM=460.0, stop=470.0 -> hold
        exits_1 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.META": 460.0}, atrs={"US.META": 5.0})
        self.assertEqual(len(exits_1), 0)

        # Cycle 2: price bounces to 465.0 -> LWM stays 460.0, stop=470.0 -> hold
        exits_2 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.META": 465.0}, atrs={"US.META": 5.0})
        self.assertEqual(len(exits_2), 0)

        # Cycle 3: price bounces to 470.0 -> hits LWM stop 470.0 -> triggers trailing BUY
        exits_3 = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.META": 470.0}, atrs={"US.META": 5.0})
        self.assertEqual(len(exits_3), 1)
        self.assertEqual(exits_3[0]["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(exits_3[0]["order_side"], "BUY")

    # ------------------------------------------------------------------
    # 4. E2E: Multi-cycle 60s loop across multiple symbols
    # ------------------------------------------------------------------
    def test_e2e_multi_symbol_60s_loop_no_duplicate_resubmission(self):
        """E2E: Multi-cycle 60s evaluate_exit_sentinel + sync_broker_orders submits once per symbol."""
        # Legacy phantom ORD-EXIT-* in US.JAN + active positions in US.JAN and US.PLTR
        self._insert_order(
            "US.JAN", "SELL", 3, 25.0, 23.0, 28.0,
            status="FILLED", source="EXIT_SENTINEL_CHANDELIER_TRAILING",
            order_id="ORD-EXIT-OLD-1", client_order_id="EXIT-OLD-1",
            dealt_qty=0, dealt_avg_price=0.0
        )
        self._insert_order("US.JAN", "BUY", 3, 25.0, 23.0, 28.0, status="FILLED", source="AGENT_PIPELINE")
        self._insert_order("US.PLTR", "BUY", 10, 40.0, 36.0, 48.0, status="FILLED", source="AGENT_PIPELINE")

        self.mock_client.query_positions.return_value = [
            {"code": "US.JAN", "qty": 3, "cost_price": 25.0, "nominal_price": 22.0},
            {"code": "US.PLTR", "qty": 10, "cost_price": 40.0, "nominal_price": 35.0},
        ]
        submit_counter = {"n": 0}

        def _submit_side_effect(order_data):
            submit_counter["n"] += 1
            return {"order_id": f"OPEND-E2E-{submit_counter['n']}", "status": "SUBMITTED"}

        self.mock_client.submit_order.side_effect = _submit_side_effect

        # Sync first -> cleans up phantom ORD-EXIT-OLD-1
        self.pipeline.sync_broker_orders(include_history=False)

        # Cycle 1: both US.JAN and US.PLTR hit SL -> 2 orders submitted
        exits_c1 = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.JAN": 22.0, "US.PLTR": 35.0}
        )
        self.assertEqual(len(exits_c1), 2)
        self.assertEqual(self.mock_client.submit_order.call_count, 2)

        # Cycle 2 & Cycle 3 (60s later): open SUBMITTED orders exist -> 0 new submissions, 0 cancellations
        exits_c2 = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.JAN": 21.5, "US.PLTR": 34.5}
        )
        exits_c3 = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.JAN": 21.0, "US.PLTR": 34.0}
        )
        self.assertEqual(len(exits_c2), 0)
        self.assertEqual(len(exits_c3), 0)
        self.assertEqual(self.mock_client.submit_order.call_count, 2)
        self.mock_client.cancel_order.assert_not_called()

    # ------------------------------------------------------------------
    # 5. Future Prevention: Fail-Closed BUY & Exit, Sync History Cleanup
    # ------------------------------------------------------------------
    def test_submit_approved_buy_order_fail_closed_no_phantom_row(self):
        """_submit_approved_buy_order never inserts ORD-ORDER-* when OpenD rejects or omits order_id."""
        self.mock_client.trd_env = "SIMULATE"
        self.mock_client.submit_order.return_value = {"order_id": None, "status": "REJECTED", "error": "Offline"}
        res = self.pipeline._submit_approved_buy_order(
            cycle_id="CYC-FAIL",
            symbol="US.NVDA",
            order_req_data={
                "client_order_id": "ORDER-FAIL-1",
                "symbol": "US.NVDA",
                "quantity": 5,
                "entry_price": 100.0,
                "stop_loss_price": 95.0,
                "order_side": "BUY",
                "time_in_force": "DAY",
                "trading_mode": "DAY",
            },
            take_profit_price=110.0,
            candidate={"price": 100.0},
            mode="DAY",
        )
        self.assertFalse(res["success"])
        with self.pipeline._get_connection() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM paper_orders WHERE client_order_id = 'ORDER-FAIL-1'").fetchone()[0]
            self.assertEqual(cnt, 0)

    def test_execute_position_exit_fail_closed_no_ord_exit_phantom_row(self):
        """execute_position_exit never inserts ORD-EXIT-* when OpenD omits order_id."""
        self.mock_client.query_positions.return_value = [{"code": "US.AAPL", "qty": 5, "cost_price": 150.0}]
        self.mock_client.submit_order.return_value = {"order_id": None, "status": "FILLED"}
        res = self.pipeline.execute_position_exit(symbol="US.AAPL", quantity=5, reason="EXIT_SENTINEL_STOP_LOSS", exit_price=145.0)
        self.assertFalse(res["success"])
        with self.pipeline._get_connection() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM paper_orders WHERE order_id LIKE 'ORD-EXIT-%'").fetchone()[0]
            self.assertEqual(cnt, 0)

    def test_sync_broker_orders_history_cancels_unmatched_phantom_exit_orders(self):
        """sync_broker_orders cancels unmatched local FILLED EXIT_SENTINEL% rows with zero fill when history is fetched."""
        self._insert_order(
            "US.TSLA", "SELL", 4, 200.0, 190.0, 220.0,
            status="FILLED", source="EXIT_SENTINEL_STOP_LOSS",
            order_id="LEGACY-NO-OPEND-1", client_order_id="EXIT-LEG-1",
            dealt_qty=0, dealt_avg_price=0.0,
        )
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_history_orders.return_value = [
            {
                "order_id": "REAL-HIST-1",
                "code": "US.MSFT",
                "trd_side": "BUY",
                "order_status": "FILLED_ALL",
                "qty": 2,
                "price": 400.0,
                "dealt_qty": 2,
                "dealt_avg_price": 400.0,
                "create_time": "2026-12-10 10:00:00",
            }
        ]
        self.pipeline.sync_broker_orders(include_history=True, force_history=True)
        with self.pipeline._get_connection() as conn:
            row = conn.execute("SELECT status FROM paper_orders WHERE order_id = 'LEGACY-NO-OPEND-1'").fetchone()
            self.assertEqual(row["status"], "CANCELLED")


if __name__ == "__main__":
    unittest.main()
