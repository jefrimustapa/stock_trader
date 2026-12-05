"""
Regression, BVA, and E2E Tests for HOM-519:
- Prevent repeated POSITION_RECONCILED BUY rows (RECON-* / POS-*)
- Fail-closed execute_position_exit on OpenD disconnect or REJECTED
- Prevent spurious BUY orders from prior EXIT-* SELL rows
- Accurate sync_broker_orders status mapping (FILLED_PART vs FILLED_ALL)
- Legitimate short-cover BUY (qty < 0) allowed when verified open short exists
"""

import sqlite3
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


class TestHom519ReconcileExitLoopBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pipeline.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        self.orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        BridgeConfig.SHARED_DATA_DIR = Path(self.tmp_dir.name)

        # Configure pause_buying=1 and max_buying_power=500.0
        with sqlite3.connect(str(BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite")) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS screener_config (
                    id INTEGER PRIMARY KEY,
                    max_buying_power REAL,
                    pause_buying INTEGER
                )
            """)
            conn.execute(
                "INSERT INTO screener_config (id, max_buying_power, pause_buying) VALUES (1, 500.0, 1)"
            )
            conn.commit()

        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_stock_quote.return_value = {"cur_price": 25.0}
        self.mock_client.submit_order.return_value = {
            "order_id": "BRK-EXIT-1",
            "status": "SUBMITTED",
            "error": None,
        }
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared_dir
        self.tmp_dir.cleanup()

    def _insert_order(
        self,
        client_order_id: str,
        order_id: str,
        symbol: str,
        side: str,
        qty: int,
        price: float,
        status: str,
        source: str,
    ):
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    client_order_id,
                    order_id,
                    "CYC-TEST",
                    symbol,
                    side,
                    qty,
                    price,
                    round(price * 0.95, 2),
                    round(price * 1.10, 2),
                    status,
                    "CONNECTED",
                    f"Test {source}",
                    "DAY",
                    "DAY",
                    source,
                    now_iso,
                ),
            )
            conn.commit()

    def test_regression_disconnected_exit_does_not_mark_filled_or_loop_reconcile(self):
        """Regression: Disconnected execute_position_exit must fail closed and not trigger RECON-* BUY loop."""
        self._insert_order("BUY-ARX-1", "ORD-ARX-1", "US.ARX", "BUY", 10, 20.0, "FILLED", "AGENT_PIPELINE")

        # Simulate OpenD disconnected when exit sentinel tries to exit
        self.mock_client.is_connected.return_value = False
        self.mock_client.get_connection_status.return_value = "DISCONNECTED"
        exit_res = self.pipeline.execute_position_exit(
            symbol="US.ARX",
            quantity=10,
            reason="EXIT_SENTINEL_CHANDELIER_TRAILING",
            exit_price=21.0,
        )
        self.assertFalse(exit_res["success"], "Disconnected exit must fail closed, not fabricate FILLED")

        # OpenD reconnects and still holds US.ARX qty=10
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.query_positions.return_value = [
            {"position_id": "POS-ARX", "code": "US.ARX", "qty": 10, "cost_price": 20.0, "nominal_price": 21.0}
        ]
        recon = self.pipeline.reconcile_positions_with_orders()
        self.assertTrue(recon["synced"])
        self.assertEqual(recon["reconciled_count"], 0, "Original BUY is still open; must not insert RECON-* BUY")

        orders = self.pipeline.get_paper_orders()
        recon_rows = [o for o in orders if o["source"] == "POSITION_RECONCILED"]
        self.assertEqual(len(recon_rows), 0)

    def test_regression_rejected_exit_does_not_mark_filled_or_succeed(self):
        """Regression: Gateway REJECTED response on exit must return success=False and not insert FILLED."""
        self._insert_order("BUY-JAN-1", "ORD-JAN-1", "US.JAN", "BUY", 15, 10.0, "FILLED", "AGENT_PIPELINE")
        self.mock_client.query_positions.return_value = [
            {"position_id": "POS-JAN", "code": "US.JAN", "qty": 15, "cost_price": 10.0, "nominal_price": 9.5}
        ]
        self.mock_client.submit_order.return_value = {
            "order_id": None,
            "status": "REJECTED",
            "error": "Market closed",
        }

        res = self.pipeline.execute_position_exit(
            symbol="US.JAN",
            quantity=15,
            reason="EXIT_SENTINEL_CHANDELIER_TRAILING",
            exit_price=9.5,
        )
        self.assertFalse(res["success"])
        orders = self.pipeline.get_paper_orders()
        filled_sells = [o for o in orders if o["symbol"] == "US.JAN" and o["order_side"] == "SELL" and o["status"] == "FILLED"]
        self.assertEqual(len(filled_sells), 0)

    def test_regression_same_second_reconcile_no_unique_constraint_failure(self):
        """Regression: Multiple RECON-* inserts in the same second must not collide on client_order_id."""
        self.mock_client.query_positions.return_value = [
            {"position_id": "POS-1", "code": "US.ARX", "qty": 10, "cost_price": 20.0},
            {"position_id": "POS-2", "code": "US.SMA", "qty": 5, "cost_price": 30.0},
        ]
        res1 = self.pipeline.reconcile_positions_with_orders()
        self.assertTrue(res1["synced"])
        self.assertEqual(res1["reconciled_count"], 2)

        # Simulate a second position appearing in the exact same second with a different symbol
        self.mock_client.query_positions.return_value.append(
            {"position_id": "POS-3", "code": "US.AHR", "qty": 8, "cost_price": 15.0}
        )
        res2 = self.pipeline.reconcile_positions_with_orders()
        self.assertTrue(res2["synced"], f"Reconciliation failed: {res2.get('error')}")
        self.assertEqual(res2["reconciled_count"], 1)

        # Verify client_order_id values are unique and not 1-second collision-prone
        orders = self.pipeline.get_paper_orders()
        cids = [o["client_order_id"] for o in orders]
        self.assertEqual(len(cids), len(set(cids)))

    def test_regression_prior_exit_sell_does_not_trigger_spurious_buy_cover(self):
        """Regression: Prior EXIT-* SELL FILLED must not be misread as an open short causing a spurious BUY."""
        # Long entry followed by long exit SELL (position is now flat)
        self._insert_order("BUY-MSFT-1", "ORD-MSFT-1", "US.MSFT", "BUY", 40, 440.0, "FILLED", "AGENT_PIPELINE")
        self._insert_order("EXIT-MSFT-1", "ORD-MSFT-2", "US.MSFT", "SELL", 40, 448.54, "FILLED", "EXIT_SENTINEL_CHANDELIER_TRAILING")

        # OpenD has NO open position for US.MSFT
        self.mock_client.query_positions.return_value = []

        res = self.pipeline.execute_position_exit(
            symbol="US.MSFT",
            quantity=40,
            reason="AGENT_EARLY_EXIT",
            exit_price=448.54,
        )
        self.assertFalse(res["success"], "Flat/exited symbol must not trigger a spurious BUY cover order")

        orders = self.pipeline.get_paper_orders()
        spurious_buys = [
            o for o in orders
            if o["symbol"] == "US.MSFT" and o["order_side"] == "BUY" and o["source"] == "AGENT_EARLY_EXIT"
        ]
        self.assertEqual(len(spurious_buys), 0)

    def test_bva_sync_broker_orders_filled_part_vs_filled_all(self):
        """BVA: FILLED_PART must remain SUBMITTED, while FILLED_ALL maps to FILLED."""
        self._insert_order("EXIT-LCLN-1", "BRK-LCLN-1", "US.LCLN", "SELL", 20, 29.0, "SUBMITTED", "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self._insert_order("EXIT-AHR-1", "BRK-AHR-1", "US.AHR", "SELL", 10, 15.0, "SUBMITTED", "EXIT_SENTINEL_CHANDELIER_TRAILING")

        self.mock_client.query_orders.return_value = [
            {"order_id": "BRK-LCLN-1", "order_status": "FILLED_PART", "code": "US.LCLN", "trd_side": "SELL", "qty": 20, "price": 29.0},
            {"order_id": "BRK-AHR-1", "order_status": "FILLED_ALL", "code": "US.AHR", "trd_side": "SELL", "qty": 10, "price": 15.0},
        ]

        sync_res = self.pipeline.sync_broker_orders()
        self.assertTrue(sync_res["synced"])

        orders = {o["order_id"]: o for o in self.pipeline.get_paper_orders()}
        self.assertEqual(orders["BRK-LCLN-1"]["status"], "SUBMITTED")
        self.assertEqual(orders["BRK-AHR-1"]["status"], "FILLED")

    def test_bva_legitimate_short_cover_buy_allowed_with_pause_and_ceiling(self):
        """BVA: Verified open short (qty < 0) at OpenD allows BUY-to-cover even with pause_buying=1."""
        self.mock_client.query_positions.return_value = [
            {"position_id": "POS-SHORT-1", "code": "US.NVDA", "qty": -10, "cost_price": 120.0, "nominal_price": 115.0}
        ]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 115.0}
        self.mock_client.submit_order.return_value = {
            "order_id": "BRK-COVER-1",
            "status": "SUBMITTED",
            "error": None,
        }

        res = self.pipeline.execute_position_exit(
            symbol="US.NVDA",
            quantity=10,
            reason="AGENT_EARLY_EXIT",
        )
        self.assertTrue(res["success"])
        self.assertEqual(res["order_side"], "BUY")
        self.assertEqual(res["quantity"], 10)

    def test_e2e_multi_cycle_reconcile_and_exit_sentinel_no_buy_loop(self):
        """E2E: 3 consecutive reconciliation + exit sentinel + activity cycles produce at most 1 RECON-* BUY."""
        # Open position at OpenD with no local order yet, plus TP1 already hit so Chandelier Trailing triggers
        self.mock_client.query_positions.return_value = [
            {"position_id": "POS-ARX-E2E", "code": "US.ARX", "qty": 10, "cost_price": 25.0, "nominal_price": 24.0}
        ]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 24.0}
        self._insert_order("EXIT-TP1-ARX", "BRK-TP1-ARX", "US.ARX", "SELL", 5, 28.0, "FILLED", "EXIT_SENTINEL_TP1")

        for cycle_idx in range(3):
            self.mock_client.submit_order.return_value = {
                "order_id": f"BRK-EXIT-E2E-{cycle_idx}",
                "status": "SUBMITTED",
                "error": None,
            }
            self.pipeline.sync_broker_orders()
            self.pipeline.reconcile_positions_with_orders()
            self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.ARX": 24.0})
            self.pipeline.get_recent_activity(limit=20)

        orders = self.pipeline.get_paper_orders(limit=100)
        recon_buys = [o for o in orders if o["source"] == "POSITION_RECONCILED" and o["order_side"] == "BUY"]
        self.assertEqual(len(recon_buys), 1, f"Expected exactly 1 POSITION_RECONCILED BUY, got {len(recon_buys)}")


if __name__ == "__main__":
    unittest.main()
