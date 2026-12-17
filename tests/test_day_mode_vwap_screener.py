"""Unit tests for DAY mode 52W-high bypass and intraday VWAP/EMA/PDH/PDL indicators."""

import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline, compute_intraday_indicators
from bridge.src.config import BridgeConfig
from screener.src.cloud_screener import CloudScreener
from screener.src.quota_tracker import QuotaTracker
from screener.src.schemas import FunnelStageMetrics

NY_TZ = ZoneInfo("America/New_York")


class TestDayModeVwapScreener(unittest.TestCase):
    def test_day_mode_admits_beaten_down_in_play_counter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs_day = CloudScreener(quota_tracker=tracker, output_file=tmp / "w_day.json", trading_mode="DAY")
            cifr_like = {
                "symbol": "US.CIFR",
                "name": "Cipher Digital",
                "price": 7.53,
                "market_cap": 3_434_147_475.0,
                "adv_20": 49_300_689.0,
                "change_pct": 14.2,
                "rvol_15m": 2.80,
                "price_to_52w_high": -0.7502,
                "dist_52w": -0.7502,
                "high": 8.09,
                "low": 6.87,
                "open_price": 6.92,
                "exchange": "US_NASDAQ",
            }
            out = cs_day.process_and_save([cifr_like], spy_change_pct=2.85, source="REAL")
            self.assertEqual([s.symbol for s in out.watchlist], ["US.CIFR"])
            self.assertEqual(out.watchlist[0].lane, "MOMENTUM")

    def test_compute_intraday_indicators_vwap_ema_pdh_pdl(self):
        candles = [
            {
                "time": f"2026-12-16 {10 + (i // 4):02d}:{(i % 4) * 15:02d}:00",
                "open": 6.00 + i * 0.02,
                "high": 6.10 + i * 0.02,
                "low": 5.95 + i * 0.02,
                "close": 6.05 + i * 0.02,
                "volume": 1000,
            }
            for i in range(18)
        ] + [
            {"time": "2026-12-16 15:30:00", "open": 6.40, "high": 6.80, "low": 6.30, "close": 6.60, "volume": 1000},
            {"time": "2026-12-16 15:45:00", "open": 6.60, "high": 6.70, "low": 6.50, "close": 6.59, "volume": 1200},
            {"time": "2026-12-17 09:30:00", "open": 6.90, "high": 7.20, "low": 6.85, "close": 7.10, "volume": 2000},
            {"time": "2026-12-17 09:45:00", "open": 7.10, "high": 7.50, "low": 7.05, "close": 7.40, "volume": 3000},
            {"time": "2026-12-17 10:00:00", "open": 7.40, "high": 7.60, "low": 7.30, "close": 7.55, "volume": 2500},
        ]
        ind = compute_intraday_indicators(candles)
        self.assertEqual(ind["pdh"], 6.8)
        self.assertEqual(ind["pdl"], 5.95)
        self.assertIsNotNone(ind["vwap"])
        self.assertGreater(ind["vwap"], 7.0)
        self.assertLess(ind["vwap"], 7.6)
        self.assertIsNotNone(ind["ema9"])
        self.assertIsNotNone(ind["ema20"])
        self.assertGreater(ind["ema9"], ind["ema20"])

    def test_tariq_day_mode_includes_intraday_levels(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_shared = BridgeConfig.SHARED_DATA_DIR
            BridgeConfig.SHARED_DATA_DIR = Path(tmpdir)
            try:
                config_db = Path(tmpdir) / "screener_config.sqlite"
                with sqlite3.connect(str(config_db)) as conn:
                    conn.execute(
                        "CREATE TABLE screener_config (id INTEGER PRIMARY KEY, trading_mode TEXT NOT NULL, trading_enabled INTEGER NOT NULL DEFAULT 1, mode_exit_enforcement_enabled INTEGER NOT NULL DEFAULT 0, pause_buying INTEGER NOT NULL DEFAULT 0)"
                    )
                    conn.execute("INSERT INTO screener_config VALUES (1, 'DAY', 1, 0, 0)")
                    conn.commit()

                pipeline = AgentPipeline(db_path=Path(tmpdir) / "pipeline.sqlite")
                candles = [
                    {"time": f"2026-12-17 09:{30 + i:02d}:00", "open": 7.0 + i * 0.05, "high": 7.1 + i * 0.05, "low": 6.95 + i * 0.05, "close": 7.05 + i * 0.05, "volume": 1000 + i * 100}
                    for i in range(10)
                ]
                res = pipeline.evaluate_tariq_technical(
                    {
                        "symbol": "US.CIFR",
                        "price": 7.50,
                        "lane": "MOMENTUM",
                        "lane_score": 85.0,
                        "rs_spy": 2.0,
                        "candles": candles,
                    },
                    trading_mode="DAY",
                    now_ny=datetime(2026, 12, 17, 10, 0, tzinfo=NY_TZ),
                )
                self.assertIsNotNone(res["vwap"])
                self.assertIsNotNone(res["ema9"])
                self.assertIsNotNone(res["ema20"])
                self.assertIn("VWAP=", res["notes"])
                self.assertTrue(res["passed"])
            finally:
                BridgeConfig.SHARED_DATA_DIR = orig_shared


if __name__ == "__main__":
    unittest.main()
