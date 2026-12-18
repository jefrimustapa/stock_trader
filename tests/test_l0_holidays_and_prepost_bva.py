"""Regression and BVA tests for NYSE holiday detection and DAY pre-market quotes."""

import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from screener.src import main as screener_main
from screener.src.config import ScreenerConfig

NY_TZ = ZoneInfo("America/New_York")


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
    BEFORE_PRICE = 2401
    BEFORE_CHANGE_PCT = 2403


class _FakeBasicProperty:
    CODE = 1101
    NAME = 1102


class _FakeStockScreenRequest:
    def __init__(self):
        self.page_from = 0
        self.page_count = 0

    def add_simple_field(self, *args, **kwargs):
        pass

    def add_retrieve_basic(self, *args, **kwargs):
        pass

    def add_retrieve_simple(self, *args, **kwargs):
        pass

    def add_retrieve_cumulative(self, *args, **kwargs):
        pass

    def add_simple_property(self, *args, **kwargs):
        pass

    def add_cumulative_property(self, *args, **kwargs):
        pass

    def set_sort(self, *args, **kwargs):
        pass


class TestL0HolidaysAndPremarketBVA(unittest.TestCase):
    def test_nyse_holidays_return_closed_bva(self):
        # 2026 NYSE holidays: Good Friday (2026-04-03), Observed July 4 (2026-07-03),
        # Thanksgiving (2026-11-26), Christmas (2026-12-25)
        holidays = [
            datetime(2026, 4, 3, 11, 0, tzinfo=NY_TZ),
            datetime(2026, 7, 3, 11, 0, tzinfo=NY_TZ),
            datetime(2026, 11, 26, 11, 0, tzinfo=NY_TZ),
            datetime(2026, 12, 25, 11, 0, tzinfo=NY_TZ),
        ]
        for dt in holidays:
            self.assertEqual(screener_main.determine_market_status(dt), ("CLOSED", False), f"Failed for {dt}")

        # Normal trading day boundaries: 09:29:59 PRE_POST vs 09:30:00 OPEN
        self.assertEqual(screener_main.determine_market_status(datetime(2026, 12, 18, 9, 29, 59, tzinfo=NY_TZ)), ("PRE_POST", False))
        self.assertEqual(screener_main.determine_market_status(datetime(2026, 12, 18, 9, 30, 0, tzinfo=NY_TZ)), ("OPEN", True))

    def _run_fetch_at(self, dt_ny, trading_mode="DAY", before_price=7.85, before_chg=0.055):
        item = {
            "results": [
                {"property": {"name": 1101}, "sval": "CIFR"},
                {"property": {"name": 1102}, "sval": "Cipher"},
                {"property": {"name": 2201}, "dval": 7.44},
                {"property": {"name": 2203}, "dval": 7.44},
                {"property": {"name": 2206}, "dval": 0.0},
                {"property": {"name": 2209}, "dval": -0.74},
                {"property": {"name": 2217}, "dval": 1.8},
                {"property": {"name": 2301}, "dval": 3_400_000_000.0},
                {"property": {"name": 2401}, "dval": before_price},
                {"property": {"name": 2403}, "dval": before_chg},
                {"property": {"name": 3102, "days": 1}, "dval": 0.0},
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
            patch.object(screener_main, "is_premarket_window", return_value=(dt_ny.hour < 9 or (dt_ny.hour == 9 and dt_ny.minute < 30)) and dt_ny.hour >= 4),
            patch.object(ScreenerConfig, "MAX_CLOUD_RESULTS", 100),
            patch.object(ScreenerConfig, "TRADING_MODE", trading_mode),
        ):
            return screener_main.fetch_market_universe("127.0.0.1", 11111)

    def test_day_premarket_uses_before_price_and_before_change_pct(self):
        res = self._run_fetch_at(datetime(2026, 12, 18, 8, 30, tzinfo=NY_TZ), trading_mode="DAY")
        self.assertEqual(len(res.stocks), 1)
        self.assertAlmostEqual(res.stocks[0]["price"], 7.85, places=2)
        self.assertAlmostEqual(res.stocks[0]["change_pct"], 5.5, places=2)

    def test_open_hours_and_swing_ignore_before_change_pct(self):
        res_open = self._run_fetch_at(datetime(2026, 12, 18, 10, 0, tzinfo=NY_TZ), trading_mode="DAY")
        self.assertAlmostEqual(res_open.stocks[0]["price"], 7.44, places=2)
        self.assertAlmostEqual(res_open.stocks[0]["change_pct"], 0.0, places=2)

        res_swing = self._run_fetch_at(datetime(2026, 12, 18, 8, 30, tzinfo=NY_TZ), trading_mode="SWING")
        self.assertAlmostEqual(res_swing.stocks[0]["price"], 7.44, places=2)
        self.assertAlmostEqual(res_swing.stocks[0]["change_pct"], 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
