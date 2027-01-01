"""Regression, BVA, branch, and E2E tests for L0 screener quality filters."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from screener.src.cloud_screener import (
    CloudScreener,
    is_non_common_equity,
    resolve_cluster_key,
)
from screener.src.config import ScreenerConfig, _parse_env_int
from screener.src.quota_tracker import QuotaTracker
from screener.src.schemas import FunnelStageMetrics


def _make_stock(
    symbol: str,
    name: str,
    *,
    price: float = 25.0,
    change_pct: float = 5.0,
    rvol_15m: float = 2.5,
    dist_52w: float = -0.05,
    high: float = 26.0,
    low: float = 24.5,
    open_price: float = 24.8,
    market_cap: float = 5_000_000_000.0,
    adv_20: float = 5_000_000.0,
    exchange: str = "US_NYSE",
) -> dict:
    return {
        "symbol": symbol,
        "name": name,
        "price": price,
        "market_cap": market_cap,
        "adv_20": adv_20,
        "change_pct": change_pct,
        "rvol_15m": rvol_15m,
        "price_to_52w_high": dist_52w,
        "dist_52w": dist_52w,
        "high": high,
        "low": low,
        "open_price": open_price,
        "exchange": exchange,
    }


def _create_sector_db(path: Path, rows: list[tuple[str, str, str, str]]) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE symbol_sector_cache (
            symbol TEXT PRIMARY KEY,
            industry TEXT,
            theme TEXT,
            company_name TEXT,
            updated_at TEXT
        )
        """
    )
    conn.executemany(
        "INSERT INTO symbol_sector_cache (symbol, industry, theme, company_name, updated_at) VALUES (?, ?, ?, ?, ?)",
        [(sym, ind, theme, sym, ts) for sym, ind, theme, ts in rows],
    )
    conn.commit()
    conn.close()


class TestNonCommonEquityFilter(unittest.TestCase):
    def test_rejects_strc_preferred_and_common_non_equity_markers(self):
        cases = [
            ("US.STRC", "STRATEGY INC VAR RT SER A PERP"),
            ("US.BACP", "Bank of America PFD Ser L"),
            ("US.ABCW", "Acme Corp WARRANTS"),
            ("US.XYZW", "Acme Corp WARRANT"),
            ("US.XYZU", "Acme Corp WTS"),
            ("US.XYZR", "Acme Corp RIGHTS"),
            ("US.XYZD", "Acme Corp DEBENTURE"),
            ("US.PRFA", "Acme PRF Shares"),
            ("US.PRAC", "Acme PR A"),
            ("US.ETFA", "Sample Equity ETF"),
            ("US.ETNA", "Sample Bond ETN"),
            ("US.PRFC", "Acme PREF Shares"),
            ("US.PRFB", "Acme PREFERRED Stock"),
            ("US.UNTA", "Acme Holdings UNITS"),
            ("US.UNTB", "Acme Holdings UNITS 2029"),
            ("US.NTSA", "Acme Holdings NOTES"),
            ("US.NTSB", "Acme Holdings NOTES DUE 2028"),
        ]
        for sym, name in cases:
            with self.subTest(symbol=sym, name=name):
                self.assertTrue(is_non_common_equity(sym, name), f"Expected reject for {sym} {name!r}")

    def test_allows_valid_common_stocks_no_false_positives(self):
        cases = [
            ("US.URI", "United Rentals"),
            ("US.IP", "International Paper"),
            ("US.PFBC", "Preferred Bank"),
            ("US.CRS", "Carpenter Technology"),
            ("US.UNH", "UnitedHealth Group"),
            ("US.SCCO", "Southern Copper"),
            ("US.ERO", "Ero Copper"),
            ("US.GOOGL", "Alphabet Inc Series A"),
            ("US.Z", "Zillow Group Series C"),
            ("US.LBRDA", "Liberty Broadband Series A"),
            ("US.EMPTY", ""),
            ("US.NONE", None),
        ]
        for sym, name in cases:
            with self.subTest(symbol=sym, name=name):
                self.assertFalse(is_non_common_equity(sym, name), f"False positive for {sym} {name!r}")

    def test_stage0_drops_strc_and_records_metric(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "wl.json", trading_mode="DAY")
            funnel = FunnelStageMetrics(trading_mode="DAY")
            raw = [
                _make_stock("US.STRC", "STRATEGY INC VAR RT SER A PERP", price=99.3, change_pct=0.23),
                _make_stock("US.PFBC", "Preferred Bank", price=85.0, change_pct=2.0),
            ]
            passed = cs.filter_stage0_quality(raw, funnel=funnel)
            self.assertEqual([s["symbol"] for s in passed], ["US.PFBC"])
            self.assertEqual(funnel.non_common_filtered_count, 1)
            reasons = [d for d in funnel.dropped_reasons if d["symbol"] == "US.STRC"]
            self.assertEqual(len(reasons), 1)
            self.assertEqual(reasons[0]["stage"], "STAGE0_QUALITY")
            self.assertEqual(reasons[0]["reason"], "NON_COMMON_EQUITY_REJECTED")


class TestClusterResolutionAndConfig(unittest.TestCase):
    def test_parse_env_int_bounds_and_invalid(self):
        with mock.patch.dict("os.environ", {"TEST_INT_CAP": "2"}):
            self.assertEqual(_parse_env_int("TEST_INT_CAP", 5, min_value=0, max_value=10), 2)
        with mock.patch.dict("os.environ", {"TEST_INT_CAP": "0"}):
            self.assertEqual(_parse_env_int("TEST_INT_CAP", 5, min_value=0, max_value=10), 0)
        with mock.patch.dict("os.environ", {"TEST_INT_CAP": "11"}):
            self.assertEqual(_parse_env_int("TEST_INT_CAP", 2, min_value=0, max_value=10), 2)
        with mock.patch.dict("os.environ", {"TEST_INT_CAP": "-1"}):
            self.assertEqual(_parse_env_int("TEST_INT_CAP", 2, min_value=0, max_value=10), 2)
        with mock.patch.dict("os.environ", {"TEST_INT_CAP": "abc"}):
            self.assertEqual(_parse_env_int("TEST_INT_CAP", 2, min_value=0, max_value=10), 2)

    def test_get_max_candidates_per_cluster_bva(self):
        for bad in (True, False, -1, 11, 2.5, "bad"):
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", bad):
                self.assertEqual(ScreenerConfig.get_max_candidates_per_cluster(), 2)
        for good in (0, 1, 2, 10):
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", good):
                self.assertEqual(ScreenerConfig.get_max_candidates_per_cluster(), good)

    def test_resolve_cluster_key_strips_us_prefix_and_splits_theme(self):
        now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        fresh_ts = (now - timedelta(days=2)).isoformat()
        with tempfile.TemporaryDirectory() as tmpdir:
            db = Path(tmpdir) / "agent_activity.sqlite"
            _create_sector_db(
                db,
                [
                    ("FCX", "Metals & Mining", "copper,mining", fresh_ts),
                    ("KC", "Cloud Services", "", fresh_ts),
                ],
            )
            self.assertEqual(resolve_cluster_key("US.FCX", "Freeport-McMoRan", db_path=db, now=now), "copper")
            self.assertEqual(resolve_cluster_key("US.KC", "Kingsoft", db_path=db, now=now), "cloud_services")

    def test_resolve_cluster_key_stale_future_corrupt_and_unknown(self):
        now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        stale_ts = (now - timedelta(days=31)).isoformat()
        future_ts = (now + timedelta(hours=2)).isoformat()
        with tempfile.TemporaryDirectory() as tmpdir:
            db = Path(tmpdir) / "agent_activity.sqlite"
            _create_sector_db(
                db,
                [
                    ("SCCO", "Should Be Ignored", "ignored_stale", stale_ts),
                    ("ERO", "Should Be Ignored", "ignored_future", future_ts),
                    ("BADTS", "Should Be Ignored", "ignored_bad", "not-a-timestamp"),
                ],
            )
            # Stale / future / invalid timestamp fall back to name keywords
            self.assertEqual(resolve_cluster_key("US.SCCO", "Southern Copper", db_path=db, now=now), "copper")
            self.assertEqual(resolve_cluster_key("US.ERO", "Ero Copper", db_path=db, now=now), "copper")
            self.assertIsNone(resolve_cluster_key("US.BADTS", "Acme Innovations", db_path=db, now=now))
            # Unknown returns None
            self.assertIsNone(resolve_cluster_key("US.ZZZ", "Acme Innovations", db_path=db, now=now))

            # Missing DB falls back cleanly
            missing_db = Path(tmpdir) / "missing.sqlite"
            self.assertEqual(resolve_cluster_key("US.HBM", "Hudbay Minerals", db_path=missing_db, now=now), "mining")

            # Corrupt DB logs warning and falls back cleanly
            corrupt_db = Path(tmpdir) / "corrupt.sqlite"
            corrupt_db.write_text("not sqlite")
            with self.assertLogs("screener.src.cloud_screener", level="WARNING"):
                self.assertEqual(resolve_cluster_key("US.SCCO", "Southern Copper", db_path=corrupt_db, now=now), "copper")


class TestDayMomMaxCapAndClusterGate(unittest.TestCase):
    def test_day_mode_mom_max_change_pct_boundary(self):
        self.assertEqual(ScreenerConfig.MODE_PRESETS["DAY"]["mom_max_change_pct"], 15.0)
        self.assertEqual(ScreenerConfig.MODE_PRESETS["SWING"]["mom_max_change_pct"], 15.0)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "wl.json", trading_mode="DAY")
            funnel = FunnelStageMetrics(trading_mode="DAY")
            stocks = [
                {**_make_stock("US.A", "Alpha Corp", change_pct=14.99), "rs_spy": 14.0, "intraday_range_pct": 0.05},
                {**_make_stock("US.B", "Beta Corp", change_pct=15.00), "rs_spy": 14.0, "intraday_range_pct": 0.05},
                {**_make_stock("US.C", "Gamma Corp", change_pct=15.01), "rs_spy": 14.0, "intraday_range_pct": 0.05},
                {**_make_stock("US.TGB", "Taseko Mines", change_pct=24.18), "rs_spy": 23.0, "intraday_range_pct": 0.12},
            ]
            passed = cs.evaluate_momentum_lane(stocks, funnel=funnel)
            self.assertEqual([s["symbol"] for s in passed], ["US.A", "US.B"])
            dropped = {d["symbol"]: d["reason"] for d in funnel.dropped_reasons}
            self.assertEqual(dropped["US.C"], "CHANGE_PCT_ABOVE_MAX_CAP")
            self.assertEqual(dropped["US.TGB"], "CHANGE_PCT_ABOVE_MAX_CAP")

            # NaN change_pct / rvol / rs_spy / intraday_range_pct / bool / None must not bypass gates
            nan_funnel = FunnelStageMetrics(trading_mode="DAY")
            nan_stocks = [
                {**_make_stock("US.NAN1", "NaN Chg", change_pct=float("nan")), "rs_spy": 1.0, "intraday_range_pct": 0.05},
                {**_make_stock("US.BOOL", "Bool Chg", change_pct=True), "rs_spy": 1.0, "intraday_range_pct": 0.05},
                {**_make_stock("US.NAN2", "NaN RVOL", rvol_15m=float("nan")), "rs_spy": 1.0, "intraday_range_pct": 0.05},
                {**_make_stock("US.NAN3", "NaN RS"), "rs_spy": float("nan"), "intraday_range_pct": 0.05},
                {**_make_stock("US.NAN4", "NaN Vol"), "rs_spy": 1.0, "intraday_range_pct": float("nan")},
                {**_make_stock("US.NONE1", "None Chg", change_pct=None), "rs_spy": 1.0, "intraday_range_pct": 0.05},
            ]
            nan_passed = cs.evaluate_momentum_lane(nan_stocks, funnel=nan_funnel)
            self.assertEqual(nan_passed, [])
            nan_reasons = {d["symbol"]: d["reason"] for d in nan_funnel.dropped_reasons}
            self.assertEqual(nan_reasons, {
                "US.NAN1": "INVALID_CHANGE_PCT",
                "US.BOOL": "INVALID_CHANGE_PCT",
                "US.NAN2": "INVALID_RVOL",
                "US.NAN3": "INVALID_RS_SPY",
                "US.NAN4": "INVALID_VOLATILITY",
                "US.NONE1": "INVALID_CHANGE_PCT",
            })

    def test_multi_theme_order_symmetry_and_ordinal_telemetry(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            now = datetime.now(timezone.utc).isoformat()
            _create_sector_db(
                tmp / "agent_activity.sqlite",
                [
                    ("A1", "Metals & Mining", "copper,mining", now),
                    ("A2", "Metals & Mining", "mining,copper", now),
                    ("A3", "Metals & Mining", "copper", now),
                    ("A4", "Metals & Mining", "mining", now),
                    ("A5", "Metals & Mining", "copper,mining", now),
                ],
            )
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "wl.json", trading_mode="DAY")
            funnel = FunnelStageMetrics(trading_mode="DAY")
            mom = [
                {**_make_stock(f"US.A{i}", f"Alpha {i}", change_pct=5.0), "lane": "MOMENTUM", "lane_score": 100.0 - i, "rs_spy": 4.0}
                for i in range(1, 6)
            ]
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", 2), \
                 mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_LANE", 5):
                wl = cs.enrich_kline_gate(mom, [], funnel=funnel)
            self.assertEqual([s.symbol for s in wl], ["US.A1", "US.A2"])
            self.assertEqual(funnel.cluster_capped_count, 3)
            actuals = [d["actual_value"] for d in funnel.dropped_reasons if d["reason"] == "CLUSTER_CAP_REACHED"]
            # A3 is 3rd copper seen, A4 is 3rd metals_&_mining seen, A5 is 4th copper seen
            self.assertEqual(actuals, [3.0, 3.0, 4.0])

    def test_theme_and_industry_both_enforced_and_all_fallback_keywords_collected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            now = datetime.now(timezone.utc).isoformat()
            _create_sector_db(
                tmp / "agent_activity.sqlite",
                [
                    ("FCX", "Metals & Mining", "copper", now),
                    ("SCCO", "Metals & Mining", "copper", now),
                    ("HBM", "Metals & Mining", "", now),
                ],
            )
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "wl.json", trading_mode="DAY")
            funnel = FunnelStageMetrics(trading_mode="DAY")
            mom = [
                {**_make_stock("US.FCX", "Freeport-McMoRan", change_pct=12.0), "lane": "MOMENTUM", "lane_score": 95.0, "rs_spy": 11.0},
                {**_make_stock("US.SCCO", "Southern Copper", change_pct=5.0), "lane": "MOMENTUM", "lane_score": 90.0, "rs_spy": 4.0},
                {**_make_stock("US.HBM", "Hudbay Minerals", change_pct=13.0), "lane": "MOMENTUM", "lane_score": 85.0, "rs_spy": 12.0},
                {**_make_stock("US.TGB", "Taseko Mines", change_pct=10.0), "lane": "MOMENTUM", "lane_score": 80.0, "rs_spy": 9.0},
            ]
            from screener.src.cloud_screener import resolve_cluster_keys
            self.assertEqual(resolve_cluster_keys("US.CM", "Copper Mining Corp"), ("copper", "mining"))
            # Generic cached industry ("Materials", theme="") must still merge name keywords
            self.assertEqual(
                resolve_cluster_keys("US.GEN", "General Copper Corp", cache_map={"GEN": ("materials",)}),
                ("copper", "materials"),
            )
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", 2), \
                 mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_LANE", 5):
                wl = cs.enrich_kline_gate(mom, [], funnel=funnel)
            self.assertEqual([s.symbol for s in wl], ["US.FCX", "US.SCCO"])
            self.assertEqual(funnel.cluster_capped_count, 2)

    def test_copper_miners_capped_at_2_per_lane_and_no_quota_backfill(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            now = datetime.now(timezone.utc).isoformat()
            _create_sector_db(
                tmp / "agent_activity.sqlite",
                [
                    ("HBM", "Metals & Mining", "copper", now),
                    ("FCX", "Metals & Mining", "copper", now),
                    ("SCCO", "Metals & Mining", "copper", now),
                    ("ERO", "Metals & Mining", "copper", now),
                    ("TGB", "Metals & Mining", "copper", now),
                    ("KC", "Cloud Services", "", now),
                ],
            )
            # Limit 30d quota to 2 to verify no backfill after QUOTA_30D_EXHAUSTED
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=2, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "wl.json", trading_mode="DAY")
            funnel = FunnelStageMetrics(trading_mode="DAY")
            mom = [
                {**_make_stock("US.HBM", "Hudbay Minerals", change_pct=13.0), "lane": "MOMENTUM", "lane_score": 95.0, "rs_spy": 12.0},
                {**_make_stock("US.FCX", "Freeport-McMoRan", change_pct=12.5), "lane": "MOMENTUM", "lane_score": 92.0, "rs_spy": 11.5},
                {**_make_stock("US.SCCO", "Southern Copper", change_pct=4.5), "lane": "MOMENTUM", "lane_score": 88.0, "rs_spy": 4.0},
                {**_make_stock("US.ERO", "Ero Copper", change_pct=5.0), "lane": "MOMENTUM", "lane_score": 85.0, "rs_spy": 4.5},
                {**_make_stock("US.TGB", "Taseko Mines", change_pct=14.0), "lane": "MOMENTUM", "lane_score": 84.0, "rs_spy": 13.0},
                {**_make_stock("US.KC", "Kingsoft Cloud", change_pct=5.5), "lane": "MOMENTUM", "lane_score": 70.0, "rs_spy": 5.0},
            ]
            # Per-lane cap allows copper in SETUP independently
            setup = [
                {**_make_stock("US.SCCO", "Southern Copper", change_pct=0.5, rvol_15m=0.8), "lane": "SETUP", "lane_score": 80.0, "rs_spy": 1.0},
            ]
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", 2), \
                 mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_LANE", 5):
                wl = cs.enrich_kline_gate(mom, setup, funnel=funnel)
            self.assertEqual([s.symbol for s in wl], ["US.HBM", "US.FCX"])
            self.assertEqual(funnel.cluster_capped_count, 3)
            self.assertTrue(any(d["reason"] == "CLUSTER_CAP_REACHED" for d in funnel.dropped_reasons))
            self.assertTrue(any(d["reason"] == "QUOTA_30D_EXHAUSTED" and d["symbol"] == "US.KC" for d in funnel.dropped_reasons))

    def test_cluster_cap_disabled_when_zero_and_dynamic_override_to_one(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs = CloudScreener(quota_tracker=tracker, output_file=tmp / "wl.json", trading_mode="DAY")
            mom = [
                {**_make_stock("US.SCCO", "Southern Copper", change_pct=5.0), "lane": "MOMENTUM", "lane_score": 90.0, "rs_spy": 4.0},
                {**_make_stock("US.ERO", "Ero Copper", change_pct=4.5), "lane": "MOMENTUM", "lane_score": 85.0, "rs_spy": 3.5},
                {**_make_stock("US.FCX", "Freeport Copper", change_pct=6.0), "lane": "MOMENTUM", "lane_score": 80.0, "rs_spy": 5.0},
            ]
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", 0):
                wl0 = cs.enrich_kline_gate(mom, [], funnel=FunnelStageMetrics(trading_mode="DAY"))
                self.assertEqual([s.symbol for s in wl0], ["US.SCCO", "US.ERO", "US.FCX"])
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", 1):
                wl1 = cs.enrich_kline_gate(mom, [], funnel=FunnelStageMetrics(trading_mode="DAY"))
                self.assertEqual([s.symbol for s in wl1], ["US.SCCO"])

    def test_e2e_process_and_save_mixed_snapshot(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            now = datetime.now(timezone.utc).isoformat()
            _create_sector_db(
                tmp / "agent_activity.sqlite",
                [
                    ("HBM", "Metals & Mining", "copper", now),
                    ("FCX", "Metals & Mining", "copper", now),
                    ("SCCO", "Metals & Mining", "copper", now),
                    ("ERO", "Metals & Mining", "copper", now),
                    ("KC", "Cloud Services", "", now),
                ],
            )
            tracker = QuotaTracker(db_path=tmp / "q.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            wl_path = tmp / "watchlist.json"
            cs = CloudScreener(quota_tracker=tracker, output_file=wl_path, trading_mode="DAY")
            raw = [
                _make_stock("US.STRC", "STRATEGY INC VAR RT SER A PERP", price=99.3, change_pct=0.23, rvol_15m=1.0),
                _make_stock("US.TGB", "Taseko Mines", price=7.19, change_pct=24.18, rvol_15m=4.0, high=7.5, low=6.0),
                _make_stock("US.HBM", "Hudbay Minerals", price=20.44, change_pct=13.05, rvol_15m=3.5, high=21.0, low=18.5),
                _make_stock("US.FCX", "Freeport-McMoRan", price=56.30, change_pct=12.53, rvol_15m=3.2, high=57.0, low=51.0),
                _make_stock("US.SCCO", "Southern Copper", price=145.92, change_pct=4.53, rvol_15m=3.3, high=148.0, low=140.0),
                _make_stock("US.ERO", "Ero Copper", price=20.19, change_pct=4.99, rvol_15m=2.8, high=20.7, low=19.2),
                _make_stock("US.KC", "Kingsoft Cloud", price=6.68, change_pct=5.53, rvol_15m=2.9, high=6.9, low=6.3),
            ]
            with mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_CLUSTER", 2), \
                 mock.patch.object(ScreenerConfig, "MAX_CANDIDATES_PER_LANE", 5):
                out = cs.process_and_save(raw, spy_change_pct=0.5, source="REAL")

            symbols = [s.symbol for s in out.watchlist]
            self.assertNotIn("US.STRC", symbols)
            self.assertNotIn("US.TGB", symbols)
            self.assertIn("US.KC", symbols)
            copper_selected = [s for s in symbols if s in {"US.HBM", "US.FCX", "US.SCCO", "US.ERO"}]
            self.assertEqual(len(copper_selected), 2)
            self.assertEqual(out.funnel.non_common_filtered_count, 1)
            self.assertEqual(out.funnel.cluster_capped_count, 2)
            # Pre-cap count stays 5 (HBM, FCX, SCCO, ERO, KC)
            self.assertEqual(out.funnel.lane_momentum_candidates, 5)
            persisted = json.loads(wl_path.read_text())
            self.assertEqual(persisted["funnel"]["non_common_filtered_count"], 1)
            self.assertEqual(persisted["funnel"]["cluster_capped_count"], 2)


if __name__ == "__main__":
    unittest.main()
