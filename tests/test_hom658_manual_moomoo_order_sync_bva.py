"""
BVA & Branch Coverage Unit Tests for HOM-658:
Manual Moomoo order tracking, multi-SIMULATE sub-account sync, historical backfill,
fill metric updates, America/New_York ISO-8601 normalization, and Exit Sentinel exclusion.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.moomoo_client import MoomooClient, SimulateOnlySecurityError


class TestMoomooMultiAccountAndHistoryBVA(unittest.TestCase):
    def setUp(self):
        self.client = MoomooClient(host="127.0.0.1", port=11111, trd_env="SIMULATE")
        self.client._connected = True
        self.client._account_id = "1001"
        self.client._available_accounts = [
            {"account_id": "1001", "trd_env": "SIMULATE", "sim_acc_type": "STOCK", "card_num": "1"},
            {"account_id": "1002", "trd_env": "SIMULATE", "sim_acc_type": "STOCK", "card_num": "2"},
            {"account_id": "9999", "trd_env": "REAL", "sim_acc_type": "", "card_num": "9"},
        ]

    def test_get_simulate_account_ids_excludes_real(self):
        acc_ids = self.client.get_simulate_account_ids()
        self.assertEqual(acc_ids, [1001, 1002])
        self.assertNotIn(9999, acc_ids)

    def test_real_env_raises_security_error(self):
        self.client.trd_env = "REAL"
        with self.assertRaises(SimulateOnlySecurityError):
            self.client.query_orders()
        with self.assertRaises(SimulateOnlySecurityError):
            self.client.query_history_orders()

    def test_query_orders_aggregates_and_deduplicates_across_simulate_accounts(self):
        mock_ctx = MagicMock()
        df_acc1 = pd.DataFrame([
            {
                "order_id": "ORD-1",
                "code": "US.AAPL",
                "stock_name": "Apple",
                "trd_side": "BUY",
                "order_type": "NORMAL",
                "order_status": "FILLED_ALL",
                "qty": 10,
                "price": 180.0,
                "dealt_qty": 10,
                "dealt_avg_price": 179.5,
                "create_time": "2026-12-09 10:00:00",
                "updated_time": "2026-12-09 10:00:05",
            }
        ])
        df_acc2 = pd.DataFrame([
            {
                "order_id": "ORD-1",  # duplicate across query
                "code": "US.AAPL",
                "stock_name": "Apple",
                "trd_side": "BUY",
                "order_type": "NORMAL",
                "order_status": "FILLED_ALL",
                "qty": 10,
                "price": 180.0,
                "dealt_qty": 10,
                "dealt_avg_price": 179.5,
                "create_time": "2026-12-09 10:00:00",
                "updated_time": "2026-12-09 10:00:05",
            },
            {
                "order_id": "ORD-2",
                "code": "US.MSFT",
                "stock_name": "Microsoft",
                "trd_side": "BUY",
                "order_type": "NORMAL",
                "order_status": "SUBMITTED",
                "qty": 5,
                "price": 410.0,
                "dealt_qty": 0,
                "dealt_avg_price": 0.0,
                "create_time": "2026-12-09 11:00:00",
                "updated_time": "2026-12-09 11:00:00",
            },
        ])
        mock_ctx.order_list_query.side_effect = [(0, df_acc1), (0, df_acc2)]
        self.client._trade_ctx = mock_ctx

        orders = self.client.query_orders()
        self.assertEqual(len(orders), 2)
        by_id = {o["order_id"]: o for o in orders}
        self.assertEqual(by_id["ORD-2"]["acc_id"], "1002")

    def test_query_history_orders_bounds_days_and_enriches_from_deals(self):
        mock_ctx = MagicMock()
        df_hist = pd.DataFrame([
            {
                "order_id": "HIST-1",
                "code": "US.NVDA",
                "stock_name": "Nvidia",
                "trd_side": "BUY",
                "order_type": "NORMAL",
                "order_status": "FILLED_ALL",
                "qty": 10,
                "price": 135.0,
                "dealt_qty": 0,  # missing fill qty on order row
                "dealt_avg_price": 0.0,
                "create_time": "2026-12-05 09:45:00",
                "updated_time": "2026-12-05 09:45:05",
            }
        ])
        df_deals = pd.DataFrame([
            {"order_id": "HIST-1", "qty": 4, "price": 134.0},
            {"order_id": "HIST-1", "qty": 6, "price": 135.0},
        ])
        mock_ctx.history_order_list_query.side_effect = [(0, df_hist), (0, pd.DataFrame())]
        mock_ctx.history_deal_list_query.return_value = (0, df_deals)
        self.client._trade_ctx = mock_ctx

        orders = self.client.query_history_orders(days_back=0)  # BVA lower bound -> clamped to 1
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["dealt_qty"], 10)
        self.assertAlmostEqual(orders[0]["dealt_avg_price"], 134.6, places=4)


class TestAgentPipelineOrderSyncAndSentinelBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hom658.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.get_stock_quote.return_value = {"cur_price": 150.0}
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmp_dir.cleanup()

    def test_timestamp_normalization_est_and_edt(self):
        # EST (-05:00)
        est_iso = self.pipeline._normalize_opend_timestamp("2026-01-15 10:30:00")
        self.assertEqual(est_iso, "2026-01-15T10:30:00-05:00")
        # EDT (-04:00)
        edt_iso = self.pipeline._normalize_opend_timestamp("2026-07-15 10:30:00")
        self.assertEqual(edt_iso, "2026-07-15T10:30:00-04:00")
        # Already aware ISO preserved
        aware_iso = self.pipeline._normalize_opend_timestamp("2026-12-09T14:00:00+00:00")
        self.assertEqual(aware_iso, "2026-12-09T14:00:00+00:00")

    def test_sync_broker_orders_updates_zero_partial_full_fills_and_backfills_history(self):
        # 1. Initial active order with 0 fill
        self.mock_client.query_orders.return_value = [
            {
                "order_id": "ACT-100",
                "acc_id": "1001",
                "code": "US.AAPL",
                "trd_side": "BUY",
                "order_status": "SUBMITTED",
                "qty": 10,
                "price": 180.0,
                "dealt_qty": 0,
                "dealt_avg_price": 0.0,
                "create_time": "2026-12-09 09:35:00",
            }
        ]
        self.mock_client.query_history_orders.return_value = [
            {
                "order_id": "HIST-200",
                "acc_id": "1002",
                "code": "US.TSLA",
                "trd_side": "BUY",
                "order_status": "FILLED_ALL",
                "qty": 5,
                "price": 250.0,
                "dealt_qty": 5,
                "dealt_avg_price": 248.5,
                "create_time": "2026-12-07 15:50:00",
            }
        ]
        res1 = self.pipeline.sync_broker_orders(force_history=True)
        self.assertTrue(res1["synced"])
        self.assertEqual(res1["imported_count"], 2)

        # 2. Partial fill update (FILLED_PART -> status remains SUBMITTED, dealt_qty=4, entry_price still 180.0)
        self.mock_client.query_orders.return_value = [
            {
                "order_id": "ACT-100",
                "acc_id": "1001",
                "code": "US.AAPL",
                "trd_side": "BUY",
                "order_status": "FILLED_PART",
                "qty": 10,
                "price": 180.0,
                "dealt_qty": 4,
                "dealt_avg_price": 179.25,
                "create_time": "2026-12-09 09:35:00",
            }
        ]
        res2 = self.pipeline.sync_broker_orders(include_history=False)
        self.assertEqual(res2["updated_count"], 1)

        with self.pipeline._get_connection() as conn:
            row_part = conn.execute("SELECT status, dealt_qty, dealt_avg_price, entry_price FROM paper_orders WHERE order_id = 'ACT-100'").fetchone()
            self.assertEqual(row_part["status"], "SUBMITTED")
            self.assertEqual(row_part["dealt_qty"], 4)
            self.assertAlmostEqual(row_part["dealt_avg_price"], 179.25)
            self.assertAlmostEqual(row_part["entry_price"], 180.0)

        # 3. Full fill update (FILLED_ALL -> status=FILLED, dealt_qty=10, entry_price updated to dealt_avg_price)
        self.mock_client.query_orders.return_value = [
            {
                "order_id": "ACT-100",
                "acc_id": "1001",
                "code": "US.AAPL",
                "trd_side": "BUY",
                "order_status": "FILLED_ALL",
                "qty": 10,
                "price": 180.0,
                "dealt_qty": 10,
                "dealt_avg_price": 179.50,
                "create_time": "2026-12-09 09:35:00",
            }
        ]
        res3 = self.pipeline.sync_broker_orders(include_history=False)
        self.assertEqual(res3["updated_count"], 1)

        with self.pipeline._get_connection() as conn:
            row_full = conn.execute("SELECT status, dealt_qty, dealt_avg_price, entry_price, acc_id, created_at FROM paper_orders WHERE order_id = 'ACT-100'").fetchone()
            self.assertEqual(row_full["status"], "FILLED")
            self.assertEqual(row_full["dealt_qty"], 10)
            self.assertAlmostEqual(row_full["dealt_avg_price"], 179.50)
            self.assertAlmostEqual(row_full["entry_price"], 179.50)
            self.assertEqual(row_full["acc_id"], "1001")
            self.assertEqual(row_full["created_at"], "2026-12-09T09:35:00-05:00")

            row_hist = conn.execute("SELECT source, acc_id, dealt_qty, dealt_avg_price, entry_price FROM paper_orders WHERE order_id = 'HIST-200'").fetchone()
            self.assertEqual(row_hist["source"], "BROKER_IMPORT")
            self.assertEqual(row_hist["acc_id"], "1002")
            self.assertEqual(row_hist["dealt_qty"], 5)
            self.assertAlmostEqual(row_hist["dealt_avg_price"], 248.5)
            self.assertAlmostEqual(row_hist["entry_price"], 248.5)

    def test_exit_sentinel_excludes_broker_import_by_default_and_includes_when_opted_in(self):
        with self.pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    dealt_qty, dealt_avg_price, acc_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                "BROKER-999", "999", "EXTERNAL_BROKER", "US.AMD", "BUY",
                10, 100.0, 90.0, 95.0, 120.0,
                "FILLED", "CONNECTED", "Manual broker order", "DAY", "DAY", "BROKER_IMPORT",
                10, 100.0, "1001", "2026-12-09T10:00:00-05:00"
            ))
            conn.commit()

        self.mock_client.query_positions.return_value = [
            {"code": "US.AMD", "qty": 10, "cost_price": 100.0, "nominal_price": 90.0}
        ]
        self.mock_client.submit_order.return_value = {
            "status": "SUBMITTED",
            "order_id": "EXIT-1",
            "opend_status": "CONNECTED",
            "message": "Mock exit submitted",
        }

        with patch.object(self.pipeline, "get_trading_enabled_status", return_value=True):
            # Default: excluded
            with patch.dict(os.environ, {"EXIT_SENTINEL_INCLUDE_BROKER_IMPORT": "false"}):
                exits_default = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AMD": 90.0})
                self.assertEqual(exits_default, [])
                self.mock_client.submit_order.assert_not_called()

            # Opted in: evaluated and exits on Stop Loss ($90 <= $95)
            with patch.dict(os.environ, {"EXIT_SENTINEL_INCLUDE_BROKER_IMPORT": "true"}):
                exits_opted_in = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AMD": 90.0})
                self.assertEqual(len(exits_opted_in), 1)
                self.mock_client.submit_order.assert_called_once()


if __name__ == "__main__":
    unittest.main()
