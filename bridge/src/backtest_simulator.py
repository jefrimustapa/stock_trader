"""Full System Backtest Simulator ("Relive the Date", L0 -> L4).

Read-only, point-in-time simulation engine that re-runs the current system's
L0 screening thresholds, L1-L3 decision engine (rule_based or stateless LLM),
L4 risk rules (Rule 1, Rule 4, Rule 6), Moomoo fee/interest model, and
pessimistic SL-first bar-by-bar exit simulation.
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import threading
import time as _time
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .backtest_cache import BacktestKlineCache, _parse_bar_timestamp_ny
from .backtest_engine import (
    BacktestConfig,
    _apply_slippage,
    _compute_roundtrip_fees,
    _compute_summary,
)
from .backtest_providers import (
    clean_us_ticker,
    fetch_point_in_time_news,
    fetch_raw_news_range,
    filter_news_point_in_time,
    get_active_llm_backend,
    normalize_us_symbol,
    call_stateless_llm,
)
from .config import BridgeConfig, resolve_position_limits
from .fee_model import MoomooFeeModel
from .hard_rules import get_rolling_business_day_start, resolve_effective_equity
from .retrospective import compute_trade_interest_fee
from .trading_engine import (
    evaluate_composite_gate,
    evaluate_exit_decision,
    is_nyse_early_close,
    is_nyse_holiday,
    resolve_session_window,
)

logger = logging.getLogger(__name__)

NY_TZ = ZoneInfo("America/New_York")

MAX_FULL_SYSTEM_SYMBOLS = 20  # Cap for explicit ticker overrides in resolve_universe()
MAX_BROAD_POOL_SYMBOLS = 200
MAX_OPEN_LOTS_PER_SYMBOL = 3
POST_EXIT_COOLDOWN_MINUTES = 60
LLM_MIN_BUY_CONFIDENCE = 0.65
RULE2_MAX_DAILY_DRAWDOWN_PCT = 5.0
RULE3_PDT_EQUITY_THRESHOLD = 25_000.0
RULE3_PDT_MAX_DAY_TRADES = 3
RULE5_MAX_ADV_PCT = 0.01

DEFAULT_UNIVERSE = [
    "US.NVDA",
    "US.MSFT",
    "US.AAPL",
    "US.PLTR",
    "US.AMD",
    "US.META",
    "US.AMZN",
    "US.GOOGL",
    "US.TSLA",
    "US.SPY",
]


_NEG_NEWS_RE = re.compile(
    r"\b(?:offering|dilution|lawsuit|sec|downgrade|miss|cut guidance|guidance cut|halt|bankrupt\w*|fraud|investigation|restatement|subpoena|(?:product|safety|vehicle|fda)\s+recall|cfo resign\w*)\b",
    re.IGNORECASE,
)
_BUYOUT_NEWS_RE = re.compile(
    r"\b(?:go private|going private|tender offer|merger agreement|buyout|take-private|acquired by|agrees to be acquired|definitive agreement to acquire)\b",
    re.IGNORECASE,
)
_POS_NEWS_RE = re.compile(
    r"\b(?:beat|upgrade|raise guidance|raises outlook|contract|approval|buyback|surge|record revenue|record profit|partnership|bullish|outperform)\b",
    re.IGNORECASE,
)


def resolve_sim_session_window(
    d: date,
    trading_mode: str,
    config: BacktestConfig,
    base_start: Optional[time] = None,
    base_cutoff: Optional[time] = None,
) -> Tuple[time, time, time]:
    """Thin wrapper delegating to shared pure trading_engine.resolve_session_window."""
    def_start, def_cutoff = config.effective_window(trading_mode)
    eff_start = base_start if base_start is not None else def_start
    eff_cutoff = base_cutoff if base_cutoff is not None else def_cutoff
    return resolve_session_window(d, trading_mode, eff_start, eff_cutoff, config.eod_cutoff)


def resolve_effective_base_interval(
    trading_mode: str,
    data_provider: str,
    from_date: str,
    requested_interval: Optional[str] = None,
    *,
    today: Optional[date] = None,
) -> Tuple[str, Optional[str]]:
    """
    Pick the finest valid contract interval token ('1m', '5m', '15m', 'day')
    so DAY full_system runs honor scan_interval_seconds like live.
    """
    mode = str(trading_mode or "DAY").strip().upper()
    req = str(requested_interval or "").strip().lower()
    provider = str(data_provider or "moomoo_subscribed").strip().lower()
    ref_today = today or datetime.now(NY_TZ).date()
    try:
        start_d = datetime.strptime(from_date, "%Y-%m-%d").date()
        age_days = max(0, (ref_today - start_d).days)
    except ValueError:
        age_days = 0
    if mode == "DAY" and req == "day":
        raise ValueError("interval='day' cannot be used with trading_mode='DAY' (no intraday post-entry bars)")
    if provider == "yahoo" and age_days > 60 and (mode == "DAY" or req in ("1m", "5m", "15m")):
        raise ValueError(
            f"Yahoo cannot fetch intraday bars older than 60 days "
            f"(from_date={from_date}, interval={req or 'auto'}, age={age_days}d). Use a date within 60 days or SWING daily bars."
        )
    if req == "1m" and provider == "yahoo" and age_days > 7:
        return "5m", "yahoo_1m_limit_7d"
    if req in ("1m", "5m", "15m", "day"):
        return req, None
    if mode == "SWING":
        return "day", None
    if provider == "moomoo_subscribed":
        return "1m", None
    if age_days <= 7:
        return "1m", None
    return "5m", "yahoo_1m_limit_7d"


def _compute_ema_val(values: List[float], period: int) -> Optional[float]:
    if len(values) < period or period <= 0:
        return None
    k = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = (v * k) + (ema * (1.0 - k))
    return round(ema, 4) if math.isfinite(ema) else None


def _resample_bars_to_15m(pre_bars: List[Tuple[datetime, Dict[str, Any]]]) -> List[Tuple[datetime, Dict[str, Any]]]:
    """Resample fine 1m/5m bars into 15-minute buckets so ATR-14 matches live 15m strategy bars."""
    buckets: Dict[datetime, Dict[str, Any]] = {}
    for dt, b in pre_bars:
        bh, bl, bc, bo = b.get("high"), b.get("low"), b.get("close"), b.get("open")
        if not (_is_valid_num(bh) and _is_valid_num(bl) and _is_valid_num(bc)):
            continue
        bucket_min = (dt.minute // 15) * 15
        bucket_dt = dt.replace(minute=bucket_min, second=0, microsecond=0)
        h, l, c = float(bh), float(bl), float(bc)
        o = float(bo) if _is_valid_num(bo) else c
        if bucket_dt not in buckets:
            buckets[bucket_dt] = {"open": o, "high": h, "low": l, "close": c}
        else:
            cur = buckets[bucket_dt]
            cur["high"] = max(cur["high"], h)
            cur["low"] = min(cur["low"], l)
            cur["close"] = c
    return sorted(buckets.items(), key=lambda x: x[0])


def _compute_atr_14(pre_bars: List[Tuple[datetime, Dict[str, Any]]], period: int = 14) -> Optional[float]:
    if len(pre_bars) < 2:
        return None
    trs: List[float] = []
    for idx in range(1, len(pre_bars)):
        b = pre_bars[idx][1]
        prev_c = pre_bars[idx - 1][1].get("close")
        bh, bl = b.get("high"), b.get("low")
        if not (_is_valid_num(bh) and _is_valid_num(bl) and _is_valid_num(prev_c)):
            continue
        h, l, pc = float(bh), float(bl), float(prev_c)
        tr = max(h - l, abs(h - pc), abs(l - pc))
        if math.isfinite(tr) and tr >= 0:
            trs.append(tr)
    if len(trs) < period:
        return None
    window = trs[-period:]
    return round(sum(window) / len(window), 4)


def _is_valid_num(val: Any) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def _compute_rsi(closes: List[Any], period: int = 14) -> Optional[float]:
    """Compute Wilder-smoothed RSI from finite non-bool closes; None when len < period + 1."""
    if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
        return None
    valid = [float(c) for c in closes if _is_valid_num(c)]
    if len(valid) < period + 1:
        return None
    deltas = [valid[i] - valid[i - 1] for i in range(1, len(valid))]
    if any(not math.isfinite(d) for d in deltas):
        return None
    gains = [max(0.0, d) for d in deltas]
    losses = [max(0.0, -d) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0.0:
        return 100.0 if avg_gain > 0.0 else 50.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _safe_cfg_float(raw: Any, default: Optional[float], *, min_val: float = 0.0) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return default
    if isinstance(raw, str) and not raw.strip():
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val) or val < min_val:
        return default
    return val


def load_active_screener_config(source_db_path: Path | str) -> Dict[str, Any]:
    """Read current screener_config from SQLite with live-aligned defaults if unavailable."""
    live_risk_pct = float(getattr(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.01) or 0.01)
    defaults: Dict[str, Any] = {
        "trading_mode": "DAY",
        "min_price": 10.0,
        "max_price": None,
        "min_rvol": 0.0,
        "max_rvol": None,
        "min_volume": 1_000_000.0,
        "max_candidates_per_lane": 5,
        "max_buying_power": None,
        "scan_interval_seconds": 300,
        "entry_start": "09:45:00",
        "entry_cutoff": "14:45:00",
        "mode_exit_enforcement_enabled": False,
        "allow_scale_in": True,
        "risk_per_trade_pct": live_risk_pct,
    }
    path = Path(source_db_path)
    if not path.exists():
        return defaults
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT * FROM screener_config WHERE id = 1").fetchone()
            if not row:
                return defaults
            d = dict(row)
            mode = str(d.get("trading_mode") or "DAY").strip().upper()
            if mode not in ("DAY", "SWING"):
                mode = "DAY"
            raw_min_p = _safe_cfg_float(d.get("min_price"), 10.0, min_val=0.0)
            min_price = float(raw_min_p) if raw_min_p is not None else 10.0
            raw_max_p = _safe_cfg_float(d.get("max_price"), None, min_val=0.0)
            max_price = float(raw_max_p) if raw_max_p is not None and raw_max_p > 0 else None
            min_rvol = float(_safe_cfg_float(d.get("min_rvol"), 0.0, min_val=0.0) or 0.0)
            raw_max_rvol = _safe_cfg_float(d.get("max_rvol"), None, min_val=0.0)
            max_rvol = raw_max_rvol if raw_max_rvol is not None and raw_max_rvol > 0 else None
            min_volume = float(_safe_cfg_float(d.get("min_volume"), 1_000_000.0, min_val=0.0) or 0.0)
            raw_max_bp = _safe_cfg_float(d.get("max_buying_power"), None, min_val=0.0)
            max_buying_power = raw_max_bp if raw_max_bp is not None and raw_max_bp > 0 else None
            raw_scan = d.get("scan_interval_seconds")
            if raw_scan is None or isinstance(raw_scan, bool):
                scan_interval = 300
            else:
                try:
                    float_scan = float(raw_scan)
                    scan_interval = max(60, min(3600, int(float_scan))) if math.isfinite(float_scan) else 300
                except (TypeError, ValueError, OverflowError):
                    scan_interval = 300
            raw_mode_exit = d.get("mode_exit_enforcement_enabled")
            if raw_mode_exit is None:
                mode_exit_enforcement = False
            elif isinstance(raw_mode_exit, bool):
                mode_exit_enforcement = raw_mode_exit
            elif isinstance(raw_mode_exit, (int, float)):
                mode_exit_enforcement = math.isfinite(float(raw_mode_exit)) and float(raw_mode_exit) != 0.0
            else:
                mode_exit_enforcement = str(raw_mode_exit).strip().lower() in ("1", "1.0", "true", "yes")
            raw_scale = d.get("allow_scale_in")
            if raw_scale is None:
                allow_scale_in = True
            elif isinstance(raw_scale, bool):
                allow_scale_in = raw_scale
            elif isinstance(raw_scale, (int, float)):
                allow_scale_in = math.isfinite(float(raw_scale)) and float(raw_scale) != 0.0
            else:
                allow_scale_in = str(raw_scale).strip().lower() in ("1", "1.0", "true", "yes")
            raw_lane = d.get("max_candidates_per_lane")
            if raw_lane is None or isinstance(raw_lane, bool):
                max_candidates_per_lane = 5
            else:
                try:
                    float_lane = float(raw_lane)
                    max_candidates_per_lane = (
                        max(1, min(20, int(float_lane))) if math.isfinite(float_lane) else 5
                    )
                except (TypeError, ValueError, OverflowError):
                    max_candidates_per_lane = 5
            raw_entry_start = d.get("entry_start")
            raw_entry_cutoff = d.get("entry_cutoff")
            parsed_entry_start = BridgeConfig._parse_entry_time_ny(raw_entry_start, "entry_start", "09:45:00")
            parsed_entry_cutoff = BridgeConfig._parse_entry_time_ny(raw_entry_cutoff, "entry_cutoff", "14:45:00")
            if parsed_entry_start >= parsed_entry_cutoff:
                logger.warning(
                    "Invalid screener_config entry window (%s >= %s); falling back to 09:45:00 - 14:45:00",
                    parsed_entry_start.strftime("%H:%M:%S"),
                    parsed_entry_cutoff.strftime("%H:%M:%S"),
                )
                entry_start_str = "09:45:00"
                entry_cutoff_str = "14:45:00"
            else:
                entry_start_str = parsed_entry_start.strftime("%H:%M:%S")
                entry_cutoff_str = parsed_entry_cutoff.strftime("%H:%M:%S")
            return {
                "trading_mode": mode,
                "min_price": max(5.0, min_price),
                "max_price": max(max(5.0, min_price), max_price) if max_price is not None and max_price > 0 else None,
                "min_rvol": max(0.0, min_rvol),
                "max_rvol": max_rvol,
                "min_volume": max(0.0, min_volume),
                "max_candidates_per_lane": max_candidates_per_lane,
                "max_buying_power": max_buying_power,
                "scan_interval_seconds": scan_interval,
                "entry_start": entry_start_str,
                "entry_cutoff": entry_cutoff_str,
                "mode_exit_enforcement_enabled": mode_exit_enforcement,
                "allow_scale_in": allow_scale_in,
                "risk_per_trade_pct": live_risk_pct,
            }
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Could not read screener_config from %s: %s", path, exc)
        return defaults


def resolve_universe(symbols: Optional[List[str]]) -> List[str]:
    """Normalize, deduplicate, and cap symbol list to MAX_FULL_SYSTEM_SYMBOLS."""
    raw = symbols if symbols else DEFAULT_UNIVERSE
    out: List[str] = []
    seen = set()
    for item in raw:
        sym = normalize_us_symbol(item)
        if not sym or sym in seen:
            continue
        seen.add(sym)
        out.append(sym)
        if len(out) >= MAX_FULL_SYSTEM_SYMBOLS:
            break
    return out


def load_live_watchlist_symbols(watchlist_path: Path | str, limit: int = 100) -> List[str]:
    """Read current Moomoo OpenD L0 candidates from shared watchlist.json (zero Yahoo calls)."""
    import json

    path = Path(watchlist_path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get("candidates") or data.get("watchlist") or data.get("items") or []
        out: List[str] = []
        seen = set()
        for item in items:
            raw_sym = item.get("symbol") or item.get("code") if isinstance(item, dict) else item
            norm = normalize_us_symbol(raw_sym)
            if norm and norm not in seen:
                seen.add(norm)
                out.append(norm)
                if len(out) >= limit:
                    break
        return out
    except Exception as exc:
        logger.warning("Could not read live watchlist.json from %s: %s", path, exc)
        return []


def load_l0_snapshot_for_date(
    snapshot_db_path: Path | str,
    trade_date: str,
    trading_mode: str = "DAY",
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Read persisted live L0 snapshot rows for exact (trade_date, trading_mode) (strictly read-only)."""
    from urllib.parse import quote

    path = Path(snapshot_db_path)
    if not path.exists() or not str(trade_date or "").strip():
        return [], None
    mode_upper = str(trading_mode or "DAY").strip().upper()
    if mode_upper not in ("DAY", "SWING"):
        mode_upper = "DAY"
    try:
        ro_uri = f"file:{quote(str(path.resolve()), safe='/')}?mode=ro"
        conn = sqlite3.connect(ro_uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            # Wrap both SELECTs in a single read transaction to prevent torn reads under WAL writer.
            conn.execute("BEGIN")
            try:
                run_row = conn.execute(
                    """
                    SELECT * FROM l0_snapshot_runs
                    WHERE trade_date = ? AND trading_mode = ?
                      AND UPPER(TRIM(market_status)) = 'OPEN'
                      AND is_live = 1
                      AND UPPER(TRIM(source)) = 'REAL'
                    """,
                    (str(trade_date).strip(), mode_upper),
                ).fetchone()
                if run_row is None:
                    conn.execute("COMMIT")
                    return [], None
                rows = conn.execute(
                    """
                    SELECT * FROM l0_daily_snapshots
                    WHERE trade_date = ? AND trading_mode = ?
                    ORDER BY in_watchlist DESC, lane_score DESC, symbol ASC
                    """,
                    (str(trade_date).strip(), mode_upper),
                ).fetchall()
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            if not rows:
                return [], (dict(run_row) if run_row else None)
            return [dict(r) for r in rows], (dict(run_row) if run_row else None)
        except sqlite3.OperationalError as exc:
            logger.warning(
                "Operational error reading L0 snapshot DB %s for %s (%s): %s",
                path,
                trade_date,
                mode_upper,
                exc,
            )
            return [], None
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Could not read L0 snapshot DB %s: %s", path, exc)
        return [], None


def load_historical_db_symbols(source_db_path: Path | str, limit: int = 100) -> List[str]:
    """Read distinct historical US symbols from paper_orders / pipeline_candidates (read-only)."""
    path = Path(source_db_path)
    if not path.exists():
        return []
    found: List[str] = []
    seen = set()
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
        try:
            for table in ("paper_orders", "pipeline_candidates"):
                try:
                    rows = conn.execute(
                        f"SELECT DISTINCT symbol FROM {table} WHERE symbol IS NOT NULL AND symbol != '' LIMIT ?",
                        (limit,),
                    ).fetchall()
                except sqlite3.OperationalError:
                    continue
                for (raw_sym,) in rows:
                    norm = normalize_us_symbol(raw_sym)
                    if norm and norm not in seen:
                        seen.add(norm)
                        found.append(norm)
                        if len(found) >= limit:
                            return found
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Could not load historical DB symbols: %s", type(exc).__name__)
    return found


def _resolve_spark_range(from_date: str) -> str:
    """Pick a Yahoo spark lookback range covering from_date relative to today."""
    try:
        target = datetime.strptime(from_date, "%Y-%m-%d").date()
        age_days = max(0, (datetime.now(NY_TZ).date() - target).days)
    except ValueError:
        return "1mo"
    if age_days <= 20:
        return "1mo"
    if age_days <= 75:
        return "3mo"
    if age_days <= 165:
        return "6mo"
    if age_days <= 350:
        return "1y"
    if age_days <= 700:
        return "2y"
    return "5y"


def screen_broad_universe_l0(
    daily_by_symbol: Dict[str, List[Dict[str, Any]]],
    *,
    as_of_date: str,
    min_price: float,
    max_price: Optional[float] = None,
    min_rvol: float = 0.0,
    max_rvol: Optional[float] = None,
    min_volume: float = 0.0,
    max_candidates_per_lane: int = 5,
    trading_mode: str = "DAY",
    top_n: Optional[int] = None,
    exclude_symbols: Optional[set] = None,
) -> Tuple[List[str], Dict[str, int]]:
    """
    Stage 1-3 broad L0 screen using ONLY daily bars strictly BEFORE `as_of_date`.
    Splits passing candidates into dual lanes (MOMENTUM + SETUP), taking up to
    `max_candidates_per_lane` per lane and deduplicating in mode priority order.
    """
    if max_rvol is not None and (isinstance(max_rvol, bool) or not _is_valid_num(max_rvol)):
        raise ValueError(f"max_rvol must be None or a finite number, got {max_rvol!r}")
    if (
        isinstance(max_candidates_per_lane, bool)
        or not isinstance(max_candidates_per_lane, int)
        or max_candidates_per_lane < 1
        or max_candidates_per_lane > 20
    ):
        raise ValueError(
            f"max_candidates_per_lane must be an integer in [1, 20], got {max_candidates_per_lane!r}"
        )
    pool_size = len(daily_by_symbol)
    quality_passed = 0
    eff_min_p = max(5.0, float(min_price))
    eff_max_p = float(max_price) if max_price is not None and _is_valid_num(max_price) and float(max_price) > 0 else None
    momentum_scored: List[Tuple[float, str]] = []
    setup_scored: List[Tuple[float, str]] = []

    def _safe_pos_float(val: Any, fallback: float) -> float:
        try:
            f = float(val)
            return f if math.isfinite(f) and f >= 0 else fallback
        except (TypeError, ValueError):
            return fallback

    # Compute SPY prior-day change % for relative strength (RS vs SPY) when available.
    spy_chg_pct = 0.0
    spy_benchmark_ok = False
    spy_bars = daily_by_symbol.get("US.SPY")
    if spy_bars:
        spy_pre = sorted(
            [b for b in spy_bars if isinstance(b, dict) and str(b.get("date") or "").strip() and str(b.get("date")).strip() < as_of_date],
            key=lambda b: str(b.get("date")).strip(),
        )
        if len(spy_pre) >= 2:
            sc = _safe_pos_float(spy_pre[-1].get("close"), 0.0)
            spc = _safe_pos_float(spy_pre[-2].get("close"), 0.0)
            if spc > 0 and sc > 0:
                spy_chg_pct = ((sc - spc) / spc) * 100.0
                spy_benchmark_ok = True
        else:
            logger.warning("US.SPY has %d pre-cutoff daily bars for %s; rs_spy benchmark disabled", len(spy_pre), as_of_date)

    for sym, bars in daily_by_symbol.items():
        if exclude_symbols and sym in exclude_symbols:
            continue
        pre = sorted(
            [
                b for b in bars
                if isinstance(b, dict) and str(b.get("date") or "").strip() and str(b.get("date")).strip() < as_of_date
            ],
            key=lambda b: str(b.get("date")).strip(),
        )
        if not pre:
            continue
        last = pre[-1]
        try:
            price = float(last.get("close") or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price < eff_min_p or (eff_max_p is not None and price > eff_max_p):
            continue
        quality_passed += 1
        vols = [_safe_pos_float(b.get("volume"), 0.0) for b in pre]
        adv_window = vols[-21:-1] if len(vols) > 1 else vols
        adv = sum(adv_window) / max(1, len(adv_window)) if adv_window else 0.0
        if min_volume > 0 and adv < min_volume:
            continue
        last_vol = vols[-1] if vols else 0.0
        rvol = (last_vol / adv) if adv > 0 else 1.0
        prev_close = _safe_pos_float(pre[-2].get("close"), price) if len(pre) >= 2 else price
        if prev_close <= 0:
            prev_close = price
        signed_chg_pct = ((price - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
        rs_spy = signed_chg_pct - spy_chg_pct
        open_p = _safe_pos_float(last.get("open"), price) or price
        high_p = _safe_pos_float(last.get("high"), price) or price
        low_p = _safe_pos_float(last.get("low"), price) or price
        # True-range intraday volatility % relative to close (includes overnight gaps vs prev_close).
        true_high = max(high_p, prev_close)
        true_low = min(low_p, prev_close)
        range_pct = ((true_high - true_low) / price) * 100.0 if price > 0 else 0.0

        # Momentum lane: honors min_rvol/max_rvol (mode presets when unset), change_pct, volatility %, and strict RS vs SPY.
        mode_upper_l0 = str(trading_mode or "DAY").strip().upper()
        eff_mom_min_rvol = float(min_rvol) if min_rvol > 0 else (1.50 if mode_upper_l0 == "DAY" else 1.30)
        eff_mom_max_rvol = float(max_rvol) if max_rvol is not None else 20.0
        in_mom_rvol = eff_mom_min_rvol <= rvol <= eff_mom_max_rvol
        max_mom_chg = 50.0 if mode_upper_l0 == "DAY" else 15.0
        in_mom_chg = 1.5 <= signed_chg_pct <= max_mom_chg
        in_mom_vol = (range_pct >= 3.0) if mode_upper_l0 == "DAY" else (1.5 <= range_pct <= 5.0)
        if in_mom_rvol and in_mom_chg and in_mom_vol and (not spy_benchmark_ok or rs_spy > 0.0):
            mom_score = (min(rvol, 5.0) * 1.5) + (min(max(0.0, signed_chg_pct), 20.0) * 0.5) + (max(0.0, min(rs_spy, 10.0)) * 0.35)
            momentum_scored.append((mom_score, sym))

        # Setup lane (VCP contraction): decoupled from momentum min_rvol (0.50 - 1.10).
        setup_max_rvol = min(1.10, float(max_rvol)) if max_rvol is not None else 1.10
        if -1.5 <= signed_chg_pct <= 1.5 and 0.50 <= rvol <= setup_max_rvol:
            tight_score = max(0.0, 10.0 - min(range_pct, 10.0))
            setup_score = (tight_score * 0.6) + (max(0.0, 1.10 - rvol) * 2.0) + (max(0.0, min(rs_spy, 5.0)) * 0.25)
            setup_scored.append((setup_score, sym))

    momentum_scored.sort(key=lambda item: (-item[0], item[1]))
    setup_scored.sort(key=lambda item: (-item[0], item[1]))

    lane_cap = max(1, min(20, int(max_candidates_per_lane)))
    top_momentum = [sym for _, sym in momentum_scored[:lane_cap]]
    top_setup = [sym for _, sym in setup_scored[:lane_cap]]

    mode_upper = str(trading_mode or "DAY").strip().upper()
    ordered_lanes = (top_setup, top_momentum) if mode_upper == "SWING" else (top_momentum, top_setup)

    selected: List[str] = []
    seen = set()
    for bucket in ordered_lanes:
        for sym in bucket:
            if sym not in seen:
                seen.add(sym)
                selected.append(sym)
    if top_n is not None:
        selected = selected[:max(1, int(top_n))]
    return selected, {
        "pool_size": pool_size,
        "stage2_quality_passed": quality_passed,
        "max_candidates_per_lane": lane_cap,
        "momentum_lane_count": len(top_momentum),
        "setup_lane_count": len(top_setup),
        "stage4_kline_selected": len(selected),
    }


def _iter_weekdays(from_date: str, to_date: str, *, skip_holidays: bool = True) -> List[str]:
    start = datetime.strptime(from_date, "%Y-%m-%d").date()
    end = datetime.strptime(to_date, "%Y-%m-%d").date()
    days: List[str] = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5 and (not skip_holidays or not is_nyse_holiday(cur)):
            days.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return days


def _compute_pre_cutoff_indicators(
    pre_bars: List[Tuple[datetime, Dict[str, Any]]],
    entry_bar: Dict[str, Any],
    *,
    is_daily: bool = False,
) -> Dict[str, Any]:
    """Compute strictly point-in-time momentum/volume/VWAP/RSI/candle indicators from bars <= cutoff."""
    closes = [float(b["close"]) for _, b in pre_bars if _is_valid_num(b.get("close"))]
    vols = [float(b["volume"]) if _is_valid_num(b.get("volume")) and float(b["volume"]) >= 0 else 0.0 for _, b in pre_bars]
    entry_price = float(entry_bar["close"])
    raw_open = entry_bar.get("open")
    entry_open = float(raw_open) if _is_valid_num(raw_open) else entry_price
    raw_high = entry_bar.get("high")
    entry_high = float(raw_high) if _is_valid_num(raw_high) else max(entry_open, entry_price)
    raw_low = entry_bar.get("low")
    entry_low = float(raw_low) if _is_valid_num(raw_low) else min(entry_open, entry_price)
    first_open = float(pre_bars[0][1]["open"]) if pre_bars else entry_price
    pct_change = ((entry_price - first_open) / first_open * 100.0) if first_open > 0 else 0.0
    avg_vol = (sum(vols[:-1]) / max(1, len(vols) - 1)) if len(vols) > 1 else (vols[-1] if vols else 0.0)
    last_vol = vols[-1] if vols else 0.0
    rvol = (last_vol / avg_vol) if avg_vol > 0 else 1.0
    vol_win_20 = vols[-21:-1] if len(vols) > 1 else vols
    avg_vol_20 = (sum(vol_win_20) / len(vol_win_20)) if vol_win_20 else 0.0
    volume_ratio_20 = round(last_vol / avg_vol_20, 4) if avg_vol_20 > 0 else None
    sma_fast = (sum(closes[-3:]) / len(closes[-3:])) if closes else entry_price
    sma_slow = (sum(closes[-8:]) / len(closes[-8:])) if closes else entry_price
    trend_up = sma_fast >= sma_slow
    ext_from_sma_slow_pct = ((entry_price - sma_slow) / sma_slow * 100.0) if sma_slow > 0 else 0.0
    bar_range = max(entry_high - entry_low, 1e-9)
    upper_wick_ratio = max(0.0, (entry_high - max(entry_open, entry_price)) / bar_range)
    broke_prev_high = len(pre_bars) >= 2 and entry_price > float(pre_bars[-2][1].get("high") or entry_price)
    body_bullish = entry_price >= entry_open

    # Higher-low check strictly requires a valid finite positive previous bar low.
    higher_low = False
    if len(pre_bars) >= 2:
        prev_low_raw = pre_bars[-2][1].get("low")
        if _is_valid_num(prev_low_raw) and float(prev_low_raw) > 0:
            higher_low = entry_low >= float(prev_low_raw)

    # Intraday VWAP (daily mode stays neutral None).
    vwap: Optional[float] = None
    above_vwap: Optional[bool] = None
    if not is_daily:
        pv_sum = 0.0
        v_sum = 0.0
        for _, b in pre_bars:
            bh, bl, bc, bv = b.get("high"), b.get("low"), b.get("close"), b.get("volume")
            if _is_valid_num(bh) and _is_valid_num(bl) and _is_valid_num(bc) and _is_valid_num(bv) and float(bv) >= 0:
                typical = (float(bh) + float(bl) + float(bc)) / 3.0
                pv_sum += typical * float(bv)
                v_sum += float(bv)
        if v_sum > 0:
            raw_vwap = pv_sum / v_sum
            above_vwap = entry_price >= raw_vwap
            vwap = round(raw_vwap, 4)

    rsi_14 = _compute_rsi(closes, 14)
    ema9 = _compute_ema_val(closes, 9)
    ema20 = _compute_ema_val(closes, 20)
    atr_source_bars = pre_bars if is_daily else (_resample_bars_to_15m(pre_bars) or pre_bars)
    atr_14 = _compute_atr_14(atr_source_bars, 14)
    prior_highs = [float(b["high"]) for _, b in pre_bars[:-1] if _is_valid_num(b.get("high"))]
    prior_lows = [float(b["low"]) for _, b in pre_bars[:-1] if _is_valid_num(b.get("low"))]
    pdh = round(max(prior_highs), 4) if prior_highs else None
    pdl = round(min(prior_lows), 4) if prior_lows else None

    return {
        "price": round(entry_price, 4),
        "pct_change_pct": round(pct_change, 2),
        "rvol": round(rvol, 2),
        "sma_fast": round(sma_fast, 4),
        "sma_slow": round(sma_slow, 4),
        "ema9": ema9,
        "ema20": ema20,
        "atr_14": atr_14,
        "pdh": pdh,
        "pdl": pdl,
        "avg_vol": round(avg_vol, 2),
        "volume_ratio_20": volume_ratio_20,
        "trend_up": trend_up,
        "vwap": vwap,
        "above_vwap": above_vwap,
        "rsi_14": rsi_14,
        "higher_low": higher_low,
        "ext_from_sma_slow_pct": round(ext_from_sma_slow_pct, 2),
        "upper_wick_ratio": round(upper_wick_ratio, 3),
        "broke_prev_high": broke_prev_high,
        "body_bullish": body_bullish,
        "bars_seen": len(pre_bars),
    }


def _score_rule_based(
    indicators: Dict[str, Any],
    news_items: Optional[List[Dict[str, Any]]] = None,
    min_rvol: float = 0.0,
    trading_mode: str = "DAY",
) -> Tuple[str, float, str]:
    """Multi-factor L1-L3 scorer (VWAP, RSI-14 hard cap, buyout veto, higher-low, breakout, RVOL, sentiment)."""
    reasons: List[str] = []
    pos_hit = False
    for item in (news_items or []):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        buyout_match = _BUYOUT_NEWS_RE.search(title)
        if buyout_match:
            return "SKIP", 0.0, f"Buyout hard block ({buyout_match.group(0).lower()})"
        neg_match = _NEG_NEWS_RE.search(title)
        if neg_match:
            return "SKIP", 0.0, f"Negative news veto ({neg_match.group(0).lower()})"
        if not pos_hit and _POS_NEWS_RE.search(title):
            pos_hit = True

    mode_upper = str(trading_mode or "DAY").strip().upper()
    day_max_rsi = BridgeConfig.get_day_max_rsi_14()
    raw_rsi = indicators.get("rsi_14")
    if mode_upper == "DAY":
        if not _is_valid_num(raw_rsi):
            return "SKIP", 0.0, "OVERBOUGHT_RSI: missing rsi_14 for DAY BUY"
        if float(raw_rsi) > day_max_rsi:
            return "SKIP", 0.0, f"OVERBOUGHT_RSI ({float(raw_rsi):.1f} > {day_max_rsi:.1f})"
        min_vr20 = BridgeConfig.get_min_volume_ratio_20()
        raw_vr20 = indicators.get("volume_ratio_20")
        if raw_vr20 is not None and (not _is_valid_num(raw_vr20) or float(raw_vr20) < min_vr20):
            vr_str = f"{float(raw_vr20):.2f}" if _is_valid_num(raw_vr20) else "invalid"
            return "SKIP", 0.0, f"LOW_VOLUME_BREAKOUT (volume_ratio_20={vr_str} < {min_vr20:.2f})"

    raw_score = 0.0
    if indicators.get("trend_up"):
        raw_score += 0.20
        reasons.append("trend_up")
    above_vwap = indicators.get("above_vwap")
    if above_vwap is True:
        raw_score += 0.15
        reasons.append("vwap+")
    elif above_vwap is False:
        raw_score -= 0.15
        reasons.append("vwap-")
    raw_rsi = indicators.get("rsi_14")
    if _is_valid_num(raw_rsi):
        rsi = float(raw_rsi)
        if 50.0 <= rsi <= 70.0:
            raw_score += 0.15
            reasons.append(f"rsi{int(round(rsi))}")
        elif rsi > 75.0:
            raw_score -= 0.20
            reasons.append(f"rsi_ob({rsi:.0f})")
        elif rsi < 40.0:
            raw_score -= 0.15
            reasons.append(f"rsi_wk({rsi:.0f})")
    pct_chg = float(indicators["pct_change_pct"]) if _is_valid_num(indicators.get("pct_change_pct")) else 0.0
    if pct_chg >= 0.3:
        raw_score += 0.10
        reasons.append(f"mom+{pct_chg}%")
    if indicators.get("broke_prev_high") and indicators.get("body_bullish"):
        raw_score += 0.10
        reasons.append("brk")
    if indicators.get("higher_low"):
        raw_score += 0.10
        reasons.append("hl")
    rvol = float(indicators["rvol"]) if _is_valid_num(indicators.get("rvol")) else 0.0
    if rvol >= max(1.8, min_rvol):
        raw_score += 0.20
        reasons.append(f"rvol{rvol}x++")
    elif rvol >= max(1.2, min_rvol):
        raw_score += 0.10
        reasons.append(f"rvol{rvol}x")
    ext_pct = float(indicators["ext_from_sma_slow_pct"]) if _is_valid_num(indicators.get("ext_from_sma_slow_pct")) else 0.0
    if ext_pct > 3.0:
        raw_score -= 0.25
        reasons.append(f"chase({ext_pct:.1f}%)")
    wick = float(indicators["upper_wick_ratio"]) if _is_valid_num(indicators.get("upper_wick_ratio")) else 0.0
    if wick > 0.55:
        raw_score -= 0.20
        reasons.append(f"wick({wick:.2f})")

    s_tech = max(10.0, min(98.0, raw_score * 100.0))
    # Mirror agent_pipeline.py EMA9/EMA20 intraday bonus (+3.0 / -2.0) — DAY mode only.
    ema9, ema20 = indicators.get("ema9"), indicators.get("ema20")
    if mode_upper == "DAY" and _is_valid_num(ema9) and _is_valid_num(ema20):
        if float(ema9) >= float(ema20):
            s_tech = min(98.0, s_tech + 3.0)
            reasons.append("ema9>=20")
        else:
            s_tech = max(10.0, s_tech - 2.0)
            reasons.append("ema9<20")

    s_sent_norm = 80.0 if pos_hit else 50.0
    if pos_hit:
        reasons.append("pos_news")
    gate = evaluate_composite_gate(s_tech, s_sent_norm, trading_mode=mode_upper)
    s_total = gate["s_total"]
    conf = round(max(0.0, min(1.0, s_total / 100.0)), 2)
    if gate["passed"]:
        return "BUY", conf, f"Composite pass {s_total:.1f} (tech {s_tech:.1f}, sent {s_sent_norm:.0f}; {', '.join(reasons)})"
    return "SKIP", conf, f"Composite {s_total:.1f} < {gate['min_s_total']:.0f} (tech {s_tech:.1f}, sent {s_sent_norm:.0f}; {', '.join(reasons) or 'weak setup'})"


def _compute_rule1_qty(
    entry_fill: float,
    sl_price: float,
    equity: float,
    risk_pct: float = 0.01,
    fallback_qty: int = 0,
    max_position_equity_pct: Optional[float] = None,
    risk_equity: Optional[float] = None,
) -> int:
    """Rule 1 strict max-risk position sizing (risk budget uses full effective account equity)."""
    del fallback_qty  # Kept for signature backward compatibility; never bypasses Rule 1.
    eff_risk_equity = float(risk_equity) if risk_equity is not None else float(equity)
    if entry_fill <= 0 or equity <= 0 or eff_risk_equity <= 0 or risk_pct <= 0:
        return 0
    risk_per_share = abs(entry_fill - sl_price)
    if risk_per_share <= 0:
        return 0
    max_risk_usd = eff_risk_equity * risk_pct
    qty_by_risk = int(max_risk_usd // risk_per_share)
    if qty_by_risk <= 0:
        return 0
    cash_cap = equity
    if max_position_equity_pct is not None and max_position_equity_pct > 0:
        cash_cap = min(cash_cap, eff_risk_equity * float(max_position_equity_pct))
    qty_by_cash = int(cash_cap // entry_fill)
    return max(0, min(qty_by_risk, qty_by_cash))


def _make_unique_ref_id(
    ny_date: str,
    symbol: str,
    entry_dt_ny: datetime,
    used_refs: set,
) -> str:
    """Build a collision-free simulated trade ref_id across same-day re-entries."""
    base = f"SIM-{ny_date}-{clean_us_ticker(symbol)}-{entry_dt_ny.strftime('%H%M%S')}"
    ref_id = base
    suffix = 2
    while ref_id in used_refs:
        ref_id = f"{base}-{suffix}"
        suffix += 1
    used_refs.add(ref_id)
    return ref_id


def _close_sim_position(
    pos: Dict[str, Any],
    raw_exit: float,
    exit_dt_ny: datetime,
    exit_reason: str,
    config: BacktestConfig,
    effective_mode: str,
) -> Tuple[Dict[str, Any], float]:
    """Finalize a simulated LONG position with slippage, fees, and holding interest."""
    entry_fill = float(pos["entry_fill"])
    qty = int(pos["qty"])
    exit_fill = _apply_slippage(raw_exit, config.slippage_bps, is_buy=False)
    gross_pnl = round((exit_fill - entry_fill) * qty, 2)
    est_fees = _compute_roundtrip_fees(entry_fill, exit_fill, qty, "LONG")
    if pos.get("buy_fee_override") is not None:
        # Split TP1_PARTIAL conservation: charge opening BUY order fee once across both exit legs.
        sell_fee = float(MoomooFeeModel.calculate_order_fee(price=exit_fill, quantity=qty, side="SELL")["total_fee"])
        est_fees = round(float(pos["buy_fee_override"]) + sell_fee, 2)
    interest_payload = compute_trade_interest_fee({
        "entry_date": pos["entry_dt_ny"].isoformat(),
        "exit_date": exit_dt_ny.isoformat(),
        "side": "LONG",
        "sell_price": exit_fill,
        "quantity": qty,
        "borrowed_amount": 0.0,
    })
    interest_fee = round(
        float(interest_payload.get("margin_interest", 0.0)) + float(interest_payload.get("short_interest", 0.0)),
        2,
    )
    holding_nights = int(interest_payload.get("holding_nights", 0))
    net_pnl = round(gross_pnl - est_fees - interest_fee, 2)
    trade = {
        "ref_id": pos["ref_id"],
        "cycle_id": pos["cycle_id"],
        "symbol": pos["symbol"],
        "position_side": "LONG",
        "trading_mode": effective_mode,
        "ny_date": pos["ny_date"],
        "entry_time": pos["entry_dt_ny"].isoformat(),
        "exit_time": exit_dt_ny.isoformat(),
        "quantity": qty,
        "entry_price": entry_fill,
        "exit_price": exit_fill,
        "sl_price": pos["sl_price"],
        "tp_price": pos["tp_price"],
        "exit_reason": exit_reason,
        "mfe": round(float(pos["mfe"]), 4),
        "mae": round(float(pos["mae"]), 4),
        "gross_pnl": gross_pnl,
        "est_fees": est_fees,
        "interest_fee": interest_fee,
        "holding_nights": holding_nights,
        "net_pnl": net_pnl,
    }
    return trade, net_pnl


class BacktestCancelledError(Exception):
    """Raised cooperatively when a running full-system backtest is cancelled."""

    def __init__(self, partial_result: Optional[Dict[str, Any]] = None):
        super().__init__("Backtest cancelled by user")
        self.partial_result = partial_result


def _clamp_progress_pct(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(100.0, value)), 1)


def run_full_system_backtest(
    source_db_path: Path | str,
    cache: BacktestKlineCache,
    config: BacktestConfig,
    *,
    screener_db_path: Optional[Path | str] = None,
    data_provider: str = "moomoo_subscribed",
    decision_engine: str = "rule_based",
    include_news: bool = True,
    symbols: Optional[List[str]] = None,
    news_fetcher: Optional[Callable[[str, str, str, datetime], Tuple[List[Dict[str, Any]], int]]] = None,
    llm_caller: Optional[Callable[..., Dict[str, Any]]] = None,
    broad_pool_fetcher: Optional[Callable[[], List[str]]] = None,
    spark_fetcher: Optional[Callable[[List[str]], Dict[str, List[Dict[str, Any]]]]] = None,
    on_progress: Optional[Callable[..., None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Run a point-in-time L0 -> L4 full system simulation over [from_date, to_date]."""
    screener_cfg = load_active_screener_config(screener_db_path if screener_db_path is not None else source_db_path)
    effective_mode = screener_cfg["trading_mode"] if config.trading_mode == "ALL" else config.trading_mode
    trade_dates = _iter_weekdays(config.from_date, config.to_date)

    eff_min_rvol = float(config.min_rvol) if config.min_rvol is not None else float(screener_cfg["min_rvol"])
    eff_max_rvol = (
        float(config.max_rvol)
        if config.max_rvol is not None
        else screener_cfg.get("max_rvol")
    )
    if eff_max_rvol is not None and eff_min_rvol > eff_max_rvol:
        raise ValueError(
            f"Effective min_rvol ({eff_min_rvol}) exceeds effective max_rvol ({eff_max_rvol})"
        )
    eff_min_volume = (
        float(config.min_volume)
        if config.min_volume is not None
        else float(screener_cfg.get("min_volume") or 0.0)
    )
    eff_max_candidates_per_lane = (
        int(config.max_candidates_per_lane)
        if config.max_candidates_per_lane is not None
        else int(screener_cfg.get("max_candidates_per_lane") or 5)
    )
    eff_max_buying_power = (
        float(config.max_buying_power)
        if config.max_buying_power is not None
        else screener_cfg.get("max_buying_power")
    )
    scan_interval_seconds = (
        int(config.scan_interval_seconds)
        if config.scan_interval_seconds is not None
        else int(screener_cfg.get("scan_interval_seconds") or 300)
    )
    eff_mode_exit_enforcement = (
        bool(config.mode_exit_enforcement_enabled)
        if config.mode_exit_enforcement_enabled is not None
        else bool(screener_cfg.get("mode_exit_enforcement_enabled", True))
    )
    eff_allow_scale_in = (
        bool(config.allow_scale_in)
        if config.allow_scale_in is not None
        else bool(screener_cfg.get("allow_scale_in", True))
    )
    eff_min_price = max(
        5.0,
        float(config.min_price) if config.min_price is not None else float(screener_cfg["min_price"]),
    )  # Rule 4 penny stock floor for BUY
    raw_max_p_val = screener_cfg.get("max_price")
    eff_max_price: Optional[float]
    if raw_max_p_val is None:
        eff_max_price = None
    else:
        raw_max_price = float(raw_max_p_val)
        if eff_min_price > raw_max_price:
            if config.min_price is not None:
                eff_max_price = 10_000.0
            else:
                raise ValueError(
                    f"Effective min_price ({eff_min_price}) exceeds screener max_price ({raw_max_price})"
                )
        else:
            eff_max_price = raw_max_price
    eff_risk_pct = float(
        screener_cfg.get("risk_per_trade_pct")
        or getattr(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.01)
        or 0.01
    )
    eff_interval, interval_fallback_reason = resolve_effective_base_interval(
        effective_mode, data_provider, config.from_date, config.interval
    )
    def_win_start, def_win_cutoff = config.effective_window(effective_mode)
    if effective_mode == "DAY":
        win_start = (
            config.entry_start
            if config.entry_start is not None
            else BridgeConfig._parse_entry_time_ny(screener_cfg.get("entry_start"), "entry_start", "09:45:00")
        )
        win_cutoff = (
            config.entry_cutoff
            if config.entry_cutoff is not None
            else BridgeConfig._parse_entry_time_ny(screener_cfg.get("entry_cutoff"), "entry_cutoff", "14:45:00")
        )
    else:
        win_start = def_win_start
        win_cutoff = def_win_cutoff
    if win_start >= win_cutoff:
        raise ValueError(
            f"Effective {effective_mode} entry window is inverted: start={win_start} >= cutoff={win_cutoff}"
        )
    if effective_mode == "DAY" and config.eod_cutoff <= win_start:
        raise ValueError(
            f"eod_cutoff ({config.eod_cutoff}) must be > DAY entry_start ({win_start})"
        )
    if effective_mode == "DAY" and win_cutoff > config.eod_cutoff:
        raise ValueError(
            f"DAY entry_cutoff ({win_cutoff}) must be <= eod_cutoff ({config.eod_cutoff})"
        )
    eff_entry_start_str = win_start.strftime("%H:%M:%S")
    eff_entry_cutoff_str = win_cutoff.strftime("%H:%M:%S")
    screener_cfg_used = {
        **screener_cfg,
        "trading_mode": effective_mode,
        "min_price": eff_min_price,
        "max_price": eff_max_price,
        "min_volume": eff_min_volume,
        "min_rvol": eff_min_rvol,
        "max_rvol": eff_max_rvol,
        "max_candidates_per_lane": eff_max_candidates_per_lane,
        "max_buying_power": eff_max_buying_power,
        "scan_interval_seconds": scan_interval_seconds,
        "entry_start": eff_entry_start_str,
        "entry_cutoff": eff_entry_cutoff_str,
        "mode_exit_enforcement_enabled": eff_mode_exit_enforcement,
        "allow_scale_in": eff_allow_scale_in,
        "risk_per_trade_pct": eff_risk_pct,
    }

    # 2-Stage Broad L0 Funnel when user omits explicit tickers
    l0_funnel: Optional[Dict[str, Any]] = None
    no_l0_data_reason: Optional[str] = None
    daily_adv20_by_sym: Dict[str, float] = {}
    daily_adv20_by_date_sym: Dict[Tuple[str, str], float] = {}
    snapshot_universe_by_date: Optional[Dict[str, set]] = None
    date_range_label = (
        config.from_date if config.from_date == config.to_date else f"{config.from_date}..{config.to_date}"
    )
    if symbols:
        universe = resolve_universe(symbols)
        if spark_fetcher is not None:
            daily_map_exp = spark_fetcher(list(universe))
        else:
            daily_map_exp = {}
        for s_sym, s_bars in daily_map_exp.items():
            pre_dated = sorted(
                [
                    (str(b.get("date") or "").strip(), float(b["volume"]))
                    for b in s_bars
                    if isinstance(b, dict)
                    and str(b.get("date") or "").strip()
                    and str(b.get("date") or "").strip() < config.from_date
                    and _is_valid_num(b.get("volume"))
                    and float(b.get("volume")) >= 0
                ],
                key=lambda item: item[0],
            )
            pre_vols = [v for _, v in pre_dated]
            win_vols = pre_vols[-20:]
            if win_vols:
                daily_adv20_by_sym[s_sym] = sum(win_vols) / len(win_vols)
        if not daily_adv20_by_sym and eff_interval != "day":
            logger.warning(
                "Rule 5 daily ADV20 cap unavailable for %d explicit symbols",
                len(universe),
            )
    else:
        snapshot_db_path = Path(source_db_path).parent / "l0_snapshots.sqlite"
        snap_rows: List[Dict[str, Any]] = []
        snap_run: Optional[Dict[str, Any]] = None
        snap_dates_loaded: List[str] = []
        snap_dates_missing: List[str] = []
        if spark_fetcher is None and broad_pool_fetcher is None:
            eval_days = _iter_weekdays(config.from_date, config.to_date) or [config.from_date]
            per_day_snap: Dict[str, List[Dict[str, Any]]] = {}
            seen_snap_syms = set()
            for td in eval_days:
                td_rows, td_run = load_l0_snapshot_for_date(
                    snapshot_db_path, td, trading_mode=effective_mode
                )
                if td_rows:
                    snap_dates_loaded.append(td)
                    per_day_snap[td] = td_rows
                    if snap_run is None:
                        snap_run = td_run
                    for r in td_rows:
                        sym_key = normalize_us_symbol(r.get("symbol"))
                        adv_val = r.get("adv_20")
                        if sym_key and _is_valid_num(adv_val) and float(adv_val) >= 0:
                            daily_adv20_by_date_sym[(td, sym_key)] = float(adv_val)
                        if sym_key and sym_key not in seen_snap_syms:
                            seen_snap_syms.add(sym_key)
                            snap_rows.append(r)
                else:
                    snap_dates_missing.append(td)
            if snap_dates_loaded and snap_dates_missing:
                logger.warning(
                    "L0 snapshots missing for %d/%d trading day(s) in %s (%s): %s",
                    len(snap_dates_missing),
                    len(eval_days),
                    date_range_label,
                    effective_mode,
                    ",".join(snap_dates_missing[:5]),
                )

        if snap_rows:
            def _safe_sort_score(val: Any) -> float:
                try:
                    f = float(val)
                    return f if math.isfinite(f) else 0.0
                except (TypeError, ValueError, OverflowError):
                    return 0.0

            def _select_day_snapshot_symbols(rows_for_day: List[Dict[str, Any]], cap: int) -> Tuple[List[str], int, int]:
                mom_r = [r for r in rows_for_day if str(r.get("lane") or "").upper() == "MOMENTUM"]
                setup_r = [r for r in rows_for_day if str(r.get("lane") or "").upper() == "SETUP"]
                key_fn = lambda r: (
                    -int(bool(r.get("in_watchlist"))),
                    -_safe_sort_score(r.get("lane_score")),
                    str(r.get("symbol") or ""),
                )
                mom_r.sort(key=key_fn)
                setup_r.sort(key=key_fn)
                tm = mom_r[:cap]
                ts = setup_r[:cap]
                ord_lanes = (ts, tm) if effective_mode == "SWING" else (tm, ts)
                sel: List[str] = []
                seen_sel = set()
                for bucket in ord_lanes:
                    for r in bucket:
                        sym = normalize_us_symbol(r.get("symbol"))
                        if sym and sym not in seen_sel:
                            seen_sel.add(sym)
                            sel.append(sym)
                if not sel:
                    for r in rows_for_day:
                        if int(bool(r.get("in_watchlist"))):
                            sym = normalize_us_symbol(r.get("symbol"))
                            if sym and sym not in seen_sel:
                                seen_sel.add(sym)
                                sel.append(sym)
                return sel, len(tm), len(ts)

            lane_cap = max(1, min(20, int(eff_max_candidates_per_lane)))
            snapshot_universe_by_date = {}
            universe = []
            seen_u = set()
            total_mom_cnt = 0
            total_setup_cnt = 0
            for td, td_rows in per_day_snap.items():
                td_sel, td_m_cnt, td_s_cnt = _select_day_snapshot_symbols(td_rows, lane_cap)
                snapshot_universe_by_date[td] = set(td_sel)
                total_mom_cnt = max(total_mom_cnt, td_m_cnt)
                total_setup_cnt = max(total_setup_cnt, td_s_cnt)
                for sym in td_sel:
                    if sym not in seen_u:
                        seen_u.add(sym)
                        universe.append(sym)

            snap_source_label = "l0_daily_snapshot"
            if not universe:
                snap_source_label = "no_l0_data"
                no_l0_data_reason = (
                    f"NO_L0_DATA_FOR_DATE: L0 snapshot for {date_range_label} ({effective_mode}) "
                    f"had {len(snap_rows)} Stage 1 rows but 0 lane-tagged or watchlist symbols"
                )
                logger.warning(no_l0_data_reason)

            l0_funnel = {
                "pool_size": len(snap_rows),
                "spark_returned": len(snap_rows),
                "stage2_quality_passed": int((snap_run or {}).get("stage0_count") or len(snap_rows)),
                "max_candidates_per_lane": lane_cap,
                "momentum_lane_count": total_mom_cnt,
                "setup_lane_count": total_setup_cnt,
                "stage4_kline_selected": len(universe),
                "fallback_used": False,
                "l0_data_source": snap_source_label,
                "spark_range": "snapshot",
                "snapshot_dates_loaded": snap_dates_loaded,
                "snapshot_dates_missing": snap_dates_missing,
                "sources": {
                    "l0_daily_snapshot": len(snap_rows),
                    "moomoo_watchlist": 0,
                    "injected_broad_pool": 0,
                    "db_history": 0,
                    "seed_defaults": 0,
                },
            }
            if no_l0_data_reason:
                l0_funnel["no_data_reason"] = no_l0_data_reason
        else:
            db_syms = load_historical_db_symbols(source_db_path, limit=100)
            wl_syms: List[str] = []
            if broad_pool_fetcher is not None:
                scr_syms = broad_pool_fetcher()
                l0_data_source = "injected_broad_pool"
            else:
                wl_path = Path(source_db_path).parent / "watchlist.json"
                wl_syms = load_live_watchlist_symbols(wl_path, limit=100)
                scr_syms = wl_syms
                l0_data_source = "moomoo_live_watchlist_and_db"
            pool: List[str] = []
            seen_pool = set()
            for src_list in (db_syms, scr_syms):
                for s in src_list:
                    norm = normalize_us_symbol(s)
                    if norm and norm not in seen_pool:
                        seen_pool.add(norm)
                        pool.append(norm)
                        if len(pool) >= MAX_BROAD_POOL_SYMBOLS:
                            break
                if len(pool) >= MAX_BROAD_POOL_SYMBOLS:
                    break
            spark_range = _resolve_spark_range(config.from_date)
            spy_in_pool = "US.SPY" in pool
            spark_pool = list(pool) if spy_in_pool else (["US.SPY"] + list(pool)) if pool else []
            if spark_fetcher is not None:
                daily_map = spark_fetcher(spark_pool)
            else:
                # Moomoo-only: STRICT read-only cache lookup (never calls cache.get_bars() or fetcher()).
                daily_start = (datetime.strptime(config.from_date, "%Y-%m-%d").date() - timedelta(days=45)).strftime("%Y-%m-%d")
                daily_map = {}
                read_cached_fn = getattr(cache, "read_cached_bars", None)
                if callable(read_cached_fn):
                    for s_sym in spark_pool:
                        raw_d = read_cached_fn(s_sym, "day", daily_start, config.to_date)
                        d_norm = []
                        for b in raw_d:
                            t_str = str(b.get("time") or "").strip()
                            if len(t_str) >= 10:
                                d_norm.append({
                                    "date": t_str[:10],
                                    "open": float(b.get("open") or b.get("close") or 0.0),
                                    "high": float(b.get("high") or b.get("close") or 0.0),
                                    "low": float(b.get("low") or b.get("close") or 0.0),
                                    "close": float(b.get("close") or 0.0),
                                    "volume": float(b.get("volume") or 0.0),
                                })
                        if d_norm:
                            daily_map[s_sym] = d_norm
                else:
                    logger.warning("Cache object lacks read_cached_bars(); skipping L0 daily bar lookup to protect Moomoo quota")
            # Cache true daily ADV20 per symbol sorted by date (never use intraday bar volume).
            for s_sym, s_bars in daily_map.items():
                pre_dated = sorted(
                    [
                        (str(b.get("date") or "").strip(), float(b["volume"]))
                        for b in s_bars
                        if isinstance(b, dict)
                        and str(b.get("date") or "").strip()
                        and str(b.get("date") or "").strip() < config.from_date
                        and _is_valid_num(b.get("volume"))
                        and float(b.get("volume")) >= 0
                    ],
                    key=lambda item: item[0],
                )
                pre_vols = [v for _, v in pre_dated]
                win_vols = pre_vols[-20:]
                if win_vols:
                    daily_adv20_by_sym[s_sym] = sum(win_vols) / len(win_vols)
            selected, counts = screen_broad_universe_l0(
                daily_map,
                as_of_date=config.from_date,
                min_price=eff_min_price,
                max_price=eff_max_price,
                min_rvol=eff_min_rvol,
                max_rvol=eff_max_rvol,
                min_volume=eff_min_volume,
                max_candidates_per_lane=eff_max_candidates_per_lane,
                trading_mode=effective_mode,
                exclude_symbols=None if spy_in_pool else {"US.SPY"},
            )
            universe = selected
            if not universe:
                l0_data_source = "no_l0_data"
                no_l0_data_reason = (
                    f"NO_L0_DATA_FOR_DATE: No saved L0 snapshot or cached daily bars "
                    f"found for {date_range_label} ({effective_mode})"
                )
                logger.warning(no_l0_data_reason)
            l0_funnel = {
                **counts,
                "pool_size": len(pool),
                "spark_returned": len(daily_map),
                "stage4_kline_selected": len(universe),
                "fallback_used": False,
                "l0_data_source": l0_data_source,
                "spark_range": spark_range,
                "sources": {
                    "l0_daily_snapshot": 0,
                    "moomoo_watchlist": len(wl_syms),
                    "injected_broad_pool": len(scr_syms) if broad_pool_fetcher is not None else 0,
                    "db_history": len(db_syms),
                    "seed_defaults": 0,
                },
            }
            if no_l0_data_reason:
                l0_funnel["no_data_reason"] = no_l0_data_reason

    news_fn = news_fetcher or fetch_point_in_time_news
    llm_fn = llm_caller or call_stateless_llm
    llm_backend = "custom" if llm_caller is not None else get_active_llm_backend()
    cooldown_minutes = max(0, int(getattr(BridgeConfig, "WATCHLIST_COOLDOWN_MINUTES", 30)))

    is_daily = eff_interval == "day"
    sim_mode = "daily" if is_daily else "continuous_intraday"
    trades: List[Dict[str, Any]] = []
    decision_log: List[Dict[str, Any]] = []
    decision_log_truncated = False
    max_decision_log_skip_rows = 10000
    max_decision_log_no_data_rows = 2000
    decision_log_skip_rows = 0
    decision_log_no_data_rows = 0
    raw_no_data_total = 0
    skip_counts_by_reason: Dict[str, int] = {}
    day_trades_history: List[str] = []
    post_exit_cooldown_minutes = POST_EXIT_COOLDOWN_MINUTES
    used_refs: set = set()
    raw_news_cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    seen_used_news: set = set()
    max_dropped_news_by_day_sym: Dict[Tuple[str, str], int] = {}
    llm_calls_used = 0
    equity_state = float(config.starting_equity)
    open_positions: Dict[str, List[Dict[str, Any]]] = {}
    last_exit_dt: Dict[str, datetime] = {}
    last_dispatched_by_sym: Dict[str, Tuple[datetime, float, float]] = {}
    last_seen_bar: Dict[str, Tuple[datetime, Dict[str, Any]]] = {}
    raw_p_delta = getattr(BridgeConfig, "WATCHLIST_PRICE_DELTA_PCT", 1.5)
    raw_r_delta = getattr(BridgeConfig, "WATCHLIST_RVOL_DELTA_PCT", 25.0)
    price_delta_gate_pct = float(raw_p_delta) if raw_p_delta is not None else 1.5
    rvol_delta_gate_pct = float(raw_r_delta) if raw_r_delta is not None else 25.0

    def _emit_skip(
        ny_date: str,
        sym: str,
        stage: str,
        reason: str,
        sim_time_iso: str,
        *,
        decision: str = "SKIP",
        dedup_key: Optional[str] = None,
        confidence: Optional[float] = None,
        news_used: int = 0,
        news_dropped_future: int = 0,
    ) -> None:
        nonlocal decision_log_truncated, decision_log_skip_rows, decision_log_no_data_rows, raw_no_data_total
        reason_bucket = dedup_key or reason
        if decision != "NO_DATA":
            skip_counts_by_reason[reason_bucket] = skip_counts_by_reason.get(reason_bucket, 0) + 1
            if decision_log_skip_rows >= max_decision_log_skip_rows:
                decision_log_truncated = True
                return
            decision_log_skip_rows += 1
        else:
            raw_no_data_total += 1
            if decision_log_no_data_rows >= max_decision_log_no_data_rows:
                decision_log_truncated = True
                return
            decision_log_no_data_rows += 1
        row: Dict[str, Any] = {
            "ny_date": ny_date,
            "sim_time": sim_time_iso,
            "symbol": sym,
            "stage": stage,
            "decision": decision,
            "reason": reason,
            "news_used": news_used,
            "news_dropped_future": news_dropped_future,
        }
        if confidence is not None:
            row["confidence"] = confidence
        decision_log.append(row)

    if no_l0_data_reason:
        sim_open_iso = (
            datetime.strptime(config.from_date, "%Y-%m-%d")
            .replace(hour=9, minute=30, tzinfo=NY_TZ)
            .isoformat()
        )
        _emit_skip(
            config.from_date,
            "ALL",
            "L0",
            no_l0_data_reason,
            sim_open_iso,
            decision="NO_DATA",
            dedup_key="NO_L0_DATA_FOR_DATE",
        )

    def _get_news(ny_date: str, sym: str, cutoff_utc: datetime) -> Tuple[List[Dict[str, Any]], int]:
        if not include_news:
            return [], 0
        try:
            if news_fetcher is not None:
                items, dropped = news_fn(sym, ny_date, ny_date, cutoff_utc)
            else:
                cache_key = (ny_date, sym)
                if cache_key not in raw_news_cache:
                    raw_news_cache[cache_key] = fetch_raw_news_range(sym, ny_date, ny_date)
                items, dropped = filter_news_point_in_time(raw_news_cache[cache_key], cutoff_utc)
        except Exception as exc:
            logger.warning("News fetch failed for %s %s: %s", sym, ny_date, exc)
            return [], 0
        for n in items:
            if isinstance(n, dict):
                seen_used_news.add((ny_date, sym, str(n.get("title") or ""), str(n.get("published_at") or "")))
        dk = (ny_date, sym)
        max_dropped_news_by_day_sym[dk] = max(max_dropped_news_by_day_sym.get(dk, 0), int(dropped or 0))
        return items, int(dropped or 0)

    def _build_result_payload(progress_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        total_used_news = len(seen_used_news)
        total_dropped_future_news = sum(max_dropped_news_by_day_sym.values())
        summary, equity_curve = _compute_summary(trades, config.starting_equity, decision_log=decision_log)
        payload: Dict[str, Any] = {
            "meta": {
                "engine_mode": "full_system",
                "sim_mode": sim_mode,
                "cooldown_minutes": cooldown_minutes,
                "post_exit_cooldown_minutes": post_exit_cooldown_minutes,
                "data_provider": data_provider,
                "decision_engine": decision_engine,
                "llm_backend": llm_backend if decision_engine == "llm" else None,
                "llm_call_cap": None,
                "include_news": bool(include_news),
                "effective_mode": effective_mode,
                "from_date": config.from_date,
                "to_date": config.to_date,
                "interval": eff_interval,
                "interval_fallback_reason": interval_fallback_reason,
                "symbols_scanned": universe,
                "l0_funnel": l0_funnel,
                "llm_calls_used": llm_calls_used,
                "mode_exit_enforcement_enabled": True if effective_mode == "DAY" else eff_mode_exit_enforcement,
                "allow_scale_in": eff_allow_scale_in,
                "max_buying_power": eff_max_buying_power,
                "scan_interval_seconds": scan_interval_seconds,
                "entry_start": eff_entry_start_str,
                "entry_cutoff": eff_entry_cutoff_str,
                "skip_counts_by_reason": dict(skip_counts_by_reason),
                "raw_skip_total": sum(skip_counts_by_reason.values()),
                "raw_no_data_total": raw_no_data_total,
                "decision_log_truncated": decision_log_truncated,
                "rule5_adv20_symbols_covered": len(daily_adv20_by_sym),
                "screener_config_used": screener_cfg_used,
            },
            "summary": summary,
            "cache": cache.stats(),
            "equity_curve": equity_curve,
            "trades": list(trades),
            "decision_log": list(decision_log),
            "news_audit": {
                "used_news_count": total_used_news,
                "dropped_future_news": total_dropped_future_news,
            },
        }
        if progress_info is not None:
            payload["meta"]["progress"] = progress_info
        return payload

    last_progress_emit_mono = 0.0
    last_snapshot_emit_mono = 0.0
    total_trade_days = max(1, len(trade_dates))
    active_daily_lots: List[Dict[str, Any]] = []

    def _current_open_pos_count() -> int:
        if is_daily:
            return len(active_daily_lots)
        return sum(len(lots) for lots in open_positions.values())

    def _emit_progress(
        pct: float,
        phase: str,
        sim_time: Optional[str] = None,
        *,
        day_index: int = 0,
        force: bool = False,
        include_snapshot: bool = True,
        current_symbol: Optional[str] = None,
    ) -> None:
        nonlocal last_progress_emit_mono, last_snapshot_emit_mono
        if on_progress is None:
            return
        now_mono = _time.monotonic()
        if not force and (now_mono - last_progress_emit_mono) < 1.5:
            return
        last_progress_emit_mono = now_mono
        open_pos_count = _current_open_pos_count()
        progress_info: Dict[str, Any] = {
            "progress_pct": _clamp_progress_pct(pct),
            "phase": phase,
            "sim_time": sim_time,
            "day_index": day_index,
            "total_days": len(trade_dates),
            "llm_calls_used": llm_calls_used,
            "open_positions_count": open_pos_count,
            "trades_count": len(trades),
            "decision_log_count": len(decision_log),
            "cancel_requested": bool(cancel_event is not None and cancel_event.is_set()),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if current_symbol:
            progress_info["current_symbol"] = current_symbol
        # Adaptive snapshot throttle prevents O(N^2) serialization/WAL churn on huge logs.
        log_len = len(decision_log)
        snap_interval = 5.0 if log_len > 5000 else (3.0 if log_len > 1000 else 1.5)
        emit_snapshot = include_snapshot and (force or (now_mono - last_snapshot_emit_mono) >= snap_interval)
        snapshot = _build_result_payload(progress_info) if emit_snapshot else None
        if emit_snapshot:
            last_snapshot_emit_mono = now_mono
        try:
            on_progress(progress_info, snapshot, force=force)
        except Exception as exc:
            logger.warning("Backtest progress callback failed: %s", exc)

    def _check_cancelled(phase: str, sim_time: Optional[str], day_index: int, pct: float) -> None:
        if cancel_event is not None and cancel_event.is_set():
            progress_info = {
                "progress_pct": _clamp_progress_pct(pct),
                "phase": "CANCELLED",
                "sim_time": sim_time,
                "day_index": day_index,
                "total_days": len(trade_dates),
                "llm_calls_used": llm_calls_used,
                "open_positions_count": _current_open_pos_count(),
                "trades_count": len(trades),
                "decision_log_count": len(decision_log),
                "cancel_requested": True,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            raise BacktestCancelledError(partial_result=_build_result_payload(progress_info))

    def _eval_decision(
        sym: str,
        ny_date: str,
        sim_cutoff_iso: str,
        indicators: Dict[str, Any],
        news_items: List[Dict[str, Any]],
    ) -> Tuple[str, float, str]:
        nonlocal llm_calls_used
        if decision_engine == "llm":
            if cancel_event is not None and cancel_event.is_set():
                return "SKIP", 0.0, "Cancelled by user"
            if llm_caller is None:
                llm_res = call_stateless_llm(
                    symbol=sym,
                    ny_date=ny_date,
                    sim_cutoff_iso=sim_cutoff_iso,
                    indicators=indicators,
                    news_items=news_items,
                    cancel_event=cancel_event,
                )
            else:
                llm_res = llm_fn(
                    symbol=sym,
                    ny_date=ny_date,
                    sim_cutoff_iso=sim_cutoff_iso,
                    indicators=indicators,
                    news_items=news_items,
                )
            if str(llm_res.get("error") or "").upper() != "CANCELLED":
                llm_calls_used += 1
            raw_conf = llm_res.get("confidence", 0.0)
            try:
                conf_val = 0.0 if isinstance(raw_conf, bool) else float(raw_conf)
                confidence = max(0.0, min(1.0, conf_val)) if math.isfinite(conf_val) else 0.0
            except (TypeError, ValueError):
                confidence = 0.0
            llm_action = str(llm_res.get("action", "SKIP")).upper()
            llm_rationale = str(llm_res.get("rationale", ""))
            if llm_action == "BUY" and confidence < LLM_MIN_BUY_CONFIDENCE:
                return "SKIP", confidence, f"LLM confidence {confidence:.2f} < {LLM_MIN_BUY_CONFIDENCE:.2f} ({llm_rationale})"
            return llm_action, confidence, llm_rationale
        return _score_rule_based(indicators, news_items, eff_min_rvol, trading_mode=effective_mode)

    def _position_limits() -> Dict[str, Any]:
        cap = min(equity_state, float(eff_max_buying_power)) if eff_max_buying_power is not None and eff_max_buying_power > 0 else equity_state
        return resolve_position_limits(cap)

    def _is_pdt_blocked(ny_date: str) -> bool:
        eff_eq = resolve_effective_equity(equity_state, eff_max_buying_power)
        if effective_mode != "DAY" or eff_eq >= RULE3_PDT_EQUITY_THRESHOLD:
            return False
        window_start = get_rolling_business_day_start(ny_date, 5)
        recent = [d for d in day_trades_history if window_start <= d <= ny_date]
        return len(recent) >= RULE3_PDT_MAX_DAY_TRADES

    def _free_cash() -> float:
        allocated = sum(
            float(p["entry_fill"]) * int(p["qty"])
            for lots in open_positions.values()
            for p in lots
        )
        cap = min(equity_state, float(eff_max_buying_power)) if eff_max_buying_power is not None and eff_max_buying_power > 0 else equity_state
        return max(0.0, cap - allocated)

    def _build_sl_tp(entry_fill: float, indicators: Dict[str, Any]) -> Tuple[float, float, float]:
        atr = indicators.get("atr_14")
        if _is_valid_num(atr) and float(atr) > 0:
            raw_sl_dist = 1.5 * float(atr)
        else:
            raw_sl_dist = entry_fill * float(config.sl_pct)
        if effective_mode == "DAY":
            day_max_sl_pct = float(BridgeConfig.get_day_mode_max_sl_pct())
            raw_sl_dist = min(raw_sl_dist, entry_fill * day_max_sl_pct)
        sl_dist = max(0.01, raw_sl_dist)
        sl_price = round(max(0.01, entry_fill - sl_dist), 4)
        rr_mult = 2.0 if effective_mode == "DAY" else 3.0
        tp_price = round(entry_fill + (sl_dist * rr_mult), 4)
        return sl_price, tp_price, round(sl_dist, 4)

    # Pre-fetch bars per symbol once for the full range (cache-first, isolated DB).
    # For daily bars, include a 7-day lookback prior to from_date so day 1 has pre-cutoff context.
    fetch_start = (
        (datetime.strptime(config.from_date, "%Y-%m-%d").date() - timedelta(days=7)).strftime("%Y-%m-%d")
        if is_daily
        else config.from_date
    )
    bars_by_symbol: Dict[str, List[Tuple[datetime, Dict[str, Any]]]] = {}
    total_universe = max(1, len(universe))
    _emit_progress(0.0, "FETCHING_BARS", None, day_index=0, force=True, include_snapshot=True)
    for sym_idx, sym in enumerate(universe):
        _check_cancelled("FETCHING_BARS", sym, 0, (sym_idx / total_universe) * 10.0)
        raw_bars = cache.get_bars(sym, eff_interval, fetch_start, config.to_date)
        parsed: List[Tuple[datetime, Dict[str, Any]]] = []
        for b in raw_bars:
            dt = _parse_bar_timestamp_ny(b.get("time"), is_daily=is_daily)
            if dt is not None:
                parsed.append((dt, b))
        parsed.sort(key=lambda x: x[0])
        bars_by_symbol[sym] = parsed
        _emit_progress(
            ((sym_idx + 1) / total_universe) * 10.0,
            "FETCHING_BARS",
            None,
            day_index=0,
            force=(sym_idx == len(universe) - 1),
            include_snapshot=False,
            current_symbol=sym,
        )

    if is_daily:
        pending_pnl_by_exit_date: Dict[str, float] = {}
        active_daily_lots.clear()
        for day_idx, ny_date in enumerate(trade_dates):
            day_base_pct = 10.0 + (day_idx / total_trade_days) * 90.0
            _check_cancelled("SIMULATING", ny_date, day_idx + 1, day_base_pct)
            # Credit realized PnL and release multi-day open lots strictly AFTER their exit_date (no same-day lookahead).
            due_dates = [d for d in list(pending_pnl_by_exit_date.keys()) if d < ny_date]
            for due_d in due_dates:
                equity_state = max(0.0, round(equity_state + pending_pnl_by_exit_date.pop(due_d), 2))
            active_daily_lots = [lot for lot in active_daily_lots if str(lot["exit_ny_date"]) >= ny_date]
            last_dispatched_by_sym.clear()
            day_d = datetime.strptime(ny_date, "%Y-%m-%d").date()
            d_win_start, d_win_cutoff, _ = resolve_sim_session_window(
                day_d, effective_mode, config, base_start=win_start, base_cutoff=win_cutoff
            )
            sim_tod = time(10, 0, 0)
            if sim_tod < d_win_start or sim_tod >= d_win_cutoff:
                sim_tod = d_win_start
            sim_cutoff_ny = datetime.combine(day_d, sim_tod, tzinfo=NY_TZ)
            sim_cutoff_utc = sim_cutoff_ny.astimezone(timezone.utc)
            _emit_progress(day_base_pct, "SIMULATING", sim_cutoff_ny.isoformat(), day_index=day_idx + 1, force=(day_idx == 0))
            day_allocated = sum(float(lot["notional"]) for lot in active_daily_lots)
            day_open_syms = {lot["symbol"] for lot in active_daily_lots}
            day_open_count = len(day_open_syms)
            day_limits = _position_limits()
            day_cap = min(equity_state, float(eff_max_buying_power)) if eff_max_buying_power is not None and eff_max_buying_power > 0 else equity_state

            day_snap_allowed = (
                snapshot_universe_by_date.get(ny_date, set())
                if snapshot_universe_by_date is not None
                else None
            )
            if day_snap_allowed is not None and not day_snap_allowed:
                _emit_skip(
                    ny_date,
                    "ALL",
                    "L0",
                    f"NO_L0_DATA_FOR_DATE: No saved L0 snapshot for {ny_date} ({effective_mode})",
                    sim_cutoff_ny.isoformat(),
                    decision="NO_DATA",
                    dedup_key="NO_L0_DATA_FOR_DATE",
                )
                continue
            for sym_idx, sym in enumerate(universe):
                sym_pct = day_base_pct + ((sym_idx + 1) / total_universe) * (90.0 / total_trade_days)
                _check_cancelled("SIMULATING", sim_cutoff_ny.isoformat(), day_idx + 1, sym_pct)
                if day_snap_allowed is not None and sym not in day_snap_allowed:
                    continue
                all_sym_bars = bars_by_symbol.get(sym, [])
                pre_bars = [(dt, b) for dt, b in all_sym_bars if dt.strftime("%Y-%m-%d") < ny_date]
                post_bars = [(dt, b) for dt, b in all_sym_bars if dt.strftime("%Y-%m-%d") >= ny_date]

                if not pre_bars:
                    _emit_skip(ny_date, sym, "L0", "NO_DATA_BEFORE_CUTOFF", sim_cutoff_ny.isoformat(), decision="NO_DATA")
                    continue

                entry_dt_ny, entry_bar = pre_bars[-1]
                indicators = _compute_pre_cutoff_indicators(pre_bars, entry_bar, is_daily=True)
                price = indicators["price"]

                if price < eff_min_price:
                    _emit_skip(ny_date, sym, "L0/RULE4", f"Price ${price:.2f} < min ${eff_min_price:.2f}", sim_cutoff_ny.isoformat(), dedup_key="PRICE_LOW")
                    continue
                if eff_max_price is not None and price > eff_max_price:
                    _emit_skip(ny_date, sym, "L0", f"Price ${price:.2f} > max ${eff_max_price:.2f}", sim_cutoff_ny.isoformat(), dedup_key="PRICE_HIGH")
                    continue
                if eff_min_rvol > 0 and indicators["rvol"] < eff_min_rvol:
                    _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x < min {eff_min_rvol:.2f}x", sim_cutoff_ny.isoformat(), dedup_key="RVOL_LOW")
                    continue
                if eff_max_rvol is not None and eff_max_rvol > 0 and indicators["rvol"] > float(eff_max_rvol):
                    _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x > max {float(eff_max_rvol):.2f}x", sim_cutoff_ny.isoformat(), dedup_key="RVOL_HIGH")
                    continue
                existing_daily_lots = [lot for lot in active_daily_lots if lot["symbol"] == sym]
                if existing_daily_lots and (not eff_allow_scale_in or len(existing_daily_lots) >= MAX_OPEN_LOTS_PER_SYMBOL):
                    _emit_skip(ny_date, sym, "L4/SCALE_IN", "Scale-in disabled or max lots reached", sim_cutoff_ny.isoformat(), dedup_key="SCALE_IN_CAP")
                    continue
                if not existing_daily_lots and day_open_count >= int(day_limits["max_concurrent_positions"]):
                    _emit_skip(ny_date, sym, "L4/POS_CAP", f"Max concurrent positions ({day_limits['max_concurrent_positions']}) reached", sim_cutoff_ny.isoformat(), dedup_key="POS_CAP")
                    continue

                news_items, dropped_future = _get_news(ny_date, sym, sim_cutoff_utc)
                action, confidence, rationale = _eval_decision(
                    sym, ny_date, sim_cutoff_ny.isoformat(), indicators, news_items
                )
                _check_cancelled("SIMULATING", sim_cutoff_ny.isoformat(), day_idx + 1, sym_pct)
                if action != "BUY":
                    _emit_skip(
                        ny_date,
                        sym,
                        "L1-L3",
                        rationale,
                        sim_cutoff_ny.isoformat(),
                        dedup_key="DECISION_SKIP",
                        confidence=confidence,
                        news_used=len(news_items),
                        news_dropped_future=dropped_future,
                    )
                    continue

                entry_fill = _apply_slippage(price, config.slippage_bps, is_buy=True)
                sl_price, tp_price, _ = _build_sl_tp(entry_fill, indicators)
                avail_equity = max(0.0, day_cap - day_allocated)
                sym_alloc_daily = sum(float(lot["notional"]) for lot in active_daily_lots if lot["symbol"] == sym)
                sym_cap_remaining_daily = max(0.0, (day_cap * float(day_limits["max_position_equity_pct"])) - sym_alloc_daily)
                qty = _compute_rule1_qty(
                    entry_fill,
                    sl_price,
                    min(avail_equity, sym_cap_remaining_daily),
                    risk_pct=eff_risk_pct,
                    risk_equity=day_cap,
                )
                adv_val = float(
                    (
                        daily_adv20_by_date_sym.get((ny_date, sym))
                        if snapshot_universe_by_date is not None
                        else (daily_adv20_by_sym.get(sym) or indicators.get("avg_vol"))
                    )
                    or 0.0
                )
                if adv_val > 0 and qty > 0:
                    adv_cap_qty = int(adv_val * RULE5_MAX_ADV_PCT)
                    qty = min(qty, adv_cap_qty) if adv_cap_qty > 0 else 0
                if qty <= 0:
                    _emit_skip(
                        ny_date,
                        sym,
                        "L4/RULE1",
                        f"Rule 1/5 sizing returned 0 for ${entry_fill:.2f} (avail ${avail_equity:.2f})",
                        sim_cutoff_ny.isoformat(),
                        dedup_key="RULE1_CASH",
                        news_used=len(news_items),
                        news_dropped_future=dropped_future,
                    )
                    continue
                fee_gate = MoomooFeeModel.evaluate_fee_drag_gate(entry_fill, tp_price, qty)
                if not fee_gate.get("passed", False):
                    _emit_skip(
                        ny_date,
                        sym,
                        "L4/FEE_GATE",
                        str(fee_gate.get("reason") or "Failed fee-drag gate"),
                        sim_cutoff_ny.isoformat(),
                        dedup_key="FEE_GATE",
                        news_used=len(news_items),
                        news_dropped_future=dropped_future,
                    )
                    continue

                if not post_bars:
                    decision_log.append({
                        "ny_date": ny_date,
                        "sim_time": sim_cutoff_ny.isoformat(),
                        "symbol": sym,
                        "stage": "EXIT",
                        "decision": "NO_DATA",
                        "reason": "No post-cutoff bars available for exit simulation",
                        "news_used": len(news_items),
                        "news_dropped_future": dropped_future,
                    })
                    continue

                raw_exit: Optional[float] = None
                exit_dt_ny: Optional[datetime] = None
                exit_reason: Optional[str] = None
                mfe = 0.0
                mae = 0.0
                hwm = entry_fill
                tp1_hit_d = False
                d_sl = sl_price
                d_atr = float(indicators.get("atr_14") or 0.0)
                for bar_dt, bar in post_bars:
                    bar_open = float(bar["open"])
                    bar_high = float(bar["high"])
                    bar_low = float(bar["low"])
                    bar_close = float(bar["close"])
                    mfe = max(mfe, bar_high - entry_fill)
                    mae = min(mae, bar_low - entry_fill)
                    hwm = max(hwm, bar_high)
                    if bar_low <= d_sl:
                        raw_exit, exit_dt_ny = min(bar_open, d_sl), bar_dt
                        exit_reason = "TRAILING_STOP" if tp1_hit_d else "STOP_LOSS"
                        break
                    if not tp1_hit_d and bar_high >= tp_price:
                        tp1_hit_d = True
                        if d_atr > 0:
                            d_sl = max(d_sl, round(hwm - (2.0 * d_atr), 4))
                        else:
                            raw_exit, exit_dt_ny, exit_reason = tp_price, bar_dt, "TAKE_PROFIT"
                            break
                    elif tp1_hit_d and d_atr > 0:
                        d_sl = max(d_sl, round(hwm - (2.0 * d_atr), 4))
                    if eff_mode_exit_enforcement and effective_mode == "SWING" and d_atr > 0 and abs(bar_close - entry_fill) > (2.5 * d_atr):
                        raw_exit, exit_dt_ny, exit_reason = bar_close, bar_dt, "EXIT_SENTINEL_SWING_VOLATILITY_SURGE"
                        break
                if raw_exit is None or exit_dt_ny is None:
                    exit_dt_ny, last_bar = post_bars[-1]
                    raw_exit = float(last_bar["close"])
                    exit_reason = "MARK_TO_MARKET"

                pos = {
                    "ref_id": _make_unique_ref_id(ny_date, sym, entry_dt_ny, used_refs),
                    "cycle_id": f"sim-{ny_date}",
                    "symbol": sym,
                    "ny_date": ny_date,
                    "entry_dt_ny": entry_dt_ny,
                    "entry_fill": entry_fill,
                    "sl_price": sl_price,
                    "tp_price": tp_price,
                    "qty": qty,
                    "mfe": mfe,
                    "mae": mae,
                }
                trade, net_pnl = _close_sim_position(pos, raw_exit, exit_dt_ny, exit_reason, config, effective_mode)
                # Defer crediting realized PnL until its actual exit_date (no multi-day lookahead leak).
                exit_ny_date = exit_dt_ny.strftime("%Y-%m-%d")
                pending_pnl_by_exit_date[exit_ny_date] = pending_pnl_by_exit_date.get(exit_ny_date, 0.0) + net_pnl
                active_daily_lots.append({"symbol": sym, "notional": entry_fill * qty, "exit_ny_date": exit_ny_date})
                day_allocated += entry_fill * qty
                if sym not in day_open_syms:
                    day_open_syms.add(sym)
                    day_open_count += 1
                trades.append(trade)
                decision_log.append({
                    "ny_date": ny_date,
                    "sim_time": sim_cutoff_ny.isoformat(),
                    "symbol": sym,
                    "stage": "L0-L4",
                    "decision": "BUY",
                    "confidence": confidence,
                    "reason": rationale,
                    "exit_reason": exit_reason,
                    "net_pnl": net_pnl,
                    "news_used": len(news_items),
                    "news_dropped_future": dropped_future,
                })
                _emit_progress(sym_pct, "SIMULATING", sim_cutoff_ny.isoformat(), day_index=day_idx + 1, force=False)
        # Settle any remaining realized PnL after final date.
        for rem_pnl in pending_pnl_by_exit_date.values():
            equity_state = max(0.0, round(equity_state + rem_pnl, 2))
    else:
        # Continuous intraday bar-by-bar loop mirroring live monitoring (60s exit sentinel + scan_interval_seconds entry scan).
        sim_started_emitted = False
        for day_idx, ny_date in enumerate(trade_dates):
            day_base_pct = 10.0 + (day_idx / total_trade_days) * 90.0
            _check_cancelled("SIMULATING", ny_date, day_idx + 1, day_base_pct)
            last_dispatched_by_sym.clear()
            day_d = datetime.strptime(ny_date, "%Y-%m-%d").date()
            d_win_start, d_win_cutoff, d_eod_cutoff = resolve_sim_session_window(
                day_d, effective_mode, config, base_start=win_start, base_cutoff=win_cutoff
            )
            carried_unrealized = sum(
                (float(last_seen_bar[s][1]["close"]) - float(p["entry_fill"])) * int(p["qty"])
                for s, lots in open_positions.items()
                if s in last_seen_bar
                for p in lots
            )
            day_opening_equity = equity_state + carried_unrealized
            circuit_breaker_active = False
            day_bars_by_sym: Dict[str, List[Tuple[datetime, Dict[str, Any]]]] = {}
            day_bar_map_by_sym: Dict[str, Dict[datetime, Dict[str, Any]]] = {}
            cursor_by_sym: Dict[str, int] = {}
            ts_set: set = set()
            day_snap_allowed = (
                snapshot_universe_by_date.get(ny_date, set())
                if snapshot_universe_by_date is not None
                else None
            )
            if day_snap_allowed is not None and not day_snap_allowed and not open_positions:
                fallback_iso = datetime.combine(day_d, d_win_start, tzinfo=NY_TZ).isoformat()
                _emit_skip(
                    ny_date,
                    "ALL",
                    "L0",
                    f"NO_L0_DATA_FOR_DATE: No saved L0 snapshot for {ny_date} ({effective_mode})",
                    fallback_iso,
                    decision="NO_DATA",
                    dedup_key="NO_L0_DATA_FOR_DATE",
                )
                continue
            for sym in universe:
                if day_snap_allowed is not None and sym not in day_snap_allowed and sym not in open_positions:
                    continue
                d_bars = [(dt, b) for dt, b in bars_by_symbol.get(sym, []) if dt.strftime("%Y-%m-%d") == ny_date]
                day_bars_by_sym[sym] = d_bars
                day_bar_map_by_sym[sym] = {dt: b for dt, b in d_bars}
                cursor_by_sym[sym] = 0
                for dt, _ in d_bars:
                    ts_set.add(dt)

            if not ts_set:
                fallback_iso = datetime.combine(day_d, d_win_start, tzinfo=NY_TZ).isoformat()
                empty_targets = (
                    [s for s in universe if s in day_snap_allowed or s in open_positions]
                    if day_snap_allowed is not None
                    else universe
                )
                for sym in empty_targets:
                    _emit_skip(ny_date, sym, "L0", "NO_DATA_BEFORE_CUTOFF", fallback_iso, decision="NO_DATA")
                continue

            last_scan_dt: Optional[datetime] = None
            sorted_ts = sorted(ts_set)
            total_ts = max(1, len(sorted_ts))
            for ts_idx, t in enumerate(sorted_ts):
                t_iso = t.isoformat()
                t_pct = day_base_pct + ((ts_idx + 1) / total_ts) * (90.0 / total_trade_days)
                _check_cancelled("SIMULATING", t_iso, day_idx + 1, t_pct)
                _emit_progress(t_pct, "SIMULATING", t_iso, day_index=day_idx + 1, force=(not sim_started_emitted))
                sim_started_emitted = True
                t_utc = t.astimezone(timezone.utc)
                t_tod = t.timetz().replace(tzinfo=None)

                # Step A: Exit Sentinel runs on EVERY fine base bar (mandatory DAY EOD flatten + TP1/BE/Chandelier trailing).
                for sym in list(open_positions.keys()):
                    bar = day_bar_map_by_sym.get(sym, {}).get(t)
                    if bar is None:
                        continue
                    last_seen_bar[sym] = (t, bar)
                    bar_open = float(bar["open"])
                    bar_high = float(bar["high"])
                    bar_low = float(bar["low"])
                    remaining_lots: List[Dict[str, Any]] = []
                    for pos in open_positions[sym]:
                        entry_p = float(pos["entry_fill"])
                        tp1_p = float(pos["tp_price"])
                        cur_qty = int(pos["qty"])
                        exit_dec = evaluate_exit_decision(
                            entry_price=entry_p,
                            current_price=float(bar["close"]),
                            bar_high=bar_high,
                            bar_low=bar_low,
                            bar_open=bar_open,
                            sl_price=float(pos["sl_price"]),
                            tp1_price=tp1_p,
                            qty=cur_qty,
                            trading_mode=effective_mode,
                            now_tod=t_tod,
                            eod_cutoff=d_eod_cutoff,
                            tp1_hit=bool(pos.get("tp1_hit")),
                            hwm=float(pos.get("hwm", entry_p)),
                            atr=float(pos.get("atr_14") or 0.0),
                            enforce_mode_exit=eff_mode_exit_enforcement,
                            is_short=False,
                            tp1_fill_price=_apply_slippage(tp1_p, config.slippage_bps, is_buy=False),
                        )
                        if exit_dec["reason"] != "EOD_CUTOFF":
                            pos["mfe"] = max(float(pos["mfe"]), bar_high - entry_p)
                            pos["mae"] = min(float(pos["mae"]), bar_low - entry_p)
                            pos["hwm"] = max(float(pos.get("hwm", entry_p)), bar_high)
                        act = exit_dec["action"]
                        if act == "HOLD":
                            remaining_lots.append(pos)
                            continue
                        if act == "UPDATE_TRAIL_SL":
                            pos["sl_price"] = float(exit_dec["new_sl_price"])
                            remaining_lots.append(pos)
                            continue
                        if act == "EXIT_TP1_PARTIAL":
                            partial_qty = int(exit_dec["qty"])
                            orig_buy_fee = float(
                                MoomooFeeModel.calculate_order_fee(price=entry_p, quantity=cur_qty, side="BUY")["total_fee"]
                            )
                            partial_pos = {
                                **pos,
                                "ref_id": _make_unique_ref_id(ny_date, sym, t, used_refs),
                                "qty": partial_qty,
                                "buy_fee_override": orig_buy_fee,
                            }
                            p_trade, p_net = _close_sim_position(partial_pos, float(exit_dec["exit_price"]), t, "TP1_PARTIAL", config, effective_mode)
                            equity_state = max(0.0, round(equity_state + p_net, 2))
                            trades.append(p_trade)
                            if effective_mode == "DAY" and pos.get("ny_date") == ny_date and not pos.get("pdt_counted"):
                                day_trades_history.append(ny_date)
                                pos["pdt_counted"] = True
                            decision_log.append({
                                "ny_date": ny_date,
                                "sim_time": t_iso,
                                "symbol": sym,
                                "stage": "EXIT",
                                "decision": "SELL",
                                "reason": f"TP1 partial exit ({partial_qty} sh) + BE/trailing",
                                "exit_reason": "TP1_PARTIAL",
                                "net_pnl": p_net,
                                "news_used": 0,
                                "news_dropped_future": 0,
                            })
                            pos["qty"] = cur_qty - partial_qty
                            pos["buy_fee_override"] = 0.0
                            pos["tp1_hit"] = True
                            pos["sl_price"] = float(exit_dec["new_sl_price"])
                            remaining_lots.append(pos)
                            continue
                        exit_tuple = (float(exit_dec["exit_price"]), str(exit_dec["reason"]))
                        if exit_tuple is not None:
                            raw_exit, exit_reason = exit_tuple
                            trade, net_pnl = _close_sim_position(pos, raw_exit, t, exit_reason, config, effective_mode)
                            equity_state = max(0.0, round(equity_state + net_pnl, 2))
                            trades.append(trade)
                            last_exit_dt[sym] = t
                            if effective_mode == "DAY" and pos.get("ny_date") == ny_date and not pos.get("pdt_counted"):
                                day_trades_history.append(ny_date)
                                pos["pdt_counted"] = True
                            decision_log.append({
                                "ny_date": ny_date,
                                "sim_time": t_iso,
                                "symbol": sym,
                                "stage": "EXIT",
                                "decision": "SELL",
                                "reason": f"Closed ({exit_reason})",
                                "exit_reason": exit_reason,
                                "net_pnl": net_pnl,
                                "news_used": 0,
                                "news_dropped_future": 0,
                            })
                            _emit_progress(t_pct, "SIMULATING", t_iso, day_index=day_idx + 1, force=False)
                        else:
                            remaining_lots.append(pos)
                    if remaining_lots:
                        open_positions[sym] = remaining_lots
                    else:
                        del open_positions[sym]

                # Update RULE_2 daily drawdown circuit breaker (includes unrealized MTM on open positions).
                if day_opening_equity > 0:
                    unrealized_pnl = sum(
                        (float(last_seen_bar[s][1]["close"]) - float(p["entry_fill"])) * int(p["qty"])
                        for s, lots in open_positions.items()
                        if s in last_seen_bar
                        for p in lots
                    )
                    mtm_equity = equity_state + unrealized_pnl
                    rule2_limit_pct = float(BridgeConfig.get_daily_drawdown_limit_pct())
                    dd_pct = ((day_opening_equity - mtm_equity) / day_opening_equity) * 100.0
                    if dd_pct > rule2_limit_pct:
                        circuit_breaker_active = True

                # Step B: Entry scan within Rule 6 window (half-day aware), on scan_interval_seconds cadence.
                if t_tod < d_win_start or t_tod >= d_win_cutoff:
                    continue
                syms_at_t = [sym for sym in universe if day_bar_map_by_sym.get(sym, {}).get(t) is not None]
                if not syms_at_t:
                    continue
                for sym in syms_at_t:
                    last_seen_bar[sym] = (t, day_bar_map_by_sym[sym][t])
                    d_bars = day_bars_by_sym[sym]
                    cur_idx = cursor_by_sym[sym]
                    while cur_idx < len(d_bars) and d_bars[cur_idx][0] <= t:
                        cur_idx += 1
                    cursor_by_sym[sym] = cur_idx
                if last_scan_dt is not None and (t - last_scan_dt).total_seconds() < scan_interval_seconds:
                    continue
                last_scan_dt = t

                if circuit_breaker_active:
                    cb_limit = float(BridgeConfig.get_daily_drawdown_limit_pct())
                    for sym in syms_at_t:
                        _emit_skip(ny_date, sym, "L4/RULE2", f"Daily circuit breaker > {cb_limit:.1f}% drawdown", t_iso, dedup_key="RULE2_CB")
                    continue
                if _is_pdt_blocked(ny_date):
                    for sym in syms_at_t:
                        _emit_skip(ny_date, sym, "L4/RULE3", f"PDT limit ({RULE3_PDT_MAX_DAY_TRADES} day trades/5d, equity < ${RULE3_PDT_EQUITY_THRESHOLD:,.0f})", t_iso, dedup_key="RULE3_PDT")
                    continue

                limits = _position_limits()
                for sym in syms_at_t:
                    _check_cancelled("SIMULATING", t_iso, day_idx + 1, t_pct)
                    if day_snap_allowed is not None and sym not in day_snap_allowed:
                        continue
                    bar = day_bar_map_by_sym[sym][t]
                    pre_bars = day_bars_by_sym[sym][: cursor_by_sym[sym]]
                    if not pre_bars:
                        continue
                    existing_lots = open_positions.get(sym, [])
                    if existing_lots and (not eff_allow_scale_in or len(existing_lots) >= MAX_OPEN_LOTS_PER_SYMBOL):
                        _emit_skip(ny_date, sym, "L4/SCALE_IN", "Scale-in disabled or max lots reached", t_iso, dedup_key="SCALE_IN_CAP")
                        continue
                    if not existing_lots and len(open_positions) >= int(limits["max_concurrent_positions"]):
                        _emit_skip(ny_date, sym, "L4/POS_CAP", f"Max concurrent positions ({limits['max_concurrent_positions']}) reached", t_iso, dedup_key="POS_CAP")
                        continue
                    prev_exit = last_exit_dt.get(sym)
                    if prev_exit is not None and post_exit_cooldown_minutes > 0:
                        elapsed_s = (t - prev_exit).total_seconds()
                        if elapsed_s < post_exit_cooldown_minutes * 60:
                            _emit_skip(ny_date, sym, "L4/COOLDOWN", f"Post-exit cooldown ({post_exit_cooldown_minutes}m)", t_iso, dedup_key="POST_EXIT_COOLDOWN")
                            continue

                    indicators = _compute_pre_cutoff_indicators(pre_bars, bar, is_daily=False)
                    # Warm up 15m ATR-14 across prior intraday sessions when available (Day 2+ runs).
                    if indicators.get("atr_14") is None:
                        prior_intraday = [(dt, b) for dt, b in bars_by_symbol.get(sym, []) if dt <= t]
                        if len(prior_intraday) > len(pre_bars):
                            indicators["atr_14"] = _compute_atr_14(_resample_bars_to_15m(prior_intraday), 14)
                    price = indicators["price"]
                    if price < eff_min_price:
                        _emit_skip(ny_date, sym, "L0/RULE4", f"Price ${price:.2f} < min ${eff_min_price:.2f}", t_iso, dedup_key="PRICE_LOW")
                        continue
                    if eff_max_price is not None and price > eff_max_price:
                        _emit_skip(ny_date, sym, "L0", f"Price ${price:.2f} > max ${eff_max_price:.2f}", t_iso, dedup_key="PRICE_HIGH")
                        continue
                    if eff_min_rvol > 0 and indicators["rvol"] < eff_min_rvol:
                        _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x < min {eff_min_rvol:.2f}x", t_iso, dedup_key="RVOL_LOW")
                        continue
                    if eff_max_rvol is not None and eff_max_rvol > 0 and indicators["rvol"] > float(eff_max_rvol):
                        _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x > max {float(eff_max_rvol):.2f}x", t_iso, dedup_key="RVOL_HIGH")
                        continue

                    # Mirror live _filter_watchlist_changes delta-change gate ONLY for candidates passing L0 filters.
                    prev_disp = last_dispatched_by_sym.get(sym)
                    if prev_disp is not None and cooldown_minutes > 0:
                        disp_dt, disp_price, disp_rvol = prev_disp
                        if (t - disp_dt).total_seconds() < cooldown_minutes * 60:
                            p_delta_pct = (abs(price - disp_price) / disp_price * 100.0) if disp_price > 0 else 100.0
                            r_delta_pct = (abs(indicators["rvol"] - disp_rvol) / max(0.01, disp_rvol) * 100.0)
                            if p_delta_pct < price_delta_gate_pct and r_delta_pct < rvol_delta_gate_pct:
                                _emit_skip(ny_date, sym, "L0/DELTA", f"Within {cooldown_minutes}m cooldown (dP {p_delta_pct:.2f}%, dRVOL {r_delta_pct:.1f}%)", t_iso, dedup_key="DELTA_COOLDOWN")
                                continue
                    last_dispatched_by_sym[sym] = (t, price, float(indicators["rvol"]))

                    news_items, dropped_future = _get_news(ny_date, sym, t_utc)
                    action, confidence, rationale = _eval_decision(sym, ny_date, t_iso, indicators, news_items)
                    _check_cancelled("SIMULATING", t_iso, day_idx + 1, t_pct)
                    if action != "BUY":
                        _emit_skip(
                            ny_date,
                            sym,
                            "L1-L3",
                            rationale,
                            t_iso,
                            dedup_key="DECISION_SKIP",
                            confidence=confidence,
                            news_used=len(news_items),
                            news_dropped_future=dropped_future,
                        )
                        continue

                    entry_fill = _apply_slippage(price, config.slippage_bps, is_buy=True)
                    sl_price, tp_price, _ = _build_sl_tp(entry_fill, indicators)
                    free_cash = _free_cash()
                    sym_alloc = sum(float(p["entry_fill"]) * int(p["qty"]) for p in existing_lots)
                    existing_risk = sum(
                        max(0.0, float(p["entry_fill"]) - float(p["sl_price"])) * int(p["qty"])
                        for p in existing_lots
                    )
                    cap = min(equity_state, float(eff_max_buying_power)) if eff_max_buying_power is not None and eff_max_buying_power > 0 else equity_state
                    sym_cap_remaining = max(0.0, (cap * float(limits["max_position_equity_pct"])) - sym_alloc)
                    effective_buy_cap = min(free_cash, sym_cap_remaining)
                    remaining_risk_budget = max(0.0, (cap * eff_risk_pct) - existing_risk)
                    risk_per_share = abs(entry_fill - sl_price)
                    if existing_lots and (risk_per_share <= 0 or remaining_risk_budget < risk_per_share):
                        _emit_skip(
                            ny_date,
                            sym,
                            "L4/COMBINED_RISK_CAP",
                            f"Combined risk budget exhausted (existing ${existing_risk:.2f}, cap ${cap * eff_risk_pct:.2f})",
                            t_iso,
                            dedup_key="COMBINED_RISK_CAP",
                            news_used=len(news_items),
                            news_dropped_future=dropped_future,
                        )
                        continue
                    qty = _compute_rule1_qty(
                        entry_fill,
                        sl_price,
                        effective_buy_cap,
                        risk_pct=eff_risk_pct,
                        risk_equity=cap,
                    )
                    if existing_lots and risk_per_share > 0:
                        qty = min(qty, int(remaining_risk_budget // risk_per_share))
                    # Rule 5 uses verified DAILY ADV20 only (never intraday bar volume).
                    adv_val = float(
                        (
                            daily_adv20_by_date_sym.get((ny_date, sym))
                            if snapshot_universe_by_date is not None
                            else daily_adv20_by_sym.get(sym)
                        )
                        or 0.0
                    )
                    if adv_val > 0 and qty > 0:
                        adv_cap_qty = int(adv_val * RULE5_MAX_ADV_PCT)
                        qty = min(qty, adv_cap_qty) if adv_cap_qty > 0 else 0
                    if qty <= 0:
                        _emit_skip(
                            ny_date,
                            sym,
                            "L4/RULE1",
                            f"Rule 1/5 sizing returned 0 (avail ${effective_buy_cap:.2f}, price ${entry_fill:.2f})",
                            t_iso,
                            dedup_key="RULE1_CASH",
                            news_used=len(news_items),
                            news_dropped_future=dropped_future,
                        )
                        continue
                    fee_gate = MoomooFeeModel.evaluate_fee_drag_gate(entry_fill, tp_price, qty)
                    if not fee_gate.get("passed", False):
                        _emit_skip(
                            ny_date,
                            sym,
                            "L4/FEE_GATE",
                            str(fee_gate.get("reason") or "Failed fee-drag gate"),
                            t_iso,
                            dedup_key="FEE_GATE",
                            news_used=len(news_items),
                            news_dropped_future=dropped_future,
                        )
                        continue

                    is_scale_in = bool(existing_lots)
                    new_lot = {
                        "ref_id": _make_unique_ref_id(ny_date, sym, t, used_refs),
                        "cycle_id": f"sim-{ny_date}",
                        "symbol": sym,
                        "ny_date": ny_date,
                        "entry_dt_ny": t,
                        "entry_fill": entry_fill,
                        "sl_price": sl_price,
                        "tp_price": tp_price,
                        "atr_14": indicators.get("atr_14") or 0.0,
                        "hwm": entry_fill,
                        "tp1_hit": False,
                        "qty": qty,
                        "mfe": 0.0,
                        "mae": 0.0,
                    }
                    open_positions.setdefault(sym, []).append(new_lot)
                    total_qty = sum(int(p["qty"]) for p in open_positions[sym])
                    decision_log.append({
                        "ny_date": ny_date,
                        "sim_time": t_iso,
                        "symbol": sym,
                        "stage": "SCALE_IN" if is_scale_in else "L0-L4",
                        "decision": "BUY",
                        "confidence": confidence,
                        "reason": (
                            f"Scale-in +{qty} shares (lot {len(open_positions[sym])}/{MAX_OPEN_LOTS_PER_SYMBOL}, total {total_qty}) — {rationale}"
                            if is_scale_in
                            else rationale
                        ),
                        "news_used": len(news_items),
                        "news_dropped_future": dropped_future,
                    })
                    _emit_progress(t_pct, "SIMULATING", t_iso, day_index=day_idx + 1, force=False)

            # Mandatory end-of-day flatten for DAY mode (independent of mode_exit_enforcement_enabled).
            if effective_mode == "DAY":
                for sym in list(open_positions.keys()):
                    d_bars = day_bars_by_sym.get(sym, [])
                    fallback = d_bars[-1] if d_bars else last_seen_bar.get(sym)
                    if fallback is None:
                        continue
                    exit_dt_ny, last_bar = fallback
                    for pos in open_positions.pop(sym):
                        trade, net_pnl = _close_sim_position(pos, float(last_bar["close"]), exit_dt_ny, "EOD_LAST_BAR", config, effective_mode)
                        equity_state = max(0.0, round(equity_state + net_pnl, 2))
                        trades.append(trade)
                        last_exit_dt[sym] = exit_dt_ny
                        if pos.get("ny_date") == ny_date and not pos.get("pdt_counted"):
                            day_trades_history.append(ny_date)
                            pos["pdt_counted"] = True
                        decision_log.append({
                            "ny_date": ny_date,
                            "sim_time": exit_dt_ny.isoformat(),
                            "symbol": sym,
                            "stage": "EXIT",
                            "decision": "SELL",
                            "reason": "Closed (EOD_LAST_BAR)",
                            "exit_reason": "EOD_LAST_BAR",
                            "net_pnl": net_pnl,
                            "news_used": 0,
                            "news_dropped_future": 0,
                        })

        # Close any carried SWING positions at the final available bar <= to_date.
        for sym in list(open_positions.keys()):
            fallback = last_seen_bar.get(sym)
            if fallback is None:
                continue
            exit_dt_ny, last_bar = fallback
            for pos in open_positions.pop(sym):
                trade, net_pnl = _close_sim_position(pos, float(last_bar["close"]), exit_dt_ny, "MARK_TO_MARKET", config, effective_mode)
                equity_state = max(0.0, round(equity_state + net_pnl, 2))
                trades.append(trade)
                decision_log.append({
                    "ny_date": exit_dt_ny.strftime("%Y-%m-%d"),
                    "sim_time": exit_dt_ny.isoformat(),
                    "symbol": sym,
                    "stage": "EXIT",
                    "decision": "SELL",
                    "reason": "Closed (MARK_TO_MARKET)",
                    "exit_reason": "MARK_TO_MARKET",
                    "net_pnl": net_pnl,
                    "news_used": 0,
                    "news_dropped_future": 0,
                })

    final_progress = {
        "progress_pct": 100.0,
        "phase": "COMPLETED",
        "sim_time": config.to_date,
        "day_index": len(trade_dates),
        "total_days": len(trade_dates),
        "llm_calls_used": llm_calls_used,
        "open_positions_count": _current_open_pos_count(),
        "trades_count": len(trades),
        "decision_log_count": len(decision_log),
        "cancel_requested": False,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    return _build_result_payload(final_progress)
