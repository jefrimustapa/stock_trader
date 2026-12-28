"""Unit and BVA tests for daily L0 snapshot SQLite persistence."""

import math
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from screener.src.cloud_screener import CloudScreener
from screener.src.l0_snapshot_store import derive_et_trade_date, save_l0_snapshot
from screener.src.quota_tracker import QuotaTracker


def test_derive_et_trade_date_boundary():
    # 00:30 UTC on Dec 23 is 19:30 EST on Dec 22.
    assert derive_et_trade_date("2026-12-23T00:30:00Z") == "2026-12-22"
    # 14:30 UTC on Dec 23 is 09:30 EST on Dec 23.
    assert derive_et_trade_date("2026-12-23T14:30:00+00:00") == "2026-12-23"
    # Invalid ISO falls back cleanly to fallback_ts.
    fb = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)
    assert derive_et_trade_date("not-a-date", fallback_ts=fb) == "2026-12-24"


def test_save_l0_snapshot_skips_non_real_and_non_live():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "l0_snapshots.sqlite"
        kwargs = dict(
            enriched_stocks=[{"symbol": "US.NVDA", "price": 130.0}],
            momentum_candidates=[],
            setup_candidates=[],
            watchlist_symbols=[],
            trading_mode="DAY",
            spy_change_pct=0.5,
            generated_at="2026-12-23T15:00:00+00:00",
        )
        assert save_l0_snapshot(db, source="OPEND_UNAVAILABLE", is_live=True, **kwargs) is False
        assert save_l0_snapshot(db, source="CACHED", is_live=True, **kwargs) is False
        assert save_l0_snapshot(db, source="REAL", is_live=False, **kwargs) is False
        assert not db.exists()


def test_save_l0_snapshot_upsert_and_sanitize():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "l0_snapshots.sqlite"
        base = dict(
            momentum_candidates=[{"symbol": "nvda", "lane": "MOMENTUM", "lane_score": 82.0}],
            setup_candidates=[],
            watchlist_symbols=["US.NVDA"],
            trading_mode="DAY",
            spy_change_pct=float("nan"),
            generated_at="2026-12-23T15:00:00+00:00",
            data_as_of="2026-12-23T15:00:00+00:00",
            source="REAL",
            is_live=True,
        )
        # First write with PREMARKET is replaced by the first OPEN snapshot.
        assert save_l0_snapshot(
            db,
            enriched_stocks=[
                {
                    "symbol": "US.NVDA",
                    "name": "NVIDIA",
                    "price": float("inf"),
                    "change_pct": 2.5,
                    "adv_20": -100.0,
                    "market_cap": None,
                    "rvol_15m": float("nan"),
                    "rs_spy": 2.0,
                }
            ],
            market_status="PREMARKET",
            **base,
        ) is True
        # First OPEN snapshot replaces PREMARKET.
        assert save_l0_snapshot(
            db,
            enriched_stocks=[
                {
                    "symbol": "US.NVDA",
                    "name": "NVIDIA Corp",
                    "price": 135.5,
                    "change_pct": 3.1,
                    "adv_20": 45_000_000.0,
                    "market_cap": 3_000_000_000_000.0,
                    "rvol_15m": 1.9,
                    "rs_spy": 2.6,
                }
            ],
            market_status="OPEN",
            **{**base, "generated_at": "2026-12-23T16:00:00+00:00", "spy_change_pct": 0.5},
        ) is True
        # Subsequent OPEN scan must NOT overwrite the first OPEN snapshot (no afternoon lookahead).
        assert save_l0_snapshot(
            db,
            enriched_stocks=[{"symbol": "US.LATE", "name": "Late", "price": 50.0}],
            market_status="OPEN",
            **{**base, "generated_at": "2026-12-23T20:55:00+00:00", "spy_change_pct": 0.9},
        ) is False
        # Empty transient scan must NOT wipe out the existing snapshot.
        assert save_l0_snapshot(
            db,
            enriched_stocks=[],
            market_status="OPEN",
            **{**base, "generated_at": "2026-12-23T21:00:00+00:00", "spy_change_pct": 0.9},
        ) is False

        # Empty/blank market_status is NOT coerced to OPEN and is filtered out on read.
        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM l0_daily_snapshots").fetchall()
        runs = conn.execute("SELECT * FROM l0_snapshot_runs").fetchall()
        conn.close()
        assert len(rows) == 1
        assert len(runs) == 1
        assert rows[0]["symbol"] == "US.NVDA"
        assert rows[0]["price"] == 135.5
        assert rows[0]["lane"] == "MOMENTUM"
        assert rows[0]["in_watchlist"] == 1
        assert runs[0]["generated_at"] == "2026-12-23T16:00:00+00:00"
        assert math.isfinite(rows[0]["price"])

        # SWING prioritizes SETUP over MOMENTUM when a symbol qualifies for both.
        assert save_l0_snapshot(
            db,
            enriched_stocks=[{"symbol": "US.AMD", "name": "AMD", "price": 125.0}],
            momentum_candidates=[{"symbol": "US.AMD", "lane": "MOMENTUM", "lane_score": 77.0}],
            setup_candidates=[{"symbol": "US.AMD", "lane": "SETUP", "lane_score": 65.0}],
            watchlist_symbols=["US.AMD"],
            trading_mode="SWING",
            spy_change_pct=0.5,
            generated_at="2026-12-23T17:00:00+00:00",
            data_as_of="2026-12-23T17:00:00+00:00",
            source="REAL",
            is_live=True,
            market_status="OPEN",
        ) is True

        # Empty/blank market_status is NOT coerced to OPEN and is filtered out on read.
        assert save_l0_snapshot(
            db,
            enriched_stocks=[{"symbol": "US.MSFT", "name": "Microsoft", "price": 420.0}],
            momentum_candidates=[{"symbol": "US.MSFT", "lane": "MOMENTUM", "lane_score": 70.0}],
            setup_candidates=[],
            watchlist_symbols=["US.MSFT"],
            trading_mode="DAY",
            spy_change_pct=0.2,
            generated_at="2026-12-26T15:00:00+00:00",
            data_as_of="2026-12-26T15:00:00+00:00",
            source="REAL",
            is_live=True,
            market_status="",
        ) is True
        from bridge.src.backtest_simulator import load_l0_snapshot_for_date
        bad_rows, bad_run = load_l0_snapshot_for_date(db, "2026-12-26", trading_mode="DAY")
        assert bad_rows == [] and bad_run is None

        # A 0-candidate OPEN snapshot can be replaced by the first OPEN snapshot with candidates.
        assert save_l0_snapshot(
            db,
            enriched_stocks=[{"symbol": "US.ZERO", "name": "Zero", "price": 50.0}],
            momentum_candidates=[],
            setup_candidates=[],
            watchlist_symbols=[],
            trading_mode="DAY",
            spy_change_pct=0.1,
            generated_at="2026-12-27T14:30:00+00:00",
            data_as_of="2026-12-27T14:30:00+00:00",
            source="REAL",
            is_live=True,
            market_status="OPEN",
        ) is True
        assert save_l0_snapshot(
            db,
            enriched_stocks=[{"symbol": "US.REAL", "name": "Real", "price": 110.0}],
            momentum_candidates=[{"symbol": "US.REAL", "lane": "MOMENTUM", "lane_score": 85.0}],
            setup_candidates=[],
            watchlist_symbols=["US.REAL"],
            trading_mode="DAY",
            spy_change_pct=0.5,
            generated_at="2026-12-27T14:40:00+00:00",
            data_as_of="2026-12-27T14:40:00+00:00",
            source="REAL",
            is_live=True,
            market_status="OPEN",
        ) is True
        rep_rows, _ = load_l0_snapshot_for_date(db, "2026-12-27", trading_mode="DAY")
        assert [r["symbol"] for r in rep_rows] == ["US.REAL"]

        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        day_rows = conn.execute(
            "SELECT symbol, lane FROM l0_daily_snapshots WHERE trade_date = '2026-12-23' AND trading_mode = 'DAY'"
        ).fetchall()
        swing_rows = conn.execute(
            "SELECT symbol, lane FROM l0_daily_snapshots WHERE trade_date = '2026-12-23' AND trading_mode = 'SWING'"
        ).fetchall()
        conn.close()
        assert [r["symbol"] for r in day_rows] == ["US.NVDA"]
        assert day_rows[0]["lane"] == "MOMENTUM"
        assert swing_rows[0]["lane"] == "SETUP"


def test_cloud_screener_persists_snapshot_on_real_live_run():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        qt = QuotaTracker(tmp_path / "quota.sqlite")
        wl_path = tmp_path / "watchlist.json"
        screener = CloudScreener(qt, wl_path, trading_mode="DAY")
        out = screener.process_and_save(
            raw_stocks=[
                {
                    "symbol": "US.NVDA",
                    "name": "NVIDIA",
                    "price": 140.0,
                    "change_pct": 3.2,
                    "market_cap": 3_000_000_000_000.0,
                    "adv_20": 50_000_000.0,
                    "rvol_15m": 2.2,
                    "high": 142.0,
                    "low": 136.0,
                    "open_price": 137.0,
                    "prev_close": 135.6,
                    "exchange": "US_NASDAQ",
                }
            ],
            spy_change_pct=0.5,
            timestamp=datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc),
            market_status="OPEN",
            is_live=True,
            source="REAL",
        )
        assert wl_path.exists()
        snap_db = tmp_path / "l0_snapshots.sqlite"
        assert snap_db.exists()
        assert out.source == "REAL"
        conn = sqlite3.connect(str(snap_db))
        count = conn.execute("SELECT COUNT(*) FROM l0_daily_snapshots WHERE trade_date = '2026-12-23'").fetchone()[0]
        conn.close()
        assert count == 1


def test_e2e_cloud_screener_to_full_system_backtest():
    from bridge.src.backtest_simulator import BacktestConfig, BacktestKlineCache, run_full_system_backtest

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        qt = QuotaTracker(tmp_path / "quota.sqlite")
        wl_path = tmp_path / "watchlist.json"
        screener = CloudScreener(qt, wl_path, trading_mode="DAY")
        screener.process_and_save(
            raw_stocks=[
                {
                    "symbol": "US.AVGO",
                    "name": "Broadcom",
                    "price": 220.0,
                    "change_pct": 3.5,
                    "market_cap": 900_000_000_000.0,
                    "adv_20": 25_000_000.0,
                    "rvol_15m": 2.1,
                    "high": 223.0,
                    "low": 212.0,
                    "open_price": 213.0,
                    "prev_close": 212.5,
                    "exchange": "US_NASDAQ",
                }
            ],
            spy_change_pct=0.5,
            timestamp=datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc),
            market_status="OPEN",
            is_live=True,
            source="REAL",
        )
        calls = []
        cache = BacktestKlineCache(
            tmp_path / "cache.sqlite",
            fetcher=lambda sym, iv, s, e: (calls.append((sym, iv)) or {"status": "OK", "candles": [], "is_complete": True}),
            allow_fetch=True,
        )
        cfg = BacktestConfig(from_date="2026-12-23", to_date="2026-12-23", trading_mode="DAY", interval="5m")
        res = run_full_system_backtest(tmp_path / "src.sqlite", cache, cfg, data_provider="moomoo_subscribed")
        assert res["meta"]["l0_funnel"]["l0_data_source"] == "l0_daily_snapshot"
        assert res["meta"]["l0_funnel"]["fallback_used"] is False
        assert res["meta"]["symbols_scanned"] == ["US.AVGO"]
        assert all(iv != "day" for _, iv in calls)


if __name__ == "__main__":
    fns = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"ALL {len(fns)} TESTS PASSED")
