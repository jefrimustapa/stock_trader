"""
Unit, BVA, and E2E tests for HOM-648:
Remove reconcile_positions_with_orders() and delete POSITION_RECONCILED rows.
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.security import authenticate_request
from bridge.src.config import BridgeConfig
from bridge.src.routes.trade import router as trade_router


class TestRemoveReconcilePositionsBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hom648.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_positions_meta.return_value = {"stale": False}

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmp_dir.cleanup()

    def _seed_legacy_paper_orders(self, rows):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS paper_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_order_id TEXT UNIQUE NOT NULL,
                order_id TEXT NOT NULL,
                cycle_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                order_side TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                entry_price REAL NOT NULL,
                market_price REAL,
                stop_loss_price REAL NOT NULL,
                take_profit_price REAL NOT NULL,
                status TEXT NOT NULL,
                opend_status TEXT NOT NULL,
                message TEXT,
                time_in_force TEXT DEFAULT 'DAY',
                trading_mode TEXT DEFAULT 'DAY',
                source TEXT DEFAULT 'AGENT_PIPELINE',
                created_at TEXT NOT NULL
            )
        """)
        for cid, oid, cyc, sym, src in rows:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, source, created_at
                ) VALUES (?, ?, ?, ?, 'BUY', 10, 100.0, 95.0, 115.0, 'FILLED', 'CONNECTED', 'seed', ?, '2026-12-01T00:00:00Z')
            """, (cid, oid, cyc, sym, src))
        conn.commit()
        conn.close()

    def test_bva_init_db_cleanup_empty_db(self):
        """BVA: _init_db on empty DB completes with 0 rows in paper_orders."""
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)
        self.assertFalse(hasattr(pipeline, "reconcile_positions_with_orders"))
        self.assertEqual(pipeline.get_paper_orders(), [])
        pipeline.close()

    def test_bva_init_db_deletes_all_synthetic_variants_and_preserves_valid_rows(self):
        """BVA: _init_db deletes source=POSITION_RECONCILED, cycle_id=RECONCILIATION, and client_order_id LIKE 'RECON-%'."""
        self._seed_legacy_paper_orders([
            ("CLI-VALID-1", "ORD-1", "CYC-01", "US.AAPL", "AGENT_PIPELINE"),
            ("BRK-VALID-2", "ORD-2", "BROKER_SYNC", "US.MSFT", "BROKER_IMPORT"),
            ("CUSTOM-SRC-1", "POS-1", "CYC-02", "US.NVDA", "POSITION_RECONCILED"),
            ("CUSTOM-CYC-1", "POS-2", "RECONCILIATION", "US.TSLA", "AGENT_PIPELINE"),
            ("RECON-AMD-1234", "POS-3", "CYC-03", "US.AMD", "BROKER_IMPORT"),
        ])

        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)
        orders = pipeline.get_paper_orders(limit=50)
        pipeline.close()

        cids = {o["client_order_id"] for o in orders}
        self.assertEqual(cids, {"CLI-VALID-1", "BRK-VALID-2"})

    def test_no_synthetic_buy_rows_on_orders_sync_or_activity(self):
        """get_paper_orders, sync_broker_orders, and get_recent_activity do not insert POSITION_RECONCILED rows."""
        self.mock_client.query_positions.return_value = [
            {"position_id": "P-OPEN-1", "code": "US.NVDA", "qty": 12, "cost_price": 130.0},
            {"position_id": "P-OPEN-2", "code": "US.TSLA", "qty": -5, "cost_price": 250.0},
        ]
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

        sync_res = pipeline.sync_broker_orders()
        self.assertTrue(sync_res["synced"])
        self.assertEqual(sync_res["imported_count"], 0)

        orders = pipeline.get_paper_orders(limit=50)
        self.assertEqual(orders, [])

        activity = pipeline.get_recent_activity(limit=10)
        self.assertEqual(activity["orders"], [])
        pipeline.close()

    def test_e2e_positions_and_orders_endpoints_no_synthetic_reconciliation(self):
        """E2E: GET /positions and GET /orders return null attribution for unmatched positions and 0 synthetic rows."""
        self.mock_client.query_positions.return_value = [
            {"position_id": "P-UNMATCHED", "code": "US.NVDA", "qty": 10, "cost_price": 140.0},
            {"position_id": "P-MATCHED", "code": "US.AAPL", "qty": 5, "cost_price": 190.0},
        ]
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)
        with pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, source, created_at
                ) VALUES (
                    'CLI-AAPL-1', 'ORD-AAPL-1', 'CYC-100', 'US.AAPL', 'BUY',
                    5, 190.0, 180.0, 210.0, 'FILLED', 'CONNECTED', 'ok', 'AGENT_PIPELINE', '2026-12-09T10:00:00Z'
                )
            """)
            conn.commit()

        app = FastAPI()
        app.include_router(trade_router)
        app.dependency_overrides[authenticate_request] = lambda: "test-user"
        client = TestClient(app)

        with patch("bridge.src.routes.trade.get_moomoo_client", return_value=self.mock_client), \
             patch("bridge.src.agent_pipeline.get_agent_pipeline", return_value=pipeline):
            pos_resp = client.get("/api/v1/trade/positions")
            self.assertEqual(pos_resp.status_code, 200)
            positions = {p["code"]: p for p in pos_resp.json()["positions"]}

            self.assertIsNone(positions["US.NVDA"]["source"])
            self.assertIsNone(positions["US.NVDA"]["order_id"])
            self.assertIsNone(positions["US.NVDA"]["cycle_id"])
            self.assertIsNone(positions["US.NVDA"]["attribution_date"])

            self.assertEqual(positions["US.AAPL"]["source"], "AGENT_PIPELINE")
            self.assertEqual(positions["US.AAPL"]["order_id"], "ORD-AAPL-1")
            self.assertEqual(positions["US.AAPL"]["cycle_id"], "CYC-100")

        orders = pipeline.get_paper_orders(limit=50)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["client_order_id"], "CLI-AAPL-1")
        pipeline.close()


if __name__ == "__main__":
    unittest.main()
