"""Shared pure trading decision engine used by BOTH Live and Backtest.

Strictly stateless and side-effect free:
- Zero OpenD, SQLite, HTTP, or wall-clock (`datetime.now()`) imports.
- Dependency direction is strictly acyclic:
    config.py <- fee_model.py <- trading_engine.py <- {agent_pipeline.py, backtest_simulator.py}
"""

from __future__ import annotations

import math
from datetime import date, time, timedelta
from typing import Any, Dict, Optional, Tuple

from .config import BridgeConfig, resolve_position_limits
from .fee_model import MoomooFeeModel

TP1_MAX_FEE_DRAG_RATIO: float = 0.30
HALF_DAY_CLOSE: time = time(13, 0, 0)
HALF_DAY_EOD_CUTOFF: time = time(12, 50, 0)
HALF_DAY_DAY_BUY_CUTOFF: time = time(11, 50, 0)
FULL_DAY_CLOSE: time = time(16, 0, 0)


# ---------------------------------------------------------------------------
# 1. NYSE Calendar & Session Windows (shared by Live & Backtest)
# ---------------------------------------------------------------------------

def _observed_date(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _good_friday(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1) - timedelta(days=2)


def is_nyse_holiday(d: date) -> bool:
    """Return True if date d is an observed NYSE market holiday."""
    y = d.year
    holidays = {
        _observed_date(date(y, 1, 1)),
        _nth_weekday(y, 1, 0, 3),
        _nth_weekday(y, 2, 0, 3),
        _good_friday(y),
        _last_weekday(y, 5, 0),
        _observed_date(date(y, 7, 4)),
        _nth_weekday(y, 9, 0, 1),
        _nth_weekday(y, 11, 3, 4),
        _observed_date(date(y, 12, 25)),
    }
    if y >= 2021:
        holidays.add(_observed_date(date(y, 6, 19)))
    if _observed_date(date(y + 1, 1, 1)) == d:
        holidays.add(d)
    return d in holidays


def is_nyse_early_close(d: date) -> bool:
    """Return True for NYSE 13:00 ET early-close sessions (Christmas Eve, Black Friday, July 3)."""
    if d.weekday() >= 5 or is_nyse_holiday(d):
        return False
    thanksgiving = _nth_weekday(d.year, 11, 3, 4)
    if d == thanksgiving + timedelta(days=1):
        return True
    if d.month == 12 and d.day == 24:
        return True
    if d.month == 7 and d.day == 3 and not is_nyse_holiday(d):
        return True
    return False


def resolve_session_window(
    d: date,
    trading_mode: str,
    base_start: time,
    base_cutoff: time,
    eod_cutoff: time,
) -> Tuple[time, time, time]:
    """Return (win_start, win_cutoff, eod_cutoff) honoring NYSE early-close half-days."""
    mode = str(trading_mode or "DAY").strip().upper()
    if is_nyse_early_close(d):
        if mode == "DAY":
            return (
                base_start,
                min(base_cutoff, HALF_DAY_DAY_BUY_CUTOFF),
                HALF_DAY_EOD_CUTOFF,
            )
        return (base_start, min(base_cutoff, HALF_DAY_CLOSE), HALF_DAY_CLOSE)
    return (base_start, base_cutoff, eod_cutoff)


# ---------------------------------------------------------------------------
# 2. Composite Scoring & Mode Gates (shared by Live & Backtest)
# ---------------------------------------------------------------------------

def calculate_composite_score(
    tech_score: float,
    sent_norm: float,
    trading_mode: str = "DAY",
) -> float:
    """
    Haziq's mode-aware weighted composite score:
    - DAY:   S_total = (0.80 * S_tech) + (0.20 * S_sent_norm)
    - SWING: S_total = (0.65 * S_tech) + (0.35 * S_sent_norm)
    """
    if isinstance(tech_score, bool) or isinstance(sent_norm, bool):
        raise ValueError("Composite score inputs must be numeric, not bool.")
    t_val = float(tech_score)
    s_val = float(sent_norm)
    if not (math.isfinite(t_val) and math.isfinite(s_val)):
        raise ValueError("Composite score inputs must be finite numbers.")
    rules = BridgeConfig.get_mode_scoring_rules(trading_mode)
    w_tech = float(rules["w_tech"])
    w_sent = float(rules["w_sent"])
    return round((w_tech * t_val) + (w_sent * s_val), 2)


def evaluate_composite_gate(
    s_tech: float,
    s_sent_norm: float,
    trading_mode: str = "DAY",
) -> Dict[str, Any]:
    """Evaluate mode-aware composite score and BridgeConfig threshold gates."""
    mode = str(trading_mode or "DAY").strip().upper()
    s_total = calculate_composite_score(s_tech, s_sent_norm, trading_mode=mode)
    rules = BridgeConfig.get_mode_scoring_rules(mode)
    min_total = float(rules.get("min_s_total", 65.0))
    min_tech = float(rules.get("min_s_tech", 60.0))
    min_sent = float(rules.get("min_s_sent_norm", 80.0 if mode == "SWING" else 50.0))
    passed = s_total >= min_total and float(s_tech) >= min_tech and float(s_sent_norm) >= min_sent
    return {
        "passed": passed,
        "s_total": s_total,
        "s_tech": round(float(s_tech), 2),
        "s_sent_norm": round(float(s_sent_norm), 2),
        "min_s_total": min_total,
        "min_s_tech": min_tech,
        "min_s_sent_norm": min_sent,
        "trading_mode": mode,
    }


# ---------------------------------------------------------------------------
# 3. Position Sizing & Risk Caps (Rule 1 + COMBINED_RISK_CAP + Rule 5)
# ---------------------------------------------------------------------------

def compute_position_sizing(
    entry_price: float,
    sl_price: float,
    effective_equity: float,
    cash_available: float,
    *,
    risk_pct: Optional[float] = None,
    existing_sym_notional: float = 0.0,
    existing_sym_risk: float = 0.0,
    adv_20: Optional[float] = None,
    max_adv_pct: float = 0.01,
) -> Dict[str, Any]:
    """Compute strict Rule 1 + COMBINED_RISK_CAP + resolve_position_limits + Rule 5 qty."""
    if (
        not math.isfinite(float(entry_price))
        or not math.isfinite(float(sl_price))
        or not math.isfinite(float(effective_equity))
        or not math.isfinite(float(cash_available))
        or not math.isfinite(float(existing_sym_notional))
        or not math.isfinite(float(existing_sym_risk))
        or not math.isfinite(float(max_adv_pct))
        or (risk_pct is not None and not math.isfinite(float(risk_pct)))
        or (adv_20 is not None and not math.isfinite(float(adv_20)))
        or entry_price <= 0
        or effective_equity <= 0
        or cash_available <= 0
    ):
        return {"qty": 0, "reason": "invalid_equity_or_price"}
    risk_per_share = abs(float(entry_price) - float(sl_price))
    if risk_per_share <= 0:
        return {"qty": 0, "reason": "zero_risk_per_share"}
    eff_risk_pct = float(risk_pct) if risk_pct is not None else float(BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT)
    if eff_risk_pct <= 0:
        return {"qty": 0, "reason": "invalid_risk_pct"}

    limits = resolve_position_limits(effective_equity)
    max_sym_notional = float(effective_equity) * float(limits["max_position_equity_pct"])
    sym_cash_remaining = max(0.0, max_sym_notional - max(0.0, float(existing_sym_notional)))
    eff_cash_cap = min(float(cash_available), sym_cash_remaining)

    max_risk_usd = float(effective_equity) * eff_risk_pct
    remaining_risk_usd = max(0.0, max_risk_usd - max(0.0, float(existing_sym_risk)))
    if existing_sym_risk > 0 and remaining_risk_usd < risk_per_share:
        return {"qty": 0, "reason": "COMBINED_RISK_CAP", "remaining_risk_usd": round(remaining_risk_usd, 2)}

    qty_by_risk = int(remaining_risk_usd // risk_per_share)
    if qty_by_risk <= 0:
        return {"qty": 0, "reason": "RULE1_ZERO_QTY"}
    qty_by_cash = int(eff_cash_cap // float(entry_price))
    qty = max(0, min(qty_by_risk, qty_by_cash))

    if adv_20 is not None and float(adv_20) > 0 and qty > 0:
        adv_cap = int(float(adv_20) * float(max_adv_pct))
        qty = min(qty, adv_cap) if adv_cap > 0 else 0
        if qty <= 0:
            return {"qty": 0, "reason": "RULE5_ADV20_CAP"}

    return {
        "qty": qty,
        "reason": "ok" if qty > 0 else "RULE1_CASH",
        "limits": limits,
        "max_risk_usd": round(max_risk_usd, 2),
        "remaining_risk_usd": round(remaining_risk_usd, 2),
    }


# ---------------------------------------------------------------------------
# 4. Exit Sentinel Pure Decision Engine (TP1 Mode A/B, BE SL, Chandelier, Surge)
# ---------------------------------------------------------------------------

def evaluate_tp1_fee_eligibility(
    entry_price: float,
    target_price: float,
    total_qty: int,
    max_fee_drag_ratio: float = TP1_MAX_FEE_DRAG_RATIO,
    is_short: bool = False,
) -> Dict[str, Any]:
    """Determine Mode A (50% partial TP1) vs Mode B (full target) fee eligibility."""
    abs_qty = abs(int(total_qty))
    tp_qty = abs_qty // 2
    if abs_qty < 2 or tp_qty < 1 or not math.isfinite(float(entry_price)) or entry_price <= 0:
        return {
            "eligible": False,
            "mode": "MODE_B_FULL_TARGET",
            "tp_qty": tp_qty,
            "roundtrip_fee": 0.0,
            "nominal_gross_gain": 0.0,
            "fee_drag_ratio": float("inf"),
            "reason": "qty_lt_2",
        }
    rt_fee = MoomooFeeModel.calculate_roundtrip_fee(
        entry_price=target_price if is_short else entry_price,
        quantity=tp_qty,
        exit_price=entry_price if is_short else target_price,
    )["total_fee"]
    nominal_gross_gain = abs(target_price - entry_price) * tp_qty
    fee_drag_ratio = (rt_fee / nominal_gross_gain) if nominal_gross_gain > 0 else float("inf")
    eligible = fee_drag_ratio <= float(max_fee_drag_ratio)
    return {
        "eligible": eligible,
        "mode": "MODE_A_FEE_AWARE_TP1" if eligible else "MODE_B_FULL_TARGET",
        "tp_qty": tp_qty,
        "roundtrip_fee": rt_fee,
        "nominal_gross_gain": round(nominal_gross_gain, 4),
        "fee_drag_ratio": round(fee_drag_ratio, 4) if fee_drag_ratio != float("inf") else fee_drag_ratio,
        "reason": "eligible" if eligible else "high_fee_drag",
    }


def calculate_fee_aware_breakeven_sl(
    entry_price: float,
    quantity: int,
    is_short: bool = False,
) -> float:
    """Calculate fee-aware breakeven SL for LONG and SHORT remaining shares."""
    if quantity <= 0 or not math.isfinite(float(entry_price)) or entry_price <= 0:
        return entry_price
    if not is_short:
        return MoomooFeeModel.calculate_breakeven_sl(entry_price=entry_price, quantity=quantity)

    rt_fee = MoomooFeeModel.calculate_roundtrip_fee(
        entry_price=entry_price,
        quantity=quantity,
        exit_price=entry_price,
    )["total_fee"]
    buffer_per_share = math.ceil((rt_fee / quantity) * 100.0) / 100.0
    sl_be = round(max(0.01, entry_price - buffer_per_share), 2)
    sell_fee = MoomooFeeModel.calculate_order_fee(price=entry_price, quantity=quantity, side="SELL")["total_fee"]
    while sl_be > 0.01:
        buy_fee = MoomooFeeModel.calculate_order_fee(price=sl_be, quantity=quantity, side="BUY")["total_fee"]
        gross_pl = (entry_price - sl_be) * quantity
        if round(gross_pl - (sell_fee + buy_fee), 2) >= 0.0:
            break
        sl_be = round(max(0.01, sl_be - 0.01), 2)
    return sl_be


def calculate_runner_sell_breakeven_sl(entry_price: float, remaining_qty: int) -> float:
    """Calculate ceilinged SELL-only breakeven SL once opening BUY fee is allocated to TP1."""
    if remaining_qty <= 0 or not math.isfinite(float(entry_price)) or entry_price <= 0:
        return entry_price
    sell_fee = float(MoomooFeeModel.calculate_order_fee(price=entry_price, quantity=remaining_qty, side="SELL")["total_fee"])
    if not math.isfinite(sell_fee):
        return entry_price
    be_sl = round(entry_price + (math.ceil((sell_fee / remaining_qty) * 100.0) / 100.0), 2)
    while True:
        chk_fee = float(MoomooFeeModel.calculate_order_fee(price=be_sl, quantity=remaining_qty, side="SELL")["total_fee"])
        if not math.isfinite(chk_fee) or round(((be_sl - entry_price) * remaining_qty) - chk_fee, 2) >= 0.0:
            break
        be_sl = round(be_sl + 0.01, 2)
    return be_sl


def compute_chandelier_trailing_sl(
    entry_price: float,
    watermark: float,
    atr: float,
    *,
    is_short: bool = False,
    multiplier: float = 2.0,
) -> float:
    """Compute Chandelier trailing SL floored at entry price."""
    if not math.isfinite(float(atr)) or atr <= 0 or not math.isfinite(float(watermark)):
        return entry_price
    if is_short:
        return min(entry_price, round(watermark + (multiplier * atr), 2))
    return max(entry_price, round(watermark - (multiplier * atr), 2))


def evaluate_exit_decision(
    *,
    entry_price: float,
    current_price: float,
    bar_high: float,
    bar_low: float,
    bar_open: float,
    sl_price: float,
    tp1_price: float,
    qty: int,
    trading_mode: str,
    now_tod: time,
    eod_cutoff: time,
    tp1_hit: bool = False,
    hwm: Optional[float] = None,
    atr: float = 0.0,
    enforce_mode_exit: bool = False,
    is_short: bool = False,
    tp1_fill_price: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Pure priority-ordered Exit Sentinel decision (shared by Live & Backtest):
      0. Mandatory DAY EOD cutoff
      1. Stop-loss / Chandelier trailing stop
      2. TP1 Mode A (50% partial, fee drag <= 30%) or Mode B (full target)
      3. SWING volatility surge (> 2.5x ATR) when enforce_mode_exit=True
    """
    mode = str(trading_mode or "DAY").strip().upper()
    if mode == "DAY" and now_tod >= eod_cutoff:
        return {"action": "EXIT_FULL", "reason": "EOD_CUTOFF", "exit_price": bar_open, "qty": qty}

    eff_wm = (
        min(float(hwm if hwm is not None else entry_price), float(bar_low))
        if is_short
        else max(float(hwm if hwm is not None else entry_price), float(bar_high))
    )
    if not is_short and bar_low <= sl_price:
        return {
            "action": "EXIT_FULL",
            "reason": "TRAILING_STOP" if tp1_hit else "STOP_LOSS",
            "exit_price": min(bar_open, sl_price),
            "qty": qty,
        }
    if is_short and bar_high >= sl_price:
        return {
            "action": "EXIT_FULL",
            "reason": "TRAILING_STOP" if tp1_hit else "STOP_LOSS",
            "exit_price": max(bar_open, sl_price),
            "qty": qty,
        }

    hit_tp1 = (bar_low <= tp1_price) if is_short else (bar_high >= tp1_price)
    if not tp1_hit and hit_tp1:
        fill_est = float(tp1_fill_price) if tp1_fill_price is not None else float(tp1_price)
        tp1_eval = evaluate_tp1_fee_eligibility(entry_price, fill_est, qty, is_short=is_short)
        signed_pa_gain = ((entry_price - fill_est) if is_short else (fill_est - entry_price)) * int(tp1_eval["tp_qty"])
        if tp1_eval["eligible"] and signed_pa_gain > 0:
            tp_qty = int(tp1_eval["tp_qty"])
            rem_qty = qty - tp_qty
            be_sl = calculate_runner_sell_breakeven_sl(entry_price, rem_qty) if not is_short else calculate_fee_aware_breakeven_sl(entry_price, rem_qty, is_short=True)
            trail_sl = compute_chandelier_trailing_sl(entry_price, eff_wm, atr, is_short=is_short) if atr > 0 else be_sl
            new_sl = min(sl_price, be_sl, trail_sl) if is_short else max(sl_price, be_sl, trail_sl)
            return {
                "action": "EXIT_TP1_PARTIAL",
                "reason": "TP1_PARTIAL",
                "exit_price": tp1_price,
                "qty": tp_qty,
                "new_sl_price": new_sl,
            }
        full_fee = MoomooFeeModel.calculate_roundtrip_fee(
            entry_price=fill_est if is_short else entry_price,
            quantity=qty,
            exit_price=entry_price if is_short else fill_est,
        )["total_fee"]
        full_gross = ((entry_price - fill_est) if is_short else (fill_est - entry_price)) * qty
        if full_gross > full_fee:
            return {"action": "EXIT_FULL", "reason": "TAKE_PROFIT", "exit_price": tp1_price, "qty": qty}
        return {"action": "HOLD", "reason": "tp1_net_pnl_guard"}

    if enforce_mode_exit and mode == "SWING" and atr > 0 and abs(current_price - entry_price) > (2.5 * atr):
        return {
            "action": "EXIT_FULL",
            "reason": "EXIT_SENTINEL_SWING_VOLATILITY_SURGE",
            "exit_price": current_price,
            "qty": qty,
        }

    if tp1_hit and atr > 0:
        trail_sl = compute_chandelier_trailing_sl(entry_price, eff_wm, atr, is_short=is_short)
        new_sl = min(sl_price, trail_sl) if is_short else max(sl_price, trail_sl)
        if new_sl != sl_price:
            return {"action": "UPDATE_TRAIL_SL", "reason": "CHANDELIER_TRAIL", "new_sl_price": new_sl}

    return {"action": "HOLD", "reason": "ok"}
