"""BVA and branch coverage tests for L0 Market Cap bucketing in Cloud Screening."""

import unittest
from unittest.mock import MagicMock, patch

from screener.src import main as screener_main
from screener.src.config import ScreenerConfig


class _FakeContextStatus:
    READY = "READY"


class _FakeScrSortDir:
    DESC = 2


class _FakeCumulativeProperty:
    AVG_VOLUME = 3104


class _FakeSimpleProperty:
    PRICE = 2201
    MARKET_CAP = 2301
    PRICE_CHANGE_RATE = 2206
    VOLUME_RATIO = 2217
    PRICE_TO_52W_HIGH = 2209


class _FakeBasicProperty:
    CODE = 1101
    NAME = 1102


class _FakeStockScreenRequest:
    def __init__(self):
        self.page_from = 0
        self.page_count = 0
        self.mcap_bounds = None

    def add_simple_field(self, *args, **kwargs):
        pass

    def add_retrieve_basic(self, *args, **kwargs):
        pass

    def add_retrieve_simple(self, *args, **kwargs):
        pass

    def add_retrieve_cumulative(self, *args, **kwargs):
        pass

    def add_simple_property(self, name=None, lower=None, upper=None, lower_included=True, upper_included=True, **kwargs):
        if name == _FakeSimpleProperty.MARKET_CAP:
            self.mcap_bounds = (lower, upper, lower_included, upper_included)

    def add_cumulative_property(self, *args, **kwargs):
        pass

    def set_sort(self, *args, **kwargs):
        pass


def _make_item(code, mcap=2_000_000_000.0):
    return {
        "results": [
            {"property": {"name": 1101}, "sval": code},
            {"property": {"name": 1102}, "sval": f"Name {code}"},
            {"property": {"name": 2201}, "dval": 25.0},
            {"property": {"name": 2301}, "dval": mcap},
            {"property": {"name": 2206}, "dval": 0.02},
            {"property": {"name": 2217}, "dval": 1.5},
            {"property": {"name": 2209}, "dval": -0.05},
            {"property": {"name": 3104}, "dval": 2_000_000.0},
        ]
    }


class TestL0MarketCapBucketingBVA(unittest.TestCase):
    def test_build_market_cap_buckets_bva(self):
        cuts = (1_000_000_000.0, 3_000_000_000.0, 10_000_000_000.0, 50_000_000_000.0)
        self.assertEqual(
            screener_main.build_market_cap_buckets(1_000_000_000.0, cuts),
            [
                (1_000_000_000.0, 3_000_000_000.0),
                (3_000_000_000.0, 10_000_000_000.0),
                (10_000_000_000.0, 50_000_000_000.0),
                (50_000_000_000.0, None),
            ],
        )
        # Anchor above lower cuts skips redundant buckets
        self.assertEqual(
            screener_main.build_market_cap_buckets(5_000_000_000.0, cuts),
            [
                (5_000_000_000.0, 10_000_000_000.0),
                (10_000_000_000.0, 50_000_000_000.0),
                (50_000_000_000.0, None),
            ],
        )
        # Anchor above all cuts or empty splits falls back to single unbounded bucket
        self.assertEqual(screener_main.build_market_cap_buckets(60_000_000_000.0, cuts), [(60_000_000_000.0, None)])
        self.assertEqual(screener_main.build_market_cap_buckets(1_000_000_000.0, ()), [(1_000_000_000.0, None)])

    def _run_with_handler(self, handler, max_results=20, per_query_cap=5, page_size=3, splits=None):
        ctx = MagicMock()
        ctx._status = _FakeContextStatus.READY
        ctx.get_market_snapshot.return_value = (0, None)
        recorded = []

        def _get_stock_screen(req):
            recorded.append((req.mcap_bounds, req.page_from, req.page_count))
            return handler(req)

        ctx.get_stock_screen.side_effect = _get_stock_screen
        exchange_map = {f"US.S{i}": "US_NASDAQ" for i in range(100)}
        split_tuple = splits or (1_000_000_000.0, 3_000_000_000.0, 10_000_000_000.0, 50_000_000_000.0)

        with (
            patch.object(screener_main, "OpenQuoteContext", return_value=ctx),
            patch.object(screener_main, "StockScreenRequest", _FakeStockScreenRequest),
            patch.object(screener_main, "ContextStatus", _FakeContextStatus),
            patch.object(screener_main, "ScrSortDir", _FakeScrSortDir),
            patch.object(screener_main, "CumulativeProperty", _FakeCumulativeProperty),
            patch.object(screener_main, "SimpleProperty", _FakeSimpleProperty),
            patch.object(screener_main, "BasicProperty", _FakeBasicProperty),
            patch.object(screener_main, "RET_OK", 0),
            patch.object(screener_main, "get_us_exchange_mapping", return_value=exchange_map),
            patch.object(screener_main.time, "sleep"),
            patch.object(ScreenerConfig, "MAX_CLOUD_RESULTS", max_results),
            patch.object(ScreenerConfig, "CLOUD_MAX_RESULTS_PER_QUERY", per_query_cap),
            patch.object(ScreenerConfig, "CLOUD_PAGE_SIZE", page_size),
            patch.object(ScreenerConfig, "CLOUD_PAGE_DELAY_SECONDS", 0.0),
            patch.object(ScreenerConfig, "CLOUD_MIN_MARKET_CAP", 1_000_000_000.0),
            patch.object(ScreenerConfig, "CLOUD_MARKET_CAP_BUCKETS", split_tuple),
        ):
            res = screener_main.fetch_market_universe("127.0.0.1", 11111)
        return res, recorded

    def test_multi_bucket_exceeds_per_query_cap_without_hitting_cap_page_from(self):
        # 4 buckets x 4 unique items = 16 > per_query_cap(5)
        bucket_data = {
            (1e9, 3e9): [_make_item(f"S{i}", 2e9) for i in range(0, 4)],
            (3e9, 10e9): [_make_item(f"S{i}", 5e9) for i in range(4, 8)],
            (10e9, 50e9): [_make_item(f"S{i}", 20e9) for i in range(8, 12)],
            (50e9, None): [_make_item(f"S{i}", 80e9) for i in range(12, 16)],
        }

        def handler(req):
            lo, hi, _, _ = req.mcap_bounds
            items = bucket_data[(lo, hi)]
            chunk = items[req.page_from:req.page_from + req.page_count]
            last_page = (req.page_from + len(chunk)) >= len(items)
            return (0, (last_page, len(items), chunk))

        res, recorded = self._run_with_handler(handler, max_results=20, per_query_cap=5, page_size=3)
        self.assertEqual(res.source, "REAL")
        self.assertEqual(len(res.stocks), 16)
        self.assertTrue(all(page_from < 5 for _, page_from, _ in recorded))

    def test_overlapping_symbols_across_buckets_deduplicated(self):
        def handler(req):
            lo, hi, _, _ = req.mcap_bounds
            if (lo, hi) == (1e9, 3e9):
                return (0, (True, 2, [_make_item("S1"), _make_item("S2")]))
            if (lo, hi) == (3e9, None):
                return (0, (True, 2, [_make_item("S2"), _make_item("S3")]))
            return (0, (True, 0, []))

        res, _ = self._run_with_handler(
            handler, max_results=10, per_query_cap=5, page_size=5, splits=(1e9, 3e9)
        )
        self.assertEqual([s["symbol"] for s in res.stocks], ["US.S1", "US.S2", "US.S3"])

    def test_adaptive_bisection_when_bounded_bucket_hits_per_query_cap(self):
        # [1B, 3B) reports 5 items (truncated at per_query_cap=5, last_page=False),
        # so it must bisect into [1B, 2B) and [2B, 3B) to recover S5 and S6.
        def handler(req):
            lo, hi, _, _ = req.mcap_bounds
            if (lo, hi) == (1e9, 3e9):
                items = [_make_item(f"S{i}", 1.5e9) for i in range(5)]
                chunk = items[req.page_from:req.page_from + req.page_count]
                return (0, (False, 10, chunk))
            if (lo, hi) == (1e9, 2e9):
                return (0, (True, 3, [_make_item("S0"), _make_item("S1"), _make_item("S5")]))
            if (lo, hi) == (2e9, 3e9):
                return (0, (True, 3, [_make_item("S2"), _make_item("S3"), _make_item("S6")]))
            return (0, (True, 0, []))

        res, recorded = self._run_with_handler(
            handler, max_results=20, per_query_cap=5, page_size=5, splits=(1e9, 3e9)
        )
        symbols = {s["symbol"] for s in res.stocks}
        self.assertEqual(symbols, {"US.S0", "US.S1", "US.S2", "US.S3", "US.S4", "US.S5", "US.S6"})
        bounds_queried = [b for b, _, _ in recorded]
        self.assertIn((1e9, 2e9, True, False), bounds_queried)
        self.assertIn((2e9, 3e9, True, False), bounds_queried)

    def test_single_bucket_mode_when_max_results_within_per_query_cap(self):
        def handler(req):
            return (0, (True, 2, [_make_item("S0"), _make_item("S1")]))

        res, recorded = self._run_with_handler(handler, max_results=5, per_query_cap=5, page_size=5)
        self.assertEqual(len(res.stocks), 2)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0][0], (1e9, None, True, True))

    def test_rate_limit_window_sleeps_when_call_budget_reached(self):
        def handler(req):
            lo, hi, _, _ = req.mcap_bounds
            return (0, (True, 1, [_make_item(f"S{int(lo / 1e9)}")]))

        ctx = MagicMock()
        ctx._status = _FakeContextStatus.READY
        ctx.get_market_snapshot.return_value = (0, None)
        ctx.get_stock_screen.side_effect = handler
        exchange_map = {f"US.S{i}": "US_NASDAQ" for i in range(100)}

        with (
            patch.object(screener_main, "OpenQuoteContext", return_value=ctx),
            patch.object(screener_main, "StockScreenRequest", _FakeStockScreenRequest),
            patch.object(screener_main, "ContextStatus", _FakeContextStatus),
            patch.object(screener_main, "ScrSortDir", _FakeScrSortDir),
            patch.object(screener_main, "CumulativeProperty", _FakeCumulativeProperty),
            patch.object(screener_main, "SimpleProperty", _FakeSimpleProperty),
            patch.object(screener_main, "BasicProperty", _FakeBasicProperty),
            patch.object(screener_main, "RET_OK", 0),
            patch.object(screener_main, "get_us_exchange_mapping", return_value=exchange_map),
            patch.object(screener_main.time, "monotonic", side_effect=[100.0, 100.5, 101.0, 132.0]),
            patch.object(screener_main.time, "sleep") as mock_sleep,
            patch.object(ScreenerConfig, "MAX_CLOUD_RESULTS", 20),
            patch.object(ScreenerConfig, "CLOUD_MAX_RESULTS_PER_QUERY", 5),
            patch.object(ScreenerConfig, "CLOUD_PAGE_SIZE", 5),
            patch.object(ScreenerConfig, "CLOUD_PAGE_DELAY_SECONDS", 0.0),
            patch.object(ScreenerConfig, "CLOUD_RATE_LIMIT_CALLS", 2),
            patch.object(ScreenerConfig, "CLOUD_RATE_LIMIT_WINDOW_SECONDS", 31.0),
            patch.object(ScreenerConfig, "CLOUD_MIN_MARKET_CAP", 1_000_000_000.0),
            patch.object(ScreenerConfig, "CLOUD_MARKET_CAP_BUCKETS", (1e9, 3e9, 10e9)),
        ):
            res = screener_main.fetch_market_universe("127.0.0.1", 11111)

        self.assertEqual(len(res.stocks), 3)
        mock_sleep.assert_called_once_with(30.0)


if __name__ == "__main__":
    unittest.main()
