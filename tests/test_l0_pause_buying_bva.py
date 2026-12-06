"""
BVA & Branch Coverage Test Suite for Disabling L0 Screener When Pause Buying Is Active (HOM-532).
Tests ScreenerConfig.load_active_config(), screener.src.main.run_daemon(), and Bridge L4 continuity.
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.config import BridgeConfig
from bridge.src.agent_pipeline import AgentPipeline
from screener.src.config import ScreenerConfig
import screener.src.main as screener_main


def _create_screener_db(
    db_path: Path,
    pause_buying=0,
    trading_enabled: int = 1,
    include_pause_col: bool = True,
):
    conn = sqlite3.connect(str(db_path))
    if include_pause_col:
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
                pause_buying INTEGER DEFAULT 0,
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
            ) VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.5, 20.0, 5, 100000.0, ?, 'DAY', ?)
            """,
            (pause_buying, trading_enabled),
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


class TestL0PauseBuyingBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.shared_dir = Path(self.tmp_dir.name)
        self.config_db_path = self.shared_dir / "screener_config.sqlite"
        self.quota_db_path = self.shared_dir / "quota_tracker.sqlite"
        self.watchlist_path = self.shared_dir / "watchlist.json"
        self.activity_db_path = self.shared_dir / "agent_activity.sqlite"

        self.orig_bridge_shared = BridgeConfig.SHARED_DATA_DIR
        self.orig_screener_shared = ScreenerConfig.SHARED_DATA_DIR
        self.orig_screener_db = ScreenerConfig.CONFIG_DB_PATH
        self.orig_quota_db = ScreenerConfig.QUOTA_DB_PATH
        self.orig_watchlist = ScreenerConfig.WATCHLIST_PATH
        self.orig_interval = ScreenerConfig.SCAN_INTERVAL_SECONDS

        BridgeConfig.SHARED_DATA_DIR = self.shared_dir
        ScreenerConfig.SHARED_DATA_DIR = self.shared_dir
        ScreenerConfig.CONFIG_DB_PATH = self.config_db_path
        ScreenerConfig.QUOTA_DB_PATH = self.quota_db_path
        ScreenerConfig.WATCHLIST_PATH = self.watchlist_path
        ScreenerConfig.SCAN_INTERVAL_SECONDS = 1
        ScreenerConfig.reset_to_defaults()

    def tearDown(self):
        BridgeConfig.SHARED_DATA_DIR = self.orig_bridge_shared
        ScreenerConfig.SHARED_DATA_DIR = self.orig_screener_shared
        ScreenerConfig.CONFIG_DB_PATH = self.orig_screener_db
        ScreenerConfig.QUOTA_DB_PATH = self.orig_quota_db
        ScreenerConfig.WATCHLIST_PATH = self.orig_watchlist
        ScreenerConfig.SCAN_INTERVAL_SECONDS = self.orig_interval
        ScreenerConfig.reset_to_defaults()
        screener_main.running = True
        self.tmp_dir.cleanup()

    def test_bva_screener_config_pause_buying_values(self):
        """BVA: missing DB, missing column, 0, 1, None, and invalid string for pause_buying."""
        # Missing DB -> False
        cfg_missing = ScreenerConfig.load_active_config()
        self.assertFalse(cfg_missing["pause_buying"])

        # Missing column -> False
        _create_screener_db(self.config_db_path, include_pause_col=False)
        cfg_no_col = ScreenerConfig.load_active_config()
        self.assertFalse(cfg_no_col["pause_buying"])

        # pause_buying = 1 -> True
        self.config_db_path.unlink()
        _create_screener_db(self.config_db_path, pause_buying=1, trading_enabled=1)
        cfg_paused = ScreenerConfig.load_active_config()
        self.assertTrue(cfg_paused["pause_buying"])

        # pause_buying = 0 -> False
        self.config_db_path.unlink()
        _create_screener_db(self.config_db_path, pause_buying=0, trading_enabled=1)
        cfg_active = ScreenerConfig.load_active_config()
        self.assertFalse(cfg_active["pause_buying"])

        # pause_buying = None -> keeps False after reset
        ScreenerConfig.reset_to_defaults()
        self.config_db_path.unlink()
        _create_screener_db(self.config_db_path, pause_buying=None, trading_enabled=1)
        cfg_none = ScreenerConfig.load_active_config()
        self.assertFalse(cfg_none["pause_buying"])

        # pause_buying = 'invalid' -> keeps False safely
        ScreenerConfig.reset_to_defaults()
        self.config_db_path.unlink()
        _create_screener_db(self.config_db_path, pause_buying="invalid", trading_enabled=1)
        cfg_invalid = ScreenerConfig.load_active_config()
        self.assertFalse(cfg_invalid["pause_buying"])

    def test_run_daemon_skips_scan_when_pause_buying_active(self):
        """When trading_enabled=True and pause_buying=True, L0 daemon skips scan and watchlist generation."""
        _create_screener_db(self.config_db_path, pause_buying=1, trading_enabled=1)
        screener_main.running = True

        def stop_on_sleep(_sec):
            screener_main.running = False

        with patch.object(screener_main, "fetch_market_universe") as mock_fetch, \
             patch.object(screener_main.CloudScreener, "process_and_save") as mock_process, \
             patch.object(screener_main.time, "sleep", side_effect=stop_on_sleep):
            screener_main.main()

        mock_fetch.assert_not_called()
        mock_process.assert_not_called()
        self.assertFalse(self.watchlist_path.exists())

    def test_run_daemon_scans_normally_when_pause_buying_inactive(self):
        """When trading_enabled=True and pause_buying=False, L0 daemon executes scan cycle."""
        _create_screener_db(self.config_db_path, pause_buying=0, trading_enabled=1)
        screener_main.running = True

        def stop_after_cycle(_sec):
            screener_main.running = False

        mock_output = MagicMock()
        mock_output.source = "MOCK"
        mock_output.market_status = "CLOSED"
        mock_output.funnel.cloud_raw_returned = 0
        mock_output.funnel.otc_filtered_count = 0
        mock_output.funnel.stage0_passed = 0
        mock_output.funnel.momentum_candidates = 0
        mock_output.funnel.setup_candidates = 0
        mock_output.funnel.final_watchlist_count = 0

        with patch.object(screener_main, "fetch_market_universe", return_value=([], 0.0, "MOCK", None, 0)) as mock_fetch, \
             patch.object(screener_main, "determine_market_status", return_value=("CLOSED", False)), \
             patch.object(screener_main.CloudScreener, "process_and_save", return_value=mock_output) as mock_process, \
             patch.object(screener_main.time, "sleep", side_effect=stop_after_cycle):
            screener_main.main()

        mock_fetch.assert_called_once()
        mock_process.assert_called_once()

    def test_bridge_l4_monitoring_remains_active_during_pause_buying(self):
        """When pause_buying=True and trading_enabled=True, Bridge L4 portfolio monitoring still runs."""
        _create_screener_db(self.config_db_path, pause_buying=1, trading_enabled=1)
        mock_moomoo = MagicMock()
        mock_moomoo.trd_env = "SIMULATE"
        mock_moomoo.is_connected.return_value = True
        mock_moomoo.get_connection_status.return_value = "CONNECTED"
        mock_moomoo.get_account_equity.return_value = 100000.0
        mock_moomoo.query_positions.return_value = []

        pipeline = AgentPipeline(db_path=self.activity_db_path, moomoo_client=mock_moomoo)
        try:
            self.assertTrue(pipeline.get_pause_buying_status())
            self.assertTrue(pipeline.get_trading_enabled_status())
            res = pipeline.run_simulation_cycle(
                candidates=[{"symbol": "US.AAPL", "price": 150.0, "adv_20": 5_000_000.0}],
                force_simulation=True,
                mock_market_window=True,
            )
            self.assertNotEqual(res.get("status"), "TRADING_DISABLED")
            self.assertEqual(res.get("orders_submitted", 0), 0)
            mock_moomoo.submit_order.assert_not_called()
            sentinel_res = pipeline.evaluate_exit_sentinel(mock_market_prices={"US.AAPL": 100.0})
            self.assertIsInstance(sentinel_res, list)
        finally:
            pipeline.close()


if __name__ == "__main__":
    unittest.main()
