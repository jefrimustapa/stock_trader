"""
BVA & Regression Test Suite for Master Trading On/Off Toggle (HOM-523).
Tests L0 screener config, L1-L4 agent pipeline, exit sentinel, and trade routes.
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.config import BridgeConfig
from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.main import app
from screener.src.config import ScreenerConfig


def _create_screener_db(db_path: Path, trading_enabled: int = 1, include_column: bool = True):
    conn = sqlite3.connect(str(db_path))
    if include_column:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY,
                min_price REAL NOT NULL,
                min_market_cap REAL NOT NULL,
                min_volume REAL NOT NULL,
                min_rvol REAL NOT NULL,
                max_rvol REAL NOT NULL,
                max_candidates_per_lane INTEGER NOT NULL DEFAULT 5,
                max_buying_power REAL NOT NULL DEFAULT 100000.0,
                pause_buying INTEGER NOT NULL DEFAULT 0,
                trading_mode TEXT NOT NULL DEFAULT 'DAY',
                trading_enabled INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        conn.execute(
            """
            INSERT INTO screener_config (
                id, min_price, min_market_cap, min_volume, min_rvol, max_rvol,
                max_candidates_per_lane, max_buying_power, pause_buying, trading_mode, trading_enabled
            ) VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.5, 20.0, 5, 100000.0, 0, 'DAY', ?)
            """,
            (trading_enabled,),
        )
    else:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY,
                min_price REAL NOT NULL,
                min_market_cap REAL NOT NULL,
                min_volume REAL NOT NULL,
                min_rvol REAL NOT NULL,
                max_rvol REAL NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO screener_config (id, min_price, min_market_cap, min_volume, min_rvol, max_rvol) VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.5, 20.0)"
        )
    conn.commit()
    conn.close()


class TestTradingToggleBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.shared_dir = Path(self.tmp_dir.name)
        self.config_db_path = self.shared_dir / "screener_config.sqlite"
        self.activity_db_path = self.shared_dir / "agent_activity.sqlite"

        self.orig_bridge_shared = BridgeConfig.SHARED_DATA_DIR
        self.orig_screener_shared = ScreenerConfig.SHARED_DATA_DIR
        self.orig_screener_db = ScreenerConfig.CONFIG_DB_PATH
        self.orig_bridge_token = BridgeConfig.BRIDGE_SERVICE_TOKEN

        BridgeConfig.SHARED_DATA_DIR = self.shared_dir
        BridgeConfig.BRIDGE_SERVICE_TOKEN = "test-service-token-523"
        ScreenerConfig.SHARED_DATA_DIR = self.shared_dir
        ScreenerConfig.CONFIG_DB_PATH = self.config_db_path

        self.mock_moomoo = MagicMock()
        self.mock_moomoo.trd_env = "SIMULATE"
        self.mock_moomoo.is_connected.return_value = True
        self.mock_moomoo.get_connection_status.return_value = "CONNECTED"
        self.mock_moomoo.get_account_equity.return_value = 100000.0
        self.mock_moomoo.query_positions.return_value = []
        self.pipeline = AgentPipeline(db_path=self.activity_db_path, moomoo_client=self.mock_moomoo)

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        BridgeConfig.SHARED_DATA_DIR = self.orig_bridge_shared
        BridgeConfig.BRIDGE_SERVICE_TOKEN = self.orig_bridge_token
        ScreenerConfig.SHARED_DATA_DIR = self.orig_screener_shared
        ScreenerConfig.CONFIG_DB_PATH = self.orig_screener_db
        ScreenerConfig.reset_to_defaults()
        self.tmp_dir.cleanup()

    def test_bva_config_defaults_and_toggle_states(self):
        """BVA: missing DB -> True; missing column -> True; trading_enabled=0 -> False; trading_enabled=1 -> True."""
        self.assertTrue(BridgeConfig.get_trading_enabled())
        cfg_missing = ScreenerConfig.load_active_config()
        self.assertTrue(cfg_missing["trading_enabled"])

        _create_screener_db(self.config_db_path, include_column=False)
        self.assertTrue(BridgeConfig.get_trading_enabled())
        cfg_no_col = ScreenerConfig.load_active_config()
        self.assertTrue(cfg_no_col["trading_enabled"])

        self.config_db_path.unlink()
        _create_screener_db(self.config_db_path, trading_enabled=0, include_column=True)
        self.assertFalse(BridgeConfig.get_trading_enabled())
        self.assertFalse(self.pipeline.get_trading_enabled_status())
        cfg_off = ScreenerConfig.load_active_config()
        self.assertFalse(cfg_off["trading_enabled"])

        conn = sqlite3.connect(str(self.config_db_path))
        conn.execute("UPDATE screener_config SET trading_enabled = 1 WHERE id = 1")
        conn.commit()
        conn.close()
        self.assertTrue(BridgeConfig.get_trading_enabled())
        self.assertTrue(self.pipeline.get_trading_enabled_status())
        cfg_on = ScreenerConfig.load_active_config()
        self.assertTrue(cfg_on["trading_enabled"])

    def test_pipeline_simulation_exit_and_sentinel_blocked_when_off(self):
        """When trading_enabled=0, L1-L4 simulation, position exit, and exit sentinel are all halted."""
        _create_screener_db(self.config_db_path, trading_enabled=0, include_column=True)

        sim_res = self.pipeline.run_simulation_cycle(
            candidates=[{"symbol": "US.AAPL", "price": 150.0, "adv_20": 5_000_000.0}],
            force_simulation=True,
            mock_market_window=True,
        )
        self.assertEqual(sim_res["status"], "TRADING_DISABLED")
        self.assertFalse(sim_res["trading_enabled"])
        self.assertEqual(sim_res["orders_submitted"], 0)
        self.mock_moomoo.submit_order.assert_not_called()

        exit_res = self.pipeline.execute_position_exit(symbol="US.AAPL", quantity=10, reason="AGENT_EARLY_EXIT")
        self.assertFalse(exit_res["success"])
        self.assertTrue(exit_res["trading_disabled"])
        self.mock_moomoo.submit_order.assert_not_called()

        sentinel_res = self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AAPL": 100.0})
        self.assertEqual(sentinel_res, [])
        portfolio_res = self.pipeline.evaluate_portfolio_positions(mock_market_prices={"US.AAPL": 100.0})
        self.assertEqual(portfolio_res, [])

    def test_trade_routes_reject_buy_sell_and_exit_when_off(self):
        """HTTP /api/v1/trade/submit (BUY and SELL) and /exit-request return 403 TRADING_DISABLED when OFF."""
        _create_screener_db(self.config_db_path, trading_enabled=0, include_column=True)
        client = TestClient(app)
        headers = {"X-Service-Token": "test-service-token-523"}

        buy_payload = {
            "symbol": "US.AAPL",
            "order_side": "BUY",
            "quantity": 5,
            "entry_price": 150.0,
            "stop_loss_price": 145.0,
            "client_order_id": "test-buy-off-523",
        }
        res_buy = client.post("/api/v1/trade/submit", json=buy_payload, headers=headers)
        self.assertEqual(res_buy.status_code, 403)
        self.assertEqual(res_buy.json()["detail"]["rule_code"], "TRADING_DISABLED")

        sell_payload = {
            "symbol": "US.AAPL",
            "order_side": "SELL",
            "quantity": 5,
            "entry_price": 150.0,
            "stop_loss_price": 155.0,
            "client_order_id": "test-sell-off-523",
        }
        res_sell = client.post("/api/v1/trade/submit", json=sell_payload, headers=headers)
        self.assertEqual(res_sell.status_code, 403)
        self.assertEqual(res_sell.json()["detail"]["rule_code"], "TRADING_DISABLED")

        res_exit = client.post("/api/v1/trade/exit-request", json={"symbol": "US.AAPL"}, headers=headers)
        self.assertEqual(res_exit.status_code, 403)
        self.assertEqual(res_exit.json()["detail"]["rule_code"], "TRADING_DISABLED")


if __name__ == "__main__":
    unittest.main()
