"""BVA tests for unified L0->L1 scan_interval_seconds and bridge config."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from bridge.src.config import BridgeConfig
from screener.src.config import ScreenerConfig


class TestUnifiedScanIntervalBVA(unittest.TestCase):
    def _create_db(self, db_path: Path, scan_interval: int) -> None:
        conn = sqlite3.connect(str(db_path))
        conn.execute("""
            CREATE TABLE screener_config (
                id INTEGER PRIMARY KEY,
                min_price REAL,
                min_market_cap REAL,
                min_volume REAL,
                min_rvol REAL,
                max_rvol REAL,
                max_candidates_per_lane INTEGER,
                max_cloud_results INTEGER,
                scan_interval_seconds INTEGER
            )
        """)
        conn.execute(
            "INSERT INTO screener_config VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.5, 20.0, 5, 1000, ?)",
            (scan_interval,),
        )
        conn.commit()
        conn.close()

    def test_screener_load_active_config_scan_interval_bva(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "screener_config.sqlite"
            self._create_db(db_path, 120)

            orig_path = ScreenerConfig.CONFIG_DB_PATH
            orig_iv = ScreenerConfig.SCAN_INTERVAL_SECONDS
            try:
                ScreenerConfig.CONFIG_DB_PATH = db_path
                ScreenerConfig.SCAN_INTERVAL_SECONDS = 300

                cfg = ScreenerConfig.load_active_config()
                self.assertEqual(cfg["scan_interval_seconds"], 120)
                self.assertEqual(ScreenerConfig.SCAN_INTERVAL_SECONDS, 120)

                # Lower & upper valid boundaries accepted
                for valid_val in (60, 3600):
                    conn = sqlite3.connect(str(db_path))
                    conn.execute("UPDATE screener_config SET scan_interval_seconds = ? WHERE id = 1", (valid_val,))
                    conn.commit()
                    conn.close()
                    self.assertEqual(ScreenerConfig.load_active_config()["scan_interval_seconds"], valid_val)

                # Out-of-bounds values rejected (keep last valid 3600)
                for invalid_val in (59, 3601):
                    conn = sqlite3.connect(str(db_path))
                    conn.execute("UPDATE screener_config SET scan_interval_seconds = ? WHERE id = 1", (invalid_val,))
                    conn.commit()
                    conn.close()
                    self.assertEqual(ScreenerConfig.load_active_config()["scan_interval_seconds"], 3600)
            finally:
                ScreenerConfig.CONFIG_DB_PATH = orig_path
                ScreenerConfig.SCAN_INTERVAL_SECONDS = orig_iv

    def test_bridge_get_scan_interval_seconds_clamps_bva(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "screener_config.sqlite"
            self._create_db(db_path, 180)

            orig_dir = BridgeConfig.SHARED_DATA_DIR
            try:
                BridgeConfig.SHARED_DATA_DIR = tmp
                self.assertEqual(BridgeConfig.get_scan_interval_seconds(), 180)

                for raw_val, expected in ((10, 60), (60, 60), (3600, 3600), (5000, 3600)):
                    conn = sqlite3.connect(str(db_path))
                    conn.execute("UPDATE screener_config SET scan_interval_seconds = ? WHERE id = 1", (raw_val,))
                    conn.commit()
                    conn.close()
                    self.assertEqual(BridgeConfig.get_scan_interval_seconds(), expected)
            finally:
                BridgeConfig.SHARED_DATA_DIR = orig_dir


if __name__ == "__main__":
    unittest.main()
