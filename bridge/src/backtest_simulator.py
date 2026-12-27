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
from datetime import datetime, time, timedelta, timezone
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
    fetch_yahoo_screener_symbols,
    fetch_yahoo_spark_daily_batch,
    filter_news_point_in_time,
    get_active_llm_backend,
    normalize_us_symbol,
    call_stateless_llm,
)
from .config import BridgeConfig
from .retrospective import compute_trade_interest_fee

logger = logging.getLogger(__name__)

NY_TZ = ZoneInfo("America/New_York")

MAX_FULL_SYSTEM_SYMBOLS = 20  # Cap for explicit ticker overrides in resolve_universe()
MAX_BROAD_POOL_SYMBOLS = 200
MAX_OPEN_LOTS_PER_SYMBOL = 3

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
_POS_NEWS_RE = re.compile(
    r"\b(?:beat|upgrade|raise guidance|raises outlook|contract|approval|buyback|surge|record revenue|record profit|partnership|acquisition|bullish|outperform)\b",
    re.IGNORECASE,
)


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
    """Read current screener_config from SQLite with safe defaults if unavailable."""
    defaults: Dict[str, Any] = {
        "trading_mode": "DAY",
        "min_price": 5.0,
        "max_price": 500.0,
        "min_rvol": 0.0,
        "max_rvol": None,
        "min_volume": 0.0,
        "max_candidates_per_lane": 5,
        "max_buying_power": None,
        "scan_interval_seconds": 300,
        "mode_exit_enforcement_enabled": False,
        "allow_scale_in": True,
        "risk_per_trade_pct": 0.02,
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
            raw_min_p = _safe_cfg_float(d.get("min_price"), 5.0, min_val=0.0)
            min_price = float(raw_min_p) if raw_min_p is not None else 5.0
            raw_max_p = _safe_cfg_float(d.get("max_price"), 500.0, min_val=0.0)
            max_price = float(raw_max_p) if raw_max_p is not None else 500.0
            min_rvol = float(_safe_cfg_float(d.get("min_rvol"), 0.0, min_val=0.0) or 0.0)
            raw_max_rvol = _safe_cfg_float(d.get("max_rvol"), None, min_val=0.0)
            max_rvol = raw_max_rvol if raw_max_rvol is not None and raw_max_rvol > 0 else None
            min_volume = float(_safe_cfg_float(d.get("min_volume"), 0.0, min_val=0.0) or 0.0)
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
            return {
                "trading_mode": mode,
                "min_price": max(5.0, min_price),
                "max_price": max(max(5.0, min_price), max_price) if max_price > 0 else max(500.0, min_price),
                "min_rvol": max(0.0, min_rvol),
                "max_rvol": max_rvol,
                "min_volume": max(0.0, min_volume),
                "max_candidates_per_lane": max_candidates_per_lane,
                "max_buying_power": max_buying_power,
                "scan_interval_seconds": scan_interval,
                "mode_exit_enforcement_enabled": mode_exit_enforcement,
                "allow_scale_in": allow_scale_in,
                "risk_per_trade_pct": 0.02,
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
    max_price: float,
    min_rvol: float = 0.0,
    max_rvol: Optional[float] = None,
    min_volume: float = 0.0,
    max_candidates_per_lane: int = 5,
    trading_mode: str = "DAY",
    top_n: Optional[int] = None,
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
    momentum_scored: List[Tuple[float, str]] = []
    setup_scored: List[Tuple[float, str]] = []

    def _safe_pos_float(val: Any, fallback: float) -> float:
        try:
            f = float(val)
            return f if math.isfinite(f) and f >= 0 else fallback
        except (TypeError, ValueError):
            return fallback

    for sym, bars in daily_by_symbol.items():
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
        if not math.isfinite(price) or price < eff_min_p or price > max_price:
            continue
        quality_passed += 1
        vols = [_safe_pos_float(b.get("volume"), 0.0) for b in pre]
        adv_window = vols[-21:-1] if len(vols) > 1 else vols
        adv = sum(adv_window) / max(1, len(adv_window)) if adv_window else 0.0
        if min_volume > 0 and adv < min_volume:
            continue
        last_vol = vols[-1] if vols else 0.0
        rvol = (last_vol / adv) if adv > 0 else 1.0
        if min_rvol > 0 and rvol < min_rvol:
            continue
        if max_rvol is not None and rvol > max_rvol:
            continue
        prev_close = _safe_pos_float(pre[-2].get("close"), price) if len(pre) >= 2 else price
        if prev_close <= 0:
            prev_close = price
        chg_pct = abs((price - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
        open_p = _safe_pos_float(last.get("open"), price) or price
        high_p = _safe_pos_float(last.get("high"), price) or price
        low_p = _safe_pos_float(last.get("low"), price) or price
        range_pct = ((high_p - low_p) / open_p) * 100.0 if open_p > 0 else 0.0
        mom_score = (min(rvol, 5.0) * 1.5) + (min(chg_pct, 20.0) * 0.5)
        setup_score = (min(range_pct, 20.0) * 0.6) + (min(rvol, 5.0) * 1.0)
        momentum_scored.append((mom_score, sym))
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


def _iter_weekdays(from_date: str, to_date: str) -> List[str]:
    start = datetime.strptime(from_date, "%Y-%m-%d").date()
    end = datetime.strptime(to_date, "%Y-%m-%d").date()
    days: List[str] = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5:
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

    return {
        "price": round(entry_price, 4),
        "pct_change_pct": round(pct_change, 2),
        "rvol": round(rvol, 2),
        "sma_fast": round(sma_fast, 4),
        "sma_slow": round(sma_slow, 4),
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
) -> Tuple[str, float, str]:
    """Multi-factor L1-L3 scorer (VWAP, RSI-14, higher-low, breakout, RVOL, sentiment, anti-chase, wick)."""
    reasons: List[str] = []
    pos_hit = False
    for item in (news_items or []):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        neg_match = _NEG_NEWS_RE.search(title)
        if neg_match:
            return "SKIP", 0.0, f"Negative news veto ({neg_match.group(0).lower()})"
        if not pos_hit and _POS_NEWS_RE.search(title):
            pos_hit = True

    score = 0.0
    if indicators.get("trend_up"):
        score += 0.20
        reasons.append("trend_up")
    above_vwap = indicators.get("above_vwap")
    if above_vwap is True:
        score += 0.15
        reasons.append("vwap+")
    elif above_vwap is False:
        score -= 0.15
        reasons.append("vwap-")
    raw_rsi = indicators.get("rsi_14")
    if _is_valid_num(raw_rsi):
        rsi = float(raw_rsi)
        if 50.0 <= rsi <= 70.0:
            score += 0.15
            reasons.append(f"rsi{int(round(rsi))}")
        elif rsi > 75.0:
            score -= 0.20
            reasons.append(f"rsi_ob({rsi:.0f})")
        elif rsi < 40.0:
            score -= 0.15
            reasons.append(f"rsi_wk({rsi:.0f})")
    pct_chg = float(indicators["pct_change_pct"]) if _is_valid_num(indicators.get("pct_change_pct")) else 0.0
    if pct_chg >= 0.3:
        score += 0.10
        reasons.append(f"mom+{pct_chg}%")
    if indicators.get("broke_prev_high") and indicators.get("body_bullish"):
        score += 0.10
        reasons.append("brk")
    if indicators.get("higher_low"):
        score += 0.10
        reasons.append("hl")
    rvol = float(indicators["rvol"]) if _is_valid_num(indicators.get("rvol")) else 0.0
    if rvol >= max(1.8, min_rvol):
        score += 0.20
        reasons.append(f"rvol{rvol}x++")
    elif rvol >= max(1.2, min_rvol):
        score += 0.10
        reasons.append(f"rvol{rvol}x")
    if pos_hit:
        score += 0.15
        reasons.append("pos_news")
    ext_pct = float(indicators["ext_from_sma_slow_pct"]) if _is_valid_num(indicators.get("ext_from_sma_slow_pct")) else 0.0
    if ext_pct > 3.0:
        score -= 0.25
        reasons.append(f"chase({ext_pct:.1f}%)")
    wick = float(indicators["upper_wick_ratio"]) if _is_valid_num(indicators.get("upper_wick_ratio")) else 0.0
    if wick > 0.55:
        score -= 0.20
        reasons.append(f"wick({wick:.2f})")

    score = round(max(0.0, min(1.0, score)), 4)
    if score >= 0.65:
        return "BUY", round(score, 2), f"Rule pass ({', '.join(reasons)})"
    return "SKIP", round(score, 2), f"Score {score:.2f} < 0.65 ({', '.join(reasons) or 'weak setup'})"


def _compute_rule1_qty(
    entry_fill: float,
    sl_price: float,
    equity: float,
    risk_pct: float = 0.02,
    fallback_qty: int = 10,
) -> int:
    """Rule 1 max risk position sizing (capped by available equity)."""
    if entry_fill <= 0 or equity <= 0:
        return 0
    risk_per_share = max(0.01, abs(entry_fill - sl_price))
    max_risk_usd = equity * risk_pct
    qty_by_risk = int(max_risk_usd // risk_per_share)
    qty_by_cash = int(equity // entry_fill)
    qty = min(qty_by_risk if qty_by_risk > 0 else fallback_qty, qty_by_cash)
    return max(0, qty)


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


def run_full_system_backtest(
    source_db_path: Path | str,
    cache: BacktestKlineCache,
    config: BacktestConfig,
    *,
    screener_db_path: Optional[Path | str] = None,
    data_provider: str = "yahoo",
    decision_engine: str = "rule_based",
    include_news: bool = False,
    symbols: Optional[List[str]] = None,
    news_fetcher: Optional[Callable[[str, str, str, datetime], Tuple[List[Dict[str, Any]], int]]] = None,
    llm_caller: Optional[Callable[..., Dict[str, Any]]] = None,
    broad_pool_fetcher: Optional[Callable[[], List[str]]] = None,
    spark_fetcher: Optional[Callable[[List[str]], Dict[str, List[Dict[str, Any]]]]] = None,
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
        else bool(screener_cfg.get("mode_exit_enforcement_enabled", False))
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
    raw_max_price = float(screener_cfg["max_price"])
    if eff_min_price > raw_max_price:
        if config.min_price is not None:
            eff_max_price = 10_000.0
        else:
            raise ValueError(
                f"Effective min_price ({eff_min_price}) exceeds screener max_price ({raw_max_price})"
            )
    else:
        eff_max_price = raw_max_price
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
        "mode_exit_enforcement_enabled": eff_mode_exit_enforcement,
        "allow_scale_in": eff_allow_scale_in,
    }
    win_start, win_cutoff = config.effective_window(effective_mode)

    # 2-Stage Broad L0 Funnel when user omits explicit tickers (both Yahoo and Moomoo)
    l0_funnel: Optional[Dict[str, Any]] = None
    if symbols:
        universe = resolve_universe(symbols)
    else:
        db_syms = load_historical_db_symbols(source_db_path, limit=100)
        scr_syms = broad_pool_fetcher() if broad_pool_fetcher is not None else fetch_yahoo_screener_symbols(count_per_screener=100)
        pool: List[str] = []
        seen_pool = set()
        for src_list in (db_syms, scr_syms, DEFAULT_UNIVERSE):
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
        daily_map = spark_fetcher(pool) if spark_fetcher is not None else fetch_yahoo_spark_daily_batch(pool, range_str=spark_range)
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
        )
        fallback_used = not bool(selected)
        universe = selected if selected else resolve_universe(None)
        l0_funnel = {
            **counts,
            "pool_size": len(pool),
            "spark_returned": len(daily_map),
            "stage4_kline_selected": len(universe),
            "fallback_used": fallback_used,
            "spark_range": spark_range,
            "sources": {
                "db_history": len(db_syms),
                "yahoo_screener": len(scr_syms),
                "seed_defaults": len(DEFAULT_UNIVERSE),
            },
        }

    news_fn = news_fetcher or fetch_point_in_time_news
    llm_fn = llm_caller or call_stateless_llm
    llm_backend = "custom" if llm_caller is not None else get_active_llm_backend()
    cooldown_minutes = max(0, int(getattr(BridgeConfig, "WATCHLIST_COOLDOWN_MINUTES", 30)))

    is_daily = config.interval == "day"
    sim_mode = "daily" if is_daily else "continuous_intraday"
    trades: List[Dict[str, Any]] = []
    decision_log: List[Dict[str, Any]] = []
    seen_skip_keys: set = set()
    used_refs: set = set()
    raw_news_cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    seen_used_news: set = set()
    max_dropped_news_by_day_sym: Dict[Tuple[str, str], int] = {}
    llm_calls_used = 0
    equity_state = float(config.starting_equity)
    open_positions: Dict[str, List[Dict[str, Any]]] = {}
    last_exit_dt: Dict[str, datetime] = {}
    last_seen_bar: Dict[str, Tuple[datetime, Dict[str, Any]]] = {}

    def _emit_skip(
        ny_date: str,
        sym: str,
        stage: str,
        reason: str,
        sim_time_iso: str,
        *,
        dedup_key: Optional[str] = None,
        confidence: Optional[float] = None,
        news_used: int = 0,
        news_dropped_future: int = 0,
    ) -> None:
        key = (ny_date, sym, stage, dedup_key or reason)
        if key in seen_skip_keys:
            return
        seen_skip_keys.add(key)
        row: Dict[str, Any] = {
            "ny_date": ny_date,
            "sim_time": sim_time_iso,
            "symbol": sym,
            "stage": stage,
            "decision": "SKIP",
            "reason": reason,
            "news_used": news_used,
            "news_dropped_future": news_dropped_future,
        }
        if confidence is not None:
            row["confidence"] = confidence
        decision_log.append(row)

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

    def _eval_decision(
        sym: str,
        ny_date: str,
        sim_cutoff_iso: str,
        indicators: Dict[str, Any],
        news_items: List[Dict[str, Any]],
    ) -> Tuple[str, float, str]:
        nonlocal llm_calls_used
        if decision_engine == "llm":
            llm_calls_used += 1
            llm_res = llm_fn(
                symbol=sym,
                ny_date=ny_date,
                sim_cutoff_iso=sim_cutoff_iso,
                indicators=indicators,
                news_items=news_items,
            )
            raw_conf = llm_res.get("confidence", 0.0)
            try:
                conf_val = 0.0 if isinstance(raw_conf, bool) else float(raw_conf)
                confidence = max(0.0, min(1.0, conf_val)) if math.isfinite(conf_val) else 0.0
            except (TypeError, ValueError):
                confidence = 0.0
            return (
                str(llm_res.get("action", "SKIP")),
                confidence,
                str(llm_res.get("rationale", "")),
            )
        return _score_rule_based(indicators, news_items, eff_min_rvol)

    def _free_cash() -> float:
        allocated = sum(
            float(p["entry_fill"]) * int(p["qty"])
            for lots in open_positions.values()
            for p in lots
        )
        cap = min(equity_state, float(eff_max_buying_power)) if eff_max_buying_power is not None and eff_max_buying_power > 0 else equity_state
        return max(0.0, cap - allocated)

    # Pre-fetch bars per symbol once for the full range (cache-first, isolated DB).
    # For daily bars, include a 7-day lookback prior to from_date so day 1 has pre-cutoff context.
    fetch_start = (
        (datetime.strptime(config.from_date, "%Y-%m-%d").date() - timedelta(days=7)).strftime("%Y-%m-%d")
        if is_daily
        else config.from_date
    )
    bars_by_symbol: Dict[str, List[Tuple[datetime, Dict[str, Any]]]] = {}
    for sym in universe:
        raw_bars = cache.get_bars(sym, config.interval, fetch_start, config.to_date)
        parsed: List[Tuple[datetime, Dict[str, Any]]] = []
        for b in raw_bars:
            dt = _parse_bar_timestamp_ny(b.get("time"), is_daily=is_daily)
            if dt is not None:
                parsed.append((dt, b))
        parsed.sort(key=lambda x: x[0])
        bars_by_symbol[sym] = parsed

    if is_daily:
        for ny_date in trade_dates:
            sim_tod = time(10, 0, 0)
            if sim_tod < win_start or sim_tod >= win_cutoff:
                sim_tod = win_start
            sim_cutoff_ny = datetime.combine(datetime.strptime(ny_date, "%Y-%m-%d").date(), sim_tod, tzinfo=NY_TZ)
            sim_cutoff_utc = sim_cutoff_ny.astimezone(timezone.utc)

            for sym in universe:
                all_sym_bars = bars_by_symbol.get(sym, [])
                pre_bars = [(dt, b) for dt, b in all_sym_bars if dt.strftime("%Y-%m-%d") < ny_date]
                post_bars = [(dt, b) for dt, b in all_sym_bars if dt.strftime("%Y-%m-%d") >= ny_date]

                if not pre_bars:
                    _emit_skip(ny_date, sym, "L0", "NO_DATA_BEFORE_CUTOFF", sim_cutoff_ny.isoformat())
                    continue

                entry_dt_ny, entry_bar = pre_bars[-1]
                indicators = _compute_pre_cutoff_indicators(pre_bars, entry_bar, is_daily=True)
                price = indicators["price"]

                if price < eff_min_price:
                    _emit_skip(ny_date, sym, "L0/RULE4", f"Price ${price:.2f} < min ${eff_min_price:.2f}", sim_cutoff_ny.isoformat(), dedup_key="PRICE_LOW")
                    continue
                if price > eff_max_price:
                    _emit_skip(ny_date, sym, "L0", f"Price ${price:.2f} > max ${eff_max_price:.2f}", sim_cutoff_ny.isoformat(), dedup_key="PRICE_HIGH")
                    continue
                if eff_min_rvol > 0 and indicators["rvol"] < eff_min_rvol:
                    _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x < min {eff_min_rvol:.2f}x", sim_cutoff_ny.isoformat(), dedup_key="RVOL_LOW")
                    continue
                if eff_max_rvol is not None and eff_max_rvol > 0 and indicators["rvol"] > float(eff_max_rvol):
                    _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x > max {float(eff_max_rvol):.2f}x", sim_cutoff_ny.isoformat(), dedup_key="RVOL_HIGH")
                    continue

                news_items, dropped_future = _get_news(ny_date, sym, sim_cutoff_utc)
                action, confidence, rationale = _eval_decision(
                    sym, ny_date, sim_cutoff_ny.isoformat(), indicators, news_items
                )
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
                sl_price = round(entry_fill * (1.0 - config.sl_pct), 4)
                tp_price = round(entry_fill * (1.0 + config.tp_pct), 4)
                avail_equity = min(equity_state, float(eff_max_buying_power)) if eff_max_buying_power is not None and eff_max_buying_power > 0 else equity_state
                qty = _compute_rule1_qty(
                    entry_fill,
                    sl_price,
                    avail_equity,
                    risk_pct=float(screener_cfg.get("risk_per_trade_pct", 0.02)),
                    fallback_qty=config.default_quantity,
                )
                if qty <= 0:
                    _emit_skip(
                        ny_date,
                        sym,
                        "L4/RULE1",
                        f"Insufficient equity (${avail_equity:.2f}) for ${entry_fill:.2f}",
                        sim_cutoff_ny.isoformat(),
                        dedup_key="RULE1_CASH",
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
                for bar_dt, bar in post_bars:
                    bar_open = float(bar["open"])
                    bar_high = float(bar["high"])
                    bar_low = float(bar["low"])
                    mfe = max(mfe, bar_high - entry_fill)
                    mae = min(mae, bar_low - entry_fill)
                    if bar_low <= sl_price:
                        raw_exit, exit_dt_ny, exit_reason = min(bar_open, sl_price), bar_dt, "STOP_LOSS"
                        break
                    if bar_high >= tp_price:
                        raw_exit, exit_dt_ny, exit_reason = tp_price, bar_dt, "TAKE_PROFIT"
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
                equity_state = max(0.0, round(equity_state + net_pnl, 2))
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
    else:
        # Continuous intraday bar-by-bar loop mirroring live monitoring from start to cutoff.
        for ny_date in trade_dates:
            day_bars_by_sym: Dict[str, List[Tuple[datetime, Dict[str, Any]]]] = {}
            day_bar_map_by_sym: Dict[str, Dict[datetime, Dict[str, Any]]] = {}
            cursor_by_sym: Dict[str, int] = {}
            ts_set: set = set()
            for sym in universe:
                d_bars = [(dt, b) for dt, b in bars_by_symbol.get(sym, []) if dt.strftime("%Y-%m-%d") == ny_date]
                day_bars_by_sym[sym] = d_bars
                day_bar_map_by_sym[sym] = {dt: b for dt, b in d_bars}
                cursor_by_sym[sym] = 0
                for dt, _ in d_bars:
                    ts_set.add(dt)

            if not ts_set:
                fallback_iso = datetime.combine(datetime.strptime(ny_date, "%Y-%m-%d").date(), win_start, tzinfo=NY_TZ).isoformat()
                for sym in universe:
                    _emit_skip(ny_date, sym, "L0", "NO_DATA_BEFORE_CUTOFF", fallback_iso)
                continue

            last_scan_dt: Optional[datetime] = None
            for t in sorted(ts_set):
                t_iso = t.isoformat()
                t_utc = t.astimezone(timezone.utc)
                t_tod = t.timetz().replace(tzinfo=None)

                # Step A: Evaluate exits for open positions BEFORE scanning new entries on bar t.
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
                        exit_tuple: Optional[Tuple[float, str]] = None
                        if eff_mode_exit_enforcement and effective_mode == "DAY" and t_tod >= config.eod_cutoff:
                            exit_tuple = (bar_open, "EOD_CUTOFF")
                        else:
                            pos["mfe"] = max(float(pos["mfe"]), bar_high - float(pos["entry_fill"]))
                            pos["mae"] = min(float(pos["mae"]), bar_low - float(pos["entry_fill"]))
                            if bar_low <= float(pos["sl_price"]):
                                exit_tuple = (min(bar_open, float(pos["sl_price"])), "STOP_LOSS")
                            elif bar_high >= float(pos["tp_price"]):
                                exit_tuple = (float(pos["tp_price"]), "TAKE_PROFIT")
                        if exit_tuple is not None:
                            raw_exit, exit_reason = exit_tuple
                            trade, net_pnl = _close_sim_position(pos, raw_exit, t, exit_reason, config, effective_mode)
                            equity_state = max(0.0, round(equity_state + net_pnl, 2))
                            trades.append(trade)
                            last_exit_dt[sym] = t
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
                        else:
                            remaining_lots.append(pos)
                    if remaining_lots:
                        open_positions[sym] = remaining_lots
                    else:
                        del open_positions[sym]

                # Step B: Entry scan within Rule 6 window, throttled by live scan_interval_seconds.
                if t_tod < win_start or t_tod >= win_cutoff:
                    continue
                syms_at_t = [sym for sym in universe if day_bar_map_by_sym.get(sym, {}).get(t) is not None]
                if not syms_at_t:
                    continue
                # Always keep bar cursors and last_seen_bar up to date even on non-scan ticks.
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
                for sym in syms_at_t:
                    bar = day_bar_map_by_sym[sym][t]
                    pre_bars = day_bars_by_sym[sym][: cursor_by_sym[sym]]
                    if not pre_bars:
                        continue
                    existing_lots = open_positions.get(sym, [])
                    if existing_lots and (not eff_allow_scale_in or len(existing_lots) >= MAX_OPEN_LOTS_PER_SYMBOL):
                        continue
                    prev_exit = last_exit_dt.get(sym)
                    if prev_exit is not None and cooldown_minutes > 0:
                        elapsed_s = (t - prev_exit).total_seconds()
                        if elapsed_s < cooldown_minutes * 60:
                            continue

                    indicators = _compute_pre_cutoff_indicators(pre_bars, bar, is_daily=False)
                    price = indicators["price"]
                    if price < eff_min_price:
                        _emit_skip(ny_date, sym, "L0/RULE4", f"Price ${price:.2f} < min ${eff_min_price:.2f}", t_iso, dedup_key="PRICE_LOW")
                        continue
                    if price > eff_max_price:
                        _emit_skip(ny_date, sym, "L0", f"Price ${price:.2f} > max ${eff_max_price:.2f}", t_iso, dedup_key="PRICE_HIGH")
                        continue
                    if eff_min_rvol > 0 and indicators["rvol"] < eff_min_rvol:
                        _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x < min {eff_min_rvol:.2f}x", t_iso, dedup_key="RVOL_LOW")
                        continue
                    if eff_max_rvol is not None and eff_max_rvol > 0 and indicators["rvol"] > float(eff_max_rvol):
                        _emit_skip(ny_date, sym, "L0", f"RVOL {indicators['rvol']:.2f}x > max {float(eff_max_rvol):.2f}x", t_iso, dedup_key="RVOL_HIGH")
                        continue

                    news_items, dropped_future = _get_news(ny_date, sym, t_utc)
                    action, confidence, rationale = _eval_decision(sym, ny_date, t_iso, indicators, news_items)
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
                    sl_price = round(entry_fill * (1.0 - config.sl_pct), 4)
                    tp_price = round(entry_fill * (1.0 + config.tp_pct), 4)
                    free_cash = _free_cash()
                    qty = _compute_rule1_qty(
                        entry_fill,
                        sl_price,
                        free_cash,
                        risk_pct=float(screener_cfg.get("risk_per_trade_pct", 0.02)),
                        fallback_qty=config.default_quantity,
                    )
                    if qty <= 0:
                        _emit_skip(
                            ny_date,
                            sym,
                            "L4/RULE1",
                            f"Insufficient free cash (${free_cash:.2f}) for ${entry_fill:.2f}",
                            t_iso,
                            dedup_key="RULE1_CASH",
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

            # End-of-day close for DAY mode using each open symbol's last bar on ny_date.
            if eff_mode_exit_enforcement and effective_mode == "DAY":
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

    total_used_news = len(seen_used_news)
    total_dropped_future_news = sum(max_dropped_news_by_day_sym.values())
    summary, equity_curve = _compute_summary(trades, config.starting_equity)
    return {
        "meta": {
            "engine_mode": "full_system",
            "sim_mode": sim_mode,
            "cooldown_minutes": cooldown_minutes,
            "data_provider": data_provider,
            "decision_engine": decision_engine,
            "llm_backend": llm_backend if decision_engine == "llm" else None,
            "llm_call_cap": None,
            "include_news": bool(include_news),
            "effective_mode": effective_mode,
            "from_date": config.from_date,
            "to_date": config.to_date,
            "interval": config.interval,
            "symbols_scanned": universe,
            "l0_funnel": l0_funnel,
            "llm_calls_used": llm_calls_used,
            "mode_exit_enforcement_enabled": eff_mode_exit_enforcement,
            "allow_scale_in": eff_allow_scale_in,
            "max_buying_power": eff_max_buying_power,
            "scan_interval_seconds": scan_interval_seconds,
            "screener_config_used": screener_cfg_used,
        },
        "summary": summary,
        "cache": cache.stats(),
        "equity_curve": equity_curve,
        "trades": trades,
        "decision_log": decision_log,
        "news_audit": {
            "used_news_count": total_used_news,
            "dropped_future_news": total_dropped_future_news,
        },
    }
