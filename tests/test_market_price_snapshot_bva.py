"""
Unit & Boundary Value Analysis (BVA) Test Suite for Market Price Snapshot (HOM-465)
Covers SDLC Step 3:
- Migration: adding nullable market_price column to legacy paper_orders table
- BVA for _resolve_market_price (positive, zero, negative, None, NaN, Inf, bool, string)
- Snapshot persistence across pipeline BUY/SELL, execute_position_exit, sync_broker_orders,
  and reconcile_positions_with_orders
- Legacy NULL fallback in get_paper_orders and /agents/orders API endpoint
"""

import math
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bridge.src.agent_pipeline import AgentPipeline, _resolve_market_price
from bridge.src.routes.agents import router

app = FastAPI()
app.include_router(router)


class TestMarketPriceSnapshotBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_market_price.sqlite"

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def test_resolve_market_price_bva(self):
        """BVA: _resolve_market_price accepts only finite positive numbers."""
        self.assertEqual(_resolve_market_price(150.25), 150.25)
        self.assertEqual(_resolve_market_price(0, -10.0, None, 42), 42.0)
        self.assertEqual(_resolve_market_price("123.45"), 123.45)
        self.assertIsNone(_resolve_market_price(0))
        self.assertIsNone(_resolve_market_price(0.0))
        self.assertIsNone(_resolve_market_price(-1.5))
        self.assertIsNone(_resolve_market_price(None))
        self.assertIsNone(_resolve_market_price(True))
        self.assertIsNone(_resolve_market_price(False))
        self.assertIsNone(_resolve_market_price(math.nan))
        self.assertIsNone(_resolve_market_price(math.inf))
        self.assertIsNone(_resolve_market_price("not-a-number"))

    def test_migration_adds_nullable_market_price_and_preserves_legacy_rows(self):
        """Migration adds market_price REAL to existing DB; legacy rows return market_price=None."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE paper_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT UNIQUE NOT NULL,
                    order_id TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    order_side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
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
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (
                    'LEGACY_01', 'ORD_LEGACY_01', 'CYC_OLD', 'AAPL', 'BUY',
                    10, 145.50, 140.0, 160.0,
                    'FILLED', 'CONNECTED', 'Legacy row', 'DAY', 'DAY', 'AGENT_PIPELINE', '2026-11-01T10:00:00+00:00'
                )
            """)
            conn.commit()

        self.pipeline = AgentPipeline(db_path=self.db_path)
        self.pipeline.sync_broker_orders = lambda: {"synced": False}
        self.pipeline.reconcile_positions_with_orders = lambda: {"reconciled": False}

        with self.pipeline._get_connection() as conn:
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(paper_orders)").fetchall()]
        self.assertIn("market_price", cols)

        orders = self.pipeline.get_paper_orders(limit=10)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["price"], 145.50)
        self.assertEqual(orders[0]["executed_price"], 145.50)
        self.assertIsNone(orders[0]["market_price"])

    def test_execute_position_exit_records_live_quote_market_price(self):
        """execute_position_exit stores live quote in market_price and NULL when unavailable."""
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_connection_status.return_value = "CONNECTED"
        mock_client.query_positions.return_value = [
            {"code": "US.NVDA", "qty": 10, "cost_price": 120.0, "nominal_price": 125.0}
        ]
        mock_client.get_stock_quote.return_value = {"cur_price": 128.40}
        mock_client.submit_order.return_value = {"order_id": "ORD_EXIT_1", "status": "FILLED"}

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=mock_client)
        self.pipeline.sync_broker_orders = lambda: {"synced": False}
        self.pipeline.reconcile_positions_with_orders = lambda: {"reconciled": False}

        res = self.pipeline.execute_position_exit(symbol="US.NVDA", reason="MANUAL_EXIT")
        self.assertTrue(res["success"])

        orders = self.pipeline.get_paper_orders(limit=10, symbol="NVDA")
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["executed_price"], 128.40)
        self.assertEqual(orders[0]["market_price"], 128.40)

    def test_execute_position_exit_null_market_price_on_dummy_fallback(self):
        """execute_position_exit leaves market_price=NULL when no quote, nominal_price, or exit_price exists."""
        mock_client = MagicMock()
        mock_client.is_connected.return_value = False
        mock_client.get_connection_status.return_value = "DISCONNECTED"

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=mock_client)
        self.pipeline.sync_broker_orders = lambda: {"synced": False}
        self.pipeline.reconcile_positions_with_orders = lambda: {"reconciled": False}

        with self.pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (
                    'SEED_1', 'ORD_SEED_1', 'CYC_1', 'TSLA', 'BUY',
                    5, 200.0, NULL, 190.0, 220.0,
                    'FILLED', 'DISCONNECTED', 'Seed', 'DAY', 'DAY', 'AGENT_PIPELINE', '2026-12-01T10:00:00+00:00'
                )
            """)
            conn.commit()

        res = self.pipeline.execute_position_exit(symbol="TSLA", reason="MANUAL_EXIT")
        self.assertTrue(res["success"])

        orders = self.pipeline.get_paper_orders(limit=10, symbol="TSLA")
        exit_order = [o for o in orders if o["source"] == "MANUAL_EXIT"][0]
        self.assertIsNone(exit_order["market_price"])

    def test_sync_broker_orders_and_reconcile_positions_record_market_price(self):
        """sync_broker_orders and reconcile_positions_with_orders persist market_price with 0->None BVA."""
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.query_orders.return_value = [
            {
                "order_id": "BRK_101",
                "code": "US.AMD",
                "trd_side": "BUY",
                "qty": 5,
                "price": 140.0,
                "dealt_avg_price": 141.25,
                "order_status": "FILLED_ALL",
                "create_time": "2026-12-04T09:00:00+00:00",
            },
            {
                "order_id": "BRK_102",
                "code": "US.INTC",
                "trd_side": "BUY",
                "qty": 10,
                "price": 0.0,
                "dealt_avg_price": 0.0,
                "order_status": "SUBMITTED",
                "create_time": "2026-12-04T09:05:00+00:00",
            },
        ]
        mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "position_id": "P1", "qty": 4, "cost_price": 410.0, "nominal_price": 415.60},
            {"code": "US.ORCL", "position_id": "P2", "qty": 3, "cost_price": 170.0, "nominal_price": 0.0},
        ]

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=mock_client)
        sync_res = self.pipeline.sync_broker_orders()
        self.assertTrue(sync_res["synced"])
        self.assertEqual(sync_res["imported_count"], 2)

        recon_res = self.pipeline.reconcile_positions_with_orders()
        self.assertTrue(recon_res["synced"])
        self.assertEqual(recon_res["reconciled_count"], 2)

        self.pipeline.sync_broker_orders = lambda: {"synced": False}
        self.pipeline.reconcile_positions_with_orders = lambda: {"reconciled": False}
        orders = self.pipeline.get_paper_orders(limit=20)
        by_oid = {o["order_id"]: o for o in orders}

        self.assertEqual(by_oid["BRK_101"]["market_price"], 141.25)
        self.assertIsNone(by_oid["BRK_102"]["market_price"])
        self.assertEqual(by_oid["POS-P1"]["market_price"], 415.60)
        self.assertIsNone(by_oid["POS-P2"]["market_price"])

    def test_api_agents_orders_exposes_distinct_market_price(self):
        """API /agents/orders returns market_price alongside price/executed_price."""
        self.pipeline = AgentPipeline(db_path=self.db_path)
        self.pipeline.sync_broker_orders = lambda: {"synced": False}
        self.pipeline.reconcile_positions_with_orders = lambda: {"reconciled": False}

        with self.pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES
                ('CLI_1', 'ORD_1', 'CYC_1', 'AAPL', 'BUY', 10, 150.0, 151.80, 145.0, 165.0, 'FILLED', 'CONNECTED', 'Snapshot', 'DAY', 'DAY', 'AGENT_PIPELINE', '2026-12-04T10:00:00+00:00'),
                ('CLI_2', 'ORD_2', 'CYC_2', 'AAPL', 'SELL', 10, 155.0, NULL, 150.0, 170.0, 'FILLED', 'CONNECTED', 'Legacy', 'DAY', 'DAY', 'AGENT_PIPELINE', '2026-12-04T11:00:00+00:00')
            """)
            conn.commit()

        from bridge.src.routes import agents as agents_route
        from bridge.src.security import authenticate_request
        orig_get_pipeline = agents_route.get_agent_pipeline
        agents_route.get_agent_pipeline = lambda: self.pipeline
        app.dependency_overrides[authenticate_request] = lambda: "test-user"
        try:
            client = TestClient(app)
            resp = client.get("/api/v1/agents/orders?symbol=AAPL&limit=10")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            orders = data["orders"]
            self.assertEqual(len(orders), 2)
            by_oid = {o["order_id"]: o for o in orders}
            self.assertEqual(by_oid["ORD_1"]["executed_price"], 150.0)
            self.assertEqual(by_oid["ORD_1"]["market_price"], 151.80)
            self.assertEqual(by_oid["ORD_2"]["executed_price"], 155.0)
            self.assertIsNone(by_oid["ORD_2"]["market_price"])
        finally:
            agents_route.get_agent_pipeline = orig_get_pipeline
            app.dependency_overrides.clear()


if __name__ == "__main__":
    unittest.main()
