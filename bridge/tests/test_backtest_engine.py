"""Unit, BVA, branch coverage, mutation, and CLI E2E tests for Phase 1 backtest engine."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge.src.backtest_cache import BacktestKlineCache
from bridge.src.backtest_engine import (
    BacktestConfig,
    _open_readonly,
    main as backtest_main,
    run_backtest,
)
from bridge.src.config import BridgeConfig


def _create_source_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE paper_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_order_id TEXT,
                order_id TEXT,
                cycle_id TEXT,
                symbol TEXT,
                order_side TEXT,
                quantity REAL,
                entry_price REAL,
                stop_loss_price REAL,
                take_profit_price REAL,
                status TEXT,
                source TEXT,
                created_at TEXT,
                trading_mode TEXT,
                market_price REAL,
                dealt_qty REAL,
                dealt_avg_price REAL,
                borrowed_amount REAL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE pipeline_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id TEXT,
                symbol TEXT,
                flow_type TEXT,
                candidate_json TEXT,
                status TEXT,
                created_at TEXT
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


class TestBacktestCache(unittest.TestCase):
    def test_cache_hit_skips_fetcher_and_malformed_dropped(self) -> None:
        calls = []

        def fake_fetcher(sym: str, interval: str, s: str, e: str):
            calls.append((sym, interval, s, e))
            return {
                "status": "OK",
                "candles": [
                    {"time": "2026-12-22 10:00:00", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000},
                    {"time": "2026-12-22 10:05:00", "open": float("nan"), "high": 102, "low": 99, "close": 101, "volume": 10},
                    {"time": "2026-12-22 10:10:00", "open": 100, "high": 98, "low": 99, "close": 100, "volume": 10},
                    {"time": "2026-12-22 10:15:00", "open": 105, "high": 102, "low": 99, "close": 100, "volume": 10},
                    {"time": "2026-12-22 10:20:00", "open": 100, "high": 105, "low": 101, "close": 100, "volume": 10},
                    {"time": "", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10},
                ],
            }

        with tempfile.TemporaryDirectory() as tmp:
            cache = BacktestKlineCache(Path(tmp) / "cache.sqlite", fetcher=fake_fetcher, max_new_fetches=5)
            bars1 = cache.get_bars("US.AAPL", "5m", "2026-12-22", "2026-12-22")
            bars2 = cache.get_bars("US.AAPL", "5m", "2026-12-22", "2026-12-22")
            self.assertEqual(len(bars1), 1)
            self.assertEqual(len(bars2), 1)
            self.assertEqual(len(calls), 2)
            self.assertEqual(cache.cache_hits, 0)
            self.assertEqual(cache.dropped_malformed_bars, 10)
            # Dropped malformed bars must NOT poison fetch_log; clean fetch hits cache.
            self.assertFalse(cache.has_covering_range("US.AAPL", "5m", "2026-12-22", "2026-12-22"))
            cache_clean = BacktestKlineCache(
                Path(tmp) / "cache_clean.sqlite",
                fetcher=lambda sym, interval, s, e: (
                    calls.append((sym, "clean")),
                    {
                        "status": "OK",
                        "is_complete": True,
                        "candles": [
                            {"time": "2026-12-22 10:00:00", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000},
                        ],
                    },
                )[1],
                max_new_fetches=5,
            )
            cache_clean.get_bars("US.AAPL", "5m", "2026-12-22", "2026-12-22")
            cache_clean.get_bars("US.AAPL", "5m", "2026-12-22", "2026-12-22")
            self.assertEqual(cache_clean.cache_hits, 1)

            # Missing completeness metadata must NOT permanently mark fetch_log covered
            cache_unknown = BacktestKlineCache(
                Path(tmp) / "cache_unknown.sqlite",
                fetcher=lambda sym, interval, s, e: {
                    "status": "OK",
                    "candles": [
                        {"time": "2026-12-22 10:00:00", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000},
                    ],
                },
                max_new_fetches=5,
            )
            cache_unknown.get_bars("US.AAPL", "5m", "2026-12-22", "2026-12-22")
            self.assertFalse(cache_unknown.has_covering_range("US.AAPL", "5m", "2026-12-22", "2026-12-22"))

            # Non-sequence candles payload handled safely without crashing
            cache_bad_seq = BacktestKlineCache(
                Path(tmp) / "cache_bad_seq.sqlite",
                fetcher=lambda sym, interval, s, e: {"status": "OK", "is_complete": True, "candles": {"bad": 1}},
                max_new_fetches=5,
            )
            self.assertEqual(cache_bad_seq.get_bars("US.AAPL", "5m", "2026-12-22", "2026-12-22"), [])

            # Contiguous split ranges in fetch_log merge as covering
            cache_merge = BacktestKlineCache(Path(tmp) / "cache_merge.sqlite", allow_fetch=False)
            cache_merge.store_bars(
                "US.AAPL",
                "day",
                [{"time": "2026-12-21T00:00:00Z", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}],
                "2026-12-21",
                "2026-12-21",
            )
            cache_merge.store_bars(
                "US.AAPL",
                "day",
                [{"time": "2026-12-22T00:00:00Z", "open": 101, "high": 102, "low": 100, "close": 101, "volume": 10}],
                "2026-12-22",
                "2026-12-22",
            )
            self.assertTrue(cache_merge.has_covering_range("US.AAPL", "day", "2026-12-21", "2026-12-22"))
            merged_bars = cache_merge.get_bars("US.AAPL", "day", "2026-12-21", "2026-12-22")
            self.assertEqual([b["bar_date"] for b in merged_bars], ["2026-12-21", "2026-12-22"])

    def test_max_new_fetches_and_quota_guard(self) -> None:
        calls = []

        def fake_fetcher(sym: str, interval: str, s: str, e: str):
            calls.append(sym)
            return {"status": "OK", "candles": []}

        with tempfile.TemporaryDirectory() as tmp:
            cache = BacktestKlineCache(
                Path(tmp) / "c1.sqlite",
                fetcher=fake_fetcher,
                max_new_fetches=0,
            )
            cache.get_bars("US.MSFT", "5m", "2026-12-22", "2026-12-22")
            self.assertEqual(calls, [])

            cache_quota = BacktestKlineCache(
                Path(tmp) / "c2.sqlite",
                fetcher=fake_fetcher,
                quota_fn=lambda: {"remaining_quota": 0},
                max_new_fetches=5,
            )
            cache_quota.get_bars("US.MSFT", "5m", "2026-12-22", "2026-12-22")
            self.assertEqual(calls, [])

            cache_err = BacktestKlineCache(
                Path(tmp) / "c3.sqlite",
                fetcher=fake_fetcher,
                quota_fn=lambda: (_ for _ in ()).throw(RuntimeError("boom")),
                max_new_fetches=5,
            )
            cache_err.get_bars("US.MSFT", "5m", "2026-12-22", "2026-12-22")
            self.assertEqual(calls, [])

            cache_unlimited = BacktestKlineCache(
                Path(tmp) / "c_unlimited.sqlite",
                fetcher=fake_fetcher,
                max_new_fetches=None,
            )
            for i in range(25):
                cache_unlimited.get_bars(f"US.SYM{i}", "5m", "2026-12-22", "2026-12-22")
            self.assertEqual(len(calls), 25)
            self.assertEqual(cache_unlimited.new_fetches_used, 25)
            self.assertIsNone(cache_unlimited.max_new_fetches)

    def test_negative_max_fetches_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                BacktestKlineCache(Path(tmp) / "c.sqlite", max_new_fetches=-1)
            with self.assertRaises(ValueError):
                BacktestKlineCache(Path(tmp) / "c2.sqlite", max_new_fetches=True)  # type: ignore[arg-type]


class TestBacktestEngine(unittest.TestCase):
    def test_config_validation_bva(self) -> None:
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-25", to_date="2026-12-20")
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="bad-date")
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", sl_pct=0.0)
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", sl_pct=1.0)
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", tp_pct=float("nan"))
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", tp_pct=1.0)
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", trading_mode="DAY", eod_cutoff="09:00:00")
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", trading_mode="DAY", entry_cutoff="15:55:00", eod_cutoff="15:50:00")
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", slippage_bps=-1.0)
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", slippage_bps=10000.0)
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", min_rvol=-0.5)
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-20", to_date="2026-12-20", entry_start="14:45:00", entry_cutoff="14:45:00")

        # Completed NY trading date boundary validation (16:00 ET RTH close cutoff, EST & EDT)
        from datetime import datetime, timezone
        from unittest.mock import patch
        from bridge.src import backtest_engine as be_mod

        est_before = datetime(2026, 12, 31, 20, 59, 59, tzinfo=timezone.utc)  # 15:59:59 EST
        est_at = datetime(2026, 12, 31, 21, 0, 0, tzinfo=timezone.utc)       # 16:00:00 EST
        est_shot = datetime(2026, 12, 31, 23, 40, 19, tzinfo=timezone.utc)   # 18:40:19 EST (screenshot case)
        edt_before = datetime(2026, 7, 15, 19, 59, 59, tzinfo=timezone.utc)  # 15:59:59 EDT
        edt_at = datetime(2026, 7, 15, 20, 0, 0, tzinfo=timezone.utc)        # 16:00:00 EDT

        class _FixedDateTime(datetime):
            _now = est_before

            @classmethod
            def now(cls, tz=None):
                return cls._now.astimezone(tz) if tz is not None else cls._now.replace(tzinfo=None)

        with patch.object(be_mod, "datetime", _FixedDateTime):
            _FixedDateTime._now = est_before
            self.assertEqual(be_mod.max_allowed_ny_date(), "2026-12-30")
            self.assertEqual(BacktestConfig(from_date="2026-12-30", to_date="2026-12-30").to_date, "2026-12-30")
            with self.assertRaises(ValueError):
                BacktestConfig(from_date="2026-12-30", to_date="2026-12-31")

            _FixedDateTime._now = est_at
            self.assertEqual(be_mod.max_allowed_ny_date(), "2026-12-31")
            self.assertEqual(BacktestConfig(from_date="2026-12-31", to_date="2026-12-31").to_date, "2026-12-31")
            with self.assertRaises(ValueError):
                BacktestConfig(from_date="2026-12-31", to_date="2027-01-01")

            # Regression: screenshot case (2027-01-01 07:40:19 MYT = 2026-12-31 18:40:19 EST)
            _FixedDateTime._now = est_shot
            self.assertEqual(be_mod.max_allowed_ny_date(), "2026-12-31")
            self.assertEqual(BacktestConfig(from_date="2026-12-30", to_date="2026-12-31").to_date, "2026-12-31")
            with self.assertRaises(ValueError):
                BacktestConfig(from_date="2026-12-31", to_date="2027-01-01")

            _FixedDateTime._now = edt_before
            self.assertEqual(be_mod.max_allowed_ny_date(), "2026-07-14")
            with self.assertRaises(ValueError):
                BacktestConfig(from_date="2026-07-14", to_date="2026-07-15")

            _FixedDateTime._now = edt_at
            self.assertEqual(be_mod.max_allowed_ny_date(), "2026-07-15")
            self.assertEqual(BacktestConfig(from_date="2026-07-15", to_date="2026-07-15").to_date, "2026-07-15")
            with self.assertRaises(ValueError):
                BacktestConfig(from_date="2026-07-15", to_date="2026-07-16")

    def test_candidate_dynamic_sizing_rule1_zero_qty_filtered(self) -> None:
        from bridge.src.backtest_engine import _check_entry_eligibility, _load_records
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            _create_source_db(db)
            conn = sqlite3.connect(str(db))
            conn.execute(
                "INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, status, candidate_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("c1", "US.HIGH", "BUY", "APPROVED", json.dumps({"price": 500.0, "trading_mode": "DAY"}), "2026-12-22T15:00:00Z"),
            )
            conn.commit()
            conn.close()
            # $100 equity @ 1% = $1 max risk; $500 * 2% SL = $10/sh risk => qty_by_risk=0 => FILTERED_OUT:RULE1_ZERO_QTY.
            cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", source="candidates", starting_equity=100.0, sl_pct=0.02)
            recs, _ = _load_records(db, cfg)
            high_rec = [r for r in recs if r["symbol"] == "US.HIGH"][0]
            self.assertEqual(high_rec["quantity"], 0)
            self.assertEqual(high_rec["status"], "FILTERED_OUT:RULE1_ZERO_QTY")
            reason, _ = _check_entry_eligibility(high_rec, cfg)
            self.assertEqual(reason, "FILTERED_OUT:RULE1_ZERO_QTY")

    def test_readonly_uri_rejects_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "source #1.sqlite"
            _create_source_db(db)
            conn = _open_readonly(db)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("CREATE TABLE forbidden (x INT)")
            finally:
                conn.close()

    def test_empty_db_returns_zero_summary_no_nan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            _create_source_db(db)
            cache = BacktestKlineCache(Path(tmp) / "cache.sqlite", allow_fetch=False)
            res = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-22"))
            self.assertEqual(res["summary"]["total_records"], 0)
            self.assertIsNone(res["summary"]["profit_factor"])
            json.dumps(res, allow_nan=False)

    def test_same_bar_sl_tp_resolves_sl_first_and_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            _create_source_db(db)
            conn = sqlite3.connect(str(db))
            conn.executemany(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, created_at,
                    trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    # Exactly 09:45:00 NY (included) — bar touches both SL (98) and TP (104) -> SL first
                    ("c1", "o1", "cyc1", "US.AAPL", "BUY", 10, 100.0, 98.0, 104.0, "FILLED", "2026-12-22T14:45:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
                    # Exactly 14:45:00 NY (excluded)
                    ("c2", "o2", "cyc2", "US.AAPL", "BUY", 10, 100.0, 98.0, 104.0, "FILLED", "2026-12-22T19:45:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
                    # Cancelled order (filtered out)
                    ("c3", "o3", "cyc3", "US.AAPL", "BUY", 10, 100.0, 98.0, 104.0, "CANCELLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 0, 0.0, 0.0),
                ],
            )
            conn.commit()
            conn.close()

            cache = BacktestKlineCache(Path(tmp) / "cache.sqlite", allow_fetch=False)
            cache.store_bars(
                "US.AAPL",
                "5m",
                [
                    {"time": "2026-12-22 09:45:00", "open": 100.0, "high": 106.0, "low": 97.0, "close": 102.0, "volume": 1000},
                ],
                "2026-12-22",
                "2026-12-22",
            )
            res = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-22"))
            by_id = {t["ref_id"]: t for t in res["trades"]}
            self.assertEqual(by_id["o1"]["exit_reason"], "STOP_LOSS")
            self.assertEqual(by_id["o1"]["exit_price"], 98.0)
            self.assertEqual(by_id["o2"]["exit_reason"], "FILTERED_OUT:OUTSIDE_RULE6_WINDOW")
            self.assertEqual(by_id["o3"]["exit_reason"], "FILTERED_OUT:CANCELLED")
            self.assertEqual(res["summary"]["executed_trades"], 1)
            self.assertEqual(res["summary"]["filtered_out"], 2)

    def test_day_eod_cutoff_and_swing_short_interest_and_dynamic_fee(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            _create_source_db(db)
            conn = sqlite3.connect(str(db))
            conn.executemany(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, created_at,
                    trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("d1", "od1", "cy1", "US.SPY", "BUY", 10, 100.0, 90.0, 120.0, "FILLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
                    ("s1", "os1", "cy2", "US.NVDA", "SHORT", 10, 200.0, 220.0, 150.0, "FILLED", "2026-12-22T15:00:00+00:00", "SWING", 200.0, 10, 200.0, 0.0),
                ],
            )
            conn.commit()
            conn.close()

            cache = BacktestKlineCache(Path(tmp) / "cache.sqlite", allow_fetch=False)
            cache.store_bars(
                "US.SPY",
                "5m",
                [
                    {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 500},
                    # Cutoff bar has wild low (80) & high (130) after 15:50 open -> MUST exit at open (103), not SL/TP
                    {"time": "2026-12-22 15:50:00", "open": 103.0, "high": 130.0, "low": 80.0, "close": 103.0, "volume": 500},
                    {"time": "2026-12-22 15:55:00", "open": 105.0, "high": 106.0, "low": 104.0, "close": 105.0, "volume": 500},
                ],
                "2026-12-22",
                "2026-12-24",
            )
            cache.store_bars(
                "US.NVDA",
                "5m",
                [
                    {"time": "2026-12-22 10:00:00", "open": 200.0, "high": 201.0, "low": 198.0, "close": 199.0, "volume": 500},
                    {"time": "2026-12-24 12:00:00", "open": 190.0, "high": 191.0, "low": 188.0, "close": 190.0, "volume": 500},
                ],
                "2026-12-22",
                "2026-12-24",
            )

            cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-24", slippage_bps=5.0)
            res_default = run_backtest(db, cache, cfg)
            by_id = {t["ref_id"]: t for t in res_default["trades"]}
            self.assertEqual(by_id["od1"]["exit_reason"], "EOD_CUTOFF")
            self.assertAlmostEqual(by_id["od1"]["exit_price"], round(103.0 * (1.0 - 0.0005), 4), places=4)
            self.assertEqual(by_id["os1"]["exit_reason"], "MARK_TO_MARKET")
            self.assertEqual(by_id["os1"]["holding_nights"], 2)
            self.assertGreater(by_id["os1"]["interest_fee"], 0.0)
            self.assertGreater(by_id["od1"]["est_fees"], 0.0)

            with patch.object(BridgeConfig, "MOOMOO_PLATFORM_FEE", 2.50):
                res_override = run_backtest(db, cache, cfg)
            self.assertGreater(res_override["summary"]["est_fees"], res_default["summary"]["est_fees"])
            self.assertLess(res_override["summary"]["net_pnl"], res_default["summary"]["net_pnl"])

    def test_candidates_source_and_cli_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            cache_db = Path(tmp) / "cache.sqlite"
            out_file = Path(tmp) / "out.json"
            _create_source_db(db)
            conn = sqlite3.connect(str(db))
            conn.executemany(
                """
                INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        "cyc1",
                        "US.TSLA",
                        "BUY",
                        json.dumps({"price": 250.0, "rvol_15m": 2.1, "trading_mode": "DAY"}),
                        "L1_TECHNICAL",
                        "2026-12-22T15:00:00+00:00",
                    ),
                    (
                        "cyc2",
                        "US.TSLA",
                        "BUY",
                        json.dumps({"price": 250.0, "rvol_15m": 0.9, "trading_mode": "DAY"}),
                        "L1_TECHNICAL",
                        "2026-12-22T15:05:00+00:00",
                    ),
                    (
                        "cyc3",
                        "US.TSLA",
                        "BUY",
                        "{broken-json",
                        "L1_TECHNICAL",
                        "2026-12-22T15:10:00+00:00",
                    ),
                ],
            )
            conn.commit()
            conn.close()

            def fake_fetcher(sym: str, interval: str, s: str, e: str):
                return {
                    "status": "OK",
                    "candles": [
                        {"time": "2026-12-22 10:00:00", "open": 250.0, "high": 265.0, "low": 249.0, "close": 262.0, "volume": 1000},
                    ],
                }

            rc = backtest_main(
                [
                    "--db", str(db),
                    "--cache-db", str(cache_db),
                    "--from", "2026-12-22",
                    "--to", "2026-12-22",
                    "--source", "candidates",
                    "--min-rvol", "1.5",
                    "--tp-pct", "0.04",
                    "--out", str(out_file),
                ],
                fetcher=fake_fetcher,
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["executed_trades"], 1)
            self.assertEqual(payload["summary"]["filtered_out"], 2)
            self.assertEqual(payload["trades"][0]["exit_reason"], "TAKE_PROFIT")
            self.assertIn("survivorship bias", payload["meta"]["bias_note"])

            rc_bad = backtest_main(
                ["--db", str(db), "--cache-db", str(cache_db), "--from", "2026-12-25", "--to", "2026-12-20"]
            )
            self.assertEqual(rc_bad, 1)

    def test_gate_b_regressions_exits_monitoring_unfilled_rvol_short_margin(self) -> None:
        fetch_calls = []

        def spy_fetcher(sym: str, interval: str, s: str, e: str):
            fetch_calls.append(sym)
            return {
                "status": "OK",
                "candles": [
                    {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 105.0, "low": 94.0, "close": 100.0, "volume": 1000},
                    {"time": "2026-12-24 12:00:00", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000},
                ],
            }

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            _create_source_db(db)
            conn = sqlite3.connect(str(db))
            conn.executemany(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, created_at,
                    trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    # Closing exit order -> MUST be excluded (not replayed as SHORT!)
                    ("EXIT-1", "ORD-EXIT-1", "EXIT-20261222", "US.EXIT", "SELL", 10, 100.0, 0.0, 0.0, "FILLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
                    # Unfilled pending order -> FILTERED_OUT:UNFILLED (and must NOT fetch K-line!)
                    ("p1", "op1", "cyc1", "US.PEND", "BUY", 10, 100.0, 98.0, 104.0, "SUBMITTED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 0, 0.0, 0.0),
                    # SHORT entry same-bar SL (103) + TP (95) touch -> SL first
                    ("sh1", "os1", "cyc2", "US.SHRT", "SHORT", 10, 100.0, 103.0, 95.0, "FILLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
                    # SWING LONG with borrowed_amount -> margin interest > 0
                    ("sw1", "ow1", "cyc3", "US.MARG", "BUY", 10, 100.0, 80.0, 150.0, "FILLED", "2026-12-22T15:00:00+00:00", "SWING", 100.0, 10, 100.0, 500.0),
                ],
            )
            conn.executemany(
                """
                INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    # Held monitoring row -> MUST be excluded (not SHORT entry!)
                    ("cyc-m", "US.HELD", "SELL", json.dumps({"price": 100.0, "is_held": True, "is_monitoring_only": True, "trading_mode": "DAY"}), "L1_MONITOR", "2026-12-22T15:00:00+00:00"),
                    # Candidate missing rvol_15m -> rejected when min_rvol is set (no fetch!)
                    ("cyc-r", "US.NORV", "BUY", json.dumps({"price": 100.0, "trading_mode": "DAY"}), "L1_TECHNICAL", "2026-12-22T15:00:00+00:00"),
                ],
            )
            conn.commit()
            conn.close()

            cache = BacktestKlineCache(Path(tmp) / "cache.sqlite", fetcher=spy_fetcher, max_new_fetches=10)
            res = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-24", source="orders"))
            self.assertEqual(res["meta"]["excluded_exit_rows"], 1)
            by_id = {t["ref_id"]: t for t in res["trades"]}
            self.assertNotIn("ORD-EXIT-1", by_id)
            self.assertEqual(by_id["op1"]["exit_reason"], "FILTERED_OUT:UNFILLED")
            self.assertEqual(by_id["os1"]["exit_reason"], "STOP_LOSS")
            self.assertEqual(by_id["os1"]["exit_price"], 103.0)
            self.assertEqual(by_id["ow1"]["holding_nights"], 2)
            self.assertGreater(by_id["ow1"]["interest_fee"], 0.0)
            self.assertNotIn("US.PEND", fetch_calls)
            self.assertNotIn("US.EXIT", fetch_calls)

            # min_rvol on orders (where rvol_15m is None) must filter out, never bypass
            fetch_calls.clear()
            res_rvol = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-24", source="orders", min_rvol=1.5))
            self.assertEqual(res_rvol["summary"]["executed_trades"], 0)
            by_id_rvol = {t["ref_id"]: t for t in res_rvol["trades"]}
            self.assertEqual(by_id_rvol["op1"]["exit_reason"], "FILTERED_OUT:UNFILLED")
            self.assertEqual(by_id_rvol["os1"]["exit_reason"], "FILTERED_OUT:MISSING_RVOL")
            self.assertEqual(by_id_rvol["ow1"]["exit_reason"], "FILTERED_OUT:MISSING_RVOL")
            self.assertEqual(fetch_calls, [])

            # Candidate monitoring row excluded & missing rvol rejected with 0 fetches
            res_cand = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-24", source="candidates", min_rvol=1.5))
            self.assertEqual(res_cand["meta"]["excluded_monitoring_rows"], 1)
            self.assertEqual(len(res_cand["trades"]), 1)
            self.assertEqual(res_cand["trades"][0]["exit_reason"], "FILTERED_OUT:MISSING_RVOL")
            self.assertEqual(fetch_calls, [])

    def test_gate_b_round2_regressions(self) -> None:
        # 1. One-sided inverted entry window rejected
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", entry_start="15:00:00")
        with self.assertRaises(ValueError):
            BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", entry_cutoff="09:00:00")

        # 2. Empty OK fetch does NOT poison fetch_log
        with tempfile.TemporaryDirectory() as tmp:
            cache = BacktestKlineCache(
                Path(tmp) / "empty.sqlite",
                fetcher=lambda sym, interval, s, e: {"status": "OK", "candles": []},
                max_new_fetches=5,
            )
            cache.get_bars("US.EMPTY", "5m", "2026-12-22", "2026-12-22")
            self.assertFalse(cache.has_covering_range("US.EMPTY", "5m", "2026-12-22", "2026-12-22"))

        # 3. SWING K_DAY bar strictly after entry date (no same-day look-ahead bias!),
        #    gap-through SL fill, losing fee_drag_pct, non-EXIT SELL row excluded,
        #    placeholder order_id dedup safety, partial/mid-session cache guard,
        #    DST fall-back equity curve ordering, CLI fetcher=None fails loudly
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "src.sqlite"
            cache_db = Path(tmp) / "cache.sqlite"
            _create_source_db(db)
            conn = sqlite3.connect(str(db))
            conn.executemany(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, created_at,
                    trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    # Plain SELL with non-zero SL/TP must be excluded as exit (never sign-flipped to LONG)
                    ("s-plain", "ord-plain-sell", "cyc-1", "US.GAP", "SELL", 10, 100.0, 105.0, 90.0, "FILLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
                    # Two distinct SWING orders sharing placeholder order_id="N/A" must NOT collapse
                    ("c-na-1", "N/A", "cyc-2", "US.GAP", "BUY", 10, 100.0, 98.0, 110.0, "FILLED", "2026-12-22T15:00:00+00:00", "SWING", 100.0, 10, 100.0, 0.0),
                    ("c-na-2", "N/A", "cyc-3", "US.GAP", "BUY", 10, 100.0, 98.0, 110.0, "FILLED", "2026-12-22T15:05:00+00:00", "SWING", 100.0, 10, 100.0, 0.0),
                    # Same order_id: later cancelled row with equal dealt_qty must NOT overwrite filled row
                    ("c-dup-1", "ord-dup", "cyc-4", "US.GAP", "BUY", 10, 100.0, 98.0, 110.0, "FILLED", "2026-12-22T15:10:00+00:00", "SWING", 100.0, 10, 100.0, 0.0),
                    ("c-dup-2", "ord-dup", "cyc-4", "US.GAP", "BUY", 10, 100.0, 98.0, 110.0, "CANCELLED", "2026-12-22T15:11:00+00:00", "SWING", 100.0, 10, 0.0, 0.0),
                ],
            )
            conn.commit()
            conn.close()

            cache = BacktestKlineCache(cache_db, allow_fetch=False)
            cache.store_bars(
                "US.GAP",
                "day",
                [
                    # Entry day bar (12-22) has wild low 50 -> MUST be ignored (no look-ahead bias!)
                    {"time": "2026-12-22 00:00:00", "open": 100.0, "high": 120.0, "low": 50.0, "close": 100.0, "volume": 10000},
                    # Next day bar (12-23) opens at 95 (gapped below SL 98) -> fills at 95.0
                    {"time": "2026-12-23 00:00:00", "open": 95.0, "high": 97.0, "low": 94.0, "close": 96.0, "volume": 10000},
                ],
                "2026-12-22",
                "2026-12-23",
            )
            res = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-23", interval="day"))
            self.assertEqual(res["meta"]["excluded_exit_rows"], 1)
            self.assertEqual(res["summary"]["total_records"], 3)
            self.assertEqual(res["summary"]["executed_trades"], 3)
            ref_ids = [t["ref_id"] for t in res["trades"]]
            self.assertEqual(len(ref_ids), len(set(ref_ids)))
            self.assertIn("c-na-1", ref_ids)
            self.assertIn("c-na-2", ref_ids)
            for t in res["trades"]:
                self.assertEqual(t["exit_reason"], "STOP_LOSS")
                self.assertEqual(t["exit_price"], 95.0)
            self.assertLess(res["summary"]["gross_pnl"], 0.0)
            self.assertGreater(res["summary"]["fee_drag_pct"], 0.0)

            # Partial fetch must NOT poison fetch_log
            cache_partial = BacktestKlineCache(
                Path(tmp) / "partial.sqlite",
                fetcher=lambda sym, interval, s, e: {
                    "status": "OK",
                    "truncated": True,
                    "candles": [{"time": "2026-12-22 10:00:00", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}],
                },
                max_new_fetches=5,
            )
            cache_partial.get_bars("US.PART", "5m", "2026-12-22", "2026-12-22")
            self.assertFalse(cache_partial.has_covering_range("US.PART", "5m", "2026-12-22", "2026-12-22"))

            # DST fall-back chronological sort in equity_curve
            from bridge.src.backtest_engine import _compute_summary
            summary_dst, eq_dst = _compute_summary(
                [
                    {"symbol": "US.LATE", "exit_time": "2026-11-01T01:15:00-05:00", "exit_reason": "TAKE_PROFIT", "gross_pnl": 10, "est_fees": 0, "interest_fee": 0, "net_pnl": 10, "entry_price": 100, "quantity": 1},
                    {"symbol": "US.EARLY", "exit_time": "2026-11-01T01:45:00-04:00", "exit_reason": "TAKE_PROFIT", "gross_pnl": 5, "est_fees": 0, "interest_fee": 0, "net_pnl": 5, "entry_price": 100, "quantity": 1},
                ],
                1000.0,
            )
            self.assertEqual([p["symbol"] for p in eq_dst], ["US.EARLY", "US.LATE"])
            self.assertEqual(summary_dst["ending_equity"], 1015.0)

            rc_no_fetcher = backtest_main(
                ["--db", str(db), "--cache-db", str(cache_db), "--from", "2026-12-22", "--to", "2026-12-22"]
            )
            self.assertEqual(rc_no_fetcher, 1)

            # Same-path collision between --db and --cache-db (or --out) MUST fail closed
            rc_same_cache = backtest_main(
                ["--db", str(db), "--cache-db", str(db), "--from", "2026-12-22", "--to", "2026-12-22", "--no-fetch"]
            )
            self.assertEqual(rc_same_cache, 1)
            rc_same_out = backtest_main(
                ["--db", str(db), "--cache-db", str(cache_db), "--out", str(db), "--from", "2026-12-22", "--to", "2026-12-22", "--no-fetch"]
            )
            self.assertEqual(rc_same_out, 1)
            rc_wal_collision = backtest_main(
                ["--db", str(db), "--cache-db", f"{db}-wal", "--from", "2026-12-22", "--to", "2026-12-22", "--no-fetch"]
            )
            self.assertEqual(rc_wal_collision, 1)

            # trading_mode="ALL" + interval="day" filters DAY orders BEFORE fetching K-line
            day_fetch_calls = []
            conn_d = sqlite3.connect(str(db))
            conn_d.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, created_at,
                    trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("d-only", "ord-d-only", "cyc-d", "US.DAYONLY", "BUY", 10, 100.0, 98.0, 104.0, "FILLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
            )
            conn_d.commit()
            conn_d.close()
            cache_day = BacktestKlineCache(
                Path(tmp) / "cache_day.sqlite",
                fetcher=lambda sym, interval, s, e: (day_fetch_calls.append(sym), {"status": "OK", "is_complete": True, "candles": []})[1],
                max_new_fetches=5,
            )
            res_all_day = run_backtest(db, cache_day, BacktestConfig(from_date="2026-12-22", to_date="2026-12-23", interval="day", trading_mode="ALL"))
            by_id_day = {t["ref_id"]: t for t in res_all_day["trades"]}
            self.assertEqual(by_id_day["ord-d-only"]["exit_reason"], "FILTERED_OUT:DAILY_BARS_UNSUPPORTED_FOR_DAY")
            self.assertNotIn("US.DAYONLY", day_fetch_calls)
            # Ensure source DB was NOT polluted with cache tables
            src_conn = sqlite3.connect(str(db))
            tables = {r[0] for r in src_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            src_conn.close()
            self.assertNotIn("kline_bars", tables)
            self.assertNotIn("fetch_log", tables)

    def test_override_fields_bva_and_mode_exit_toggle(self) -> None:
        # BVA validation for new override fields
        for bad_kwargs in (
            {"max_buying_power": 0.0},
            {"max_buying_power": 49.99},
            {"max_buying_power": 100_000_001.0},
            {"max_buying_power": True},
            {"max_buying_power": float("nan")},
            {"scan_interval_seconds": 59},
            {"scan_interval_seconds": 3601},
            {"scan_interval_seconds": 120.5},
            {"scan_interval_seconds": False},
            {"mode_exit_enforcement_enabled": "yes"},
            {"allow_scale_in": 1},
        ):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad_kwargs}"):
                BacktestConfig(from_date="2026-12-22", to_date="2026-12-23", **bad_kwargs)

        ok = BacktestConfig(
            from_date="2026-12-22",
            to_date="2026-12-23",
            mode_exit_enforcement_enabled=False,
            allow_scale_in=True,
            max_buying_power=50.0,
            scan_interval_seconds=60,
        )
        self.assertEqual(ok.max_buying_power, 50.0)
        self.assertEqual(ok.scan_interval_seconds, 60)
        self.assertFalse(ok.mode_exit_enforcement_enabled)
        self.assertTrue(ok.allow_scale_in)

        # Behavior: mode_exit_enforcement_enabled=False skips DAY EOD cutoff and holds into next day
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "agent_activity.sqlite"
            conn = sqlite3.connect(str(db))
            conn.execute(
                """
                CREATE TABLE paper_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT, order_id TEXT, cycle_id TEXT, symbol TEXT,
                    order_side TEXT, quantity INTEGER, entry_price REAL,
                    stop_loss_price REAL, take_profit_price REAL, status TEXT,
                    source TEXT, created_at TEXT, trading_mode TEXT, market_price REAL,
                    dealt_qty REAL, dealt_avg_price REAL, borrowed_amount REAL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, created_at,
                    trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("eod-1", "ord-eod-1", "cyc-1", "US.TEST", "BUY", 10, 100.0, 95.0, 105.0, "FILLED", "2026-12-22T15:00:00+00:00", "DAY", 100.0, 10, 100.0, 0.0),
            )
            conn.commit()
            conn.close()

            bars = [
                {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 1000},
                {"time": "2026-12-22 15:50:00", "open": 101.0, "high": 101.5, "low": 100.5, "close": 101.0, "volume": 1000},
                {"time": "2026-12-23 10:00:00", "open": 102.0, "high": 106.0, "low": 101.5, "close": 105.5, "volume": 1000},
            ]
            cache = BacktestKlineCache(
                Path(tmp) / "cache.sqlite",
                fetcher=lambda s, i, st, en: {"status": "OK", "is_complete": True, "candles": bars},
                max_new_fetches=5,
            )
            res_on = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-23", mode_exit_enforcement_enabled=True))
            self.assertEqual(res_on["trades"][0]["exit_reason"], "EOD_CUTOFF")
            self.assertTrue(res_on["meta"]["mode_exit_enforcement_enabled"])

            res_off = run_backtest(db, cache, BacktestConfig(from_date="2026-12-22", to_date="2026-12-23", mode_exit_enforcement_enabled=False))
            self.assertEqual(res_off["trades"][0]["exit_reason"], "TAKE_PROFIT")
            self.assertFalse(res_off["meta"]["mode_exit_enforcement_enabled"])


if __name__ == "__main__":
    unittest.main()
