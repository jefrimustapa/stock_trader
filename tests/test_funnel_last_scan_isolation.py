import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from pydantic import ValidationError

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from screener.src.cloud_screener import CloudScreener
from screener.src.config import ScreenerConfig
from screener.src.schemas import FunnelStageMetrics


class TestFunnelLastScanIsolation(unittest.TestCase):
    def setUp(self):
        self._orig_max_lane = ScreenerConfig.MAX_CANDIDATES_PER_LANE
        self._orig_max_cloud = ScreenerConfig.MAX_CLOUD_RESULTS
        self._orig_min_price = ScreenerConfig.CLOUD_MIN_PRICE
        self._orig_min_cap = ScreenerConfig.CLOUD_MIN_MARKET_CAP
        self._orig_min_adv = ScreenerConfig.CLOUD_MIN_ADV20
        self._orig_min_rvol = ScreenerConfig.MOM_MIN_RVOL
        self._orig_max_rvol = ScreenerConfig.MOM_MAX_RVOL

    def tearDown(self):
        ScreenerConfig.MAX_CANDIDATES_PER_LANE = self._orig_max_lane
        ScreenerConfig.MAX_CLOUD_RESULTS = self._orig_max_cloud
        ScreenerConfig.CLOUD_MIN_PRICE = self._orig_min_price
        ScreenerConfig.CLOUD_MIN_MARKET_CAP = self._orig_min_cap
        ScreenerConfig.CLOUD_MIN_ADV20 = self._orig_min_adv
        ScreenerConfig.MOM_MIN_RVOL = self._orig_min_rvol
        ScreenerConfig.MOM_MAX_RVOL = self._orig_max_rvol

    def test_funnel_stage_metrics_bva(self):
        # Legacy watchlist.json (None fields)
        legacy = FunnelStageMetrics()
        self.assertIsNone(legacy.max_candidates_per_lane)
        self.assertIsNone(legacy.min_price)

        # Min boundary
        min_m = FunnelStageMetrics(
            trading_mode="DAY",
            max_candidates_per_lane=1,
            min_price=0.0,
            min_market_cap=0.0,
            min_volume=0.0,
            min_rvol=0.0,
            max_rvol=0.0,
        )
        self.assertEqual(min_m.max_candidates_per_lane, 1)

        # Max boundary
        max_m = FunnelStageMetrics(trading_mode="SWING", max_candidates_per_lane=20)
        self.assertEqual(max_m.max_candidates_per_lane, 20)

        # Invalid below min
        with self.assertRaises(ValidationError):
            FunnelStageMetrics(max_candidates_per_lane=0)
        with self.assertRaises(ValidationError):
            FunnelStageMetrics(min_price=-1.0)

    def test_process_and_save_snapshots_scan_config(self):
        ScreenerConfig.MAX_CANDIDATES_PER_LANE = 3
        ScreenerConfig.MAX_CLOUD_RESULTS = 800
        ScreenerConfig.CLOUD_MIN_PRICE = 12.5
        ScreenerConfig.CLOUD_MIN_MARKET_CAP = 1_500_000_000.0
        ScreenerConfig.CLOUD_MIN_ADV20 = 750_000.0
        ScreenerConfig.MOM_MIN_RVOL = 1.5
        ScreenerConfig.MOM_MAX_RVOL = 15.0

        quota_tracker = MagicMock()
        quota_tracker.get_quota_summary.return_value = {
            "kline_30d_used": 0,
            "kline_30d_remaining": 1000,
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "watchlist.json"
            screener = CloudScreener(quota_tracker=quota_tracker, output_file=out_path, trading_mode="DAY")
            screener.process_and_save(
                raw_stocks=[],
                spy_change_pct=0.0,
                source="OPEND_UNAVAILABLE",
            )

            # Mutate live ScreenerConfig after scan completes
            ScreenerConfig.MAX_CANDIDATES_PER_LANE = 9
            ScreenerConfig.CLOUD_MIN_PRICE = 50.0

            saved = json.loads(out_path.read_text(encoding="utf-8"))
            funnel = saved["funnel"]
            self.assertEqual(funnel["trading_mode"], "DAY")
            self.assertEqual(funnel["cloud_max_results"], 800)
            self.assertEqual(funnel["max_candidates_per_lane"], 3)
            self.assertEqual(funnel["min_price"], 12.5)
            self.assertEqual(funnel["min_market_cap"], 1_500_000_000.0)
            self.assertEqual(funnel["min_volume"], 750_000.0)
            self.assertEqual(funnel["min_rvol"], 1.5)
            self.assertEqual(funnel["max_rvol"], 15.0)


if __name__ == "__main__":
    unittest.main()
