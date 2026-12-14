"""BVA tests for HOM-734: max_buying_power minimum floor lowered from $500.00 to $50.00."""

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from screener.src.config import ScreenerConfig


class TestMaxBuyingPowerFloorBVA(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="test_mbp_floor_"))
        self.db_path = self.temp_dir / "screener_config.sqlite"
        self.orig_screener_path = ScreenerConfig.CONFIG_DB_PATH
        self.orig_bridge_dir = BridgeConfig.SHARED_DATA_DIR
        self.orig_screener_mbp = ScreenerConfig.MAX_BUYING_POWER

        ScreenerConfig.CONFIG_DB_PATH = self.db_path
        BridgeConfig.SHARED_DATA_DIR = self.temp_dir
        ScreenerConfig.MAX_BUYING_POWER = 100000.0

    def tearDown(self):
        ScreenerConfig.CONFIG_DB_PATH = self.orig_screener_path
        BridgeConfig.SHARED_DATA_DIR = self.orig_bridge_dir
        ScreenerConfig.MAX_BUYING_POWER = self.orig_screener_mbp
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _seed_db(self, max_buying_power: float, with_check_floor: float = 50.0):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                min_price REAL NOT NULL CHECK (min_price >= 1.0),
                min_market_cap REAL NOT NULL CHECK (min_market_cap >= 10000000.0),
                min_volume REAL NOT NULL CHECK (min_volume >= 50000.0),
                min_rvol REAL NOT NULL CHECK (min_rvol >= 0.0),
                max_rvol REAL NOT NULL CHECK (max_rvol >= min_rvol),
                max_candidates_per_lane INTEGER NOT NULL DEFAULT 5 CHECK (max_candidates_per_lane >= 1 AND max_candidates_per_lane <= 20),
                max_buying_power REAL NOT NULL DEFAULT 100000.0 CHECK (max_buying_power >= {with_check_floor}),
                agent_orders_per_page INTEGER NOT NULL DEFAULT 10 CHECK (agent_orders_per_page IN (5, 10, 25, 50)),
                pause_buying INTEGER NOT NULL DEFAULT 0 CHECK (pause_buying IN (0, 1)),
                trading_mode TEXT NOT NULL DEFAULT 'DAY' CHECK (trading_mode IN ('DAY', 'SWING')),
                updated_at TEXT NOT NULL,
                updated_by TEXT NOT NULL
            );
            """
        )
        conn.execute("DELETE FROM screener_config")
        conn.execute(
            """
            INSERT INTO screener_config (
                id, min_price, min_market_cap, min_volume, min_rvol, max_rvol,
                max_candidates_per_lane, max_buying_power, agent_orders_per_page,
                pause_buying, trading_mode, updated_at, updated_by
            ) VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.50, 20.00, 5, ?, 10, 0, 'DAY', '2026-12-14T00:00:00Z', 'test')
            """,
            (max_buying_power,),
        )
        conn.commit()
        conn.close()

    def _make_pipeline(self) -> AgentPipeline:
        pipeline = AgentPipeline.__new__(AgentPipeline)
        pipeline.logger = MagicMock()
        return pipeline

    def test_screener_config_accepts_exact_floor_50(self):
        self._seed_db(50.0, with_check_floor=50.0)
        ScreenerConfig.load_active_config()
        self.assertEqual(ScreenerConfig.MAX_BUYING_POWER, 50.0)

    def test_screener_config_rejects_below_floor_49_99(self):
        self._seed_db(49.99, with_check_floor=0.0)
        ScreenerConfig.MAX_BUYING_POWER = 100000.0
        ScreenerConfig.load_active_config()
        self.assertEqual(ScreenerConfig.MAX_BUYING_POWER, 100000.0)

    def test_agent_pipeline_accepts_exact_floor_50(self):
        self._seed_db(50.0, with_check_floor=50.0)
        pipeline = self._make_pipeline()
        self.assertEqual(pipeline.get_max_buying_power_limit(), 50.0)

    def test_agent_pipeline_rejects_below_floor_49_99(self):
        self._seed_db(49.99, with_check_floor=0.0)
        pipeline = self._make_pipeline()
        self.assertEqual(pipeline.get_max_buying_power_limit(), 100000.0)

    def test_agent_pipeline_accepts_default_100000(self):
        self._seed_db(100000.0, with_check_floor=50.0)
        pipeline = self._make_pipeline()
        self.assertEqual(pipeline.get_max_buying_power_limit(), 100000.0)


if __name__ == "__main__":
    unittest.main()
