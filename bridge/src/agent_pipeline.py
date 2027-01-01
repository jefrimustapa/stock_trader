"""
Agent Pipeline Orchestrator for US Stock Analyst & Trader (HOM-291)
Enforces multi-tier agent decision architecture:
- L0: Screener Watchlist (Dual-lane: Momentum & Setup)
- L1: Tariq (Technical) & Nawwar (Sentiment & Macro)
- L2: Haziq (Portfolio & Strategy Lead - Synthesis & Sizing)
- L3: Danial (Risk & Compliance Officer - Danial Risk Audit Gatekeeper)
- L4: Execution to Moomoo OpenD Paper Trading (MOOMOO_TRD_ENV=SIMULATE)
"""

import json
import logging
import math
import re
import sqlite3
import threading
import time as time_mod
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .config import BridgeConfig, resolve_position_limits
from .fee_model import MoomooFeeModel
from .trading_engine import (
    calculate_composite_score,
    calculate_fee_aware_breakeven_sl as _shared_calculate_fee_aware_breakeven_sl,
    evaluate_tp1_fee_eligibility as _shared_evaluate_tp1_fee_eligibility,
)
from .retrospective import (
    _resolve_order_fee,
    _resolve_order_qty,
    build_session_retrospective,
    compute_entry_slippage,
    compute_order_estimated_fee,
    validate_trade_date,
)
from .hard_rules import (
    HardRulesEngine,
    OrderRequest,
    HardRuleViolation,
    resolve_market_price as _resolve_market_price,
    resolve_effective_equity,
    resolve_rule6_window,
    build_unavailable_schedule,
)
from .moomoo_client import get_moomoo_client, _evaluate_security_tradability
from .paperclip_dispatcher import (
    ACTIVE_REMOTE_STATUSES,
    HAZIQ_AGENT_ID,
    DANIAL_AGENT_ID,
    NAWWAR_AGENT_ID,
    TARIQ_AGENT_ID,
    get_dispatcher,
    PaperclipDispatcher,
    format_agent_tag,
    format_log_context,
)

logger = logging.getLogger(__name__)
NY_TZ = ZoneInfo("America/New_York")

_L1_PENDING_STATUSES = ("PENDING_L1", "L1_TARIQ_RECEIVED", "L1_NAWWAR_RECEIVED")


def is_kline_fresh(
    candles: Optional[List[Dict[str, Any]]],
    interval: str = "day",
    now_ny: Optional[datetime] = None,
    max_trading_days: int = 2,
) -> Tuple[bool, str]:
    """
    Validates that the latest candlestick bar is fresh.
    Daily bars must be within `max_trading_days` (Mon-Fri) of NY date.
    Intraday bars (1m/5m/15m) also enforce RTH minute-age staleness and reject
    future timestamps/clock skew (allowing prior session close before 10:00 NY).
    """
    if not candles:
        return False, "EMPTY_CANDLES"

    last_bar = candles[-1]
    raw_ts = last_bar.get("time_key") or last_bar.get("time_str") or last_bar.get("time")
    bar_dt: Optional[datetime] = None
    if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
        if not math.isfinite(raw_ts):
            return False, f"INVALID_KLINE_TIMESTAMP:{raw_ts}"
        try:
            bar_dt = datetime.fromtimestamp(raw_ts, tz=NY_TZ)
        except (ValueError, OverflowError, OSError):
            return False, f"INVALID_KLINE_TIMESTAMP:{raw_ts}"
        raw_ts = bar_dt.strftime("%Y-%m-%d %H:%M:%S")
    if not raw_ts or not str(raw_ts).strip():
        return False, "MISSING_KLINE_TIMESTAMP"

    raw_ts_str = str(raw_ts).strip()
    if bar_dt is None and len(raw_ts_str) > 10:
        try:
            iso_s = raw_ts_str[:-1] + "+00:00" if raw_ts_str[-1:] in ("Z", "z") else raw_ts_str
            parsed_dt = datetime.fromisoformat(iso_s)
            bar_dt = parsed_dt.astimezone(NY_TZ) if parsed_dt.tzinfo is not None else parsed_dt.replace(tzinfo=NY_TZ)
        except ValueError:
            logger.warning("Malformed K-line timestamp %r", raw_ts)
            return False, f"INVALID_KLINE_TIMESTAMP:{raw_ts}"

    if bar_dt is not None:
        latest_date = bar_dt.date()
    else:
        date_part = raw_ts_str[:10]
        try:
            latest_date = datetime.strptime(date_part, "%Y-%m-%d").date()
        except ValueError:
            return False, f"INVALID_KLINE_TIMESTAMP:{raw_ts}"

    ref_dt = now_ny or datetime.now(NY_TZ)
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=NY_TZ)
    else:
        ref_dt = ref_dt.astimezone(NY_TZ)
    ref_date = ref_dt.date()
    norm_interval = str(interval or "day").strip().lower()
    is_intraday = norm_interval in ("1m", "5m", "15m")
    effective_max_days = 1 if is_intraday and max_trading_days > 1 else max_trading_days

    if latest_date > ref_date:
        return False, f"FUTURE_KLINE_TIMESTAMP (latest={raw_ts_str} > ref={ref_date.isoformat()})"

    if is_intraday and bar_dt is None:
        return False, f"MISSING_INTRADAY_TIME:{raw_ts_str}"

    in_regular_hours = ref_dt.weekday() < 5 and (9, 30) <= (ref_dt.hour, ref_dt.minute) <= (16, 0)
    past_open_grace = (ref_dt.hour, ref_dt.minute) >= (10, 0)
    if is_intraday and bar_dt is not None:
        max_age_min = {"1m": 15, "5m": 45, "15m": 120}[norm_interval]
        age_min = (ref_dt - bar_dt).total_seconds() / 60.0
        if age_min < -5.0:
            return False, f"FUTURE_KLINE_TIMESTAMP (intraday {norm_interval} latest={raw_ts_str}, {-age_min:.0f}m ahead)"
        if in_regular_hours:
            if (latest_date == ref_date or past_open_grace) and age_min > max_age_min:
                return False, (
                    f"STALE_KLINE (intraday {norm_interval} latest={raw_ts_str}, "
                    f"{age_min:.0f}m old > {max_age_min}m)"
                )
            if latest_date < ref_date and not past_open_grace and (bar_dt.hour, bar_dt.minute) < (15, 0):
                return False, f"STALE_KLINE (prior-session bar {raw_ts_str} is not near session close)"
        elif ref_dt.weekday() < 5 and (ref_dt.hour, ref_dt.minute) < (9, 30) and latest_date < ref_date:
            if (bar_dt.hour, bar_dt.minute) < (15, 0):
                return False, f"STALE_KLINE (pre-market prior-session bar {raw_ts_str} is not near session close)"
        elif ref_dt.weekday() < 5 and (ref_dt.hour, ref_dt.minute) > (16, 0):
            if latest_date < ref_date:
                return False, f"STALE_KLINE (intraday {norm_interval} latest={raw_ts_str} missing today's session)"
            if (bar_dt.hour, bar_dt.minute) < (15, 0):
                return False, f"STALE_KLINE (intraday {norm_interval} latest={raw_ts_str} frozen before close)"
        elif ref_dt.weekday() >= 5 and (bar_dt.hour, bar_dt.minute) < (15, 0):
            return False, f"STALE_KLINE (weekend bar {raw_ts_str} is not near session close)"

    if latest_date == ref_date:
        return True, f"FRESH (latest={latest_date.isoformat()}, 0 trading days behind)"

    trading_days_behind = 0
    cursor = latest_date + timedelta(days=1)
    while cursor <= ref_date:
        if cursor.weekday() < 5:
            trading_days_behind += 1
        cursor += timedelta(days=1)

    if trading_days_behind > effective_max_days:
        return False, (
            f"STALE_KLINE (latest={latest_date.isoformat()}, "
            f"{trading_days_behind} trading days behind {ref_date.isoformat()} > {effective_max_days})"
        )
    return True, f"FRESH (latest={latest_date.isoformat()}, {trading_days_behind} trading days behind)"


def _resolve_effective_mode(
    trading_mode: Optional[str] = None,
    candidate: Optional[Dict[str, Any]] = None,
) -> str:
    """Resolve effective trading mode with .strip().upper() and fail-closed DAY precedence."""
    db_mode = str(BridgeConfig.get_trading_mode() or "").strip().upper()
    if db_mode == "DAY":
        return "DAY"
    cand_mode = candidate.get("trading_mode") if isinstance(candidate, dict) else None
    for raw in (trading_mode, cand_mode, db_mode):
        cleaned = str(raw or "").strip().upper()
        if cleaned in ("DAY", "SWING"):
            return cleaned
    return "DAY"


_L2_READY_STATUSES = ("L1_PASSED", "L1_SELL_EVALUATED")
_NON_TERMINAL_CANDIDATE_STATUSES = (
    "PENDING_L1",
    "L1_TARIQ_RECEIVED",
    "L1_NAWWAR_RECEIVED",
    "L1_PASSED",
    "L1_SELL_EVALUATED",
    "L2_PASSED",
)
_DISPATCH_FAILURE_STATUSES = ("ERROR", "SKIPPED", "SKIPPED_RUNNING", "IN_PROGRESS_SKIPPED")


def normalize_sentiment(raw_score: float) -> float:
    """
    Normalizes Nawwar's raw sentiment score from [-100, +100] to [0, 100].
    Formula: S_sent_norm = (S_sent + 100) / 2
    """
    clamped = max(-100.0, min(100.0, float(raw_score)))
    return round((clamped + 100.0) / 2.0, 2)


def _is_blank_text(value: Any) -> bool:
    return not (isinstance(value, str) and value.strip())


def _parse_nonneg_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer() and value >= 0:
            return int(value)
        return None
    return None


def _parse_pos_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) and num > 0 else None
    return None


def _normalize_deliberation_aliases(
    agent_key: str,
    analysis: Any,
    flow_type: str = "BUY",
) -> Any:
    """Non-destructively map legacy alias keys to canonical UI fields on a shallow copy."""
    if not isinstance(analysis, dict):
        return analysis
    data = dict(analysis)
    key = str(agent_key or "").lower()
    flow = str(flow_type or "BUY").upper()

    if key in ("tariq", "nawwar", "danial"):
        if _is_blank_text(data.get("notes")) and not _is_blank_text(data.get("rationale")):
            data["notes"] = data["rationale"]
    elif key == "haziq":
        if _is_blank_text(data.get("thesis")):
            if not _is_blank_text(data.get("rationale")):
                data["thesis"] = data["rationale"]
            elif not _is_blank_text(data.get("reason")):
                data["thesis"] = data["reason"]
        held_action = str(data.get("held_action") or "").upper()
        if flow != "SELL" and held_action not in ("HOLD", "EXIT_REQUEST"):
            if data.get("allocated_shares") in (None, ""):
                qty_val = _parse_nonneg_int(data.get("quantity"))
                if qty_val is not None:
                    data["allocated_shares"] = qty_val
            if data.get("position_value") in (None, ""):
                shares_val = _parse_nonneg_int(data.get("allocated_shares"))
                entry_val = _parse_pos_float(data.get("entry_price"))
                if shares_val is not None and entry_val is not None:
                    data["position_value"] = round(shares_val * entry_val, 2)

    return data


def _classify_haziq_rejection_reason(
    analysis: Dict[str, Any],
    tariq_data: Dict[str, Any],
    nawwar_data: Dict[str, Any],
    mode: str,
    is_held: bool = False,
    allow_scale_in: bool = False,
) -> str:
    """Classify the exact rejection code when Haziq's entry gate fails."""
    rules = BridgeConfig.get_mode_scoring_rules(mode)
    sent_gate = float(rules["min_s_sent_norm"])

    def _to_float(val: Any) -> Optional[float]:
        if val is None or isinstance(val, bool):
            return None
        try:
            num = float(val)
            return num if math.isfinite(num) else None
        except (TypeError, ValueError):
            return None

    s_total = _to_float(analysis.get("s_total"))
    s_tech = _to_float(tariq_data.get("s_tech"))
    if s_tech is None:
        s_tech = _to_float(analysis.get("s_tech"))
    s_sent_norm = _to_float(nawwar_data.get("s_sent_norm"))
    if s_sent_norm is None:
        s_sent_norm = _to_float(analysis.get("s_sent_norm"))

    if s_total is not None and s_total < float(rules["min_s_total"]):
        return "REJECTED_HAZIQ_COMPOSITE_THRESHOLD"
    if s_tech is not None and s_tech < float(rules["min_s_tech"]):
        return "REJECTED_HAZIQ_TECHNICAL_THRESHOLD"
    if s_sent_norm is not None and s_sent_norm < sent_gate:
        return "REJECTED_HAZIQ_SENTIMENT_THRESHOLD"

    if not is_held or allow_scale_in:
        raw_shares = analysis.get("allocated_shares")
        if raw_shares is not None:
            if isinstance(raw_shares, bool):
                logger.warning("Ignoring boolean allocated_shares in Haziq rejection classifier: %r", raw_shares)
            else:
                try:
                    shares_num = float(raw_shares)
                    if not math.isfinite(shares_num) or not shares_num.is_integer():
                        logger.warning("Ignoring non-integer allocated_shares in Haziq rejection classifier: %r", raw_shares)
                    elif int(shares_num) <= 0:
                        return "REJECTED_HAZIQ_ZERO_SHARES"
                except (TypeError, ValueError):
                    logger.warning("Ignoring invalid allocated_shares in Haziq rejection classifier: %r", raw_shares)
        fee_drag_gate = analysis.get("fee_drag_gate")
        if isinstance(fee_drag_gate, dict) and fee_drag_gate.get("passed") is False:
            return "REJECTED_HAZIQ_FEE_DRAG"

    return "REJECTED_HAZIQ_COMPOSITE_THRESHOLD"


# calculate_composite_score is re-exported from .trading_engine (single source of truth).


def _compute_ema(values: List[float], period: int) -> Optional[float]:
    """Computes the latest Exponential Moving Average for a non-empty price series."""
    if not values or period <= 0:
        return None
    if len(values) < period:
        ema = sum(values) / len(values)
        return round(ema, 4)
    ema = sum(values[:period]) / period
    k = 2.0 / (period + 1)
    for price in values[period:]:
        ema = (price * k) + (ema * (1.0 - k))
    return round(ema, 4)


def compute_intraday_indicators(candles: Optional[List[Dict[str, Any]]]) -> Dict[str, Optional[float]]:
    """
    Computes intraday technical levels from candlestick bars:
    - vwap: Session VWAP for the latest trading date in `candles` (or all bars if untimestamped)
    - ema9 / ema20: Exponential Moving Averages over close prices
    - pdh / pdl: Previous Day High / Low from the most recent prior date in `candles`
    """
    empty = {"vwap": None, "ema9": None, "ema20": None, "pdh": None, "pdl": None, "session_high": None}
    if not candles:
        return empty

    def _parse_pos_float(val: Any) -> Optional[float]:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
        except (ValueError, TypeError):
            return None
        return f if (math.isfinite(f) and f > 0.0) else None

    closes: List[float] = []
    for c in candles:
        cv = _parse_pos_float(c.get("close"))
        if cv is not None:
            closes.append(cv)
    ema9 = _compute_ema(closes, 9) if closes else None
    ema20 = _compute_ema(closes, 20) if closes else None

    dated_bars: List[Tuple[str, Dict[str, Any]]] = []
    for c in candles:
        raw_ts = None
        for ts_key in ("time", "time_key", "time_str"):
            val = c.get(ts_key)
            if val is not None and not (isinstance(val, str) and not val.strip()):
                raw_ts = val
                break
        date_str = ""
        if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool) and math.isfinite(float(raw_ts)):
            ts_sec = float(raw_ts) / 1000.0 if float(raw_ts) > 1e12 else float(raw_ts)
            try:
                date_str = datetime.fromtimestamp(ts_sec, tz=NY_TZ).strftime("%Y-%m-%d")
            except (ValueError, OSError, OverflowError):
                date_str = ""
        elif raw_ts is not None:
            ts_s = str(raw_ts).strip()
            try:
                parsed_dt = datetime.fromisoformat(ts_s.replace("Z", "+00:00"))
                if parsed_dt.tzinfo is not None:
                    parsed_dt = parsed_dt.astimezone(NY_TZ)
                date_str = parsed_dt.strftime("%Y-%m-%d")
            except ValueError:
                cand_s = ts_s[:10]
                try:
                    date_str = datetime.strptime(cand_s, "%Y-%m-%d").strftime("%Y-%m-%d")
                except ValueError:
                    date_str = ""
        dated_bars.append((date_str, c))

    valid_dates = sorted({d for d, _ in dated_bars if len(d) == 10})
    if valid_dates:
        latest_date = valid_dates[-1]
        session_bars = [c for d, c in dated_bars if d == latest_date]
        prev_dates = [d for d in valid_dates if d < latest_date]
        if prev_dates:
            prev_date = prev_dates[-1]
            prev_bars = [c for d, c in dated_bars if d == prev_date]
            prev_highs = [v for v in (_parse_pos_float(c.get("high")) for c in prev_bars) if v is not None]
            prev_lows = [v for v in (_parse_pos_float(c.get("low")) for c in prev_bars) if v is not None]
            pdh = round(max(prev_highs), 4) if prev_highs else None
            pdl = round(min(prev_lows), 4) if prev_lows else None
        else:
            pdh = None
            pdl = None
    else:
        session_bars = candles
        pdh = None
        pdl = None

    cum_pv = 0.0
    cum_vol = 0.0
    for c in session_bars:
        raw_vol = c.get("volume", 0)
        raw_h = c.get("high")
        raw_l = c.get("low")
        raw_c = c.get("close")
        if any(isinstance(v, bool) or v is None for v in (raw_vol, raw_h, raw_l, raw_c)):
            continue
        try:
            vol = float(raw_vol)
            h_v = float(raw_h)
            l_v = float(raw_l)
            c_v = float(raw_c)
        except (ValueError, TypeError):
            continue
        if not (math.isfinite(vol) and math.isfinite(h_v) and math.isfinite(l_v) and math.isfinite(c_v)):
            continue
        if vol <= 0.0 or h_v <= 0.0 or l_v <= 0.0 or c_v <= 0.0:
            continue
        tp = (h_v + l_v + c_v) / 3.0
        cum_pv += tp * vol
        cum_vol += vol
    vwap = round(cum_pv / cum_vol, 4) if cum_vol > 0 else None
    if valid_dates:
        valid_highs: List[float] = []
        for c in session_bars:
            raw_h = c.get("high")
            if raw_h is None or isinstance(raw_h, bool):
                continue
            try:
                h_val = float(raw_h)
                if math.isfinite(h_val) and h_val > 0.0:
                    valid_highs.append(h_val)
            except (ValueError, TypeError):
                continue
        session_high = round(max(valid_highs), 4) if valid_highs else None
    else:
        session_high = None

    return {"vwap": vwap, "ema9": ema9, "ema20": ema20, "pdh": pdh, "pdl": pdl, "session_high": session_high}


def _extract_position_prices(pos: Optional[Dict[str, Any]]) -> tuple[float, float, float]:
    """Return (live_price, cost_price, nominal_price), preferring finite nominal_price > 0 over cost_price."""
    if not pos:
        return 0.0, 0.0, 0.0
    try:
        raw_cost = float(pos.get("cost_price", 0.0) or 0.0)
    except (TypeError, ValueError):
        raw_cost = 0.0
    try:
        raw_nom = float(pos.get("nominal_price", 0.0) or 0.0)
    except (TypeError, ValueError):
        raw_nom = 0.0
    cost_price = raw_cost if math.isfinite(raw_cost) and raw_cost > 0 else 0.0
    nominal_price = raw_nom if math.isfinite(raw_nom) and raw_nom > 0 else 0.0
    live_price = nominal_price if nominal_price > 0 else cost_price
    return live_price, cost_price, nominal_price


def _normalize_us_symbol(symbol: Optional[str]) -> str:
    s = str(symbol or "").strip().upper()
    if not s:
        return ""
    return s if "." in s else f"US.{s}"


def _assess_position_sellability(
    pos: Optional[Dict[str, Any]],
    exit_side: str = "SELL",
    client: Any = None,
) -> tuple[bool, Optional[str], Optional[int]]:
    """
    Determine whether an existing position can be analyzed/exited on `exit_side`.
    Returns (is_allowed, skip_reason, can_sell_qty).
    """
    if not pos:
        return False, "missing position metadata", None

    trad = _evaluate_security_tradability(
        sec_status=pos.get("sec_status"),
        stock_status=pos.get("stock_status"),
        suspension=pos.get("suspension"),
        delisting=pos.get("delisting"),
        stock_name=pos.get("stock_name"),
    )
    is_delisted = bool(pos.get("is_delisted")) or trad["is_delisted"]
    is_suspended = bool(pos.get("is_suspended")) or trad["is_suspended"]
    is_tradable = (pos.get("is_tradable") is not False) and trad["is_tradable"]

    has_explicit_tradability = any(
        k in pos for k in ("is_delisted", "is_tradable", "sec_status", "stock_status", "suspension", "delisting")
    )
    symbol = str(pos.get("code") or pos.get("symbol") or "").strip()
    if (
        not is_delisted
        and not is_suspended
        and is_tradable
        and not has_explicit_tradability
        and symbol
        and client is not None
        and hasattr(client, "get_security_tradability")
    ):
        try:
            if not hasattr(client, "is_connected") or client.is_connected():
                c_trad = client.get_security_tradability(symbol)
                if isinstance(c_trad, dict):
                    is_delisted = bool(c_trad.get("is_delisted"))
                    is_suspended = bool(c_trad.get("is_suspended"))
                    is_tradable = c_trad.get("is_tradable", True) is not False
        except Exception:
            pass

    raw_can_sell = pos.get("can_sell_qty")
    can_sell_qty: Optional[int] = int(raw_can_sell) if raw_can_sell is not None else None

    if is_delisted:
        return False, f"delisted security ({pos.get('sec_status') or pos.get('stock_name') or 'DELISTED'})", can_sell_qty
    if is_suspended or not is_tradable:
        return False, f"non-tradable/suspended security ({pos.get('sec_status') or 'SUSPENDED'})", can_sell_qty
    if exit_side == "SELL" and can_sell_qty is not None and can_sell_qty <= 0:
        return False, f"can_sell_qty={can_sell_qty} <= 0", can_sell_qty

    return True, None, can_sell_qty


class AgentPipeline:
    """
    Coordinates and persists deliberative AI workflow and Moomoo OpenD simulation execution.
    """

    TP1_MAX_FEE_DRAG_RATIO = 0.30
    TP1_MIN_NET_PROFIT_MARGIN_PER_SHARE = 0.05

    @classmethod
    def _evaluate_tp1_fee_eligibility(
        cls,
        entry_price: float,
        target_price: float,
        total_qty: int
    ) -> Dict[str, Any]:
        """Delegate to shared pure trading_engine.evaluate_tp1_fee_eligibility."""
        return _shared_evaluate_tp1_fee_eligibility(
            entry_price=entry_price,
            target_price=target_price,
            total_qty=total_qty,
            max_fee_drag_ratio=cls.TP1_MAX_FEE_DRAG_RATIO,
        )

    @staticmethod
    def _calculate_fee_aware_breakeven_sl(
        entry_price: float,
        quantity: int,
        is_short: bool = False
    ) -> float:
        """Delegate to shared pure trading_engine.calculate_fee_aware_breakeven_sl."""
        return _shared_calculate_fee_aware_breakeven_sl(
            entry_price=entry_price,
            quantity=quantity,
            is_short=is_short,
        )

    def __init__(
        self,
        db_path: Optional[Path] = None,
        moomoo_client: Optional[Any] = None,
        dispatcher: Optional[Any] = None
    ):
        self.db_path = db_path or BridgeConfig.AGENT_ACTIVITY_DB
        self.hard_rules_engine = HardRulesEngine(BridgeConfig.EQUITY_BASELINE_DB)
        self.moomoo_client = moomoo_client or get_moomoo_client()
        self.trading_mode = BridgeConfig.TRADING_MODE.upper()
        self.dispatcher = dispatcher if dispatcher is not None else get_dispatcher()
        self._earnings_cache: Dict[str, Any] = {}
        self._is_running: bool = False
        self._last_reconcile_at: Optional[datetime] = None
        self._last_active_cycle_pending: bool = False
        self._pipeline_lock = threading.Lock()
        self._telemetry_lock = threading.Lock()
        self._l2_wake_lock = threading.Lock()
        self._l3_wake_lock = threading.Lock()
        self._buy_submit_lock = threading.Lock()
        self._wake_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="paperclip-wake")
        self._dispatch_telemetry: Dict[str, Any] = {
            "loop_state": "starting",
            "interval_seconds": BridgeConfig.get_scan_interval_seconds(),
            "last_dispatch_at": None,
            "next_dispatch_at": None,
        }
        self._init_db()

    def update_dispatch_telemetry(
        self,
        loop_state: Optional[str] = None,
        interval_seconds: Optional[int] = None,
        last_dispatch_at: Optional[str] = None,
        next_dispatch_at: Optional[str] = None,
        clear_next_dispatch: bool = False,
    ) -> None:
        """Updates dispatch loop countdown telemetry in a thread-safe manner."""
        with self._telemetry_lock:
            if loop_state is not None:
                self._dispatch_telemetry["loop_state"] = loop_state
            if interval_seconds is not None:
                self._dispatch_telemetry["interval_seconds"] = int(interval_seconds)
            if last_dispatch_at is not None:
                self._dispatch_telemetry["last_dispatch_at"] = last_dispatch_at
            if clear_next_dispatch:
                self._dispatch_telemetry["next_dispatch_at"] = None
            elif next_dispatch_at is not None:
                self._dispatch_telemetry["next_dispatch_at"] = next_dispatch_at

    def get_dispatch_telemetry(self) -> Dict[str, Any]:
        """Returns current dispatch loop countdown telemetry."""
        with self._telemetry_lock:
            snap = dict(self._dispatch_telemetry)
        snap["interval_seconds"] = BridgeConfig.get_scan_interval_seconds()
        return snap

    def _get_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS simulation_cycles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_candidates INTEGER NOT NULL DEFAULT 0,
                    passed_l1 INTEGER NOT NULL DEFAULT 0,
                    passed_l2 INTEGER NOT NULL DEFAULT 0,
                    passed_l3 INTEGER NOT NULL DEFAULT 0,
                    orders_placed INTEGER NOT NULL DEFAULT 0,
                    trading_mode TEXT DEFAULT 'DAY',
                    watchlist_candidates INTEGER DEFAULT 0,
                    monitored_positions INTEGER DEFAULT 0,
                    is_buying_paused INTEGER DEFAULT 0,
                    dispatch_error TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_deliberations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    stage_reached TEXT NOT NULL,
                    final_decision TEXT NOT NULL,
                    tariq_analysis TEXT NOT NULL,
                    nawwar_analysis TEXT NOT NULL,
                    haziq_synthesis TEXT NOT NULL,
                    danial_audit TEXT NOT NULL,
                    order_id TEXT,
                    client_order_id TEXT,
                    FOREIGN KEY (cycle_id) REFERENCES simulation_cycles(cycle_id)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS paper_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT UNIQUE NOT NULL,
                    order_id TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    order_side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    market_price REAL,
                    stop_loss_price REAL NOT NULL,
                    take_profit_price REAL NOT NULL,
                    status TEXT NOT NULL,
                    opend_status TEXT NOT NULL,
                    message TEXT,
                    time_in_force TEXT DEFAULT 'DAY',
                    trading_mode TEXT DEFAULT 'DAY',
                    source TEXT DEFAULT 'AGENT_PIPELINE',
                    dealt_qty INTEGER DEFAULT 0,
                    dealt_avg_price REAL DEFAULT 0.0,
                    acc_id TEXT,
                    estimated_fee REAL,
                    actual_fee REAL,
                    max_buying_power_snapshot REAL,
                    entry_slippage REAL,
                    order_type TEXT,
                    borrowed_amount REAL,
                    position_episode_id TEXT,
                    created_at TEXT NOT NULL
                )
            """)
            # Migration check: paper_orders columns
            paper_cols = [r["name"] for r in conn.execute("PRAGMA table_info(paper_orders)").fetchall()]
            if "time_in_force" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN time_in_force TEXT DEFAULT 'DAY'")
            if "trading_mode" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN trading_mode TEXT DEFAULT 'DAY'")
            if "source" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN source TEXT DEFAULT 'AGENT_PIPELINE'")
            if "market_price" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN market_price REAL")
            if "dealt_qty" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN dealt_qty INTEGER DEFAULT 0")
            if "dealt_avg_price" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN dealt_avg_price REAL DEFAULT 0.0")
            if "acc_id" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN acc_id TEXT")
            if "estimated_fee" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN estimated_fee REAL")
            if "actual_fee" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN actual_fee REAL")
            if "max_buying_power_snapshot" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN max_buying_power_snapshot REAL")
            if "entry_slippage" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN entry_slippage REAL")
            if "order_type" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN order_type TEXT")
            if "borrowed_amount" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN borrowed_amount REAL")
            if "position_episode_id" not in paper_cols:
                conn.execute("ALTER TABLE paper_orders ADD COLUMN position_episode_id TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_paper_orders_sym_episode ON paper_orders(symbol, position_episode_id)"
            )

            conn.execute("""
                CREATE TABLE IF NOT EXISTS session_retrospectives (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT UNIQUE NOT NULL,
                    max_buying_power REAL NOT NULL DEFAULT 0.0,
                    orders_count INTEGER NOT NULL DEFAULT 0,
                    gross_pnl REAL NOT NULL DEFAULT 0.0,
                    est_fees REAL NOT NULL DEFAULT 0.0,
                    net_pnl REAL NOT NULL DEFAULT 0.0,
                    fee_drag_pct REAL NOT NULL DEFAULT 0.0,
                    summary_json TEXT NOT NULL,
                    summary_md TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_retro_trade_date ON session_retrospectives(trade_date)")

            # Cleanup synthetic POSITION_RECONCILED rows (HOM-648)
            conn.execute("""
                DELETE FROM paper_orders
                WHERE source = 'POSITION_RECONCILED'
                   OR cycle_id = 'RECONCILIATION'
                   OR client_order_id LIKE 'RECON-%'
            """)

            # Reconcile legacy phantom FILLED ORD-EXIT-* rows across all symbols (HOM-696)
            self._reconcile_phantom_exit_orders(conn)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS exit_sentinel_watermarks (
                    symbol TEXT PRIMARY KEY,
                    position_side TEXT NOT NULL,
                    high_water_mark REAL,
                    low_water_mark REAL,
                    phase TEXT NOT NULL DEFAULT 'PRE_TP1',
                    position_episode_id TEXT,
                    updated_at TEXT NOT NULL
                )
            """)
            wm_cols = [r["name"] for r in conn.execute("PRAGMA table_info(exit_sentinel_watermarks)").fetchall()]
            if "phase" not in wm_cols:
                conn.execute("ALTER TABLE exit_sentinel_watermarks ADD COLUMN phase TEXT NOT NULL DEFAULT 'PRE_TP1'")
            if "position_episode_id" not in wm_cols:
                conn.execute("ALTER TABLE exit_sentinel_watermarks ADD COLUMN position_episode_id TEXT")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS position_excursion_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    position_side TEXT NOT NULL,
                    trading_mode TEXT,
                    phase TEXT NOT NULL,
                    high_water_mark REAL,
                    low_water_mark REAL,
                    entry_price REAL,
                    sl_price REAL,
                    tp1_price REAL,
                    exit_price REAL,
                    exit_reason TEXT NOT NULL,
                    watermark_updated_at TEXT,
                    archived_at TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_excursion_symbol_archived "
                "ON position_excursion_history(symbol, archived_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_excursion_archived_at "
                "ON position_excursion_history(archived_at)"
            )

            # Indexes for efficient retention pruning and dashboard queries
            conn.execute("CREATE INDEX IF NOT EXISTS idx_delib_timestamp ON agent_deliberations(timestamp)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_delib_cycle_id ON agent_deliberations(cycle_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_delib_order_id ON agent_deliberations(order_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cycles_created_at ON simulation_cycles(created_at)")

            # Migration check: simulation_cycles columns
            sim_cols = [r["name"] for r in conn.execute("PRAGMA table_info(simulation_cycles)").fetchall()]
            if "trading_mode" not in sim_cols:
                conn.execute("ALTER TABLE simulation_cycles ADD COLUMN trading_mode TEXT DEFAULT 'DAY'")
            if "watchlist_candidates" not in sim_cols:
                conn.execute("ALTER TABLE simulation_cycles ADD COLUMN watchlist_candidates INTEGER DEFAULT 0")
            if "monitored_positions" not in sim_cols:
                conn.execute("ALTER TABLE simulation_cycles ADD COLUMN monitored_positions INTEGER DEFAULT 0")
            if "is_buying_paused" not in sim_cols:
                conn.execute("ALTER TABLE simulation_cycles ADD COLUMN is_buying_paused INTEGER DEFAULT 0")
            if "dispatch_error" not in sim_cols:
                conn.execute("ALTER TABLE simulation_cycles ADD COLUMN dispatch_error TEXT")

            conn.execute("""
                CREATE TABLE IF NOT EXISTS pipeline_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    flow_type TEXT NOT NULL,
                    candidate_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING_L1',
                    created_at TEXT NOT NULL,
                    UNIQUE(cycle_id, symbol)
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    migration_key TEXT PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS watchlist_dispatch_history (
                    symbol TEXT PRIMARY KEY,
                    last_dispatched_at TEXT NOT NULL,
                    last_price REAL,
                    last_rvol REAL,
                    trading_date TEXT NOT NULL
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS symbol_sector_cache (
                    symbol TEXT PRIMARY KEY,
                    industry TEXT,
                    theme TEXT,
                    company_name TEXT,
                    updated_at TEXT NOT NULL
                )
            """)

            # One-time backfill (HOM-732): tag all pre-deployment historical records as SWING
            # so legacy swing trades do not pollute future DAY mode analytics.
            mig_key = "hom732_backfill_legacy_swing_v1"
            already_applied = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE migration_key = ?",
                (mig_key,)
            ).fetchone()
            if not already_applied:
                conn.execute("UPDATE paper_orders SET trading_mode = 'SWING'")
                conn.execute("UPDATE simulation_cycles SET trading_mode = 'SWING'")
                conn.execute(
                    "INSERT INTO schema_migrations (migration_key, applied_at) VALUES (?, ?)",
                    (mig_key, datetime.now(timezone.utc).isoformat())
                )

            conn.commit()

    def _get_us_trading_date_str(self, now_utc: datetime) -> str:
        """Return US/Eastern trading date string (YYYY-MM-DD) for daily cooldown resets."""
        try:
            from zoneinfo import ZoneInfo
            return now_utc.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
        except Exception:
            return now_utc.strftime("%Y-%m-%d")

    @staticmethod
    def _to_optional_float(value: Any) -> Optional[float]:
        """Convert numeric value to float when positive/valid, else None."""
        try:
            if value is None:
                return None
            num = float(value)
            return num if num > 0 else None
        except (TypeError, ValueError):
            return None

    def _should_redispatch_candidate(
        self,
        cand: Dict[str, Any],
        hist_row: Optional[sqlite3.Row],
        now_utc: datetime,
        trading_date: str,
        cooldown_minutes: int,
        price_delta_pct: float,
        rvol_delta_pct: float,
    ) -> bool:
        """Decide whether a watchlist BUY candidate should be dispatched to L1."""
        if hist_row is None or hist_row["trading_date"] != trading_date:
            return True

        try:
            last_dt = datetime.fromisoformat(str(hist_row["last_dispatched_at"]))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
        except Exception:
            return True

        if (now_utc - last_dt).total_seconds() >= cooldown_minutes * 60:
            return True

        cur_price = self._to_optional_float(cand.get("price"))
        prev_price = self._to_optional_float(hist_row["last_price"])
        if cur_price is not None and prev_price is not None:
            if abs(cur_price - prev_price) / prev_price * 100.0 >= price_delta_pct:
                return True

        cur_rvol = self._to_optional_float(cand.get("rvol"))
        prev_rvol = self._to_optional_float(hist_row["last_rvol"])
        if cur_rvol is not None and prev_rvol is not None:
            if (cur_rvol - prev_rvol) / prev_rvol * 100.0 >= rvol_delta_pct:
                return True

        return False

    def _filter_watchlist_changes(
        self,
        raw_watchlist: List[Dict[str, Any]],
        now_utc: datetime,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Filter watchlist BUY candidates to new, expired-cooldown, or changed-delta symbols."""
        cooldown_minutes = int(getattr(BridgeConfig, "WATCHLIST_COOLDOWN_MINUTES", 30))
        if cooldown_minutes <= 0 or not raw_watchlist:
            return list(raw_watchlist), 0

        price_delta_pct = float(getattr(BridgeConfig, "WATCHLIST_PRICE_DELTA_PCT", 1.5))
        rvol_delta_pct = float(getattr(BridgeConfig, "WATCHLIST_RVOL_DELTA_PCT", 25.0))
        trading_date = self._get_us_trading_date_str(now_utc)

        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT symbol, last_dispatched_at, last_price, last_rvol, trading_date "
                "FROM watchlist_dispatch_history"
            ).fetchall()
        history_by_sym = {str(r["symbol"]).strip(): r for r in rows}

        kept: List[Dict[str, Any]] = []
        skipped = 0
        for cand in raw_watchlist:
            sym = str(cand.get("symbol", "")).strip()
            if not sym:
                continue
            if self._should_redispatch_candidate(
                cand,
                history_by_sym.get(sym),
                now_utc,
                trading_date,
                cooldown_minutes,
                price_delta_pct,
                rvol_delta_pct,
            ):
                kept.append(cand)
            else:
                skipped += 1

        return kept, skipped

    def _record_watchlist_dispatch(
        self,
        buy_candidates: List[Dict[str, Any]],
        now_utc: datetime,
    ) -> None:
        """Persist dispatched BUY candidates so subsequent cycles skip unchanged symbols."""
        if not buy_candidates:
            return
        trading_date = self._get_us_trading_date_str(now_utc)
        now_iso = now_utc.isoformat()
        with self._get_connection() as conn:
            for cand in buy_candidates:
                sym = str(cand.get("symbol", "")).strip()
                if not sym:
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO watchlist_dispatch_history (
                        symbol, last_dispatched_at, last_price, last_rvol, trading_date
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        sym,
                        now_iso,
                        self._to_optional_float(cand.get("price")),
                        self._to_optional_float(cand.get("rvol")),
                        trading_date,
                    ),
                )
            conn.commit()

    def load_watchlist_candidates(self, max_candidates: Optional[int] = None) -> List[Dict[str, Any]]:
        """Loads candidates from shared watchlist.json, falling back to clean defaults if empty."""
        if BridgeConfig.WATCHLIST_PATH.exists():
            try:
                with open(BridgeConfig.WATCHLIST_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    watchlist = data.get("watchlist", [])
                    if watchlist:
                        if max_candidates is not None and max_candidates > 0:
                            return watchlist[:max_candidates]
                        return watchlist
            except Exception as e:
                logger.warning("Could not read watchlist.json: %s", e)
        return []

    def get_max_buying_power_limit(self) -> float:
        """Reads max_buying_power limit from screener_config.sqlite, defaulting to 100,000.0 (HOM-302)."""
        config_db = BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            conn = None
            try:
                conn = sqlite3.connect(str(config_db), timeout=3.0)
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT max_buying_power FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                if row and "max_buying_power" in row.keys() and row["max_buying_power"] is not None:
                    val = float(row["max_buying_power"])
                    if math.isfinite(val) and val >= 50.0:
                        return val
            except Exception as e:
                logger.warning("Could not read max_buying_power from %s: %s", config_db, e)
            finally:
                if conn is not None:
                    conn.close()
        return 100000.0

    def calculate_dynamic_buying_limit(
        self,
        active_positions: Optional[List[Dict[str, Any]]] = None,
        max_buying_power: Optional[float] = None,
    ) -> Dict[str, float]:
        """
        Computes portfolio-aware dynamic buying ceiling:
        New Stock Buying Limit = max(0.0, Dashboard Ceiling - Current Portfolio Value).
        """
        dashboard_ceiling = float(max_buying_power) if max_buying_power is not None else self.get_max_buying_power_limit()
        current_portfolio_value = 0.0
        for pos in active_positions or []:
            qty = abs(float(pos.get("qty") or pos.get("held_qty") or 0.0))
            if qty <= 0:
                continue
            raw_mkt = pos.get("market_price")
            price = (
                float(raw_mkt)
                if raw_mkt is not None and float(raw_mkt) > 0
                else float(pos.get("cost_price") or pos.get("entry_price") or 0.0)
            )
            if price > 0:
                current_portfolio_value += qty * price
        current_portfolio_value = round(current_portfolio_value, 2)
        new_stock_buying_limit = round(max(0.0, dashboard_ceiling - current_portfolio_value), 2)
        return {
            "dashboard_ceiling": round(dashboard_ceiling, 2),
            "current_portfolio_value": current_portfolio_value,
            "new_stock_buying_limit": new_stock_buying_limit,
        }

    def get_pause_buying_status(self) -> bool:
        """
        Reads pause_buying boolean from screener_config.sqlite.
        When True, new stock purchases are paused (agents only analyze and maintain existing positions).
        """
        config_db = BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                conn = sqlite3.connect(str(config_db), timeout=3.0)
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT pause_buying FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                if row and "pause_buying" in row.keys() and row["pause_buying"] is not None:
                    val = int(row["pause_buying"])
                    conn.close()
                    return val == 1
                conn.close()
            except Exception as e:
                logger.warning("Could not read pause_buying from %s: %s", config_db, e)
        return False

    def get_trading_enabled_status(self) -> bool:
        """
        Reads trading_enabled boolean from screener_config.sqlite.
        When False, all L0-L4 buy, sell, and trading activities are halted.
        """
        return BridgeConfig.get_trading_enabled()

    def get_allow_scale_in_status(self) -> bool:
        """Reads allow_scale_in boolean from screener_config.sqlite."""
        return BridgeConfig.get_allow_scale_in()

    @staticmethod
    def _is_tradable_position(pos: Dict[str, Any]) -> bool:
        """Returns False if a broker position is flagged delisted or explicitly non-tradable."""
        if not isinstance(pos, dict):
            return False
        if bool(pos.get("is_delisted")):
            return False
        if pos.get("is_tradable") is False:
            return False
        return True

    def _collect_storage_stats(self) -> Dict[str, Any]:
        """Collects agent_activity.sqlite (+ WAL/SHM) and backup file sizes under SHARED_DATA_DIR."""
        shared_dir = BridgeConfig.SHARED_DATA_DIR
        db_path = Path(self.db_path)

        def _file_size(p: Path) -> int:
            try:
                return int(p.stat().st_size) if p.exists() and p.is_file() else 0
            except OSError:
                return 0

        db_bytes = _file_size(db_path)
        wal_bytes = _file_size(Path(f"{db_path}-wal"))
        shm_bytes = _file_size(Path(f"{db_path}-shm"))

        backup_files: List[Dict[str, Any]] = []
        backup_total_bytes = 0
        if shared_dir.exists():
            try:
                for entry in sorted(shared_dir.iterdir()):
                    if not entry.is_file():
                        continue
                    name_lower = entry.name.lower()
                    is_backup = (
                        ".bak" in name_lower
                        or ".backup" in name_lower
                        or name_lower.endswith(".bak")
                        or name_lower.endswith(".backup")
                    )
                    if not is_backup:
                        continue
                    st = entry.stat()
                    size = int(st.st_size)
                    backup_total_bytes += size
                    backup_files.append({
                        "name": entry.name,
                        "size_bytes": size,
                        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    })
            except OSError as e:
                logger.warning("[Retention] Failed to scan backup files in %s: %s", shared_dir, e)

        return {
            "db_path": str(db_path),
            "db_size_bytes": db_bytes,
            "wal_size_bytes": wal_bytes,
            "shm_size_bytes": shm_bytes,
            "total_db_bytes": db_bytes + wal_bytes + shm_bytes,
            "backup_count": len(backup_files),
            "backup_total_bytes": backup_total_bytes,
            "backup_files": backup_files,
        }

    def get_retention_status(self) -> Dict[str, Any]:
        """Returns current retention policy, row counts, and DB/backup storage sizes."""
        policy = BridgeConfig.get_retention_policy()
        storage = self._collect_storage_stats()
        counts = {
            "deliberations_total": 0,
            "deliberations_with_order": 0,
            "cycles_total": 0,
            "paper_orders_total": 0,
            "watermarks_total": 0,
        }
        try:
            with self._get_connection() as conn:
                counts["deliberations_total"] = int(conn.execute("SELECT COUNT(*) FROM agent_deliberations").fetchone()[0])
                counts["deliberations_with_order"] = int(
                    conn.execute("SELECT COUNT(*) FROM agent_deliberations WHERE order_id IS NOT NULL AND TRIM(order_id) != ''").fetchone()[0]
                )
                counts["cycles_total"] = int(conn.execute("SELECT COUNT(*) FROM simulation_cycles").fetchone()[0])
                counts["paper_orders_total"] = int(conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0])
                counts["watermarks_total"] = int(conn.execute("SELECT COUNT(*) FROM exit_sentinel_watermarks").fetchone()[0])
        except Exception as e:
            logger.warning("[Retention] Failed to read row counts: %s", e)

        return {
            "policy": policy,
            "storage": storage,
            "counts": counts,
        }

    def _resolve_retention_params(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        policy = BridgeConfig.get_retention_policy()
        if overrides:
            if "deliberations_retention_days" in overrides and overrides["deliberations_retention_days"] is not None:
                val = int(overrides["deliberations_retention_days"])
                if val < 1 or val > 365:
                    raise ValueError("deliberations_retention_days must be between 1 and 365")
                policy["deliberations_retention_days"] = val
            if "cycles_retention_days" in overrides and overrides["cycles_retention_days"] is not None:
                val = int(overrides["cycles_retention_days"])
                if val < 1 or val > 365:
                    raise ValueError("cycles_retention_days must be between 1 and 365")
                policy["cycles_retention_days"] = val
            if "keep_order_linked_deliberations" in overrides and overrides["keep_order_linked_deliberations"] is not None:
                policy["keep_order_linked_deliberations"] = bool(overrides["keep_order_linked_deliberations"])
            if "prune_backup_files" in overrides and overrides["prune_backup_files"] is not None:
                policy["prune_backup_files"] = bool(overrides["prune_backup_files"])
        return policy

    def _has_active_cycle(self) -> bool:
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT 1 FROM simulation_cycles WHERE status IN ('RUNNING', 'PENDING', 'IN_PROGRESS') LIMIT 1"
                ).fetchone()
                return row is not None
        except Exception as e:
            logger.warning("[Retention] Failed to check active cycle; fail-safe skipping VACUUM: %s", e)
            return True

    def preview_retention_cleanup(
        self,
        overrides: Optional[Dict[str, Any]] = None,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Dry-run preview of rows and backup files eligible for retention cleanup."""
        policy = self._resolve_retention_params(overrides)
        now = now_utc or datetime.now(timezone.utc)
        delib_cutoff = (now - timedelta(days=int(policy["deliberations_retention_days"]))).isoformat()
        cycles_cutoff = (now - timedelta(days=int(policy["cycles_retention_days"]))).isoformat()
        keep_orders = bool(policy["keep_order_linked_deliberations"])
        prune_backups = bool(policy["prune_backup_files"])

        with self._get_connection() as conn:
            if keep_orders:
                delib_count = int(conn.execute(
                    """
                    SELECT COUNT(*) FROM agent_deliberations
                    WHERE timestamp < ? AND (order_id IS NULL OR TRIM(order_id) = '')
                    """,
                    (delib_cutoff,),
                ).fetchone()[0])
                preserved_orders = int(conn.execute(
                    """
                    SELECT COUNT(*) FROM agent_deliberations
                    WHERE timestamp < ? AND (order_id IS NOT NULL AND TRIM(order_id) != '')
                    """,
                    (delib_cutoff,),
                ).fetchone()[0])
                cycle_count = int(conn.execute(
                    """
                    SELECT COUNT(*) FROM simulation_cycles c
                    WHERE c.created_at < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM agent_deliberations d
                          WHERE d.cycle_id = c.cycle_id
                            AND (d.timestamp >= ? OR (d.order_id IS NOT NULL AND TRIM(d.order_id) != ''))
                      )
                    """,
                    (cycles_cutoff, delib_cutoff),
                ).fetchone()[0])
            else:
                delib_count = int(conn.execute(
                    "SELECT COUNT(*) FROM agent_deliberations WHERE timestamp < ?",
                    (delib_cutoff,),
                ).fetchone()[0])
                preserved_orders = 0
                cycle_count = int(conn.execute(
                    """
                    SELECT COUNT(*) FROM simulation_cycles c
                    WHERE c.created_at < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM agent_deliberations d
                          WHERE d.cycle_id = c.cycle_id AND d.timestamp >= ?
                      )
                    """,
                    (cycles_cutoff, delib_cutoff),
                ).fetchone()[0])

        eligible_backups: List[Dict[str, Any]] = []
        backup_cutoff_ts = (now - timedelta(days=int(policy["cycles_retention_days"]))).timestamp()
        storage = self._collect_storage_stats()
        if prune_backups:
            for bf in storage["backup_files"]:
                bf_path = BridgeConfig.SHARED_DATA_DIR / bf["name"]
                try:
                    if bf_path.exists() and bf_path.stat().st_mtime < backup_cutoff_ts:
                        eligible_backups.append(bf)
                except OSError:
                    continue

        return {
            "dry_run": True,
            "policy": policy,
            "cutoffs": {
                "deliberations_before": delib_cutoff,
                "cycles_before": cycles_cutoff,
            },
            "would_delete": {
                "deliberations": delib_count,
                "cycles": cycle_count,
                "backup_files": len(eligible_backups),
                "backup_bytes": sum(b["size_bytes"] for b in eligible_backups),
                "backup_names": [b["name"] for b in eligible_backups],
            },
            "preserved_order_linked_deliberations": preserved_orders,
            "storage": storage,
        }

    def run_retention_cleanup(
        self,
        overrides: Optional[Dict[str, Any]] = None,
        run_vacuum: bool = True,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Executes retention cleanup safely:
        1. Deletes expired agent_deliberations (preserving order_id rows if configured).
        2. Deletes expired simulation_cycles with zero remaining deliberations.
        3. Deletes expired backup files only when prune_backup_files is enabled.
        4. Runs controlled VACUUM (autocommit, busy_timeout=5000) only when rows deleted and no active cycle.
        """
        policy = self._resolve_retention_params(overrides)
        now = now_utc or datetime.now(timezone.utc)
        delib_cutoff = (now - timedelta(days=int(policy["deliberations_retention_days"]))).isoformat()
        cycles_cutoff = (now - timedelta(days=int(policy["cycles_retention_days"]))).isoformat()
        keep_orders = bool(policy["keep_order_linked_deliberations"])
        prune_backups = bool(policy["prune_backup_files"])
        storage_before = self._collect_storage_stats()

        deleted_delib = 0
        deleted_cycles = 0
        deleted_backups: List[str] = []
        deleted_backup_bytes = 0

        with self._get_connection() as conn:
            if keep_orders:
                cur = conn.execute(
                    """
                    DELETE FROM agent_deliberations
                    WHERE timestamp < ? AND (order_id IS NULL OR TRIM(order_id) = '')
                    """,
                    (delib_cutoff,),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM agent_deliberations WHERE timestamp < ?",
                    (delib_cutoff,),
                )
            deleted_delib = int(cur.rowcount or 0)

            cur_cyc = conn.execute(
                """
                DELETE FROM simulation_cycles
                WHERE created_at < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM agent_deliberations d WHERE d.cycle_id = simulation_cycles.cycle_id
                  )
                """,
                (cycles_cutoff,),
            )
            deleted_cycles = int(cur_cyc.rowcount or 0)
            conn.commit()

        if prune_backups:
            backup_cutoff_ts = (now - timedelta(days=int(policy["cycles_retention_days"]))).timestamp()
            for bf in storage_before["backup_files"]:
                bf_path = BridgeConfig.SHARED_DATA_DIR / bf["name"]
                try:
                    if bf_path.exists() and bf_path.stat().st_mtime < backup_cutoff_ts:
                        sz = int(bf_path.stat().st_size)
                        bf_path.unlink()
                        deleted_backups.append(bf["name"])
                        deleted_backup_bytes += sz
                except OSError as e:
                    logger.warning("[Retention] Failed to delete backup %s: %s", bf_path, e)

        vacuum_status = "skipped_disabled"
        if run_vacuum:
            if deleted_delib == 0 and deleted_cycles == 0:
                vacuum_status = "skipped_no_deletions"
            elif self._has_active_cycle():
                vacuum_status = "skipped_active_cycle"
            else:
                v_conn = None
                try:
                    v_conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
                    v_conn.execute("PRAGMA busy_timeout = 5000")
                    v_conn.execute("VACUUM")
                    vacuum_status = "completed"
                except sqlite3.OperationalError as e:
                    logger.warning("[Retention] VACUUM skipped due to SQLite lock/error: %s", e)
                    vacuum_status = "skipped_busy"
                finally:
                    if v_conn is not None:
                        v_conn.close()

        storage_after = self._collect_storage_stats()
        return {
            "dry_run": False,
            "policy": policy,
            "deleted": {
                "deliberations": deleted_delib,
                "cycles": deleted_cycles,
                "backup_files": len(deleted_backups),
                "backup_bytes": deleted_backup_bytes,
                "backup_names": deleted_backups,
            },
            "vacuum_status": vacuum_status,
            "storage_before": storage_before,
            "storage_after": storage_after,
            "reclaimed_db_bytes": max(0, storage_before["total_db_bytes"] - storage_after["total_db_bytes"]),
        }

    # =========================================================================
    # L1: Tariq (Technical Analyst)
    # =========================================================================
    def get_us_session_schedule(self, now_ny: Optional[datetime] = None) -> Dict[str, Any]:
        """Resolve US regular session and DAY EOD cutoff from Moomoo OpenD with clock fallback."""
        dt_ny = now_ny or datetime.now(NY_TZ)
        if dt_ny.tzinfo is None:
            dt_ny = dt_ny.replace(tzinfo=NY_TZ)
        else:
            dt_ny = dt_ny.astimezone(NY_TZ)

        client = self.moomoo_client or get_moomoo_client()
        if client is not None and hasattr(client, "get_us_trading_day_info"):
            try:
                info = client.get_us_trading_day_info(target_date=dt_ny.date())
                if isinstance(info, dict) and info.get("source") != "unavailable" and info.get("is_trading_day") is not None:
                    is_td = bool(info.get("is_trading_day"))
                    if not is_td:
                        return {
                            "date": info.get("date") or dt_ny.date().isoformat(),
                            "is_trading_day": False,
                            "trade_date_type": str(info.get("trade_date_type") or "CLOSED"),
                            "is_early_close": False,
                            "regular_open": None,
                            "regular_close": None,
                            "day_eod_cutoff": None,
                            "source": str(info.get("source") or "moomoo_opend"),
                        }
                    open_str = info.get("regular_open")
                    close_str = info.get("regular_close")
                    eod_str = info.get("day_eod_cutoff")
                    if open_str and close_str and eod_str:
                        open_t = time.fromisoformat(str(open_str))
                        close_t = time.fromisoformat(str(close_str))
                        eod_t = time.fromisoformat(str(eod_str))
                        if open_t < eod_t < close_t:
                            return {
                                "date": info.get("date") or dt_ny.date().isoformat(),
                                "is_trading_day": True,
                                "trade_date_type": str(info.get("trade_date_type") or "WHOLE"),
                                "is_early_close": bool(info.get("is_early_close", False)),
                                "regular_open": open_t,
                                "regular_close": close_t,
                                "day_eod_cutoff": eod_t,
                                "source": str(info.get("source") or "moomoo_opend"),
                            }
                        logger.warning("Invalid OpenD trading day bounds ordering for %s: %s", dt_ny.date().isoformat(), info)
                    else:
                        logger.warning("Incomplete OpenD trading day bounds for %s: %s", dt_ny.date().isoformat(), info)
            except Exception as e:
                logger.warning("get_us_trading_day_info check failed for %s: %s", dt_ny.date().isoformat(), e)

        is_weekday = dt_ny.weekday() < 5
        return {
            "date": dt_ny.date().isoformat(),
            "is_trading_day": is_weekday,
            "trade_date_type": "FALLBACK" if is_weekday else "WEEKEND",
            "is_early_close": False,
            "regular_open": time(9, 30, 0) if is_weekday else None,
            "regular_close": self.MARKET_CLOSE_TIME if is_weekday else None,
            "day_eod_cutoff": self.DAY_EOD_CUTOFF if is_weekday else None,
            "source": "fallback",
        }

    def is_us_regular_trading_hours(
        self,
        now_ny: Optional[datetime] = None,
        check_broker_status: bool = True,
    ) -> Tuple[bool, str]:
        """Returns (is_open, reason) for US regular trading hours using OpenD state and calendar."""
        dt_ny = now_ny or datetime.now(NY_TZ)
        if dt_ny.tzinfo is None:
            dt_ny = dt_ny.replace(tzinfo=NY_TZ)
        else:
            dt_ny = dt_ny.astimezone(NY_TZ)

        if not check_broker_status:
            if dt_ny.weekday() >= 5:
                return False, f"Weekend in NY ({dt_ny.strftime('%Y-%m-%d %H:%M:%S')} ET)"
            if not (time(9, 30, 0) <= dt_ny.time() < self.MARKET_CLOSE_TIME):
                return False, f"Outside NY trading hours ({dt_ny.strftime('%H:%M:%S')} ET)"
            return True, "OPEN"

        broker_client = self.moomoo_client or get_moomoo_client()
        if broker_client is not None and hasattr(broker_client, "get_us_market_status"):
            try:
                mkt_status = broker_client.get_us_market_status()
                if isinstance(mkt_status, dict) and "is_open" in mkt_status:
                    mkt_source = str(mkt_status.get("source") or "").strip().lower()
                    mkt_cat = str(mkt_status.get("category") or "").strip().lower()
                    if mkt_source == "unavailable":
                        logger.debug("OpenD market status unavailable; falling through to session schedule.")
                    elif not mkt_status["is_open"]:
                        return False, f"Market state {mkt_status.get('raw_state', 'CLOSED')} (is_open=False)"
                    elif mkt_cat in ("extended", "waiting", "closed"):
                        return False, f"Market state {mkt_status.get('raw_state', 'CLOSED')} (category={mkt_cat})"
            except Exception as e:
                logger.debug("get_us_market_status check failed: %s", e)

        schedule = self.get_us_session_schedule(now_ny=dt_ny)
        if not schedule["is_trading_day"]:
            t_type = schedule.get("trade_date_type", "CLOSED")
            if t_type == "WEEKEND" or dt_ny.weekday() >= 5:
                return False, f"Weekend in NY ({dt_ny.strftime('%Y-%m-%d %H:%M:%S')} ET)"
            return False, f"Market holiday/closed ({t_type}) on {schedule['date']}"

        open_t = schedule["regular_open"] or time(9, 30, 0)
        close_t = schedule["regular_close"] or self.MARKET_CLOSE_TIME
        cur_t = dt_ny.time()
        if not (open_t <= cur_t < close_t):
            return False, (
                f"Outside NY trading hours ({dt_ny.strftime('%H:%M:%S')} ET; "
                f"session {open_t.strftime('%H:%M')}-{close_t.strftime('%H:%M')} ET)"
            )

        return True, "OPEN"

    def evaluate_tariq_technical(
        self,
        candidate: Dict[str, Any],
        trading_mode: Optional[str] = None,
        now_ny: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Tariq analyzes Wyckoff accumulation/markup, Elliott wave structure,
        and SMC (Smart Money Concepts) Fair Value Gap (FVG) confluence using
        real candlestick K-line data from Moomoo OpenAPI (get_cur_kline_with_sub)
        or candidate fallback metrics.
        Supports DAY (5M/15M) and SWING (4H/Daily + 1H adaptive trigger).
        Returns technical analysis dict with S_tech in [0, 100].
        """
        mode = _resolve_effective_mode(trading_mode, candidate)
        symbol = candidate.get("symbol", "UNKNOWN")
        price = float(candidate.get("price", 0.0))
        lane = candidate.get("lane", "SETUP")
        lane_score = float(candidate.get("lane_score", 70.0))
        rs_spy = float(candidate.get("rs_spy", 1.0))
        setup_metrics = candidate.get("setup_metrics") or {}
        dist_52w = float(setup_metrics.get("dist_to_52w_high_pct") or 5.0)

        candles = candidate.get("candles")
        data_source = "HEURISTIC_MOCK"
        atr_14 = None
        intraday_indicators: Dict[str, Optional[float]] = {
            "vwap": None,
            "ema9": None,
            "ema20": None,
            "pdh": None,
            "pdl": None,
            "session_high": None,
        }
        fetched_from_broker = False
        kline_fresh = True
        stale_reason = None

        # Check pause buying status: when active, protect the 100-symbol/30-day OpenAPI K-line quota
        is_paused = self.get_pause_buying_status()
        is_held = bool(candidate.get("is_held", False) or candidate.get("held_position", False))

        # Fetch real K-line candlestick bars if live OpenD is connected and candles not pre-populated.
        # CRITICAL QUOTA SAFETY: Tariq MUST NOT request real historical K-lines from Moomoo OpenAPI
        # for buy candidates when pause buying is active, because new purchases are paused and
        # requesting K-lines would exhaust the 30-day quota unnecessarily!
        if not candles and self.moomoo_client is not None:
            is_open_for_kline = True
            off_reason = ""
            if now_ny is not None:
                is_open_for_kline, off_reason = self.is_us_regular_trading_hours(now_ny=now_ny, check_broker_status=True)
            elif hasattr(self.moomoo_client, "get_us_market_status"):
                try:
                    mkt_status = self.moomoo_client.get_us_market_status()
                    if isinstance(mkt_status, dict) and "is_open" in mkt_status:
                        is_open_for_kline, off_reason = self.is_us_regular_trading_hours(check_broker_status=True)
                except Exception:
                    pass

            if not is_open_for_kline:
                logger.info(
                    "[Tariq] %s; skipping Moomoo OpenAPI K-line request for %s to protect 30-day quota.",
                    off_reason,
                    symbol,
                )
                data_source = "OFF_HOURS_KLINE_SKIPPED"
            elif is_paused and not is_held:
                logger.info(
                    "[Tariq] Pause buying is active; skipping Moomoo OpenAPI K-line request for %s to protect 30-day quota.",
                    symbol
                )
                data_source = "PAUSE_BUYING_MOCK"
            else:
                try:
                    if not self.moomoo_client.is_connected():
                        self.moomoo_client.connect()
                    if self.moomoo_client.is_connected():
                        # Mode-aware K-line interval: DAY uses intraday 15m bars, SWING uses daily bars.
                        kline_interval = "15m" if mode == "DAY" else "day"
                        kline_num = 60
                        # 1. Primary: request real historical K-lines from Moomoo OpenAPI (burns 30-day quota)
                        if hasattr(self.moomoo_client, "get_history_kline"):
                            kl_resp = self.moomoo_client.get_history_kline(symbol, interval=kline_interval, num=kline_num)
                            if kl_resp.get("status") in ("OK", "HEALTHY") and kl_resp.get("candles"):
                                candles = kl_resp["candles"]
                                fetched_from_broker = True
                        if not candles and hasattr(self.moomoo_client, "get_cur_kline_with_sub"):
                            sub_acquired = False
                            try:
                                kl_resp = self.moomoo_client.get_cur_kline_with_sub(symbol, interval=kline_interval, num=kline_num)
                                sub_acquired = bool(isinstance(kl_resp, dict) and kl_resp.get("sub_acquired") is True)
                                if isinstance(kl_resp, dict) and kl_resp.get("status") in ("OK", "HEALTHY") and kl_resp.get("candles"):
                                    candles = kl_resp["candles"]
                                    fetched_from_broker = True
                            finally:
                                if sub_acquired and hasattr(self.moomoo_client, "release_kline_subscription"):
                                    self.moomoo_client.release_kline_subscription(symbol, interval=kline_interval)
                except Exception as e:
                    logger.warning("Failed to fetch live K-line for %s: %s", symbol, e)

        if candles and (fetched_from_broker or "time" in candles[-1] or "time_key" in candles[-1] or "time_str" in candles[-1]):
            kline_interval_chk = "15m" if mode == "DAY" else "day"
            kline_fresh, stale_reason = is_kline_fresh(candles, interval=kline_interval_chk, now_ny=now_ny)
            if not kline_fresh:
                logger.warning("[Tariq] Rejecting stale K-line for %s: %s", symbol, stale_reason)
                candles = None
                data_source = "STALE_KLINE"

        if candles and len(candles) >= 5:
            data_source = "MOOMOO_KLINE_REAL"
            closes = [float(c["close"]) for c in candles]
            highs = [float(c["high"]) for c in candles]
            lows = [float(c["low"]) for c in candles]
            vols = [float(c.get("volume", 0) or 0) for c in candles]

            latest_close = closes[-1]
            if price <= 0.0:
                price = latest_close

            # Support & resistance from candle history
            lookback = min(len(candles), 20)
            support_level = round(min(lows[-lookback:]), 2)
            resistance_level = round(max(highs[-lookback:]), 2)

            # ATR 14 from true range of candles
            tr_list = []
            for i in range(1, len(candles)):
                h = highs[i]
                l = lows[i]
                pc = closes[i - 1]
                tr_list.append(max(h - l, abs(h - pc), abs(l - pc)))
            if tr_list:
                atr_slice = tr_list[-min(len(tr_list), 14):]
                atr_14 = round(sum(atr_slice) / len(atr_slice), 2)

            # Moving average trend & Wyckoff Phase
            sma20 = sum(closes[-lookback:]) / lookback
            sma_trend_up = latest_close >= sma20
            intraday_indicators = compute_intraday_indicators(candles)

            # Up-day vs down-day volume confirmation
            up_vols = [vols[i] for i in range(1, len(candles)) if closes[i] >= closes[i-1]]
            down_vols = [vols[i] for i in range(1, len(candles)) if closes[i] < closes[i-1]]
            avg_up_vol = sum(up_vols) / len(up_vols) if up_vols else 1.0
            avg_down_vol = sum(down_vols) / len(down_vols) if down_vols else 1.0
            vol_expansion = avg_up_vol > avg_down_vol

            if sma_trend_up and vol_expansion:
                wyckoff_phase = "MARKUP"
            elif latest_close >= support_level * 0.98 and latest_close <= support_level * 1.05:
                wyckoff_phase = "ACCUMULATION_PHASE_C"
            elif sma_trend_up:
                wyckoff_phase = "MARKUP"
            else:
                wyckoff_phase = "ACCUMULATION_PHASE_C"

            # Technical score from real candlestick dynamics
            candle_momentum_pct = ((latest_close - closes[0]) / closes[0] * 100.0) if closes[0] > 0 else 0.0
            base_score = 65.0 if wyckoff_phase == "MARKUP" else 62.0
            bonus_rs = min(15.0, max(-15.0, (rs_spy - 1.0) * 20.0))
            bonus_dist = max(0.0, 10.0 - dist_52w) * 0.8
            bonus_mom = min(10.0, max(-10.0, candle_momentum_pct * 0.5))
            bonus_vol = 3.0 if vol_expansion else 0.0
            bonus_intraday = 0.0
            if mode == "DAY":
                vwap_val = intraday_indicators.get("vwap")
                ema9_val = intraday_indicators.get("ema9")
                ema20_val = intraday_indicators.get("ema20")
                if vwap_val is not None:
                    bonus_intraday += 4.0 if latest_close >= vwap_val else -4.0
                if ema9_val is not None and ema20_val is not None:
                    bonus_intraday += 3.0 if ema9_val >= ema20_val else -2.0

            raw_tech = base_score + bonus_rs + bonus_dist + bonus_mom + bonus_vol + bonus_intraday + (lane_score - 70.0) * 0.2
            s_tech = round(max(10.0, min(98.0, raw_tech)), 1)
        else:
            # Baseline S_tech calculated deterministically from screener lane and market confluence
            base_score = 65.0 if lane == "MOMENTUM" else 62.0
            bonus_rs = min(15.0, max(-15.0, (rs_spy - 1.0) * 20.0))
            bonus_dist = max(0.0, 10.0 - dist_52w) * 0.8
            raw_tech = base_score + bonus_rs + bonus_dist + (lane_score - 70.0) * 0.2
            s_tech = round(max(10.0, min(98.0, raw_tech)), 1)

            wyckoff_phase = "MARKUP" if lane == "MOMENTUM" else "ACCUMULATION_PHASE_C"
            support_level = round(price * 0.96, 2)
            resistance_level = round(price * 1.08, 2)

        # Anti-Stop-Hunt: Detect Wyckoff Spring / Shakeout vs High-Volume Breakdown for held positions
        wyckoff_spring_detected = False
        structural_breakdown = False
        if is_held:
            if candles and len(candles) >= 5:
                recent_vol = vols[-1] if vols else 1.0
                avg_vol = (sum(vols) / len(vols)) if vols else 1.0
                vol_ratio = recent_vol / avg_vol if avg_vol > 0 else 1.0
                if latest_close <= support_level * 1.01:
                    if vol_ratio <= 1.0:
                        wyckoff_spring_detected = True
                        wyckoff_phase = "ACCUMULATION_SPRING"
                    elif vol_ratio > 1.5:
                        structural_breakdown = True
                        wyckoff_phase = "DISTRIBUTION_BREAKDOWN"
            else:
                if candidate.get("wyckoff_spring") or (candidate.get("volume_ratio", 1.0) <= 1.0 and candidate.get("testing_support")):
                    wyckoff_spring_detected = True
                    wyckoff_phase = "ACCUMULATION_SPRING"
                elif candidate.get("structural_breakdown") or (candidate.get("volume_ratio", 1.0) > 1.5 and candidate.get("breakdown")):
                    structural_breakdown = True
                    wyckoff_phase = "DISTRIBUTION_BREAKDOWN"

        fvg_confluence = "BULLISH_FVG_CONFIRMED" if s_tech >= BridgeConfig.get_min_s_total() else "TESTING_LIQUIDITY_ZONE"
        passed = (s_tech >= BridgeConfig.get_min_s_tech()) and (kline_fresh or is_held)
        timeframe_label = "4H/Daily+1H_ADAPTIVE" if mode == "SWING" else "5M/15M"
        return {
            "agent": "Tariq",
            "role": "L1 Technical Analyst",
            "symbol": symbol,
            "trading_mode": mode,
            "timeframe": timeframe_label,
            "s_tech": s_tech,
            "passed": passed,
            "kline_fresh": kline_fresh,
            "stale_reason": stale_reason,
            "wyckoff_phase": wyckoff_phase,
            "wyckoff_spring_detected": wyckoff_spring_detected,
            "structural_breakdown": structural_breakdown,
            "elliott_wave": "Wave 3 Impulse Expansion" if lane == "MOMENTUM" else "Wave 1 / Leading Diagonal",
            "smc_fvg_confluence": fvg_confluence,
            "support_level": support_level,
            "resistance_level": resistance_level,
            "atr_14": atr_14,
            "vwap": intraday_indicators["vwap"],
            "session_high": intraday_indicators.get("session_high"),
            "ema9": intraday_indicators["ema9"],
            "ema20": intraday_indicators["ema20"],
            "pdh": intraday_indicators["pdh"],
            "pdl": intraday_indicators["pdl"],
            "candle_count": len(candles) if candles else 0,
            "data_source": data_source,
            "fail_fast": not passed,
            "notes": (
                f"[{mode} | {timeframe_label}] S_tech={s_tech}/100. Wyckoff {wyckoff_phase} with SMC {fvg_confluence} ({data_source}). "
                + (
                    f"Intraday levels: VWAP=${intraday_indicators['vwap']:.2f}, EMA9=${intraday_indicators['ema9']:.2f}, EMA20=${intraday_indicators['ema20']:.2f}"
                    + (f", PDH=${intraday_indicators['pdh']:.2f}, PDL=${intraday_indicators['pdl']:.2f}. " if intraday_indicators["pdh"] is not None and intraday_indicators["pdl"] is not None else ". ")
                    if intraday_indicators["vwap"] is not None and intraday_indicators["ema9"] is not None and intraday_indicators["ema20"] is not None
                    else ""
                )
                + (f"Anti-Stop-Hunt: Wyckoff Spring detected on low volume (Hold). " if wyckoff_spring_detected else "")
                + (f"Warning: High Volume Breakdown detected (Exit). " if structural_breakdown else "")
                + f"Technical confluence {'meets' if passed else 'fails to meet'} threshold criteria >= 60.0."
                + (" [K-line API skipped: Pause Buying mode active to preserve 30-day quota]." if (is_paused and not is_held) else "")
            )
        }

    # =========================================================================
    # L1: Nawwar (Sentiment & Macro Scout)
    # =========================================================================
    _SEC_TICKERS_LOCK = threading.Lock()
    _SEC_TICKERS_MAP: Dict[str, Dict[str, str]] = {}
    _SEC_TICKERS_FETCHED_AT: float = 0.0
    _SEC_TICKERS_TTL_SEC: float = 86400.0
    _SEC_MATERIAL_FORMS = {"8-K", "4", "S-1", "S-3", "424B5", "SC 13D", "SC 13G"}

    def _get_sec_company_info(self, clean_ticker: str) -> Optional[Dict[str, str]]:
        """Resolves ticker to SEC CIK and company title using a TTL-cached SEC mapping."""
        ticker = clean_ticker.strip().upper()
        if not ticker:
            return None
        now_ts = time_mod.time()
        with self._SEC_TICKERS_LOCK:
            if self._SEC_TICKERS_MAP and (now_ts - self._SEC_TICKERS_FETCHED_AT) < self._SEC_TICKERS_TTL_SEC:
                return self._SEC_TICKERS_MAP.get(ticker) or self._SEC_TICKERS_MAP.get(ticker.replace(".", "-"))
        try:
            req = urllib.request.Request(
                "https://www.sec.gov/files/company_tickers.json",
                headers={"User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            mapping: Dict[str, Dict[str, str]] = {}
            if isinstance(data, dict):
                for entry in data.values():
                    if not isinstance(entry, dict):
                        continue
                    t = str(entry.get("ticker") or "").strip().upper()
                    cik_val = entry.get("cik_str")
                    if t and cik_val is not None:
                        mapping[t] = {
                            "cik": f"{int(cik_val):010d}",
                            "title": str(entry.get("title") or "").strip(),
                        }
            if mapping:
                with self._SEC_TICKERS_LOCK:
                    AgentPipeline._SEC_TICKERS_MAP = mapping
                    AgentPipeline._SEC_TICKERS_FETCHED_AT = now_ts
                return mapping.get(ticker) or mapping.get(ticker.replace(".", "-"))
        except Exception as e:
            logger.warning("[Nawwar] SEC company_tickers fetch failed for %s: %s", ticker, e)
        with self._SEC_TICKERS_LOCK:
            return self._SEC_TICKERS_MAP.get(ticker) or self._SEC_TICKERS_MAP.get(ticker.replace(".", "-"))

    @staticmethod
    def _parse_rss_items(content: bytes, source_name: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Parses standard RSS 2.0 XML bytes into normalized news item dicts."""
        root = ET.fromstring(content)
        items: List[Dict[str, Any]] = []
        for item in root.findall(".//item")[:limit]:
            t_elem = item.find("title")
            l_elem = item.find("link")
            d_elem = item.find("pubDate")
            title = t_elem.text.strip() if t_elem is not None and t_elem.text else ""
            link = l_elem.text.strip() if l_elem is not None and l_elem.text else ""
            pub_date = d_elem.text.strip() if d_elem is not None and d_elem.text else ""
            if title:
                items.append({
                    "title": title,
                    "url": link,
                    "pub_date": pub_date,
                    "source": source_name,
                })
        return items

    def _fetch_moomoo_news(self, symbol: str) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
        """Fetches news from local Moomoo OpenD."""
        if self.moomoo_client is None:
            return [], "not_configured", "Moomoo client unavailable"
        try:
            if not self.moomoo_client.is_connected():
                self.moomoo_client.connect()
            if not self.moomoo_client.is_connected():
                return [], "error", "Moomoo OpenD not connected"
            news_resp = self.moomoo_client.get_news_for_symbol(symbol=symbol, max_count=5)
            if news_resp.get("status") == "OK":
                raw_items = news_resp.get("items") or []
                items = [
                    {
                        "title": str(it.get("title") or "").strip(),
                        "url": str(it.get("url") or "").strip(),
                        "pub_date": str(it.get("pub_date") or it.get("time") or "").strip(),
                        "source": "MOOMOO_OPEND",
                    }
                    for it in raw_items
                    if str(it.get("title") or "").strip()
                ]
                return items, ("ok" if items else "empty"), None
            return [], "error", str(news_resp.get("error") or news_resp.get("status") or "Moomoo error")
        except Exception as e:
            logger.warning("[Nawwar] Moomoo news fetch failed for %s: %s", symbol, e)
            return [], "error", str(e)

    def _fetch_yahoo_rss_news(self, clean_ticker: str) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
        """Fetches real-time ticker headlines from Yahoo Finance RSS."""
        try:
            ticker_encoded = urllib.parse.quote(clean_ticker.strip().upper())
            rss_url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker_encoded}"
            req = urllib.request.Request(rss_url, headers={"User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                items = self._parse_rss_items(resp.read(), "YAHOO_RSS", limit=5)
            return items, ("ok" if items else "empty"), None
        except Exception as e:
            logger.warning("[Nawwar] Yahoo Finance RSS fetch failed for %s: %s", clean_ticker, e)
            return [], "error", str(e)

    def _fetch_google_news_rss(
        self, clean_ticker: str, company_title: Optional[str] = None
    ) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
        """Fetches aggregated headlines from Google News RSS using company name + ticker."""
        try:
            ticker = clean_ticker.strip().upper()
            query = f'"{company_title}" {ticker} stock' if company_title else f"{ticker} stock"
            rss_url = (
                "https://news.google.com/rss/search?"
                f"q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
            )
            req = urllib.request.Request(rss_url, headers={"User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                items = self._parse_rss_items(resp.read(), "GOOGLE_NEWS_RSS", limit=5)
            return items, ("ok" if items else "empty"), None
        except Exception as e:
            logger.warning("[Nawwar] Google News RSS fetch failed for %s: %s", clean_ticker, e)
            return [], "error", str(e)

    def _fetch_sec_edgar_filings(
        self, clean_ticker: str, company_info: Optional[Dict[str, str]] = None
    ) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
        """Fetches recent (<=14d) material SEC EDGAR filings with direct sec.gov links."""
        try:
            info = company_info or self._get_sec_company_info(clean_ticker)
            if not info or not info.get("cik"):
                return [], "empty", "CIK not found"
            cik_padded = info["cik"]
            cik_int = int(cik_padded)
            company_title = info.get("title") or clean_ticker.upper()
            sub_url = f"https://data.sec.gov/submissions/CIK{cik_padded}.json"
            req = urllib.request.Request(sub_url, headers={"User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            recent = (data.get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            dates = recent.get("filingDate") or []
            acc_nums = recent.get("accessionNumber") or []
            primary_docs = recent.get("primaryDocument") or []
            descs = recent.get("primaryDocDescription") or []

            cutoff = (datetime.now(timezone.utc).date() - timedelta(days=14))
            items: List[Dict[str, Any]] = []
            for idx, form_raw in enumerate(forms):
                form = str(form_raw or "").strip().upper()
                if form not in self._SEC_MATERIAL_FORMS:
                    continue
                fdate_str = str(dates[idx] if idx < len(dates) else "").strip()
                try:
                    if datetime.strptime(fdate_str[:10], "%Y-%m-%d").date() < cutoff:
                        continue
                except ValueError:
                    continue
                acc_raw = str(acc_nums[idx] if idx < len(acc_nums) else "").strip()
                acc_nodash = acc_raw.replace("-", "")
                pdoc = str(primary_docs[idx] if idx < len(primary_docs) else "").strip()
                pdesc = str(descs[idx] if idx < len(descs) else "").strip()
                if acc_nodash and pdoc:
                    filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{pdoc}"
                else:
                    filing_url = f"https://www.sec.gov/edgar/browse/?CIK={cik_padded}"
                title = f"SEC {form}: {company_title} ({fdate_str})"
                if pdesc:
                    title = f"{title} — {pdesc}"
                items.append({
                    "title": title,
                    "url": filing_url,
                    "pub_date": fdate_str,
                    "source": "SEC_EDGAR",
                })
                if len(items) >= 5:
                    break
            return items, ("ok" if items else "empty"), None
        except Exception as e:
            logger.warning("[Nawwar] SEC EDGAR fetch failed for %s: %s", clean_ticker, e)
            return [], "error", str(e)

    _PURE_PLAY_THEME_ALIASES: Dict[str, str] = {
        "IONQ": "quantum",
        "RGTI": "quantum",
        "QBTS": "quantum",
        "QUBT": "quantum",
        "ARQQ": "quantum",
    }
    _THEME_NAME_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
        ("quantum", re.compile(r"\bquantum\b(?!\s+scape)", re.IGNORECASE)),
        ("rare_earth", re.compile(r"\brare\s+earth\b", re.IGNORECASE)),
        ("crypto", re.compile(r"\b(?:bitcoin|crypto(?:currency|currencies|miner|mining)?)\b", re.IGNORECASE)),
    )

    @classmethod
    def _normalize_cluster_slug(cls, raw: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
        return slug

    def _resolve_symbol_cluster_keys(self, symbol: str, company_name: str = "", allow_network: bool = True) -> set:
        """
        Resolves normalized multi-key sector/theme cluster identifiers for `symbol`:
        - `industry:<slug>` from 24h SQLite-cached Finnhub /stock/profile2 `finnhubIndustry`
        - `theme:<slug>` from company-name keywords and small pure-play alias map
        When `allow_network=False`, uses cache + aliases/keywords only (safe inside locks).
        Returns an empty set on missing data / API error (fail-open skip). Never logs API key.
        """
        clean_ticker = str(symbol or "").strip().upper()
        if clean_ticker.startswith("US."):
            clean_ticker = clean_ticker[3:]
        if not clean_ticker:
            return set()

        keys = set()
        alias_theme = self._PURE_PLAY_THEME_ALIASES.get(clean_ticker)
        if alias_theme:
            keys.add(f"theme:{alias_theme}")

        industry_val = ""
        cached_name = ""
        cache_fresh = False
        now_utc = datetime.now(timezone.utc)
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT industry, theme, company_name, updated_at FROM symbol_sector_cache WHERE symbol = ?",
                    (clean_ticker,),
                ).fetchone()
                if row and row["updated_at"]:
                    try:
                        upd_dt = datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00"))
                        if upd_dt.tzinfo is None:
                            upd_dt = upd_dt.replace(tzinfo=timezone.utc)
                        age_s = (now_utc - upd_dt.astimezone(timezone.utc)).total_seconds()
                        if age_s < 0.0:
                            logger.warning(
                                "symbol_sector_cache negative age %.1fs for %s (clock skew/future updated_at=%r); treating cache as stale.",
                                age_s, clean_ticker, row["updated_at"],
                            )
                            cache_fresh = False
                        elif age_s < 86400.0:
                            cache_fresh = True
                            industry_val = str(row["industry"] or "").strip()
                            cached_name = str(row["company_name"] or "").strip()
                            for ct in str(row["theme"] or "").split(","):
                                ct = ct.strip()
                                if ct:
                                    keys.add(f"theme:{ct}")
                    except (ValueError, TypeError):
                        cache_fresh = False
        except sqlite3.Error as db_err:
            logger.warning("symbol_sector_cache read error for %s: %s", clean_ticker, db_err)

        if not cache_fresh and allow_network:
            api_key = BridgeConfig.get_finnhub_api_key()
            if api_key:
                try:
                    profile_url = (
                        f"https://finnhub.io/api/v1/stock/profile2?"
                        f"symbol={urllib.parse.quote(clean_ticker)}"
                    )
                    req = urllib.request.Request(
                        profile_url,
                        headers={
                            "User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT,
                            "X-Finnhub-Token": api_key,
                        },
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        profile = json.loads(resp.read().decode("utf-8"))
                    if isinstance(profile, dict):
                        industry_val = str(profile.get("finnhubIndustry") or "").strip()
                        cached_name = str(profile.get("name") or "").strip()
                        if industry_val or cached_name:
                            matched_themes = []
                            if alias_theme:
                                matched_themes.append(alias_theme)
                            for t_slug, t_re in self._THEME_NAME_PATTERNS:
                                if t_re.search(cached_name) and t_slug not in matched_themes:
                                    matched_themes.append(t_slug)
                            try:
                                with self._get_connection() as conn:
                                    conn.execute(
                                        """
                                        INSERT INTO symbol_sector_cache (symbol, industry, theme, company_name, updated_at)
                                        VALUES (?, ?, ?, ?, ?)
                                        ON CONFLICT(symbol) DO UPDATE SET
                                            industry = excluded.industry,
                                            theme = excluded.theme,
                                            company_name = excluded.company_name,
                                            updated_at = excluded.updated_at
                                        """,
                                        (
                                            clean_ticker,
                                            industry_val,
                                            ",".join(matched_themes),
                                            cached_name,
                                            now_utc.isoformat(),
                                        ),
                                    )
                                    conn.commit()
                            except sqlite3.Error as db_err:
                                logger.warning("symbol_sector_cache write error for %s: %s", clean_ticker, db_err)
                except Exception as exc:
                    logger.warning("Finnhub profile2 lookup failed for %s: %s", clean_ticker, type(exc).__name__)

        if industry_val:
            ind_slug = self._normalize_cluster_slug(industry_val)
            if ind_slug:
                keys.add(f"industry:{ind_slug}")

        theme_source_name = cached_name if cached_name else company_name
        if theme_source_name:
            for t_slug, t_re in self._THEME_NAME_PATTERNS:
                if t_re.search(theme_source_name):
                    keys.add(f"theme:{t_slug}")

        return keys

    def _fetch_finnhub_news(self, clean_ticker: str) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
        """Fetches recent 7-day company news from Finnhub API when configured."""
        api_key = BridgeConfig.get_finnhub_api_key()
        if not api_key:
            return [], "not_configured", None
        try:
            today = datetime.now(timezone.utc).date()
            from_date = (today - timedelta(days=7)).strftime("%Y-%m-%d")
            to_date = today.strftime("%Y-%m-%d")
            finnhub_url = (
                f"https://finnhub.io/api/v1/company-news?"
                f"symbol={urllib.parse.quote(clean_ticker.strip().upper())}"
                f"&from={from_date}&to={to_date}&token={api_key}"
            )
            req = urllib.request.Request(finnhub_url, headers={"User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT})
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            items: List[Dict[str, Any]] = []
            if isinstance(data, list):
                for item in data[:5]:
                    headline = str(item.get("headline") or "").strip()
                    if headline:
                        dt_val = item.get("datetime")
                        pub_str = (
                            datetime.fromtimestamp(int(dt_val), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                            if isinstance(dt_val, (int, float)) and dt_val > 0
                            else str(dt_val or "")
                        )
                        items.append({
                            "title": headline,
                            "url": str(item.get("url") or "").strip(),
                            "pub_date": pub_str,
                            "source": "FINNHUB",
                        })
            return items, ("ok" if items else "empty"), None
        except Exception as e:
            logger.warning("[Nawwar] Finnhub news fetch failed for %s: %s", clean_ticker, e)
            return [], "error", str(e)

    @staticmethod
    def _merge_and_dedupe_news(item_lists: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        """Merges news lists from multiple sources while removing duplicate URLs or titles."""
        merged: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        for lst in item_lists:
            for item in lst:
                url_key = str(item.get("url") or "").strip().lower()
                title_key = str(item.get("title") or "").strip().lower()
                dedupe_key = url_key or title_key
                if not title_key or dedupe_key in seen_keys:
                    continue
                seen_keys.add(dedupe_key)
                merged.append(item)
        return merged

    _NEWS_ENTITY_STOPWORDS = frozenset({
        "inc", "incorporated", "corp", "corporation", "co", "company",
        "ltd", "limited", "plc", "llc", "lp", "nv", "sa", "ag",
        "holdings", "holding", "group", "class", "common", "stock",
        "ordinary", "shares", "adr", "ads", "etf", "trust", "reit",
        "the", "and", "of", "com", "org", "net",
        "on", "at", "us", "in", "to", "is", "be", "by", "or", "as",
        "an", "it", "no", "if", "so", "up", "we", "do", "go", "ai",
    })

    _NEWS_GENERIC_DESCRIPTORS = frozenset({
        "global", "international", "national", "american", "united", "first",
        "capital", "financial", "bank", "bancorp", "energy", "technology",
        "technologies", "systems", "solutions", "services", "partners",
        "ventures", "therapeutics", "pharma", "health", "healthcare",
        "medical", "solar", "auto", "motors", "airlines", "acquisition",
        "resources", "industries", "industrial", "enterprises", "investments",
        "digital", "media", "communications", "bio", "biosciences", "one",
    })

    _NEWS_LEGAL_SUFFIXES = frozenset({
        "inc", "incorporated", "corp", "corporation", "co", "company",
        "ltd", "limited", "plc", "llc", "lp", "nv", "sa", "ag",
    })

    _NEWS_STRUCTURAL_SUFFIXES = frozenset({
        "group", "holdings", "holding", "trust", "reit", "etf",
    })

    @classmethod
    def _filter_news_by_entity(
        cls,
        items: List[Dict[str, Any]],
        clean_ticker: str,
        company_title: Optional[str],
    ) -> Tuple[List[Dict[str, Any]], int, bool]:
        """Filters non-SEC news headlines that do not match the target company name or explicit ticker tag."""
        title_str = company_title.strip() if isinstance(company_title, str) else ""
        if not title_str or not isinstance(items, (list, tuple)):
            return (list(items) if isinstance(items, (list, tuple)) else []), 0, False

        # Normalize en-dash/em-dash to ASCII hyphen before stripping non-ASCII chars
        ascii_source = title_str.replace("\u2013", " - ").replace("\u2014", " - ")
        ascii_title = unicodedata.normalize("NFKD", ascii_source).encode("ascii", "ignore").decode("ascii")
        # Strip SEC EDGAR jurisdiction/state tags (e.g. \DE\, /MD/, (DE)) and trailing share-class qualifiers
        ascii_title = re.sub(r"\s*[\\/]+[A-Za-z0-9]{2,}[\\/]+\s*", " ", ascii_title)
        ascii_title = re.sub(r"\s*\(\s*[A-Z]{2}\s*\)\s*", " ", ascii_title)
        # Strip trailing share-class qualifiers repeatedly (e.g. "Class A Common Stock")
        trailing_qualifier_re = re.compile(
            r"(?:\s*[-–—]\s*|\s+)(?:class\s+[a-z0-9]+|common\s+stock|ordinary\s+shares?|adr|ads|new)\s*$",
            flags=re.IGNORECASE,
        )
        while True:
            updated_title = trailing_qualifier_re.sub("", ascii_title).strip()
            if updated_title == ascii_title:
                break
            ascii_title = updated_title
        if not ascii_title:
            return list(items), 0, False
        norm_ticker = str(clean_ticker or "").strip().upper().removeprefix("US.")
        raw_tokens = [
            tok for tok in re.findall(r"[a-zA-Z0-9]+", ascii_title.lower())
            if tok not in cls._NEWS_ENTITY_STOPWORDS
        ]

        # Build phrase patterns for brand names with punctuation/multi-word structure
        # (e.g. "AT&T Inc." -> "AT&T", "On Holding AG" -> "On Holding", "U.S. Bancorp" -> "U.S. Bancorp").
        stripped_words = [
            w for w in re.split(r"\s+", ascii_title)
            if w and re.sub(r"[^a-zA-Z0-9]", "", w).lower() not in cls._NEWS_LEGAL_SUFFIXES
        ]
        # Strip trailing structural suffixes (e.g. "American Airlines Group" -> "American Airlines",
        # "Capital One Financial" -> "Capital One") only when >= 3 words remain so two-word brands stay intact.
        trailing_phrase_suffixes = cls._NEWS_STRUCTURAL_SUFFIXES | {"financial"}
        while (
            len(stripped_words) >= 3
            and re.sub(r"[^a-zA-Z0-9]", "", stripped_words[-1]).lower() in trailing_phrase_suffixes
        ):
            stripped_words.pop()
        cleaned_phrase = " ".join(stripped_words).strip(" ,.-&")
        phrase_patterns: List[re.Pattern[str]] = []
        if cleaned_phrase:
            # Handle dotted abbreviations like "U.S." flexibly ("U.S." or "US")
            escaped_phrase = re.escape(cleaned_phrase)
            escaped_phrase = escaped_phrase.replace(r"\ ", r"\s+")
            escaped_phrase = escaped_phrase.replace(r"\.", r"\.?")
            if len(cleaned_phrase) >= 3 and ("&" in cleaned_phrase or " " in cleaned_phrase or "." in cleaned_phrase):
                phrase_patterns.append(re.compile(rf"(?<!\w){escaped_phrase}(?!\w)", re.IGNORECASE))

        # Prefer distinctive tokens (len >= 3, excluding generic sector descriptors);
        # fall back to non-generic len >= 2 tokens (e.g. 3M, HP, F5, BP, JD, C3).
        # Avoid falling back to a single generic descriptor when a multi-word phrase exists.
        name_tokens = [tok for tok in raw_tokens if len(tok) >= 3 and tok not in cls._NEWS_GENERIC_DESCRIPTORS]
        if not name_tokens:
            name_tokens = [tok for tok in raw_tokens if len(tok) >= 2 and tok not in cls._NEWS_GENERIC_DESCRIPTORS]
        if not name_tokens and not phrase_patterns:
            name_tokens = [tok for tok in raw_tokens if len(tok) >= 2]

        ticker_patterns: List[re.Pattern[str]] = []
        if norm_ticker:
            esc = re.escape(norm_ticker)
            ticker_patterns = [
                re.compile(rf"\${esc}(?!\w|-)"),
                re.compile(rf"\b(?:NASDAQ|NASDAQGS|NASDAQGM|NASDAQCM|NYSE|NYSEARCA|AMEX)\s*:\s*{esc}\b", re.IGNORECASE),
            ]
            # Avoid bare single-letter parenthetical collisions like "Class (A)" or "Series (C)".
            if len(norm_ticker) >= 2:
                ticker_patterns.append(re.compile(rf"\(\s*{esc}\s*\)"))
            # For acronym-only generic names (e.g. AIG = American International Group),
            # allow case-sensitive uppercase ticker match only when no distinctive name token exists.
            if not name_tokens and len(norm_ticker) >= 3:
                ticker_patterns.append(re.compile(rf"\b{esc}\b"))

        if not name_tokens and not phrase_patterns and not ticker_patterns:
            return list(items), 0, False

        # Match 2-char tokens case-sensitively in uppercase (e.g. HP, BP, JD, 3M) to avoid English word collisions.
        name_patterns = [
            re.compile(rf"\b{re.escape(tok.upper())}\b") if len(tok) == 2
            else re.compile(rf"\b{re.escape(tok)}\b", re.IGNORECASE)
            for tok in name_tokens
        ] + phrase_patterns

        kept: List[Dict[str, Any]] = []
        dropped_titles: List[str] = []
        for item in items:
            if not isinstance(item, dict):
                logger.warning("[Nawwar] Entity filter dropped non-dict news item for %s: %r", norm_ticker or "UNKNOWN", item)
                dropped_titles.append(f"<non-dict:{type(item).__name__}>")
                continue
            src = str(item.get("source") or "").strip().upper()
            if src == "SEC_EDGAR":
                kept.append(item)
                continue
            raw_text = f"{item.get('title') or ''} {item.get('summary') or ''}"
            text = unicodedata.normalize("NFKD", raw_text).encode("ascii", "ignore").decode("ascii")
            matched = any(p.search(text) for p in name_patterns) or any(p.search(text) for p in ticker_patterns)
            if matched:
                kept.append(item)
            else:
                dropped_titles.append(str(item.get("title") or "").strip())

        if dropped_titles:
            logger.info(
                "[Nawwar] Entity filter dropped %d colliding/unrelated headline(s) for %s (%s); first=%r",
                len(dropped_titles),
                norm_ticker or "UNKNOWN",
                title_str,
                dropped_titles[0],
            )
        return kept, len(dropped_titles), True

    def fetch_all_news_sources(self, symbol: str, include_moomoo: bool = True) -> Dict[str, Any]:
        """Fetches and merges news from all 5 sources in parallel with per-source status."""
        clean_ticker = symbol.strip().upper().removeprefix("US.")
        norm_symbol = f"US.{clean_ticker}" if clean_ticker else symbol.strip().upper()
        company_info = self._get_sec_company_info(clean_ticker)
        company_title = company_info.get("title") if company_info else None

        source_order = ["MOOMOO_OPEND", "YAHOO_RSS", "SEC_EDGAR", "GOOGLE_NEWS_RSS", "FINNHUB"]
        results: Dict[str, Tuple[List[Dict[str, Any]], str, Optional[str]]] = {}

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = {
                "YAHOO_RSS": pool.submit(self._fetch_yahoo_rss_news, clean_ticker),
                "SEC_EDGAR": pool.submit(self._fetch_sec_edgar_filings, clean_ticker, company_info),
                "GOOGLE_NEWS_RSS": pool.submit(self._fetch_google_news_rss, clean_ticker, company_title),
                "FINNHUB": pool.submit(self._fetch_finnhub_news, clean_ticker),
            }
            if include_moomoo:
                futures["MOOMOO_OPEND"] = pool.submit(self._fetch_moomoo_news, norm_symbol)
            for name, fut in futures.items():
                try:
                    results[name] = fut.result(timeout=6.0)
                except Exception as e:
                    results[name] = ([], "error", str(e))

        ordered_lists = [results[name][0] for name in source_order if name in results]
        merged = self._merge_and_dedupe_news(ordered_lists)
        merged, filtered_out_count, entity_filter_applied = self._filter_news_by_entity(
            merged, clean_ticker, company_title
        )
        kept_counts_by_source: Dict[str, int] = {}
        for it in merged:
            if not isinstance(it, dict):
                continue
            src_key = str(it.get("source") or "").strip().upper()
            if src_key:
                kept_counts_by_source[src_key] = kept_counts_by_source.get(src_key, 0) + 1
        sources_meta = {
            name: {
                "status": results[name][1],
                "count": kept_counts_by_source.get(name, 0),
                "raw_count": len(results[name][0]),
                "error": results[name][2],
            }
            for name in source_order
            if name in results
        }
        return {
            "symbol": norm_symbol,
            "ticker": clean_ticker,
            "company_name": company_title,
            "total_count": len(merged),
            "filtered_out_count": filtered_out_count,
            "entity_filter_applied": entity_filter_applied,
            "items": merged,
            "sources": sources_meta,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _fetch_external_news(self, symbol: str, clean_ticker: str) -> List[Dict[str, Any]]:
        """Fetches and merges all external news tiers (Yahoo RSS, SEC EDGAR, Google News, Finnhub) in parallel."""
        return self.fetch_all_news_sources(symbol or clean_ticker, include_moomoo=False)["items"]

    def _screen_corporate_buyout(
        self,
        symbol: str,
        news_items: List[Dict[str, Any]],
        current_price: float
    ) -> Dict[str, Any]:
        """
        Screens news headlines for M&A / buyout agreements, go-private proposals,
        and cash tender offers. If a cash offer ceiling is identified and current price
        is within or exceeds the offer ceiling margin, triggers a HARD_BLOCK.
        """
        keywords_matched: List[str] = []
        matched_headline: Optional[str] = None
        offer_price: Optional[float] = None

        price_patterns = [
            r'(?:for|at|of)\s*\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:per share|in cash|cash|\b)',
            r'\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:per share\s+(?:in\s+)?cash|per share|in cash)',
            r'(?:offer|acquisition|buyout|price)\s+(?:of|at|for)?\s*\$\s*([0-9]+(?:\.[0-9]+)?)',
            r'\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:cash tender|tender offer|buyout)',
        ]

        for item in news_items:
            title = (item.get("title") or "")
            summary = (item.get("summary") or "")
            text_lower = f"{title} {summary}".lower()

            item_keywords = [kw for kw in BridgeConfig.BUYOUT_KEYWORDS if kw in text_lower]
            if item_keywords:
                for kw in item_keywords:
                    if kw not in keywords_matched:
                        keywords_matched.append(kw)
                if not matched_headline:
                    matched_headline = title

                # Try to extract cash offer price from headline/summary
                if offer_price is None:
                    for pat in price_patterns:
                        m = re.search(pat, f"{title} {summary}", re.IGNORECASE)
                        if m:
                            try:
                                offer_price = float(m.group(1))
                                break
                            except Exception:
                                pass

        buyout_detected = len(keywords_matched) > 0
        buyout_hard_block = False
        ceiling_price: Optional[float] = None
        margin_pct = BridgeConfig.BUYOUT_PRICE_CEILING_MARGIN_PCT

        if buyout_detected:
            if offer_price is not None and offer_price > 0:
                ceiling_price = round(offer_price * (1.0 - margin_pct), 4)
                if current_price > 0 and current_price >= ceiling_price:
                    buyout_hard_block = True
                    reason = (
                        f"HARD BLOCK: Corporate buyout cash ceiling reached, upside capped "
                        f"($P={current_price:.2f} >= $P_ceiling={ceiling_price:.2f} of offer ${offer_price:.2f} "
                        f"with {margin_pct * 100:.1f}% margin)"
                    )
                else:
                    buyout_hard_block = False
                    reason = (
                        f"Corporate buyout detected with offer ${offer_price:.2f}. "
                        f"Current price ${current_price:.2f} is below ceiling ${ceiling_price:.2f} (Upside remaining)."
                    )
            else:
                buyout_hard_block = False
                reason = (
                    "Corporate buyout / M&A keyword detected without clear cash offer price. "
                    "Flagged for review and downgraded to NEUTRAL."
                )
        else:
            reason = "No corporate buyout or cash ceiling detected."

        return {
            "buyout_screened": True,
            "buyout_detected": buyout_detected,
            "buyout_hard_block": buyout_hard_block,
            "offer_price": offer_price,
            "ceiling_price": ceiling_price,
            "keywords_found": keywords_matched,
            "reason": reason,
            "matched_headline": matched_headline,
            "price_margin_pct": margin_pct
        }

    def evaluate_nawwar_sentiment(self, candidate: Dict[str, Any], trading_mode: Optional[str] = None) -> Dict[str, Any]:
        """
        Nawwar evaluates news flow, earnings catalyst gate, and macro environment.
        Uses Moomoo OpenAPI corporate earnings calendar (get_earnings_calendar)
        and news search (get_search_news) when available.
        - DAY mode: Hard threshold from BridgeConfig.get_mode_scoring_rules("DAY") (S_sent >= 0.0, norm >= 50.0, 5d earnings gate).
        - SWING mode: Hard threshold from BridgeConfig.get_mode_scoring_rules("SWING") (S_sent >= +60.0, norm >= 80.0, 14d earnings gate)
          and without 14-day macro calendar risk (FOMC/CPI/PPI).
        """
        mode = _resolve_effective_mode(trading_mode, candidate)
        rules = BridgeConfig.get_mode_scoring_rules(mode)
        earnings_gate_days = int(rules["earnings_gate_days"])
        symbol = candidate.get("symbol", "UNKNOWN")
        change_pct = float(candidate.get("change_pct", 0.0))
        clean_ticker = symbol.split(".")[-1] if "." in symbol else symbol
        data_source = "HEURISTIC_MOCK"

        # 1. Earnings calendar gate check (DAY: < 5 days, SWING: < 14 days)
        earnings_within_gate = False
        earnings_date = candidate.get("earnings_date")
        if candidate.get("days_to_earnings") is not None:
            if candidate.get("days_to_earnings") < earnings_gate_days:
                earnings_within_gate = True
        elif candidate.get("earnings_within_gate") is not None:
            earnings_within_gate = bool(candidate.get("earnings_within_gate"))
        elif mode == "SWING" and candidate.get("earnings_within_14d") is not None:
            earnings_within_gate = bool(candidate.get("earnings_within_14d"))
        else:
            earnings_within_gate = bool(candidate.get("earnings_within_5d", False))

        # Query live Moomoo earnings calendar if connected and not already marked
        if not earnings_within_gate and self.moomoo_client is not None:
            if not self.moomoo_client.is_connected():
                self.moomoo_client.connect()
            if self.moomoo_client.is_connected():
                now_dt = datetime.now(timezone.utc)
                today_str = now_dt.strftime("%Y-%m-%d")
                days_ahead = 15 if mode == "SWING" else 6
                end_str = (now_dt + timedelta(days=days_ahead)).strftime("%Y-%m-%d")

                # Check cache or fetch calendar (Moomoo enforces max 7 days per call, chunk if needed)
                if "us_earnings" not in self._earnings_cache or (now_dt.timestamp() - self._earnings_cache.get("time", 0)) > 300:
                    earn_resp = self.moomoo_client.get_earnings_calendar(market="US", begin_date=today_str, end_date=end_str)
                    if earn_resp.get("status") == "OK":
                        self._earnings_cache = {
                            "time": now_dt.timestamp(),
                            "items": earn_resp.get("items", [])
                        }

                cached_items = self._earnings_cache.get("items", [])
                for item in cached_items:
                    item_sym = item.get("symbol") or item.get("security") or ""
                    item_ticker = item_sym.split(".")[-1] if "." in item_sym else item_sym
                    if clean_ticker.upper() == item_ticker.upper():
                        item_date_str = item.get("earnings_date")
                        if item_date_str:
                            try:
                                item_date = datetime.strptime(item_date_str, "%Y-%m-%d").date()
                                days_diff = (item_date - now_dt.date()).days
                                if 0 <= days_diff < earnings_gate_days:
                                    earnings_within_gate = True
                                    earnings_date = item_date_str
                                    data_source = "MOOMOO_EARNINGS_REAL"
                                    break
                            except Exception:
                                pass

        # 2. News flow and headline sentiment
        news_items = candidate.get("news_items")
        news_headline = candidate.get("news_headline")
        news_url = candidate.get("news_url")
        news_source = candidate.get("news_source") or ("CANDIDATE_PAYLOAD" if news_items else "NONE")
        filtered_out_count = 0
        entity_filter_applied = False

        if news_items is None:
            all_news = self.fetch_all_news_sources(symbol, include_moomoo=(self.moomoo_client is not None))
            filtered_out_count = int(all_news.get("filtered_out_count") or 0)
            entity_filter_applied = bool(all_news.get("entity_filter_applied", False))
            merged_items = all_news.get("items") or []
            if merged_items:
                news_items = merged_items
                sources_present = sorted({
                    str(it.get("source") or "").strip().upper()
                    for it in merged_items
                    if isinstance(it, dict) and str(it.get("source") or "").strip()
                })
                news_source = "+".join(sources_present) if sources_present else "MULTI_SOURCE"
        elif not isinstance(news_items, (list, tuple)):
            logger.warning("[Nawwar] Non-list news_items payload for %s: %r", symbol, type(news_items).__name__)
            news_items = []
        elif isinstance(candidate.get("company_name"), str) and candidate.get("company_name").strip():
            news_items, filtered_out_count, entity_filter_applied = self._filter_news_by_entity(
                news_items, clean_ticker, candidate.get("company_name")
            )
        elif news_items:
            sanitized_items = [it for it in news_items if isinstance(it, dict)]
            if len(sanitized_items) != len(news_items):
                logger.warning(
                    "[Nawwar] Dropped %d non-dict item(s) from unfiltered news_items payload for %s.",
                    len(news_items) - len(sanitized_items),
                    symbol,
                )
            news_items = sanitized_items
            if news_items:
                logger.warning("[Nawwar] Payload news_items supplied for %s without company_name; entity filter skipped.", symbol)

        # Clear stale pre-populated news metadata when no surviving headlines remain.
        if not news_items:
            news_source = "HEURISTIC_FALLBACK"
            news_headline = f"Latest News & Market Sentiment {clean_ticker}"
            news_url = None

        # Determine news confidence
        if not news_items or len(news_items) == 0:
            news_confidence = "LOW_HEURISTIC_ONLY"
            if news_source == "NONE":
                news_source = "HEURISTIC_FALLBACK"
        elif len(news_items) >= 3:
            news_confidence = "HIGH"
        else:
            news_confidence = "MEDIUM"

        if news_items and len(news_items) > 0:
            data_source = f"{news_source}_REAL" if data_source == "HEURISTIC_MOCK" else f"{data_source}+{news_source}"
            news_headline = news_items[0].get("title", f"Latest News Coverage {clean_ticker}")
            news_url = news_items[0].get("url") or f"https://finance.yahoo.com/quote/{clean_ticker}/news/"

            # Sentiment keyword analysis from real headlines
            bullish_words = {"beat", "surge", "surged", "soar", "record", "growth", "profit", "upgrade", "bullish", "rally", "gain", "high", "strong", "expansion"}
            bearish_words = {"miss", "missed", "plunge", "fall", "loss", "downgrade", "bearish", "warning", "slump", "drop", "decline", "weak", "probe", "investigation"}

            bullish_hits = 0
            bearish_hits = 0
            for it in news_items:
                title_lower = (it.get("title") or "").lower()
                for w in bullish_words:
                    if w in title_lower:
                        bullish_hits += 1
                for w in bearish_words:
                    if w in title_lower:
                        bearish_hits += 1

            headline_bias = (bullish_hits * 10.0) - (bearish_hits * 15.0)
            raw_sent = 68.0 + headline_bias + min(15.0, max(-15.0, change_pct * 1.5))
            raw_sent = round(max(-100.0, min(100.0, raw_sent)), 1)
            zero_news_fallback = False
        else:
            zero_news_fallback = True
            # Fallback heuristic when zero news found across broker & external tiers
            if not news_headline:
                news_headline = f"Latest News & Market Sentiment {clean_ticker}"
            if not news_url:
                news_url = f"https://finance.yahoo.com/quote/{clean_ticker}/news/"
            # Fallback raw sentiment is capped at neutral 50.0 (not +70.0)
            raw_sent = round(max(-100.0, min(50.0, 50.0 + min(0.0, change_pct * 1.5))), 1)

        # 3. Corporate Action & Buyout Screening Gate
        current_price = float(candidate.get("price") or candidate.get("current_price") or candidate.get("close") or 0.0)
        buyout_res = self._screen_corporate_buyout(symbol, news_items or [], current_price)

        ambiguous_buyout = False
        if buyout_res.get("buyout_detected"):
            if not buyout_res.get("offer_price"):
                ambiguous_buyout = True
                # Buyout keyword detected but price ambiguous: downgrade to neutral
                raw_sent = min(raw_sent, 45.0)

        sent_norm = normalize_sentiment(raw_sent)

        # Earnings, macro & buyout gate check (mode-aware SSOT from BridgeConfig)
        fomc_macro_risk = bool(candidate.get("fomc_macro_risk", False) or (mode == "SWING" and candidate.get("macro_calendar_risk", False)))
        buyout_hard_block = bool(buyout_res.get("buyout_hard_block", False))
        min_s_sent_raw = float(rules["min_s_sent_raw"])
        passed = (
            (raw_sent >= min_s_sent_raw)
            and (not zero_news_fallback)
            and (not ambiguous_buyout)
            and (not earnings_within_gate)
            and (not fomc_macro_risk)
            and (not buyout_hard_block)
        )

        if buyout_hard_block:
            label = "HARD_BLOCK_BUYOUT"
        elif raw_sent >= 50.0:
            label = "BULLISH"
        elif raw_sent <= -20.0:
            label = "BEARISH"
        else:
            label = "NEUTRAL"

        if buyout_hard_block:
            notes = (
                f"[{mode}] S_sent={raw_sent:+0.1f} (Norm={sent_norm}/100, {label}, {news_source}). "
                f"{buyout_res.get('reason')}. HARD BLOCK: Rejected immediately."
            )
        elif earnings_within_gate:
            notes = (
                f"[{mode}] S_sent={raw_sent:+0.1f} (Norm={sent_norm}/100, {label}). "
                f"HARD BLOCK: Earnings announcement within {earnings_gate_days} days ({earnings_date or 'imminent'}). Rejected immediately."
            )
        else:
            notes = (
                f"[{mode}] S_sent={raw_sent:+0.1f} (Norm={sent_norm}/100, {label}, {data_source}, Confidence: {news_confidence}). "
                f"No earnings risk within {earnings_gate_days} days. {'Passed' if passed else 'Rejected by'} sentiment gate."
                + (f" [{buyout_res.get('reason')}]" if buyout_res.get("buyout_detected") else "")
            )

        return {
            "agent": "Nawwar",
            "role": "L1 Sentiment & Macro Scout",
            "symbol": symbol,
            "trading_mode": mode,
            "earnings_gate_days": earnings_gate_days,
            "s_sent_raw": raw_sent,
            "s_sent_norm": sent_norm,
            "passed": passed,
            "sentiment_label": label,
            "earnings_within_gate": earnings_within_gate,
            "earnings_within_5d": earnings_within_gate if mode == "DAY" else False,
            "earnings_within_14d": earnings_within_gate if mode == "SWING" else False,
            "earnings_date": earnings_date,
            "fomc_macro_risk": fomc_macro_risk,
            "news_url": news_url,
            "news_headline": news_headline,
            "news_count": len(news_items) if news_items else 0,
            "zero_news_fallback": zero_news_fallback,
            "filtered_out_count": filtered_out_count,
            "entity_filter_applied": entity_filter_applied,
            "news_source": news_source,
            "news_confidence": news_confidence,
            "buyout_screened": buyout_res.get("buyout_screened", True),
            "buyout_detected": buyout_res.get("buyout_detected", False),
            "buyout_hard_block": buyout_hard_block,
            "buyout_offer_price": buyout_res.get("offer_price"),
            "buyout_details": buyout_res,
            "data_source": data_source,
            "fail_fast": not passed,
            "notes": notes
        }

    # =========================================================================
    # L2: Haziq (Portfolio & Strategy Lead)
    # =========================================================================
    _LIVE_PENDING_ORDER_STATUSES = frozenset({
        "WAITING_SUBMIT",
        "SUBMITTING",
        "SUBMITTED",
        "FILLED_PART",
        "UNKNOWN",
    })

    def _fetch_live_pending_buy_orders(self, client: Any) -> List[Dict[str, Any]]:
        """Fetches active non-terminal BUY orders strictly from Moomoo OpenD (fail-closed)."""
        if client is None or not hasattr(client, "query_orders"):
            raise RuntimeError("broker query_orders unavailable")
        try:
            raw_orders = client.query_orders(raise_on_error=True)
        except TypeError as exc:
            if "raise_on_error" not in str(exc):
                raise
            raw_orders = client.query_orders()
        if raw_orders is None:
            raise RuntimeError("broker query_orders returned None")
        pending_buy_orders: List[Dict[str, Any]] = []
        for ord_row in raw_orders:
            if not isinstance(ord_row, dict):
                raise RuntimeError(f"malformed live order entry (expected dict): {ord_row!r}")
            trd_side = str(ord_row.get("trd_side") or "").strip().upper()
            if trd_side != "BUY":
                continue
            order_status = str(ord_row.get("order_status") or "").strip().upper()
            if not order_status:
                order_status = "UNKNOWN"
            if order_status not in self._LIVE_PENDING_ORDER_STATUSES:
                continue
            if order_status == "UNKNOWN":
                logger.warning(
                    "Treating Moomoo order with UNKNOWN status as pending (fail-closed): order_id=%s code=%s",
                    ord_row.get("order_id"),
                    ord_row.get("code"),
                )
            code = str(ord_row.get("code") or ord_row.get("symbol") or "").strip().upper()
            if not code:
                raise RuntimeError(f"malformed live pending BUY order missing symbol/code: {ord_row!r}")
            raw_qty = ord_row.get("qty", 0)
            raw_dealt = ord_row.get("dealt_qty", 0)
            raw_price = ord_row.get("price", 0.0)
            if isinstance(raw_qty, bool) or isinstance(raw_dealt, bool) or isinstance(raw_price, bool):
                raise RuntimeError(f"malformed live pending BUY order with bool numeric field: {ord_row!r}")
            try:
                qty = float(raw_qty or 0)
                dealt_qty = float(raw_dealt or 0)
                price = float(raw_price or 0.0)
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"malformed live pending BUY order row: {ord_row!r}") from exc
            if not (math.isfinite(qty) and math.isfinite(dealt_qty) and math.isfinite(price)):
                raise RuntimeError(f"malformed live pending BUY order with non-finite numeric field: {ord_row!r}")
            if qty <= 0 or dealt_qty < 0 or price < 0:
                raise RuntimeError(f"malformed live pending BUY order with invalid qty/dealt_qty/price: {ord_row!r}")
            remaining_qty = qty - dealt_qty
            if remaining_qty < 0:
                raise RuntimeError(f"malformed live pending BUY order with dealt_qty > qty: {ord_row!r}")
            if remaining_qty == 0:
                continue
            pending_buy_orders.append({
                "order_id": str(ord_row.get("order_id") or "").strip(),
                "code": code,
                "order_status": order_status,
                "remaining_qty": remaining_qty,
                "price": price,
            })
        return pending_buy_orders

    def _fetch_live_positions(self, client: Any) -> List[Dict[str, Any]]:
        """Fetches live positions strictly from Moomoo OpenD (fail-closed on malformed rows)."""
        if client is None or not hasattr(client, "query_positions"):
            raise RuntimeError("broker query_positions unavailable")
        try:
            raw_positions = client.query_positions(force_refresh=True)
        except TypeError as exc:
            if "force_refresh" not in str(exc):
                raise
            raw_positions = client.query_positions()
        if raw_positions is None:
            raise RuntimeError("broker query_positions returned None")
        if getattr(client, "_positions_stale", False) is True:
            raise RuntimeError("broker positions are stale (OpenD disconnected or query failed)")
        validated: List[Dict[str, Any]] = []
        for pos in raw_positions:
            if not isinstance(pos, dict):
                raise RuntimeError(f"malformed live position entry (expected dict): {pos!r}")
            pos_code = str(pos.get("code") or pos.get("symbol") or "").strip().upper()
            if not pos_code:
                raise RuntimeError(f"malformed live position missing symbol/code: {pos!r}")
            raw_qty = pos.get("qty")
            if raw_qty is None or isinstance(raw_qty, bool):
                raise RuntimeError(f"malformed live position with null/bool qty: {pos!r}")
            try:
                parsed_qty = float(raw_qty)
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"malformed live position with non-numeric qty: {pos!r}") from exc
            if not math.isfinite(parsed_qty):
                raise RuntimeError(f"malformed live position with non-finite qty: {pos!r}")
            norm_pos = dict(pos)
            norm_pos["code"] = pos_code
            norm_pos["qty"] = abs(parsed_qty)
            validated.append(norm_pos)
        return validated

    def _fetch_live_broker_state(
        self,
        client: Any,
        max_attempts: int = 3,
        retry_delay_s: float = 0.05,
    ) -> tuple:
        """
        Fetches live pending BUY orders FIRST, then live positions SECOND,
        retrying up to max_attempts times on OpenD errors or malformed rows.
        Raises last RuntimeError/Exception if all attempts fail (fail-closed).
        """
        attempts = max(1, int(max_attempts))
        last_exc: Optional[Exception] = None
        for attempt in range(1, attempts + 1):
            try:
                live_pending_orders = self._fetch_live_pending_buy_orders(client)
                live_positions = self._fetch_live_positions(client)
                return live_pending_orders, live_positions
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Moomoo live state fetch attempt %d/%d failed: %s",
                    attempt,
                    attempts,
                    exc,
                )
                if attempt < attempts and retry_delay_s > 0:
                    time_mod.sleep(retry_delay_s)
        raise RuntimeError(f"Failed after {attempts} attempts: {last_exc}") from last_exc

    def _get_existing_symbol_exposure(
        self,
        symbol: str,
        candidate: Dict[str, Any],
        price: float,
        client: Any = None,
        live_pending_orders: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, float]:
        """Computes existing held + Moomoo live pending BUY notional and risk for a symbol."""
        is_held = bool(candidate.get("is_held"))
        held_qty = abs(int(candidate.get("held_qty") or 0))
        if candidate.get("held_value") is not None:
            held_value = float(candidate["held_value"])
        elif is_held and held_qty > 0 and price > 0:
            held_value = round(held_qty * price, 2)
        else:
            held_value = 0.0

        # Moomoo OpenD is the sole source of truth for live pending BUY exposure
        pending_buy_value = 0.0
        pending_buy_risk = 0.0
        held_risk = float(candidate.get("held_risk")) if candidate.get("held_risk") is not None else 0.0

        if live_pending_orders is None:
            resolved_client = client or self.moomoo_client or get_moomoo_client()
            live_pending_orders, _ = self._fetch_live_broker_state(resolved_client, max_attempts=3)

        norm_symbol = str(symbol or "").strip().upper()
        broker_pending_value = 0.0
        broker_pending_risk = 0.0
        matching_orders = [
            o for o in live_pending_orders
            if str(o.get("code") or "").strip().upper() == norm_symbol
        ]
        order_ids = [o["order_id"] for o in matching_orders if o.get("order_id")]
        sl_by_order_id: Dict[str, float] = {}
        if order_ids:
            try:
                with self._get_connection() as conn:
                    placeholders = ",".join("?" for _ in order_ids)
                    meta_rows = conn.execute(
                        f"""
                        SELECT order_id, stop_loss_price
                        FROM paper_orders
                        WHERE order_id IN ({placeholders})
                          AND UPPER(TRIM(symbol)) = ?
                          AND order_side = 'BUY'
                        ORDER BY id DESC
                        """,
                        tuple(order_ids) + (norm_symbol,),
                    ).fetchall()
                    for row in meta_rows:
                        oid = str(row["order_id"] or "").strip()
                        if not oid or oid in sl_by_order_id:
                            continue
                        raw_sl = row["stop_loss_price"]
                        if isinstance(raw_sl, bool):
                            continue
                        try:
                            sl_val = float(raw_sl or 0.0)
                        except (TypeError, ValueError):
                            logger.warning("Ignoring malformed SQLite stop_loss_price for order_id=%s: %r", oid, raw_sl)
                            continue
                        if math.isfinite(sl_val) and sl_val > 0:
                            sl_by_order_id[oid] = sl_val
            except Exception as e:
                logger.warning("Error reading stop_loss metadata for live orders %s: %s", order_ids, e)

        try:
            fallback_px = float(price or 0.0)
            if not math.isfinite(fallback_px) or fallback_px < 0:
                fallback_px = 0.0
        except (TypeError, ValueError):
            fallback_px = 0.0

        for ord_row in matching_orders:
            rem_qty = float(ord_row.get("remaining_qty") or 0.0)
            ord_px = float(ord_row.get("price") or 0.0)
            eff_px = ord_px if (math.isfinite(ord_px) and ord_px > 0) else fallback_px
            broker_pending_value += rem_qty * eff_px
            sl_px = sl_by_order_id.get(str(ord_row.get("order_id") or "").strip(), 0.0)
            if math.isfinite(sl_px) and eff_px > 0 and 0 < sl_px < eff_px:
                broker_pending_risk += rem_qty * (eff_px - sl_px)
            elif eff_px > 0:
                logger.warning(
                    "No valid SQLite stop_loss metadata (0 < sl < price) for live Moomoo pending BUY order_id=%s (%s); using 3%% conservative risk fallback",
                    ord_row.get("order_id"),
                    norm_symbol,
                )
                broker_pending_risk += rem_qty * (eff_px * 0.03)

        pending_buy_value = round(broker_pending_value, 2)
        pending_buy_risk = round(broker_pending_risk, 2)

        try:
            if candidate.get("held_risk") is None and is_held and held_qty > 0:
                with self._get_connection() as conn:
                    filled_row = conn.execute(
                        """
                        SELECT stop_loss_price
                        FROM paper_orders
                        WHERE UPPER(TRIM(symbol)) = ? AND order_side = 'BUY' AND status = 'FILLED'
                        ORDER BY id DESC LIMIT 1
                        """,
                        (norm_symbol,),
                    ).fetchone()
                    if filled_row and filled_row["stop_loss_price"]:
                        sl = float(filled_row["stop_loss_price"])
                        held_risk = held_qty * max(0.0, price - sl)
        except Exception as e:
            logger.warning("Error computing existing held risk for %s: %s", symbol, e)

        return {
            "held_value": round(held_value, 2),
            "pending_buy_value": round(pending_buy_value, 2),
            "existing_symbol_value": round(held_value + pending_buy_value, 2),
            "held_risk": round(held_risk, 2),
            "pending_buy_risk": round(pending_buy_risk, 2),
            "existing_symbol_risk": round(held_risk + pending_buy_risk, 2),
        }

    def _compute_today_day_risk_stats(self, now_utc: Optional[datetime] = None) -> Dict[str, Any]:
        """
        Compute today's NY-date realized net P&L (FIFO, including actual/estimated fees)
        and consecutive trailing EXIT_SENTINEL_STOP_LOSS count from paper_orders.
        Naive created_at timestamps are treated as NY_TZ (matching _order_sort_key).
        Returns {"ok": False, "error": ...} on sqlite3.Error so callers fail closed.
        """
        ref_utc = now_utc or datetime.now(timezone.utc)
        if ref_utc.tzinfo is None:
            ref_utc = ref_utc.replace(tzinfo=timezone.utc)
        today_ny_str = ref_utc.astimezone(NY_TZ).strftime("%Y-%m-%d")

        def _order_fee(row: sqlite3.Row, *, is_partial: bool = False, px: float = 0.0, qty: float = 0.0, side: str = "BUY") -> float:
            raw_actual = row["actual_fee"]
            if raw_actual is not None and not isinstance(raw_actual, bool) and not (isinstance(raw_actual, str) and not raw_actual.strip()):
                try:
                    val = float(raw_actual)
                    if math.isfinite(val) and val >= 0.0:
                        return val
                except (TypeError, ValueError):
                    pass
            if is_partial and px > 0.0 and qty > 0.0:
                recomputed = compute_order_estimated_fee(px, int(round(qty)), side=side)
                if recomputed is not None and math.isfinite(recomputed) and recomputed >= 0.0:
                    return float(recomputed)
            raw_est = row["estimated_fee"]
            if raw_est is not None and not isinstance(raw_est, bool) and not (isinstance(raw_est, str) and not raw_est.strip()):
                try:
                    val = float(raw_est)
                    if math.isfinite(val) and val >= 0.0:
                        return val
                except (TypeError, ValueError):
                    pass
            return 0.0

        def _order_ny_date(raw_ts: Any) -> Optional[str]:
            ts = str(raw_ts or "").strip()
            if not ts:
                return None
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=NY_TZ)
                return dt.astimezone(NY_TZ).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                return None

        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT id, symbol, order_side, quantity, dealt_qty, entry_price,
                           dealt_avg_price, status, source, actual_fee, estimated_fee,
                           position_episode_id, created_at
                    FROM paper_orders
                    WHERE UPPER(TRIM(status)) = 'FILLED'
                       OR COALESCE(dealt_qty, 0) > 0
                    """
                ).fetchall()
        except sqlite3.Error as exc:
            logger.warning("Failed to compute today DAY risk stats: %s", exc)
            return {"ok": False, "error": str(exc), "today_net_pnl": 0.0, "consecutive_sl": 0}

        ordered_rows = sorted(rows, key=self._order_sort_key)
        lots_by_sym: Dict[str, List[List[float]]] = {}
        today_net_pnl = 0.0
        consecutive_sl = 0
        seen_sl_episodes: set = set()

        for row in ordered_rows:
            sym = _normalize_us_symbol(row["symbol"])
            if not sym:
                continue
            side = str(row["order_side"] or "").strip().upper()
            raw_dealt = row["dealt_qty"]
            dealt_q = 0.0
            if raw_dealt is not None and not isinstance(raw_dealt, bool):
                try:
                    _dq = float(raw_dealt)
                    if math.isfinite(_dq) and _dq > 0.0:
                        dealt_q = _dq
                except (TypeError, ValueError):
                    dealt_q = 0.0
            raw_ord_q = row["quantity"]
            ord_q = 0.0
            if raw_ord_q is not None and not isinstance(raw_ord_q, bool):
                try:
                    _oq = float(raw_ord_q)
                    if math.isfinite(_oq) and _oq > 0.0:
                        ord_q = _oq
                except (TypeError, ValueError):
                    ord_q = 0.0
            qty = dealt_q if dealt_q > 0.0 else ord_q
            if not math.isfinite(qty) or qty <= 0.0:
                continue

            raw_px = row["dealt_avg_price"]
            px = 0.0
            if raw_px is not None and not isinstance(raw_px, bool):
                try:
                    cand_px = float(raw_px)
                    if math.isfinite(cand_px) and cand_px > 0.0:
                        px = cand_px
                except (TypeError, ValueError):
                    px = 0.0
            if px <= 0.0:
                raw_ep = row["entry_price"]
                if raw_ep is not None and not isinstance(raw_ep, bool):
                    try:
                        cand_px = float(raw_ep)
                        if math.isfinite(cand_px) and cand_px > 0.0:
                            px = cand_px
                    except (TypeError, ValueError):
                        px = 0.0
            if px <= 0.0:
                continue

            is_partial = bool(0.0 < dealt_q < ord_q and ord_q > 0.0)
            fee_total = _order_fee(row, is_partial=is_partial, px=px, qty=qty, side=side)
            fee_per_sh = fee_total / qty if qty > 0.0 else 0.0
            if side == "BUY":
                lots_by_sym.setdefault(sym, []).append([qty, px, fee_per_sh])
            elif side == "SELL":
                lots = lots_by_sym.setdefault(sym, [])
                rem = qty
                gross = 0.0
                entry_fee_alloc = 0.0
                matched_qty = 0.0
                while rem > 1e-9 and lots:
                    lot = lots[0]
                    take = min(rem, lot[0])
                    gross += (px - lot[1]) * take
                    entry_fee_alloc += lot[2] * take
                    matched_qty += take
                    lot[0] -= take
                    rem -= take
                    if lot[0] <= 1e-9:
                        lots.pop(0)
                if _order_ny_date(row["created_at"]) == today_ny_str:
                    # Always count full exit fee on today's SELL (including unmatched/excess qty)
                    order_net_pnl = gross - entry_fee_alloc - fee_total
                    today_net_pnl += order_net_pnl
                    src = str(row["source"] or "").strip().upper()
                    ep_id = str(row["position_episode_id"] or "").strip() or None
                    if src == "EXIT_SENTINEL_STOP_LOSS":
                        if ep_id is not None:
                            if ep_id not in seen_sl_episodes:
                                seen_sl_episodes.add(ep_id)
                                consecutive_sl += 1
                        else:
                            consecutive_sl += 1
                    elif matched_qty > 0.0 and order_net_pnl > 0.0 and src != "EXIT_SENTINEL_TP1":
                        consecutive_sl = 0

        return {
            "ok": True,
            "trade_date": today_ny_str,
            "today_net_pnl": round(today_net_pnl, 2),
            "consecutive_sl": consecutive_sl,
        }

    def check_post_exit_cooldown(
        self,
        symbol: str,
        now_utc: Optional[datetime] = None,
        cooldown_minutes: int = 60,
    ) -> Tuple[bool, str]:
        """Blocks immediate same-day re-entry within `cooldown_minutes` after an exit."""
        if cooldown_minutes <= 0:
            return True, "Post-exit cooldown disabled"
        ref_utc = now_utc or datetime.now(timezone.utc)
        if ref_utc.tzinfo is None:
            ref_utc = ref_utc.replace(tzinfo=timezone.utc)
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    """
                    SELECT created_at
                    FROM paper_orders
                    WHERE symbol = ?
                      AND (order_side = 'SELL' OR source LIKE 'EXIT_%')
                      AND status IN ('FILLED', 'SUBMITTED', 'PENDING')
                    ORDER BY id DESC LIMIT 1
                    """,
                    (symbol,),
                ).fetchone()
                if row and row["created_at"]:
                    exit_dt = datetime.fromisoformat(str(row["created_at"]))
                    if exit_dt.tzinfo is None:
                        exit_dt = exit_dt.replace(tzinfo=timezone.utc)
                    elapsed_min = (ref_utc - exit_dt).total_seconds() / 60.0
                    if 0.0 <= elapsed_min < float(cooldown_minutes):
                        return (
                            False,
                            f"Post-exit cooldown active for {symbol}: exited {elapsed_min:.1f}m ago (< {cooldown_minutes}m)",
                        )
        except Exception as e:
            logger.warning("Error checking post-exit cooldown for %s: %s", symbol, e)
        return True, f"No exit within {cooldown_minutes}m cooldown window"

    def evaluate_haziq_synthesis(
        self,
        candidate: Dict[str, Any],
        tariq_res: Dict[str, Any],
        nawwar_res: Dict[str, Any],
        account_equity: float,
        trading_mode: Optional[str] = None,
        new_stock_buying_limit: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Haziq combines L1 scores into mode-aware composite S_total:
        - DAY:   0.80*S_tech + 0.20*S_sent_norm; Gate: S_total >= 65.0, S_tech >= 60.0, S_sent_norm >= 50.0.
        - SWING: 0.65*S_tech + 0.35*S_sent_norm; Gate: S_total >= 65.0, S_tech >= 60.0, S_sent_norm >= 80.0.
        Calculates position sizing:
        - DAY:   <= 1.0% equity risk, auto-adjusted equity cap, Stop Loss = 1.5*ATR14 (intraday), TP1 R:R min 1:2.
        - SWING: 1.0% equity risk (mitigating overnight gap risk), Stop Loss = 1.5*ATR_14, TP1 R:R min 1:3.
        """
        mode = _resolve_effective_mode(trading_mode, candidate)
        symbol = candidate.get("symbol", "UNKNOWN")
        account_equity = resolve_effective_equity(
            account_equity,
            candidate.get("allocated_equity") or candidate.get("max_buying_power"),
        )
        try:
            total_ceiling = self.get_max_buying_power_limit()
        except Exception as exc:
            logger.warning("Failed to resolve max_buying_power for Danial audit: %s", exc)
            total_ceiling = None
        if total_ceiling is not None and not isinstance(total_ceiling, bool):
            try:
                _tc = float(total_ceiling)
                if math.isfinite(_tc) and _tc > 0:
                    account_equity = min(account_equity, _tc)
            except (TypeError, ValueError):
                pass
        raw_price = float(candidate.get("price", 10.0))
        price = round(raw_price, 2) if raw_price >= 1.0 else round(raw_price, 4)
        s_tech = float(tariq_res.get("s_tech", 0.0))
        s_sent_norm = float(nawwar_res.get("s_sent_norm", 0.0))

        rules = BridgeConfig.get_mode_scoring_rules(mode)
        s_total = calculate_composite_score(s_tech, s_sent_norm, trading_mode=mode)
        sent_gate = float(rules["min_s_sent_norm"])
        passed_entry_gate = (
            (s_total >= float(rules["min_s_total"]))
            and (s_tech >= float(rules["min_s_tech"]))
            and (s_sent_norm >= sent_gate)
        )

        # Risk parameters: single source of truth from BridgeConfig & total-ceiling-adjusted tier
        risk_per_trade_pct = BridgeConfig.get_max_single_trade_risk_pct()
        try:
            total_ceiling = self.get_max_buying_power_limit()
        except Exception as exc:
            logger.warning("Failed to resolve max_buying_power for Haziq sizing: %s", exc)
            total_ceiling = None
        pos_limits = resolve_position_limits(total_ceiling)
        if total_ceiling is not None and not isinstance(total_ceiling, bool):
            try:
                _tc = float(total_ceiling)
                if math.isfinite(_tc) and _tc > 0:
                    account_equity = min(account_equity, _tc)
            except (TypeError, ValueError):
                pass
        max_position_equity_pct = float(pos_limits["max_position_equity_pct"])
        total_risk_capital = account_equity * risk_per_trade_pct
        max_position_value = account_equity * max_position_equity_pct

        # ATR estimation: use Tariq's K-line ATR if calculated, else fallback to setup_metrics
        setup_metrics = candidate.get("setup_metrics") or {}
        atr_pct = float(setup_metrics.get("atr_14_pct") or 3.0)
        atr_14 = tariq_res.get("atr_14")
        if not atr_14 or atr_14 <= 0:
            atr_14 = max(0.10, round(price * (atr_pct / 100.0), 2))

        px_dec = 2 if price >= 1.0 else 4
        min_tick = 0.01 if price >= 1.0 else 0.0001
        sl_distance = round(1.5 * atr_14, px_dec)
        stop_loss_price = round(max(min_tick, price - sl_distance), px_dec)
        if mode == "DAY" and math.isfinite(price) and price > 0:
            day_max_sl_pct = BridgeConfig.get_day_mode_max_sl_pct()
            scale = 100.0 if price >= 1.0 else 10000.0
            max_sl_px = math.ceil((price * (1.0 - day_max_sl_pct) * scale) - 1e-9) / scale
            if stop_loss_price < max_sl_px:
                stop_loss_price = max_sl_px
                sl_distance = round(max(0.0, price - stop_loss_price), px_dec)
        risk_per_share = round(price - stop_loss_price, px_dec)
        if risk_per_share <= 0:
            risk_per_share = 0.05 if price >= 1.0 else min(price, 0.0005)

        # Position Sizing (subtract existing held + live Moomoo pending exposure when scaling in)
        is_held = bool(candidate.get("is_held"))
        allow_scale_in = bool(candidate.get("allow_scale_in"))
        try:
            exposure = self._get_existing_symbol_exposure(symbol, candidate, price)
        except Exception as exc:
            logger.warning("Haziq sizing failed closed for %s (Moomoo live orders unavailable): %s", symbol, exc)
            return {
                "symbol": symbol,
                "agent": "Haziq",
                "passed": False,
                "action": "SKIP",
                "allocated_shares": 0,
                "quantity": 0,
                "entry_price": price,
                "stop_loss_price": stop_loss_price,
                "take_profit_price": None,
                "risk_amount": 0.0,
                "position_value": 0.0,
                "reason": f"MAX_CONCURRENT_POSITIONS_UNAVAILABLE: {exc}",
            }
        existing_symbol_value = exposure["existing_symbol_value"]
        existing_symbol_risk = exposure["existing_symbol_risk"]

        if allow_scale_in or existing_symbol_value > 0:
            remaining_risk_capital = max(0.0, total_risk_capital - existing_symbol_risk)
            remaining_symbol_cap = max(0.0, max_position_value - existing_symbol_value)
            shares_by_risk = math.floor(remaining_risk_capital / risk_per_share)
            shares_by_cap = math.floor(remaining_symbol_cap / price) if price > 0 else 0
        else:
            shares_by_risk = math.floor(total_risk_capital / risk_per_share)
            shares_by_cap = math.floor(max_position_value / price) if price > 0 else 0

        if new_stock_buying_limit is not None:
            shares_by_ceiling = math.floor(new_stock_buying_limit / price) if (price > 0 and new_stock_buying_limit > 0) else 0
            allocated_shares = max(0, min(shares_by_risk, shares_by_cap, shares_by_ceiling))
        elif allow_scale_in:
            allocated_shares = max(0, min(shares_by_risk, shares_by_cap))
        else:
            allocated_shares = max(1, min(shares_by_risk, shares_by_cap))
        position_value = round(allocated_shares * price, 2)
        actual_risk_amount = round(allocated_shares * risk_per_share, 2)

        # Targets: SWING min 1:3 R:R, DAY min 1:2 R:R
        rr_target_mult = 3.0 if mode == "SWING" else 2.0
        tp1_price = round(price + (rr_target_mult * risk_per_share), px_dec)
        rr_ratio = round((tp1_price - price) / risk_per_share, 2)

        # Hybrid Dynamic Fee-Aware TP1 (HOM-492): Mode A vs Mode B
        tp1_eval = self._evaluate_tp1_fee_eligibility(
            entry_price=price,
            target_price=tp1_price,
            total_qty=allocated_shares
        )
        tp1_partial_eligible = tp1_eval["eligible"]
        tp1_mode = tp1_eval["mode"]
        floor_qty = (
            tp1_eval["tp_qty"]
            if (tp1_partial_eligible and tp1_eval["tp_qty"] >= 1)
            else (allocated_shares if (not tp1_partial_eligible and allocated_shares >= 1) else 0)
        )
        if floor_qty >= 1:
            tp1_be = MoomooFeeModel.calculate_breakeven_sl(
                entry_price=price,
                quantity=floor_qty
            )
            min_net_margin = max(
                self.TP1_MIN_NET_PROFIT_MARGIN_PER_SHARE,
                round(0.10 / floor_qty, 2)
            )
            tp1_floor = round(tp1_be + min_net_margin, 2)
            if tp1_price < tp1_floor:
                tp1_price = tp1_floor
                rr_ratio = round((tp1_price - price) / risk_per_share, 2)

        # Moomoo Realistic Fee Model & Dynamic Break-Even Stop Loss (HOM-374 / Issue #12)
        if allocated_shares > 0:
            fee_rt_details = MoomooFeeModel.calculate_roundtrip_fee(
                entry_price=price,
                quantity=allocated_shares,
                exit_price=price
            )
            fee_roundtrip = fee_rt_details["total_fee"]
            be_buffer_per_share = round(fee_roundtrip / allocated_shares, 4)
            break_even_stop_loss = MoomooFeeModel.calculate_breakeven_sl(
                entry_price=price,
                quantity=allocated_shares
            )
        else:
            fee_roundtrip = 0.0
            be_buffer_per_share = 0.0
            break_even_stop_loss = price

        # Active Position Watch for held positions (Anti-Stop-Hunt & Early Threat Exit)
        if (not is_held or allow_scale_in) and allocated_shares <= 0:
            passed_entry_gate = False

        fee_drag_gate = MoomooFeeModel.evaluate_fee_drag_gate(
            entry_price=price,
            target_price=tp1_price,
            quantity=allocated_shares,
        )
        if (not is_held or allow_scale_in) and not fee_drag_gate["passed"]:
            passed_entry_gate = False
        held_action = "ENTER"
        if is_held:
            if tariq_res.get("wyckoff_spring_detected"):
                held_action = "HOLD"
                thesis = (
                    f"[{mode}] Active Position Watch {symbol}: Wyckoff Spring / Shakeout detected on low volume. "
                    f"Anti-Stop-Hunt protection active: Maintain position and avoid liquidity trap."
                )
            elif tariq_res.get("structural_breakdown") or nawwar_res.get("s_sent_raw", 0.0) <= -30.0:
                held_action = "EXIT_REQUEST"
                thesis = (
                    f"[{mode}] Active Position Watch {symbol}: Confirmed structural breakdown detected on high volume "
                    f"(or extreme sentiment threat). Triggering Early Threat Exit."
                )
            elif allow_scale_in and passed_entry_gate:
                held_action = "SCALE_IN"
                thesis = (
                    f"[{mode}] Active Holding Scale-In Setup {symbol}: S_total={s_total} (Tech={s_tech}, SentNorm={s_sent_norm}). "
                    f"Additional Entry: ${price:.2f}, SL: ${stop_loss_price:.2f} (-{sl_distance:.2f}), TP1: ${tp1_price:.2f}. "
                    f"Size: {allocated_shares} shares (${position_value:.2f}, Risk: ${actual_risk_amount:.2f})."
                )
            else:
                held_action = "HOLD"
                thesis = (
                    f"[{mode}] Active Position Watch {symbol}: Position stable within volatility channel. Maintain hold."
                )
        else:
            thesis = (
                f"[{mode}] S_total={s_total} (Tech={s_tech}, SentNorm={s_sent_norm}). "
                f"Entry: ${price:.2f}, SL: ${stop_loss_price:.2f} (-{sl_distance:.2f}, ATR: ${atr_14:.2f}), "
                f"TP1: ${tp1_price:.2f} (1:{rr_ratio}). Size: {allocated_shares} shares "
                f"(${position_value:.2f}, Risk: ${actual_risk_amount:.2f} / {actual_risk_amount/account_equity*100:.2f}% effective equity). "
                f"Moomoo Round-Trip Fee: ${fee_roundtrip:.2f} (${be_buffer_per_share:.4f}/share). SL Break-Even: ${break_even_stop_loss:.2f}. "
                f"Equity Base: ${account_equity:,.2f}."
            )

        return {
            "agent": "Haziq",
            "role": "L2 Portfolio & Strategy Lead",
            "symbol": symbol,
            "trading_mode": mode,
            "s_total": s_total,
            "passed": passed_entry_gate if (not is_held or (allow_scale_in and held_action == "SCALE_IN")) else (held_action == "EXIT_REQUEST"),
            "is_held": is_held,
            "held_action": held_action,
            "entry_price": price,
            "stop_loss_price": stop_loss_price,
            "take_profit_price": tp1_price,
            "allocated_shares": allocated_shares,
            "position_value": position_value,
            "risk_per_trade_usd": actual_risk_amount,
            "actual_risk_amount": actual_risk_amount,
            "risk_per_trade_pct": round(actual_risk_amount / account_equity * 100, 2),
            "account_equity_used": account_equity,
            "risk_reward_ratio": rr_ratio,
            "rr_ratio": rr_ratio,
            "fee_roundtrip": fee_roundtrip,
            "be_buffer_per_share": be_buffer_per_share,
            "break_even_stop_loss": break_even_stop_loss,
            "tp1_mode": tp1_mode,
            "tp1_partial_eligible": tp1_partial_eligible,
            "new_stock_buying_limit": new_stock_buying_limit,
            "existing_symbol_value": existing_symbol_value,
            "fee_drag_gate": fee_drag_gate,
            "thesis": thesis
        }

    # =========================================================================
    # L3: Danial (Risk & Compliance Gatekeeper - Danial Risk Audit)
    # =========================================================================
    def evaluate_danial_compliance(
        self,
        candidate: Dict[str, Any],
        haziq_res: Dict[str, Any],
        account_equity: float,
        now_ny: datetime,
        mock_market_window: bool = False,
        force_simulation: bool = False,
        trading_mode: Optional[str] = None,
        new_stock_buying_limit: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Danial audits the candidate order against the Danial Risk Audit checks
        (14 mandatory + 2 conditional checks):
        1. Risk <= BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT (single source of truth)
        2. Daily drawdown <= 5.0% circuit breaker
        3. PDT guard (< $25k, max 3 day trades; SWING multi-day overnight holding exempt)
        4. Penny stock filter (Price >= $5.00)
        5. Order volume <= 1.0% ADV20
        6. Market time window: OpenD session schedule (full-day DAY [09:45 - 14:45 NY], SWING [09:30 - 16:00 NY])
        7. Idempotency key (UUIDv4)
        8. Manual kill switch & OpenD alive
        9. Active position control (avoid duplicate buys)
        10. Max concurrent positions (tradable only, auto-adjusted by buying ceiling)
        11. Single-counter exposure cap (combined exposure)
        12. Combined symbol risk <= allowed % (conditional: scale-in / existing position)
        13. Post-exit cooldown
        14. Fee-drag & minimum notional gate
        15. Dynamic portfolio buying ceiling (conditional: when buying limit is set)
        16. Pause mode control (pause new buys)
        """
        mode = _resolve_effective_mode(trading_mode, candidate)
        time_in_force = "GTC" if mode == "SWING" else "DAY"
        holding_days = int(candidate.get("holding_days", 0))
        account_equity = resolve_effective_equity(
            account_equity,
            candidate.get("allocated_equity") or candidate.get("max_buying_power"),
        )
        try:
            total_ceiling = self.get_max_buying_power_limit()
        except Exception as exc:
            logger.warning("Failed to resolve max_buying_power for Danial audit: %s", exc)
            total_ceiling = None
        if total_ceiling is not None and not isinstance(total_ceiling, bool):
            try:
                _tc = float(total_ceiling)
                if math.isfinite(_tc) and _tc > 0:
                    account_equity = min(account_equity, _tc)
            except (TypeError, ValueError):
                pass

        symbol = candidate.get("symbol", "UNKNOWN")
        price = float(haziq_res.get("entry_price", candidate.get("price", 10.0)))
        fallback_sl_pct = BridgeConfig.get_day_mode_max_sl_pct() if mode == "DAY" else 0.05
        stop_loss = float(haziq_res.get("stop_loss_price", price * (1.0 - fallback_sl_pct)))
        raw_quantity = int(haziq_res.get("allocated_shares") if "allocated_shares" in haziq_res else 10)
        quantity = max(1, raw_quantity)
        adv_20 = float(candidate.get("adv_20", 5000000.0))
        trade_date = now_ny.strftime("%Y-%m-%d")

        client_order_id = str(uuid.uuid4())
        order = OrderRequest(
            client_order_id=client_order_id,
            symbol=symbol,
            quantity=quantity,
            entry_price=price,
            stop_loss_price=stop_loss,
            order_side="BUY",
            time_in_force=time_in_force,
            trading_mode=mode,
            holding_days=holding_days
        )

        rule_checks = []
        all_passed = True
        rejection_reason = None

        # Rule 1: Max Risk <= BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT
        risk_pct = haziq_res.get("risk_per_trade_pct", BridgeConfig.get_max_single_trade_risk_pct() * 100.0)
        max_allowed_risk_pct = BridgeConfig.get_max_single_trade_risk_pct() * 100.0
        r1_pass = risk_pct <= max_allowed_risk_pct
        rule_checks.append({
            "rule": f"Rule 1: Risk per Trade <= {max_allowed_risk_pct:.1f}%",
            "passed": r1_pass,
            "detail": f"{risk_pct:.2f}% equity (Limit: {max_allowed_risk_pct:.1f}%)"
        })
        if not r1_pass and all_passed:
            all_passed = False
            rejection_reason = f"Rule 1 Violation: Capital risk exceeds {max_allowed_risk_pct:.1f}%"

        # Rule 2: Daily Drawdown <= 5.0% Circuit Breaker
        cb_active = self.hard_rules_engine.get_circuit_breaker_status(trade_date)
        r2_pass = not cb_active
        rule_checks.append({
            "rule": "Rule 2: Daily Drawdown <= 5.0% Circuit Breaker",
            "passed": r2_pass,
            "detail": "Circuit breaker NOT active" if r2_pass else "Circuit breaker ACTIVE (5% drawdown)"
        })
        if not r2_pass and all_passed:
            all_passed = False
            rejection_reason = "Rule 2 Violation: Daily 5% drawdown circuit breaker active"

        # Rule 3: PDT Guard
        r3_pass = True
        try:
            self.hard_rules_engine.validate_rule3_pdt(
                account_equity=account_equity,
                current_date=trade_date,
                order=order
            )
        except HardRuleViolation as e:
            r3_pass = False
        rule_checks.append({
            "rule": "Rule 3: PDT Guard (< $25k, max 3 day trades)",
            "passed": r3_pass,
            "detail": f"Equity ${account_equity:,.2f} - PDT compliant" if r3_pass else "Exceeded PDT 3 day trades limit"
        })
        if not r3_pass and all_passed:
            all_passed = False
            rejection_reason = "Rule 3 Violation: PDT day trades limit breached"

        # Rule 4: Penny Stock Filter (Price >= $5.00)
        r4_pass = price >= 5.00
        rule_checks.append({
            "rule": "Rule 4: Penny Stock Filter (Price >= $5.00)",
            "passed": r4_pass,
            "detail": f"Price ${price:.2f} >= $5.00" if r4_pass else f"Price ${price:.2f} < $5.00 (Penny Stock rejected)"
        })
        if not r4_pass and all_passed:
            all_passed = False
            rejection_reason = "Rule 4 Violation: Stock price below $5.00"

        # Rule 5: Liquidity Guard (<= 1.0% ADV20)
        adv_limit = adv_20 * 0.01 if adv_20 > 0 else 0
        r5_pass = (adv_20 > 0) and (quantity <= adv_limit)
        rule_checks.append({
            "rule": "Rule 5: Liquidity Guard (<= 1.0% ADV20)",
            "passed": r5_pass,
            "detail": f"{quantity} shares <= 1.0% ADV20 ({adv_limit:,.0f} shares)" if r5_pass else f"Order exceeds 1.0% ADV20 ({adv_limit:,.0f})"
        })
        if not r5_pass and all_passed:
            all_passed = False
            rejection_reason = "Rule 5 Violation: Order quantity exceeds 1.0% ADV20"

        # Rule 6: Market Time Window (synced with OpenD early-close/holiday session schedule; fail-closed for BUY on error)
        r6_pass = True
        session_schedule = None
        now_ny_local = now_ny.replace(tzinfo=NY_TZ) if now_ny.tzinfo is None else now_ny.astimezone(NY_TZ)
        if mock_market_window:
            window_label = "MOCKED"
            r6_detail = f"Mocked trading window enabled ({now_ny_local.strftime('%H:%M:%S')} NY)"
        else:
            try:
                session_schedule = self.get_us_session_schedule(now_ny=now_ny_local)
            except Exception as exc:
                logger.warning("Could not resolve US session schedule for L3 Rule 6: %s", exc)
                session_schedule = build_unavailable_schedule(now_ny_local.date())
            cfg_entry_start, cfg_entry_cutoff = BridgeConfig.get_entry_window()
            window_meta = resolve_rule6_window(
                session_schedule=session_schedule,
                trading_mode=mode,
                is_sell=(order.order_side == "SELL"),
                check_date=now_ny_local.date(),
                entry_start=cfg_entry_start,
                entry_cutoff=cfg_entry_cutoff,
            )
            window_label = window_meta["label"]
            if not window_meta["is_open"]:
                r6_pass = False
                r6_detail = f"Market closed ({window_meta['reason']}) on {now_ny_local.strftime('%Y-%m-%d')} NY"
            elif not (window_meta["start"] <= now_ny_local.time() < window_meta["cutoff"]):
                r6_pass = False
                r6_detail = f"Outside market trading window {now_ny_local.strftime('%H:%M:%S')}"
            else:
                r6_detail = f"NY time {now_ny_local.strftime('%H:%M:%S')} within trading window"
        rule_checks.append({
            "rule": f"Rule 6: Market Window {window_label}",
            "passed": r6_pass,
            "detail": r6_detail
        })
        if not r6_pass and all_passed:
            all_passed = False
            rejection_reason = f"Rule 6 Violation: Outside trading window {window_label}"

        # Rule 7: Idempotency Key
        r7_pass = True
        try:
            self.hard_rules_engine.validate_rule7_idempotency(client_order_id)
        except HardRuleViolation:
            r7_pass = False
        rule_checks.append({
            "rule": "Rule 7: Idempotency Key (Unique UUIDv4)",
            "passed": r7_pass,
            "detail": f"UUID {client_order_id[:8]}... unique & verified"
        })
        if not r7_pass and all_passed:
            all_passed = False
            rejection_reason = "Rule 7 Violation: Duplicate idempotency key"

        # Rule 8: Kill-Switch & OpenD Gateway Alive
        client = self.moomoo_client or get_moomoo_client()
        opend_status = client.get_connection_status()
        r8_pass = client.is_connected() or force_simulation
        rule_checks.append({
            "rule": "Rule 8: Kill-Switch & OpenD Alive (Fail-Closed)",
            "passed": r8_pass,
            "detail": f"OpenD status: {opend_status} (Kill-switch: OFF)" if r8_pass else f"OpenD not connected ({opend_status})"
        })
        if not r8_pass and all_passed:
            all_passed = False
            rejection_reason = f"Rule 8 Violation: Broker OpenD connection lost ({opend_status})"

        # Combined Single-Counter Exposure & Aggregate Symbol Risk (auto-adjusted by total ceiling)
        pos_limits = resolve_position_limits(total_ceiling)
        max_concurrent_positions = int(pos_limits["max_concurrent_positions"])
        max_pos_pct = float(pos_limits["max_position_equity_pct"])
        max_pos_pct_label = f"{max_pos_pct * 100.0:.2f}".rstrip("0").rstrip(".")

        # Fetch live Moomoo positions & pending BUY orders ONCE (sole source of truth, fail-closed)
        open_audit_symbols = set()
        audit_positions_error = None
        audit_held_pos_qty = 0.0
        audit_broker_held_val = 0.0
        live_pending_orders: List[Dict[str, Any]] = []
        active_order_status = None
        norm_symbol = str(symbol or "").strip().upper()
        # Query live pending BUY orders FIRST, then live positions SECOND with max 3x retry (fail-closed)
        try:
            live_pending_orders, live_positions = self._fetch_live_broker_state(client, max_attempts=3)
            for ord_row in live_pending_orders:
                p_sym = str(ord_row.get("code") or "").strip().upper()
                if p_sym:
                    open_audit_symbols.add(p_sym)
                    if p_sym == norm_symbol and active_order_status is None:
                        active_order_status = ord_row.get("order_status") or "PENDING"
            for pos in live_positions:
                pos_code = str(pos.get("code") or "").strip().upper()
                pos_qty = float(pos.get("qty") or 0.0)
                if pos_code and pos_qty > 0:
                    if self._is_tradable_position(pos):
                        open_audit_symbols.add(pos_code)
                        if pos_code == norm_symbol and active_order_status is None:
                            active_order_status = "HELD_POSITION"
                    if pos_code == norm_symbol:
                        audit_held_pos_qty += pos_qty
                        audit_broker_held_val += round(pos_qty * price, 2)
        except Exception as exc:
            audit_positions_error = f"broker live state query failed: {exc}"
            logger.warning("Error fetching Moomoo live state during Danial audit (fail-closed): %s", exc)

        # Active Position Control: Avoid duplicate buys using Moomoo OpenD live state only
        active_order_count = 1 if active_order_status is not None else 0
        allow_scale_in = bool(candidate.get("allow_scale_in"))
        if audit_positions_error:
            r_dedup_pass = False
            dedup_detail = f"MAX_CONCURRENT_POSITIONS_UNAVAILABLE: {audit_positions_error}"
        elif allow_scale_in and active_order_count > 0:
            r_dedup_pass = True
            dedup_detail = f"Position addition (scale-in) permitted for existing holding ({active_order_status})"
        elif active_order_count == 0:
            r_dedup_pass = True
            dedup_detail = "No active Moomoo order / open tradable position for this symbol"
        else:
            r_dedup_pass = False
            dedup_detail = f"Existing Moomoo order/position active ({active_order_status}). Repeat buy blocked."

        rule_checks.append({
            "rule": "Active Position Control (Avoid Duplicate Buys)",
            "passed": r_dedup_pass,
            "detail": dedup_detail
        })
        if not r_dedup_pass and all_passed:
            all_passed = False
            rejection_reason = (
                dedup_detail if audit_positions_error
                else f"Symbol {symbol} already has active Moomoo order/open position ({active_order_status}). Repeat buy blocked."
            )

        if audit_positions_error:
            r_concurrent_pass = False
            concurrent_detail = f"MAX_CONCURRENT_POSITIONS_UNAVAILABLE: {audit_positions_error}"
            concurrent_reject = concurrent_detail
        else:
            r_concurrent_pass = (norm_symbol in open_audit_symbols) or (len(open_audit_symbols) < max_concurrent_positions)
            concurrent_detail = (
                f"Open/pending tradable symbols ({len(open_audit_symbols)}) within ceiling limit ({max_concurrent_positions})"
                if r_concurrent_pass
                else f"Open/pending tradable symbols ({len(open_audit_symbols)}) reached auto-adjusted ceiling limit ({max_concurrent_positions})"
            )
            concurrent_reject = (
                f"MAX_CONCURRENT_POSITIONS: Open/pending tradable positions ({len(open_audit_symbols)}) "
                f"reached auto-adjusted ceiling limit ({max_concurrent_positions})."
            )
        rule_checks.append({
            "rule": f"3_max_concurrent_positions_le_{max_concurrent_positions}_tradable_only",
            "passed": r_concurrent_pass,
            "detail": concurrent_detail,
        })
        if not r_concurrent_pass and all_passed:
            all_passed = False
            rejection_reason = concurrent_reject
        exposure = self._get_existing_symbol_exposure(
            symbol, candidate, price, client=client, live_pending_orders=live_pending_orders
        )
        existing_symbol_value = exposure["existing_symbol_value"]
        existing_symbol_risk = exposure["existing_symbol_risk"]
        if audit_broker_held_val > float(exposure.get("held_value", 0.0)):
            existing_symbol_value = round(float(exposure.get("pending_buy_value", 0.0)) + audit_broker_held_val, 2)
        if audit_held_pos_qty > 0 and (
            float(exposure.get("held_risk", 0.0)) <= 0.0
            or audit_broker_held_val > float(exposure.get("held_value", 0.0))
        ):
            try:
                with self._get_connection() as conn:
                    last_buy = conn.execute(
                        """
                        SELECT entry_price, stop_loss_price
                        FROM paper_orders
                        WHERE UPPER(TRIM(symbol)) = ? AND order_side = 'BUY' AND status = 'FILLED'
                        ORDER BY id DESC LIMIT 1
                        """,
                        (norm_symbol,),
                    ).fetchone()
                if last_buy and float(last_buy["stop_loss_price"] or 0.0) > 0:
                    sl_px = float(last_buy["stop_loss_price"])
                    ref_px = max(float(last_buy["entry_price"] or 0.0), price)
                    broker_held_risk = round(max(0.0, ref_px - sl_px) * audit_held_pos_qty, 2)
                    existing_symbol_risk = round(float(exposure.get("pending_buy_risk", 0.0)) + broker_held_risk, 2)
            except Exception as exc:
                logger.warning("Error computing broker-held risk during Danial audit for %s: %s", symbol, exc)
        order_value = round(price * raw_quantity, 2)
        combined_symbol_value = round(existing_symbol_value + order_value, 2)
        max_symbol_exposure = round(account_equity * max_pos_pct, 2)
        r_symbol_cap_pass = (raw_quantity > 0) and (combined_symbol_value <= max_symbol_exposure)

        order_risk = round(raw_quantity * max(0.0, price - stop_loss), 2)
        combined_symbol_risk = round(existing_symbol_risk + order_risk, 2)
        combined_risk_pct = (combined_symbol_risk / account_equity * 100.0) if account_equity > 0 else 100.0
        r_combined_risk_pass = round(combined_risk_pct, 4) <= max_allowed_risk_pct

        rule_checks.append({
            "rule": f"Single-Counter {max_pos_pct_label}% Cap (Combined Exposure)",
            "passed": r_symbol_cap_pass,
            "detail": (
                f"Combined ${combined_symbol_value:,.2f} <= {max_pos_pct_label}% cap ${max_symbol_exposure:,.2f}"
                if r_symbol_cap_pass
                else f"Combined ${combined_symbol_value:,.2f} (existing ${existing_symbol_value:,.2f} + order ${order_value:,.2f}) exceeds {max_pos_pct_label}% cap ${max_symbol_exposure:,.2f}"
            ),
        })
        if not r_symbol_cap_pass and all_passed:
            all_passed = False
            rejection_reason = (
                f"Single-Counter {max_pos_pct_label}% Cap Violation: Combined exposure ${combined_symbol_value:,.2f} "
                f"exceeds {max_pos_pct_label}% of equity (${max_symbol_exposure:,.2f})"
            )

        if allow_scale_in or existing_symbol_value > 0:
            rule_checks.append({
                "rule": f"Combined Symbol Risk <= {max_allowed_risk_pct:.1f}%",
                "passed": r_combined_risk_pass,
                "detail": f"Combined symbol risk {combined_risk_pct:.2f}% (Limit: {max_allowed_risk_pct:.1f}%)",
            })
            if not r_combined_risk_pass and all_passed:
                all_passed = False
                rejection_reason = (
                    f"Combined Symbol Risk Violation: {combined_risk_pct:.2f}% exceeds {max_allowed_risk_pct:.1f}%"
                )

        # Post-Exit Cooldown Gate (HOM-1104 Fix 4)
        cooldown_minutes = int(candidate.get("cooldown_minutes", 60))
        now_utc_ref = now_ny.astimezone(timezone.utc) if now_ny.tzinfo else now_ny.replace(tzinfo=timezone.utc)
        r_cooldown_pass, cooldown_detail = self.check_post_exit_cooldown(
            symbol, now_utc=now_utc_ref, cooldown_minutes=cooldown_minutes
        )
        rule_checks.append({
            "rule": f"Post-Exit Cooldown ({cooldown_minutes}m)",
            "passed": r_cooldown_pass,
            "detail": cooldown_detail,
        })
        if not r_cooldown_pass and all_passed:
            all_passed = False
            rejection_reason = cooldown_detail

        # Fee-Drag & Minimum Notional Gate (HOM-1104 Fix 4)
        tp1_price = float(haziq_res.get("take_profit_price") or round(price + (2.0 * max(0.05, price - stop_loss)), 2))
        fee_gate = MoomooFeeModel.evaluate_fee_drag_gate(
            entry_price=price,
            target_price=tp1_price,
            quantity=raw_quantity,
        )
        r_fee_pass = bool(fee_gate["passed"])
        rule_checks.append({
            "rule": "Fee-Drag & Minimum Notional Gate",
            "passed": r_fee_pass,
            "detail": fee_gate["reason"],
        })
        if not r_fee_pass and all_passed:
            all_passed = False
            rejection_reason = f"Fee-Drag Gate Violation: {fee_gate['reason']}"

        # Dynamic Portfolio Buying Ceiling Control (HOM-439 / Issue #44)
        if new_stock_buying_limit is not None:
            order_value = round(price * raw_quantity, 2)
            r_ceiling_pass = (new_stock_buying_limit > 0) and (raw_quantity > 0) and (order_value <= new_stock_buying_limit)
            rule_checks.append({
                "rule": "Dynamic Portfolio Buying Ceiling",
                "passed": r_ceiling_pass,
                "detail": (
                    f"Order ${order_value:,.2f} <= Available Limit ${new_stock_buying_limit:,.2f}"
                    if r_ceiling_pass
                    else f"Order ${order_value:,.2f} exceeds Available Limit ${new_stock_buying_limit:,.2f} (Portfolio Ceiling Reached)"
                )
            })
            if not r_ceiling_pass and all_passed:
                all_passed = False
                rejection_reason = f"Portfolio Ceiling Violation: Order value ${order_value:,.2f} exceeds remaining buying limit ${new_stock_buying_limit:,.2f}"

        # Pause Mode Control (Pause New Buys): User paused new purchases (analysis & monitoring only)
        is_buying_paused = self.get_pause_buying_status()
        rule_checks.append({
            "rule": "Pause Mode Control (Pause New Buys)",
            "passed": not is_buying_paused,
            "detail": "Active buying permitted" if not is_buying_paused else "New buys PAUSED (Watch Mode: Analysis & Position Monitoring Only)"
        })
        if is_buying_paused and all_passed:
            all_passed = False
            rejection_reason = "REJECT: New buys paused by user (Watch Mode Only)"

        passed_count = sum(1 for rc in rule_checks if rc.get("passed") is True)
        total_count = len(rule_checks)
        order_dict = order.model_dump()
        if raw_quantity <= 0:
            order_dict["quantity"] = 0
        return {
            "agent": "Danial",
            "role": "L3 Risk & Compliance Officer",
            "symbol": symbol,
            "trading_mode": mode,
            "time_in_force": time_in_force,
            "holding_days": holding_days,
            "passed": all_passed,
            "rejection_reason": rejection_reason,
            "client_order_id": client_order_id,
            "order": order_dict,
            "order_request": order_dict,
            "rule_checks": rule_checks,
            "notes": (
                f"[{mode} | {time_in_force}] Danial Risk Audit: {'PASSED ' + f'{passed_count}/{total_count} checks' if all_passed else 'REJECTED - ' + rejection_reason}."
            )
        }

    # =========================================================================
    # Real Paperclip Agent Pipeline Dispatch & Deliberation Recording (HOM-537)
    # =========================================================================
    @staticmethod
    def _is_us_market_hours(now_ny: datetime) -> bool:
        """Returns True if now_ny is within US regular trading session (09:30 - 16:00 NY, Mon-Fri)."""
        if now_ny.weekday() >= 5:
            return False
        hhmm = now_ny.hour * 100 + now_ny.minute
        return 930 <= hhmm < 1600

    @staticmethod
    def _is_l1_dispatch_ok(entry: Any) -> bool:
        """Returns True if a single L1 dispatch response indicates the agent was dispatched/accepted."""
        if not isinstance(entry, dict) or not entry:
            return False
        status = str(entry.get("status") or "").upper()
        if not status:
            return False
        return status not in _DISPATCH_FAILURE_STATUSES

    @staticmethod
    def _format_l1_dispatch_error(dispatch_res: Dict[str, Any]) -> str:
        """Formats concise error detail when L1 dispatch fails."""
        if "error" in dispatch_res:
            return str(dispatch_res["error"])
        parts: List[str] = []
        for key in ("l1_tariq", "l1_nawwar"):
            entry = dispatch_res.get(key)
            if isinstance(entry, dict):
                status = entry.get("status") or "UNKNOWN"
                detail = entry.get("reason") or entry.get("error") or ""
                parts.append(f"{key}={status}" + (f" ({detail})" if detail else ""))
            else:
                parts.append(f"{key}=MISSING")
        return "; ".join(parts)

    def _collect_l2_ready_batch(
        self, conn: sqlite3.Connection, cycle_id: str
    ) -> tuple[List[Dict[str, Any]], str]:
        """Collects all L1_PASSED / L1_SELL_EVALUATED candidates in cycle_id for a single L2 Haziq batch."""
        placeholders = ",".join("?" for _ in _L2_READY_STATUSES)
        rows = conn.execute(
            f"""
            SELECT pc.symbol, pc.flow_type, pc.status,
                   ad.tariq_analysis, ad.nawwar_analysis
            FROM pipeline_candidates pc
            LEFT JOIN agent_deliberations ad
              ON ad.cycle_id = pc.cycle_id AND ad.symbol = pc.symbol
            WHERE pc.cycle_id = ? AND pc.status IN ({placeholders})
            ORDER BY pc.id ASC
            """,
            (cycle_id, *_L2_READY_STATUSES),
        ).fetchall()

        batch: List[Dict[str, Any]] = []
        has_buy = False
        has_sell = False
        for r in rows:
            ft = str(r["flow_type"] or ("SELL" if r["status"] == "L1_SELL_EVALUATED" else "BUY")).upper()
            if ft == "SELL":
                has_sell = True
            else:
                has_buy = True
            try:
                tariq_d = json.loads(r["tariq_analysis"]) if r["tariq_analysis"] else {}
            except (ValueError, TypeError):
                tariq_d = {}
            try:
                nawwar_d = json.loads(r["nawwar_analysis"]) if r["nawwar_analysis"] else {}
            except (ValueError, TypeError):
                nawwar_d = {}
            batch.append({
                "symbol": r["symbol"],
                "flow_type": ft,
                "tariq": tariq_d,
                "nawwar": nawwar_d,
            })

        batch_flow_type = "MIXED" if (has_buy and has_sell) else ("SELL" if has_sell else "BUY")
        return batch, batch_flow_type

    def _is_agent_idle(self, agent_id: str, cycle_id: str) -> bool:
        """Checks remote Paperclip status for an agent; returns False only if actively running/queued."""
        dispatcher = getattr(self, "dispatcher", None)
        if dispatcher is None or not hasattr(dispatcher, "get_agent_status"):
            return True
        try:
            info = dispatcher.get_agent_status(agent_id, cycle_id=cycle_id)
        except Exception as e:
            logger.warning(
                "[AgentPipeline] Failed to check agent=%s status for reconciler cycle=%s: %s",
                agent_id,
                cycle_id,
                e,
            )
            return False
        if not isinstance(info, dict):
            return False
        remote_status = str(info.get("status") or "").lower()
        if not remote_status or remote_status == "unknown":
            return False
        return remote_status not in ACTIVE_REMOTE_STATUSES

    def _is_haziq_idle(self, cycle_id: str) -> bool:
        """Checks remote Paperclip status for Haziq; returns False only if actively running/queued."""
        return self._is_agent_idle(HAZIQ_AGENT_ID, cycle_id)

    def _reconcile_missing_l1_agents(
        self,
        conn: sqlite3.Connection,
        active_cycle_id: str,
        active_created_at: Any,
        age_seconds: float,
        stale_timeout: int,
    ) -> Optional[Dict[str, Any]]:
        """Re-dispatches idle L1 agents that were skipped or stalled on pending L1 candidates."""
        dispatcher = getattr(self, "dispatcher", None)
        if dispatcher is None or not hasattr(dispatcher, "dispatch_l1_agents"):
            return None

        l1_ph = ",".join("?" for _ in _L1_PENDING_STATUSES)
        pending_rows = conn.execute(
            f"""
            SELECT symbol, flow_type, status, candidate_json
            FROM pipeline_candidates
            WHERE cycle_id = ? AND status IN ({l1_ph})
            ORDER BY id ASC
            """,
            (active_cycle_id, *_L1_PENDING_STATUSES),
        ).fetchall()
        if not pending_rows:
            return None

        pending_by_agent: Dict[str, List[Dict[str, Any]]] = {"tariq": [], "nawwar": []}
        for r in pending_rows:
            ft = str(r["flow_type"] or "BUY").upper()
            try:
                cand = json.loads(r["candidate_json"]) if r["candidate_json"] else {}
            except (ValueError, TypeError):
                cand = {}
            if not isinstance(cand, dict) or not cand.get("symbol"):
                cand = {"symbol": r["symbol"], "flow_type": ft}
            st = str(r["status"] or "")
            if st in ("PENDING_L1", "L1_NAWWAR_RECEIVED"):
                pending_by_agent["tariq"].append(cand)
            if st in ("PENDING_L1", "L1_TARIQ_RECEIVED"):
                pending_by_agent["nawwar"].append(cand)

        missing_targets: List[str] = []
        if pending_by_agent["tariq"] and self._is_agent_idle(TARIQ_AGENT_ID, active_cycle_id):
            missing_targets.append("tariq")
        if pending_by_agent["nawwar"] and self._is_agent_idle(NAWWAR_AGENT_ID, active_cycle_id):
            missing_targets.append("nawwar")

        if not missing_targets:
            return None

        reconcile_results: Dict[str, Any] = {}
        for target in missing_targets:
            agent_cands = pending_by_agent[target]
            batch_flow_type = (
                "MIXED"
                if any(str(c.get("flow_type") or "BUY").upper() == "SELL" for c in agent_cands)
                and any(str(c.get("flow_type") or "BUY").upper() != "SELL" for c in agent_cands)
                else ("SELL" if all(str(c.get("flow_type") or "BUY").upper() == "SELL" for c in agent_cands) else "BUY")
            )
            logger.info(
                "[AgentPipeline] Reconciler re-triggering L1 (%s) for cycle %s (%d symbols, flow=%s).",
                target,
                active_cycle_id,
                len(agent_cands),
                batch_flow_type,
            )
            reconcile_results[target] = dispatcher.dispatch_l1_agents(
                agent_cands,
                cycle_id=active_cycle_id,
                flow_type=batch_flow_type,
                target_agents=[target],
            )
        return {
            "status": "CYCLE_PENDING_SKIPPED",
            "active_cycle_id": active_cycle_id,
            "active_cycle_created_at": active_created_at,
            "age_seconds": round(age_seconds, 1),
            "stale_timeout_seconds": stale_timeout,
            "reconciled_l1_agents": missing_targets,
            "reconcile_result": reconcile_results,
            "message": (
                f"Previous cycle {active_cycle_id} had stalled L1 candidates; "
                f"re-triggered {','.join(missing_targets)}."
            ),
            "candidates_dispatched": 0,
        }

    def dispatch_pipeline_cycle(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
        trading_mode: Optional[str] = None,
        include_active_positions: bool = True,
        force_market_hours: bool = False,
        wake_agents: bool = True
    ) -> Dict[str, Any]:
        """
        Dispatches Buying (watchlist) and Selling (held positions) candidates to real Paperclip agents:
        - Buying flow: L0 Screener -> L1 (Tariq & Nawwar) -> L2 (Haziq) -> L3 (Danial) -> L4 BUY.
        - Selling flow: Held positions -> L1 (Tariq & Nawwar) -> L2 (Haziq: HOLD vs EXIT_REQUEST) -> L4 SELL.
        Papertrade vs Real differs only at L4 OpenD broker execution (TrdEnv.SIMULATE vs TrdEnv.REAL).
        """
        start_ns = time_mod.monotonic_ns()
        if not self.get_trading_enabled_status():
            logger.info("[AgentPipeline] Trading is disabled (trading_enabled=False). Skipping pipeline dispatch.")
            return {
                "status": "TRADING_DISABLED",
                "trading_enabled": False,
                "message": "Trading is disabled in Settings. All L0-L4 buy and sell activities are halted.",
                "candidates_dispatched": 0,
            }

        now_ny = datetime.now(NY_TZ)
        if not force_market_hours:
            is_open, off_reason = self.is_us_regular_trading_hours(now_ny=now_ny, check_broker_status=True)
            if not is_open:
                logger.info(
                    "[AgentPipeline] Outside US market hours (%s NY): %s. Skipping pipeline dispatch.",
                    now_ny.strftime("%H:%M"),
                    off_reason,
                )
                return {
                    "status": "MARKET_CLOSED",
                    "message": f"Market closed: {off_reason}",
                    "candidates_dispatched": 0,
                }

        with self._pipeline_lock:
            if self._is_running:
                logger.info("[AgentPipeline] Pipeline dispatch already in-flight; rejecting duplicate trigger.")
                return {
                    "status": "IN_PROGRESS_SKIPPED",
                    "message": "Agent pipeline dispatch already in progress",
                    "in_flight": True
                }
            self._is_running = True

        try:
            return self._execute_dispatch_pipeline_cycle_body(
                candidates=candidates,
                trading_mode=trading_mode,
                include_active_positions=include_active_positions,
                wake_agents=wake_agents,
                now_ny=now_ny,
            )
        finally:
            with self._pipeline_lock:
                self._is_running = False

    def reconcile_active_cycle(
        self,
        now_utc: Optional[datetime] = None,
        cooldown_seconds: float = 15.0,
    ) -> Dict[str, Any]:
        """Reconciles stalled active cycle under _pipeline_lock with cooldown protection."""
        current_now = now_utc or datetime.now(timezone.utc)
        if current_now.tzinfo is None:
            current_now = current_now.replace(tzinfo=timezone.utc)
        else:
            current_now = current_now.astimezone(timezone.utc)

        if isinstance(cooldown_seconds, bool):
            safe_cooldown = 15.0
        else:
            try:
                parsed_cd = float(cooldown_seconds)
                safe_cooldown = parsed_cd if (math.isfinite(parsed_cd) and parsed_cd >= 0.0) else 15.0
            except (ValueError, TypeError):
                safe_cooldown = 15.0

        with self._pipeline_lock:
            if self._is_running:
                return {
                    "status": "IN_PROGRESS_SKIPPED",
                    "message": "Agent pipeline dispatch/reconciliation already in progress",
                    "in_flight": True,
                }
            if self._last_reconcile_at is not None:
                elapsed = (current_now - self._last_reconcile_at).total_seconds()
                if 0.0 <= elapsed < safe_cooldown:
                    return {
                        "status": "COOLDOWN_SKIPPED",
                        "active_cycle_pending": self._last_active_cycle_pending,
                        "elapsed_seconds": round(elapsed, 2),
                        "cooldown_seconds": safe_cooldown,
                    }
            self._is_running = True
            self._last_reconcile_at = current_now

        succeeded = False
        has_active = False
        try:
            active_res = self._check_or_expire_active_cycle(current_now)
            succeeded = True
            if active_res is not None:
                has_active = True
                return active_res
            return {"status": "NO_ACTIVE_CYCLE", "active_cycle_pending": False}
        finally:
            with self._pipeline_lock:
                if succeeded:
                    self._last_active_cycle_pending = has_active
                self._is_running = False

    def _check_or_expire_active_cycle(self, now_utc: datetime) -> Optional[Dict[str, Any]]:
        """
        Prevents 60s dispatch spam: skips creating a new DISPATCHED_TO_PAPERCLIP cycle
        while a previous cycle is still DISPATCHED_TO_PAPERCLIP, unless it has exceeded
        AGENT_CYCLE_STALE_TIMEOUT_SECONDS (in which case it is marked STALE_TIMEOUT).
        """
        stale_timeout = getattr(BridgeConfig, "AGENT_CYCLE_STALE_TIMEOUT_SECONDS", 1800)
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT cycle_id, created_at FROM simulation_cycles WHERE status = 'DISPATCHED_TO_PAPERCLIP' ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None

            active_cycle_id = row["cycle_id"]
            active_created_at = row["created_at"]
            age_seconds: Optional[float] = None
            try:
                created_dt = datetime.fromisoformat(str(active_created_at).replace("Z", "+00:00"))
                if created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=timezone.utc)
                age_seconds = max(0.0, (now_utc - created_dt).total_seconds())
            except Exception:
                age_seconds = None

            if age_seconds is not None and age_seconds < stale_timeout:
                cand_total_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM pipeline_candidates WHERE cycle_id = ?",
                    (active_cycle_id,),
                ).fetchone()
                cand_total = int(cand_total_row["cnt"]) if cand_total_row else 0

                if cand_total > 0:
                    non_term_ph = ",".join("?" for _ in _NON_TERMINAL_CANDIDATE_STATUSES)
                    non_term_row = conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM pipeline_candidates WHERE cycle_id = ? AND status IN ({non_term_ph})",
                        (active_cycle_id, *_NON_TERMINAL_CANDIDATE_STATUSES),
                    ).fetchone()
                    if non_term_row and int(non_term_row["cnt"]) == 0:
                        logger.info(
                            "[AgentPipeline] Active cycle %s has all %d candidates in terminal state; marking COMPLETED.",
                            active_cycle_id,
                            cand_total,
                        )
                        conn.execute(
                            "UPDATE simulation_cycles SET status = 'COMPLETED' WHERE cycle_id = ? AND status = 'DISPATCHED_TO_PAPERCLIP'",
                            (active_cycle_id,),
                        )
                        conn.commit()
                        return None

                    l1_ph = ",".join("?" for _ in _L1_PENDING_STATUSES)
                    l1_rem_row = conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM pipeline_candidates WHERE cycle_id = ? AND status IN ({l1_ph})",
                        (active_cycle_id, *_L1_PENDING_STATUSES),
                    ).fetchone()
                    if l1_rem_row and int(l1_rem_row["cnt"]) == 0:
                        l2_batch, batch_flow_type = self._collect_l2_ready_batch(conn, active_cycle_id)
                        if l2_batch and getattr(self, "dispatcher", None) and self._is_haziq_idle(active_cycle_id):
                            logger.info(
                                "[AgentPipeline] Reconciler re-triggering L2 Haziq handoff for cycle %s (%d symbols, flow=%s).",
                                active_cycle_id,
                                len(l2_batch),
                                batch_flow_type,
                            )
                            reconcile_res = self.dispatcher.aggregate_and_wake_haziq(
                                l2_batch,
                                cycle_id=active_cycle_id,
                                flow_type=batch_flow_type,
                            )
                            return {
                                "status": "CYCLE_PENDING_SKIPPED",
                                "active_cycle_id": active_cycle_id,
                                "active_cycle_created_at": active_created_at,
                                "age_seconds": round(age_seconds, 1),
                                "stale_timeout_seconds": stale_timeout,
                                "reconciled_l2_handoff": True,
                                "reconcile_result": reconcile_res,
                                "message": (
                                    f"Previous cycle {active_cycle_id} had stalled L2 candidates; "
                                    f"re-triggered Haziq handoff for {len(l2_batch)} symbol(s)."
                                ),
                                "candidates_dispatched": 0,
                            }
                        l3_row = conn.execute(
                            """
                            SELECT pc.symbol, pc.candidate_json, ad.haziq_synthesis
                            FROM pipeline_candidates pc
                            LEFT JOIN agent_deliberations ad
                              ON ad.cycle_id = pc.cycle_id AND ad.symbol = pc.symbol
                            WHERE pc.cycle_id = ? AND pc.status = 'L2_PASSED'
                            ORDER BY pc.id ASC LIMIT 1
                            """,
                            (active_cycle_id,),
                        ).fetchone()
                        if (
                            l3_row
                            and getattr(self, "dispatcher", None)
                            and hasattr(self.dispatcher, "haziq_wake_danial")
                            and self._is_agent_idle(DANIAL_AGENT_ID, active_cycle_id)
                        ):
                            try:
                                l3_cand = json.loads(l3_row["candidate_json"]) if l3_row["candidate_json"] else {"symbol": l3_row["symbol"]}
                            except (ValueError, TypeError):
                                l3_cand = {"symbol": l3_row["symbol"]}
                            try:
                                l3_haziq = json.loads(l3_row["haziq_synthesis"]) if l3_row["haziq_synthesis"] else {}
                            except (ValueError, TypeError):
                                l3_haziq = {}
                            logger.info(
                                "[AgentPipeline] Reconciler re-triggering L3 Danial handoff for cycle %s symbol=%s.",
                                active_cycle_id,
                                l3_row["symbol"],
                            )
                            l3_res = self.dispatcher.haziq_wake_danial(
                                {"symbol": l3_row["symbol"], "candidate": l3_cand, "haziq": l3_haziq},
                                cycle_id=active_cycle_id,
                            )
                            return {
                                "status": "CYCLE_PENDING_SKIPPED",
                                "active_cycle_id": active_cycle_id,
                                "active_cycle_created_at": active_created_at,
                                "age_seconds": round(age_seconds, 1),
                                "stale_timeout_seconds": stale_timeout,
                                "reconciled_l3_handoff": True,
                                "reconcile_result": l3_res,
                                "message": (
                                    f"Previous cycle {active_cycle_id} had pending L3 candidate {l3_row['symbol']}; "
                                    f"re-triggered Danial handoff."
                                ),
                                "candidates_dispatched": 0,
                            }
                    elif l1_rem_row and int(l1_rem_row["cnt"]) > 0:
                        l1_reconcile = self._reconcile_missing_l1_agents(
                            conn=conn,
                            active_cycle_id=active_cycle_id,
                            active_created_at=active_created_at,
                            age_seconds=age_seconds,
                            stale_timeout=stale_timeout,
                        )
                        if l1_reconcile is not None:
                            return l1_reconcile

                logger.info(
                    "[AgentPipeline] Active cycle %s is still DISPATCHED_TO_PAPERCLIP (age=%.1fs < %ds). Skipping new dispatch.",
                    active_cycle_id,
                    age_seconds,
                    stale_timeout,
                )
                return {
                    "status": "CYCLE_PENDING_SKIPPED",
                    "active_cycle_id": active_cycle_id,
                    "active_cycle_created_at": active_created_at,
                    "age_seconds": round(age_seconds, 1),
                    "stale_timeout_seconds": stale_timeout,
                    "message": (
                        f"Previous cycle {active_cycle_id} is still DISPATCHED_TO_PAPERCLIP "
                        f"({int(age_seconds)}s old). Skipping new dispatch."
                    ),
                    "candidates_dispatched": 0,
                }

            logger.warning(
                "[AgentPipeline] Marking stale DISPATCHED_TO_PAPERCLIP cycle %s as STALE_TIMEOUT (age=%s, timeout=%ds).",
                active_cycle_id,
                f"{int(age_seconds)}s" if age_seconds is not None else "unknown",
                stale_timeout,
            )
            conn.execute(
                "UPDATE simulation_cycles SET status = 'STALE_TIMEOUT' WHERE status = 'DISPATCHED_TO_PAPERCLIP'",
            )
            conn.commit()
            return None

    def _execute_dispatch_pipeline_cycle_body(
        self,
        candidates: Optional[List[Dict[str, Any]]] = None,
        trading_mode: Optional[str] = None,
        include_active_positions: bool = True,
        wake_agents: bool = True,
        now_ny: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        mode = _resolve_effective_mode(trading_mode)
        now_utc = datetime.now(timezone.utc)
        now_ny = now_ny or datetime.now(NY_TZ)
        now_ny = now_ny.replace(tzinfo=NY_TZ) if now_ny.tzinfo is None else now_ny.astimezone(NY_TZ)

        pending_skip = self._check_or_expire_active_cycle(now_utc)
        if pending_skip is not None:
            return pending_skip

        cycle_id = f"CYC-{now_utc.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        is_buying_paused = self.get_pause_buying_status()

        client = self.moomoo_client or get_moomoo_client()
        if hasattr(client, "connect") and not client.is_connected():
            client.connect()
        trade_date = now_ny.strftime("%Y-%m-%d")
        broker_equity = client.get_account_equity()
        if broker_equity is not None and float(broker_equity) > 0:
            try:
                self.hard_rules_engine.ensure_daily_baseline(trade_date, float(broker_equity))
                self.hard_rules_engine.update_current_equity(trade_date, float(broker_equity))
            except Exception as bl_err:
                logger.warning("[DailyBaseline] Failed to sync daily_baseline for %s: %s", trade_date, bl_err)
        baseline_equity = self.hard_rules_engine.get_verified_equity(trade_date, fallback=None)
        raw_equity = broker_equity or baseline_equity or 100000.0

        max_buying_power = self.get_max_buying_power_limit()
        account_equity = min(raw_equity, max_buying_power) if max_buying_power and max_buying_power > 0 else raw_equity

        connected_positions = client.query_positions() if client.is_connected() else []
        active_broker_positions = connected_positions if include_active_positions else []
        ceiling_info = self.calculate_dynamic_buying_limit(
            active_positions=connected_positions,
            max_buying_power=max_buying_power,
        )
        new_stock_buying_limit = ceiling_info["new_stock_buying_limit"]

        held_positions_dict: Dict[str, Dict[str, Any]] = {}
        for b_pos in active_broker_positions:
            b_code = str(b_pos.get("code", "")).strip()
            b_qty = int(b_pos.get("qty", 0))
            if b_qty != 0 and b_code:
                held_positions_dict[b_code] = b_pos

        cycle_candidates: List[Dict[str, Any]] = []
        watchlist_candidates_count = 0
        monitored_positions_count = sum(
            1 for p in held_positions_dict.values() if self._is_tradable_position(p)
        )
        allow_scale_in_enabled = self.get_allow_scale_in_status()
        min_rvol_threshold = BridgeConfig.get_min_rvol()
        buy_window_deferred = False
        buy_window_retry_at: Optional[str] = None

        if candidates is None:
            raw_watchlist = self.load_watchlist_candidates(max_candidates=None)
            watchlist_candidates_count = len(raw_watchlist)
            seen_symbols = set()

            buy_window_open = True
            if not is_buying_paused and mode == "DAY" and raw_watchlist:
                try:
                    session_schedule = self.get_us_session_schedule(now_ny=now_ny)
                except Exception as sched_err:
                    logger.warning(
                        "[Dispatcher] Could not resolve US session schedule for pre-L1 DAY BUY gate: %s",
                        sched_err,
                    )
                    session_schedule = build_unavailable_schedule(now_ny.date())
                cfg_entry_start, cfg_entry_cutoff = BridgeConfig.get_entry_window()
                window_meta = resolve_rule6_window(
                    session_schedule=session_schedule,
                    trading_mode=mode,
                    is_sell=False,
                    check_date=now_ny.date(),
                    entry_start=cfg_entry_start,
                    entry_cutoff=cfg_entry_cutoff,
                )
                win_start = window_meta.get("start")
                win_cutoff = window_meta.get("cutoff")
                if (
                    window_meta.get("is_open")
                    and win_start is not None
                    and win_cutoff is not None
                    and win_start <= now_ny.time() < win_cutoff
                ):
                    buy_window_open = True
                else:
                    buy_window_open = False
                    if window_meta.get("is_open") and win_start is not None and now_ny.time() < win_start:
                        buy_window_deferred = True
                        buy_window_retry_at = (
                            datetime.combine(now_ny.date(), win_start, tzinfo=NY_TZ)
                            .astimezone(timezone.utc)
                            .isoformat()
                        )
                    logger.info(
                        "[Dispatcher] Skipping automatic DAY BUY watchlist dispatch outside Rule 6 window (%s NY, label=%s, reason=%s, deferred=%s).",
                        now_ny.strftime("%H:%M:%S"),
                        window_meta.get("label"),
                        window_meta.get("reason"),
                        buy_window_deferred,
                    )

            if not is_buying_paused and buy_window_open:
                filtered_watchlist, skipped_cooldown = self._filter_watchlist_changes(raw_watchlist, now_utc)
                logger.info(
                    "[Dispatcher] Watchlist change filter: total=%d kept=%d skipped_cooldown=%d",
                    watchlist_candidates_count,
                    len(filtered_watchlist),
                    skipped_cooldown,
                )
                for cand in filtered_watchlist:
                    sym = str(cand.get("symbol", "")).strip()
                    if not sym:
                        continue
                    # Enforce fail-closed rvol_15m >= min_rvol gate on DAY BUY entries.
                    if mode == "DAY":
                        raw_rvol = cand.get("rvol_15m")
                        if raw_rvol is None:
                            logger.warning(
                                "[Dispatcher] Blocking DAY BUY candidate %s: rvol_15m missing (min_rvol=%.2f).",
                                sym, min_rvol_threshold,
                            )
                            continue
                        try:
                            cand_rvol = float(raw_rvol)
                        except (TypeError, ValueError):
                            logger.warning(
                                "[Dispatcher] Blocking DAY BUY candidate %s: invalid rvol_15m=%r (min_rvol=%.2f).",
                                sym, raw_rvol, min_rvol_threshold,
                            )
                            continue
                        if not math.isfinite(cand_rvol) or cand_rvol < min_rvol_threshold:
                            logger.warning(
                                "[Dispatcher] Blocking DAY BUY candidate %s: rvol_15m=%.2f < min_rvol=%.2f (or non-finite).",
                                sym, cand_rvol, min_rvol_threshold,
                            )
                            continue
                    seen_symbols.add(sym)
                    cand_copy = dict(cand)
                    cand_copy["trading_mode"] = mode
                    cand_copy["flow_type"] = "BUY"
                    cand_copy["account_equity"] = account_equity
                    cand_copy["new_stock_buying_limit"] = new_stock_buying_limit
                    if sym in held_positions_dict:
                        b_pos = held_positions_dict[sym]
                        live_price, b_cost, b_nominal = _extract_position_prices(b_pos)
                        cand_copy["is_held"] = True
                        cand_copy["held_qty"] = int(b_pos.get("qty", 0))
                        cand_copy["can_sell_qty"] = b_pos.get("can_sell_qty")
                        cand_copy["is_delisted"] = bool(b_pos.get("is_delisted"))
                        cand_copy["is_tradable"] = b_pos.get("is_tradable", True)
                        cand_copy["sec_status"] = b_pos.get("sec_status")
                        cand_copy["cost_price"] = b_cost
                        cand_copy["nominal_price"] = b_nominal
                        if not cand_copy.get("price") or float(cand_copy.get("price") or 0.0) <= 0:
                            cand_copy["price"] = live_price
                        cand_copy["allow_scale_in"] = allow_scale_in_enabled
                    else:
                        cand_copy["is_held"] = False
                    cycle_candidates.append(cand_copy)

            if include_active_positions:
                for b_code, b_pos in held_positions_dict.items():
                    if b_code not in seen_symbols:
                        b_qty = int(b_pos.get("qty", 0))
                        b_exit_side = "BUY" if b_qty < 0 else "SELL"
                        allowed, skip_reason, b_can_sell = _assess_position_sellability(
                            b_pos, exit_side=b_exit_side, client=client
                        )
                        if not allowed:
                            logger.info(
                                "[AgentPipeline] Skipping %s SELL/monitoring candidate: %s",
                                b_code, skip_reason,
                            )
                            continue
                        live_price, b_cost, b_nominal = _extract_position_prices(b_pos)
                        cycle_candidates.append({
                            "symbol": b_code,
                            "price": live_price,
                            "cost_price": b_cost,
                            "nominal_price": b_nominal,
                            "is_held": True,
                            "held_qty": b_qty,
                            "can_sell_qty": b_can_sell,
                            "is_delisted": bool(b_pos.get("is_delisted")),
                            "is_tradable": b_pos.get("is_tradable", True),
                            "sec_status": b_pos.get("sec_status"),
                            "trading_mode": mode,
                            "is_monitoring_only": True,
                            "flow_type": "SELL",
                            "account_equity": account_equity,
                        })
        else:
            for cand in candidates:
                sym = str(cand.get("symbol", "")).strip()
                if not sym:
                    continue
                cand_copy = dict(cand)
                cand_copy.setdefault("trading_mode", mode)
                cand_copy.setdefault("account_equity", account_equity)
                cand_copy.setdefault("new_stock_buying_limit", new_stock_buying_limit)
                is_sell = bool(cand_copy.get("is_held")) and not bool(cand_copy.get("allow_scale_in"))
                if is_buying_paused and not is_sell:
                    continue
                if is_sell:
                    b_pos = held_positions_dict.get(sym, cand_copy)
                    b_qty = int(b_pos.get("qty", cand_copy.get("held_qty", 1)) or 1)
                    b_exit_side = "BUY" if b_qty < 0 else "SELL"
                    allowed, skip_reason, b_can_sell = _assess_position_sellability(
                        b_pos, exit_side=b_exit_side, client=client
                    )
                    if not allowed:
                        logger.info(
                            "[AgentPipeline] Skipping explicit %s SELL candidate: %s",
                            sym, skip_reason,
                        )
                        continue
                    if "can_sell_qty" not in cand_copy and b_can_sell is not None:
                        cand_copy["can_sell_qty"] = b_can_sell
                cand_copy["flow_type"] = "SELL" if is_sell else "BUY"
                cycle_candidates.append(cand_copy)
            watchlist_candidates_count = len([c for c in cycle_candidates if c.get("flow_type") == "BUY"])
            monitored_positions_count = len([c for c in cycle_candidates if c.get("flow_type") == "SELL"]) or len(held_positions_dict)

        if not cycle_candidates:
            logger.info(
                "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] SKIPPED_NO_CANDIDATES %s is_buying_paused=%s watchlist_count=%d",
                format_log_context(run_id=cycle_id, ticker="N/A"),
                is_buying_paused,
                watchlist_candidates_count,
            )
            no_cand_payload: Dict[str, Any] = {
                "cycle_id": cycle_id,
                "created_at": now_utc.isoformat(),
                "status": "NO_CANDIDATES",
                "is_buying_paused": is_buying_paused,
                "watchlist_candidates_count": watchlist_candidates_count,
                "monitored_positions_count": monitored_positions_count,
                "candidates_dispatched": 0,
                "candidates": [],
                "buy_window_deferred": buy_window_deferred,
            }
            if buy_window_retry_at is not None:
                no_cand_payload["buy_window_retry_at"] = buy_window_retry_at
            return no_cand_payload

        buy_cands = [c for c in cycle_candidates if c.get("flow_type") == "BUY"]
        sell_cands = [c for c in cycle_candidates if c.get("flow_type") == "SELL"]
        flow_type = "MIXED" if (buy_cands and sell_cands) else ("SELL" if sell_cands else "BUY")

        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO simulation_cycles (
                    cycle_id, created_at, status, total_candidates,
                    passed_l1, passed_l2, passed_l3, orders_placed, trading_mode,
                    watchlist_candidates, monitored_positions, is_buying_paused
                ) VALUES (?, ?, ?, ?, 0, 0, 0, 0, ?, ?, ?, ?)
            """, (
                cycle_id,
                now_utc.isoformat(),
                "DISPATCHED_TO_PAPERCLIP",
                len(cycle_candidates),
                mode,
                watchlist_candidates_count,
                monitored_positions_count,
                1 if is_buying_paused else 0,
            ))
            for cand in cycle_candidates:
                conn.execute("""
                    INSERT OR REPLACE INTO pipeline_candidates (
                        cycle_id, symbol, flow_type, candidate_json, status, created_at
                    ) VALUES (?, ?, ?, ?, 'PENDING_L1', ?)
                """, (
                    cycle_id,
                    cand["symbol"],
                    cand.get("flow_type", "BUY"),
                    json.dumps(cand),
                    now_utc.isoformat(),
                ))
            conn.commit()

        dispatch_res: Dict[str, Any] = {"skipped": True}
        cycle_status = "DISPATCHED_TO_PAPERCLIP"
        dispatch_error: Optional[str] = None
        ticker_label = ",".join(str(c.get("symbol", "")).strip() for c in cycle_candidates if c.get("symbol")) or "N/A"
        if is_buying_paused:
            logger.info(
                "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] SKIPPED_PAUSE_BUYING %s watchlist_skipped=%d monitored_positions=%d",
                format_log_context(run_id=cycle_id, ticker=ticker_label),
                watchlist_candidates_count,
                monitored_positions_count,
            )
        if wake_agents and getattr(self, "dispatcher", None):
            try:
                dispatch_res = self.dispatcher.dispatch_l1_agents(
                    cycle_candidates,
                    cycle_id=cycle_id,
                    flow_type=flow_type,
                )
            except Exception as e:
                logger.error(
                    "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] FAILURE %s action=dispatch_l1_agents error=%s",
                    format_log_context(run_id=cycle_id, ticker=ticker_label),
                    e,
                )
                dispatch_res = {"error": str(e)}

            if not isinstance(dispatch_res, dict):
                dispatch_res = {"error": f"Unexpected dispatch result type: {type(dispatch_res).__name__}"}

            has_exception = "error" in dispatch_res
            tariq_entry = dispatch_res.get("l1_tariq")
            nawwar_entry = dispatch_res.get("l1_nawwar")
            tariq_ok = self._is_l1_dispatch_ok(tariq_entry)
            nawwar_ok = self._is_l1_dispatch_ok(nawwar_entry)
            busy_statuses = ("SKIPPED_RUNNING", "IN_PROGRESS_SKIPPED")
            both_busy_skipped = (
                not has_exception
                and isinstance(tariq_entry, dict)
                and isinstance(nawwar_entry, dict)
                and str(tariq_entry.get("status") or "").upper() in busy_statuses
                and str(nawwar_entry.get("status") or "").upper() in busy_statuses
            )
            if both_busy_skipped:
                logger.info(
                    "[AgentPipeline] Both L1 agents busy on cycle %s; keeping DISPATCHED_TO_PAPERCLIP for L1 reconciler.",
                    cycle_id,
                )
            elif has_exception or (not tariq_ok and not nawwar_ok):
                cycle_status = "DISPATCH_FAILED"
                dispatch_error = self._format_l1_dispatch_error(dispatch_res)
                logger.error(
                    "[AgentPipeline] Cycle %s transitioned to DISPATCH_FAILED: %s",
                    cycle_id,
                    dispatch_error,
                )
                with self._get_connection() as conn:
                    conn.execute(
                        "UPDATE simulation_cycles SET status = 'DISPATCH_FAILED', dispatch_error = ? WHERE cycle_id = ?",
                        (dispatch_error, cycle_id),
                    )
                    conn.commit()
        else:
            logger.info(
                "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] SKIPPED_WAKE_DISABLED %s wake_agents=%s",
                format_log_context(run_id=cycle_id, ticker=ticker_label),
                wake_agents,
            )

        if cycle_status == "DISPATCHED_TO_PAPERCLIP" and candidates is None and buy_cands and not is_buying_paused:
            self._record_watchlist_dispatch(buy_cands, now_utc)

        result_payload: Dict[str, Any] = {
            "cycle_id": cycle_id,
            "created_at": now_utc.isoformat(),
            "status": cycle_status,
            "flow_type": flow_type,
            "account_equity": account_equity,
            "new_stock_buying_limit": new_stock_buying_limit,
            "is_buying_paused": is_buying_paused,
            "watchlist_candidates_count": watchlist_candidates_count,
            "monitored_positions_count": monitored_positions_count,
            "candidates_dispatched": len(cycle_candidates),
            "candidates": cycle_candidates,
            "dispatch": dispatch_res,
            "buy_window_deferred": buy_window_deferred,
        }
        if buy_window_retry_at is not None:
            result_payload["buy_window_retry_at"] = buy_window_retry_at
        if dispatch_error is not None:
            result_payload["dispatch_error"] = dispatch_error
        return result_payload

    def get_pending_candidates(
        self,
        cycle_id: Optional[str] = None,
        flow_type: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Returns pending Buying/Selling candidates for real Paperclip agents to evaluate."""
        with self._get_connection() as conn:
            target_cycle_id = cycle_id
            if not target_cycle_id:
                row = conn.execute("SELECT cycle_id FROM pipeline_candidates ORDER BY id DESC LIMIT 1").fetchone()
                target_cycle_id = row["cycle_id"] if row else None

            if not target_cycle_id:
                return {"status": "OK", "cycle_id": None, "count": 0, "candidates": []}

            query = "SELECT cycle_id, symbol, flow_type, candidate_json, status, created_at FROM pipeline_candidates WHERE cycle_id = ?"
            params: List[Any] = [target_cycle_id]
            if flow_type:
                query += " AND flow_type = ?"
                params.append(flow_type.upper())
            if status_filter:
                query += " AND status = ?"
                params.append(status_filter.upper())
            query += " ORDER BY id ASC"

            rows = conn.execute(query, tuple(params)).fetchall()
            items = []
            for r in rows:
                cand = json.loads(r["candidate_json"])
                cand["cycle_id"] = r["cycle_id"]
                cand["flow_type"] = r["flow_type"]
                cand["pipeline_status"] = r["status"]
                items.append(cand)
            return {
                "status": "OK",
                "cycle_id": target_cycle_id,
                "count": len(items),
                "candidates": items,
            }

    def _submit_approved_buy_order(
        self,
        cycle_id: str,
        symbol: str,
        order_req_data: Dict[str, Any],
        take_profit_price: float,
        candidate: Dict[str, Any],
        mode: str,
        tariq_analysis: Optional[Dict[str, Any]] = None,
        nawwar_analysis: Optional[Dict[str, Any]] = None,
        candidate_created_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Executes an approved L4 BUY order to OpenD (SIMULATE or REAL) and persists to paper_orders."""
        start_ns = time_mod.monotonic_ns()
        now_utc = datetime.now(timezone.utc)
        client = self.moomoo_client or get_moomoo_client()
        if hasattr(client, "connect") and not client.is_connected():
            client.connect()

        client_order_id = order_req_data.get("client_order_id") or f"ORDER-{uuid.uuid4().hex[:8]}"
        opend_status = client.get_connection_status() if hasattr(client, "get_connection_status") else "UNKNOWN"
        order_req_payload = {k: v for k, v in order_req_data.items() if k != "take_profit_price"}

        def _reject_guardrail(reason: str) -> Dict[str, Any]:
            logger.warning("Approved BUY order for %s blocked by backend guardrail: %s", symbol, reason)
            return {
                "success": False,
                "order_id": None,
                "client_order_id": client_order_id,
                "symbol": symbol,
                "quantity": order_req_data.get("quantity", 0),
                "entry_price": order_req_data.get("entry_price", 0.0),
                "status": "REJECTED",
                "opend_status": opend_status,
                "message": reason,
            }

        try:
            order_req_obj = OrderRequest(**order_req_payload)
        except Exception as exc:
            return _reject_guardrail(f"INVALID_ORDER_REQUEST: {exc}")

        # Fail-closed backend guardrails for Paperclip-approved BUY orders (#122):
        # 1) HardRulesEngine.validate_all() (incl. Rule 6 OpenD session cutoff, ADV20, price, risk, cap, PDT)
        now_ny = datetime.now(NY_TZ)
        if now_ny.tzinfo is None:
            now_ny = now_ny.replace(tzinfo=NY_TZ)
        else:
            now_ny = now_ny.astimezone(NY_TZ)
        trade_date = now_ny.strftime("%Y-%m-%d")

        allocated_equity = None
        try:
            allocated_equity = self.get_max_buying_power_limit()
        except Exception:
            allocated_equity = None
        raw_equity = candidate.get("account_equity") or allocated_equity or 0.0
        try:
            account_equity = float(raw_equity)
        except (ValueError, TypeError):
            account_equity = 0.0
        if account_equity <= 0:
            return _reject_guardrail("HARD_RULE_VIOLATION (EQUITY_UNVERIFIED): Account equity cannot be verified.")

        effective_equity = min(account_equity, float(allocated_equity)) if (allocated_equity and allocated_equity > 0) else account_equity
        market_data_cache: Optional[Dict[str, Any]] = None
        if candidate.get("adv_20") is not None:
            try:
                market_data_cache = {symbol: {"adv_20": float(candidate["adv_20"])}}
            except (ValueError, TypeError):
                market_data_cache = None
        if not market_data_cache:
            try:
                watchlist_path = getattr(BridgeConfig, "WATCHLIST_PATH", None)
                if watchlist_path and Path(watchlist_path).exists():
                    with open(watchlist_path, "r", encoding="utf-8") as wf:
                        wl_data = json.load(wf)
                    if isinstance(wl_data, dict):
                        items = wl_data.get("watchlist") or wl_data.get("candidates")
                    else:
                        items = wl_data
                    if isinstance(items, list):
                        market_data_cache = {
                            str(it.get("symbol", "")).strip(): it
                            for it in items
                            if isinstance(it, dict) and it.get("symbol")
                        }
            except Exception:
                market_data_cache = None

        broker_equity: Optional[float] = None
        if hasattr(client, "get_account_equity"):
            try:
                eq_val = client.get_account_equity()
                if eq_val is not None and float(eq_val) > 0:
                    broker_equity = float(eq_val)
            except Exception as exc:
                logger.warning("Could not fetch broker equity for Rule 2 check on %s: %s", symbol, exc)
        current_equity = broker_equity if broker_equity is not None else account_equity

        try:
            session_schedule = self.get_us_session_schedule(now_ny=now_ny)
        except Exception as exc:
            logger.warning("Could not resolve US session schedule for Rule 6 guardrail on %s: %s", symbol, exc)
            session_schedule = build_unavailable_schedule(now_ny.date())

        # Refresh clock immediately after blocking broker/schedule I/O to avoid TOCTOU cutoff bypass
        check_now_ny = datetime.now(NY_TZ)
        if check_now_ny.date() != now_ny.date():
            session_schedule = build_unavailable_schedule(check_now_ny.date())
        now_ny = check_now_ny
        trade_date = now_ny.strftime("%Y-%m-%d")

        cfg_entry_start, cfg_entry_cutoff = BridgeConfig.get_entry_window()
        try:
            self.hard_rules_engine.validate_all(
                order=order_req_obj,
                account_equity=account_equity,
                trade_date=trade_date,
                current_equity=current_equity,
                check_time_ny=now_ny,
                market_data_cache=market_data_cache,
                allocated_equity=allocated_equity,
                session_schedule=session_schedule,
                entry_start=cfg_entry_start,
                entry_cutoff=cfg_entry_cutoff,
            )
        except HardRuleViolation as hrv:
            return _reject_guardrail(f"{hrv.rule_code}: {hrv.message}")
        except Exception as exc:
            return _reject_guardrail(f"HARD_RULE_ERROR: {exc}")

        # 0) Retrospective 2026-12-22 entry guards (signal age, low-volume breakout, same-day earnings)
        max_signal_age = getattr(BridgeConfig, "MAX_SIGNAL_AGE_SECONDS", 180)
        if candidate_created_at:
            try:
                sig_dt = datetime.fromisoformat(str(candidate_created_at).replace("Z", "+00:00"))
                if sig_dt.tzinfo is None:
                    sig_dt = sig_dt.replace(tzinfo=timezone.utc)
                sig_age = (now_utc - sig_dt).total_seconds()
                if sig_age < -5:
                    logger.warning(
                        "Future candidate_created_at=%r for %s (sig_age=%.1fs); check clock skew.",
                        candidate_created_at,
                        symbol,
                        sig_age,
                    )
                if sig_age > max_signal_age:
                    return _reject_guardrail(
                        f"STALE_SIGNAL: Signal age {sig_age:.0f}s exceeds max allowed {max_signal_age}s."
                    )
            except (ValueError, TypeError) as exc:
                logger.warning("Invalid candidate_created_at=%r for %s: %s", candidate_created_at, symbol, exc)
        else:
            logger.warning("Missing candidate_created_at for %s; skipping STALE_SIGNAL age check.", symbol)

        if str(mode or "").strip().upper() == "DAY":
            min_vr20 = BridgeConfig.get_min_volume_ratio_20()
            raw_vr20 = None
            if isinstance(tariq_analysis, dict) and isinstance(tariq_analysis.get("indicators"), dict):
                raw_vr20 = tariq_analysis["indicators"].get("volume_ratio_20")
            if raw_vr20 is None:
                raw_vr20 = candidate.get("volume_ratio_20")
            if raw_vr20 is None:
                logger.warning("Missing volume_ratio_20 for DAY BUY %s; skipping LOW_VOLUME_BREAKOUT check.", symbol)
            elif isinstance(raw_vr20, bool):
                logger.warning("Invalid bool volume_ratio_20=%r for %s; skipping LOW_VOLUME_BREAKOUT check.", raw_vr20, symbol)
            else:
                try:
                    vr20_val = float(raw_vr20)
                    if not math.isfinite(vr20_val):
                        return _reject_guardrail(
                            f"LOW_VOLUME_BREAKOUT: volume_ratio_20={vr20_val!r} is non-finite."
                        )
                    if vr20_val < min_vr20:
                        return _reject_guardrail(
                            f"LOW_VOLUME_BREAKOUT: volume_ratio_20={vr20_val:.2f} below min {min_vr20:.2f}."
                        )
                except (ValueError, TypeError) as exc:
                    logger.warning("Invalid volume_ratio_20=%r for %s: %s", raw_vr20, symbol, exc)

            max_rsi_14 = BridgeConfig.get_day_max_rsi_14()
            rsi_candidates: List[Tuple[str, Any]] = []
            if isinstance(tariq_analysis, dict) and isinstance(tariq_analysis.get("indicators"), dict):
                rsi_candidates.append(("tariq.indicators.rsi_14", tariq_analysis["indicators"].get("rsi_14")))
                rsi_candidates.append(("tariq.indicators.rsi", tariq_analysis["indicators"].get("rsi")))
            rsi_candidates.append(("candidate.rsi_14", candidate.get("rsi_14")))
            rsi_candidates.append(("candidate.rsi", candidate.get("rsi")))

            rsi_val: Optional[float] = None
            rsi_source = ""
            for src_label, cand_rsi in rsi_candidates:
                if cand_rsi is None or (isinstance(cand_rsi, str) and not cand_rsi.strip()):
                    continue
                if isinstance(cand_rsi, bool):
                    return _reject_guardrail(
                        f"OVERBOUGHT_RSI: {src_label}={cand_rsi!r} is invalid/bool."
                    )
                try:
                    parsed_rsi = float(cand_rsi)
                except (ValueError, TypeError):
                    return _reject_guardrail(
                        f"OVERBOUGHT_RSI: {src_label}={cand_rsi!r} is invalid/unparseable."
                    )
                rsi_val = parsed_rsi
                rsi_source = src_label
                break

            if rsi_val is None:
                return _reject_guardrail(
                    f"OVERBOUGHT_RSI: missing rsi_14 for DAY BUY {symbol}."
                )
            elif not math.isfinite(rsi_val):
                return _reject_guardrail(
                    f"OVERBOUGHT_RSI: {rsi_source}={rsi_val!r} is non-finite."
                )
            elif rsi_val < 0.0:
                return _reject_guardrail(
                    f"OVERBOUGHT_RSI: {rsi_source}={rsi_val:.2f} is negative/invalid."
                )
            elif rsi_val > max_rsi_14:
                return _reject_guardrail(
                    f"OVERBOUGHT_RSI: {rsi_source}={rsi_val:.2f} exceeds DAY max {max_rsi_14:.2f}."
                )

            # Resistance headroom gate (DAY BUY): avoid chasing into or above resistance
            min_headroom_pct = BridgeConfig.get_day_min_resistance_headroom_pct()
            raw_res = tariq_analysis.get("resistance_level") if isinstance(tariq_analysis, dict) else None
            if raw_res is None or (isinstance(raw_res, str) and not raw_res.strip()):
                raw_res = candidate.get("resistance_level")
            if raw_res is None or (isinstance(raw_res, str) and not raw_res.strip()):
                logger.warning("Missing resistance_level for DAY BUY %s; skipping RESISTANCE_HEADROOM check.", symbol)
            elif isinstance(raw_res, bool):
                return _reject_guardrail(
                    f"RESISTANCE_HEADROOM: resistance_level={raw_res!r} is invalid/bool."
                )
            else:
                try:
                    res_val = float(raw_res)
                except (ValueError, TypeError):
                    return _reject_guardrail(
                        f"RESISTANCE_HEADROOM: resistance_level={raw_res!r} is invalid/unparseable."
                    )
                if not math.isfinite(res_val) or res_val <= 0.0:
                    return _reject_guardrail(
                        f"RESISTANCE_HEADROOM: resistance_level={res_val!r} is non-positive/non-finite."
                    )
                entry_val = float(order_req_obj.entry_price)
                if math.isfinite(entry_val) and entry_val > 0.0:
                    headroom_pct = ((res_val - entry_val) / entry_val) * 100.0
                    if headroom_pct < min_headroom_pct:
                        return _reject_guardrail(
                            f"RESISTANCE_HEADROOM: entry ${entry_val:.2f} vs resistance ${res_val:.2f} "
                            f"gives {headroom_pct:.2f}% (< DAY min {min_headroom_pct:.2f}%)."
                        )

            # Minimum intraday volatility gate (DAY BUY): avoid dead-money chop
            def _is_missing_val(v: Any) -> bool:
                return v is None or (isinstance(v, str) and not v.strip())

            def _first_present(*vals: Any) -> Any:
                for val in vals:
                    if not _is_missing_val(val):
                        return val
                return None

            tariq_inds = tariq_analysis.get("indicators") if isinstance(tariq_analysis, dict) and isinstance(tariq_analysis.get("indicators"), dict) else {}
            cand_inds = candidate.get("indicators") if isinstance(candidate.get("indicators"), dict) else {}
            setup_metrics = candidate.get("setup_metrics") if isinstance(candidate.get("setup_metrics"), dict) else {}

            raw_atr_14 = _first_present(
                tariq_analysis.get("atr_14") if isinstance(tariq_analysis, dict) else None,
                tariq_inds.get("atr_14"),
                candidate.get("atr_14"),
                cand_inds.get("atr_14"),
            )
            raw_atr_pct = _first_present(
                setup_metrics.get("atr_14_pct"),
                candidate.get("atr_14_pct"),
            )
            raw_sh = _first_present(
                tariq_analysis.get("session_high") if isinstance(tariq_analysis, dict) else None,
                tariq_inds.get("session_high"),
                candidate.get("session_high"),
                cand_inds.get("session_high"),
            )
            raw_vwap = _first_present(
                tariq_analysis.get("vwap") if isinstance(tariq_analysis, dict) else None,
                tariq_inds.get("vwap"),
                candidate.get("vwap"),
                cand_inds.get("vwap"),
            )

            # Fail-closed validation of any non-missing session_high / vwap BEFORE fallback overwrite
            def _validate_fade_field(name: str, val: Any) -> Optional[str]:
                if _is_missing_val(val):
                    return None
                if isinstance(val, bool):
                    return f"INTRADAY_FADE: invalid bool {name}={val!r}."
                try:
                    parsed = float(val)
                except (ValueError, TypeError):
                    return f"INTRADAY_FADE: unparseable {name}={val!r}."
                if not math.isfinite(parsed) or parsed <= 0.0:
                    return f"INTRADAY_FADE: non-positive/non-finite {name}={parsed!r}."
                return None

            pre_sh_err = _validate_fade_field("session_high", raw_sh)
            if pre_sh_err:
                return _reject_guardrail(pre_sh_err)
            pre_vwap_err = _validate_fade_field("vwap", raw_vwap)
            if pre_vwap_err:
                return _reject_guardrail(pre_vwap_err)

            # Fallback to backend K-line data when payload omits ATR / session_high / VWAP
            need_atr = _is_missing_val(raw_atr_14) and _is_missing_val(raw_atr_pct)
            need_fade = _is_missing_val(raw_sh) or _is_missing_val(raw_vwap)
            fb_client = client if client is not None else self.moomoo_client
            is_paused_for_fb = False
            try:
                is_paused_for_fb = bool(self.get_pause_buying_status())
            except Exception as exc:
                logger.warning("Failed to check pause_buying_status before K-line fallback for %s: %s", symbol, exc)
                is_paused_for_fb = True
            if (
                (need_atr or need_fade)
                and not is_paused_for_fb
                and fb_client is not None
                and hasattr(fb_client, "get_history_kline")
            ):
                try:
                    if not hasattr(fb_client, "is_connected") or fb_client.is_connected():
                        kl_interval = BridgeConfig.get_mode_scoring_rules("DAY").get("kline_interval", "15m")
                        kl_resp = fb_client.get_history_kline(symbol, interval=kl_interval, num=60)
                        fb_candles = kl_resp.get("candles") if isinstance(kl_resp, dict) and kl_resp.get("status") in ("OK", "HEALTHY") else None
                        if fb_candles:
                            fb_fresh, fb_stale_reason = is_kline_fresh(fb_candles, interval=kl_interval)
                            if not fb_fresh:
                                logger.warning(
                                    "Fallback K-line for DAY BUY %s is stale (%s); skipping fallback indicators.",
                                    symbol,
                                    fb_stale_reason,
                                )
                            else:
                                if need_atr and len(fb_candles) >= 15:
                                    tr_list = []
                                    for idx in range(1, len(fb_candles)):
                                        try:
                                            raw_h = fb_candles[idx]["high"]
                                            raw_l = fb_candles[idx]["low"]
                                            raw_pc = fb_candles[idx - 1]["close"]
                                            if isinstance(raw_h, bool) or isinstance(raw_l, bool) or isinstance(raw_pc, bool):
                                                continue
                                            h = float(raw_h)
                                            low_p = float(raw_l)
                                            prev_c = float(raw_pc)
                                            if not (math.isfinite(h) and math.isfinite(low_p) and math.isfinite(prev_c)):
                                                continue
                                            if h <= 0.0 or low_p <= 0.0 or prev_c <= 0.0:
                                                continue
                                            tr_list.append(max(h - low_p, abs(h - prev_c), abs(low_p - prev_c)))
                                        except (KeyError, TypeError, ValueError):
                                            continue
                                    if len(tr_list) >= 14:
                                        raw_atr_14 = round(sum(tr_list[-14:]) / 14.0, 4)
                                if need_fade:
                                    fb_ind = compute_intraday_indicators(fb_candles)
                                    fb_sh = fb_ind.get("session_high")
                                    fb_vwap = fb_ind.get("vwap")
                                    if not _is_missing_val(fb_sh) and not _is_missing_val(fb_vwap):
                                        raw_sh = fb_sh
                                        raw_vwap = fb_vwap
                except Exception as exc:
                    logger.warning("Fallback K-line fetch failed for DAY BUY %s guardrails: %s", symbol, exc)

            min_atr_pct = BridgeConfig.get_day_min_atr_pct()
            entry_val = float(order_req_obj.entry_price)
            atr_pct_val: Optional[float] = None
            if not _is_missing_val(raw_atr_14):
                if isinstance(raw_atr_14, bool):
                    return _reject_guardrail(f"LOW_VOLATILITY_ATR: atr_14={raw_atr_14!r} is invalid/bool.")
                try:
                    parsed_atr = float(raw_atr_14)
                except (ValueError, TypeError):
                    return _reject_guardrail(f"LOW_VOLATILITY_ATR: atr_14={raw_atr_14!r} is invalid/unparseable.")
                if not math.isfinite(parsed_atr) or parsed_atr <= 0.0:
                    return _reject_guardrail(f"LOW_VOLATILITY_ATR: atr_14={parsed_atr!r} is non-positive/non-finite.")
                if math.isfinite(entry_val) and entry_val > 0.0:
                    atr_pct_val = (parsed_atr / entry_val) * 100.0
            elif not _is_missing_val(raw_atr_pct):
                if isinstance(raw_atr_pct, bool):
                    return _reject_guardrail(f"LOW_VOLATILITY_ATR: atr_14_pct={raw_atr_pct!r} is invalid/bool.")
                try:
                    parsed_atr_pct = float(raw_atr_pct)
                except (ValueError, TypeError):
                    return _reject_guardrail(f"LOW_VOLATILITY_ATR: atr_14_pct={raw_atr_pct!r} is invalid/unparseable.")
                if not math.isfinite(parsed_atr_pct) or parsed_atr_pct <= 0.0:
                    return _reject_guardrail(f"LOW_VOLATILITY_ATR: atr_14_pct={parsed_atr_pct!r} is non-positive/non-finite.")
                atr_pct_val = parsed_atr_pct
            else:
                logger.warning("Missing atr_14/atr_14_pct for DAY BUY %s; skipping LOW_VOLATILITY_ATR check.", symbol)

            if atr_pct_val is not None and atr_pct_val < min_atr_pct:
                return _reject_guardrail(
                    f"LOW_VOLATILITY_ATR: atr_pct={atr_pct_val:.2f}% below DAY min {min_atr_pct:.2f}%."
                )

            # Intraday fade guard (DAY BUY): reject entries deep below session_high while under VWAP
            max_pullback_pct = BridgeConfig.get_day_max_pullback_from_high_pct()
            sh_missing = _is_missing_val(raw_sh)
            vwap_missing = _is_missing_val(raw_vwap)
            if sh_missing or vwap_missing:
                logger.warning(
                    "Missing session_high/vwap for DAY BUY %s (session_high=%r, vwap=%r); skipping INTRADAY_FADE check.",
                    symbol, raw_sh, raw_vwap,
                )
            else:
                if isinstance(raw_sh, bool) or isinstance(raw_vwap, bool):
                    return _reject_guardrail(
                        f"INTRADAY_FADE: invalid bool session_high={raw_sh!r} or vwap={raw_vwap!r}."
                    )
                try:
                    sh_val = float(raw_sh)
                    vwap_val = float(raw_vwap)
                except (ValueError, TypeError):
                    return _reject_guardrail(
                        f"INTRADAY_FADE: unparseable session_high={raw_sh!r} or vwap={raw_vwap!r}."
                    )
                if not (math.isfinite(sh_val) and math.isfinite(vwap_val)) or sh_val <= 0.0 or vwap_val <= 0.0:
                    return _reject_guardrail(
                        f"INTRADAY_FADE: non-positive/non-finite session_high={sh_val!r} or vwap={vwap_val!r}."
                    )
                entry_val = float(order_req_obj.entry_price)
                if math.isfinite(entry_val) and entry_val > 0.0 and entry_val < vwap_val:
                    pullback_pct = ((sh_val - entry_val) / sh_val) * 100.0
                    if pullback_pct > max_pullback_pct:
                        return _reject_guardrail(
                            f"INTRADAY_FADE: entry ${entry_val:.2f} is {pullback_pct:.2f}% below session_high "
                            f"${sh_val:.2f} (> DAY max {max_pullback_pct:.2f}%) and below VWAP ${vwap_val:.2f}."
                        )

        if getattr(BridgeConfig, "SAME_DAY_EARNINGS_COOLDOWN_ENABLED", True):
            raw_nawwar_et = nawwar_analysis.get("earnings_today") if isinstance(nawwar_analysis, dict) else None
            raw_cand_et = candidate.get("earnings_today")
            for src_name, raw_et in (("nawwar_analysis", raw_nawwar_et), ("candidate", raw_cand_et)):
                if raw_et is not None and not isinstance(raw_et, bool):
                    logger.warning("Non-bool earnings_today=%r in %s for %s; ignoring.", raw_et, src_name, symbol)
            earnings_today = (raw_nawwar_et is True) or (raw_cand_et is True)
            if earnings_today:
                return _reject_guardrail(
                    "SAME_DAY_EARNINGS_COOLDOWN: Earnings released today; blocking BUY sell-the-news entry."
                )

        # 2) Combined scale-in exposure, max concurrent positions & risk check (auto-adjusted by total ceiling)
        max_rule1_pct = BridgeConfig.get_max_single_trade_risk_pct()
        _mode_clean_pre = str(mode or "").strip().upper()
        _order_mode_clean_pre = str(order_req_obj.trading_mode or "").strip().upper()
        _db_mode_clean_pre = str(BridgeConfig.get_trading_mode() or "").strip().upper()
        _is_day_cluster_check = "DAY" in (_db_mode_clean_pre, _mode_clean_pre, _order_mode_clean_pre)
        _pre_resolved_cluster_keys: Dict[str, set] = {}
        if _is_day_cluster_check:
            _pre_max_cluster = BridgeConfig.get_day_max_positions_per_cluster()
            _pre_sl_cd = BridgeConfig.get_day_sector_sl_cooldown_seconds()
            if _pre_max_cluster > 0 or _pre_sl_cd > 0:
                _pre_cand_name = str(candidate.get("name") or candidate.get("company_name") or "").strip()
                _norm_entry_bare = str(symbol or "").strip().upper()
                if _norm_entry_bare.startswith("US."):
                    _norm_entry_bare = _norm_entry_bare[3:]
                _pre_resolved_cluster_keys[_norm_entry_bare] = self._resolve_symbol_cluster_keys(
                    symbol, company_name=_pre_cand_name, allow_network=True
                )
                # Pre-warm open/recent BUY and SL peers outside _buy_submit_lock so checks inside lock need zero HTTP.
                try:
                    with self._get_connection() as _pre_conn:
                        if _pre_max_cluster > 0:
                            _pre_open_syms = _pre_conn.execute(
                                """
                                SELECT UPPER(TRIM(symbol)) AS sym FROM paper_orders
                                WHERE (UPPER(TRIM(status)) = 'FILLED' OR COALESCE(dealt_qty, 0) > 0)
                                  AND order_side = 'BUY'
                                GROUP BY UPPER(TRIM(symbol))
                                ORDER BY MAX(id) DESC LIMIT 20
                                """
                            ).fetchall()
                            for _or in _pre_open_syms:
                                _o_raw = str(_or["sym"] or "").strip().upper()
                                _o_bare = _o_raw[3:] if _o_raw.startswith("US.") else _o_raw
                                if _o_bare and _o_bare not in _pre_resolved_cluster_keys:
                                    _pre_resolved_cluster_keys[_o_bare] = self._resolve_symbol_cluster_keys(
                                        _o_raw, allow_network=True
                                    )
                        if _pre_sl_cd > 0:
                            _pre_sl_syms = _pre_conn.execute(
                                """
                                SELECT UPPER(TRIM(symbol)) AS sym FROM paper_orders
                                WHERE (UPPER(TRIM(status)) = 'FILLED' OR COALESCE(dealt_qty, 0) > 0)
                                  AND order_side = 'SELL'
                                  AND source = 'EXIT_SENTINEL_STOP_LOSS'
                                GROUP BY UPPER(TRIM(symbol))
                                ORDER BY MAX(id) DESC LIMIT 50
                                """
                            ).fetchall()
                            for _sr in _pre_sl_syms:
                                _s_raw = str(_sr["sym"] or "").strip().upper()
                                _s_bare = _s_raw[3:] if _s_raw.startswith("US.") else _s_raw
                                if _s_bare and _s_bare not in _pre_resolved_cluster_keys:
                                    _pre_resolved_cluster_keys[_s_bare] = self._resolve_symbol_cluster_keys(
                                        _s_raw, allow_network=True
                                    )
                except sqlite3.Error as _pre_err:
                    logger.warning("Pre-warm cluster symbols failed for %s: %s", symbol, _pre_err)
        buy_lock = getattr(self, "_buy_submit_lock", None)
        if buy_lock is not None:
            buy_lock.acquire()
        try:
            try:
                ceiling_limit = self.get_max_buying_power_limit()
            except Exception as exc:
                logger.warning("Failed to resolve max_buying_power in _submit_approved_buy_order: %s", exc)
                ceiling_limit = None
            if not math.isfinite(effective_equity) or effective_equity <= 0.0:
                return _reject_guardrail(f"INVALID_EQUITY: effective_equity={effective_equity!r} must be finite and > 0.")
            if ceiling_limit is not None and not isinstance(ceiling_limit, bool):
                try:
                    _cl = float(ceiling_limit)
                    if math.isfinite(_cl) and _cl > 0:
                        effective_equity = min(effective_equity, _cl)
                except (TypeError, ValueError):
                    pass
            pos_limits = resolve_position_limits(ceiling_limit)
            max_concurrent_positions = int(pos_limits["max_concurrent_positions"])
            max_pos_pct = float(pos_limits["max_position_equity_pct"])
            max_pos_pct_label = f"{max_pos_pct * 100.0:.2f}".rstrip("0").rstrip(".")

            open_tradable_symbols = set()
            submit_positions_error = None
            broker_held_val = 0.0
            live_pending_orders: List[Dict[str, Any]] = []
            live_positions: List[Dict[str, Any]] = []
            norm_symbol = str(symbol or "").strip().upper()
            try:
                live_pending_orders, live_positions = self._fetch_live_broker_state(client, max_attempts=3)
                for ord_row in live_pending_orders:
                    p_sym = str(ord_row.get("code") or "").strip().upper()
                    if p_sym:
                        open_tradable_symbols.add(p_sym)
            except Exception as exc:
                submit_positions_error = f"broker live state query failed: {exc}"
                logger.warning("Error checking Moomoo live state for MAX_CONCURRENT_POSITIONS (fail-closed): %s", exc)
            if submit_positions_error:
                return _reject_guardrail(f"MAX_CONCURRENT_POSITIONS_UNAVAILABLE: {submit_positions_error}")

            exposure = self._get_existing_symbol_exposure(
                symbol,
                candidate,
                order_req_obj.entry_price,
                client=client,
                live_pending_orders=live_pending_orders,
            )
            existing_val = float(exposure.get("existing_symbol_value", 0.0))
            existing_risk = float(exposure.get("existing_symbol_risk", 0.0))
            pending_val = float(exposure.get("pending_buy_value", 0.0))
            pending_risk_val = float(exposure.get("pending_buy_risk", 0.0))
            held_val_from_exposure = float(exposure.get("held_value", 0.0))
            held_risk_from_exposure = float(exposure.get("held_risk", 0.0))
            active_submit_status = None
            for ord_row in live_pending_orders:
                p_sym = str(ord_row.get("code") or "").strip().upper()
                if p_sym == norm_symbol and active_submit_status is None:
                    active_submit_status = ord_row.get("order_status") or "PENDING"
            held_pos_qty = 0.0
            for pos in live_positions:
                pos_code = str(pos.get("code") or "").strip().upper()
                pos_qty = float(pos.get("qty") or 0.0)
                if pos_code and pos_qty > 0 and self._is_tradable_position(pos):
                    open_tradable_symbols.add(pos_code)
                    if pos_code == norm_symbol and active_submit_status is None:
                        active_submit_status = "HELD_POSITION"
                if pos_code == norm_symbol and pos_qty > 0:
                    held_pos_qty += pos_qty
                    broker_held_val += round(pos_qty * order_req_obj.entry_price, 2)
            if broker_held_val > held_val_from_exposure:
                existing_val = round(pending_val + broker_held_val, 2)

            if _is_day_cluster_check:
                norm_bare_sym = norm_symbol[3:] if norm_symbol.startswith("US.") else norm_symbol
                max_per_cluster = BridgeConfig.get_day_max_positions_per_cluster()
                sector_sl_cooldown_s = BridgeConfig.get_day_sector_sl_cooldown_seconds()
                if max_per_cluster > 0 or sector_sl_cooldown_s > 0:
                    if norm_bare_sym not in _pre_resolved_cluster_keys:
                        _pre_resolved_cluster_keys[norm_bare_sym] = self._resolve_symbol_cluster_keys(
                            symbol,
                            company_name=str(candidate.get("name") or candidate.get("company_name") or "").strip(),
                            allow_network=False,
                        )
                    entry_cluster_keys = _pre_resolved_cluster_keys[norm_bare_sym]
                    if entry_cluster_keys:
                        if max_per_cluster > 0:
                            same_cluster_syms: Dict[str, str] = {}
                            for other_sym in sorted(open_tradable_symbols):
                                other_bare = other_sym[3:] if other_sym.startswith("US.") else other_sym
                                if other_bare == norm_bare_sym or other_bare in same_cluster_syms:
                                    continue
                                if other_bare not in _pre_resolved_cluster_keys:
                                    _pre_resolved_cluster_keys[other_bare] = self._resolve_symbol_cluster_keys(
                                        other_sym, allow_network=False
                                    )
                                if entry_cluster_keys & _pre_resolved_cluster_keys[other_bare]:
                                    same_cluster_syms[other_bare] = other_sym
                            if len(same_cluster_syms) >= max_per_cluster:
                                return _reject_guardrail(
                                    f"SECTOR_CLUSTER_CAP: {len(same_cluster_syms)} open position(s) "
                                    f"({', '.join(same_cluster_syms.values())}) share cluster {sorted(entry_cluster_keys)} "
                                    f"(max {max_per_cluster})."
                                )

                        if sector_sl_cooldown_s > 0:
                            try:
                                with self._get_connection() as conn:
                                    sl_rows = conn.execute(
                                        """
                                        SELECT symbol, created_at FROM paper_orders
                                        WHERE (UPPER(TRIM(status)) = 'FILLED' OR COALESCE(dealt_qty, 0) > 0)
                                          AND order_side = 'SELL'
                                          AND source = 'EXIT_SENTINEL_STOP_LOSS'
                                        ORDER BY id DESC LIMIT 50
                                        """
                                    ).fetchall()
                            except sqlite3.Error as sl_err:
                                logger.warning("SECTOR_SL_COOLDOWN query failed for %s: %s", symbol, sl_err)
                                return _reject_guardrail(f"SECTOR_SL_COOLDOWN_UNAVAILABLE: {sl_err}")
                            now_dt = datetime.now(timezone.utc)
                            for sl_row in sl_rows:
                                sl_sym = str(sl_row["symbol"] or "").strip().upper()
                                sl_ts = sl_row["created_at"]
                                if not sl_sym or not sl_ts:
                                    continue
                                try:
                                    sl_dt = datetime.fromisoformat(str(sl_ts).replace("Z", "+00:00"))
                                    if sl_dt.tzinfo is None:
                                        sl_dt = sl_dt.replace(tzinfo=NY_TZ)
                                    sl_age = (now_dt - sl_dt.astimezone(timezone.utc)).total_seconds()
                                except (ValueError, TypeError) as ts_err:
                                    logger.warning("Invalid SL created_at=%r for %s: %s", sl_ts, sl_sym, ts_err)
                                    continue
                                if sl_age < 0.0:
                                    logger.warning(
                                        "Negative SL age %.1fs for %s (clock skew/future created_at=%r); skipping SECTOR_SL_COOLDOWN.",
                                        sl_age, sl_sym, sl_ts,
                                    )
                                    continue
                                if sl_age >= sector_sl_cooldown_s:
                                    continue
                                sl_bare = sl_sym[3:] if sl_sym.startswith("US.") else sl_sym
                                if sl_bare not in _pre_resolved_cluster_keys:
                                    _pre_resolved_cluster_keys[sl_bare] = self._resolve_symbol_cluster_keys(
                                        sl_sym, allow_network=False
                                    )
                                shared_keys = sorted(entry_cluster_keys & _pre_resolved_cluster_keys[sl_bare])
                                if shared_keys:
                                    return _reject_guardrail(
                                        f"SECTOR_SL_COOLDOWN: {sl_sym} hit SL {sl_age:.0f}s ago "
                                        f"(< {sector_sl_cooldown_s}s) in cluster {shared_keys}."
                                    )

                # DAY net daily loss cap & consecutive stop-loss circuit breaker (fail-closed on DB error)
                max_daily_net_loss_pct = BridgeConfig.get_day_max_daily_net_loss_pct()
                max_consec_sl = BridgeConfig.get_day_max_consecutive_sl()
                if max_daily_net_loss_pct > 0.0 or max_consec_sl > 0:
                    risk_stats = self._compute_today_day_risk_stats(now_utc=datetime.now(timezone.utc))
                    if not risk_stats.get("ok"):
                        return _reject_guardrail(
                            f"DAY_RISK_STATS_UNAVAILABLE: {risk_stats.get('error') or 'database error'}"
                        )
                    today_net_pnl = float(risk_stats.get("today_net_pnl", 0.0))
                    consec_sl = int(risk_stats.get("consecutive_sl", 0))
                    if max_daily_net_loss_pct > 0.0:
                        loss_cap_usd = round(effective_equity * (max_daily_net_loss_pct / 100.0), 2)
                        if today_net_pnl <= -loss_cap_usd:
                            return _reject_guardrail(
                                f"DAILY_NET_LOSS_CAP: today net realized P&L ${today_net_pnl:.2f} "
                                f"breached -{max_daily_net_loss_pct:.2f}% cap (-${loss_cap_usd:.2f})."
                            )
                    if max_consec_sl > 0 and consec_sl >= max_consec_sl:
                        return _reject_guardrail(
                            f"CONSECUTIVE_SL_CIRCUIT_BREAKER: {consec_sl} consecutive "
                            f"EXIT_SENTINEL_STOP_LOSS exit(s) today (max {max_consec_sl})."
                        )

                # Same-symbol re-entry cooldown after SL or Chandelier trailing exit (DAY only)
                sym_cd_s = BridgeConfig.get_symbol_exit_cooldown_seconds()
                if sym_cd_s > 0:
                    try:
                        with self._get_connection() as conn:
                            sym_exits = conn.execute(
                                """
                                SELECT symbol, source, created_at FROM paper_orders
                                WHERE (UPPER(TRIM(status)) = 'FILLED' OR COALESCE(dealt_qty, 0) > 0)
                                  AND order_side = 'SELL'
                                  AND UPPER(TRIM(symbol)) IN (?, ?)
                                  AND source IN ('EXIT_SENTINEL_STOP_LOSS', 'EXIT_SENTINEL_CHANDELIER_TRAILING')
                                ORDER BY id DESC LIMIT 20
                                """,
                                (norm_bare_sym, f"US.{norm_bare_sym}"),
                            ).fetchall()
                    except sqlite3.Error as sym_cd_err:
                        logger.warning("SYMBOL_EXIT_COOLDOWN query failed for %s: %s", symbol, sym_cd_err)
                        return _reject_guardrail(f"SYMBOL_EXIT_COOLDOWN_UNAVAILABLE: {sym_cd_err}")
                    now_cd_dt = datetime.now(timezone.utc)
                    for ex_row in sym_exits:
                        ex_sym = str(ex_row["symbol"] or "").strip().upper()
                        ex_bare = ex_sym[3:] if ex_sym.startswith("US.") else ex_sym
                        if ex_bare != norm_bare_sym:
                            continue
                        ex_ts = ex_row["created_at"]
                        if not ex_ts:
                            continue
                        try:
                            ex_dt = datetime.fromisoformat(str(ex_ts).replace("Z", "+00:00"))
                            if ex_dt.tzinfo is None:
                                ex_dt = ex_dt.replace(tzinfo=NY_TZ)
                            ex_age = (now_cd_dt - ex_dt.astimezone(timezone.utc)).total_seconds()
                        except (ValueError, TypeError) as ts_err:
                            logger.warning("Invalid exit created_at=%r for %s: %s", ex_ts, ex_sym, ts_err)
                            continue
                        if ex_age < 0.0:
                            logger.warning(
                                "Negative exit age %.1fs for %s (clock skew/future created_at=%r); skipping SYMBOL_EXIT_COOLDOWN.",
                                ex_age, ex_sym, ex_ts,
                            )
                            continue
                        if ex_age < sym_cd_s:
                            return _reject_guardrail(
                                f"SYMBOL_EXIT_COOLDOWN: {ex_sym} exited via {ex_row['source']} "
                                f"{ex_age:.0f}s ago (< {sym_cd_s}s)."
                            )
            if held_pos_qty > 0 and (
                held_risk_from_exposure <= 0.0
                or broker_held_val > held_val_from_exposure
            ):
                try:
                    with self._get_connection() as conn:
                        last_buy = conn.execute(
                            """
                            SELECT entry_price, stop_loss_price
                            FROM paper_orders
                            WHERE UPPER(TRIM(symbol)) = ? AND order_side = 'BUY' AND status = 'FILLED'
                            ORDER BY id DESC LIMIT 1
                            """,
                            (norm_symbol,),
                        ).fetchone()
                    if last_buy and float(last_buy["stop_loss_price"] or 0.0) > 0:
                        sl_px = float(last_buy["stop_loss_price"])
                        ref_px = max(float(last_buy["entry_price"] or 0.0), order_req_obj.entry_price)
                        broker_held_risk = round(max(0.0, ref_px - sl_px) * held_pos_qty, 2)
                        existing_risk = round(pending_risk_val + broker_held_risk, 2)
                except Exception as exc:
                    logger.warning("Error reading FILLED stop_loss metadata for %s: %s", norm_symbol, exc)
            allow_scale_in_submit = bool(candidate.get("allow_scale_in"))
            if not allow_scale_in_submit and active_submit_status is not None:
                return _reject_guardrail(
                    f"DUPLICATE_ACTIVE_ORDER: Symbol {symbol} already has active Moomoo order/open position ({active_submit_status})."
                )
            if norm_symbol not in open_tradable_symbols and len(open_tradable_symbols) >= max_concurrent_positions:
                return _reject_guardrail(
                    f"MAX_CONCURRENT_POSITIONS: Open/pending tradable positions ({len(open_tradable_symbols)}) "
                    f"reached auto-adjusted ceiling limit ({max_concurrent_positions})."
                )
            new_notional = round(order_req_obj.entry_price * order_req_obj.quantity, 2)
            new_risk = round(max(0.0, order_req_obj.entry_price - order_req_obj.stop_loss_price) * order_req_obj.quantity, 2)
            est_rt_fee = 0.0
            if _is_day_cluster_check and BridgeConfig.get_rule1_include_fees():
                _buy_fee = compute_order_estimated_fee(order_req_obj.entry_price, order_req_obj.quantity, side="BUY") or 0.0
                _sell_fee = compute_order_estimated_fee(order_req_obj.entry_price, order_req_obj.quantity, side="SELL") or 0.0
                est_rt_fee = round(float(_buy_fee) + float(_sell_fee), 2)
            combined_notional = round(existing_val + new_notional, 2)
            combined_risk = round(existing_risk + new_risk + est_rt_fee, 2)
            max_notional_cap = round(effective_equity * max_pos_pct, 2)
            max_risk_cap = round(effective_equity * max_rule1_pct, 2)
            if combined_notional > max_notional_cap:
                return _reject_guardrail(
                    f"COMBINED_POSITION_CAP: Combined notional ${combined_notional:.2f} exceeds {max_pos_pct_label}% cap (${max_notional_cap:.2f})."
                )
            if combined_risk > max_risk_cap:
                risk_pct_label = f"{max_rule1_pct * 100.0:.2f}".rstrip("0").rstrip(".")
                fee_note = f" (incl. est. RT fee ${est_rt_fee:.2f})" if est_rt_fee > 0.0 else ""
                return _reject_guardrail(
                    f"COMBINED_RISK_CAP: Combined risk ${combined_risk:.2f}{fee_note} exceeds {risk_pct_label}% cap (${max_risk_cap:.2f})."
                )

            # 2b) DAY-mode max stop-loss % cap & mode-spoofing guard (fail-closed if DB is DAY)
            mode_clean = str(mode or "").strip().upper()
            order_mode_clean = str(order_req_obj.trading_mode or "").strip().upper()
            order_tif_clean = str(order_req_obj.time_in_force or "").strip().upper()
            db_mode_clean = str(BridgeConfig.get_trading_mode() or "").strip().upper()
            if db_mode_clean == "DAY" and (order_mode_clean == "SWING" or order_tif_clean == "GTC"):
                return _reject_guardrail(
                    "DAY_MODE_MISMATCH: SWING/GTC BUY orders are blocked while active trading_mode is DAY."
                )
            if "DAY" in (db_mode_clean, mode_clean, order_mode_clean):
                day_max_sl_pct = BridgeConfig.get_day_mode_max_sl_pct()
                sl_dist_pct = (order_req_obj.entry_price - order_req_obj.stop_loss_price) / order_req_obj.entry_price
                if not math.isfinite(sl_dist_pct) or sl_dist_pct > day_max_sl_pct + 1e-9:
                    dist_label = f"{sl_dist_pct * 100.0:.2f}%" if math.isfinite(sl_dist_pct) else "non-finite"
                    return _reject_guardrail(
                        f"DAY_MODE_MAX_SL_CAP: Stop-loss distance {dist_label} "
                        f"exceeds DAY cap {day_max_sl_pct * 100.0:.2f}%."
                    )
                if BridgeConfig.get_day_reject_wide_atr_sl():
                    _atr_candidates: List[Any] = []
                    if isinstance(tariq_analysis, dict):
                        _inds = tariq_analysis.get("indicators") if isinstance(tariq_analysis.get("indicators"), dict) else {}
                        _atr_candidates.extend([_inds.get("atr_14"), tariq_analysis.get("atr_14")])
                    _c_inds = candidate.get("indicators") if isinstance(candidate.get("indicators"), dict) else {}
                    _atr_candidates.extend([candidate.get("atr_14"), _c_inds.get("atr_14")])
                    atr_val = 0.0
                    for _raw_a in _atr_candidates:
                        if _raw_a is None or isinstance(_raw_a, bool) or (isinstance(_raw_a, str) and not _raw_a.strip()):
                            continue
                        try:
                            _cand_a = float(_raw_a)
                        except (TypeError, ValueError):
                            continue
                        if math.isfinite(_cand_a) and _cand_a > 0.0:
                            atr_val = _cand_a
                            break
                    if atr_val > 0.0 and order_req_obj.entry_price > 0.0:
                        sl_atr_mult = BridgeConfig._validated_positive_float("SL_ATR_MULTIPLIER", 1.5, 10.0)
                        nat_sl_pct = (sl_atr_mult * atr_val) / order_req_obj.entry_price
                        if nat_sl_pct > day_max_sl_pct + 1e-9:
                            return _reject_guardrail(
                                f"DAY_NATURAL_ATR_SL_CAP: {sl_atr_mult:g}*ATR ({atr_val:.4f}) is {nat_sl_pct * 100.0:.2f}% "
                                f"of entry ${order_req_obj.entry_price:.2f} (> DAY cap {day_max_sl_pct * 100.0:.2f}%); "
                                "refusing forced tight stop-loss."
                            )

            # 3) Moomoo fee-drag & minimum notional gate
            fee_gate = MoomooFeeModel.evaluate_fee_drag_gate(
                entry_price=order_req_obj.entry_price,
                target_price=float(take_profit_price),
                quantity=order_req_obj.quantity,
            )
            if not fee_gate["passed"]:
                return _reject_guardrail(f"FEE_DRAG_GATE: {fee_gate['reason']}")

            # Capture pre-submit scale-in state BEFORE submit_order so an immediate fill
            # never tricks a fresh entry into reusing a prior closed episode's ID.
            pre_submit_is_scale_in = bool(candidate.get("is_held"))
            buy_side_pre = order_req_data.get("order_side", "BUY")
            try:
                if hasattr(client, "query_positions"):
                    live_positions_pre = client.query_positions(force_refresh=True)
                    pre_submit_is_scale_in = False
                    for _lp in (live_positions_pre or []):
                        if normalize_symbol(_lp.get("code", "")) == normalize_symbol(symbol):
                            try:
                                _lq = float(_lp.get("qty", 0) or 0.0)
                            except (TypeError, ValueError):
                                _lq = 0.0
                            if math.isfinite(_lq) and ((buy_side_pre == "BUY" and _lq > 0) or (buy_side_pre == "SELL" and _lq < 0)):
                                pre_submit_is_scale_in = True
                                break
            except Exception as _ep_err:
                logger.warning(
                    "Failed to check pre-submit live position for episode reuse on %s (using candidate is_held=%s): %s",
                    symbol, pre_submit_is_scale_in, _ep_err,
                )

            gateway_resp = client.submit_order(order_req_data)
            opend_status = client.get_connection_status()
            order_id = gateway_resp.get("order_id")
            status_str = str(gateway_resp.get("status") or "REJECTED").upper()

            if status_str in ("REJECTED", "FAILED", "CANCELLED") or not order_id:
                err_msg = gateway_resp.get("error") or f"Order {status_str} by OpenD gateway."
                logger.warning("Approved BUY order for %s failed (fail-closed): %s", symbol, err_msg)
                return {
                    "success": False,
                    "order_id": order_id,
                    "client_order_id": client_order_id,
                    "symbol": symbol,
                    "quantity": order_req_data["quantity"],
                    "entry_price": order_req_data["entry_price"],
                    "status": status_str,
                    "opend_status": opend_status,
                    "message": err_msg,
                }

            market_price = _resolve_market_price(
                candidate.get("price"),
                candidate.get("nominal_price"),
            )
            self.hard_rules_engine.register_order_processed(order_req_obj, market_price=market_price)

            buy_side = order_req_data.get("order_side", "BUY")
            est_fee = compute_order_estimated_fee(
                order_req_data["entry_price"],
                order_req_data["quantity"],
                side=buy_side,
            )
            max_bp_snapshot = self.get_max_buying_power_limit()

            with self._get_connection() as conn:
                entry_episode_id = self._resolve_or_create_episode_id(
                    conn, symbol, buy_side, reuse_active=pre_submit_is_scale_in, now_utc=now_utc
                )
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, time_in_force, trading_mode, source,
                        estimated_fee, actual_fee, max_buying_power_snapshot, entry_slippage,
                        position_episode_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    client_order_id,
                    order_id,
                    cycle_id,
                    symbol,
                    buy_side,
                    order_req_data["quantity"],
                    order_req_data["entry_price"],
                    market_price,
                    order_req_data["stop_loss_price"],
                    take_profit_price,
                    status_str,
                    opend_status,
                    f"Paperclip Agent Pipeline Order to Moomoo OpenD (Env: {client.trd_env}, Mode: {mode})",
                    order_req_data.get("time_in_force", "DAY"),
                    mode,
                    "AGENT_PIPELINE",
                    est_fee,
                    None,
                    max_bp_snapshot,
                    None,
                    entry_episode_id,
                    now_utc.isoformat(),
                ))
                conn.commit()
        finally:
            if buy_lock is not None:
                buy_lock.release()

        try:
            from .telegram_notifier import notify_trade_order
            notify_trade_order(
                symbol=symbol,
                order_side=buy_side,
                quantity=order_req_data["quantity"],
                price=order_req_data["entry_price"],
                stop_loss_price=order_req_data.get("stop_loss_price"),
                take_profit_price=take_profit_price,
                source="AGENT_PIPELINE",
                trading_mode=mode,
                status=status_str,
                order_id=order_id,
                is_exit=False,
                timestamp=now_utc,
            )
        except Exception as _tg_err:
            logger.warning("Telegram entry alert dispatch failed for %s: %s", symbol, type(_tg_err).__name__)

        duration_ms = (time_mod.monotonic_ns() - start_ns) / 1_000_000.0
        logger.info(
            "%s COMPLETION %s flow_type=%s stage=%s decision=%s",
            "[L4 Buy]",
            format_log_context(run_id=cycle_id, ticker=symbol, duration_ms=duration_ms),
            "BUY",
            "L4_BUY_SUBMIT",
            status_str,
        )

        return {
            "order_id": order_id,
            "client_order_id": client_order_id,
            "symbol": symbol,
            "quantity": order_req_data["quantity"],
            "entry_price": order_req_data["entry_price"],
            "market_price": market_price,
            "stop_loss_price": order_req_data["stop_loss_price"],
            "take_profit_price": take_profit_price,
            "status": status_str,
            "opend_status": opend_status,
        }

    def _dispatch_wake_async(self, label: str, cycle_id: str, ticker_label: str, fn) -> Dict[str, Any]:
        """Submits a Paperclip wake call to a bounded background executor with error logging."""
        def _runner():
            try:
                fn()
            except Exception as exc:
                logger.error(
                    "%s ASYNC_WAKE_FAILURE %s error=%s",
                    label,
                    format_log_context(run_id=cycle_id, ticker=ticker_label),
                    exc,
                    exc_info=True,
                )
        executor = getattr(self, "_wake_executor", None)
        if executor is not None:
            executor.submit(_runner)
        else:
            _runner()
        return {"status": "QUEUED_ASYNC"}

    def record_agent_deliberation(
        self,
        cycle_id: str,
        symbol: str,
        agent: str,
        analysis: Dict[str, Any],
        wake_next: bool = True,
        async_wake: bool = False,
    ) -> Dict[str, Any]:
        """
        Records a real Paperclip agent's deliberation (Tariq, Nawwar, Haziq, or Danial)
        for a given cycle_id and symbol, and dispatches the next pipeline stage.
        """
        agent_key = str(agent or "").strip().lower()
        if agent_key not in ("tariq", "nawwar", "haziq", "danial"):
            raise ValueError(f"Unsupported agent '{agent}'. Must be one of: tariq, nawwar, haziq, danial.")

        start_ns = time_mod.monotonic_ns()
        tag = format_agent_tag(agent_key)
        now_utc = datetime.now(timezone.utc)
        sym = str(symbol or "").strip().upper()
        if sym and not sym.startswith("US.") and "." not in sym:
            sym = f"US.{sym}"
        ticker_label = sym or "N/A"
        corr = format_log_context(run_id=cycle_id, ticker=ticker_label)

        logger.info("%s TRIGGER %s source=deliberation_api", tag, corr)

        if getattr(self, "dispatcher", None) and hasattr(self.dispatcher, "update_agent_state"):
            self.dispatcher.update_agent_state(
                agent_key,
                status="completed",
                reason=f"Deliberation submitted for {ticker_label}",
                cycle_id=cycle_id,
            )

        try:
            return self._record_agent_deliberation_body(
                cycle_id=cycle_id,
                sym=sym,
                ticker_label=ticker_label,
                agent_key=agent_key,
                tag=tag,
                analysis=analysis,
                wake_next=wake_next,
                async_wake=async_wake,
                now_utc=now_utc,
                start_ns=start_ns,
            )
        except Exception as e:
            duration_ms = (time_mod.monotonic_ns() - start_ns) / 1_000_000.0
            logger.error(
                "%s FAILURE %s error=%s",
                tag,
                format_log_context(run_id=cycle_id, ticker=ticker_label, duration_ms=duration_ms),
                e,
            )
            raise

    def _record_agent_deliberation_body(
        self,
        cycle_id: str,
        sym: str,
        ticker_label: str,
        agent_key: str,
        tag: str,
        analysis: Dict[str, Any],
        wake_next: bool,
        async_wake: bool,
        now_utc: datetime,
        start_ns: int,
    ) -> Dict[str, Any]:
        pending_wakes = []
        with self._get_connection() as conn:
            cand_row = conn.execute(
                "SELECT flow_type, candidate_json, status, created_at FROM pipeline_candidates WHERE cycle_id = ? AND symbol = ?",
                (cycle_id, sym),
            ).fetchone()
            prior_cand_status = str(cand_row["status"]).upper() if cand_row else None
            try:
                candidate = json.loads(cand_row["candidate_json"]) if cand_row else {"symbol": sym}
            except (ValueError, TypeError) as e:
                raise ValueError(f"Malformed candidate_json for {ticker_label}: {e}") from e
            flow_type = cand_row["flow_type"] if cand_row else ("SELL" if candidate.get("is_held") and not candidate.get("allow_scale_in") else "BUY")
            mode = _resolve_effective_mode(candidate=candidate)

            delib_row = conn.execute(
                "SELECT * FROM agent_deliberations WHERE cycle_id = ? AND symbol = ?",
                (cycle_id, sym),
            ).fetchone()

            if delib_row is None:
                tariq_data: Dict[str, Any] = {}
                nawwar_data: Dict[str, Any] = {}
                haziq_data: Dict[str, Any] = {}
                danial_data: Dict[str, Any] = {}
                stage_reached = "L1_PENDING"
                final_decision = "PENDING"
                order_id = None
                client_order_id = f"ORDER-{uuid.uuid4().hex[:8]}"
            else:
                try:
                    tariq_data = json.loads(delib_row["tariq_analysis"])
                    nawwar_data = json.loads(delib_row["nawwar_analysis"])
                    haziq_data = json.loads(delib_row["haziq_synthesis"])
                    danial_data = json.loads(delib_row["danial_audit"])
                except (ValueError, TypeError) as e:
                    raise ValueError(f"Malformed deliberation JSON for {ticker_label}: {e}") from e
                stage_reached = delib_row["stage_reached"]
                final_decision = delib_row["final_decision"]
                order_id = delib_row["order_id"]
                client_order_id = delib_row["client_order_id"]

            normalized_analysis = _normalize_deliberation_aliases(agent_key, analysis, flow_type=flow_type)
            def _normalize_agent_mode(agent_label: str, payload: Dict[str, Any]) -> None:
                raw_tm = payload.get("trading_mode")
                if isinstance(raw_tm, bool):
                    logger.warning(
                        "%s MODE_NORMALIZED %s reported=%r authoritative=%s",
                        agent_label,
                        format_log_context(run_id=cycle_id, ticker=ticker_label),
                        raw_tm,
                        mode,
                    )
                    payload["reported_trading_mode"] = raw_tm
                elif raw_tm is not None:
                    raw_tm_norm = str(raw_tm).strip().upper()
                    if raw_tm_norm and raw_tm_norm != mode:
                        logger.warning(
                            "%s MODE_NORMALIZED %s reported=%r authoritative=%s",
                            agent_label,
                            format_log_context(run_id=cycle_id, ticker=ticker_label),
                            raw_tm,
                            mode,
                        )
                        payload["reported_trading_mode"] = raw_tm
                payload["trading_mode"] = mode

            def _coerce_strict_passed(agent_label: str, payload: Dict[str, Any]) -> bool:
                raw_passed = payload.get("passed")
                if isinstance(raw_passed, bool):
                    return raw_passed
                if raw_passed is not None:
                    logger.warning(
                        "%s INVALID_PASSED_TYPE %s value=%r; coercing to False",
                        agent_label,
                        format_log_context(run_id=cycle_id, ticker=ticker_label),
                        raw_passed,
                    )
                payload["passed"] = False
                return False

            def _parse_score(val: Any) -> Optional[float]:
                if val is None or isinstance(val, bool):
                    return None
                if isinstance(val, str) and not val.strip():
                    return None
                try:
                    num = float(val)
                    return num if (math.isfinite(num) and 0.0 <= num <= 100.0) else None
                except (TypeError, ValueError):
                    return None

            def _json_safe_raw(val: Any) -> Any:
                if isinstance(val, float) and not math.isfinite(val):
                    return str(val)
                if isinstance(val, dict):
                    return {k: _json_safe_raw(v) for k, v in val.items()}
                if isinstance(val, (list, tuple)):
                    return [_json_safe_raw(v) for v in val]
                return val

            if agent_key == "tariq":
                tariq_data = _json_safe_raw(normalized_analysis)
                if isinstance(tariq_data, dict):
                    _normalize_agent_mode("[Tariq] [L1]", tariq_data)
                    passed_flag = _coerce_strict_passed("[Tariq] [L1]", tariq_data)
                    raw_s_tech = tariq_data.get("s_tech")
                    s_tech_l1 = _parse_score(raw_s_tech)
                    if raw_s_tech is not None and s_tech_l1 is None:
                        logger.warning(
                            "[Tariq] [L1] INVALID_S_TECH %s value=%r",
                            format_log_context(run_id=cycle_id, ticker=ticker_label),
                            raw_s_tech,
                        )
                    min_tech = BridgeConfig.get_min_s_tech()
                    if flow_type != "SELL" and passed_flag:
                        if s_tech_l1 is None:
                            logger.warning(
                                "[Tariq] [L1] OVERRIDE_PASSED_MISSING_SCORE %s mode=%s raw=%r",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                mode,
                                raw_s_tech,
                            )
                            tariq_data["passed"] = False
                            tariq_data["fail_fast"] = True
                        elif s_tech_l1 < min_tech:
                            logger.warning(
                                "[Tariq] [L1] OVERRIDE_PASSED %s mode=%s s_tech=%.2f threshold=%.1f",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                mode,
                                s_tech_l1,
                                min_tech,
                            )
                            tariq_data["passed"] = False
                            tariq_data["fail_fast"] = True
            elif agent_key == "nawwar":
                nawwar_data = _json_safe_raw(normalized_analysis)
                if isinstance(nawwar_data, dict):
                    _normalize_agent_mode("[Nawwar] [L1]", nawwar_data)
                    passed_flag = _coerce_strict_passed("[Nawwar] [L1]", nawwar_data)
                    raw_sent_norm = nawwar_data.get("s_sent_norm")
                    sent_norm_val = _parse_score(raw_sent_norm)
                    if raw_sent_norm is not None and sent_norm_val is None:
                        logger.warning(
                            "[Nawwar] [L1] INVALID_S_SENT_NORM %s value=%r",
                            format_log_context(run_id=cycle_id, ticker=ticker_label),
                            raw_sent_norm,
                        )
                    nawwar_rules = BridgeConfig.get_mode_scoring_rules(mode)
                    sent_gate = float(nawwar_rules["min_s_sent_norm"])
                    if flow_type != "SELL" and passed_flag:
                        def _is_flag_triggered(val: Any) -> bool:
                            if val is True:
                                return True
                            if isinstance(val, (int, float)) and not isinstance(val, bool):
                                return val != 0
                            if isinstance(val, str):
                                return val.strip().lower() in ("true", "1", "yes", "y")
                            return False

                        hb_keys = [
                            "buyout_hard_block",
                            "earnings_today",
                            "earnings_within_5d",
                            "earnings_within_gate",
                            "fomc_macro_risk",
                        ]
                        if nawwar_rules["trading_mode"] == "SWING":
                            hb_keys.extend(["earnings_within_14d", "macro_calendar_risk"])
                        hard_block_flags = [
                            name for name in hb_keys if _is_flag_triggered(nawwar_data.get(name))
                        ]
                        if hard_block_flags:
                            logger.warning(
                                "[Nawwar] [L1] OVERRIDE_PASSED_HARD_BLOCK %s mode=%s flags=%s",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                nawwar_rules["trading_mode"],
                                ",".join(hard_block_flags),
                            )
                            nawwar_data["passed"] = False
                            nawwar_data["fail_fast"] = True
                        elif sent_norm_val is None:
                            logger.warning(
                                "[Nawwar] [L1] OVERRIDE_PASSED_MISSING_SCORE %s mode=%s raw=%r",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                nawwar_rules["trading_mode"],
                                raw_sent_norm,
                            )
                            nawwar_data["passed"] = False
                            nawwar_data["fail_fast"] = True
                        elif sent_norm_val < sent_gate:
                            logger.warning(
                                "[Nawwar] [L1] OVERRIDE_PASSED %s mode=%s s_sent_norm=%.2f threshold=%.1f",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                nawwar_rules["trading_mode"],
                                sent_norm_val,
                                sent_gate,
                            )
                            nawwar_data["passed"] = False
                            nawwar_data["fail_fast"] = True
            elif agent_key == "haziq":
                haziq_data = _json_safe_raw(normalized_analysis)
                if isinstance(haziq_data, dict):
                    _normalize_agent_mode("[Haziq] [L2]", haziq_data)
                    passed_flag = _coerce_strict_passed("[Haziq] [L2]", haziq_data) if flow_type != "SELL" else False

                    if flow_type != "SELL":
                        if passed_flag and (
                            not isinstance(tariq_data, dict)
                            or tariq_data.get("passed") is not True
                            or not isinstance(nawwar_data, dict)
                            or nawwar_data.get("passed") is not True
                        ):
                            logger.warning(
                                "[Haziq] [L2] OVERRIDE_PASSED_L1_NOT_PASSED %s mode=%s tariq_passed=%r nawwar_passed=%r",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                mode,
                                tariq_data.get("passed") if isinstance(tariq_data, dict) else None,
                                nawwar_data.get("passed") if isinstance(nawwar_data, dict) else None,
                            )
                            haziq_data["passed"] = False
                            passed_flag = False
                        h_rules = BridgeConfig.get_mode_scoring_rules(mode)
                        raw_s_tech_src = tariq_data.get("s_tech") if isinstance(tariq_data, dict) else None
                        raw_s_sent_src = nawwar_data.get("s_sent_norm") if isinstance(nawwar_data, dict) else None
                        s_tech_val = _parse_score(raw_s_tech_src)
                        s_sent_val = _parse_score(raw_s_sent_src)
                        raw_reported_total = haziq_data.get("s_total")
                        reported_total_val = _parse_score(raw_reported_total)

                        if s_tech_val is not None and s_sent_val is not None:
                            expected_s_total = calculate_composite_score(
                                s_tech_val, s_sent_val, trading_mode=h_rules["trading_mode"]
                            )
                            if reported_total_val is None:
                                if raw_reported_total is not None:
                                    logger.warning(
                                        "[Haziq] [L2] INVALID_S_TOTAL %s mode=%s reported=%r expected=%.2f",
                                        format_log_context(run_id=cycle_id, ticker=ticker_label),
                                        h_rules["trading_mode"],
                                        raw_reported_total,
                                        expected_s_total,
                                    )
                                    haziq_data["reported_s_total"] = raw_reported_total
                                else:
                                    logger.warning(
                                        "[Haziq] [L2] MISSING_S_TOTAL %s mode=%s backfilled=%.2f",
                                        format_log_context(run_id=cycle_id, ticker=ticker_label),
                                        h_rules["trading_mode"],
                                        expected_s_total,
                                    )
                                haziq_data["s_total"] = expected_s_total
                            else:
                                delta = abs(reported_total_val - expected_s_total)
                                if delta > 0.5:
                                    logger.warning(
                                        "[Haziq] [L2] S_TOTAL_MISMATCH %s mode=%s reported=%.2f expected=%.2f delta=%.2f formula=%s",
                                        format_log_context(run_id=cycle_id, ticker=ticker_label),
                                        h_rules["trading_mode"],
                                        reported_total_val,
                                        expected_s_total,
                                        delta,
                                        h_rules["formula_label"],
                                    )
                                    haziq_data["reported_s_total"] = reported_total_val
                                elif delta > 0.0:
                                    haziq_data["reported_s_total"] = reported_total_val
                                haziq_data["s_total"] = expected_s_total

                            effective_total = expected_s_total
                            if passed_flag and (
                                effective_total < float(h_rules["min_s_total"])
                                or s_tech_val < float(h_rules["min_s_tech"])
                                or s_sent_val < float(h_rules["min_s_sent_norm"])
                            ):
                                logger.warning(
                                    "[Haziq] [L2] OVERRIDE_PASSED %s mode=%s s_total=%.2f s_tech=%.2f s_sent_norm=%.2f",
                                    format_log_context(run_id=cycle_id, ticker=ticker_label),
                                    h_rules["trading_mode"],
                                    effective_total,
                                    s_tech_val,
                                    s_sent_val,
                                )
                                haziq_data["passed"] = False
                        else:
                            logger.warning(
                                "[Haziq] [L2] MISSING_OR_INVALID_SUBSCORE %s mode=%s s_tech=%r s_sent_norm=%r",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                h_rules["trading_mode"],
                                raw_s_tech_src,
                                raw_s_sent_src,
                            )
                            if reported_total_val is None and raw_reported_total is not None:
                                haziq_data["reported_s_total"] = raw_reported_total
                                haziq_data["s_total"] = None
                            if passed_flag:
                                haziq_data["passed"] = False
            elif agent_key == "danial":
                danial_data = _json_safe_raw(normalized_analysis)
                if isinstance(danial_data, dict):
                    _normalize_agent_mode("[Danial] [L3]", danial_data)
                    danial_passed = _coerce_strict_passed("[Danial] [L3]", danial_data)
                    if flow_type != "SELL" and danial_passed and (
                        not isinstance(tariq_data, dict)
                        or tariq_data.get("passed") is not True
                        or not isinstance(nawwar_data, dict)
                        or nawwar_data.get("passed") is not True
                        or not isinstance(haziq_data, dict)
                        or haziq_data.get("passed") is not True
                    ):
                        logger.warning(
                            "[Danial] [L3] OVERRIDE_PASSED_PREREQ_NOT_PASSED %s mode=%s tariq=%r nawwar=%r haziq=%r",
                            format_log_context(run_id=cycle_id, ticker=ticker_label),
                            mode,
                            tariq_data.get("passed") if isinstance(tariq_data, dict) else None,
                            nawwar_data.get("passed") if isinstance(nawwar_data, dict) else None,
                            haziq_data.get("passed") if isinstance(haziq_data, dict) else None,
                        )
                        danial_data["passed"] = False
                        danial_data["rejection_reason"] = "PREREQUISITE_STAGE_NOT_PASSED"

            order_result = None
            wake_result = None
            l1_just_completed = False

            if agent_key in ("tariq", "nawwar"):
                already_past_l1 = cand_row is not None and prior_cand_status not in _L1_PENDING_STATUSES
                if tariq_data and nawwar_data and not already_past_l1:
                    l1_just_completed = True
                    l1_passed = bool(tariq_data.get("passed")) and bool(nawwar_data.get("passed"))
                    if flow_type == "SELL":
                        stage_reached = "L1_SELL_EVALUATED"
                        final_decision = "PENDING_L2_HAZIQ_EXIT_EVAL"
                        if not (wake_next and getattr(self, "dispatcher", None)):
                            logger.info(
                                "[Haziq] [L2] SKIPPED_HANDOFF %s reason=wake_next_disabled flow_type=SELL",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                            )
                    elif l1_passed:
                        stage_reached = "L1_PASSED"
                        final_decision = "PENDING_L2_HAZIQ"
                        conn.execute(
                            "UPDATE simulation_cycles SET passed_l1 = passed_l1 + 1 WHERE cycle_id = ?",
                            (cycle_id,),
                        )
                        if not (wake_next and getattr(self, "dispatcher", None)):
                            logger.info(
                                "[Haziq] [L2] SKIPPED_HANDOFF %s reason=wake_next_disabled flow_type=BUY",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                            )
                    else:
                        if not tariq_data.get("passed"):
                            stage_reached = "L1_TECHNICAL"
                            final_decision = "REJECTED_TARIQ_TECHNICAL_SCORE"
                        else:
                            stage_reached = "L1_SENTIMENT"
                            final_decision = (
                                "REJECTED_NAWWAR_BUYOUT_HARD_BLOCK"
                                if nawwar_data.get("buyout_hard_block")
                                else "REJECTED_NAWWAR_SENTIMENT_GATE"
                            )
                        logger.warning(
                            "[Haziq] [L2] SKIPPED_HANDOFF %s reason=%s",
                            format_log_context(run_id=cycle_id, ticker=ticker_label),
                            final_decision,
                        )
                else:
                    stage_reached = f"L1_{agent_key.upper()}_RECEIVED"

            elif agent_key == "haziq":
                if flow_type == "SELL":
                    held_action = str(haziq_data.get("held_action", "HOLD")).upper()
                    if held_action == "EXIT_REQUEST":
                        stage_reached = "L2_EARLY_EXIT"
                        cooldown_s = BridgeConfig.get_post_tp1_early_exit_cooldown_seconds()
                        cooldown_active = False
                        if cooldown_s > 0:
                            held_qty_raw = candidate.get("held_qty")
                            held_qty_val = None
                            if held_qty_raw is not None and not isinstance(held_qty_raw, bool):
                                try:
                                    parsed_hq = float(held_qty_raw)
                                    if math.isfinite(parsed_hq) and parsed_hq != 0.0:
                                        held_qty_val = parsed_hq
                                except (ValueError, TypeError):
                                    held_qty_val = None
                            if held_qty_val is not None:
                                expected_entry_side = "SELL" if held_qty_val < 0 else "BUY"
                                active_entry_row = conn.execute(
                                    """
                                    SELECT id, order_side FROM paper_orders
                                    WHERE symbol = ? AND order_side = ? AND status = 'FILLED'
                                      AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                                      AND COALESCE(source, '') != 'AGENT_EARLY_EXIT'
                                    ORDER BY id DESC LIMIT 1
                                    """,
                                    (sym, expected_entry_side),
                                ).fetchone()
                                tp1_exit_side = "BUY" if held_qty_val < 0 else "SELL"
                            else:
                                active_entry_row = conn.execute(
                                    """
                                    SELECT id, order_side FROM paper_orders
                                    WHERE symbol = ? AND status = 'FILLED'
                                      AND order_side IN ('BUY', 'SELL')
                                      AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                                      AND COALESCE(source, '') != 'AGENT_EARLY_EXIT'
                                    ORDER BY id DESC LIMIT 1
                                    """,
                                    (sym,),
                                ).fetchone()
                                if active_entry_row and active_entry_row["order_side"]:
                                    tp1_exit_side = "BUY" if str(active_entry_row["order_side"]).upper() == "SELL" else "SELL"
                                else:
                                    tp1_exit_side = "SELL"
                            min_tp1_id = int(active_entry_row["id"]) if active_entry_row else 0
                            tp1_recent = conn.execute(
                                """
                                SELECT created_at FROM paper_orders
                                WHERE symbol = ? AND order_side = ? AND status = 'FILLED'
                                  AND source = 'EXIT_SENTINEL_TP1' AND id > ?
                                ORDER BY id DESC LIMIT 1
                                """,
                                (sym, tp1_exit_side, min_tp1_id),
                            ).fetchone()
                            if tp1_recent and tp1_recent["created_at"]:
                                try:
                                    tp1_dt = datetime.fromisoformat(str(tp1_recent["created_at"]).replace("Z", "+00:00"))
                                    if tp1_dt.tzinfo is None:
                                        tp1_dt = tp1_dt.replace(tzinfo=timezone.utc)
                                    tp1_age = (datetime.now(timezone.utc) - tp1_dt.astimezone(timezone.utc)).total_seconds()
                                    if tp1_age < 0.0:
                                        logger.warning(
                                            "[Haziq] [L2_EARLY_EXIT] Negative TP1 age %.1fs for %s (clock skew/future created_at=%r); skipping cooldown.",
                                            tp1_age, sym, tp1_recent["created_at"],
                                        )
                                    elif tp1_age < cooldown_s:
                                        cooldown_active = True
                                        final_decision = "POST_TP1_COOLDOWN_ACTIVE"
                                        logger.info(
                                            "[Haziq] [L2_EARLY_EXIT] Deferring exit for %s: EXIT_SENTINEL_TP1 filled %.1fs ago (< %ds cooldown).",
                                            sym, tp1_age, cooldown_s,
                                        )
                                except (ValueError, TypeError) as ts_err:
                                    logger.warning("Invalid TP1 created_at=%r for %s: %s", tp1_recent["created_at"], sym, ts_err)
                        if not cooldown_active:
                            final_decision = "AGENT_EARLY_EXIT_DISPATCHED"
                            exit_qty = haziq_data.get("quantity") or candidate.get("held_qty")
                            conn.commit()
                            exit_res = self.execute_position_exit(
                                symbol=sym,
                                quantity=abs(int(exit_qty)) if exit_qty is not None else None,
                                reason=str(haziq_data.get("reason") or "AGENT_EARLY_EXIT"),
                                exit_price=haziq_data.get("exit_price"),
                            )
                            if exit_res.get("success") and not exit_res.get("skipped"):
                                order_id = exit_res.get("order_id")
                                client_order_id = exit_res.get("client_order_id")
                                order_result = exit_res
                                conn.execute(
                                    "UPDATE simulation_cycles SET orders_placed = orders_placed + 1 WHERE cycle_id = ?",
                                    (cycle_id,),
                                )
                            elif exit_res.get("skip_code") == "SENTINEL_EXIT_IN_FLIGHT":
                                final_decision = "SKIPPED_SENTINEL_EXIT_IN_FLIGHT"
                            elif exit_res.get("skipped") or exit_res.get("retry_next_cycle"):
                                final_decision = "AGENT_EARLY_EXIT_RETRY_DEFERRED"
                            else:
                                final_decision = "AGENT_EARLY_EXIT_FAILED"
                    else:
                        stage_reached = "ACTIVE_WATCH"
                        final_decision = "HOLD_POSITION_MAINTAINED"
                else:
                    if haziq_data.get("passed"):
                        stage_reached = "L2_PASSED"
                        final_decision = "PENDING_L3_DANIAL"
                        conn.execute(
                            "UPDATE simulation_cycles SET passed_l2 = passed_l2 + 1 WHERE cycle_id = ?",
                            (cycle_id,),
                        )
                        if wake_next and getattr(self, "dispatcher", None):
                            _l3_payload = {"symbol": sym, "candidate": candidate, "haziq": haziq_data}
                            if async_wake:
                                pending_wakes.append(("[Danial] [L3]", lambda p=_l3_payload: self.dispatcher.haziq_wake_danial(p, cycle_id=cycle_id)))
                                wake_result = {"status": "QUEUED_ASYNC"}
                            else:
                                wake_result = self.dispatcher.haziq_wake_danial(_l3_payload, cycle_id=cycle_id)
                        else:
                            logger.info(
                                "[Danial] [L3] SKIPPED_HANDOFF %s reason=wake_next_disabled",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                            )
                    else:
                        stage_reached = "L2_STRATEGY"
                        haziq_mode = BridgeConfig.get_mode_scoring_rules(mode)["trading_mode"]
                        final_decision = _classify_haziq_rejection_reason(
                            analysis=haziq_data,
                            tariq_data=tariq_data,
                            nawwar_data=nawwar_data,
                            mode=haziq_mode,
                            is_held=bool(haziq_data.get("is_held") or candidate.get("is_held")),
                            allow_scale_in=bool(haziq_data.get("allow_scale_in") or candidate.get("allow_scale_in")),
                        )
                        logger.warning(
                            "[Danial] [L3] SKIPPED_HANDOFF %s reason=%s",
                            format_log_context(run_id=cycle_id, ticker=ticker_label),
                            final_decision,
                        )

            elif agent_key == "danial":
                if not (danial_data.get("passed") is True):
                    stage_reached = "L3_RISK"
                    reason = danial_data.get("rejection_reason") or "HARD_RULE_VIOLATION"
                    final_decision = f"REJECTED_DANIAL_HARD_RULES ({reason})"
                elif self.get_pause_buying_status():
                    stage_reached = "L4_PAUSE_ABORT"
                    final_decision = "ABORTED_L4_PAUSE_BUYING_ACTIVE"
                    logger.warning(
                        "[Danial] [L3] SKIPPED_PAUSE_BUYING %s decision=%s",
                        format_log_context(run_id=cycle_id, ticker=ticker_label),
                        final_decision,
                    )
                else:
                    order_req_data = danial_data.get("order_request")
                    if order_req_data:
                        tp_raw = haziq_data.get("take_profit_price") or order_req_data.get("take_profit_price")
                        if tp_raw is None:
                            fallback_entry = (
                                order_req_data.get("entry_price")
                                or haziq_data.get("entry_price")
                                or candidate.get("price")
                                or 0.0
                            )
                            if float(fallback_entry) <= 0:
                                raise ValueError(f"Missing entry_price/take_profit_price for {sym} order_request")
                            tp_raw = float(fallback_entry) * 1.15
                        conn.commit()
                        order_result = self._submit_approved_buy_order(
                            cycle_id=cycle_id,
                            symbol=sym,
                            order_req_data=order_req_data,
                            take_profit_price=float(tp_raw),
                            candidate=candidate,
                            mode=mode,
                            tariq_analysis=tariq_data,
                            nawwar_analysis=nawwar_data,
                            candidate_created_at=cand_row["created_at"] if cand_row else None,
                        )
                        order_id = order_result.get("order_id")
                        client_order_id = order_result.get("client_order_id")
                        order_status = str(order_result.get("status") or "").upper()
                        if order_result.get("success") is False or order_status in ("REJECTED", "FAILED", "CANCELLED"):
                            stage_reached = "L3_RISK"
                            reject_msg = order_result.get("message") or f"Order {order_status or 'REJECTED'}"
                            final_decision = f"REJECTED_BACKEND_GUARDRAIL ({reject_msg})"
                        else:
                            conn.execute(
                                "UPDATE simulation_cycles SET passed_l3 = passed_l3 + 1, orders_placed = orders_placed + 1 WHERE cycle_id = ?",
                                (cycle_id,),
                            )
                            stage_reached = "L4_DISPATCH"
                            final_decision = "APPROVED_FOR_EXECUTION"
                    else:
                        conn.execute(
                            "UPDATE simulation_cycles SET passed_l3 = passed_l3 + 1 WHERE cycle_id = ?",
                            (cycle_id,),
                        )
                        stage_reached = "L4_DISPATCH"
                        final_decision = "APPROVED_FOR_EXECUTION"

            if delib_row is None:
                conn.execute("""
                    INSERT INTO agent_deliberations (
                        cycle_id, symbol, timestamp, stage_reached, final_decision,
                        tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit,
                        order_id, client_order_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    cycle_id,
                    sym,
                    now_utc.isoformat(),
                    stage_reached,
                    final_decision,
                    json.dumps(tariq_data),
                    json.dumps(nawwar_data),
                    json.dumps(haziq_data),
                    json.dumps(danial_data),
                    order_id,
                    client_order_id,
                ))
            else:
                conn.execute("""
                    UPDATE agent_deliberations
                    SET timestamp = ?, stage_reached = ?, final_decision = ?,
                        tariq_analysis = ?, nawwar_analysis = ?, haziq_synthesis = ?, danial_audit = ?,
                        order_id = ?, client_order_id = ?
                    WHERE cycle_id = ? AND symbol = ?
                """, (
                    now_utc.isoformat(),
                    stage_reached,
                    final_decision,
                    json.dumps(tariq_data),
                    json.dumps(nawwar_data),
                    json.dumps(haziq_data),
                    json.dumps(danial_data),
                    order_id,
                    client_order_id,
                    cycle_id,
                    sym,
                ))

            if cand_row is not None:
                conn.execute(
                    "UPDATE pipeline_candidates SET status = ? WHERE cycle_id = ? AND symbol = ?",
                    (stage_reached, cycle_id, sym),
                )
                placeholders = ",".join("?" for _ in _NON_TERMINAL_CANDIDATE_STATUSES)
                remaining_row = conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM pipeline_candidates WHERE cycle_id = ? AND status IN ({placeholders})",
                    (cycle_id, *_NON_TERMINAL_CANDIDATE_STATUSES),
                ).fetchone()
                if remaining_row and remaining_row["cnt"] == 0:
                    conn.execute(
                        "UPDATE simulation_cycles SET status = 'COMPLETED' WHERE cycle_id = ? AND status = 'DISPATCHED_TO_PAPERCLIP'",
                        (cycle_id,),
                    )

                if (
                    agent_key == "danial"
                    and wake_next
                    and getattr(self, "dispatcher", None)
                    and hasattr(self.dispatcher, "haziq_wake_danial")
                ):
                    with self._l3_wake_lock:
                        next_l3_row = conn.execute(
                            """
                            SELECT pc.symbol, pc.candidate_json, ad.haziq_synthesis
                            FROM pipeline_candidates pc
                            LEFT JOIN agent_deliberations ad
                              ON ad.cycle_id = pc.cycle_id AND ad.symbol = pc.symbol
                            WHERE pc.cycle_id = ? AND pc.status = 'L2_PASSED'
                            ORDER BY pc.id ASC LIMIT 1
                            """,
                            (cycle_id,),
                        ).fetchone()
                        if next_l3_row:
                            next_sym = next_l3_row["symbol"]
                            try:
                                next_cand = json.loads(next_l3_row["candidate_json"]) if next_l3_row["candidate_json"] else {"symbol": next_sym}
                            except (ValueError, TypeError):
                                next_cand = {"symbol": next_sym}
                            try:
                                next_haziq = json.loads(next_l3_row["haziq_synthesis"]) if next_l3_row["haziq_synthesis"] else {}
                            except (ValueError, TypeError):
                                next_haziq = {}
                            if not next_haziq:
                                logger.warning(
                                    "[Danial] [L3] Skipping auto-chain for %s (cycle=%s): empty haziq_synthesis.",
                                    next_sym,
                                    cycle_id,
                                )
                            else:
                                next_payload = {"symbol": next_sym, "candidate": next_cand, "haziq": next_haziq}

                                def _chain_next_l3(payload=next_payload, cid=cycle_id, target_sym=next_sym) -> Dict[str, Any]:
                                    max_attempts = 6
                                    retry_sleep_s = 5.0
                                    last_res: Dict[str, Any] = {}
                                    for attempt in range(1, max_attempts + 1):
                                        with self._get_connection() as check_conn:
                                            st_row = check_conn.execute(
                                                "SELECT status FROM pipeline_candidates WHERE cycle_id = ? AND symbol = ?",
                                                (cid, target_sym),
                                            ).fetchone()
                                        if not st_row or str(st_row["status"]).upper() != "L2_PASSED":
                                            return {"status": "SKIPPED_ALREADY_PROCESSED", "symbol": target_sym}
                                        try:
                                            last_res = self.dispatcher.haziq_wake_danial(payload, cycle_id=cid)
                                        except Exception as exc:
                                            logger.warning(
                                                "[Danial] [L3] Auto-chain wake error for %s (cycle=%s, attempt=%d/%d): %s",
                                                target_sym,
                                                cid,
                                                attempt,
                                                max_attempts,
                                                exc,
                                            )
                                            return {"status": "FAILED", "symbol": target_sym, "error": str(exc)}
                                        l3_info = last_res.get("l3_danial") if isinstance(last_res, dict) else None
                                        l3_status = str(l3_info.get("status") or "").upper() if isinstance(l3_info, dict) else ""
                                        if l3_status not in ("SKIPPED_RUNNING", "IN_PROGRESS_SKIPPED"):
                                            return last_res
                                        if attempt < max_attempts:
                                            time_mod.sleep(retry_sleep_s)
                                    logger.warning(
                                        "[Danial] [L3] Auto-chain for %s (cycle=%s) remained busy after %d attempts; leaving for reconciler.",
                                        target_sym,
                                        cid,
                                        max_attempts,
                                    )
                                    return last_res

                                conn.commit()
                                if async_wake:
                                    pending_wakes.append(("[Danial] [L3-CHAIN]", _chain_next_l3))
                                else:
                                    wake_result = _chain_next_l3()

                if l1_just_completed and wake_next and getattr(self, "dispatcher", None):
                    with self._l2_wake_lock:
                        l1_ph = ",".join("?" for _ in _L1_PENDING_STATUSES)
                        l1_rem_row = conn.execute(
                            f"SELECT COUNT(*) AS cnt FROM pipeline_candidates WHERE cycle_id = ? AND status IN ({l1_ph})",
                            (cycle_id, *_L1_PENDING_STATUSES),
                        ).fetchone()
                        if l1_rem_row and int(l1_rem_row["cnt"]) == 0:
                            l2_batch, batch_flow_type = self._collect_l2_ready_batch(conn, cycle_id)
                            if l2_batch:
                                conn.commit()
                                if async_wake:
                                    pending_wakes.append(("[Haziq] [L2]", lambda b=l2_batch, ft=batch_flow_type: self.dispatcher.aggregate_and_wake_haziq(b, cycle_id=cycle_id, flow_type=ft)))
                                    wake_result = {"status": "QUEUED_ASYNC"}
                                else:
                                    wake_result = self.dispatcher.aggregate_and_wake_haziq(
                                        l2_batch,
                                        cycle_id=cycle_id,
                                        flow_type=batch_flow_type,
                                    )
                            else:
                                conn.commit()
                        else:
                            logger.info(
                                "[Haziq] [L2] DEFERRED_L1_BARRIER %s remaining_l1=%d",
                                format_log_context(run_id=cycle_id, ticker=ticker_label),
                                int(l1_rem_row["cnt"]) if l1_rem_row else 0,
                            )
                            conn.commit()
                else:
                    conn.commit()
            else:
                conn.commit()
                if (
                    l1_just_completed
                    and stage_reached in _L2_READY_STATUSES
                    and wake_next
                    and getattr(self, "dispatcher", None)
                ):
                    _l2_single = [{"symbol": sym, "flow_type": flow_type, "tariq": tariq_data, "nawwar": nawwar_data}]
                    if async_wake:
                        pending_wakes.append(("[Haziq] [L2]", lambda b=_l2_single, ft=flow_type: self.dispatcher.aggregate_and_wake_haziq(b, cycle_id=cycle_id, flow_type=ft)))
                        wake_result = {"status": "QUEUED_ASYNC"}
                    else:
                        wake_result = self.dispatcher.aggregate_and_wake_haziq(
                            _l2_single,
                            cycle_id=cycle_id,
                            flow_type=flow_type,
                        )

        duration_ms = (time_mod.monotonic_ns() - start_ns) / 1_000_000.0
        logger.info(
            "%s COMPLETION %s flow_type=%s stage=%s decision=%s",
            tag,
            format_log_context(run_id=cycle_id, ticker=ticker_label, duration_ms=duration_ms),
            flow_type,
            stage_reached,
            final_decision,
        )

        for wake_label, wake_fn in pending_wakes:
            wake_result = self._dispatch_wake_async(wake_label, cycle_id, ticker_label, wake_fn)

        return {
            "status": "OK",
            "cycle_id": cycle_id,
            "symbol": sym,
            "flow_type": flow_type,
            "agent": agent_key,
            "stage_reached": stage_reached,
            "final_decision": final_decision,
            "order_id": order_id,
            "client_order_id": client_order_id,
            "order": order_result,
            "wake": wake_result,
        }

    # =========================================================================
    # Position Exit Execution & L4 Exit Sentinel Daemon
    # =========================================================================
    def _find_matching_open_exit_order(
        self,
        symbol: str,
        exit_side: str,
        quantity: int,
        price: float,
        market_only: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Returns an existing SUBMITTED/PENDING order matching symbol, side, quantity,
        and either (a) an open MARKET exit when market_only=True, or
        (b) matching rounded price (2 decimals >= $1, 4 decimals < $1) for limit orders.
        """
        if not symbol or not exit_side or quantity <= 0:
            return None
        target_qty = int(quantity)
        target_price: Optional[float] = None
        if not market_only:
            if price is None or isinstance(price, bool):
                return None
            try:
                price_f = float(price)
            except (TypeError, ValueError):
                return None
            if not math.isfinite(price_f) or price_f <= 0.0:
                return None
            target_price = round(price_f, 2) if price_f >= 1.0 else round(price_f, 4)
            if target_price <= 0.0:
                return None
        with self._get_connection() as conn:
            rows = conn.execute(
                """
                SELECT order_id, client_order_id, symbol, order_side, quantity, entry_price, status, source, order_type
                FROM paper_orders
                WHERE symbol = ? AND order_side = ? AND status IN ('SUBMITTED', 'PENDING')
                ORDER BY id DESC
                """,
                (symbol, exit_side),
            ).fetchall()
        for row in rows:
            row_qty = int(row["quantity"] or 0)
            if row_qty != target_qty:
                continue
            row_type = str(row["order_type"] or "").upper()
            row_src = str(row["source"] or "")
            if market_only:
                if row_type == "MARKET" or row_src == "EXIT_SENTINEL_DAY_TIME_EXIT":
                    return dict(row)
                continue
            if row_type == "MARKET":
                continue
            row_price = row["entry_price"]
            if row_price is None or isinstance(row_price, bool):
                continue
            try:
                rp_f = float(row_price)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(rp_f) or rp_f <= 0.0:
                continue
            row_rounded = round(rp_f, 2) if rp_f >= 1.0 else round(rp_f, 4)
            if row_rounded == target_price:
                return dict(row)
        return None

    def execute_position_exit(
        self,
        symbol: str,
        quantity: Optional[int] = None,
        reason: str = "AGENT_EARLY_EXIT",
        exit_price: Optional[float] = None,
        position_episode_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Executes a SELL order to OpenD gateway to liquidate/close open position,
        cancels open orders for the symbol, updates hard rules PDT tracking,
        and records the transaction in paper_orders.
        """
        start_ns = time_mod.monotonic_ns()
        if not self.get_trading_enabled_status():
            logger.info("[AgentPipeline] Trading is disabled (trading_enabled=False). Rejecting position exit for %s.", symbol)
            return {
                "success": False,
                "trading_disabled": True,
                "symbol": symbol,
                "message": "Trading is disabled in Settings. Position exit halted."
            }
        client = self.moomoo_client or get_moomoo_client()
        mode = getattr(self, "trading_mode", BridgeConfig.TRADING_MODE).upper()
        now_utc = datetime.now(timezone.utc)
        now_ny = datetime.now(NY_TZ)
        trade_date = now_ny.strftime("%Y-%m-%d")

        # Fail-closed: OpenD must be connected to execute a position exit (never fabricate FILLED offline)
        if not (client and hasattr(client, "is_connected") and client.is_connected()):
            return {
                "success": False,
                "symbol": symbol,
                "reason": reason,
                "status": "REJECTED",
                "message": f"OpenD is not connected; cannot execute {reason} exit for {symbol}."
            }

        # Query active positions to verify position exists and get qty & cost
        positions = client.query_positions()
        matching_pos = None
        for p in positions:
            code = str(p.get("code", "")).strip()
            clean_c = code.split(".")[-1] if "." in code else code
            clean_s = symbol.split(".")[-1] if "." in symbol else symbol
            if code == symbol or clean_c == clean_s:
                matching_pos = p
                break

        pos_qty = int(matching_pos.get("qty", 0)) if matching_pos else 0
        fallback_price, cost_price, nominal_price = _extract_position_prices(matching_pos)

        if pos_qty == 0:
            return {
                "success": False,
                "symbol": symbol,
                "reason": reason,
                "status": "REJECTED",
                "message": f"No active open position found for {symbol}."
            }

        is_short = pos_qty < 0
        abs_qty = abs(pos_qty)
        exit_side = "BUY" if is_short else "SELL"
        allowed, skip_reason, can_sell_qty = _assess_position_sellability(
            matching_pos, exit_side=exit_side, client=client
        )
        if not allowed:
            if can_sell_qty is not None and can_sell_qty <= 0:
                norm_ex_sym = _normalize_us_symbol(symbol)
                bare_ex_sym = norm_ex_sym[3:] if norm_ex_sym.startswith("US.") else norm_ex_sym
                in_flight_match = None
                try:
                    with self._get_connection() as conn:
                        ex_candidates = conn.execute(
                            """
                            SELECT order_id, symbol, status, source, created_at
                            FROM paper_orders
                            WHERE order_side = ?
                              AND UPPER(TRIM(symbol)) IN (?, ?)
                              AND source LIKE 'EXIT_SENTINEL%'
                            ORDER BY id DESC LIMIT 20
                            """,
                            (exit_side, bare_ex_sym, f"US.{bare_ex_sym}"),
                        ).fetchall()
                    now_if_dt = datetime.now(timezone.utc)
                    for ex_cand in ex_candidates:
                        if _normalize_us_symbol(ex_cand["symbol"]) != norm_ex_sym:
                            continue
                        ex_status = str(ex_cand["status"] or "").strip().upper()
                        if ex_status in ("CANCELLED", "CANCELED", "REJECTED", "EXPIRED", "FAILED"):
                            continue
                        ex_ts = ex_cand["created_at"]
                        if not ex_ts:
                            continue
                        try:
                            ex_dt = datetime.fromisoformat(str(ex_ts).replace("Z", "+00:00"))
                            if ex_dt.tzinfo is None:
                                ex_dt = ex_dt.replace(tzinfo=NY_TZ)
                            ex_age = (now_if_dt - ex_dt.astimezone(timezone.utc)).total_seconds()
                        except (ValueError, TypeError):
                            continue
                        if ex_age < 0.0:
                            logger.warning(
                                "[AgentPipeline] Negative sentinel exit age %.1fs for %s (clock skew/future created_at=%r); skipping in-flight match.",
                                ex_age, symbol, ex_ts,
                            )
                            continue
                        if ex_status in ("SUBMITTED", "PENDING"):
                            if ex_age <= 3600.0:
                                in_flight_match = ex_cand
                                break
                            continue
                        if ex_age <= 120.0:
                            in_flight_match = ex_cand
                            break
                except sqlite3.Error as if_err:
                    logger.warning("In-flight sentinel exit check failed for %s: %s", symbol, if_err)
                if in_flight_match is not None:
                    logger.info(
                        "[AgentPipeline] Skipping exit %s for %s: sentinel exit %s (%s) already in flight.",
                        reason, symbol, in_flight_match["order_id"], in_flight_match["source"],
                    )
                    return {
                        "success": False,
                        "skipped": True,
                        "skip_code": "SENTINEL_EXIT_IN_FLIGHT",
                        "symbol": symbol,
                        "reason": reason,
                        "status": "SKIPPED",
                        "message": f"Exit skipped for {symbol}: sentinel exit {in_flight_match['order_id']} ({in_flight_match['source']}) already in flight.",
                    }
            logger.warning(
                "[AgentPipeline] Rejecting exit %s for %s (%s): %s",
                reason, symbol, exit_side, skip_reason,
            )
            return {
                "success": False,
                "symbol": symbol,
                "reason": reason,
                "status": "REJECTED",
                "message": f"Exit rejected for {symbol}: {skip_reason}."
            }

        max_exit_qty = abs_qty
        if exit_side == "SELL" and can_sell_qty is not None and can_sell_qty > 0:
            max_exit_qty = min(abs_qty, can_sell_qty)
        exit_qty = min(abs(quantity), max_exit_qty) if quantity and abs(quantity) > 0 else max_exit_qty
        effective_explicit_exit_price: Optional[float] = None
        if exit_price is not None:
            if isinstance(exit_price, bool):
                return {
                    "success": False,
                    "symbol": symbol,
                    "reason": reason,
                    "status": "REJECTED",
                    "message": f"Invalid explicit exit_price {exit_price!r} for {symbol}; refusing to escalate LIMIT exit to MARKET.",
                }
            try:
                ep_f = float(exit_price)
            except (TypeError, ValueError):
                return {
                    "success": False,
                    "symbol": symbol,
                    "reason": reason,
                    "status": "REJECTED",
                    "message": f"Invalid explicit exit_price {exit_price!r} for {symbol}; refusing to escalate LIMIT exit to MARKET.",
                }
            if not math.isfinite(ep_f) or ep_f <= 0.0:
                return {
                    "success": False,
                    "symbol": symbol,
                    "reason": reason,
                    "status": "REJECTED",
                    "message": f"Invalid explicit exit_price {exit_price!r} for {symbol}; must be finite and positive.",
                }
            effective_explicit_exit_price = ep_f
        current_price = effective_explicit_exit_price or fallback_price or 10.0
        quote_price = None
        if effective_explicit_exit_price is None and client and hasattr(client, "is_connected") and client.is_connected():
            try:
                quote = client.get_stock_quote(symbol)
                if isinstance(quote, dict):
                    q_allowed, q_skip_reason, _ = _assess_position_sellability(quote, exit_side=exit_side)
                    if not q_allowed:
                        logger.warning(
                            "[AgentPipeline] Rejecting exit %s for %s (%s) via quote tradability: %s",
                            reason, symbol, exit_side, q_skip_reason,
                        )
                        return {
                            "success": False,
                            "symbol": symbol,
                            "reason": reason,
                            "status": "REJECTED",
                            "message": f"Exit rejected for {symbol}: {q_skip_reason}."
                        }
                if quote and (quote.get("cur_price") or quote.get("price")):
                    quote_price = _resolve_market_price(quote.get("cur_price"), quote.get("price"))
                    if quote_price is not None:
                        current_price = quote_price
            except Exception as q_err:
                logger.warning("Could not fetch real-time quote for %s during exit: %s", symbol, q_err)

        market_price = _resolve_market_price(quote_price, nominal_price, effective_explicit_exit_price)
        use_market_order = (
            reason == "EXIT_SENTINEL_DAY_TIME_EXIT"
            or effective_explicit_exit_price is None
        )

        existing_match = self._find_matching_open_exit_order(
            symbol, exit_side, exit_qty, current_price, market_only=use_market_order
        )
        if existing_match:
            logger.info(
                "[AgentPipeline] Skipping %s for %s (%s %d @ $%.2f): matching %s order %s already open.",
                reason,
                symbol,
                exit_side,
                exit_qty,
                current_price,
                existing_match.get("status"),
                existing_match.get("order_id") or existing_match.get("client_order_id"),
            )
            return {
                "success": True,
                "skipped": True,
                "order_id": existing_match.get("order_id"),
                "client_order_id": existing_match.get("client_order_id"),
                "symbol": symbol,
                "order_side": exit_side,
                "quantity": exit_qty,
                "exit_price": current_price,
                "reason": reason,
                "status": existing_match.get("status"),
                "message": (
                    f"Existing {existing_match.get('status')} {exit_side} order "
                    f"{existing_match.get('order_id')} already matches {exit_qty} shares of {symbol} at ${current_price:.2f}."
                ),
            }

        client_order_id = f"EXIT-{uuid.uuid4().hex[:8]}"
        # OrderRequest requires positive stop_loss_price for hard-rule validation,
        # while paper_orders stores 0.0 (migration-safe N/A) for exit orders.
        exit_sl_price = max(0.01, round(current_price * (1.05 if is_short else 0.95), 2))
        order_data = {
            "client_order_id": client_order_id,
            "symbol": symbol,
            "quantity": exit_qty,
            "entry_price": current_price,
            "stop_loss_price": exit_sl_price,
            "order_side": exit_side,
            "time_in_force": "DAY",
            "trading_mode": mode
        }
        order_obj = OrderRequest(**order_data)

        # Cancel pending open orders for this symbol first
        cancel_failures: List[str] = []
        filled_exit_qty_deduct = 0
        saw_already_filled_exit = False
        try:
            with self._get_connection() as conn:
                open_orders = conn.execute("""
                    SELECT order_id, client_order_id, order_side FROM paper_orders
                    WHERE symbol = ? AND status IN ('SUBMITTED', 'PENDING')
                """, (symbol,)).fetchall()
            for o in open_orders:
                oid = o["order_id"] or o["client_order_id"]
                cancel_res = self.cancel_paper_order(
                    oid,
                    cancel_reason=f"Auto-cancelled by position exit ({reason})",
                )
                if isinstance(cancel_res, dict) and cancel_res.get("already_filled") is True:
                    saw_already_filled_exit = True
                    if str(o["order_side"] or "").upper() == exit_side:
                        f_qty = max(
                            int(cancel_res.get("dealt_qty") or 0),
                            int(cancel_res.get("quantity") or 0),
                        )
                        if f_qty > 0:
                            filled_exit_qty_deduct += f_qty
                        logger.info(
                            "Open %s order %s for %s was already FILLED_ALL during exit cancel; deferring replacement exit to next cycle.",
                            exit_side, oid, symbol,
                        )
                    else:
                        logger.warning(
                            "Opposite-side open %s order %s for %s was already FILLED_ALL during exit cancel; deferring exit to next cycle to avoid stale qty.",
                            o["order_side"], oid, symbol,
                        )
                elif str(o["order_side"] or "").upper() == exit_side:
                    if isinstance(cancel_res, dict) and cancel_res.get("success") is False:
                        cancel_failures.append(str(oid))
        except Exception as c_err:
            logger.warning("Error cancelling pending orders for %s: %s", symbol, c_err)
            cancel_failures.append(str(c_err))

        if saw_already_filled_exit and hasattr(client, "invalidate_positions_cache"):
            try:
                client.invalidate_positions_cache()
            except Exception as inv_err:
                logger.warning(
                    "Failed to invalidate positions cache after FILLED_ALL cancel for %s: %s",
                    symbol, inv_err,
                )

        if cancel_failures:
            msg = f"Refusing to submit replacement {exit_side} exit for {symbol}: failed to cancel open order(s) {', '.join(cancel_failures)}."
            logger.warning(msg)
            return {
                "success": False,
                "symbol": symbol,
                "order_side": exit_side,
                "quantity": exit_qty,
                "reason": reason,
                "status": "REJECTED",
                "message": msg,
            }

        if saw_already_filled_exit:
            # Fail closed on FILLED_ALL cancel race: OpenD position_list_query can momentarily lag
            # behind the fill. Defer replacement exit to the next Sentinel tick with synced positions.
            defer_msg = (
                f"Deferring replacement {exit_side} exit for {symbol}: prior open exit order(s) "
                f"({filled_exit_qty_deduct} sh) reported FILLED_ALL during cancel. Retrying next cycle."
            )
            logger.warning(defer_msg)
            return {
                "success": True,
                "skipped": True,
                "retry_next_cycle": True,
                "symbol": symbol,
                "order_side": exit_side,
                "quantity": 0,
                "reason": reason,
                "status": "RETRY_DEFERRED",
                "message": defer_msg,
            }

        opend_status = client.get_connection_status() if hasattr(client, "get_connection_status") else "CONNECTED"
        submit_payload = dict(order_data)
        if use_market_order:
            submit_payload["order_type"] = "MARKET"
        gateway_resp = client.submit_order(submit_payload)
        order_id = gateway_resp.get("order_id") or f"ORD-{client_order_id[:8]}"
        status_str = str(gateway_resp.get("status") or "REJECTED").upper()

        if status_str in ("REJECTED", "FAILED", "CANCELLED") or not gateway_resp.get("order_id"):
            err_msg = gateway_resp.get("error") or f"Exit order {status_str} by OpenD gateway."
            logger.warning("Exit order for %s (%s) failed: %s", symbol, reason, err_msg)
            return {
                "success": False,
                "order_id": gateway_resp.get("order_id"),
                "client_order_id": client_order_id,
                "symbol": symbol,
                "quantity": exit_qty,
                "order_side": exit_side,
                "exit_price": current_price,
                "reason": reason,
                "status": status_str,
                "message": err_msg,
            }

        # Register order processed for idempotency
        self.hard_rules_engine.register_order_processed(order_obj, market_price=market_price)

        # Detect round-trip & update Rule 3 PDT
        self.hard_rules_engine.register_order_and_record_day_trade_if_roundtrip(trade_date, order_obj)

        # Persist exit order in paper_orders
        action_verb = "Bought to cover" if is_short else "Sold"
        exit_est_fee = compute_order_estimated_fee(current_price, exit_qty, side=exit_side)
        exit_bp_snapshot = self.get_max_buying_power_limit()
        with self._get_connection() as conn:
            if position_episode_id is not None:
                exit_episode_id = str(position_episode_id).strip() or None
            else:
                exit_entry_side = "SELL" if is_short else "BUY"
                active_ep_candidates = conn.execute("""
                    SELECT id, position_episode_id, created_at FROM paper_orders
                    WHERE symbol = ? AND order_side = ?
                      AND (
                          status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED', 'SUBMITTED', 'PENDING')
                          OR COALESCE(dealt_qty, 0) > 0
                      )
                      AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                      AND COALESCE(source, '') NOT IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                """, (symbol, exit_entry_side)).fetchall()
                active_ep_row = (
                    max(active_ep_candidates, key=self._order_sort_key)
                    if active_ep_candidates
                    else None
                )
                exit_episode_id = (
                    str(active_ep_row["position_episode_id"]).strip() or None
                    if active_ep_row and active_ep_row["position_episode_id"]
                    else None
                )
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    order_type, estimated_fee, actual_fee, max_buying_power_snapshot, entry_slippage,
                    position_episode_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                client_order_id,
                order_id,
                f"EXIT-{now_utc.strftime('%Y%m%d')}",
                symbol,
                exit_side,
                exit_qty,
                current_price,
                market_price,
                0.0,
                0.0,
                status_str,
                opend_status,
                f"Position Exit [{reason}]{' [MARKET]' if use_market_order else ''}: {action_verb} {exit_qty} shares at ${current_price:.2f}",
                "DAY",
                mode,
                reason,
                "MARKET" if use_market_order else "NORMAL",
                exit_est_fee,
                None,
                exit_bp_snapshot,
                None,
                exit_episode_id,
                now_utc.isoformat()
            ))
            conn.commit()

        try:
            from .telegram_notifier import notify_trade_order
            notify_trade_order(
                symbol=symbol,
                order_side=exit_side,
                quantity=exit_qty,
                price=current_price,
                source="EXIT_SENTINEL" if str(reason or "").strip().upper().startswith("EXIT_SENTINEL") else "AGENT_PIPELINE",
                reason=reason,
                trading_mode=mode,
                status=status_str,
                order_id=order_id,
                is_exit=True,
                timestamp=now_utc,
            )
        except Exception as _tg_err:
            logger.warning("Telegram exit alert dispatch failed for %s: %s", symbol, type(_tg_err).__name__)

        duration_ms = (time_mod.monotonic_ns() - start_ns) / 1_000_000.0
        logger.info(
            "%s COMPLETION %s flow_type=%s stage=%s decision=%s",
            "[L4 Exit]",
            format_log_context(run_id=f"EXIT-{now_utc.strftime('%Y%m%d')}", ticker=symbol, duration_ms=duration_ms),
            "EXIT",
            reason,
            status_str,
        )

        return {
            "success": True,
            "order_id": order_id,
            "client_order_id": client_order_id,
            "symbol": symbol,
            "order_side": exit_side,
            "quantity": exit_qty,
            "exit_price": current_price,
            "reason": reason,
            "status": status_str,
            "message": f"Successfully executed {reason} exit ({exit_side}) for {exit_qty} shares of {symbol} at ${current_price:.2f}."
        }

    @staticmethod
    def _reconcile_phantom_exit_orders(conn: sqlite3.Connection) -> int:
        """Marks legacy phantom FILLED orders (ORD-EXIT-*, ORD-ORDER-*, or offline exits) with zero fill as CANCELLED across all symbols."""
        cur = conn.execute("""
            UPDATE paper_orders
            SET status = 'CANCELLED'
            WHERE status = 'FILLED'
              AND (dealt_qty IS NULL OR dealt_qty <= 0)
              AND (dealt_avg_price IS NULL OR dealt_avg_price <= 0.0)
              AND (
                  order_id LIKE 'ORD-EXIT-%'
                  OR order_id LIKE 'ORD-ORDER-%'
                  OR ((source LIKE 'EXIT_SENTINEL%' OR source = 'AGENT_EARLY_EXIT') AND opend_status != 'CONNECTED')
              )
        """)
        if cur.rowcount and cur.rowcount > 0:
            logger.warning("[Reconciliation] Cancelled %d legacy phantom FILLED row(s).", cur.rowcount)
        return cur.rowcount or 0

    @classmethod
    def _resolve_watermark_entry_price(cls, entry_row: Any, cost_price: float) -> float:
        """Resolves active session entry price for watermarks: dealt_avg_price -> entry_price -> cost_price."""
        if entry_row is not None:
            for key in ("dealt_avg_price", "entry_price"):
                raw = None
                try:
                    raw = entry_row[key]
                except (KeyError, IndexError, TypeError):
                    if isinstance(entry_row, dict):
                        raw = entry_row.get(key)
                resolved = cls._coerce_optional_positive_float(raw)
                if resolved is not None:
                    return resolved
        return cost_price

    @staticmethod
    def _coerce_optional_positive_float(val: Any) -> Optional[float]:
        """Returns finite positive float or None (bool/None/0/negative/NaN/inf become None)."""
        if val is None or isinstance(val, bool):
            return None
        try:
            fval = float(val)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(fval) or fval <= 0.0:
            return None
        return fval

    @staticmethod
    def _should_clear_watermark_after_exit(res: Any, requested_qty: int) -> bool:
        """Returns True only when execute_position_exit succeeded for the full requested quantity."""
        if not isinstance(res, dict) or res.get("success") is not True or res.get("skipped"):
            return False
        if isinstance(requested_qty, bool):
            return False
        if isinstance(requested_qty, float) and (not math.isfinite(requested_qty) or not requested_qty.is_integer()):
            return False
        try:
            req_qty = int(requested_qty)
        except (TypeError, ValueError, OverflowError):
            return False
        if req_qty <= 0:
            return False
        raw_qty = res.get("quantity")
        if raw_qty is None or isinstance(raw_qty, bool):
            return False
        if isinstance(raw_qty, float) and (not math.isfinite(raw_qty) or not raw_qty.is_integer()):
            return False
        try:
            filled_or_submitted_qty = int(raw_qty)
        except (TypeError, ValueError, OverflowError):
            return False
        return filled_or_submitted_qty >= req_qty

    def _archive_watermark_row(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        exit_reason: str,
        *,
        trading_mode: Optional[str] = None,
        entry_price: Optional[float] = None,
        sl_price: Optional[float] = None,
        tp1_price: Optional[float] = None,
        exit_price: Optional[float] = None,
        include_exit_tick: bool = False,
        archived_at: Optional[str] = None,
    ) -> None:
        """Archives an active exit_sentinel_watermarks row inside the caller's transaction."""
        norm_mode = str(trading_mode).strip().upper() if trading_mode else None
        if norm_mode == "":
            norm_mode = None
        norm_reason = str(exit_reason or "CLEARED").strip() or "CLEARED"
        hwm = self._coerce_optional_positive_float(row["high_water_mark"])
        lwm = self._coerce_optional_positive_float(row["low_water_mark"])
        norm_exit_px = self._coerce_optional_positive_float(exit_price)
        if include_exit_tick and norm_exit_px is not None:
            hwm = max(hwm, norm_exit_px) if hwm is not None else norm_exit_px
            lwm = min(lwm, norm_exit_px) if lwm is not None else norm_exit_px
        conn.execute(
            """
            INSERT INTO position_excursion_history (
                symbol, position_side, trading_mode, phase,
                high_water_mark, low_water_mark,
                entry_price, sl_price, tp1_price, exit_price,
                exit_reason, watermark_updated_at, archived_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(row["symbol"]),
                str(row["position_side"]),
                norm_mode,
                str(row["phase"] or "PRE_TP1").strip().upper(),
                hwm,
                lwm,
                self._coerce_optional_positive_float(entry_price),
                self._coerce_optional_positive_float(sl_price),
                self._coerce_optional_positive_float(tp1_price),
                norm_exit_px,
                norm_reason,
                row["updated_at"],
                archived_at or datetime.now(timezone.utc).isoformat(),
            ),
        )

    @staticmethod
    def _order_sort_key(ord_row: sqlite3.Row) -> Tuple[int, float, int]:
        """Chronological UTC sort key (naive OpenD strings treated as NY_TZ, malformed first)."""
        raw_ts = str(ord_row["created_at"] or "").strip()
        if raw_ts:
            try:
                dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=NY_TZ)
                return (0, dt.astimezone(timezone.utc).timestamp(), int(ord_row["id"] or 0))
            except ValueError:
                pass
        return (-1, 0.0, int(ord_row["id"] or 0))

    @classmethod
    def _resolve_or_create_episode_id(
        cls,
        conn: sqlite3.Connection,
        symbol: str,
        entry_side: str,
        *,
        reuse_active: bool = False,
        now_utc: Optional[datetime] = None,
    ) -> Optional[str]:
        """Reuse an open (non-closed) position_episode_id on scale-in (or None for legacy NULL), else mint EP-<UTC>-<6hex>."""
        if reuse_active:
            candidates = conn.execute(
                """
                SELECT id, position_episode_id, created_at FROM paper_orders
                WHERE symbol = ? AND order_side = ?
                  AND (
                      status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED', 'SUBMITTED', 'PENDING')
                      OR COALESCE(dealt_qty, 0) > 0
                  )
                  AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                  AND COALESCE(source, '') NOT IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                """,
                (symbol, entry_side),
            ).fetchall()
            if candidates:
                latest = max(candidates, key=cls._order_sort_key)
                cand_ep = str(latest["position_episode_id"] or "").strip()
                if not cand_ep:
                    # Scaling into an active legacy/BROKER_IMPORT (NULL) episode: keep NULL
                    # so L4 continues using chronological replay instead of orphaning prior TP1.
                    return None
                closed_row = conn.execute(
                    """
                    SELECT 1 FROM paper_orders
                    WHERE symbol = ? AND position_episode_id = ?
                      AND COALESCE(source, '') LIKE 'EXIT_SENTINEL%'
                      AND COALESCE(source, '') != 'EXIT_SENTINEL_TP1'
                      AND (
                          (status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED', 'SUBMITTED', 'PENDING')
                           AND (COALESCE(dealt_qty, 0) <= 0 OR dealt_qty >= quantity))
                          OR (COALESCE(dealt_qty, 0) > 0 AND dealt_qty >= quantity)
                      )
                    LIMIT 1
                    """,
                    (symbol, cand_ep),
                ).fetchone()
                if closed_row is None:
                    # Also verify non-EXIT_SENTINEL closes (AGENT_EARLY_EXIT / MANUAL_LIQUIDATION)
                    # have not flattened this episode to 0.
                    ep_rows = conn.execute(
                        """
                        SELECT order_side, quantity, dealt_qty, status FROM paper_orders
                        WHERE symbol = ? AND position_episode_id = ?
                        """,
                        (symbol, cand_ep),
                    ).fetchall()
                    net_ep = 0
                    for _er in ep_rows:
                        _st = str(_er["status"] or "").upper()
                        _dq = int(_er["dealt_qty"]) if _er["dealt_qty"] is not None else 0
                        _oq = int(_er["quantity"] or 0)
                        _q = _dq if _dq > 0 else (0 if _st in ("CANCELLED", "CANCELED", "REJECTED", "EXPIRED", "FAILED", "SUBMITTED", "PENDING") else _oq)
                        if _q > 0:
                            _sd = str(_er["order_side"] or "").upper()
                            net_ep += _q if _sd == "BUY" else (-_q if _sd == "SELL" else 0)
                    is_open = (net_ep > 0) if entry_side == "BUY" else (net_ep < 0)
                    if is_open:
                        return cand_ep
        ref = now_utc or datetime.now(timezone.utc)
        return f"EP-{ref.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"

    def _update_chandelier_watermark(
        self,
        symbol: str,
        is_short: bool,
        current_price: float,
        phase: str = "PRE_TP1",
        *,
        trading_mode: Optional[str] = None,
        entry_price: Optional[float] = None,
        sl_price: Optional[float] = None,
        tp1_price: Optional[float] = None,
        position_episode_id: Optional[str] = None,
    ) -> Tuple[float, float]:
        """
        Persists and returns (high_water_mark, low_water_mark) per symbol.
        Archives and resets watermark on side flip, episode change, or phase transition
        (PRE_TP1 -> POST_TP1) so prior episodes/spikes cannot leak into the current position.
        """
        valid_price = self._coerce_optional_positive_float(current_price)
        side = "SHORT" if is_short else "LONG"
        norm_phase = "POST_TP1" if str(phase or "").strip().upper() == "POST_TP1" else "PRE_TP1"
        norm_ep = str(position_episode_id or "").strip() or None
        if valid_price is None:
            logger.warning(
                "[L4 Exit Sentinel] Ignoring invalid watermark price %r for %s (%s/%s).",
                current_price, symbol, side, norm_phase,
            )
            with self._get_connection() as conn:
                if norm_ep is not None:
                    existing = conn.execute(
                        """
                        SELECT high_water_mark, low_water_mark
                        FROM exit_sentinel_watermarks
                        WHERE symbol = ? AND position_side = ? AND phase = ? AND position_episode_id = ?
                        """,
                        (symbol, side, norm_phase, norm_ep),
                    ).fetchone()
                else:
                    existing = conn.execute(
                        """
                        SELECT high_water_mark, low_water_mark
                        FROM exit_sentinel_watermarks
                        WHERE symbol = ? AND position_side = ? AND phase = ?
                          AND (position_episode_id IS NULL OR position_episode_id = '')
                        """,
                        (symbol, side, norm_phase),
                    ).fetchone()
            if existing is not None:
                ehwm = self._coerce_optional_positive_float(existing["high_water_mark"]) or 0.0
                elwm = self._coerce_optional_positive_float(existing["low_water_mark"]) or 0.0
                return ehwm, elwm
            return 0.0, 0.0

        now_iso = datetime.now(timezone.utc).isoformat()
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT symbol, position_side, high_water_mark, low_water_mark, phase, position_episode_id, updated_at
                FROM exit_sentinel_watermarks
                WHERE symbol = ?
                """,
                (symbol,),
            ).fetchone()
            same_side = bool(row and row["position_side"] == side)
            prev_phase = str(row["phase"] or "PRE_TP1").strip().upper() if row else None
            prev_ep = str(row["position_episode_id"] or "").strip() or None if row else None
            episode_changed = bool(prev_ep != norm_ep and (prev_ep is not None or norm_ep is not None))
            if same_side and not episode_changed and prev_phase == norm_phase:
                prev_hwm = self._coerce_optional_positive_float(row["high_water_mark"])
                prev_lwm = self._coerce_optional_positive_float(row["low_water_mark"])
                hwm = max(prev_hwm, valid_price) if prev_hwm is not None else valid_price
                lwm = min(prev_lwm, valid_price) if prev_lwm is not None else valid_price
            else:
                if row is not None:
                    if not same_side:
                        archive_reason = "SIDE_FLIP"
                    elif episode_changed:
                        archive_reason = "EPISODE_CHANGE"
                    elif prev_phase == "PRE_TP1" and norm_phase == "POST_TP1":
                        archive_reason = "PHASE_RESET_TO_POST_TP1"
                    else:
                        archive_reason = "PHASE_RESET"
                    self._archive_watermark_row(
                        conn,
                        row,
                        exit_reason=archive_reason,
                        trading_mode=trading_mode,
                        entry_price=entry_price,
                        sl_price=sl_price,
                        tp1_price=tp1_price,
                        archived_at=now_iso,
                    )
                hwm = valid_price
                lwm = valid_price
            effective_ep = norm_ep if norm_ep is not None else (prev_ep if same_side and not episode_changed else None)
            conn.execute(
                """
                INSERT INTO exit_sentinel_watermarks (
                    symbol, position_side, high_water_mark, low_water_mark, phase, position_episode_id, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    position_side = excluded.position_side,
                    high_water_mark = excluded.high_water_mark,
                    low_water_mark = excluded.low_water_mark,
                    phase = excluded.phase,
                    position_episode_id = excluded.position_episode_id,
                    updated_at = excluded.updated_at
                """,
                (symbol, side, hwm, lwm, norm_phase, effective_ep, now_iso),
            )
            conn.commit()
        return hwm, lwm

    def _clear_chandelier_watermark(
        self,
        symbol: str,
        *,
        exit_reason: str = "CLEARED",
        trading_mode: Optional[str] = None,
        entry_price: Optional[float] = None,
        sl_price: Optional[float] = None,
        tp1_price: Optional[float] = None,
        exit_price: Optional[float] = None,
        include_exit_tick: bool = False,
        expected_side: Optional[str] = None,
    ) -> None:
        """Archives MFE/MAE history and clears the active Chandelier watermark atomically."""
        norm_expected_side = str(expected_side).strip().upper() if expected_side else None
        if norm_expected_side not in ("LONG", "SHORT"):
            norm_expected_side = None
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if norm_expected_side:
                row = conn.execute(
                    """
                    SELECT symbol, position_side, high_water_mark, low_water_mark, phase, updated_at
                    FROM exit_sentinel_watermarks
                    WHERE symbol = ? AND position_side = ?
                    """,
                    (symbol, norm_expected_side),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT symbol, position_side, high_water_mark, low_water_mark, phase, updated_at
                    FROM exit_sentinel_watermarks
                    WHERE symbol = ?
                    """,
                    (symbol,),
                ).fetchone()
            if row is not None:
                self._archive_watermark_row(
                    conn,
                    row,
                    exit_reason=exit_reason,
                    trading_mode=trading_mode,
                    entry_price=entry_price,
                    sl_price=sl_price,
                    tp1_price=tp1_price,
                    exit_price=exit_price,
                    include_exit_tick=include_exit_tick,
                )
                if norm_expected_side:
                    conn.execute(
                        "DELETE FROM exit_sentinel_watermarks WHERE symbol = ? AND position_side = ?",
                        (symbol, norm_expected_side),
                    )
                else:
                    conn.execute("DELETE FROM exit_sentinel_watermarks WHERE symbol = ?", (symbol,))
            conn.commit()

    def _safe_clear_watermark(self, symbol: str, **kwargs: Any) -> None:
        """Best-effort wrapper so SQLite lock contention never aborts exit monitoring for other positions."""
        try:
            self._clear_chandelier_watermark(symbol, **kwargs)
        except sqlite3.Error as wm_err:
            logger.error(
                "[L4 Exit Sentinel] Failed to archive/clear watermark for %s (%s): %s",
                symbol, kwargs.get("exit_reason"), wm_err,
            )

    def _prune_stale_watermarks(self, active_symbols: set) -> int:
        """Archives and deletes watermark rows for symbols no longer in active broker positions."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not active_symbols:
                stale_rows = conn.execute(
                    """
                    SELECT symbol, position_side, high_water_mark, low_water_mark, phase, updated_at
                    FROM exit_sentinel_watermarks
                    """
                ).fetchall()
                for row in stale_rows:
                    self._archive_watermark_row(conn, row, exit_reason="STALE_PRUNE", archived_at=now_iso)
                cur = conn.execute("DELETE FROM exit_sentinel_watermarks")
            else:
                placeholders = ",".join("?" for _ in active_symbols)
                params = tuple(sorted(active_symbols))
                stale_rows = conn.execute(
                    f"""
                    SELECT symbol, position_side, high_water_mark, low_water_mark, phase, updated_at
                    FROM exit_sentinel_watermarks
                    WHERE symbol NOT IN ({placeholders})
                    """,
                    params,
                ).fetchall()
                for row in stale_rows:
                    self._archive_watermark_row(conn, row, exit_reason="STALE_PRUNE", archived_at=now_iso)
                cur = conn.execute(
                    f"DELETE FROM exit_sentinel_watermarks WHERE symbol NOT IN ({placeholders})",
                    params,
                )
            conn.commit()
            return int(cur.rowcount or 0)

    DAY_EOD_CUTOFF = time(15, 50, 0)
    MARKET_CLOSE_TIME = time(16, 0, 0)

    def _is_day_eod_flatten_window(self, now_ny: datetime, schedule: Optional[Dict[str, Any]] = None) -> bool:
        """Returns True during active DAY EOD flatten window (10 min before OpenD close)."""
        if now_ny.tzinfo is None:
            current_ny = now_ny.replace(tzinfo=NY_TZ)
        else:
            current_ny = now_ny.astimezone(NY_TZ)
        resolved = schedule if isinstance(schedule, dict) else self.get_us_session_schedule(now_ny=current_ny)
        if not resolved.get("is_trading_day"):
            return False
        cutoff = resolved.get("day_eod_cutoff") or self.DAY_EOD_CUTOFF
        close_t = resolved.get("regular_close") or self.MARKET_CLOSE_TIME
        return cutoff <= current_ny.time() < close_t

    def cancel_unfilled_day_orders(
        self,
        now_ny: Optional[datetime] = None,
        schedule: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Cancels all unfilled (PENDING/SUBMITTED) DAY-mode orders during the DAY EOD window
        (10 minutes before OpenD regular close; e.g., 12:50-13:00 NY half-day, 15:50-16:00 NY full day).
        Never cancels SWING-mode orders or runs after hours / on weekends / on holidays.
        """
        current_ny = now_ny or datetime.now(NY_TZ)
        if current_ny.tzinfo is None:
            current_ny = current_ny.replace(tzinfo=NY_TZ)
        else:
            current_ny = current_ny.astimezone(NY_TZ)

        resolved_schedule = schedule if isinstance(schedule, dict) else self.get_us_session_schedule(now_ny=current_ny)
        if not self._is_day_eod_flatten_window(current_ny, schedule=resolved_schedule):
            return []

        cutoff_label = (resolved_schedule["day_eod_cutoff"] or self.DAY_EOD_CUTOFF).strftime("%H:%M")

        cancelled: List[Dict[str, Any]] = []
        client = self.moomoo_client or get_moomoo_client()
        with self._get_connection() as conn:
            open_day_orders = conn.execute("""
                SELECT id, order_id, symbol, order_side, quantity, status
                FROM paper_orders
                WHERE UPPER(COALESCE(trading_mode, '')) = 'DAY'
                  AND status IN ('SUBMITTED', 'PENDING')
                  AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                  AND COALESCE(source, '') != 'AGENT_EARLY_EXIT'
            """).fetchall()

            for row in open_day_orders:
                oid = str(row["order_id"])
                broker_ok = True
                broker_err = None
                if client and hasattr(client, "cancel_order") and hasattr(client, "is_connected") and client.is_connected():
                    try:
                        c_res = client.cancel_order(oid)
                        if isinstance(c_res, dict) and not c_res.get("success", True):
                            broker_ok = False
                            broker_err = c_res.get("error")
                    except Exception as e:
                        broker_ok = False
                        broker_err = str(e)

                if broker_ok:
                    conn.execute("""
                        UPDATE paper_orders
                        SET status = 'CANCELLED',
                            message = COALESCE(message, '') || ?
                        WHERE id = ?
                    """, (f" [DAY EOD {cutoff_label} NY CANCEL]", row["id"]))
                    cancelled.append({
                        "order_id": oid,
                        "symbol": row["symbol"],
                        "order_side": row["order_side"],
                        "status": "CANCELLED",
                        "reason": "DAY_EOD_CUTOFF_CANCEL",
                    })
                    logger.warning(
                        "[L4 Exit Sentinel] Cancelled unfilled DAY order %s (%s %s) at %s NY EOD cutoff.",
                        oid, row["order_side"], row["symbol"], current_ny.strftime("%H:%M:%S")
                    )
                else:
                    logger.error(
                        "[L4 Exit Sentinel] Failed to cancel unfilled DAY order %s (%s): %s",
                        oid, row["symbol"], broker_err
                    )
            conn.commit()
        return cancelled

    @staticmethod
    def _parse_finite_positive_float(val: Any) -> Optional[float]:
        """Parse a finite float strictly > 0; reject bool, None, NaN, inf, and non-positive values."""
        if val is None or isinstance(val, bool):
            return None
        try:
            num = float(val)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(num) or num <= 0.0:
            return None
        return num

    def guard_pending_buy_orders(
        self,
        mock_market_prices: Optional[Dict[str, float]] = None,
        now_ny: Optional[datetime] = None,
        schedule: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Deterministically monitors and cancels unfilled (PENDING/SUBMITTED, dealt_qty=0) DAY BUY orders
        during regular trading hours to prevent stale fills and falling-knife entries:
          1. STALE_ENTRY_TTL: order age >= PENDING_BUY_TTL_MINUTES (0 disables TTL).
          2. SL_BREACH_GUARD: live price <= stop_loss_price (thesis invalidated).
          3. FALLING_KNIFE_DROP: live price <= entry_price * (1 - PENDING_BUY_BEARISH_DROP_PCT).
          4. RUNAWAY_PRICE_GUARD: live price >= entry_price * (1 + PENDING_BUY_RUNAWAY_PCT) or >= take_profit_price.
        Never cancels SWING, SELL, exit-sentinel, or partially filled (dealt_qty > 0) orders.
        Fails closed when broker is disconnected or returns ambiguous/unexpected cancel payloads.
        Handles broker FILLED_ALL cancel races by marking the row FILLED and invalidating positions cache.
        """
        if not BridgeConfig.get_pending_entry_guard_enabled():
            return []

        current_ny = now_ny or datetime.now(NY_TZ)
        if current_ny.tzinfo is None:
            current_ny = current_ny.replace(tzinfo=NY_TZ)
        else:
            current_ny = current_ny.astimezone(NY_TZ)

        resolved_schedule = schedule if isinstance(schedule, dict) else self.get_us_session_schedule(now_ny=current_ny)
        if not resolved_schedule.get("is_trading_day"):
            return []
        open_t = resolved_schedule.get("regular_open") or time(9, 30, 0)
        close_t = resolved_schedule.get("regular_close") or self.MARKET_CLOSE_TIME
        if not (open_t <= current_ny.time() < close_t):
            return []

        client = self.moomoo_client or get_moomoo_client()
        client_connected = bool(client and hasattr(client, "is_connected") and client.is_connected())
        if not client_connected:
            logger.warning(
                "[Pending Entry Guard] Broker disconnected; failing closed and skipping pending DAY BUY cancellations."
            )
            return []

        ttl_minutes = BridgeConfig.get_pending_buy_ttl_minutes()
        runaway_pct = BridgeConfig.get_pending_buy_runaway_pct()
        drop_pct = BridgeConfig.get_pending_buy_bearish_drop_pct()
        now_utc = current_ny.astimezone(timezone.utc)

        # Read candidates in a short transaction so SQLite locks are never held across broker RPCs.
        with self._get_connection() as conn:
            open_buy_orders = [
                dict(r)
                for r in conn.execute("""
                    SELECT id, order_id, symbol, order_side, quantity, dealt_qty,
                           entry_price, stop_loss_price, take_profit_price, status, created_at, message
                    FROM paper_orders
                    WHERE UPPER(COALESCE(trading_mode, '')) = 'DAY'
                      AND UPPER(COALESCE(order_side, '')) = 'BUY'
                      AND status IN ('SUBMITTED', 'PENDING')
                      AND COALESCE(dealt_qty, 0) = 0
                      AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                      AND COALESCE(source, '') != 'AGENT_EARLY_EXIT'
                """).fetchall()
            ]

        if not open_buy_orders:
            return []

        # Snapshot live broker orders once (fail closed on RPC error) to prevent TOCTOU partial/full-fill races.
        live_orders_by_id: Dict[str, Dict[str, Any]] = {}
        if hasattr(client, "query_orders"):
            try:
                try:
                    live_list = client.query_orders(raise_on_error=True)
                except TypeError:
                    live_list = client.query_orders()
                if not isinstance(live_list, list):
                    logger.warning(
                        "[Pending Entry Guard] query_orders returned non-list (%s); failing closed.",
                        type(live_list).__name__,
                    )
                    return []
                for lo in live_list:
                    if isinstance(lo, dict) and lo.get("order_id") is not None:
                        live_orders_by_id[str(lo["order_id"])] = lo
            except Exception as exc:
                logger.warning(
                    "[Pending Entry Guard] query_orders pre-check failed (%s); failing closed and skipping cancellations.",
                    exc,
                )
                return []

        norm_mock_prices: Optional[Dict[str, Any]] = (
            {str(k).strip().upper(): v for k, v in mock_market_prices.items()}
            if isinstance(mock_market_prices, dict)
            else None
        )
        actions: List[Dict[str, Any]] = []
        quote_cache: Dict[str, Optional[float]] = {}

        for row in open_buy_orders:
            oid = str(row["order_id"])
            symbol = str(row["symbol"] or "")
            cache_key = symbol.strip().upper()
            entry_price = self._parse_finite_positive_float(row["entry_price"])
            sl_price = self._parse_finite_positive_float(row["stop_loss_price"])
            tp_price = self._parse_finite_positive_float(row["take_profit_price"])

            reason: Optional[str] = None
            detail = ""

            # 1. Stale TTL check (skip on negative age / clock skew)
            if ttl_minutes > 0:
                raw_created = str(row["created_at"] or "").strip()
                if raw_created:
                    try:
                        created_dt = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
                        if created_dt.tzinfo is None:
                            created_dt = created_dt.replace(tzinfo=NY_TZ).astimezone(timezone.utc)
                        else:
                            created_dt = created_dt.astimezone(timezone.utc)
                        age_sec = (now_utc - created_dt).total_seconds()
                        if age_sec < 0:
                            logger.warning(
                                "[Pending Entry Guard] Skipping TTL for %s (%s): negative age %.1fs (clock skew).",
                                oid, symbol, age_sec,
                            )
                        elif age_sec >= ttl_minutes * 60:
                            reason = "STALE_ENTRY_TTL"
                            detail = f"age={age_sec / 60.0:.1f}m >= {ttl_minutes}m"
                    except (ValueError, TypeError) as exc:
                        logger.warning(
                            "[Pending Entry Guard] Invalid created_at=%r for %s (%s): %s",
                            raw_created, oid, symbol, exc,
                        )

            # 2-4. Price-based guards (only when TTL did not already trigger)
            if reason is None and (sl_price is not None or entry_price is not None):
                if cache_key not in quote_cache:
                    live_px: Optional[float] = None
                    if norm_mock_prices is not None and cache_key in norm_mock_prices:
                        live_px = self._parse_finite_positive_float(norm_mock_prices[cache_key])
                    elif hasattr(client, "get_stock_quote"):
                        try:
                            q = client.get_stock_quote(symbol)
                            if isinstance(q, dict):
                                live_px = (
                                    self._parse_finite_positive_float(q.get("cur_price"))
                                    or self._parse_finite_positive_float(q.get("price"))
                                )
                            else:
                                logger.warning(
                                    "[Pending Entry Guard] Unexpected quote payload for %s: %r",
                                    symbol, type(q).__name__,
                                )
                        except Exception as exc:
                            logger.warning(
                                "[Pending Entry Guard] Quote lookup failed for %s: %s",
                                symbol, exc,
                            )
                    quote_cache[cache_key] = live_px

                cur_px = quote_cache[cache_key]
                if cur_px is not None:
                    if sl_price is not None and (entry_price is None or sl_price < entry_price) and cur_px <= sl_price:
                        reason = "SL_BREACH_GUARD"
                        detail = f"price=${cur_px:.2f} <= SL=${sl_price:.2f}"
                    elif entry_price is not None and cur_px <= entry_price * (1.0 - drop_pct):
                        reason = "FALLING_KNIFE_DROP"
                        detail = f"price=${cur_px:.2f} <= limit*(1-{drop_pct * 100:.1f}%)=${entry_price * (1.0 - drop_pct):.2f}"
                    elif entry_price is not None and (
                        cur_px >= entry_price * (1.0 + runaway_pct)
                        or (tp_price is not None and tp_price > entry_price and cur_px >= tp_price)
                    ):
                        reason = "RUNAWAY_PRICE_GUARD"
                        if tp_price is not None and tp_price > entry_price and cur_px >= tp_price:
                            detail = f"price=${cur_px:.2f} >= TP=${tp_price:.2f}"
                        else:
                            detail = f"price=${cur_px:.2f} >= limit*(1+{runaway_pct * 100:.1f}%)=${entry_price * (1.0 + runaway_pct):.2f}"

            if reason is None:
                continue

            # Pre-cancel live broker status/dealt_qty check (mitigates TOCTOU partial-fill race)
            live_ord = live_orders_by_id.get(oid)
            if isinstance(live_ord, dict):
                live_status = str(live_ord.get("order_status") or live_ord.get("status") or "").strip().upper()
                raw_live_dealt = live_ord.get("dealt_qty")
                if raw_live_dealt is None:
                    live_dealt = 0.0
                elif isinstance(raw_live_dealt, bool):
                    logger.warning(
                        "[Pending Entry Guard] Skipping auto-cancel for %s (%s): invalid bool live dealt_qty=%r.",
                        oid, symbol, raw_live_dealt,
                    )
                    continue
                else:
                    try:
                        live_dealt = float(raw_live_dealt)
                    except (TypeError, ValueError, OverflowError):
                        logger.warning(
                            "[Pending Entry Guard] Skipping auto-cancel for %s (%s): unparseable live dealt_qty=%r.",
                            oid, symbol, raw_live_dealt,
                        )
                        continue
                    if not math.isfinite(live_dealt) or live_dealt < 0:
                        logger.warning(
                            "[Pending Entry Guard] Skipping auto-cancel for %s (%s): non-finite/negative live dealt_qty=%r.",
                            oid, symbol, raw_live_dealt,
                        )
                        continue
                if live_status in ("FILLED_ALL", "FILLED"):
                    logger.warning(
                        "[Pending Entry Guard] Live broker order %s (%s) is already %s; skipping cancel and marking FILLED.",
                        oid, symbol, live_status,
                    )
                    with self._get_connection() as conn:
                        cur = conn.execute("""
                            UPDATE paper_orders
                            SET status = 'FILLED',
                                dealt_qty = MAX(COALESCE(dealt_qty, 0), COALESCE(quantity, 0)),
                                message = COALESCE(message, '') || ?
                            WHERE id = ?
                              AND status IN ('SUBMITTED', 'PENDING')
                        """, (f" [{reason}: LIVE_ALREADY_FILLED]", row["id"]))
                        conn.commit()
                    if client and hasattr(client, "invalidate_positions_cache"):
                        try:
                            client.invalidate_positions_cache()
                        except Exception as exc:
                            logger.warning(
                                "[Pending Entry Guard] invalidate_positions_cache failed for %s: %s",
                                oid, exc,
                            )
                    if cur.rowcount > 0:
                        actions.append({
                            "order_id": oid,
                            "symbol": symbol,
                            "order_side": "BUY",
                            "status": "FILLED",
                            "already_filled": True,
                            "reason": reason,
                            "detail": detail,
                        })
                    continue
                if live_status in ("FILLED_PART", "PARTIAL", "PARTIALLY_FILLED") or live_dealt > 0:
                    logger.warning(
                        "[Pending Entry Guard] Skipping auto-cancel for %s (%s): live broker reports partial fill (status=%s, dealt_qty=%.2f).",
                        oid, symbol, live_status or "UNKNOWN", live_dealt,
                    )
                    continue

            if not hasattr(client, "cancel_order"):
                logger.error(
                    "[Pending Entry Guard] Broker client lacks cancel_order; failing closed for %s (%s).",
                    oid, symbol,
                )
                continue

            # Fail closed: broker_ok only becomes True on explicit dict {"success": True}.
            broker_ok = False
            broker_filled_all = False
            broker_err = "unexpected broker cancel response"
            try:
                c_res = client.cancel_order(oid)
                if isinstance(c_res, dict):
                    msg_text = str(c_res.get("message") or "")
                    err_text = str(c_res.get("error") or "")
                    combined = f"{msg_text} {err_text}".strip()
                    if "FILLED_ALL" in combined.upper():
                        broker_filled_all = True
                        broker_err = combined
                    elif c_res.get("success") is True:
                        broker_ok = True
                        broker_err = ""
                    else:
                        broker_err = err_text or msg_text or "missing/false success flag"
                else:
                    combined = str(c_res or "")
                    if "FILLED_ALL" in combined.upper():
                        broker_filled_all = True
                        broker_err = combined
                    else:
                        broker_err = f"non-dict cancel response: {type(c_res).__name__}"
            except Exception as exc:
                err_str = str(exc)
                broker_err = err_str
                if "FILLED_ALL" in err_str.upper():
                    broker_filled_all = True

            if broker_filled_all:
                with self._get_connection() as conn:
                    cur = conn.execute("""
                        UPDATE paper_orders
                        SET status = 'FILLED',
                            dealt_qty = MAX(COALESCE(dealt_qty, 0), COALESCE(quantity, 0)),
                            message = COALESCE(message, '') || ?
                        WHERE id = ?
                          AND status IN ('SUBMITTED', 'PENDING')
                    """, (f" [{reason}: FILLED_ALL]", row["id"]))
                    conn.commit()
                if client and hasattr(client, "invalidate_positions_cache"):
                    try:
                        client.invalidate_positions_cache()
                    except Exception as exc:
                        logger.warning(
                            "[Pending Entry Guard] invalidate_positions_cache failed for %s: %s",
                            oid, exc,
                        )
                if cur.rowcount > 0:
                    logger.warning(
                        "[Pending Entry Guard] Order %s (%s) was already FILLED_ALL during %s cancel (%s); marked FILLED.",
                        oid, symbol, reason, broker_err,
                    )
                    actions.append({
                        "order_id": oid,
                        "symbol": symbol,
                        "order_side": "BUY",
                        "status": "FILLED",
                        "already_filled": True,
                        "reason": reason,
                        "detail": detail,
                    })
                else:
                    logger.warning(
                        "[Pending Entry Guard] Skipped FILLED update for %s (%s): row changed concurrently.",
                        oid, symbol,
                    )
            elif broker_ok:
                with self._get_connection() as conn:
                    cur = conn.execute("""
                        UPDATE paper_orders
                        SET status = 'CANCELLED',
                            message = COALESCE(message, '') || ?
                        WHERE id = ?
                          AND status IN ('SUBMITTED', 'PENDING')
                          AND COALESCE(dealt_qty, 0) = 0
                    """, (f" [{reason}: {detail}]", row["id"]))
                    conn.commit()
                if cur.rowcount > 0:
                    logger.warning(
                        "[Pending Entry Guard] Cancelled unfilled DAY BUY %s (%s): %s (%s).",
                        oid, symbol, reason, detail,
                    )
                    actions.append({
                        "order_id": oid,
                        "symbol": symbol,
                        "order_side": "BUY",
                        "status": "CANCELLED",
                        "reason": reason,
                        "detail": detail,
                    })
                else:
                    logger.warning(
                        "[Pending Entry Guard] Skipped CANCELLED update for %s (%s): row changed concurrently.",
                        oid, symbol,
                    )
            else:
                logger.error(
                    "[Pending Entry Guard] Failed to cancel unfilled DAY BUY %s (%s) for %s: %s",
                    oid, symbol, reason, broker_err,
                )

        return actions

    def evaluate_exit_sentinel(
        self,
        mock_market_prices: Optional[Dict[str, float]] = None,
        atrs: Optional[Dict[str, float]] = None,
        now_ny: Optional[datetime] = None
    ) -> List[Dict[str, Any]]:
        """
        L4 Deterministic Exit Sentinel (Sole Execution Owner).
        Monitors active positions against Stop Loss, Take Profit (TP1 50%), Chandelier Trailing Stop,
        mode-locked to each position's entry trading_mode (never global dashboard mode).
        At 10 min before OpenD close (e.g., 12:50 NY half-day, 15:50 NY full day), cancels unfilled DAY orders and closes open DAY positions. Never auto-flattens SWING.
        Executes automated SELL/BUY-to-cover orders to OpenD when thresholds are reached.
        """
        start_ns = time_mod.monotonic_ns()
        if not self.get_trading_enabled_status():
            logger.info("[L4 Exit Sentinel] Trading is disabled (trading_enabled=False). Skipping exit sentinel evaluation.")
            return []
        enforce_mode_exit = BridgeConfig.get_mode_exit_enforcement_enabled()
        include_broker_import = bool(
            getattr(self, "include_broker_import_in_exit_sentinel", False)
            or BridgeConfig.get_exit_sentinel_include_broker_import()
        )
        current_ny = now_ny or datetime.now(NY_TZ)
        if current_ny.tzinfo is None:
            current_ny = current_ny.replace(tzinfo=NY_TZ)
        else:
            current_ny = current_ny.astimezone(NY_TZ)
        default_mode = BridgeConfig.get_trading_mode() if enforce_mode_exit else getattr(self, "trading_mode", BridgeConfig.TRADING_MODE).upper()

        # Hard EOD cutoff (10 min before OpenD close): cancel any unfilled DAY orders before flattening open DAY positions.
        eod_schedule = self.get_us_session_schedule(now_ny=current_ny)
        in_day_eod_window = self._is_day_eod_flatten_window(current_ny, schedule=eod_schedule)
        if in_day_eod_window:
            self.cancel_unfilled_day_orders(now_ny=current_ny, schedule=eod_schedule)
        else:
            self.guard_pending_buy_orders(
                mock_market_prices=mock_market_prices,
                now_ny=current_ny,
                schedule=eod_schedule,
            )

        client = self.moomoo_client or get_moomoo_client()
        client_connected = bool(client and hasattr(client, "is_connected") and client.is_connected())
        positions = client.query_positions() if client_connected else []
        broker_positions_stale = bool(client and getattr(client, "_positions_stale", False) is True)
        exits_executed = []

        if not positions:
            # Also check local filled positions without matching closing orders (Long BUY & Short SELL)
            broker_filter_sql = "" if include_broker_import else "AND p1.source != 'BROKER_IMPORT'"
            with self._get_connection() as conn:
                unclosed = conn.execute(f"""
                    SELECT DISTINCT p1.symbol, p1.order_side, p1.quantity, p1.entry_price, p1.stop_loss_price, p1.take_profit_price
                    FROM paper_orders p1
                    WHERE p1.order_side IN ('BUY', 'SELL') AND p1.status = 'FILLED'
                    AND p1.source NOT LIKE 'EXIT_SENTINEL%' AND p1.source != 'AGENT_EARLY_EXIT'
                    {broker_filter_sql}
                    AND NOT EXISTS (
                        SELECT 1 FROM paper_orders p2
                        WHERE p2.symbol = p1.symbol
                          AND p2.order_side = (CASE WHEN p1.order_side = 'BUY' THEN 'SELL' ELSE 'BUY' END)
                          AND p2.status = 'FILLED'
                          AND p2.id > p1.id
                        GROUP BY p2.symbol HAVING SUM(p2.quantity) >= p1.quantity
                    )
                """).fetchall()
                for row in unclosed:
                    signed_qty = -int(row["quantity"]) if row["order_side"] == "SELL" else int(row["quantity"])
                    positions.append({
                        "code": row["symbol"],
                        "qty": signed_qty,
                        "cost_price": row["entry_price"]
                    })

        active_open_symbols = set()
        for pos in positions:
            symbol = str(pos.get("code", "")).strip()
            qty = int(pos.get("qty", 0))
            current_price, cost_price, _ = _extract_position_prices(pos)
            if qty == 0 or not symbol:
                continue
            active_open_symbols.add(symbol)

            is_short = qty < 0
            abs_qty = abs(qty)
            entry_side = "SELL" if is_short else "BUY"
            exit_side = "BUY" if is_short else "SELL"

            allowed, skip_reason, _ = _assess_position_sellability(pos, exit_side=exit_side, client=client)
            if not allowed:
                logger.info(
                    "[L4 Exit Sentinel] Skipping %s (%s): %s.",
                    symbol, "SHORT" if is_short else "LONG", skip_reason,
                )
                continue

            if mock_market_prices and symbol in mock_market_prices:
                raw_mock_px = mock_market_prices[symbol]
                if isinstance(raw_mock_px, bool):
                    current_price = None
                else:
                    try:
                        current_price = float(raw_mock_px)
                    except (TypeError, ValueError, OverflowError):
                        current_price = None
            elif client and hasattr(client, "is_connected") and client.is_connected():
                try:
                    q = client.get_stock_quote(symbol)
                    if isinstance(q, dict):
                        q_allowed, q_skip_reason, _ = _assess_position_sellability(q, exit_side=exit_side)
                        if not q_allowed:
                            logger.info(
                                "[L4 Exit Sentinel] Skipping %s (%s) via quote tradability: %s.",
                                symbol, "SHORT" if is_short else "LONG", q_skip_reason,
                            )
                            continue
                    if q and (q.get("cur_price") or q.get("price")):
                        current_price = float(q.get("cur_price") or q.get("price"))
                except Exception:
                    pass

            # Fetch structural SL, TP, trading_mode, and source from paper_orders matching the position's entry side
            with self._get_connection() as conn:
                _inactive_statuses = ("CANCELLED", "CANCELED", "REJECTED", "EXPIRED", "FAILED")

                entry_candidates = conn.execute("""
                    SELECT id, stop_loss_price, take_profit_price, entry_price, dealt_avg_price, trading_mode, source, position_episode_id, created_at
                    FROM paper_orders
                    WHERE symbol = ? AND order_side = ?
                      AND (
                          status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED', 'SUBMITTED', 'PENDING')
                          OR COALESCE(dealt_qty, 0) > 0
                      )
                      AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                      AND COALESCE(source, '') NOT IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                """, (symbol, entry_side)).fetchall()
                entry_row = max(entry_candidates, key=self._order_sort_key) if entry_candidates else None
                pos_episode_id = (
                    str(entry_row["position_episode_id"] or "").strip() or None
                    if entry_row
                    else None
                )

                tp1_row = None
                if entry_row and pos_episode_id:
                    # Explicit episode-scoped lookup: zero dependency on pre-history net_qty replay.
                    tp1_row = conn.execute("""
                        SELECT id FROM paper_orders
                        WHERE symbol = ? AND position_episode_id = ? AND order_side = ?
                          AND source = 'EXIT_SENTINEL_TP1'
                          AND (
                              status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED', 'SUBMITTED', 'PENDING')
                              OR COALESCE(dealt_qty, 0) > 0
                          )
                        LIMIT 1
                    """, (symbol, pos_episode_id, exit_side)).fetchone()
                elif entry_row:
                    # Replay orders chronologically (UTC-normalized created_at, id tie-break) to track TP1
                    # within the current open episode only. Immune to mixed NY/UTC offsets, out-of-order
                    # BROKER_IMPORT IDs, unfilled resting orders, partial-fill TP1s, pre-history qty drift,
                    # and scale-ins after a partial TP1 exit.
                    ep_orders = sorted(
                        conn.execute("""
                            SELECT id, order_side, quantity, dealt_qty, status, source, created_at
                            FROM paper_orders
                            WHERE symbol = ?
                        """, (symbol,)).fetchall(),
                        key=self._order_sort_key,
                    )
                    net_qty = 0
                    ep_tp1 = None
                    for ord_row in ep_orders:
                        o_status = str(ord_row["status"] or "").upper()
                        raw_dealt = ord_row["dealt_qty"]
                        dealt_qty = int(raw_dealt) if raw_dealt is not None else 0
                        ordered_qty = int(ord_row["quantity"] or 0)
                        if o_status in _inactive_statuses or o_status in ("SUBMITTED", "PENDING"):
                            o_qty = dealt_qty if dealt_qty > 0 else 0
                        else:
                            o_qty = dealt_qty if dealt_qty > 0 else ordered_qty
                        if o_qty <= 0:
                            continue
                        o_side = str(ord_row["order_side"] or "").upper()
                        o_src = str(ord_row["source"] or "").upper()
                        delta = o_qty if o_side == "BUY" else (-o_qty if o_side == "SELL" else 0)
                        if delta == 0:
                            continue
                        is_full_close_exit = (o_src.startswith("EXIT_SENTINEL") and o_src != "EXIT_SENTINEL_TP1")
                        is_tp1_exit = (
                            not is_full_close_exit
                            and o_side == exit_side
                            and o_src == "EXIT_SENTINEL_TP1"
                        )
                        is_partial_fill = (dealt_qty > 0 and ordered_qty > 0 and dealt_qty < ordered_qty)
                        prev_net = net_qty
                        net_qty += delta
                        prev_matches_side = (prev_net < 0) if is_short else (prev_net > 0)
                        if is_full_close_exit:
                            if not is_partial_fill:
                                ep_tp1 = None
                                net_qty = 0
                            elif net_qty == 0 or (prev_net > 0 > net_qty) or (prev_net < 0 < net_qty):
                                ep_tp1 = None
                        elif is_tp1_exit:
                            if prev_matches_side:
                                ep_tp1 = ord_row
                                # If unrecorded pre-history shares pushed net_qty past 0 on a partial TP1,
                                # keep the sign on the live side so subsequent closes/re-entries stay aligned.
                                if not is_short and net_qty <= 0:
                                    net_qty = 1
                                elif is_short and net_qty >= 0:
                                    net_qty = -1
                            else:
                                net_qty = 0
                                ep_tp1 = None
                        elif prev_net == 0 or (prev_net > 0 > net_qty) or (prev_net < 0 < net_qty) or net_qty == 0:
                            ep_tp1 = None
                    final_matches_side = (net_qty < 0) if is_short else (net_qty > 0)
                    if final_matches_side and ep_tp1 is not None:
                        tp1_row = ep_tp1

                open_exit_row = conn.execute("""
                    SELECT id, order_id, status FROM paper_orders
                    WHERE symbol = ? AND order_side = ? AND status IN ('SUBMITTED', 'PENDING')
                    LIMIT 1
                """, (symbol, exit_side)).fetchone()

            if open_exit_row:
                logger.info(
                    "[L4 Exit Sentinel] Skipping %s (%s): active %s exit order %s already exists.",
                    symbol, "SHORT" if is_short else "LONG", open_exit_row["status"], open_exit_row["order_id"],
                )
                continue

            if (
                not include_broker_import
                and entry_row
                and "source" in entry_row.keys()
                and str(entry_row["source"] or "").strip().upper() == "BROKER_IMPORT"
            ):
                logger.info("[L4 Exit Sentinel] Skipping BROKER_IMPORT position %s (excluded by default).", symbol)
                continue

            # Always lock exit rules to the position's entry trading_mode (never global dashboard mode).
            pos_mode = default_mode
            if entry_row and "trading_mode" in entry_row.keys() and entry_row["trading_mode"]:
                candidate_mode = str(entry_row["trading_mode"]).strip().upper()
                if candidate_mode in ("DAY", "SWING"):
                    pos_mode = candidate_mode

            if self._coerce_optional_positive_float(current_price) is None:
                logger.warning(
                    "[L4 Exit Sentinel] Skipping %s (%s): invalid market price %r.",
                    symbol, "SHORT" if is_short else "LONG", current_price,
                )
                continue

            wm_entry_price = self._resolve_watermark_entry_price(entry_row, cost_price)

            # 0. Hard DAY EOD Time-Exit (10 min before OpenD close). Never auto-flattens SWING positions or runs on weekends/holidays/after-hours.
            if pos_mode == "DAY" and in_day_eod_window:
                if self._find_matching_open_exit_order(symbol, exit_side, abs_qty, current_price):
                    continue
                eod_cutoff_label = (eod_schedule["day_eod_cutoff"] or self.DAY_EOD_CUTOFF).strftime("%H:%M")
                logger.warning(
                    "EXIT SENTINEL DAY TIME-EXIT (%s NY): %s (%s) at %s NY. Executing mandatory EOD %s.",
                    eod_cutoff_label, symbol, "SHORT" if is_short else "LONG", current_ny.strftime("%H:%M:%S"), exit_side
                )
                res = self.execute_position_exit(
                    symbol=symbol,
                    quantity=abs_qty,
                    reason="EXIT_SENTINEL_DAY_TIME_EXIT",
                    exit_price=current_price
                )
                if self._should_clear_watermark_after_exit(res, abs_qty):
                    entry_sl = self._coerce_optional_positive_float(entry_row["stop_loss_price"]) if entry_row else None
                    entry_tp1 = self._coerce_optional_positive_float(entry_row["take_profit_price"]) if entry_row else None
                    self._safe_clear_watermark(
                        symbol,
                        exit_reason="EXIT_SENTINEL_DAY_TIME_EXIT",
                        trading_mode=pos_mode,
                        entry_price=wm_entry_price,
                        sl_price=entry_sl,
                        tp1_price=entry_tp1,
                        exit_price=current_price,
                        include_exit_tick=True,
                        expected_side="SHORT" if is_short else "LONG",
                    )
                exits_executed.append(res)
                continue

            atr = (atrs and atrs.get(symbol)) or max(0.10, round(cost_price * 0.03, 2))
            if entry_row and entry_row["stop_loss_price"] and float(entry_row["stop_loss_price"]) > 0:
                sl_price = float(entry_row["stop_loss_price"])
            elif is_short:
                sl_price = round(cost_price + (1.5 * atr), 2)
            else:
                sl_price = round(max(0.01, cost_price - (1.5 * atr)), 2)

            rr_mult = 3.0 if pos_mode == "SWING" else 2.0
            if entry_row and entry_row["take_profit_price"] and float(entry_row["take_profit_price"]) > 0:
                tp1_price = float(entry_row["take_profit_price"])
            elif is_short:
                tp1_price = round(max(0.01, cost_price - (rr_mult * max(0.05, sl_price - cost_price))), 2)
            else:
                tp1_price = round(cost_price + (rr_mult * max(0.05, cost_price - sl_price)), 2)

            tp1_hit = (tp1_row is not None)

            if not tp1_hit:
                # Track PRE_TP1 watermark for observability without affecting POST_TP1 Chandelier stop
                try:
                    self._update_chandelier_watermark(
                        symbol, is_short, current_price, phase="PRE_TP1",
                        trading_mode=pos_mode, entry_price=wm_entry_price,
                        sl_price=sl_price, tp1_price=tp1_price,
                        position_episode_id=pos_episode_id,
                    )
                except sqlite3.Error as wm_err:
                    logger.error(
                        "[L4 Exit Sentinel] Failed to update PRE_TP1 watermark for %s (%s): %s",
                        symbol, "SHORT" if is_short else "LONG", wm_err,
                    )

            # 1. Chandelier Trailing Exit / Break-Even Defense (Post-TP1)
            if tp1_hit:
                try:
                    hwm, lwm = self._update_chandelier_watermark(
                        symbol, is_short, current_price, phase="POST_TP1",
                        trading_mode=pos_mode, entry_price=wm_entry_price,
                        sl_price=sl_price, tp1_price=tp1_price,
                        position_episode_id=pos_episode_id,
                    )
                except sqlite3.Error as wm_err:
                    logger.error(
                        "[L4 Exit Sentinel] Failed to update POST_TP1 watermark for %s (%s): %s. Skipping symbol this cycle.",
                        symbol, "SHORT" if is_short else "LONG", wm_err,
                    )
                    continue
                trail_mult = BridgeConfig.get_trailing_atr_multiplier()
                be_ref_price = wm_entry_price if wm_entry_price > 0.0 else cost_price
                if pos_mode == "DAY":
                    tight_mult = BridgeConfig.get_post_tp1_tight_atr_multiplier()
                    tight_gain_pct = BridgeConfig.get_post_tp1_tight_gain_pct()
                    gain_pct = 0.0
                    if be_ref_price > 0.0:
                        gain_pct = (((be_ref_price - lwm) / be_ref_price) if is_short else ((hwm - be_ref_price) / be_ref_price)) * 100.0
                    if gain_pct >= tight_gain_pct or current_ny.time() >= time(14, 30):
                        trail_mult = min(trail_mult, tight_mult)
                if is_short:
                    trailing_stop = min(be_ref_price, round(lwm + (trail_mult * atr), 2)) if be_ref_price > 0.0 else round(lwm + (trail_mult * atr), 2)
                    trailing_triggered = current_price >= trailing_stop
                else:
                    trailing_stop = max(be_ref_price, round(hwm - (trail_mult * atr), 2)) if be_ref_price > 0.0 else round(hwm - (trail_mult * atr), 2)
                    trailing_triggered = current_price <= trailing_stop

                if trailing_triggered:
                    if self._find_matching_open_exit_order(symbol, exit_side, abs_qty, current_price):
                        continue
                    logger.warning(
                        "EXIT SENTINEL TRIGGERED: %s (%s) price $%.2f hit Trailing/Break-Even Stop $%.2f. Executing trailing %s.",
                        symbol, "SHORT" if is_short else "LONG", current_price, trailing_stop, exit_side
                    )
                    res = self.execute_position_exit(
                        symbol=symbol,
                        quantity=abs_qty,
                        reason="EXIT_SENTINEL_CHANDELIER_TRAILING",
                        exit_price=current_price,
                        position_episode_id=pos_episode_id,
                    )
                    if self._should_clear_watermark_after_exit(res, abs_qty):
                        self._safe_clear_watermark(
                            symbol,
                            exit_reason="EXIT_SENTINEL_CHANDELIER_TRAILING",
                            trading_mode=pos_mode,
                            entry_price=wm_entry_price,
                            sl_price=sl_price,
                            tp1_price=tp1_price,
                            exit_price=current_price,
                            include_exit_tick=True,
                            expected_side="SHORT" if is_short else "LONG",
                        )
                    exits_executed.append(res)

            # 2. Stop Loss Hit (Pre-TP1) -> 100% full exit
            elif (current_price >= sl_price) if is_short else (current_price <= sl_price):
                if self._find_matching_open_exit_order(symbol, exit_side, abs_qty, current_price):
                    continue
                logger.warning(
                    "EXIT SENTINEL TRIGGERED: %s (%s) price $%.2f hit Stop Loss $%.2f. Executing full %s.",
                    symbol, "SHORT" if is_short else "LONG", current_price, sl_price, exit_side
                )
                res = self.execute_position_exit(
                    symbol=symbol,
                    quantity=abs_qty,
                    reason="EXIT_SENTINEL_STOP_LOSS",
                    exit_price=current_price,
                    position_episode_id=pos_episode_id,
                )
                if self._should_clear_watermark_after_exit(res, abs_qty):
                    self._safe_clear_watermark(
                        symbol,
                        exit_reason="EXIT_SENTINEL_STOP_LOSS",
                        trading_mode=pos_mode,
                        entry_price=wm_entry_price,
                        sl_price=sl_price,
                        tp1_price=tp1_price,
                        exit_price=current_price,
                        include_exit_tick=True,
                        expected_side="SHORT" if is_short else "LONG",
                    )
                exits_executed.append(res)

            # 3. Take Profit TP1 Hit -> Hybrid Dynamic Mode A/B Fee-Aware Partial Exit (HOM-492)
            elif (current_price <= tp1_price) if is_short else (current_price >= tp1_price):
                tp1_eval = self._evaluate_tp1_fee_eligibility(
                    entry_price=cost_price,
                    target_price=tp1_price,
                    total_qty=abs_qty
                )
                if not tp1_eval["eligible"]:
                    full_gross_pnl = ((cost_price - current_price) if is_short else (current_price - cost_price)) * abs_qty
                    full_rt_fee = MoomooFeeModel.calculate_roundtrip_fee(
                        entry_price=current_price if is_short else cost_price,
                        quantity=abs_qty,
                        exit_price=cost_price if is_short else current_price
                    )["total_fee"]
                    if full_gross_pnl <= full_rt_fee:
                        logger.warning(
                            "EXIT SENTINEL MODE B BLOCKED (NET P&L GUARD): %s (%s, qty=%d) gross_pnl=$%.2f <= roundtrip_fee=$%.2f. "
                            "Skipping negative-net full-target exit.",
                            symbol, "SHORT" if is_short else "LONG", abs_qty, full_gross_pnl, full_rt_fee
                        )
                        continue
                    if self._find_matching_open_exit_order(symbol, exit_side, abs_qty, current_price):
                        continue
                    logger.info(
                        "EXIT SENTINEL MODE B FULL TARGET: %s (%s, qty=%d) price $%.2f hit TP $%.2f. Executing full %s (gross=$%.2f, fee=$%.2f).",
                        symbol, "SHORT" if is_short else "LONG", abs_qty, current_price, tp1_price, exit_side, full_gross_pnl, full_rt_fee
                    )
                    res = self.execute_position_exit(
                        symbol=symbol,
                        quantity=abs_qty,
                        reason="EXIT_SENTINEL_FULL_TARGET",
                        exit_price=current_price,
                        position_episode_id=pos_episode_id,
                    )
                    if self._should_clear_watermark_after_exit(res, abs_qty):
                        self._safe_clear_watermark(
                            symbol,
                            exit_reason="EXIT_SENTINEL_FULL_TARGET",
                            trading_mode=pos_mode,
                            entry_price=wm_entry_price,
                            sl_price=sl_price,
                            tp1_price=tp1_price,
                            exit_price=current_price,
                            include_exit_tick=True,
                            expected_side="SHORT" if is_short else "LONG",
                        )
                    exits_executed.append(res)
                    continue

                tp_qty = tp1_eval["tp_qty"]
                gross_pnl = ((cost_price - current_price) if is_short else (current_price - cost_price)) * tp_qty
                rt_fee_actual = MoomooFeeModel.calculate_roundtrip_fee(
                    entry_price=current_price if is_short else cost_price,
                    quantity=tp_qty,
                    exit_price=cost_price if is_short else current_price
                )["total_fee"]

                if gross_pnl <= rt_fee_actual:
                    logger.warning(
                        "EXIT SENTINEL TP1 BLOCKED (NET P&L GUARD): %s (%s, tp_qty=%d) gross_pnl=$%.2f <= roundtrip_fee=$%.2f. "
                        "Skipping negative-net TP1.",
                        symbol, "SHORT" if is_short else "LONG", tp_qty, gross_pnl, rt_fee_actual
                    )
                    continue

                if self._find_matching_open_exit_order(symbol, exit_side, tp_qty, current_price):
                    continue

                logger.info(
                    "EXIT SENTINEL TRIGGERED: %s (%s) price $%.2f hit TP1 $%.2f. Executing 50%% TP %s (qty=%d, gross=$%.2f, fee=$%.2f).",
                    symbol, "SHORT" if is_short else "LONG", current_price, tp1_price, exit_side, tp_qty, gross_pnl, rt_fee_actual
                )
                res = self.execute_position_exit(
                    symbol=symbol,
                    quantity=tp_qty,
                    reason="EXIT_SENTINEL_TP1",
                    exit_price=current_price,
                    position_episode_id=pos_episode_id,
                )
                # Update SL to fee-aware Break-Even in matching active entry order only
                if (
                    isinstance(res, dict)
                    and res.get("success") is True
                    and not res.get("skipped")
                    and entry_row
                    and entry_row["id"] is not None
                ):
                    actual_tp_qty = int(res.get("quantity") or tp_qty)
                    remaining_qty = max(1, abs_qty - actual_tp_qty)
                    entry_ref = wm_entry_price
                    be_sl = self._calculate_fee_aware_breakeven_sl(
                        entry_price=entry_ref,
                        quantity=remaining_qty,
                        is_short=is_short
                    )
                    with self._get_connection() as conn:
                        conn.execute("""
                            UPDATE paper_orders SET stop_loss_price = ?
                            WHERE id = ?
                        """, (be_sl, entry_row["id"]))
                        conn.commit()
                exits_executed.append(res)

            # 4. SWING Mode Volatility Surge (> 2.5x ATR) when enforcement is enabled
            elif enforce_mode_exit and pos_mode == "SWING" and atr > 0 and abs(current_price - cost_price) > (2.5 * atr):
                if self._find_matching_open_exit_order(symbol, exit_side, abs_qty, current_price):
                    continue
                logger.warning(
                    "EXIT SENTINEL SWING VOLATILITY SURGE (>2.5x ATR): %s (%s) price $%.2f vs cost $%.2f (delta=$%.2f, ATR=$%.2f). Executing %s.",
                    symbol, "SHORT" if is_short else "LONG", current_price, cost_price,
                    abs(current_price - cost_price), atr, exit_side
                )
                res = self.execute_position_exit(
                    symbol=symbol,
                    quantity=abs_qty,
                    reason="EXIT_SENTINEL_SWING_VOLATILITY_SURGE",
                    exit_price=current_price,
                    position_episode_id=pos_episode_id,
                )
                if self._should_clear_watermark_after_exit(res, abs_qty):
                    self._safe_clear_watermark(
                        symbol,
                        exit_reason="EXIT_SENTINEL_SWING_VOLATILITY_SURGE",
                        trading_mode=pos_mode,
                        entry_price=wm_entry_price,
                        sl_price=sl_price,
                        tp1_price=tp1_price,
                        exit_price=current_price,
                        include_exit_tick=True,
                        expected_side="SHORT" if is_short else "LONG",
                    )
                exits_executed.append(res)

        still_connected = bool(client and hasattr(client, "is_connected") and client.is_connected())
        still_stale = bool(client and getattr(client, "_positions_stale", False) is True)
        if client_connected and not broker_positions_stale and still_connected and not still_stale:
            try:
                pruned_wm = self._prune_stale_watermarks(active_open_symbols)
                if pruned_wm > 0:
                    logger.info("[L4 Exit Sentinel] Pruned %d stale watermark row(s).", pruned_wm)
            except Exception as wm_err:
                logger.warning("[L4 Exit Sentinel] Failed to prune stale watermarks: %s", wm_err)
        else:
            logger.info("[L4 Exit Sentinel] Skipping stale watermark prune (OpenD disconnected or positions stale).")

        return exits_executed

    def evaluate_portfolio_positions(
        self,
        mock_market_prices: Optional[Dict[str, float]] = None,
        atrs: Optional[Dict[str, float]] = None
    ) -> List[Dict[str, Any]]:
        """
        Alias for evaluate_exit_sentinel providing explicit backward and API compatibility (HOM-386 / HOM-384).
        Monitors active positions against Stop Loss, Take Profit (TP1 50%), and Chandelier Trailing Stop.
        """
        return self.evaluate_exit_sentinel(mock_market_prices=mock_market_prices, atrs=atrs)

    # =========================================================================
    # Query & Broker Synchronization Helpers
    # =========================================================================
    @staticmethod
    def _normalize_opend_timestamp(raw_ts: Optional[str]) -> str:
        """Converts naive OpenD YYYY-MM-DD HH:MM:SS timestamps from America/New_York to timezone-aware ISO-8601."""
        s = str(raw_ts or "").strip()
        if not s:
            return datetime.now(timezone.utc).isoformat()
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=NY_TZ)
            return dt.isoformat()
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(s, fmt).replace(tzinfo=NY_TZ)
                return dt.isoformat()
            except ValueError:
                continue
        return s

    def sync_broker_orders(
        self,
        include_history: bool = True,
        history_days_back: int = 7,
        force_history: bool = False,
    ) -> Dict[str, Any]:
        """
        Two-way reconciliation between OpenD broker paper trading orders and local SQLite DB.
        Queries active and historical orders across all SIMULATE sub-accounts, updates paper_orders
        fill metrics (status, dealt_qty, dealt_avg_price, entry_price), and imports unmatched orders
        as BROKER_IMPORT.
        """
        client = self.moomoo_client or get_moomoo_client()
        mode = getattr(self, "trading_mode", BridgeConfig.TRADING_MODE).upper()
        if not client.is_connected():
            return {"synced": False, "reason": "OpenD is not connected", "updated_count": 0, "imported_count": 0}

        try:
            active_orders = client.query_orders() or []
            history_orders: List[Dict[str, Any]] = []
            if include_history and hasattr(client, "query_history_orders"):
                now_ts = datetime.now(timezone.utc).timestamp()
                last_hist_ts = getattr(self, "_last_history_orders_sync_ts", 0.0)
                if force_history or (now_ts - last_hist_ts >= 60.0):
                    self._last_history_orders_sync_ts = now_ts
                    history_orders = client.query_history_orders(days_back=history_days_back) or []

            merged_by_id: Dict[str, Dict[str, Any]] = {}
            for h_ord in history_orders:
                oid = str(h_ord.get("order_id", "")).strip()
                if oid:
                    merged_by_id[oid] = dict(h_ord)
            for a_ord in active_orders:
                oid = str(a_ord.get("order_id", "")).strip()
                if not oid:
                    continue
                prev = merged_by_id.get(oid)
                merged = dict(a_ord)
                if prev:
                    if int(merged.get("dealt_qty") or 0) <= 0 and int(prev.get("dealt_qty") or 0) > 0:
                        merged["dealt_qty"] = prev["dealt_qty"]
                    if float(merged.get("dealt_avg_price") or 0.0) <= 0.0 and float(prev.get("dealt_avg_price") or 0.0) > 0.0:
                        merged["dealt_avg_price"] = prev["dealt_avg_price"]
                    if not merged.get("acc_id") and prev.get("acc_id"):
                        merged["acc_id"] = prev["acc_id"]
                merged_by_id[oid] = merged

            broker_orders = list(merged_by_id.values())
            with self._get_connection() as conn:
                self._reconcile_phantom_exit_orders(conn)
                conn.commit()
            if not broker_orders:
                return {"synced": True, "updated_count": 0, "imported_count": 0}

            updated_count = 0
            imported_count = 0
            with self._get_connection() as conn:
                for b_ord in broker_orders:
                    b_id = str(b_ord.get("order_id", "")).strip()
                    b_status_raw = str(b_ord.get("order_status", "")).strip().upper()
                    if not b_id:
                        continue

                    # Map broker status to local status (FILLED_PART remains SUBMITTED so partial fills don't close lots prematurely)
                    mapped_status = "PENDING"
                    if b_status_raw in ("FILLED", "FILLED_ALL"):
                        mapped_status = "FILLED"
                    elif "FILLED_PART" in b_status_raw or "PARTIAL" in b_status_raw or "SUBMIT" in b_status_raw:
                        mapped_status = "SUBMITTED"
                    elif "CANCEL" in b_status_raw:
                        mapped_status = "CANCELLED"
                    elif "FAIL" in b_status_raw or "REJECT" in b_status_raw or "DISABLE" in b_status_raw:
                        mapped_status = "REJECTED"

                    b_dealt_qty = int(b_ord.get("dealt_qty") or 0)
                    b_dealt_avg_price = float(b_ord.get("dealt_avg_price") or 0.0)
                    b_acc_id = str(b_ord.get("acc_id") or "").strip() or None

                    existing = conn.execute(
                        """SELECT id, status, dealt_qty, dealt_avg_price, entry_price, market_price,
                                  order_side, quantity, acc_id, created_at,
                                  estimated_fee, actual_fee, max_buying_power_snapshot, entry_slippage
                           FROM paper_orders WHERE order_id = ?""",
                        (b_id,)
                    ).fetchone()

                    raw_actual_fee = b_ord.get("actual_fee")
                    if raw_actual_fee is None:
                        raw_actual_fee = b_ord.get("fee")
                    b_actual_fee: Optional[float] = None
                    if raw_actual_fee is not None and str(raw_actual_fee).strip() != "":
                        try:
                            parsed_fee = float(raw_actual_fee)
                            if math.isfinite(parsed_fee) and parsed_fee >= 0.0:
                                b_actual_fee = round(parsed_fee, 4)
                            else:
                                logger.warning("Ignoring non-finite/negative broker fee for order %s: %r", b_id, raw_actual_fee)
                        except (ValueError, TypeError):
                            logger.warning("Ignoring unparseable broker fee for order %s: %r", b_id, raw_actual_fee)

                    if existing:
                        prev_dealt_qty = int(existing["dealt_qty"] or 0)
                        prev_dealt_avg = float(existing["dealt_avg_price"] or 0.0)
                        prev_entry = float(existing["entry_price"] or 0.0)
                        prev_mkt = existing["market_price"]
                        prev_created_at = str(existing["created_at"] or "").strip()
                        norm_created_at = (
                            self._normalize_opend_timestamp(b_ord.get("create_time") or prev_created_at)
                            if (not prev_created_at or ("T" not in prev_created_at and "+" not in prev_created_at and not prev_created_at.endswith("Z")))
                            else prev_created_at
                        )
                        new_entry = (
                            b_dealt_avg_price
                            if (b_dealt_avg_price > 0.0 and mapped_status == "FILLED")
                            else prev_entry
                        )
                        new_acc_id = b_acc_id or existing["acc_id"]
                        new_slippage = compute_entry_slippage(b_dealt_avg_price, prev_mkt)
                        if new_slippage is None:
                            new_slippage = existing["entry_slippage"]
                        new_est_fee = compute_order_estimated_fee(
                            b_dealt_avg_price if b_dealt_avg_price > 0.0 else new_entry,
                            b_dealt_qty if b_dealt_qty > 0 else int(existing["quantity"] or 0),
                            side=str(existing["order_side"] or b_ord.get("trd_side") or "BUY"),
                        )
                        if new_est_fee is None:
                            new_est_fee = existing["estimated_fee"]
                        new_actual_fee = b_actual_fee if b_actual_fee is not None else existing["actual_fee"]
                        needs_update = (
                            existing["status"] != mapped_status
                            or prev_dealt_qty != b_dealt_qty
                            or abs(prev_dealt_avg - b_dealt_avg_price) > 1e-6
                            or abs(prev_entry - new_entry) > 1e-6
                            or (new_acc_id != existing["acc_id"])
                            or (norm_created_at != prev_created_at)
                            or (new_slippage != existing["entry_slippage"])
                            or (new_est_fee != existing["estimated_fee"])
                            or (new_actual_fee != existing["actual_fee"])
                        )
                        if needs_update:
                            conn.execute(
                                """UPDATE paper_orders
                                   SET status = ?, dealt_qty = ?, dealt_avg_price = ?, entry_price = ?,
                                       acc_id = ?, created_at = ?, opend_status = 'CONNECTED',
                                       estimated_fee = ?, actual_fee = ?, entry_slippage = ?
                                   WHERE id = ?""",
                                (
                                    mapped_status, b_dealt_qty, b_dealt_avg_price, new_entry,
                                    new_acc_id, norm_created_at,
                                    new_est_fee, new_actual_fee, new_slippage,
                                    existing["id"],
                                )
                            )
                            updated_count += 1
                    else:
                        # Import unmatched external / broker order into paper_orders
                        b_code = str(b_ord.get("code", "")).strip()
                        b_side = str(b_ord.get("trd_side", "BUY")).strip().upper()
                        b_qty = int(b_ord.get("qty", 0))
                        b_price = float(b_ord.get("price", 0.0))
                        b_entry_price = (
                            b_dealt_avg_price
                            if (b_dealt_avg_price > 0.0 and mapped_status == "FILLED")
                            else b_price
                        )
                        b_quote_price = None
                        if b_ord.get("market_price") is None and b_code and hasattr(client, "get_stock_quote"):
                            try:
                                b_quote = client.get_stock_quote(b_code)
                                if isinstance(b_quote, dict):
                                    b_quote_price = _resolve_market_price(b_quote.get("cur_price"), b_quote.get("price"))
                            except Exception:
                                b_quote_price = None
                        b_market_price = _resolve_market_price(
                            b_ord.get("market_price"),
                            b_quote_price,
                            b_dealt_avg_price if b_dealt_avg_price > 0 else None,
                            b_price,
                        )
                        b_time = self._normalize_opend_timestamp(b_ord.get("create_time"))
                        b_est_fee = compute_order_estimated_fee(
                            b_dealt_avg_price if b_dealt_avg_price > 0 else b_entry_price,
                            b_dealt_qty if b_dealt_qty > 0 else b_qty,
                            side=b_side,
                        )
                        b_slippage = compute_entry_slippage(b_dealt_avg_price, b_market_price)
                        b_bp_snapshot = self.get_max_buying_power_limit()
                        
                        # Anti-Stop-Hunt: Use 1.5x ATR buffer instead of fixed 5% fallback
                        ref_price = b_entry_price if b_entry_price > 0 else b_price
                        b_atr = max(0.10, round(ref_price * 0.03, 2))
                        b_sl = round(max(0.01, ref_price - (1.5 * b_atr)), 2)
                        # Do not guess an active episode ID for unmatched historical BROKER_IMPORT rows;
                        # leaving NULL safely routes through the PR #191 chronological replay fallback.
                        b_episode_id = None
                        conn.execute("""
                            INSERT INTO paper_orders (
                                client_order_id, order_id, cycle_id, symbol, order_side,
                                quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                                status, opend_status, message, time_in_force, trading_mode, source,
                                dealt_qty, dealt_avg_price, acc_id,
                                estimated_fee, actual_fee, max_buying_power_snapshot, entry_slippage,
                                position_episode_id, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            f"BROKER-{b_id}",
                            b_id,
                            "EXTERNAL_BROKER",
                            b_code,
                            b_side,
                            b_qty,
                            b_entry_price,
                            b_market_price,
                            b_sl,
                            round(ref_price * 1.15, 2),
                            mapped_status,
                            "CONNECTED",
                            f"Imported from OpenD broker order {b_id}",
                            "DAY",
                            mode,
                            "BROKER_IMPORT",
                            b_dealt_qty,
                            b_dealt_avg_price,
                            b_acc_id,
                            b_est_fee,
                            b_actual_fee,
                            b_bp_snapshot,
                            b_slippage,
                            b_episode_id,
                            b_time
                        ))
                        imported_count += 1

                if history_orders:
                    unmatched_phantoms = conn.execute("""
                        SELECT id, order_id FROM paper_orders
                        WHERE status = 'FILLED'
                          AND (dealt_qty IS NULL OR dealt_qty <= 0)
                          AND (dealt_avg_price IS NULL OR dealt_avg_price <= 0.0)
                          AND (source LIKE 'EXIT_SENTINEL%' OR source = 'AGENT_EARLY_EXIT' OR order_id LIKE 'ORD-%')
                    """).fetchall()
                    for ph in unmatched_phantoms:
                        if str(ph["order_id"] or "").strip() not in merged_by_id:
                            conn.execute("UPDATE paper_orders SET status = 'CANCELLED' WHERE id = ?", (ph["id"],))
                            updated_count += 1

                conn.commit()

            return {"synced": True, "updated_count": updated_count, "imported_count": imported_count}
        except Exception as e:
            logger.error("Error during sync_broker_orders: %s", e)
            return {"synced": False, "error": str(e), "updated_count": 0, "imported_count": 0}

    @staticmethod
    def _is_selling_deliberation(delib: Dict[str, Any]) -> bool:
        """Returns True if a deliberation record belongs to held-position monitoring/exit flow."""
        danial = delib.get("danial") or {}
        haziq = delib.get("haziq") or {}
        return (
            danial.get("status") == "MONITORING_ONLY"
            or delib.get("stage_reached") == "L2_EARLY_EXIT"
            or delib.get("final_decision") == "AGENT_EARLY_EXIT_DISPATCHED"
            or haziq.get("held_action") in ("HOLD", "EXIT_REQUEST")
        )

    def _build_stage_status(
        self,
        trading_enabled: bool,
        pause_buying: bool,
        held_count: int,
        watchlist_count: int,
        latest_cycle: Optional[Dict[str, Any]],
        deliberations: List[Dict[str, Any]],
        orders: List[Dict[str, Any]],
    ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """Computes separate Buying and Selling status metadata for stages L1-L4."""
        if not trading_enabled:
            disabled_entry = {
                "status": "DISABLED",
                "count": 0,
                "last_activity": None,
                "reason": "Trading is disabled",
            }
            return {
                stage: {"buying": dict(disabled_entry), "selling": dict(disabled_entry)}
                for stage in ("l1", "l2", "l3", "l4")
            }

        latest_cycle_ts = latest_cycle.get("created_at") if latest_cycle else None
        buy_orders = [o for o in orders if str(o.get("order_side", "")).upper() == "BUY"]
        sell_orders = [o for o in orders if str(o.get("order_side", "")).upper() == "SELL"]
        last_buy_order_ts = buy_orders[0].get("created_at") if buy_orders else None
        last_sell_order_ts = sell_orders[0].get("created_at") if sell_orders else None

        sell_delibs = [d for d in deliberations if self._is_selling_deliberation(d)]
        buy_delibs = [d for d in deliberations if not self._is_selling_deliberation(d)]
        last_buy_delib_ts = max((d.get("timestamp") for d in buy_delibs if d.get("timestamp")), default=latest_cycle_ts)
        last_sell_delib_ts = max((d.get("timestamp") for d in sell_delibs if d.get("timestamp")), default=latest_cycle_ts)

        # Buying flow
        if pause_buying:
            buying_stages = {
                "l1": {"status": "PAUSED", "count": 0, "last_activity": last_buy_delib_ts, "reason": "Buying paused"},
                "l2": {"status": "PAUSED", "count": 0, "last_activity": last_buy_delib_ts, "reason": "Buying paused"},
                "l3": {"status": "PAUSED", "count": 0, "last_activity": last_buy_delib_ts, "reason": "Buying paused"},
                "l4": {"status": "PAUSED", "count": 0, "last_activity": last_buy_order_ts, "reason": "Buying paused"},
            }
        else:
            has_buy_delibs = len(buy_delibs) > 0
            l1_buy_count = (
                len([d for d in buy_delibs if d.get("tariq", {}).get("passed") and d.get("nawwar", {}).get("passed")])
                if has_buy_delibs
                else int(latest_cycle.get("passed_l1") or 0) if latest_cycle and not sell_delibs else 0
            )
            l2_buy_count = (
                len([d for d in buy_delibs if d.get("haziq", {}).get("passed")])
                if has_buy_delibs
                else int(latest_cycle.get("passed_l2") or 0) if latest_cycle and not sell_delibs else 0
            )
            l3_buy_count = (
                len([d for d in buy_delibs if d.get("danial", {}).get("passed")])
                if has_buy_delibs
                else int(latest_cycle.get("passed_l3") or 0) if latest_cycle and not sell_delibs else 0
            )
            l4_buy_count = len(buy_orders)
            buy_active = watchlist_count > 0 or has_buy_delibs or l1_buy_count > 0
            buy_status = "ACTIVE" if buy_active else "IDLE"
            l4_buy_status = "ACTIVE" if (buy_active or l4_buy_count > 0) else "IDLE"
            buy_reason = "Watchlist buying active" if buy_active else "No watchlist candidates"

            buying_stages = {
                "l1": {"status": buy_status, "count": l1_buy_count, "last_activity": last_buy_delib_ts if buy_active else None, "reason": buy_reason},
                "l2": {"status": buy_status, "count": l2_buy_count, "last_activity": last_buy_delib_ts if buy_active else None, "reason": buy_reason},
                "l3": {"status": buy_status, "count": l3_buy_count, "last_activity": last_buy_delib_ts if buy_active else None, "reason": buy_reason},
                "l4": {"status": l4_buy_status, "count": l4_buy_count, "last_activity": last_buy_order_ts, "reason": "Buy execution ready" if l4_buy_status == "ACTIVE" else "No buy orders"},
            }

        # Selling / held-position monitoring flow (runs independently of pause_buying)
        sell_active = held_count > 0 or len(sell_delibs) > 0
        sell_status = "ACTIVE" if sell_active else "IDLE"
        l1_sell_count = len(sell_delibs) if sell_delibs else held_count
        l2_sell_count = (
            len([d for d in sell_delibs if (d.get("haziq") or {}).get("held_action") == "EXIT_REQUEST"])
            if sell_delibs
            else 0
        )
        l4_sell_count = len(sell_orders)
        l4_sell_status = "ACTIVE" if (sell_active or l4_sell_count > 0) else "IDLE"
        sell_reason = f"Monitoring {held_count} held position(s)" if held_count > 0 else ("Exit monitoring active" if sell_delibs else "No held positions")

        selling_stages = {
            "l1": {"status": sell_status, "count": l1_sell_count, "last_activity": last_sell_delib_ts if sell_active else last_sell_order_ts, "reason": sell_reason},
            "l2": {"status": sell_status, "count": l2_sell_count, "last_activity": last_sell_delib_ts if sell_active else last_sell_order_ts, "reason": sell_reason},
            "l3": {"status": "SKIPPED", "count": 0, "last_activity": None, "reason": "L3 audit skipped for held position monitoring"},
            "l4": {"status": l4_sell_status, "count": l4_sell_count, "last_activity": last_sell_order_ts, "reason": "Exit sentinel & sell execution" if l4_sell_status == "ACTIVE" else "No held positions or sell orders"},
        }

        return {
            stage: {"buying": buying_stages[stage], "selling": selling_stages[stage]}
            for stage in ("l1", "l2", "l3", "l4")
        }

    def get_recent_activity(self, limit: int = 10) -> Dict[str, Any]:
        """Returns recent cycles, latest deliberation cards, and order records with broker sync."""
        try:
            self.sync_broker_orders()
        except Exception as sync_err:
            logger.warning("Broker order/position sync error in get_recent_activity: %s", sync_err)

        trading_enabled = self.get_trading_enabled_status()
        pause_buying = self.get_pause_buying_status()
        raw_watchlist = self.load_watchlist_candidates(max_candidates=None)
        watchlist_count = len(raw_watchlist)
        client = self.moomoo_client or get_moomoo_client()
        active_positions = client.query_positions() if (hasattr(client, "is_connected") and client.is_connected()) else []
        held_count = len([
            p for p in active_positions
            if int(p.get("qty", 0)) > 0 and self._is_tradable_position(p)
        ])

        with self._get_connection() as conn:
            cycles_cursor = conn.execute("""
                SELECT cycle_id, created_at, status, total_candidates,
                       passed_l1, passed_l2, passed_l3, orders_placed,
                       trading_mode, watchlist_candidates, monitored_positions, is_buying_paused
                FROM simulation_cycles
                ORDER BY id DESC LIMIT ?
            """, (limit,))
            cycles = [dict(r) for r in cycles_cursor.fetchall()]

            latest_cycle_id = cycles[0]["cycle_id"] if cycles else None
            deliberations = []
            if latest_cycle_id:
                delib_cursor = conn.execute("""
                    SELECT id, cycle_id, symbol, timestamp, stage_reached, final_decision,
                           tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit,
                           order_id, client_order_id
                    FROM agent_deliberations
                    WHERE cycle_id = ?
                    ORDER BY id ASC
                """, (latest_cycle_id,))
                for row in delib_cursor.fetchall():
                    item = dict(row)
                    item["tariq"] = json.loads(item.pop("tariq_analysis"))
                    item["nawwar"] = json.loads(item.pop("nawwar_analysis"))
                    item["haziq"] = json.loads(item.pop("haziq_synthesis"))
                    item["danial"] = json.loads(item.pop("danial_audit"))
                    deliberations.append(item)

            # Retrieve recent orders enriched with thesis & FIFO P&L
            enriched_orders, _ = self._match_trades_and_enrich_orders(conn)
            all_ordered = sorted(enriched_orders.values(), key=lambda o: int(o["id"]), reverse=True)
            orders = all_ordered[:50]

            # Aggregate stats
            stats_cursor = conn.execute("""
                SELECT COUNT(*) as total_cycles,
                       SUM(orders_placed) as total_orders
                FROM simulation_cycles
            """)
            st = dict(stats_cursor.fetchone() or {})

            latest_cycle = cycles[0] if cycles else None
            latest_cycle_watchlist = latest_cycle.get("watchlist_candidates") if (latest_cycle and "watchlist_candidates" in latest_cycle) else watchlist_count
            latest_cycle_monitored = latest_cycle.get("monitored_positions") if (latest_cycle and "monitored_positions" in latest_cycle) else held_count

            stage_status = self._build_stage_status(
                trading_enabled=trading_enabled,
                pause_buying=pause_buying,
                held_count=held_count,
                watchlist_count=watchlist_count,
                latest_cycle=latest_cycle,
                deliberations=deliberations,
                orders=orders,
            )

            agent_statuses = (
                self.dispatcher.get_agent_states(refresh_remote=True, cycle_id=latest_cycle_id)
                if getattr(self, "dispatcher", None) and hasattr(self.dispatcher, "get_agent_states")
                else {}
            )

            market_status = {
                "raw_state": "UNAVAILABLE",
                "label": "Unavailable",
                "category": "unavailable",
                "is_open": False,
                "source": "unavailable",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            try:
                if client is not None and hasattr(client, "get_us_market_status"):
                    fetched_market_status = client.get_us_market_status()
                    if isinstance(fetched_market_status, dict):
                        market_status = fetched_market_status
            except Exception as market_err:
                logger.warning("Failed to fetch US market status in get_recent_activity: %s", market_err)

            return {
                "status": "OK",
                "cycles": cycles,
                "latest_cycle_id": latest_cycle_id,
                "deliberations": deliberations,
                "orders": orders,
                "trading_enabled": trading_enabled,
                "pause_buying": pause_buying,
                "stage_status": stage_status,
                "dispatch_telemetry": self.get_dispatch_telemetry(),
                "agent_statuses": agent_statuses,
                "market_status": market_status,
                "watchlist_candidates_count": watchlist_count,
                "monitored_positions_count": held_count,
                "stats": {
                    "total_cycles": st.get("total_cycles") or 0,
                    "total_orders": st.get("total_orders") or 0,
                    "latest_candidates": len(deliberations),
                    "watchlist_candidates": latest_cycle_watchlist,
                    "monitored_positions": latest_cycle_monitored,
                    "pause_buying": pause_buying,
                    "trading_enabled": trading_enabled,
                }
            }

    def get_deliberations(
        self,
        cycle_id: Optional[str] = None,
        symbol: Optional[str] = None,
        limit: int = 50
    ) -> Dict[str, Any]:
        """
        Retrieves agent deliberations with full transparency into Nawwar news source,
        news confidence level, and corporate buyout screening status.
        """
        with self._get_connection() as conn:
            query = """
                SELECT id, cycle_id, symbol, timestamp, stage_reached, final_decision,
                       tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit,
                       order_id, client_order_id
                FROM agent_deliberations
            """
            params: List[Any] = []
            clauses: List[str] = []
            if cycle_id:
                clauses.append("cycle_id = ?")
                params.append(cycle_id)
            if symbol:
                clean_sym = symbol.strip().upper()
                clauses.append("(symbol = ? OR symbol = ?)")
                params.extend([clean_sym, f"US.{clean_sym}"])
            if clauses:
                query += " WHERE " + " AND ".join(clauses)
            query += " ORDER BY id DESC LIMIT ?"
            params.append(limit)

            cursor = conn.execute(query, tuple(params))
            items = []
            for row in cursor.fetchall():
                item = dict(row)
                item["tariq"] = json.loads(item.pop("tariq_analysis"))
                item["nawwar"] = json.loads(item.pop("nawwar_analysis"))
                item["haziq"] = json.loads(item.pop("haziq_synthesis"))
                item["danial"] = json.loads(item.pop("danial_audit"))
                items.append(item)

            return {
                "status": "OK",
                "count": len(items),
                "deliberations": items
            }

    def _match_trades_and_enrich_orders(self, conn: sqlite3.Connection) -> Tuple[Dict[int, Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Executes FIFO matching across all historical paper orders.
        Returns:
            - enriched_orders_by_id: dict of order_id -> enriched order dict
            - closed_trades: list of round-trip closed trade dicts (most recent exit first)
        """
        # 1. Retrieve all orders ordered chronologically
        all_cur = conn.execute("""
            SELECT id, client_order_id, order_id, cycle_id, symbol, order_side,
                   quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                   status, opend_status, message, time_in_force, trading_mode, source,
                   dealt_qty, dealt_avg_price, estimated_fee, acc_id, borrowed_amount, created_at
            FROM paper_orders
            ORDER BY created_at ASC, id ASC
        """)
        all_orders = [dict(r) for r in all_cur.fetchall()]

        # 2. Targeted fetch of deliberations matching order cycles/IDs (avoids scanning 160k+ historical rows)
        relevant_cycles = list({str(o["cycle_id"]) for o in all_orders if o.get("cycle_id")})
        relevant_order_ids = list({str(o["order_id"]) for o in all_orders if o.get("order_id")})
        relevant_client_ids = list({str(o["client_order_id"]) for o in all_orders if o.get("client_order_id")})

        deliberations_by_order_id = {}
        deliberations_by_client_id = {}
        deliberations_by_cycle_sym = {}

        if relevant_cycles or relevant_order_ids or relevant_client_ids:
            clauses = []
            params = []
            if relevant_cycles:
                clauses.append(f"cycle_id IN ({','.join('?' for _ in relevant_cycles)})")
                params.extend(relevant_cycles)
            if relevant_order_ids:
                clauses.append(f"order_id IN ({','.join('?' for _ in relevant_order_ids)})")
                params.extend(relevant_order_ids)
            if relevant_client_ids:
                clauses.append(f"client_order_id IN ({','.join('?' for _ in relevant_client_ids)})")
                params.extend(relevant_client_ids)

            delib_query = f"""
                SELECT id, cycle_id, symbol, timestamp, stage_reached, final_decision,
                       tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit,
                       order_id, client_order_id
                FROM agent_deliberations
                WHERE {' OR '.join(clauses)}
            """
            delib_cursor = conn.execute(delib_query, tuple(params))
            for d in delib_cursor.fetchall():
                d_dict = dict(d)
                for k in ("haziq_synthesis", "danial_audit", "tariq_analysis", "nawwar_analysis"):
                    val = d_dict.get(k)
                    clean_k = k.replace("_analysis", "").replace("_synthesis", "").replace("_audit", "")
                    if isinstance(val, str):
                        try:
                            d_dict[clean_k] = json.loads(val)
                        except Exception:
                            d_dict[clean_k] = {}
                    else:
                        d_dict[clean_k] = val or {}

                if d_dict.get("order_id"):
                    deliberations_by_order_id[str(d_dict["order_id"])] = d_dict
                if d_dict.get("client_order_id"):
                    deliberations_by_client_id[str(d_dict["client_order_id"])] = d_dict
                cycle_id = str(d_dict.get("cycle_id") or "")
                sym = str(d_dict.get("symbol", "")).upper()
                clean_sym = sym.split(".")[-1]
                deliberations_by_cycle_sym[(cycle_id, sym)] = d_dict
                deliberations_by_cycle_sym[(cycle_id, clean_sym)] = d_dict
                deliberations_by_cycle_sym[(cycle_id, f"US.{clean_sym}")] = d_dict

        # 3. Helper to determine order reason/thesis and plain-language trade rationale
        def synthesize_trade_rationale(
            side: str,
            price: float,
            status: str,
            source: str,
            msg: str,
            delib: Optional[Dict[str, Any]] = None,
            cost_price: Optional[float] = None,
            pnl_usd: Optional[float] = None,
            pnl_pct: Optional[float] = None,
            symbol: Optional[str] = None,
            is_short: bool = False,
        ) -> str:
            sym = (symbol or "").upper()
            side = (side or "").upper()
            source = (source or "").upper()
            msg = msg or ""
            haziq = delib.get("haziq", {}) if delib else {}
            tariq = delib.get("tariq", {}) if delib else {}

            score = haziq.get("composite_score") or haziq.get("s_total")
            mode = haziq.get("trading_mode", "DAY")
            held_action = haziq.get("held_action", "")
            structural_breakdown = tariq.get("structural_breakdown")
            resistance = tariq.get("resistance_level")

            # 1. Early Threat Exit / Structural Breakdown (e.g. US.DSGR)
            if (
                "AGENT_EARLY_EXIT" in source
                or "EARLY_EXIT" in source
                or "Early Threat Exit" in msg
                or "AGENT_EARLY_EXIT" in msg
                or held_action == "EXIT_REQUEST"
                or structural_breakdown
            ):
                pnl_str = f" ({pnl_pct:+.2f}%)" if (pnl_pct is not None and cost_price) else ""
                if is_short:
                    cost_str = f" from original short entry of ${cost_price:.2f}" if cost_price else ""
                    support_str = f" near ${resistance:.2f} support" if resistance else f" near ${price:.2f}"
                    return (
                        f"Covered short at ${price:.2f}{cost_str}{pnl_str} to protect capital. "
                        f"Technical threat or structural reversal{support_str} indicated downside exhaustion. "
                        f"Buying to cover now locks in position discipline and prevents adverse squeeze exposure."
                    )
                cost_str = f" from original entry of ${cost_price:.2f}" if cost_price else ""
                ceiling_str = f" near ${resistance:.2f} ceiling" if resistance else f" near ${price:.2f} resistance"
                return (
                    f"Exited at ${price:.2f}{cost_str}{pnl_str} to protect capital. "
                    f"High volume resistance and structural rejection{ceiling_str} indicated price exhaustion. "
                    f"Selling now prevents funds from being trapped in a stagnant position."
                )

            # 2. Stop Loss
            if "STOP_LOSS" in source or "Stop Loss" in msg or "SL" in source:
                cost_str = f" against entry ${cost_price:.2f}" if cost_price else ""
                pnl_str = f" ({pnl_pct:+.2f}%)" if (pnl_pct is not None and cost_price) else ""
                if is_short:
                    return (
                        f"Stop Loss triggered on short cover at ${price:.2f}{cost_str}{pnl_str}. "
                        f"Bought to cover position strictly to protect equity and enforce disciplined risk limits."
                    )
                return (
                    f"Stop Loss triggered at ${price:.2f}{cost_str}{pnl_str}. "
                    f"Exited position strictly to protect equity and enforce disciplined risk limits."
                )

            # 3. Take Profit
            if "TAKE_PROFIT" in source or "Take Profit" in msg or "TP" in source:
                cost_str = f" from entry ${cost_price:.2f}" if cost_price else ""
                pnl_str = f" ({pnl_pct:+.2f}%)" if (pnl_pct is not None and cost_price) else ""
                if is_short:
                    return (
                        f"Take Profit target reached on short cover at ${price:.2f}{cost_str}{pnl_str}. "
                        f"Bought to cover and secured realized profit according to strategy risk-reward targets."
                    )
                return (
                    f"Take Profit target reached at ${price:.2f}{cost_str}{pnl_str}. "
                    f"Secured realized profit according to strategy risk-reward targets."
                )

            # 4. Manual Liquidation
            if "MANUAL_LIQUIDATION" in source or "MANUAL_LIQUIDATION" in msg:
                if is_short:
                    cost_str = f" from short entry ${cost_price:.2f}" if cost_price else ""
                    pnl_str = f" ({pnl_pct:+.2f}%)" if (pnl_pct is not None and cost_price) else ""
                    return (
                        f"Manual short cover executed at ${price:.2f}{cost_str}{pnl_str} to rebalance portfolio capital."
                    )
                return (
                    f"Manual liquidation executed at ${price:.2f} to rebalance portfolio capital."
                )

            # 5. BUY-to-cover SHORT or BUY Setup Entry
            if side == "BUY":
                if is_short:
                    cost_str = f" from short entry ${cost_price:.2f}" if cost_price else ""
                    pnl_str = f" ({pnl_pct:+.2f}%)" if (pnl_pct is not None and cost_price) else ""
                    return f"Short position covered at ${price:.2f}{cost_str}{pnl_str} to manage portfolio exposure and risk."
                tp1 = haziq.get("take_profit_price")
                sl = haziq.get("stop_loss_price")
                if score and tp1 and sl:
                    return (
                        f"Entered at ${price:.2f} targeting ${tp1:.2f} with stop loss at ${sl:.2f}. "
                        f"Setup approved by Haziq (Composite Score: {score:.1f}/100, {mode} mode) "
                        f"based on confirmed volume accumulation and favorable risk-reward."
                    )
                elif score:
                    return (
                        f"Entered at ${price:.2f} approved by Haziq (Composite Score: {score:.1f}/100, {mode} mode) "
                        f"based on technical momentum and sentiment confirmation."
                    )
                else:
                    return f"Entered at ${price:.2f} based on screening volume and momentum criteria."

            # 6. Generic SELL
            if side == "SELL":
                cost_str = f" from entry ${cost_price:.2f}" if cost_price else ""
                pnl_str = f" ({pnl_pct:+.2f}%)" if (pnl_pct is not None and cost_price) else ""
                return f"Position closed at ${price:.2f}{cost_str}{pnl_str} to manage portfolio exposure and risk."

            return f"Order placed at ${price:.2f} to execute strategy allocation."

        def extract_thesis(order_row: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
            ord_id = str(order_row.get("order_id") or "")
            client_id = str(order_row.get("client_order_id") or "")
            cycle_id = str(order_row.get("cycle_id") or "")
            sym = str(order_row.get("symbol") or "").upper()
            clean_sym = sym.split(".")[-1]

            delib = (
                deliberations_by_order_id.get(ord_id)
                or deliberations_by_client_id.get(client_id)
                or deliberations_by_cycle_sym.get((cycle_id, sym))
                or deliberations_by_cycle_sym.get((cycle_id, clean_sym))
                or deliberations_by_cycle_sym.get((cycle_id, f"US.{clean_sym}"))
            )

            source = str(order_row.get("source") or "")
            msg = str(order_row.get("message") or "")
            side = str(order_row.get("order_side") or "").upper()
            haziq = dict(delib.get("haziq", {})) if delib else {}
            if haziq:
                c_score = haziq.get("composite_score")
                if c_score is None:
                    c_score = haziq.get("s_total")
                if c_score is not None:
                    try:
                        haziq["composite_score"] = float(c_score)
                        haziq["s_total"] = float(c_score)
                    except (ValueError, TypeError):
                        pass
                if not haziq.get("rationale") and haziq.get("thesis"):
                    haziq["rationale"] = haziq["thesis"]

            if source == "AGENT_EARLY_EXIT" or "AGENT_EARLY_EXIT" in msg or "Early Threat Exit" in msg:
                summary = "Early Threat Exit by Haziq: Risk mitigated"
            elif source == "STOP_LOSS" or "Stop Loss" in msg or "SL" in msg:
                summary = "Stop Loss Hit: Position Protected"
            elif source == "TAKE_PROFIT" or "Take Profit" in msg or "TP1" in msg or "TP" in msg:
                summary = "Take Profit Partial Exit: Target Achieved"
            elif source == "MANUAL_LIQUIDATION" or "MANUAL_LIQUIDATION" in msg:
                summary = "Manual Liquidation / Portfolio Exit"
            elif side == "BUY":
                score = haziq.get("composite_score") or haziq.get("s_total")
                if haziq and score:
                    mode = haziq.get("trading_mode", "DAY")
                    summary = f"Haziq Synthesis (Score: {score:.1f}, {mode}): Approved by Danial Hard Rules"
                elif msg and msg != "OK":
                    summary = msg
                else:
                    summary = "L4 Agent Pipeline Entry Approval"
            elif side == "SELL":
                if msg and msg != "OK":
                    summary = msg
                else:
                    summary = "Position Exit"
            else:
                summary = msg if (msg and msg != "OK") else "Paper Trading Order"

            raw_et_price = order_row.get("entry_price")
            try:
                safe_et_price = float(raw_et_price) if raw_et_price is not None and not isinstance(raw_et_price, bool) else 0.0
            except (TypeError, ValueError):
                safe_et_price = 0.0
            if not math.isfinite(safe_et_price):
                safe_et_price = 0.0

            trade_rationale = synthesize_trade_rationale(
                side=side,
                price=safe_et_price,
                status=str(order_row.get("status") or ""),
                source=source,
                msg=msg,
                delib=delib,
                symbol=sym
            )

            detail = {
                "summary": summary,
                "trade_rationale": trade_rationale,
                "executive_summary": trade_rationale,
                "source": source or "AGENT_PIPELINE",
                "message": msg,
                "cycle_id": cycle_id,
                "symbol": sym,
                "stage_reached": delib.get("stage_reached") if delib else None,
                "final_decision": delib.get("final_decision") if delib else None,
                "haziq": haziq,
                "danial": delib.get("danial") if delib else {},
                "tariq": delib.get("tariq") if delib else {},
                "nawwar": delib.get("nawwar") if delib else {}
            }
            return summary, detail

        ACTIVE_LOT_STATUSES = ("FILLED", "SUBMITTED", "PENDING", "SUBMITTED_PAPER_SIM")

        def consume_fifo_queue(
            queue: List[Dict[str, Any]], needed_qty: int, mutate: bool
        ) -> Tuple[float, int, List[str], Optional[str], int, Optional[float], float, List[Dict[str, Any]], float]:
            """Consume or peek FIFO lots from queue. Returns (cost_sum, matched_qty, refs, first_time, remaining, avg_market_price, borrowed_sum, matched_allocations, matched_entry_fee_sum)."""
            matched_cost_sum = 0.0
            matched_qty_sum = 0
            matched_mkt_sum = 0.0
            matched_mkt_qty = 0
            matched_borrowed_sum = 0.0
            matched_entry_fee_sum = 0.0
            matched_refs: List[str] = []
            first_entry_time = None
            remaining = needed_qty
            matched_allocations: List[Dict[str, Any]] = []

            if mutate:
                while remaining > 0 and len(queue) > 0:
                    head = queue[0]
                    if head["qty_remaining"] <= 0:
                        queue.pop(0)
                        continue
                    if first_entry_time is None:
                        first_entry_time = head.get("created_at")
                    take_qty = min(remaining, head["qty_remaining"])
                    if take_qty <= 0:
                        queue.pop(0)
                        continue
                    matched_cost_sum += take_qty * head["price"]
                    matched_qty_sum += take_qty
                    matched_borrowed_sum += take_qty * float(head.get("borrowed_per_share") or 0.0)
                    lot_order_fee = max(0.0, float(head.get("entry_order_fee") or 0.0))
                    lot_order_qty = float(head.get("entry_order_qty") or 0.0)
                    lot_fee_rem = max(0.0, float(head.get("entry_fee_remaining") or 0.0))
                    if take_qty >= head["qty_remaining"]:
                        fee_share = round(lot_fee_rem, 2)
                    elif lot_order_qty > 0.0:
                        fee_share = round(min(lot_fee_rem, lot_order_fee * (take_qty / lot_order_qty)), 2)
                    else:
                        fee_share = 0.0
                    matched_entry_fee_sum += fee_share
                    head["entry_fee_remaining"] = round(max(0.0, lot_fee_rem - fee_share), 2)
                    lot_mkt = _resolve_market_price(head.get("market_price"))
                    if lot_mkt is not None:
                        matched_mkt_sum += take_qty * lot_mkt
                        matched_mkt_qty += take_qty
                    ref = head.get("order_id") or head.get("client_order_id") or f"ORD-{head['id']}"
                    if ref:
                        ref_str = str(ref)
                        if ref_str not in matched_refs:
                            matched_refs.append(ref_str)
                        matched_allocations.append({"order_id": ref_str, "qty": int(take_qty)})
                    head["qty_remaining"] -= take_qty
                    remaining -= take_qty
                    if head["qty_remaining"] <= 0:
                        queue.pop(0)
            else:
                for lot in queue:
                    if remaining <= 0:
                        break
                    rem = lot.get("qty_remaining", 0)
                    if rem <= 0:
                        continue
                    if first_entry_time is None:
                        first_entry_time = lot.get("created_at")
                    take_qty = min(remaining, rem)
                    matched_cost_sum += take_qty * lot["price"]
                    matched_qty_sum += take_qty
                    matched_borrowed_sum += take_qty * float(lot.get("borrowed_per_share") or 0.0)
                    lot_order_fee = max(0.0, float(lot.get("entry_order_fee") or 0.0))
                    lot_order_qty = float(lot.get("entry_order_qty") or 0.0)
                    lot_fee_rem = max(0.0, float(lot.get("entry_fee_remaining") or 0.0))
                    if take_qty >= rem:
                        fee_share = round(lot_fee_rem, 2)
                    elif lot_order_qty > 0.0:
                        fee_share = round(min(lot_fee_rem, lot_order_fee * (take_qty / lot_order_qty)), 2)
                    else:
                        fee_share = 0.0
                    matched_entry_fee_sum += fee_share
                    lot_mkt = _resolve_market_price(lot.get("market_price"))
                    if lot_mkt is not None:
                        matched_mkt_sum += take_qty * lot_mkt
                        matched_mkt_qty += take_qty
                    ref = lot.get("order_id") or lot.get("client_order_id") or f"ORD-{lot['id']}"
                    if ref:
                        ref_str = str(ref)
                        if ref_str not in matched_refs:
                            matched_refs.append(ref_str)
                        matched_allocations.append({"order_id": ref_str, "qty": int(take_qty)})
                    remaining -= take_qty

            avg_mkt_price = round(matched_mkt_sum / matched_mkt_qty, 2) if matched_mkt_qty > 0 else None
            return (
                matched_cost_sum,
                matched_qty_sum,
                matched_refs,
                first_entry_time,
                remaining,
                avg_mkt_price,
                round(matched_borrowed_sum, 2),
                matched_allocations,
                matched_entry_fee_sum,
            )

        def format_hold_duration(start_ts: Any, end_ts: Any) -> str:
            if not start_ts or not end_ts:
                return "N/A"
            try:
                t_in = datetime.fromisoformat(str(start_ts).replace("Z", "+00:00"))
                t_out = datetime.fromisoformat(str(end_ts).replace("Z", "+00:00"))
                secs = max(0, int((t_out - t_in).total_seconds()))
                days = secs // 86400
                hours = (secs % 86400) // 3600
                mins = (secs % 3600) // 60
                if days > 0:
                    return f"{days}d {hours}h"
                if hours > 0:
                    return f"{hours}h {mins}m"
                return f"{max(1, mins)}m"
            except Exception:
                return "< 1h"

        def make_lot(
            ord_id_val: int,
            ord_data: Dict[str, Any],
            lot_qty: int,
            lot_price: float,
            sym_val: str,
            summ: str,
            det: Dict[str, Any],
            consumed_exit_fee: float = 0.0,
        ) -> Dict[str, Any]:
            raw_borrowed = ord_data.get("borrowed_amount")
            try:
                borrowed_val = float(raw_borrowed) if raw_borrowed is not None and not isinstance(raw_borrowed, bool) else 0.0
            except (TypeError, ValueError):
                borrowed_val = 0.0
            if not math.isfinite(borrowed_val) or borrowed_val <= 0.0 or lot_qty <= 0:
                borrowed_per_share = 0.0
            else:
                borrowed_per_share = borrowed_val / lot_qty
            entry_order_qty = _resolve_order_qty(ord_data)
            entry_order_fee = max(0.0, _resolve_order_fee(ord_data)) if entry_order_qty > 0 else 0.0
            if entry_order_qty > 0 and lot_qty > 0:
                if consumed_exit_fee > 0.0:
                    entry_fee_remaining = round(max(0.0, entry_order_fee - consumed_exit_fee), 2)
                elif lot_qty < entry_order_qty:
                    entry_fee_remaining = round(min(entry_order_fee, entry_order_fee * (lot_qty / entry_order_qty)), 2)
                else:
                    entry_fee_remaining = entry_order_fee
            else:
                entry_fee_remaining = 0.0
            return {
                "id": ord_id_val,
                "order_id": ord_data.get("order_id"),
                "client_order_id": ord_data.get("client_order_id"),
                "created_at": ord_data.get("created_at"),
                "price": lot_price,
                "market_price": _resolve_market_price(ord_data.get("market_price")),
                "qty_remaining": lot_qty,
                "entry_order_qty": entry_order_qty,
                "entry_order_fee": entry_order_fee,
                "entry_fee_remaining": entry_fee_remaining,
                "borrowed_per_share": borrowed_per_share,
                "thesis": summ,
                "thesis_detail": det,
                "symbol": sym_val,
            }

        buy_queues: Dict[str, List[Dict[str, Any]]] = {}
        sell_queues: Dict[str, List[Dict[str, Any]]] = {}
        enriched_orders: Dict[int, Dict[str, Any]] = {}
        closed_trades: List[Dict[str, Any]] = []

        def _classify_trade_metadata(ord_row: Dict[str, Any], detail: Dict[str, Any]) -> Dict[str, str]:
            raw_mode = ord_row.get("trading_mode") or (detail.get("haziq") or {}).get("trading_mode") or "DAY"
            t_mode = str(raw_mode).strip().upper() or "DAY"
            raw_src = str(ord_row.get("source") or "AGENT_PIPELINE").strip() or "AGENT_PIPELINE"
            src_u = raw_src.upper()
            msg_u = str(ord_row.get("message") or "").upper()
            src_cat = "MANUAL" if "MANUAL" in src_u or "MOOMOO_SYNC" in src_u else "AUTOMATED"

            if "CHANDELIER" in src_u or "CHANDELIER" in msg_u or "TRAILING" in src_u or "TRAILING" in msg_u:
                exit_trig = "Chandelier Trailing Stop"
            elif "TAKE_PROFIT" in src_u or "TAKE PROFIT" in msg_u or "TP1" in msg_u or "TP2" in msg_u:
                exit_trig = "Take Profit"
            elif "STOP_LOSS" in src_u or "STOP LOSS" in msg_u:
                exit_trig = "Stop Loss"
            elif "EARLY_EXIT" in src_u or "EARLY THREAT" in msg_u or "EARLY_EXIT" in msg_u:
                exit_trig = "Early Threat Exit"
            elif "MANUAL" in src_u or "MANUAL" in msg_u:
                exit_trig = "Manual Exit"
            elif "RECONCILED" in src_u:
                exit_trig = "Broker Reconciled"
            else:
                exit_trig = "Agent Exit"

            return {
                "trading_mode": t_mode,
                "source": raw_src,
                "source_category": src_cat,
                "exit_trigger": exit_trig,
            }

        def _safe_float(val, default=None):
            if val is None or isinstance(val, bool):
                return default
            try:
                f = float(val)
            except (TypeError, ValueError):
                return default
            return f if math.isfinite(f) else default

        def _safe_int(val, default=0):
            if val is None or isinstance(val, bool):
                return default
            try:
                f = float(val)
                if not math.isfinite(f):
                    return default
                return int(f)
            except (TypeError, ValueError):
                return default

        for ord_row in all_orders:
            ord_id = ord_row["id"]
            sym = str(ord_row.get("symbol") or "").upper()
            clean_sym = sym.split(".")[-1]
            side = str(ord_row.get("order_side") or "").upper()
            status = str(ord_row.get("status") or "").upper()
            qty = _resolve_order_qty(ord_row) if status == "FILLED" else max(0, _safe_int(ord_row.get("quantity"), default=0))
            raw_limit_price = _safe_float(ord_row.get("entry_price"), default=0.0)

            summary, detail = extract_thesis(ord_row)
            trade_meta = _classify_trade_metadata(ord_row, detail)
            raw_market_price = ord_row.get("market_price")
            market_price = _safe_float(raw_market_price, default=None)
            dealt_avg_val = _safe_float(ord_row.get("dealt_avg_price"), default=0.0)
            if dealt_avg_val <= 0.0:
                dealt_avg_val = 0.0
            safe_price = raw_limit_price if raw_limit_price > 0.0 else 0.0
            eff_price = dealt_avg_val if dealt_avg_val > 0.0 else safe_price
            # Unified financial basis: FIFO lots, P/L, fees, notional, and executed_price all use eff_price (>= 0.0)
            price = eff_price
            notional_usd = round(eff_price * qty, 2) if (eff_price > 0.0 and qty > 0) else 0.0
            if dealt_avg_val > 0.0 and safe_price > 0.0:
                slippage_pct = round(((dealt_avg_val - safe_price) / safe_price) * 100.0, 2)
                if not math.isfinite(slippage_pct):
                    slippage_pct = None
            else:
                slippage_pct = None

            entry = dict(ord_row)
            entry["side"] = side
            entry["price"] = safe_price
            entry["entry_price"] = safe_price
            entry["dealt_avg_price"] = dealt_avg_val
            entry["executed_price"] = eff_price
            entry["market_price"] = market_price
            entry["notional_usd"] = notional_usd
            entry["slippage_pct"] = slippage_pct
            entry["trading_mode"] = trade_meta["trading_mode"]
            entry["source_category"] = trade_meta["source_category"]
            entry["exit_trigger"] = None
            entry["fees_usd"] = None
            entry["net_realized_pnl_usd"] = None
            entry["net_realized_pnl_pct"] = None
            entry["is_closed_roundtrip"] = False
            entry["timestamp"] = ord_row.get("created_at")
            entry["thesis"] = summary
            entry["trade_rationale"] = detail.get("trade_rationale")
            entry["executive_summary"] = detail.get("trade_rationale")
            entry["thesis_detail"] = detail

            is_filled = (status == "FILLED")

            if side == "BUY":
                sell_queue = sell_queues.get(clean_sym, [])
                matched_cost_sum, matched_qty_sum, matched_sell_refs, first_sell_time, remaining_qty, sell_market_price, _, matched_sell_allocs, matched_entry_fee_sum = (
                    consume_fifo_queue(sell_queue, qty, is_filled)
                )
                buy_flip_exit_fee = 0.0

                if matched_qty_sum > 0:
                    # BUY covers an existing SHORT position
                    avg_sell_entry = matched_cost_sum / matched_qty_sum
                    cost_price = round(avg_sell_entry, 2)
                    sell_ref = ", ".join(matched_sell_refs)
                    pnl_usd = round((avg_sell_entry - price) * matched_qty_sum, 2)
                    pnl_pct = round(((avg_sell_entry - price) / avg_sell_entry) * 100, 2) if avg_sell_entry > 0 else 0.0
                    hold_duration = format_hold_duration(first_sell_time, ord_row.get("created_at"))
                    resolved_buy_mkt = _resolve_market_price(market_price)
                    buy_market_price = round(resolved_buy_mkt, 2) if resolved_buy_mkt is not None else None

                    entry["cost_price"] = cost_price
                    entry["realized_pnl_usd"] = pnl_usd
                    entry["realized_pnl_pct"] = pnl_pct
                    entry["buy_order_ref"] = sell_ref
                    entry["hold_duration"] = hold_duration

                    # Re-synthesize trade rationale with matched short entry cost price, realized P&L, and SHORT-cover context
                    delib_context = {
                        "haziq": detail.get("haziq", {}),
                        "tariq": detail.get("tariq", {}),
                        "nawwar": detail.get("nawwar", {}),
                    }
                    updated_rationale = synthesize_trade_rationale(
                        side=side,
                        price=price,
                        status=status,
                        source=str(ord_row.get("source") or ""),
                        msg=str(ord_row.get("message") or ""),
                        delib=delib_context,
                        cost_price=cost_price,
                        pnl_usd=pnl_usd,
                        pnl_pct=pnl_pct,
                        symbol=sym,
                        is_short=True,
                    )
                    entry["trade_rationale"] = updated_rationale
                    entry["executive_summary"] = updated_rationale
                    entry["thesis_detail"]["trade_rationale"] = updated_rationale
                    entry["thesis_detail"]["executive_summary"] = updated_rationale

                    if is_filled:
                        full_exit_fee = max(0.0, _resolve_order_fee(ord_row))
                        exit_order_qty = _resolve_order_qty(ord_row)
                        if exit_order_qty > 0 and 0 < matched_qty_sum < exit_order_qty:
                            exit_leg_fee = round(min(full_exit_fee, full_exit_fee * (matched_qty_sum / exit_order_qty)), 2)
                        else:
                            exit_leg_fee = full_exit_fee
                        buy_flip_exit_fee = exit_leg_fee
                        fees_usd = round(matched_entry_fee_sum + exit_leg_fee, 2)

                        net_pnl_usd = round(pnl_usd - fees_usd, 2)
                        total_cost_val = round(matched_cost_sum, 2) if matched_cost_sum > 0 else None
                        net_pnl_pct = round((net_pnl_usd / total_cost_val) * 100, 2) if total_cost_val and total_cost_val > 0 else 0.0

                        trade_meta = _classify_trade_metadata(ord_row, entry["thesis_detail"])
                        entry["fees_usd"] = fees_usd
                        entry["net_realized_pnl_usd"] = net_pnl_usd
                        entry["net_realized_pnl_pct"] = net_pnl_pct
                        entry["exit_trigger"] = trade_meta["exit_trigger"]
                        entry["is_closed_roundtrip"] = True
                        closed_trades.append({
                            "id": f"TRD-{ord_id}",
                            "side": "SHORT",
                            "symbol": sym,
                            "trading_mode": trade_meta["trading_mode"],
                            "source": trade_meta["source"],
                            "source_category": trade_meta["source_category"],
                            "exit_trigger": trade_meta["exit_trigger"],
                            "entry_order_id": sell_ref,
                            "entry_lot_allocations": matched_sell_allocs,
                            "exit_order_id": ord_row.get("order_id") or ord_row.get("client_order_id") or f"ORD-{ord_id}",
                            "entry_date": first_sell_time or ord_row.get("created_at"),
                            "exit_date": ord_row.get("created_at"),
                            "hold_duration": hold_duration,
                            "quantity": matched_qty_sum,
                            "buy_price": price,
                            "buy_market_price": buy_market_price,
                            "sell_price": cost_price,
                            "sell_market_price": sell_market_price,
                            "total_cost": total_cost_val,
                            "total_revenue": round(price * matched_qty_sum, 2),
                            "realized_pnl_usd": pnl_usd,
                            "realized_pnl_pct": pnl_pct,
                            "fees_usd": fees_usd,
                            "net_realized_pnl_usd": net_pnl_usd,
                            "net_realized_pnl_pct": net_pnl_pct,
                            "result": "win" if pnl_usd > 0 else ("loss" if pnl_usd < 0 else "even"),
                            "net_result": "win" if net_pnl_usd > 0 else ("loss" if net_pnl_usd < 0 else "even"),
                            "thesis": summary,
                            "trade_rationale": entry["trade_rationale"],
                            "executive_summary": entry["executive_summary"],
                            "thesis_detail": dict(entry["thesis_detail"]),
                            "status": "CLOSED"
                        })
                else:
                    entry["cost_price"] = None
                    entry["realized_pnl_usd"] = None
                    entry["realized_pnl_pct"] = None
                    entry["buy_order_ref"] = None

                if remaining_qty > 0 and status in ACTIVE_LOT_STATUSES:
                    buy_queues.setdefault(clean_sym, []).append(
                        make_lot(ord_id, ord_row, remaining_qty, price, sym, summary, detail, consumed_exit_fee=buy_flip_exit_fee)
                    )
                enriched_orders[ord_id] = entry

            elif side == "SELL":
                queue = buy_queues.get(clean_sym, [])
                matched_cost_sum, matched_qty_sum, matched_buy_refs, first_buy_time, remaining_qty, buy_market_price, matched_borrowed_sum, matched_buy_allocs, matched_entry_fee_sum = (
                    consume_fifo_queue(queue, qty, is_filled)
                )
                sell_flip_exit_fee = 0.0
                if status == "FILLED" and matched_qty_sum > 0:
                    full_exit_fee = max(0.0, _resolve_order_fee(ord_row))
                    exit_order_qty = _resolve_order_qty(ord_row)
                    if exit_order_qty > 0 and 0 < matched_qty_sum < exit_order_qty:
                        sell_flip_exit_fee = round(min(full_exit_fee, full_exit_fee * (matched_qty_sum / exit_order_qty)), 2)
                    else:
                        sell_flip_exit_fee = full_exit_fee

                if matched_qty_sum > 0:
                    avg_cost = matched_cost_sum / matched_qty_sum
                    cost_price = round(avg_cost, 2)
                    buy_ref = ", ".join(matched_buy_refs)
                    pnl_usd = round((price - avg_cost) * matched_qty_sum, 2)
                    pnl_pct = round(((price - avg_cost) / avg_cost) * 100, 2) if avg_cost > 0 else 0.0
                else:
                    cost_price = None
                    buy_market_price = None
                    buy_ref = "N/A (SHORT Entry)" if (status in ACTIVE_LOT_STATUSES and qty > 0) else "N/A (Initial Position)"
                    pnl_usd = None if (status in ACTIVE_LOT_STATUSES and qty > 0) else 0.0
                    pnl_pct = None if (status in ACTIVE_LOT_STATUSES and qty > 0) else 0.0

                resolved_sell_mkt = _resolve_market_price(market_price)
                sell_market_price = round(resolved_sell_mkt, 2) if resolved_sell_mkt is not None else None

                if remaining_qty > 0 and status in ACTIVE_LOT_STATUSES:
                    sell_queues.setdefault(clean_sym, []).append(
                        make_lot(ord_id, ord_row, remaining_qty, price, sym, summary, detail, consumed_exit_fee=sell_flip_exit_fee)
                    )

                hold_duration = format_hold_duration(first_buy_time, ord_row.get("created_at"))

                entry["cost_price"] = cost_price
                entry["realized_pnl_usd"] = pnl_usd
                entry["realized_pnl_pct"] = pnl_pct
                entry["buy_order_ref"] = buy_ref
                entry["hold_duration"] = hold_duration

                # Re-synthesize trade rationale with matched cost price and realized P&L
                delib_context = {
                    "haziq": detail.get("haziq", {}),
                    "tariq": detail.get("tariq", {}),
                    "nawwar": detail.get("nawwar", {})
                }
                updated_rationale = synthesize_trade_rationale(
                    side=side,
                    price=price,
                    status=status,
                    source=str(ord_row.get("source") or ""),
                    msg=str(ord_row.get("message") or ""),
                    delib=delib_context,
                    cost_price=cost_price,
                    pnl_usd=pnl_usd,
                    pnl_pct=pnl_pct,
                    symbol=sym
                )
                entry["trade_rationale"] = updated_rationale
                entry["executive_summary"] = updated_rationale
                entry["thesis_detail"]["trade_rationale"] = updated_rationale
                entry["thesis_detail"]["executive_summary"] = updated_rationale

                enriched_orders[ord_id] = entry

                if status == "FILLED" and matched_qty_sum > 0:
                    exit_leg_fee = sell_flip_exit_fee
                    fees_usd = round(matched_entry_fee_sum + exit_leg_fee, 2)

                    net_pnl_usd = round((pnl_usd or 0.0) - fees_usd, 2)
                    total_cost_val = round(matched_cost_sum, 2) if matched_cost_sum > 0 else None
                    net_pnl_pct = round((net_pnl_usd / total_cost_val) * 100, 2) if total_cost_val and total_cost_val > 0 else 0.0

                    trade_meta = _classify_trade_metadata(ord_row, entry["thesis_detail"])
                    entry["fees_usd"] = fees_usd
                    entry["net_realized_pnl_usd"] = net_pnl_usd
                    entry["net_realized_pnl_pct"] = net_pnl_pct
                    entry["exit_trigger"] = trade_meta["exit_trigger"]
                    entry["is_closed_roundtrip"] = True
                    closed_trades.append({
                        "id": f"TRD-{ord_id}",
                        "side": "LONG",
                        "symbol": sym,
                        "trading_mode": trade_meta["trading_mode"],
                        "source": trade_meta["source"],
                        "source_category": trade_meta["source_category"],
                        "exit_trigger": trade_meta["exit_trigger"],
                        "entry_order_id": buy_ref,
                        "entry_lot_allocations": matched_buy_allocs,
                        "exit_order_id": ord_row.get("order_id") or ord_row.get("client_order_id") or f"ORD-{ord_id}",
                        "entry_date": first_buy_time or ord_row.get("created_at"),
                        "exit_date": ord_row.get("created_at"),
                        "hold_duration": hold_duration,
                        "quantity": matched_qty_sum,
                        "buy_price": cost_price,
                        "buy_market_price": buy_market_price,
                        "sell_price": price,
                        "sell_market_price": sell_market_price,
                        "total_cost": total_cost_val,
                        "borrowed_amount": round(matched_borrowed_sum, 2) if matched_borrowed_sum > 0 else 0.0,
                        "total_revenue": round(price * matched_qty_sum, 2),
                        "realized_pnl_usd": pnl_usd,
                        "realized_pnl_pct": pnl_pct,
                        "fees_usd": fees_usd,
                        "net_realized_pnl_usd": net_pnl_usd,
                        "net_realized_pnl_pct": net_pnl_pct,
                        "result": "win" if (pnl_usd or 0.0) > 0 else ("loss" if (pnl_usd or 0.0) < 0 else "even"),
                        "net_result": "win" if net_pnl_usd > 0 else ("loss" if net_pnl_usd < 0 else "even"),
                        "thesis": summary,
                        "trade_rationale": updated_rationale,
                        "executive_summary": updated_rationale,
                        "thesis_detail": dict(entry["thesis_detail"]),
                        "status": "CLOSED"
                    })

        closed_trades.reverse()  # Latest exit date first
        return enriched_orders, closed_trades

    def get_paper_orders(
        self,
        limit: int = 50,
        symbol: Optional[str] = None,
        page: int = 1,
        status: Optional[str] = None,
        side: Optional[str] = None,
        filter: Optional[str] = None,
        search: Optional[str] = None,
        qty_filter: Optional[str] = None,
        pnl_filter: Optional[str] = None,
        source: Optional[str] = None,
        trading_mode: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_dir: Optional[str] = None,
        return_meta: bool = False
    ) -> Any:
        try:
            now_ts = datetime.now(timezone.utc).timestamp()
            last_sync = getattr(self, "_last_broker_orders_sync_ts", 0.0)
            if now_ts - last_sync > 15.0:
                self._last_broker_orders_sync_ts = now_ts
                self.sync_broker_orders()
        except Exception as sync_err:
            logger.warning("Broker order/position sync error in get_paper_orders: %s", sync_err)

        with self._get_connection() as conn:
            enriched_orders, _ = self._match_trades_and_enrich_orders(conn)

        # Helper for finite numeric coercion (rejects bool/NaN/inf)
        def _safe_num(val, default=None):
            if val is None or isinstance(val, bool):
                return default
            try:
                f = float(val)
            except (TypeError, ValueError):
                return default
            return f if math.isfinite(f) else default

        # Helper to parse YYYY-MM-DD date bounds strictly (no trailing garbage; full ISO converted to UTC)
        def _parse_date_bound(raw: Optional[str]):
            if not raw or not str(raw).strip():
                return None, False
            s = str(raw).strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
                try:
                    return datetime.fromisoformat(s).date(), True
                except (ValueError, TypeError):
                    return None, False
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=NY_TZ)
                return dt.astimezone(timezone.utc).date(), True
            except (ValueError, TypeError):
                return None, False

        has_date_from_arg = bool(date_from and str(date_from).strip())
        has_date_to_arg = bool(date_to and str(date_to).strip())
        parsed_from, valid_from = _parse_date_bound(date_from)
        parsed_to, valid_to = _parse_date_bound(date_to)
        invalid_date_filter = (has_date_from_arg and not valid_from) or (has_date_to_arg and not valid_to)

        def _safe_int_val(val, default=0):
            if val is None or isinstance(val, bool):
                return default
            try:
                f = float(val)
                if not math.isfinite(f):
                    return default
                return int(f)
            except (TypeError, ValueError):
                return default

        # Default sort by id DESC (most recent first)
        all_ordered = sorted(enriched_orders.values(), key=lambda o: _safe_int_val(o.get("id"), 0), reverse=True)

        filtered = []
        for o in all_ordered:
            sym = str(o.get("symbol") or "").upper()
            bare_sym = sym.split(".")[-1]
            prefixed_sym = f"US.{bare_sym}"

            # 1. Search filter (symbol, order id, client order id, buy ref, thesis/message/rationale)
            if search and search.strip():
                q = search.strip().upper()
                ord_id_str = str(o.get("order_id") or "").upper()
                client_id_str = str(o.get("client_order_id") or "").upper()
                buy_ref_str = str(o.get("buy_order_ref") or "").upper()
                thesis_str = str(o.get("thesis") or "").upper()
                msg_str = str(o.get("message") or "").upper()
                rationale_str = str(o.get("trade_rationale") or "").upper()
                if (q not in sym and q not in bare_sym and q not in ord_id_str
                        and q not in client_id_str and q not in buy_ref_str
                        and q not in thesis_str and q not in msg_str
                        and q not in rationale_str):
                    continue

            # 2. Symbol filter
            if symbol and symbol.strip():
                clean_target = symbol.strip().upper()
                target_bare = clean_target.split(".")[-1]
                target_prefixed = f"US.{target_bare}"
                if sym not in (clean_target, target_bare, target_prefixed) and bare_sym not in (clean_target, target_bare, target_prefixed):
                    continue

            # 3. Status filter (matches order status e.g. FILLED, CANCELLED, SUBMITTED, REJECTED)
            if status and status.strip() and status.strip().upper() != "ALL":
                st_upper = status.strip().upper()
                o_status = str(o.get("status") or "SUBMITTED").upper()
                if st_upper == "SUBMITTED":
                    if o_status not in ("SUBMITTED", "SUBMITTED_PAPER_SIM"):
                        continue
                elif st_upper in ("REJECTED", "FAILED"):
                    if o_status not in ("REJECTED", "FAILED") and "REJECT" not in o_status:
                        continue
                elif st_upper != o_status:
                    continue

            # 4. Side filter (BUY, SELL)
            if side and side.strip() and side.strip().upper() != "ALL":
                if str(o.get("order_side") or o.get("side") or "").upper() != side.strip().upper():
                    continue

            # 5. Preset filter ('all', 'active', 'open', 'closed')
            if filter and filter.strip():
                f_lower = filter.strip().lower()
                o_status = str(o.get("status") or "").upper()
                if f_lower in ("active", "open"):
                    if o_status not in ("SUBMITTED", "PENDING", "SUBMITTED_PAPER_SIM"):
                        continue
                elif f_lower == "closed":
                    if not (o_status == "FILLED" and bool(o.get("is_closed_roundtrip")) and o.get("realized_pnl_usd") is not None):
                        continue

            # 6. Quantity filter ('1-10', '11-50', '51-200', '200+')
            if qty_filter and qty_filter.strip() and qty_filter.strip().lower() != "all":
                qf = qty_filter.strip().lower()
                ord_qty = _safe_int_val(o.get("quantity"), 0)
                if qf == "1-10" and not (1 <= ord_qty <= 10):
                    continue
                elif qf == "11-50" and not (11 <= ord_qty <= 50):
                    continue
                elif qf == "51-200" and not (51 <= ord_qty <= 200):
                    continue
                elif qf == "200+" and not (ord_qty > 200):
                    continue

            # 7. P/L filter ('profit'/'win', 'loss', 'breakeven')
            # Gate on is_closed_roundtrip so unmatched cancelled/failed SELL ($0.00 legacy fallback) never leaks into breakeven
            if pnl_filter and pnl_filter.strip() and pnl_filter.strip().lower() != "all":
                pf = pnl_filter.strip().lower()
                is_rt = bool(o.get("is_closed_roundtrip"))
                pnl_raw = o.get("net_realized_pnl_usd") if o.get("net_realized_pnl_usd") is not None else o.get("realized_pnl_usd")
                pnl_val = _safe_num(pnl_raw, default=None) if is_rt else None
                has_pnl = pnl_val is not None
                if pf in ("profit", "win"):
                    if not (has_pnl and pnl_val > 0):
                        continue
                elif pf == "loss":
                    if not (has_pnl and pnl_val < 0):
                        continue
                elif pf == "breakeven":
                    if not (has_pnl and pnl_val == 0):
                        continue

            # 8. Source filter (exact source, AUTOMATED, or MANUAL)
            if source and source.strip() and source.strip().upper() != "ALL":
                src_filter = source.strip().upper()
                ord_src = str(o.get("source") or "AGENT_PIPELINE").upper()
                ord_cat = str(o.get("source_category") or "AUTOMATED").upper()
                if src_filter in ("AUTOMATED", "MANUAL"):
                    if ord_cat != src_filter:
                        continue
                elif src_filter == "EXIT_SENTINEL":
                    if not (ord_src.startswith("EXIT_") or ord_src in ("STOP_LOSS", "TAKE_PROFIT", "CHANDELIER_TRAILING", "AGENT_EARLY_EXIT")):
                        continue
                elif ord_src != src_filter:
                    continue

            # 9. Trading mode filter ('DAY', 'SWING')
            if trading_mode and trading_mode.strip() and trading_mode.strip().upper() != "ALL":
                if str(o.get("trading_mode") or "DAY").upper() != trading_mode.strip().upper():
                    continue

            # 10. Date range filter (YYYY-MM-DD against order created_at normalized to UTC; naive treated as NY_TZ to match UI)
            if invalid_date_filter:
                continue
            if parsed_from is not None or parsed_to is not None:
                raw_ts = str(o.get("created_at") or "").strip()
                ord_date = None
                if raw_ts:
                    try:
                        parsed_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                        if parsed_dt.tzinfo is None:
                            parsed_dt = parsed_dt.replace(tzinfo=NY_TZ)
                        ord_date = parsed_dt.astimezone(timezone.utc).date()
                    except (ValueError, TypeError):
                        ord_date, _ = _parse_date_bound(raw_ts)
                if ord_date is None:
                    continue
                if parsed_from is not None and ord_date < parsed_from:
                    continue
                if parsed_to is not None and ord_date > parsed_to:
                    continue

            filtered.append(o)

        # Summary over full filtered set (before pagination)
        active_count = 0
        filled_count = 0
        win_count = 0
        loss_count = 0
        even_count = 0
        gross_pnl_sum = 0.0
        total_fees_sum = 0.0
        net_pnl_sum = 0.0

        for o in filtered:
            o_status = str(o.get("status") or "").upper()
            if o_status in ("SUBMITTED", "PENDING", "SUBMITTED_PAPER_SIM"):
                active_count += 1
            if o_status == "FILLED":
                filled_count += 1
            if o.get("is_closed_roundtrip") and _safe_num(o.get("realized_pnl_usd"), default=None) is not None:
                g_val = _safe_num(o.get("realized_pnl_usd"), default=0.0)
                f_val = _safe_num(o.get("fees_usd"), default=0.0)
                n_raw = _safe_num(o.get("net_realized_pnl_usd"), default=None)
                n_val = n_raw if n_raw is not None else round(g_val - f_val, 2)
                gross_pnl_sum += g_val
                total_fees_sum += f_val
                net_pnl_sum += n_val
                # Classify W/L/E using net P/L to stay consistent with pnl_filter, sort_by="pnl", and summary Net P/L
                if n_val > 0:
                    win_count += 1
                elif n_val < 0:
                    loss_count += 1
                else:
                    even_count += 1

        summary_obj = {
            "total": len(filtered),
            "active_count": active_count,
            "filled_count": filled_count,
            "win_count": win_count,
            "loss_count": loss_count,
            "even_count": even_count,
            "gross_pnl_usd": round(gross_pnl_sum, 2),
            "total_fees_usd": round(total_fees_sum, 2),
            "net_pnl_usd": round(net_pnl_sum, 2),
        }

        # Allowlisted sorting
        sort_key_name = str(sort_by or "created_at").strip().lower()
        sort_direction = str(sort_dir or "desc").strip().lower()
        if sort_key_name not in ("created_at", "symbol", "pnl", "quantity", "status", "price"):
            sort_key_name = "created_at"
            sort_direction = "desc"
        reverse = (sort_direction != "asc")

        if sort_key_name == "symbol":
            filtered.sort(key=lambda o: str(o.get("symbol") or "").upper(), reverse=reverse)
        elif sort_key_name == "quantity":
            filtered.sort(key=lambda o: _safe_int_val(o.get("quantity"), 0), reverse=reverse)
        elif sort_key_name == "status":
            filtered.sort(key=lambda o: str(o.get("status") or "").upper(), reverse=reverse)
        elif sort_key_name == "price":
            def _price_sort_key(o):
                ep = _safe_num(o.get("executed_price"), default=None)
                if ep is not None:
                    return ep
                return _safe_num(o.get("entry_price"), default=0.0)
            filtered.sort(key=_price_sort_key, reverse=reverse)
        elif sort_key_name == "pnl":
            def _pnl_sort_key(o):
                if not bool(o.get("is_closed_roundtrip")):
                    return (1, 0.0)
                raw_v = o.get("net_realized_pnl_usd") if o.get("net_realized_pnl_usd") is not None else o.get("realized_pnl_usd")
                val = _safe_num(raw_v, default=None)
                if val is None:
                    return (1, 0.0)
                return (0, val if not reverse else -val)
            # Keep non-roundtrip / None P/L rows always at the bottom regardless of asc/desc
            filtered.sort(key=_pnl_sort_key)
        else:
            filtered.sort(key=lambda o: (str(o.get("created_at") or ""), _safe_int_val(o.get("id"), 0)), reverse=reverse)

        total = len(filtered)
        safe_limit = min(500, max(0, _safe_int_val(limit, 50)))
        safe_page = max(1, _safe_int_val(page, 1))

        if safe_limit > 0:
            total_pages = max(1, math.ceil(total / safe_limit))
            offset = (safe_page - 1) * safe_limit
            page_rows = filtered[offset:offset + safe_limit]
        else:
            total_pages = 1
            page_rows = []

        if return_meta:
            return {
                "orders": page_rows,
                "total": total,
                "page": safe_page,
                "limit": safe_limit,
                "total_pages": total_pages,
                "summary": summary_obj,
            }
        return page_rows

    def get_closed_trades(
        self,
        page: int = 1,
        limit: int = 10,
        symbol: Optional[str] = None,
        result: Optional[str] = None
    ) -> Dict[str, Any]:
        with self._get_connection() as conn:
            _, closed_trades = self._match_trades_and_enrich_orders(conn)

        filtered = []
        for t in closed_trades:
            sym = str(t.get("symbol") or "").upper()
            bare_sym = sym.split(".")[-1]
            prefixed_sym = f"US.{bare_sym}"

            # Symbol filter
            if symbol and symbol.strip():
                clean_target = symbol.strip().upper()
                target_bare = clean_target.split(".")[-1]
                target_prefixed = f"US.{target_bare}"
                if sym not in (clean_target, target_bare, target_prefixed) and bare_sym not in (clean_target, target_bare, target_prefixed):
                    continue

            # Result filter ('win', 'loss', 'even')
            if result and result.strip():
                r_target = result.strip().lower()
                if str(t.get("result") or "").lower() != r_target:
                    continue

            filtered.append(t)

        total = len(filtered)
        safe_limit = max(1, int(limit))
        safe_page = max(1, int(page))
        total_pages = max(1, math.ceil(total / safe_limit))
        offset = (safe_page - 1) * safe_limit
        page_trades = filtered[offset:offset + safe_limit]

        total_gross = round(sum(float(t.get("realized_pnl_usd") or 0.0) for t in closed_trades), 2)
        total_fees = round(sum(float(t.get("fees_usd") or 0.0) for t in closed_trades), 2)
        total_net = round(total_gross - total_fees, 2)
        total_cost_basis = round(sum(float(t.get("total_cost") or 0.0) for t in closed_trades), 2)
        total_gross_pct = round((total_gross / total_cost_basis) * 100, 2) if total_cost_basis > 0 else 0.0
        total_net_pct = round((total_net / total_cost_basis) * 100, 2) if total_cost_basis > 0 else 0.0

        # Today's realized P&L aligned to US/Eastern trading day
        today_ny_date = datetime.now(NY_TZ).date()
        today_trades = []
        for t in closed_trades:
            raw_exit = t.get("exit_date")
            if not raw_exit:
                continue
            try:
                exit_dt = datetime.fromisoformat(str(raw_exit).replace("Z", "+00:00"))
            except (ValueError, TypeError):
                continue
            if exit_dt.tzinfo is None:
                exit_dt = exit_dt.replace(tzinfo=timezone.utc)
            if exit_dt.astimezone(NY_TZ).date() == today_ny_date:
                today_trades.append(t)

        today_gross = round(sum(float(t.get("realized_pnl_usd") or 0.0) for t in today_trades), 2)
        today_fees = round(sum(float(t.get("fees_usd") or 0.0) for t in today_trades), 2)
        today_net = round(today_gross - today_fees, 2)

        return {
            "trades": page_trades,
            "total": total,
            "page": safe_page,
            "limit": safe_limit,
            "total_pages": total_pages,
            "summary": {
                "total_gross_realized_pnl": total_gross,
                "total_fees": total_fees,
                "total_net_realized_pnl": total_net,
                "total_cost_basis": total_cost_basis,
                "total_gross_realized_pnl_pct": total_gross_pct,
                "total_net_realized_pnl_pct": total_net_pct,
                "trade_count": len(closed_trades),
                "today_gross_realized_pnl": today_gross,
                "today_fees": today_fees,
                "today_net_realized_pnl": today_net,
                "today_trade_count": len(today_trades),
            },
        }

    def cancel_paper_order(self, order_id_or_client_id: str, cancel_reason: Optional[str] = None) -> Dict[str, Any]:
        """
        Cancels an active paper trading order (SUBMITTED/PENDING) and updates status in SQLite DB.
        """
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT id, order_id, client_order_id, symbol, status, quantity, dealt_qty FROM paper_orders WHERE order_id = ? OR client_order_id = ?",
                (order_id_or_client_id, order_id_or_client_id)
            ).fetchone()

            if not row:
                return {
                    "success": False,
                    "message": f"Order {order_id_or_client_id} not found."
                }

            current_status = row["status"]
            if current_status == "FILLED":
                order_qty = int(row["quantity"] or 0)
                filled_qty = max(int(row["dealt_qty"] or 0), order_qty)
                return {
                    "success": False,
                    "already_filled": True,
                    "order_id": row["order_id"],
                    "client_order_id": row["client_order_id"],
                    "symbol": row["symbol"],
                    "quantity": order_qty,
                    "dealt_qty": filled_qty,
                    "status": "FILLED",
                    "message": f"Order cannot be cancelled because it is already {current_status}.",
                }
            if current_status in ("CANCELLED", "REJECTED"):
                return {
                    "success": False,
                    "message": f"Order cannot be cancelled because it is already {current_status}."
                }

            order_id = row["order_id"]
            client = get_moomoo_client()
            broker_msg = ""
            broker_failed = False
            if client and hasattr(client, "cancel_order") and client.is_connected():
                try:
                    broker_res = client.cancel_order(order_id)
                    if isinstance(broker_res, dict):
                        broker_msg = broker_res.get("message") or broker_res.get("error") or ""
                        if broker_res.get("success") is False:
                            broker_failed = True
                    else:
                        broker_msg = str(broker_res or "")
                except Exception as e:
                    logger.warning("Broker cancel error for %s: %s", order_id, e)
                    broker_msg = str(e)
                    broker_failed = True

            if "FILLED_ALL" in str(broker_msg).upper():
                order_qty = int(row["quantity"] or 0)
                filled_qty = max(int(row["dealt_qty"] or 0), order_qty)
                conn.execute(
                    "UPDATE paper_orders SET status = 'FILLED', dealt_qty = MAX(COALESCE(dealt_qty, 0), COALESCE(quantity, 0)) WHERE id = ?",
                    (row["id"],)
                )
                conn.commit()
                return {
                    "success": False,
                    "already_filled": True,
                    "order_id": order_id,
                    "client_order_id": row["client_order_id"],
                    "symbol": row["symbol"],
                    "quantity": order_qty,
                    "dealt_qty": filled_qty,
                    "status": "FILLED",
                    "message": f"Order {order_id} ({row['symbol']}) is already filled on broker ({broker_msg}).",
                }

            if broker_failed:
                return {
                    "success": False,
                    "order_id": order_id,
                    "client_order_id": row["client_order_id"],
                    "symbol": row["symbol"],
                    "status": current_status,
                    "message": f"Failed to cancel order {order_id} ({row['symbol']}) on broker ({broker_msg or 'unknown error'}).",
                }

            base_reason = cancel_reason.strip() if (cancel_reason and cancel_reason.strip()) else "Cancelled by user via dashboard"
            cancel_msg = f"{base_reason} ({broker_msg})" if broker_msg else base_reason
            conn.execute(
                "UPDATE paper_orders SET status = 'CANCELLED', message = ? WHERE id = ?",
                (cancel_msg, row["id"])
            )
            conn.commit()

            return {
                "success": True,
                "order_id": order_id,
                "client_order_id": row["client_order_id"],
                "symbol": row["symbol"],
                "status": "CANCELLED",
                "message": f"Order {order_id} ({row['symbol']}) successfully cancelled."
            }

    def generate_session_retrospective(
        self,
        trade_date: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Generates and upserts a post-session retrospective into session_retrospectives."""
        ts_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        target_date = (
            validate_trade_date(trade_date)
            if trade_date is not None
            else ts_utc.astimezone(NY_TZ).date().isoformat()
        )
        with self._get_connection() as conn:
            orders = [dict(r) for r in conn.execute("SELECT * FROM paper_orders ORDER BY created_at ASC").fetchall()]
            cycles = [dict(r) for r in conn.execute("SELECT * FROM simulation_cycles ORDER BY created_at ASC").fetchall()]
            _, closed_trades = self._match_trades_and_enrich_orders(conn)

            default_bp = self.get_max_buying_power_limit()
            record = build_session_retrospective(
                trade_date=target_date,
                orders=orders,
                closed_trades=closed_trades,
                cycles=cycles,
                default_max_buying_power=default_bp,
                now_utc=ts_utc,
            )

            conn.execute("""
                INSERT INTO session_retrospectives (
                    trade_date, max_buying_power, orders_count,
                    gross_pnl, est_fees, net_pnl, fee_drag_pct,
                    summary_json, summary_md, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_date) DO UPDATE SET
                    max_buying_power = excluded.max_buying_power,
                    orders_count = excluded.orders_count,
                    gross_pnl = excluded.gross_pnl,
                    est_fees = excluded.est_fees,
                    net_pnl = excluded.net_pnl,
                    fee_drag_pct = excluded.fee_drag_pct,
                    summary_json = excluded.summary_json,
                    summary_md = excluded.summary_md,
                    created_at = excluded.created_at
            """, (
                record["trade_date"],
                record["max_buying_power"],
                record["orders_count"],
                record["gross_pnl"],
                record["est_fees"],
                record["net_pnl"],
                record["fee_drag_pct"],
                record["summary_json"],
                record["summary_md"],
                record["created_at"],
            ))
            conn.commit()
        return record

    def list_session_retrospectives(self, limit: int = 30) -> List[Dict[str, Any]]:
        """Lists stored session retrospectives newest first with lightweight summary metrics."""
        safe_limit = max(1, min(365, int(limit)))
        with self._get_connection() as conn:
            rows = conn.execute(
                """SELECT trade_date, max_buying_power, orders_count,
                          gross_pnl, est_fees, net_pnl, fee_drag_pct,
                          summary_json, created_at
                   FROM session_retrospectives
                   ORDER BY trade_date DESC
                   LIMIT ?""",
                (safe_limit,),
            ).fetchall()

        results: List[Dict[str, Any]] = []
        for r in rows:
            anomalies_count = 0
            closed_trades_count = 0
            cycles_failed = 0
            total_cost_basis = 0.0
            try:
                parsed = json.loads(r["summary_json"] or "{}")
                anomalies_count = int(parsed.get("anomalies_count", len(parsed.get("anomalies") or [])))
                closed_trades_count = int(parsed.get("closed_trades_count", 0))
                cycles_failed = int(parsed.get("cycles_dispatch_failed", 0))
                total_cost_basis = float(parsed.get("total_cost_basis", 0.0))
            except Exception as exc:
                logger.warning("Failed parsing retrospective summary_json for %s: %s", r["trade_date"], exc)

            results.append({
                "trade_date": r["trade_date"],
                "max_buying_power": float(r["max_buying_power"]),
                "orders_count": int(r["orders_count"]),
                "gross_pnl": float(r["gross_pnl"]),
                "est_fees": float(r["est_fees"]),
                "net_pnl": float(r["net_pnl"]),
                "fee_drag_pct": float(r["fee_drag_pct"]),
                "total_cost_basis": round(total_cost_basis, 2),
                "closed_trades_count": closed_trades_count,
                "cycles_dispatch_failed": cycles_failed,
                "anomalies_count": anomalies_count,
                "created_at": r["created_at"],
            })
        return results

    def get_session_retrospective(self, trade_date: str) -> Optional[Dict[str, Any]]:
        """Fetches a full retrospective record including parsed summary_json and summary_md."""
        clean_date = validate_trade_date(trade_date)
        with self._get_connection() as conn:
            row = conn.execute(
                """SELECT trade_date, max_buying_power, orders_count,
                          gross_pnl, est_fees, net_pnl, fee_drag_pct,
                          summary_json, summary_md, created_at
                   FROM session_retrospectives
                   WHERE trade_date = ?""",
                (clean_date,),
            ).fetchone()
        if not row:
            return None
        try:
            summary = json.loads(row["summary_json"] or "{}")
        except Exception as exc:
            logger.warning("Failed parsing retrospective summary_json for %s: %s", clean_date, exc)
            summary = {}
        return {
            "trade_date": row["trade_date"],
            "max_buying_power": float(row["max_buying_power"]),
            "orders_count": int(row["orders_count"]),
            "gross_pnl": float(row["gross_pnl"]),
            "est_fees": float(row["est_fees"]),
            "net_pnl": float(row["net_pnl"]),
            "fee_drag_pct": float(row["fee_drag_pct"]),
            "summary": summary,
            "summary_md": row["summary_md"],
            "created_at": row["created_at"],
        }

    def close(self) -> None:
        """Closes any underlying OpenD context cleanly."""
        if self.moomoo_client is not None and hasattr(self.moomoo_client, "close"):
            try:
                self.moomoo_client.close()
            except Exception as exc:
                logger.warning("Error closing moomoo_client: %s", exc)


# Module-level singleton
_agent_pipeline_instance: Optional[AgentPipeline] = None


def get_agent_pipeline() -> AgentPipeline:
    global _agent_pipeline_instance
    if _agent_pipeline_instance is None:
        _agent_pipeline_instance = AgentPipeline()
    return _agent_pipeline_instance
