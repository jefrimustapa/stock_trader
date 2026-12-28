"""Comprehensive regression & BVA tests for Full System Backtest Live Parity (Phase 1-3)."""

from __future__ import annotations

import tempfile
from datetime import date, time
from pathlib import Path

from bridge.src.backtest_cache import BacktestKlineCache
from bridge.src.backtest_engine import BacktestConfig, _compute_summary
from bridge.src.backtest_simulator import (
    _compute_rule1_qty,
    _iter_weekdays,
    _score_rule_based,
    is_nyse_early_close,
    is_nyse_holiday,
    load_active_screener_config,
    resolve_effective_base_interval,
    resolve_sim_session_window,
    run_full_system_backtest,
    screen_broad_universe_l0,
)


def _make_bars_for_day(day_str: str, start_hm=(9, 45), count=20, step_min=1, base_price=100.0):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    ny = ZoneInfo("America/New_York")
    d = datetime.strptime(day_str, "%Y-%m-%d").replace(hour=start_hm[0], minute=start_hm[1], tzinfo=ny)
    bars = []
    for i in range(count):
        t = d + timedelta(minutes=i * step_min)
        p = base_price + (i * 0.2)
        bars.append({
            "time": t.strftime("%Y-%m-%d %H:%M:%S"),
            "open": round(p - 0.1, 4),
            "high": round(p + 0.3, 4),
            "low": round(p - 0.2, 4),
            "close": round(p, 4),
            "volume": 200000.0 if i < count - 1 else 600000.0,
        })
    return bars


def test_resolve_effective_base_interval_bva():
    today = date(2026, 12, 27)
    assert resolve_effective_base_interval("DAY", "yahoo", "2026-12-24", None, today=today) == ("1m", None)
    assert resolve_effective_base_interval("DAY", "yahoo", "2026-12-20", None, today=today) == ("1m", None)
    assert resolve_effective_base_interval("DAY", "yahoo", "2026-12-19", None, today=today) == ("5m", "yahoo_1m_limit_7d")
    assert resolve_effective_base_interval("DAY", "yahoo", "2026-10-28", None, today=today) == ("5m", "yahoo_1m_limit_7d")
    try:
        resolve_effective_base_interval("DAY", "yahoo", "2026-10-27", None, today=today)
        raise AssertionError("Expected ValueError for DAY + Yahoo > 60d ago")
    except ValueError:
        pass
    try:
        resolve_effective_base_interval("DAY", "yahoo", "2026-10-27", "5m", today=today)
        raise AssertionError("Expected ValueError for explicit 5m DAY + Yahoo > 60d ago")
    except ValueError:
        pass
    assert resolve_effective_base_interval("SWING", "yahoo", "2026-12-24", None, today=today) == ("day", None)
    assert resolve_effective_base_interval("DAY", "moomoo_subscribed", "2026-10-01", None, today=today) == ("1m", None)
    assert resolve_effective_base_interval("DAY", "yahoo", "2026-12-24", "15m", today=today) == ("15m", None)


def test_nyse_holiday_and_half_day_calendar():
    assert is_nyse_holiday(date(2026, 12, 25)) is True
    assert is_nyse_holiday(date(2026, 12, 24)) is False
    assert is_nyse_early_close(date(2026, 12, 24)) is True
    assert is_nyse_early_close(date(2026, 12, 23)) is False
    days = _iter_weekdays("2026-12-24", "2026-12-28")
    assert days == ["2026-12-24", "2026-12-28"]

    cfg = BacktestConfig(from_date="2026-12-24", to_date="2026-12-24", trading_mode="DAY", interval="1m")
    ws, wc, eod = resolve_sim_session_window(date(2026, 12, 24), "DAY", cfg)
    assert ws == time(9, 45, 0)
    assert wc == time(11, 50, 0)
    assert eod == time(12, 50, 0)


def test_rule1_strict_zero_qty_and_live_1pct_default():
    # Risk per share $20 on $1000 equity @ 1% ($10 max risk) => qty_by_risk=0 => MUST return 0 (no fallback_qty=10).
    assert _compute_rule1_qty(100.0, 80.0, 1000.0, risk_pct=0.01, fallback_qty=10) == 0
    # Valid: risk $1/sh on $1000 @ 1% ($10 risk) => 10 shares, capped by cash 1000//50=20 => 10.
    assert _compute_rule1_qty(50.0, 49.0, 1000.0, risk_pct=0.01, fallback_qty=10) == 10
    # Single-counter cap (33.33% of $1000 = $333.30 => 6 shares @ $50) with full account risk_equity=$1000.
    assert _compute_rule1_qty(50.0, 49.0, 333.33, risk_pct=0.01, max_position_equity_pct=1.0 / 3.0, risk_equity=1000.0) == 6
    # Verify risk_equity uses full account equity ($10k => $100 risk / $10 = 10 sh), capped by available cash $3333.
    assert _compute_rule1_qty(100.0, 90.0, 3333.33, risk_pct=0.01, risk_equity=10_000.0) == 10
    defaults = load_active_screener_config("/nonexistent/screener_config.sqlite")
    assert defaults["risk_per_trade_pct"] == 0.01
    assert defaults["max_price"] is None


def test_score_rule_based_rsi_hard_block_and_buyout_veto():
    base_ind = {
        "trend_up": True,
        "above_vwap": True,
        "rsi_14": 76.0,
        "pct_change_pct": 1.5,
        "broke_prev_high": True,
        "body_bullish": True,
        "higher_low": True,
        "rvol": 2.5,
        "ext_from_sma_slow_pct": 1.0,
        "upper_wick_ratio": 0.1,
    }
    action, conf, reason = _score_rule_based(base_ind, [], min_rvol=0.5, trading_mode="DAY")
    assert action == "SKIP" and conf == 0.0 and "OVERBOUGHT_RSI" in reason

    ok_ind = {**base_ind, "rsi_14": 62.0}
    action2, _, reason2 = _score_rule_based(
        ok_ind, [{"title": "Company agrees to definitive merger agreement buyout"}], trading_mode="DAY"
    )
    assert action2 == "SKIP" and "Buyout hard block" in reason2


def test_setup_lane_favors_contraction_and_rs_spy():
    daily = {
        "US.SPY": [
            {"date": "2026-12-22", "open": 500, "high": 502, "low": 499, "close": 500, "volume": 10_000_000},
            {"date": "2026-12-23", "open": 500, "high": 506, "low": 499, "close": 505, "volume": 12_000_000},
        ],
        "US.TIGHT": [
            {"date": "2026-12-22", "open": 100, "high": 101, "low": 99.5, "close": 100, "volume": 2_000_000},
            {"date": "2026-12-23", "open": 100, "high": 100.8, "low": 99.8, "close": 100.5, "volume": 1_600_000},
        ],
        "US.WILD": [
            {"date": "2026-12-22", "open": 100, "high": 110, "low": 90, "close": 100, "volume": 2_000_000},
            {"date": "2026-12-23", "open": 100, "high": 115, "low": 95, "close": 100.2, "volume": 4_000_000},
        ],
    }
    selected, counts = screen_broad_universe_l0(
        daily,
        as_of_date="2026-12-24",
        min_price=5.0,
        max_price=None,
        min_rvol=0.5,
        trading_mode="SWING",
        max_candidates_per_lane=5,
        exclude_symbols={"US.SPY"},
    )
    assert "US.TIGHT" in selected
    assert "US.SPY" not in selected
    assert counts["setup_lane_count"] == 1


def test_summary_counts_decision_log_skips_and_no_data():
    dlog = [
        {"decision": "BUY"},
        {"decision": "SKIP"},
        {"decision": "SKIP"},
        {"decision": "NO_DATA"},
    ]
    summary, _ = _compute_summary([], 1000.0, decision_log=dlog)
    assert summary["filtered_out"] == 2
    assert summary["no_data"] == 1
    assert summary["executed_trades"] == 0


def test_full_system_mandatory_eod_flatten_and_llm_confidence_gate():
    with tempfile.TemporaryDirectory() as tmp:
        cache_path = Path(tmp) / "cache.sqlite"
        src_path = Path(tmp) / "src.sqlite"
        bars = _make_bars_for_day("2026-12-24", start_hm=(11, 0), count=130, step_min=1, base_price=100.0)
        cache = BacktestKlineCache(
            cache_path,
            fetcher=lambda sym, iv, s, e: {"status": "OK", "candles": bars, "is_complete": True},
        )
        cfg = BacktestConfig(
            from_date="2026-12-24",
            to_date="2026-12-24",
            trading_mode="DAY",
            interval="1m",
            starting_equity=10_000.0,
            mode_exit_enforcement_enabled=False,
            scan_interval_seconds=600,
        )
        # LLM returns BUY with low confidence (0.20) => MUST be skipped!
        res = run_full_system_backtest(
            src_path,
            cache,
            cfg,
            symbols=["US.NVDA"],
            decision_engine="llm",
            llm_caller=lambda **kw: {"action": "BUY", "confidence": 0.20, "rationale": "weak"},
        )
        assert res["summary"]["executed_trades"] == 0
        assert res["summary"]["filtered_out"] >= 1
        assert res["meta"]["interval"] == "1m"
        assert res["meta"]["post_exit_cooldown_minutes"] == 60
        assert "skip_counts_by_reason" in res["meta"]

        # LLM returns BUY with confidence 0.85 => enters and MUST flatten by EOD 12:50 ET even with mode_exit_enforcement_enabled=False!
        res2 = run_full_system_backtest(
            src_path,
            cache,
            cfg,
            symbols=["US.NVDA"],
            decision_engine="llm",
            llm_caller=lambda **kw: {"action": "BUY", "confidence": 0.85, "rationale": "strong"},
        )
        assert res2["summary"]["executed_trades"] >= 1
        for tr in res2["trades"]:
            assert tr["exit_reason"] in ("EOD_CUTOFF", "EOD_LAST_BAR", "TAKE_PROFIT", "TP1_PARTIAL", "STOP_LOSS", "TRAILING_STOP")
            if tr["exit_reason"] == "EOD_CUTOFF":
                assert "12:50:00" in tr["exit_time"]


def test_backtest_config_none_interval_and_fallback_reason():
    from datetime import date as _date
    cfg = BacktestConfig(from_date="2026-12-10", to_date="2026-12-10", trading_mode="DAY", interval=None)
    assert cfg.interval is None
    with tempfile.TemporaryDirectory() as tmp:
        cache_path = Path(tmp) / "cache.sqlite"
        src_path = Path(tmp) / "src.sqlite"
        bars = _make_bars_for_day("2026-12-10", start_hm=(10, 0), count=30, step_min=5, base_price=100.0)
        cache = BacktestKlineCache(
            cache_path,
            fetcher=lambda sym, iv, s, e: {"status": "OK", "candles": bars, "is_complete": True},
        )
        res = run_full_system_backtest(
            src_path,
            cache,
            cfg,
            symbols=["US.NVDA"],
            decision_engine="llm",
            llm_caller=lambda **kw: {"action": "SKIP", "confidence": 0.1, "rationale": "skip"},
        )
        assert res["meta"]["interval"] in ("1m", "5m")
        if res["meta"]["interval"] == "5m":
            assert res["meta"]["interval_fallback_reason"] == "yahoo_1m_limit_7d"


def test_l0_read_cached_bars_never_burns_quota():
    calls = []

    def _boom_fetcher(sym, iv, s, e):
        calls.append((sym, iv, s, e))
        return {"status": "OK", "candles": [], "is_complete": True}

    with tempfile.TemporaryDirectory() as tmp:
        cache = BacktestKlineCache(Path(tmp) / "cache.sqlite", fetcher=_boom_fetcher, allow_fetch=True)
        # BVA: empty symbol, missing rows, inverted date range.
        assert cache.read_cached_bars("", "day", "2026-12-01", "2026-12-24") == []
        assert cache.read_cached_bars("US.NVDA", "day", "2026-12-01", "2026-12-24") == []
        try:
            cache.read_cached_bars("US.NVDA", "day", "2026-12-24", "2026-12-01")
            raise AssertionError("Expected ValueError for start_date > end_date")
        except ValueError:
            pass
        assert calls == []
        assert cache.new_fetches_used == 0

        # Run full_system L0 with allow_fetch=True and empty cache => ZERO L0 fetcher calls & fail-closed.
        cfg = BacktestConfig(from_date="2026-12-24", to_date="2026-12-24", trading_mode="DAY", interval="1m")
        res = run_full_system_backtest(Path(tmp) / "src.sqlite", cache, cfg, data_provider="moomoo_subscribed")
        assert all(iv != "day" for _, iv, _, _ in calls), f"L0 burned quota fetching daily bars: {calls}"
        assert res["meta"]["l0_funnel"]["l0_data_source"] == "no_l0_data"
        assert res["meta"]["l0_funnel"]["fallback_used"] is False
        assert res["meta"]["symbols_scanned"] == []
        assert any("NO_L0_DATA_FOR_DATE" in str(r.get("reason") or "") for r in res["decision_log"])


def test_l0_snapshot_first_and_mode_isolation():
    from datetime import datetime, timezone
    from screener.src.l0_snapshot_store import save_l0_snapshot

    with tempfile.TemporaryDirectory() as tmp:
        src_db = Path(tmp) / "src.sqlite"
        snap_db = Path(tmp) / "l0_snapshots.sqlite"
        save_l0_snapshot(
            snap_db,
            enriched_stocks=[
                {
                    "symbol": "US.AVGO",
                    "name": "Broadcom",
                    "price": 220.0,
                    "change_pct": 3.5,
                    "adv_20": 25_000_000,
                    "market_cap": 900_000_000_000,
                    "rvol_15m": 2.1,
                    "rs_spy": 2.4,
                },
                {
                    "symbol": "US.CRWD",
                    "name": "CrowdStrike",
                    "price": 350.0,
                    "change_pct": 0.4,
                    "adv_20": 4_000_000,
                    "market_cap": 80_000_000_000,
                    "rvol_15m": 0.8,
                    "rs_spy": 0.3,
                },
            ],
            momentum_candidates=[{"symbol": "US.AVGO", "lane": "MOMENTUM", "lane_score": 88.5}],
            setup_candidates=[{"symbol": "US.CRWD", "lane": "SETUP", "lane_score": 71.0}],
            watchlist_symbols=["US.AVGO"],
            trading_mode="DAY",
            spy_change_pct=1.1,
            generated_at="2026-12-23T15:30:00+00:00",
            data_as_of="2026-12-23T15:30:00+00:00",
            fallback_ts=datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc),
            source="REAL",
            is_live=True,
            market_status="OPEN",
        )

        # Matching date + mode selects snapshot symbols (no quota burn).
        calls = []
        cache = BacktestKlineCache(
            Path(tmp) / "cache.sqlite",
            fetcher=lambda sym, iv, s, e: (calls.append((sym, iv)) or {"status": "OK", "candles": [], "is_complete": True}),
            allow_fetch=True,
        )
        cfg_day = BacktestConfig(from_date="2026-12-23", to_date="2026-12-23", trading_mode="DAY", interval="5m")
        res_day = run_full_system_backtest(src_db, cache, cfg_day, data_provider="moomoo_subscribed")
        assert res_day["meta"]["l0_funnel"]["l0_data_source"] == "l0_daily_snapshot"
        assert res_day["meta"]["l0_funnel"]["fallback_used"] is False
        assert res_day["meta"]["l0_funnel"]["sources"]["l0_daily_snapshot"] == 2
        assert res_day["meta"]["l0_funnel"]["sources"]["seed_defaults"] == 0
        assert res_day["meta"]["symbols_scanned"] == ["US.AVGO", "US.CRWD"]
        assert all(iv != "day" for _, iv in calls)

        # Wrong trading_mode must NOT leak DAY snapshot rows.
        cfg_swing = BacktestConfig(from_date="2026-12-23", to_date="2026-12-23", trading_mode="SWING", interval="5m")
        res_swing = run_full_system_backtest(src_db, cache, cfg_swing, data_provider="moomoo_subscribed")
        assert res_swing["meta"]["l0_funnel"]["l0_data_source"] == "no_l0_data"
        assert res_swing["meta"]["symbols_scanned"] == []

        # Wrong date must NOT leak 2026-12-23 snapshot rows.
        cfg_other_date = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", trading_mode="DAY", interval="5m")
        res_other = run_full_system_backtest(src_db, cache, cfg_other_date, data_provider="moomoo_subscribed")
        assert res_other["meta"]["l0_funnel"]["l0_data_source"] == "no_l0_data"
        assert res_other["meta"]["symbols_scanned"] == []


def test_l0_snapshot_daily_mode_none_adv20_no_crash():
    from datetime import datetime, timezone
    from screener.src.l0_snapshot_store import save_l0_snapshot

    with tempfile.TemporaryDirectory() as tmp:
        src_db = Path(tmp) / "src.sqlite"
        snap_db = Path(tmp) / "l0_snapshots.sqlite"
        save_l0_snapshot(
            snap_db,
            enriched_stocks=[
                {
                    "symbol": "US.NVDA",
                    "name": "NVIDIA",
                    "price": 130.0,
                    "change_pct": 2.0,
                    "adv_20": None,
                    "market_cap": 3_000_000_000_000.0,
                    "rvol_15m": 1.8,
                    "rs_spy": 1.2,
                }
            ],
            momentum_candidates=[{"symbol": "US.NVDA", "lane": "MOMENTUM", "lane_score": 80.0}],
            setup_candidates=[],
            watchlist_symbols=["US.NVDA"],
            trading_mode="SWING",
            spy_change_pct=0.5,
            generated_at="2026-12-23T15:30:00+00:00",
            data_as_of="2026-12-23T15:30:00+00:00",
            fallback_ts=datetime(2026, 12, 23, 15, 30, tzinfo=timezone.utc),
            source="REAL",
            is_live=True,
            market_status="OPEN",
        )
        # Seed minimal daily bars prior to 2026-12-23 and on 2026-12-23.
        bars = [
            {"time": f"2026-12-{d:02d} 00:00:00", "open": 120.0 + i, "high": 122.0 + i, "low": 119.0 + i, "close": 121.0 + i, "volume": 1_000_000}
            for i, d in enumerate([1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18, 21, 22, 23])
        ]
        cache = BacktestKlineCache(
            Path(tmp) / "cache.sqlite",
            fetcher=lambda sym, iv, s, e: {"status": "OK", "candles": bars, "is_complete": True},
            allow_fetch=True,
        )
        cfg = BacktestConfig(from_date="2026-12-23", to_date="2026-12-23", trading_mode="SWING", interval="day")
        res = run_full_system_backtest(src_db, cache, cfg, data_provider="moomoo_subscribed")
        assert res["meta"]["l0_funnel"]["l0_data_source"] == "l0_daily_snapshot"
        assert res["meta"]["symbols_scanned"] == ["US.NVDA"]


if __name__ == "__main__":
    fns = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"ALL {len(fns)} TESTS PASSED")
