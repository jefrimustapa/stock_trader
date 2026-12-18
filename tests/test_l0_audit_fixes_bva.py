"""Regression and BVA tests for the 8 L0 screener audit fixes (DAY & SWING)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from screener.src import main as screener_main
from screener.src.cloud_screener import CloudScreener
from screener.src.config import ScreenerConfig
from screener.src.quota_tracker import QuotaTracker


class _FakeContextStatus:
    READY = "READY"


class _FakeScrSortDir:
    DESC = 2


class _FakeCumulativeProperty:
    AVG_VOLUME = 3104
    PRICE_CHANGE_PCT = 3102


class _FakeSimpleProperty:
    PRICE = 2201
    OPEN_PRICE = 2202
    LAST_CLOSE = 2203
    HIGH = 2204
    LOW = 2205
    PRICE_CHANGE_RATE = 2206
    PRICE_TO_52W_HIGH = 2209
    CHANGE_5MIN = 2213
    VOLUME_RATIO = 2217
    MARKET_CAP = 2301


class _FakeBasicProperty:
    CODE = 1101
    NAME = 1102


class _FakeStockScreenRequest:
    def __init__(self):
        self.page_from = 0
        self.page_count = 0
        self.retrieved_simple = []
        self.retrieved_cumulative = []

    def add_simple_field(self, *args, **kwargs):
        pass

    def add_retrieve_basic(self, *args, **kwargs):
        pass

    def add_retrieve_simple(self, prop, *args, **kwargs):
        self.retrieved_simple.append(prop)

    def add_retrieve_cumulative(self, prop, *args, **kwargs):
        self.retrieved_cumulative.append(prop)

    def add_simple_property(self, *args, **kwargs):
        pass

    def add_cumulative_property(self, *args, **kwargs):
        pass

    def set_sort(self, *args, **kwargs):
        pass


class TestL0AuditFixesBVA(unittest.TestCase):
    def test_bug1_and_5_daily_change_prefers_cumulative_pct_and_last_close(self):
        # Simulates live OpenD response for US.CIFR where 2206 (PRICE_CHANGE_RATE) is tick rate (+0.19%)
        # while 3102 (CumulativeProperty.PRICE_CHANGE_PCT) is +2.35% and 2203 (LAST_CLOSE) is 7.44.
        item = {
            "results": [
                {"property": {"name": 1101}, "sval": "CIFR"},
                {"property": {"name": 1102}, "sval": "Cipher"},
                {"property": {"name": 2201}, "dval": 7.615},
                {"property": {"name": 2202}, "dval": 7.30},
                {"property": {"name": 2203}, "dval": 7.44},
                {"property": {"name": 2204}, "dval": 7.945},
                {"property": {"name": 2205}, "dval": 7.29},
                {"property": {"name": 2206}, "dval": 0.0019},
                {"property": {"name": 2209}, "dval": -0.742},
                {"property": {"name": 2217}, "dval": 1.65},
                {"property": {"name": 2301}, "dval": 3_400_000_000.0},
                {"property": {"name": 3102, "days": 1}, "dval": 0.02352},
                {"property": {"name": 3104}, "dval": 40_000_000.0},
            ]
        }
        ctx = MagicMock()
        ctx._status = _FakeContextStatus.READY
        ctx.get_market_snapshot.return_value = (0, None)
        ctx.get_stock_screen.return_value = (0, (True, 1, [item]))

        with (
            patch.object(screener_main, "OpenQuoteContext", return_value=ctx),
            patch.object(screener_main, "StockScreenRequest", _FakeStockScreenRequest),
            patch.object(screener_main, "ContextStatus", _FakeContextStatus),
            patch.object(screener_main, "ScrSortDir", _FakeScrSortDir),
            patch.object(screener_main, "CumulativeProperty", _FakeCumulativeProperty),
            patch.object(screener_main, "SimpleProperty", _FakeSimpleProperty),
            patch.object(screener_main, "BasicProperty", _FakeBasicProperty),
            patch.object(screener_main, "RET_OK", 0),
            patch.object(screener_main, "get_us_exchange_mapping", return_value={"US.CIFR": "US_NASDAQ"}),
            patch.object(ScreenerConfig, "MAX_CLOUD_RESULTS", 100),
        ):
            res = screener_main.fetch_market_universe("127.0.0.1", 11111)

        self.assertEqual(len(res.stocks), 1)
        self.assertAlmostEqual(res.stocks[0]["change_pct"], 2.35, places=2)
        self.assertAlmostEqual(res.stocks[0]["prev_close"], 7.44, places=2)

    def test_bug2_day_mode_allows_movers_above_15pct_up_to_50pct_while_swing_caps_at_15(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite")
            stock_25pct = {
                "symbol": "US.RUN",
                "name": "Runner",
                "price": 25.0,
                "market_cap": 2e9,
                "adv_20": 5e6,
                "change_pct": 25.0,
                "rvol_15m": 2.5,
                "dist_52w": -0.05,
                "high": 26.0,
                "low": 23.0,
                "open_price": 23.5,
                "exchange": "US_NASDAQ",
            }
            cs_day = CloudScreener(quota_tracker=tracker, output_file=tmp / "day.json", trading_mode="DAY")
            out_day = cs_day.process_and_save([stock_25pct], spy_change_pct=0.5, source="REAL")
            self.assertEqual([s.symbol for s in out_day.watchlist], ["US.RUN"])

            cs_swing = CloudScreener(quota_tracker=tracker, output_file=tmp / "swing.json", trading_mode="SWING")
            out_swing = cs_swing.process_and_save([stock_25pct], spy_change_pct=0.5, source="REAL")
            self.assertEqual(out_swing.watchlist, [])

    def test_bug3_swing_enforces_max_volatility_pct_and_funnel_min_rvol_matches_day(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite")
            volatile_swing = {
                "symbol": "US.VOL",
                "name": "Volatile",
                "price": 50.0,
                "market_cap": 5e9,
                "adv_20": 3e6,
                "change_pct": 4.0,
                "rvol_15m": 2.0,
                "dist_52w": -0.05,
                "high": 54.0,
                "low": 49.0,  # (54-49)/50 = 0.10 > SWING max_volatility_pct 0.05
                "open_price": 49.5,
                "exchange": "US_NASDAQ",
            }
            cs_swing = CloudScreener(quota_tracker=tracker, output_file=tmp / "swing.json", trading_mode="SWING")
            out_swing = cs_swing.process_and_save([volatile_swing], spy_change_pct=0.5, source="REAL")
            self.assertEqual(out_swing.watchlist, [])
            self.assertTrue(
                any(r["reason"] == "VOLATILITY_ABOVE_SWING_MAX" for r in out_swing.funnel.dropped_reasons)
            )

            cs_day = CloudScreener(quota_tracker=tracker, output_file=tmp / "day.json", trading_mode="DAY")
            with patch.object(ScreenerConfig, "MOM_MIN_RVOL", 0.50):
                out_day = cs_day.process_and_save([], spy_change_pct=0.0, source="REAL")
            self.assertEqual(out_day.funnel.min_rvol, 1.50)

    def test_bug4_swing_interest_zone_distinguishes_order_block_vs_confluence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite")
            cs_swing = CloudScreener(quota_tracker=tracker, output_file=tmp / "swing.json", trading_mode="SWING")
            near_high = {
                "symbol": "US.NEAR",
                "name": "NearHigh",
                "price": 100.0,
                "market_cap": 5e9,
                "adv_20": 3e6,
                "change_pct": 0.5,
                "rvol_15m": 0.8,
                "dist_52w": -0.02,
                "exchange": "US_NASDAQ",
            }
            deeper = {
                "symbol": "US.DEEP",
                "name": "Deeper",
                "price": 100.0,
                "market_cap": 5e9,
                "adv_20": 3e6,
                "change_pct": 0.5,
                "rvol_15m": 0.8,
                "dist_52w": -0.08,
                "exchange": "US_NASDAQ",
            }
            out = cs_swing.process_and_save([near_high, deeper], spy_change_pct=0.0, source="REAL")
            zones = {s.symbol: s.interest_zone for s in out.watchlist}
            self.assertEqual(zones["US.NEAR"], "SMC_ORDER_BLOCK_DEMAND")
            self.assertEqual(zones["US.DEEP"], "SWING_CONFLUENCE_SR")

    def test_bug5_and_7_true_range_includes_overnight_gap_and_prev_close_gap_pct(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite")
            cs_day = CloudScreener(quota_tracker=tracker, output_file=tmp / "day.json", trading_mode="DAY")
            # Gapped up from prev_close=10.0 to open=10.50 (+5%), early range high=10.60, low=10.45 (< 3% intraday),
            # True Range = (10.60 - 10.0) / 10.55 = 5.69% >= 3% -> must NOT be dropped!
            gapper = {
                "symbol": "US.GAP",
                "name": "Gapper",
                "price": 10.55,
                "prev_close": 10.00,
                "market_cap": 2e9,
                "adv_20": 3e6,
                "change_pct": 5.5,
                "rvol_15m": 2.0,
                "dist_52w": -0.15,
                "high": 10.60,
                "low": 10.45,
                "open_price": 10.50,
                "exchange": "US_NASDAQ",
            }
            out = cs_day.process_and_save([gapper], spy_change_pct=0.5, source="REAL")
            self.assertEqual([s.symbol for s in out.watchlist], ["US.GAP"])

    def test_bug6_missing_dist_52w_rejected_in_setup_lane(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite")
            cs_swing = CloudScreener(quota_tracker=tracker, output_file=tmp / "swing.json", trading_mode="SWING")
            missing_52w = {
                "symbol": "US.NO52",
                "name": "Missing52W",
                "price": 50.0,
                "market_cap": 5e9,
                "adv_20": 3e6,
                "change_pct": 0.2,
                "rvol_15m": 0.8,
                "dist_52w": None,
                "exchange": "US_NASDAQ",
            }
            out = cs_swing.process_and_save([missing_52w], spy_change_pct=0.0, source="REAL")
            self.assertEqual(out.watchlist, [])

    def test_bug8_exchange_mapping_retries_and_uses_disk_fallback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = Path(tmpdir) / "exchange_cache.json"
            cache_file.write_text(json.dumps({"US.CIFR": "US_NASDAQ", "CIFR": "US_NASDAQ"}), encoding="utf-8")
            ctx = MagicMock()
            ctx.get_stock_basicinfo.side_effect = [RuntimeError("timeout 1"), RuntimeError("timeout 2")]

            screener_main.clear_exchange_cache()
            with patch.object(ScreenerConfig, "EXCHANGE_CACHE_PATH", cache_file):
                mapping = screener_main.get_us_exchange_mapping(ctx, force_refresh=True)

            self.assertEqual(ctx.get_stock_basicinfo.call_count, 2)
            self.assertEqual(mapping.get("US.CIFR"), "US_NASDAQ")


if __name__ == "__main__":
    unittest.main()
