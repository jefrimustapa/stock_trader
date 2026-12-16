import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from bridge.src.agent_pipeline import AgentPipeline

NY_TZ = ZoneInfo("America/New_York")


class TestOffHoursKlineGuardBVA(unittest.TestCase):
    """BVA and branch coverage for L1 Tariq off-hours K-line guard (HOM-843)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.pipeline = AgentPipeline(db_path=Path(self.temp_dir.name) / "pipeline.sqlite")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _mock_client(self, is_open: bool = True, raw_state: str = "MORNING"):
        client = MagicMock()
        client.is_connected.return_value = True
        client.get_us_market_status.return_value = {
            "is_open": is_open,
            "raw_state": raw_state,
        }
        client.get_history_kline.return_value = {
            "status": "OK",
            "candles": [{"time": "2026-12-14", "close": 150.0, "high": 155.0, "low": 145.0, "volume": 1000} for _ in range(10)],
        }
        return client

    def test_bva_trading_hours_boundaries(self):
        """BVA: 09:29:59 (closed), 09:30:00 (open), 15:59:59 (open), 16:00:00 (closed), Saturday (closed)."""
        client = self._mock_client(is_open=True, raw_state="MORNING")
        self.pipeline.moomoo_client = client
        cand = {"symbol": "US.AAPL", "price": 150.0, "lane": "SETUP"}

        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            # 09:29:59 ET Monday -> off-hours
            res_pre = self.pipeline.evaluate_tariq_technical(cand, now_ny=datetime(2026, 12, 14, 9, 29, 59, tzinfo=NY_TZ))
            self.assertEqual(res_pre["data_source"], "OFF_HOURS_KLINE_SKIPPED")
            client.get_history_kline.assert_not_called()

            # 09:30:00 ET Monday -> open
            res_open = self.pipeline.evaluate_tariq_technical(cand, now_ny=datetime(2026, 12, 14, 9, 30, 0, tzinfo=NY_TZ))
            self.assertEqual(res_open["data_source"], "MOOMOO_KLINE_REAL")
            client.get_history_kline.assert_called_once()

            client.reset_mock()
            # 15:59:59 ET Monday -> open
            res_late = self.pipeline.evaluate_tariq_technical(cand, now_ny=datetime(2026, 12, 14, 15, 59, 59, tzinfo=NY_TZ))
            self.assertEqual(res_late["data_source"], "MOOMOO_KLINE_REAL")
            client.get_history_kline.assert_called_once()

            client.reset_mock()
            # 16:00:00 ET Monday -> off-hours
            res_close = self.pipeline.evaluate_tariq_technical(cand, now_ny=datetime(2026, 12, 14, 16, 0, 0, tzinfo=NY_TZ))
            self.assertEqual(res_close["data_source"], "OFF_HOURS_KLINE_SKIPPED")
            client.get_history_kline.assert_not_called()

            # Saturday 11:00:00 ET -> weekend off-hours
            res_wknd = self.pipeline.evaluate_tariq_technical(cand, now_ny=datetime(2026, 12, 12, 11, 0, 0, tzinfo=NY_TZ))
            self.assertEqual(res_wknd["data_source"], "OFF_HOURS_KLINE_SKIPPED")
            client.get_history_kline.assert_not_called()

    def test_holiday_or_closed_broker_state_skips_kline_even_during_day(self):
        """Branch: OpenD market_status is_open=False (e.g. holiday) skips K-line even at 11:00 ET."""
        client = self._mock_client(is_open=False, raw_state="CLOSED")
        self.pipeline.moomoo_client = client
        cand = {"symbol": "US.NVDA", "price": 130.0, "lane": "MOMENTUM", "is_held": True}

        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            res = self.pipeline.evaluate_tariq_technical(cand, now_ny=datetime(2026, 12, 14, 11, 0, 0, tzinfo=NY_TZ))
            self.assertEqual(res["data_source"], "OFF_HOURS_KLINE_SKIPPED")
            client.get_history_kline.assert_not_called()

    def test_held_position_also_skips_kline_outside_trading_hours(self):
        """Branch: Held positions skip K-line outside trading hours because Rule 6 blocks SELLs too."""
        client = self._mock_client(is_open=False, raw_state="AFTER_HOURS_BEGIN")
        self.pipeline.moomoo_client = client
        cand_held = {"symbol": "US.MSFT", "price": 400.0, "lane": "SETUP", "is_held": True}

        with patch.object(self.pipeline, "get_pause_buying_status", return_value=True):
            res = self.pipeline.evaluate_tariq_technical(cand_held, now_ny=datetime(2026, 12, 14, 18, 0, 0, tzinfo=NY_TZ))
            self.assertEqual(res["data_source"], "OFF_HOURS_KLINE_SKIPPED")
            client.get_history_kline.assert_not_called()


if __name__ == "__main__":
    unittest.main()
