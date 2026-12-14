import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.hard_rules import HardRulesEngine
from bridge.src.reconciliation import PositionReconciler

NY_TZ = ZoneInfo("America/New_York")


class MockMoomooClient:
    def __init__(self, positions=None, submit_status="FILLED"):
        self._positions = positions or []
        self._orders = []
        self._quotes = {}
        self.submit_status = submit_status
        self.cancelled_orders = []
        self.trd_env = "SIMULATE"

    def is_connected(self):
        return True

    def query_positions(self):
        return list(self._positions)

    def query_orders(self):
        return list(self._orders)

    def get_account_equity(self):
        return 100000.0

    def get_stock_quote(self, symbol):
        return self._quotes.get(symbol, {"cur_price": 100.0, "price": 100.0})

    def submit_order(self, order_dict):
        order_id = f"MOCK-ORD-{len(self._orders) + 1}"
        record = dict(order_dict)
        record["order_id"] = order_id
        record["status"] = self.submit_status
        self._orders.append(record)
        return {"status": self.submit_status, "order_id": order_id, "message": self.submit_status.title()}

    def cancel_order(self, order_id):
        self.cancelled_orders.append(order_id)
        return {"status": "CANCELLED", "order_id": order_id, "message": "Cancelled"}


class TestModeExitEnforcement(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.shared_dir = Path(self.tmp_dir.name)
        self.orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.SHARED_DATA_DIR = self.shared_dir

        self.config_db = self.shared_dir / "screener_config.sqlite"
        self.activity_db = self.shared_dir / "agent_activity.sqlite"
        self.equity_db = self.shared_dir / "equity_baseline.sqlite"
        self._init_config_db(trading_mode="DAY", enforce_mode_exit=0)

        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = self.equity_db
        self.client = MockMoomooClient()
        self.pipeline = AgentPipeline(
            db_path=self.activity_db,
            moomoo_client=self.client,
        )

    def tearDown(self):
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared_dir
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmp_dir.cleanup()

    def _init_config_db(self, trading_mode="DAY", enforce_mode_exit=0):
        conn = sqlite3.connect(str(self.config_db))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                trading_mode TEXT NOT NULL DEFAULT 'DAY',
                trading_enabled INTEGER NOT NULL DEFAULT 1,
                mode_exit_enforcement_enabled INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute(
            "INSERT OR REPLACE INTO screener_config (id, trading_mode, trading_enabled, mode_exit_enforcement_enabled) VALUES (1, ?, 1, ?)",
            (trading_mode, enforce_mode_exit),
        )
        conn.commit()
        conn.close()

    def _set_config(self, trading_mode, enforce_mode_exit):
        conn = sqlite3.connect(str(self.config_db))
        conn.execute(
            "UPDATE screener_config SET trading_mode = ?, mode_exit_enforcement_enabled = ? WHERE id = 1",
            (trading_mode, 1 if enforce_mode_exit else 0),
        )
        conn.commit()
        conn.close()

    def _insert_entry_order(self, symbol, side="BUY", qty=10, entry_price=100.0, sl=97.0, tp=0.0, trading_mode="DAY"):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    cycle_id, order_id, client_order_id, symbol, order_side, quantity, entry_price, market_price,
                    stop_loss_price, take_profit_price, status, opend_status, message,
                    time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'FILLED', 'FILLED', 'Entry', 'DAY', ?, 'AGENT_PIPELINE', '2026-12-09T10:00:00Z')
                """,
                ("cycle-1", f"oid-{symbol}-{trading_mode}", f"cid-{symbol}-{trading_mode}", symbol, side, qty, entry_price, entry_price, sl, tp, trading_mode),
            )
            conn.commit()

    def test_config_default_and_toggle(self):
        self.assertFalse(BridgeConfig.get_mode_exit_enforcement_enabled())
        self._set_config("DAY", True)
        self.assertTrue(BridgeConfig.get_mode_exit_enforcement_enabled())

    def test_disabled_preserves_legacy_mode_agnostic_behavior(self):
        # HOM-732: Exit logic is always locked to entry trading_mode regardless of global toggle.
        # At 15:45 NY (before 15:50 NY hard cutoff), no DAY time-exit occurs.
        self._set_config("DAY", False)
        self.client._positions = [{"code": "US.AAPL", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.AAPL", sl=97.0, tp=0.0, trading_mode="DAY")
        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.AAPL": 101.0},
            atrs={"US.AAPL": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 45, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(exits, [])

        # Entry SWING position uses 3.0x R:R TP1 (109.00) even with global toggle False; 105.50 does not hit TP1.
        self._set_config("SWING", False)
        self.client._positions = [{"code": "US.MSFT", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.MSFT", sl=97.0, tp=0.0, trading_mode="SWING")
        exits_below_3r = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.MSFT": 105.50},
            atrs={"US.MSFT": 2.0},
            now_ny=datetime(2026, 12, 9, 14, 0, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(exits_below_3r, [])

        exits_tp = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.MSFT": 109.00},
            atrs={"US.MSFT": 2.0},
            now_ny=datetime(2026, 12, 9, 14, 0, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(len(exits_tp), 1)
        self.assertEqual(exits_tp[0]["reason"], "EXIT_SENTINEL_TP1")

    def test_day_time_exit_bva_154459_vs_154500(self):
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.NVDA", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.NVDA", sl=97.0, tp=105.0, trading_mode="DAY")

        # 15:49:59 NY -> NO time-exit
        exits_before = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.NVDA": 101.0},
            atrs={"US.NVDA": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 49, 59, tzinfo=NY_TZ),
        )
        self.assertEqual(exits_before, [])

        # 15:50:00 NY -> Mandatory DAY EOD time-exit triggered
        exits_at = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.NVDA": 101.0},
            atrs={"US.NVDA": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 50, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(len(exits_at), 1)
        self.assertEqual(exits_at[0]["reason"], "EXIT_SENTINEL_DAY_TIME_EXIT")

    def test_swing_exempts_1545_and_uses_3x_rr_fallback(self):
        self._set_config("SWING", True)
        self.client._positions = [{"code": "US.AMD", "qty": 10, "cost_price": 100.0}]
        # sl=97.0 -> risk=3.0 -> 3.0x R:R TP1 = 109.00 (1.5x would be 104.50)
        self._insert_entry_order("US.AMD", sl=97.0, tp=0.0, trading_mode="SWING")

        # At 15:45:00 NY with price=104.60 (above 1.5x R:R, below 3.0x R:R, below 2.5x ATR=5.0), SWING holds overnight
        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.AMD": 104.60},
            atrs={"US.AMD": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 45, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(exits, [])

        # At price=109.00 -> hits 3.0x R:R TP1
        exits_tp = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.AMD": 109.00},
            atrs={"US.AMD": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 45, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(len(exits_tp), 1)
        self.assertEqual(exits_tp[0]["reason"], "EXIT_SENTINEL_TP1")

    def test_swing_volatility_surge_bva_250_vs_251_atr(self):
        self._set_config("SWING", True)
        self.client._positions = [{"code": "US.TSLA", "qty": 10, "cost_price": 100.0}]
        # sl=90.0, tp=130.0 so SL/TP1 do not preempt the 2.5x ATR check (ATR=2.0 -> 2.5x = 5.0)
        self._insert_entry_order("US.TSLA", sl=90.0, tp=130.0, trading_mode="SWING")

        # Exactly 2.50x ATR (delta=5.00) -> NO surge exit
        exits_exact = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.TSLA": 105.00},
            atrs={"US.TSLA": 2.0},
            now_ny=datetime(2026, 12, 9, 12, 0, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(exits_exact, [])

        # 2.51x ATR (delta=5.02 > 5.00) -> SWING volatility surge exit triggered
        exits_surge = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.TSLA": 105.02},
            atrs={"US.TSLA": 2.0},
            now_ny=datetime(2026, 12, 9, 12, 0, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(len(exits_surge), 1)
        self.assertEqual(exits_surge[0]["reason"], "EXIT_SENTINEL_SWING_VOLATILITY_SURGE")

    def test_reconciler_respects_mode_exit_enforcement_toggle(self):
        reconciler = PositionReconciler(status_file=self.shared_dir / "sentinel.json", trading_mode="DAY")
        self._set_config("SWING", False)
        corr_disabled = reconciler.reconcile_positions(
            broker_positions=[{"symbol": "US.AAPL", "quantity": 10, "entry_price": 100.0}],
            broker_orders=[],
            atrs={"US.AAPL": 2.0},
        )
        self.assertEqual(corr_disabled[0]["time_in_force"], "DAY")

        self._set_config("SWING", True)
        corr_enabled = reconciler.reconcile_positions(
            broker_positions=[{"symbol": "US.AAPL", "quantity": 10, "entry_price": 100.0}],
            broker_orders=[],
            atrs={"US.AAPL": 2.0},
        )
        self.assertEqual(corr_enabled[0]["time_in_force"], "GTC")
        self.assertEqual(corr_enabled[0]["trading_mode"], "SWING")


class TestExitSentinelCancelSpam(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.shared_dir = Path(self.tmp_dir.name)
        self.orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.SHARED_DATA_DIR = self.shared_dir

        self.config_db = self.shared_dir / "screener_config.sqlite"
        self.activity_db = self.shared_dir / "agent_activity.sqlite"
        self.equity_db = self.shared_dir / "equity_baseline.sqlite"
        conn = sqlite3.connect(str(self.config_db))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                trading_mode TEXT NOT NULL DEFAULT 'DAY',
                trading_enabled INTEGER NOT NULL DEFAULT 1,
                mode_exit_enforcement_enabled INTEGER NOT NULL DEFAULT 1
            )
        """)
        conn.execute(
            "INSERT OR REPLACE INTO screener_config (id, trading_mode, trading_enabled, mode_exit_enforcement_enabled) VALUES (1, 'DAY', 1, 1)"
        )
        conn.commit()
        conn.close()

        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = self.equity_db
        self.client = MockMoomooClient(submit_status="SUBMITTED")
        self.pipeline = AgentPipeline(
            db_path=self.activity_db,
            moomoo_client=self.client,
        )

    def tearDown(self):
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared_dir
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmp_dir.cleanup()

    def _set_config(self, trading_mode, enforce_mode_exit):
        conn = sqlite3.connect(str(self.config_db))
        conn.execute(
            "UPDATE screener_config SET trading_mode = ?, mode_exit_enforcement_enabled = ? WHERE id = 1",
            (trading_mode, 1 if enforce_mode_exit else 0),
        )
        conn.commit()
        conn.close()

    def _insert_entry_order(self, symbol, side="BUY", qty=10, entry_price=100.0, sl=97.0, tp=0.0, trading_mode="DAY"):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    cycle_id, order_id, client_order_id, symbol, order_side, quantity, entry_price, market_price,
                    stop_loss_price, take_profit_price, status, opend_status, message,
                    time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'FILLED', 'FILLED', 'Entry', 'DAY', ?, 'AGENT_PIPELINE', '2026-12-09T10:00:00Z')
                """,
                ("cycle-1", f"oid-{symbol}-{side}-{trading_mode}", f"cid-{symbol}-{side}-{trading_mode}", symbol, side, qty, entry_price, entry_price, sl, tp, trading_mode),
            )
            conn.commit()

    def _get_exit_orders(self, symbol, side="SELL"):
        with self.pipeline._get_connection() as conn:
            return conn.execute(
                "SELECT order_id, status, quantity, entry_price, message, source FROM paper_orders WHERE symbol = ? AND order_side = ? ORDER BY id ASC",
                (symbol, side),
            ).fetchall()

    def test_regression_day_time_exit_skips_identical_submitted_order(self):
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.BOW", "qty": 2, "cost_price": 34.27}]
        self._insert_entry_order("US.BOW", side="BUY", qty=2, entry_price=34.27, sl=33.00, tp=36.00, trading_mode="DAY")

        exits1 = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.BOW": 34.05},
            atrs={"US.BOW": 1.0},
            now_ny=datetime(2026, 12, 10, 15, 50, 0, tzinfo=NY_TZ),
        )
        exits2 = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.BOW": 34.05},
            atrs={"US.BOW": 1.0},
            now_ny=datetime(2026, 12, 10, 15, 50, 5, tzinfo=NY_TZ),
        )

        self.assertEqual(len(exits1), 1)
        self.assertEqual(exits1[0]["reason"], "EXIT_SENTINEL_DAY_TIME_EXIT")
        self.assertEqual(exits2, [])
        self.assertEqual(len(self.client._orders), 1)

        rows = self._get_exit_orders("US.BOW", "SELL")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "SUBMITTED")

    def test_regression_all_exit_sentinel_reasons_and_short_cover_skip_identical_order(self):
        # 1. STOP_LOSS (LONG)
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.SL", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.SL", side="BUY", qty=10, entry_price=100.0, sl=97.0, tp=110.0, trading_mode="DAY")
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SL": 96.50}, atrs={"US.SL": 2.0}, now_ny=datetime(2026, 12, 10, 11, 0, 0, tzinfo=NY_TZ))
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SL": 96.50}, atrs={"US.SL": 2.0}, now_ny=datetime(2026, 12, 10, 11, 0, 5, tzinfo=NY_TZ))
        self.assertEqual(len(self._get_exit_orders("US.SL", "SELL")), 1)

        # 2. TP1 (LONG) via direct execute_position_exit & evaluate_exit_sentinel
        self.client._positions = [{"code": "US.TP", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.TP", side="BUY", qty=10, entry_price=100.0, sl=97.0, tp=105.0, trading_mode="DAY")
        res_tp1_a = self.pipeline.execute_position_exit(symbol="US.TP", quantity=5, reason="EXIT_SENTINEL_TP1", exit_price=105.50)
        res_tp1_b = self.pipeline.execute_position_exit(symbol="US.TP", quantity=5, reason="EXIT_SENTINEL_TP1", exit_price=105.50)
        self.assertTrue(res_tp1_a["success"])
        self.assertTrue(res_tp1_b.get("skipped"))
        self.assertEqual(len(self._get_exit_orders("US.TP", "SELL")), 1)

        # 3. CHANDELIER_TRAILING (LONG, post-TP1)
        self.client._positions = [{"code": "US.TRL", "qty": 5, "cost_price": 100.0}]
        self._insert_entry_order("US.TRL", side="BUY", qty=10, entry_price=100.0, sl=97.0, tp=105.0, trading_mode="DAY")
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    cycle_id, order_id, client_order_id, symbol, order_side, quantity, entry_price, market_price,
                    stop_loss_price, take_profit_price, status, opend_status, message,
                    time_in_force, trading_mode, source, created_at
                ) VALUES ('cycle-1', 'oid-trl-tp1', 'cid-trl-tp1', 'US.TRL', 'SELL', 5, 105.0, 105.0, 99.0, 110.0, 'FILLED', 'FILLED', 'TP1', 'DAY', 'DAY', 'EXIT_SENTINEL_TP1', '2026-12-09T11:00:00Z')
                """
            )
            conn.commit()
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.TRL": 99.50}, atrs={"US.TRL": 2.0}, now_ny=datetime(2026, 12, 10, 12, 0, 0, tzinfo=NY_TZ))
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.TRL": 99.50}, atrs={"US.TRL": 2.0}, now_ny=datetime(2026, 12, 10, 12, 0, 5, tzinfo=NY_TZ))
        trl_orders = [r for r in self._get_exit_orders("US.TRL", "SELL") if r["status"] == "SUBMITTED"]
        self.assertEqual(len(trl_orders), 1)

        # 4. SWING_VOLATILITY_SURGE (SWING)
        self._set_config("SWING", True)
        self.client._positions = [{"code": "US.SWG", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.SWG", side="BUY", qty=10, entry_price=100.0, sl=90.0, tp=130.0, trading_mode="SWING")
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SWG": 105.50}, atrs={"US.SWG": 2.0}, now_ny=datetime(2026, 12, 10, 12, 0, 0, tzinfo=NY_TZ))
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SWG": 105.50}, atrs={"US.SWG": 2.0}, now_ny=datetime(2026, 12, 10, 12, 0, 5, tzinfo=NY_TZ))
        self.assertEqual(len(self._get_exit_orders("US.SWG", "SELL")), 1)

        # 5. SHORT BUY-to-cover
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.SHRT", "qty": -4, "cost_price": 50.0}]
        self._insert_entry_order("US.SHRT", side="SELL", qty=4, entry_price=50.0, sl=52.0, tp=45.0, trading_mode="DAY")
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SHRT": 52.50}, atrs={"US.SHRT": 1.0}, now_ny=datetime(2026, 12, 10, 12, 30, 0, tzinfo=NY_TZ))
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.SHRT": 52.50}, atrs={"US.SHRT": 1.0}, now_ny=datetime(2026, 12, 10, 12, 30, 5, tzinfo=NY_TZ))
        self.assertEqual(len(self._get_exit_orders("US.SHRT", "BUY")), 1)

    def test_bva_and_branch_price_qty_change_and_cancel_reason(self):
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.BOW", "qty": 2, "cost_price": 34.27}]
        self._insert_entry_order("US.BOW", side="BUY", qty=2, entry_price=34.27, sl=33.00, tp=36.00, trading_mode="DAY")

        # Initial exit at $34.05
        self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.BOW": 34.05},
            atrs={"US.BOW": 1.0},
            now_ny=datetime(2026, 12, 10, 15, 50, 0, tzinfo=NY_TZ),
        )
        # Same price to 2 decimals ($34.054 -> 34.05) -> skipped
        exits_same = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.BOW": 34.054},
            atrs={"US.BOW": 1.0},
            now_ny=datetime(2026, 12, 10, 15, 50, 5, tzinfo=NY_TZ),
        )
        self.assertEqual(exits_same, [])

        # Reprice to $33.90 -> cancels old order with automated reason, places new order
        exits_reprice = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.BOW": 33.90},
            atrs={"US.BOW": 1.0},
            now_ny=datetime(2026, 12, 10, 15, 50, 10, tzinfo=NY_TZ),
        )
        self.assertEqual(len(exits_reprice), 1)
        rows = self._get_exit_orders("US.BOW", "SELL")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["status"], "CANCELLED")
        self.assertIn("Auto-cancelled by position exit (EXIT_SENTINEL_DAY_TIME_EXIT)", rows[0]["message"])
        self.assertNotIn("Cancelled by user via dashboard", rows[0]["message"])
        self.assertEqual(rows[1]["status"], "SUBMITTED")
        self.assertAlmostEqual(rows[1]["entry_price"], 33.90, places=2)

        # Dashboard cancel (cancel_reason=None) still records "Cancelled by user via dashboard"
        dash_cancel = self.pipeline.cancel_paper_order(rows[1]["order_id"])
        self.assertTrue(dash_cancel["success"])
        rows_after = self._get_exit_orders("US.BOW", "SELL")
        self.assertEqual(rows_after[1]["status"], "CANCELLED")
        self.assertEqual(rows_after[1]["message"], "Cancelled by user via dashboard")

    def test_e2e_multi_tick_exit_sentinel_sequence(self):
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.BOW", "qty": 2, "cost_price": 34.27}]
        self._insert_entry_order("US.BOW", side="BUY", qty=2, entry_price=34.27, sl=33.00, tp=36.00, trading_mode="DAY")

        # Ticks 1-3 at $34.05: only 1 SUBMITTED order placed
        for sec in (0, 5, 10):
            self.pipeline.evaluate_exit_sentinel(
                mock_market_prices={"US.BOW": 34.05},
                atrs={"US.BOW": 1.0},
                now_ny=datetime(2026, 12, 10, 15, 50, sec, tzinfo=NY_TZ),
            )
        rows = self._get_exit_orders("US.BOW", "SELL")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "SUBMITTED")

        # Tick 4 qty changes to 3 shares at $34.05 -> old order auto-cancelled, new 3-share order placed
        self.client._positions = [{"code": "US.BOW", "qty": 3, "cost_price": 34.27}]
        self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.BOW": 34.05},
            atrs={"US.BOW": 1.0},
            now_ny=datetime(2026, 12, 10, 15, 50, 15, tzinfo=NY_TZ),
        )
        rows = self._get_exit_orders("US.BOW", "SELL")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["status"], "CANCELLED")
        self.assertIn("Auto-cancelled by position exit", rows[0]["message"])
        self.assertEqual(rows[1]["status"], "SUBMITTED")
        self.assertEqual(rows[1]["quantity"], 3)


if __name__ == "__main__":
    unittest.main()
