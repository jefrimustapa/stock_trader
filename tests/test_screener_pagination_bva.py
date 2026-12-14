import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from screener.src import main as screener_main
from screener.src.cloud_screener import CloudScreener
from screener.src.config import ScreenerConfig
from screener.src.quota_tracker import QuotaTracker
from screener.src.schemas import FunnelStageMetrics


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
        self.sort_calls = []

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

    def set_sort(self, direction, property_type=None, property_params=None):
        self.sort_calls.append(
            {
                "direction": direction,
                "property_type": property_type,
                "property_params": property_params,
            }
        )


def _make_item(code, price=25.0, mcap=5_000_000_000, adv=2_000_000, chg=0.02, rvol=1.5, dist=-0.05):
    return {
        "results": [
            {"property": {"name": 1101}, "sval": code},
            {"property": {"name": 1102}, "sval": f"Name {code}"},
            {"property": {"name": 2201}, "dval": price},
            {"property": {"name": 2301}, "dval": mcap},
            {"property": {"name": 2206}, "dval": chg},
            {"property": {"name": 2217}, "dval": rvol},
            {"property": {"name": 2209}, "dval": dist},
            {"property": {"name": 3104}, "dval": adv},
        ]
    }


def _make_quote_ctx(pages):
    ctx = MagicMock()
    ctx._status = _FakeContextStatus.READY
    ctx.get_market_snapshot.return_value = (0, None)

    recorded = []

    def _get_stock_screen(req):
        recorded.append(
            {
                "page_from": req.page_from,
                "page_count": req.page_count,
                "sort_calls": list(req.sort_calls),
            }
        )
        idx = len(recorded) - 1
        return pages[idx]

    ctx.get_stock_screen.side_effect = _get_stock_screen
    ctx._recorded_requests = recorded
    return ctx


class TestScreenerPaginationBVA(unittest.TestCase):
    def _run_fetch(self, pages, max_results=1000, page_size=200, delay=0.5, exchange_map=None):
        ctx = _make_quote_ctx(pages)
        if exchange_map is None:
            exchange_map = {f"US.SYM{i}": "US_NASDAQ" for i in range(1500)}
            exchange_map["US.NOK"] = "US_NYSE"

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
            patch.object(screener_main.time, "sleep") as mock_sleep,
            patch.object(ScreenerConfig, "MAX_CLOUD_RESULTS", max_results),
            patch.object(ScreenerConfig, "CLOUD_PAGE_SIZE", page_size),
            patch.object(ScreenerConfig, "CLOUD_PAGE_DELAY_SECONDS", delay),
        ):
            res = screener_main.fetch_market_universe("127.0.0.1", 11111)
        return res, ctx._recorded_requests, mock_sleep

    def test_single_page_last_page_true_and_sort_call(self):
        items = [_make_item(f"SYM{i}") for i in range(3)]
        res, reqs, mock_sleep = self._run_fetch([(0, (True, 3, items))], max_results=1000, page_size=200)

        self.assertEqual(res.source, "REAL")
        self.assertEqual(len(res.stocks), 3)
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["page_from"], 0)
        self.assertEqual(reqs[0]["page_count"], 200)
        self.assertEqual(
            reqs[0]["sort_calls"],
            [
                {
                    "direction": _FakeScrSortDir.DESC,
                    "property_type": "cumulative",
                    "property_params": {"name": int(_FakeCumulativeProperty.AVG_VOLUME), "days": 20},
                }
            ],
        )
        mock_sleep.assert_not_called()

    def test_multi_page_respects_cap_and_pacing(self):
        p1 = [_make_item(f"SYM{i}") for i in range(200)]
        p2 = [_make_item(f"SYM{i}") for i in range(200, 400)]
        p3 = [_make_item(f"SYM{i}") for i in range(400, 500)]
        pages = [
            (0, (False, 999, p1)),
            (0, (False, 999, p2)),
            (0, (False, 999, p3)),
        ]
        res, reqs, mock_sleep = self._run_fetch(pages, max_results=500, page_size=200, delay=0.5)

        self.assertEqual(res.source, "REAL")
        self.assertEqual(len(res.stocks), 500)
        self.assertEqual([r["page_from"] for r in reqs], [0, 200, 400])
        self.assertEqual([r["page_count"] for r in reqs], [200, 200, 100])
        self.assertEqual(mock_sleep.call_count, 2)
        mock_sleep.assert_called_with(0.5)

    def test_cap_smaller_than_page_size(self):
        p1 = [_make_item(f"SYM{i}") for i in range(25)]
        res, reqs, mock_sleep = self._run_fetch([(0, (False, 500, p1))], max_results=25, page_size=200)

        self.assertEqual(len(res.stocks), 25)
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0]["page_count"], 25)
        mock_sleep.assert_not_called()

    def test_overlapping_symbols_deduplicated(self):
        p1 = [_make_item("SYM1"), _make_item("SYM2"), _make_item("SYM3")]
        p2 = [_make_item("SYM2"), _make_item("SYM3"), _make_item("SYM4")]
        pages = [
            (0, (False, 6, p1)),
            (0, (True, 6, p2)),
        ]
        res, reqs, mock_sleep = self._run_fetch(pages, max_results=10, page_size=3)

        symbols = [s["symbol"] for s in res.stocks]
        self.assertEqual(symbols, ["US.SYM1", "US.SYM2", "US.SYM3", "US.SYM4"])
        self.assertEqual(len(reqs), 2)
        self.assertEqual(mock_sleep.call_count, 1)

    def test_empty_page_stops_cleanly(self):
        p1 = [_make_item("SYM1"), _make_item("SYM2")]
        pages = [
            (0, (False, 10, p1)),
            (0, (False, 10, [])),
        ]
        res, reqs, mock_sleep = self._run_fetch(pages, max_results=10, page_size=2)

        self.assertEqual(res.source, "REAL")
        self.assertEqual(len(res.stocks), 2)
        self.assertEqual(len(reqs), 2)
        self.assertEqual(mock_sleep.call_count, 1)

    def test_error_on_first_page_returns_opend_unavailable(self):
        res, reqs, mock_sleep = self._run_fetch([(-1, "network error")], max_results=1000, page_size=200)

        self.assertEqual(res.source, "OPEND_UNAVAILABLE")
        self.assertEqual(res.stocks, [])
        self.assertEqual(len(reqs), 1)
        mock_sleep.assert_not_called()

    def test_error_on_second_page_keeps_partial_results(self):
        p1 = [_make_item("SYM1"), _make_item("SYM2")]
        pages = [
            (0, (False, 10, p1)),
            (-1, "rate limit"),
        ]
        res, reqs, mock_sleep = self._run_fetch(pages, max_results=10, page_size=2)

        self.assertEqual(res.source, "REAL")
        self.assertEqual([s["symbol"] for s in res.stocks], ["US.SYM1", "US.SYM2"])
        self.assertEqual(len(reqs), 2)
        self.assertEqual(mock_sleep.call_count, 1)

    def test_funnel_schema_cloud_max_results(self):
        default_metrics = FunnelStageMetrics()
        self.assertIsNone(default_metrics.cloud_max_results)

        with_cap = FunnelStageMetrics(cloud_raw_returned=200, cloud_max_results=1000)
        self.assertEqual(with_cap.cloud_max_results, 1000)

        with self.assertRaises(ValidationError):
            FunnelStageMetrics(cloud_max_results=0)

    def test_cloud_screener_populates_cloud_max_results(self):
        with TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "watchlist.json")
            with patch.object(ScreenerConfig, "MAX_CLOUD_RESULTS", 1000):
                out = cs.process_and_save(
                    raw_stocks=[],
                    spy_change_pct=0.0,
                    source="REAL",
                )
            self.assertEqual(out.funnel.cloud_max_results, 1000)

    def test_load_active_config_max_cloud_results_bva(self):
        import sqlite3

        with TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "screener_config.sqlite"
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
                    max_cloud_results INTEGER
                )
            """)
            conn.execute(
                "INSERT INTO screener_config VALUES (1, 10.0, 1000000000.0, 1000000.0, 0.5, 20.0, 5, 2500)"
            )
            conn.commit()
            conn.close()

            orig_path = ScreenerConfig.CONFIG_DB_PATH
            orig_cap = ScreenerConfig.MAX_CLOUD_RESULTS
            try:
                ScreenerConfig.CONFIG_DB_PATH = db_path
                ScreenerConfig.MAX_CLOUD_RESULTS = 1000

                cfg = ScreenerConfig.load_active_config()
                self.assertEqual(cfg["max_cloud_results"], 2500)
                self.assertEqual(ScreenerConfig.MAX_CLOUD_RESULTS, 2500)

                # Lower & upper boundaries accepted
                for valid_val in (100, 10000):
                    conn = sqlite3.connect(str(db_path))
                    conn.execute("UPDATE screener_config SET max_cloud_results = ? WHERE id = 1", (valid_val,))
                    conn.commit()
                    conn.close()
                    self.assertEqual(ScreenerConfig.load_active_config()["max_cloud_results"], valid_val)

                # Out-of-bounds values rejected (keep last valid 10000)
                for invalid_val in (99, 10001):
                    conn = sqlite3.connect(str(db_path))
                    conn.execute("UPDATE screener_config SET max_cloud_results = ? WHERE id = 1", (invalid_val,))
                    conn.commit()
                    conn.close()
                    self.assertEqual(ScreenerConfig.load_active_config()["max_cloud_results"], 10000)
            finally:
                ScreenerConfig.CONFIG_DB_PATH = orig_path
                ScreenerConfig.MAX_CLOUD_RESULTS = orig_cap


if __name__ == "__main__":
    unittest.main()
