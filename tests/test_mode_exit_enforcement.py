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
    def __init__(self, positions=None):
        self._positions = positions or []
        self._orders = []
        self._quotes = {}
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
        record["status"] = "FILLED"
        self._orders.append(record)
        return {"status": "FILLED", "order_id": order_id, "message": "Filled"}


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
        # Even at 15:45 NY in DAY mode, when toggle is False, no time-exit occurs
        self._set_config("DAY", False)
        self.client._positions = [{"code": "US.AAPL", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.AAPL", sl=97.0, tp=0.0, trading_mode="DAY")
        exits = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.AAPL": 101.0},
            atrs={"US.AAPL": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 45, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(exits, [])

        # In SWING mode with toggle False, >2.5x ATR surge does NOT exit and R:R fallback remains 1.5x (TP1 = 104.50)
        self._set_config("SWING", False)
        self.client._positions = [{"code": "US.MSFT", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.MSFT", sl=97.0, tp=0.0, trading_mode="SWING")
        # 104.50 hits 1.5x R:R TP1 (not 3.0x R:R = 109.00)
        exits_tp = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.MSFT": 105.50},
            atrs={"US.MSFT": 2.0},
            now_ny=datetime(2026, 12, 9, 14, 0, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(len(exits_tp), 1)
        self.assertEqual(exits_tp[0]["reason"], "EXIT_SENTINEL_TP1")

    def test_day_time_exit_bva_154459_vs_154500(self):
        self._set_config("DAY", True)
        self.client._positions = [{"code": "US.NVDA", "qty": 10, "cost_price": 100.0}]
        self._insert_entry_order("US.NVDA", sl=97.0, tp=105.0, trading_mode="DAY")

        # 15:44:59 NY -> NO time-exit
        exits_before = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.NVDA": 101.0},
            atrs={"US.NVDA": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 44, 59, tzinfo=NY_TZ),
        )
        self.assertEqual(exits_before, [])

        # 15:45:00 NY -> Mandatory DAY EOD time-exit triggered
        exits_at = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.NVDA": 101.0},
            atrs={"US.NVDA": 2.0},
            now_ny=datetime(2026, 12, 9, 15, 45, 0, tzinfo=NY_TZ),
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


if __name__ == "__main__":
    unittest.main()
