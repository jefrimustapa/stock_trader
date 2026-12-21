import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from screener.src.cloud_screener import CloudScreener
from screener.src.config import ScreenerConfig
from screener.src.main import FetchMarketUniverseResult, clear_exchange_cache, fetch_market_universe
from screener.src.quota_tracker import QuotaTracker
from screener.src.schemas import FunnelStageMetrics


def _make_candidate(symbol: str, lane: str = "MOMENTUM", score: float = 85.0):
    return {
        "symbol": symbol,
        "name": symbol,
        "price": 25.0,
        "change_pct": 4.2,
        "adv_20": 500_000.0,
        "rs_spy": 2.5,
        "rvol_15m": 2.4,
        "lane": lane,
        "lane_score": score,
        "setup_metrics": None,
        "exchange": "NASDAQ",
        "dist_52w": 2.0,
    }


def _make_raw_stock(symbol: str):
    return {
        "symbol": symbol,
        "name": symbol,
        "price": 25.0,
        "market_cap": 2_000_000_000.0,
        "adv_20": 500_000.0,
        "change_pct": 4.2,
        "rvol_15m": 2.4,
        "price_to_52w_high": 2.0,
        "dist_52w": 2.0,
        "high": 25.5,
        "low": 24.0,
        "open_price": 24.2,
        "change_5min": 0.5,
        "exchange": "NASDAQ",
    }


class TestHom843L0QuotaSyncBVA(unittest.TestCase):
    """
    HOM-843: Regression, BVA, branch coverage, and E2E tests for L0 quota tracking
    and Moomoo OpenD K-line quota synchronization.
    """

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "quota_tracker.sqlite"
        self.output_path = Path(self.temp_dir) / "watchlist.json"
        self.base_time = datetime(2026, 12, 14, 15, 0, 0, tzinfo=timezone.utc)
        self._orig_max_per_lane = ScreenerConfig.MAX_CANDIDATES_PER_LANE

    def tearDown(self):
        ScreenerConfig.MAX_CANDIDATES_PER_LANE = self._orig_max_per_lane
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. Regression Test (must FAIL on old code)
    # ------------------------------------------------------------------
    def test_regression_phantom_100_rows_cleared_and_enrich_does_not_burn_quota(self):
        """
        Old code failure:
        - 100 phantom rows in kline_quota_history caused can_request_symbol() to
          return False and block all new candidates with QUOTA_30D_EXHAUSTED,
          even when OpenD actually had 78 remaining quota.
        - enrich_kline_gate() also called record_symbol_request() and wrote
          new phantom rows into kline_quota_history.
        """
        tracker = QuotaTracker(self.db_path, max_30d_symbols=100)
        for i in range(100):
            tracker.record_symbol_request(f"US.PHANTOM{i:03d}", self.base_time)

        # OpenD reports only 22 used, 78 remaining
        opend_details = [{"code": f"US.REAL{i:02d}"} for i in range(22)]
        tracker.sync_from_opend(
            used_quota=22,
            remain_quota=78,
            detail_list=opend_details,
            current_time=self.base_time,
        )

        ScreenerConfig.MAX_CANDIDATES_PER_LANE = 5
        screener = CloudScreener(tracker, self.output_path, trading_mode="DAY")
        mom = [_make_candidate(f"US.NEWM{i}", lane="MOMENTUM") for i in range(5)]
        setup = [_make_candidate(f"US.NEWS{i}", lane="SETUP") for i in range(5)]
        funnel = FunnelStageMetrics(trading_mode="DAY")

        watchlist = screener.enrich_kline_gate(mom, setup, funnel=funnel)

        self.assertEqual(len(watchlist), 10)
        exhausted = [d for d in funnel.dropped_reasons if d.get("reason") == "QUOTA_30D_EXHAUSTED"]
        self.assertEqual(exhausted, [])

        # Verify enrich_kline_gate did NOT burn any new symbols into SQLite
        with sqlite3.connect(str(self.db_path)) as conn:
            rows = conn.execute("SELECT symbol FROM kline_quota_history").fetchall()
        stored_symbols = {r[0] for r in rows}
        self.assertEqual(stored_symbols, {f"US.REAL{i:02d}" for i in range(22)})
        self.assertEqual(tracker.get_remaining_kline_quota(self.base_time), 78)

    # ------------------------------------------------------------------
    # 2. BVA: remain_quota boundaries (0, 1, 5, 78, 100)
    # ------------------------------------------------------------------
    def test_bva_remain_quota_zero_blocks_uncached_allows_active_opend_symbol(self):
        tracker = QuotaTracker(self.db_path, max_30d_symbols=100)
        tracker.sync_from_opend(
            used_quota=100,
            remain_quota=0,
            detail_list=[{"code": "US.ACTIVE1"}, SimpleNamespace(code="US.ACTIVE2")],
            current_time=self.base_time,
        )

        ScreenerConfig.MAX_CANDIDATES_PER_LANE = 5
        screener = CloudScreener(tracker, self.output_path, trading_mode="DAY")
        mom = [
            _make_candidate("US.ACTIVE1", lane="MOMENTUM"),
            _make_candidate("US.UNCACHED1", lane="MOMENTUM"),
        ]
        setup = [
            _make_candidate("US.ACTIVE2", lane="SETUP"),
            _make_candidate("US.UNCACHED2", lane="SETUP"),
        ]
        funnel = FunnelStageMetrics(trading_mode="DAY")

        watchlist = screener.enrich_kline_gate(mom, setup, funnel=funnel)

        admitted = [w.symbol for w in watchlist]
        self.assertEqual(admitted, ["US.ACTIVE1", "US.ACTIVE2"])
        dropped = [d["symbol"] for d in funnel.dropped_reasons if d["reason"] == "QUOTA_30D_EXHAUSTED"]
        self.assertEqual(set(dropped), {"US.UNCACHED1", "US.UNCACHED2"})

    def test_bva_remain_quota_one_and_partial_budget_across_lanes(self):
        for remain_val, max_lane, expected_admitted in [
            (1, 5, 1),
            (2, 5, 2),
            (5, 5, 5),
            (78, 20, 10),
            (100, 1, 2),
        ]:
            with self.subTest(remain=remain_val, max_per_lane=max_lane):
                db = Path(self.temp_dir) / f"q_{remain_val}_{max_lane}.sqlite"
                tracker = QuotaTracker(db, max_30d_symbols=100)
                tracker.sync_from_opend(
                    used_quota=100 - remain_val,
                    remain_quota=remain_val,
                    detail_list=[],
                    current_time=self.base_time,
                )
                ScreenerConfig.MAX_CANDIDATES_PER_LANE = max_lane
                screener = CloudScreener(tracker, self.output_path, trading_mode="DAY")
                mom = [_make_candidate(f"US.M{i}", lane="MOMENTUM") for i in range(5)]
                setup = [_make_candidate(f"US.S{i}", lane="SETUP") for i in range(5)]
                funnel = FunnelStageMetrics(trading_mode="DAY")

                watchlist = screener.enrich_kline_gate(mom, setup, funnel=funnel)
                self.assertEqual(len(watchlist), expected_admitted)

    # ------------------------------------------------------------------
    # 3. Branch Coverage: legacy filter_stage3, MagicMock tracker, unsynced fallback
    # ------------------------------------------------------------------
    def test_filter_stage3_does_not_burn_quota_and_respects_remaining(self):
        tracker = QuotaTracker(self.db_path, max_30d_symbols=100)
        tracker.sync_from_opend(
            used_quota=98,
            remain_quota=2,
            detail_list=[{"code": "US.CACHED"}],
            current_time=self.base_time,
        )
        screener = CloudScreener(tracker, self.output_path, trading_mode="DAY")
        stage2 = [
            _make_candidate("US.CACHED"),
            _make_candidate("US.NEW1"),
            _make_candidate("US.NEW2"),
            _make_candidate("US.NEW3"),
        ]
        result = screener.filter_stage3(stage2, max_candidates=10)
        self.assertEqual([w.symbol for w in result], ["US.CACHED", "US.NEW1", "US.NEW2"])
        self.assertFalse(tracker.is_symbol_active("US.NEW1", self.base_time))

    def test_mocked_quota_tracker_compatibility(self):
        mock_tracker = MagicMock()
        mock_tracker.can_request_symbol.return_value = True
        ScreenerConfig.MAX_CANDIDATES_PER_LANE = 3
        screener = CloudScreener(mock_tracker, self.output_path, trading_mode="DAY")
        mom = [_make_candidate("US.AAPL", lane="MOMENTUM")]
        watchlist = screener.enrich_kline_gate(mom, [])
        self.assertEqual(len(watchlist), 1)
        mock_tracker.record_symbol_request.assert_not_called()

    def test_unsynced_tracker_falls_back_to_local_sqlite_counts(self):
        tracker = QuotaTracker(self.db_path, max_30d_symbols=5)
        tracker.record_symbol_request("US.A", self.base_time)
        tracker.record_symbol_request("US.B", self.base_time)
        self.assertEqual(tracker.get_remaining_kline_quota(self.base_time), 3)
        self.assertTrue(tracker.can_request_symbol("US.C", self.base_time))

    # ------------------------------------------------------------------
    # 4. E2E Scenario: fetch_market_universe -> sync_from_opend -> process_and_save
    # ------------------------------------------------------------------
    def test_e2e_fetch_market_universe_sync_and_process_and_save(self):
        mock_ctx = MagicMock()
        mock_ctx._status = "READY"
        mock_ctx.get_stock_basicinfo.return_value = (
            0,
            SimpleNamespace(
                empty=False,
                __iter__=lambda s: iter([]),
            ),
        )

        # Build minimal DataFrame-like mocks for basicinfo, SPY snapshot, cloud screen
        import pandas as pd

        clear_exchange_cache()
        basic_df = pd.DataFrame([
            {"code": "US.NVDA", "exchange_type": "US_NASDAQ"},
            {"code": "US.AAPL", "exchange_type": "US_NASDAQ"},
            {"code": "US.MSFT", "exchange_type": "US_NASDAQ"},
        ])
        spy_df = pd.DataFrame([{"change_rate": 0.5}])
        screen_df = pd.DataFrame([
            {
                "code": "US.NVDA", "name": "NVIDIA", "cur_price": 120.0,
                "market_val": 3e12, "volume": 5_000_000.0,
                "change_rate": 4.0, "volume_ratio": 2.3,
                "price_to_highest_52_weeks_ratio": 1.5,
            },
            {
                "code": "US.AAPL", "name": "Apple", "cur_price": 220.0,
                "market_val": 3.2e12, "volume": 4_000_000.0,
                "change_rate": 3.5, "volume_ratio": 2.1,
                "price_to_highest_52_weeks_ratio": 2.0,
            },
            {
                "code": "US.MSFT", "name": "Microsoft", "cur_price": 410.0,
                "market_val": 3.1e12, "volume": 3_000_000.0,
                "change_rate": 3.2, "volume_ratio": 2.0,
                "price_to_highest_52_weeks_ratio": 2.2,
            },
        ])

        mock_ctx.get_stock_basicinfo.return_value = (0, basic_df)
        mock_ctx.get_market_snapshot.return_value = (0, spy_df)
        mock_ctx.get_stock_screen.return_value = (0, screen_df)
        mock_ctx.get_history_kl_quota.return_value = (
            0,
            (22, 78, [{"code": "US.EXISTING", "request_time": "2026-12-10 10:00:00"}]),
        )

        with patch("screener.src.main.OpenQuoteContext", return_value=mock_ctx), \
             patch("screener.src.main.ContextStatus", SimpleNamespace(READY="READY")), \
             patch("screener.src.main.RET_OK", 0), \
             patch("screener.src.main.StockScreenRequest", return_value=MagicMock()), \
             patch("screener.src.main.SimpleProperty", return_value=MagicMock()):
            res = fetch_market_universe("127.0.0.1", 11111)

        self.assertIsInstance(res, FetchMarketUniverseResult)
        self.assertIsNotNone(res.kline_quota)
        self.assertEqual(res.kline_quota["used_quota"], 22)
        self.assertEqual(res.kline_quota["remain_quota"], 78)

        tracker = QuotaTracker(self.db_path, max_30d_symbols=100)
        # Seed phantom rows first to simulate pre-fix state
        for i in range(100):
            tracker.record_symbol_request(f"US.PHANTOM{i:03d}", self.base_time)

        tracker.sync_from_opend(
            used_quota=res.kline_quota["used_quota"],
            remain_quota=res.kline_quota["remain_quota"],
            detail_list=res.kline_quota["detail_list"],
            current_time=self.base_time,
        )

        ScreenerConfig.MAX_CANDIDATES_PER_LANE = 5
        screener = CloudScreener(tracker, self.output_path, trading_mode="DAY")
        output = screener.process_and_save(
            raw_stocks=res.stocks,
            spy_change_pct=res.spy_change_pct,
            timestamp=self.base_time,
            source=res.source,
            warning=res.warning,
        )

        self.assertEqual(output.quota_status.kline_30d_used, 22)
        self.assertEqual(output.quota_status.kline_30d_remaining, 78)
        self.assertGreaterEqual(len(output.watchlist), 3)
        self.assertTrue(self.output_path.exists())
        saved = json.loads(self.output_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["quota_status"]["kline_30d_remaining"], 78)

    def test_opend_quota_fetch_failure_graceful_fallback(self):
        import pandas as pd

        clear_exchange_cache()
        mock_ctx = MagicMock()
        mock_ctx._status = "READY"
        mock_ctx.get_stock_basicinfo.return_value = (0, pd.DataFrame([{"code": "US.NVDA", "exchange_type": "US_NASDAQ"}]))
        mock_ctx.get_market_snapshot.return_value = (0, pd.DataFrame([{"change_rate": 0.2}]))
        mock_ctx.get_stock_screen.return_value = (0, pd.DataFrame([]))
        mock_ctx.get_history_kl_quota.side_effect = RuntimeError("OpenD timeout")

        with patch("screener.src.main.OpenQuoteContext", return_value=mock_ctx), \
             patch("screener.src.main.ContextStatus", SimpleNamespace(READY="READY")), \
             patch("screener.src.main.RET_OK", 0), \
             patch("screener.src.main.StockScreenRequest", return_value=MagicMock()), \
             patch("screener.src.main.SimpleProperty", return_value=MagicMock()):
            res = fetch_market_universe("127.0.0.1", 11111)

        self.assertEqual(res.source, "REAL")
        self.assertIsNone(res.kline_quota)

    def test_dynamic_realtime_remaining_uses_synced_total_quota(self):
        tracker = QuotaTracker(self.db_path, max_30d_symbols=100)
        tracker.sync_from_opend(used_quota=10, remain_quota=290, detail_list=[])
        summary = tracker.get_quota_summary(self.base_time)
        self.assertEqual(summary["realtime_remaining"], 300)

        tracker.sync_from_opend(used_quota=50, remain_quota=950, detail_list=[])
        summary_1000 = tracker.get_quota_summary(self.base_time)
        self.assertEqual(summary_1000["realtime_remaining"], 1000)


if __name__ == "__main__":
    unittest.main()
