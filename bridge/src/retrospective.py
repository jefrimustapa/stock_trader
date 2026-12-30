"""
Session Retrospective Builder & Anomaly Detector (Issue #124).

Pure helper functions to compute post-session Gross vs Net P&L after Moomoo fees,
fee drag %, order slippage telemetry, and anomalies for a US/Eastern trade date.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime, time, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .fee_model import MoomooFeeModel

NY_TZ = ZoneInfo("America/New_York")
MYT_TZ = ZoneInfo("Asia/Kuala_Lumpur")

ENTRY_WINDOW_START = time(9, 45, 0)
LATE_ENTRY_START = time(14, 30, 0)
ENTRY_CUTOFF_TIME = time(14, 45, 0)


def parse_iso_datetime(raw: Any) -> Optional[datetime]:
    """Parses an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    try:
        text = str(raw).strip()
        if not text:
            return None
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def validate_trade_date(trade_date: str) -> str:
    """Validates strict YYYY-MM-DD trade date string and returns normalized value."""
    text = str(trade_date or "").strip()
    if len(text) != 10:
        raise ValueError(f"Invalid trade_date '{trade_date}': expected YYYY-MM-DD")
    parsed = date.fromisoformat(text)
    return parsed.isoformat()


def to_ny_date_str(raw: Any) -> Optional[str]:
    """Converts a timestamp to its America/New_York YYYY-MM-DD date string."""
    dt = parse_iso_datetime(raw)
    if dt is None:
        return None
    return dt.astimezone(NY_TZ).date().isoformat()


def compute_entry_slippage(dealt_avg_price: Any, market_price: Any) -> Optional[float]:
    """Returns dealt_avg_price - market_price rounded to 4 decimals when both are > 0."""
    try:
        fill = float(dealt_avg_price) if dealt_avg_price is not None else 0.0
        mkt = float(market_price) if market_price is not None else 0.0
    except (ValueError, TypeError):
        return None
    if not (math.isfinite(fill) and math.isfinite(mkt)):
        return None
    if fill <= 0.0 or mkt <= 0.0:
        return None
    return round(fill - mkt, 4)


def compute_order_estimated_fee(
    price: Any,
    quantity: Any,
    side: str = "BUY",
) -> Optional[float]:
    """Computes single-leg Moomoo estimated fee in USD, or None if inputs are non-positive."""
    try:
        p = float(price) if price is not None else 0.0
        q = int(quantity) if quantity is not None else 0
    except (ValueError, TypeError):
        return None
    if not math.isfinite(p) or p <= 0.0 or q <= 0:
        return None
    res = MoomooFeeModel.calculate_order_fee(price=p, quantity=q, side=side or "BUY")
    return round(float(res.get("total_fee", 0.0)), 2)


logger = logging.getLogger(__name__)


def _safe_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool):
        return default
    try:
        num = float(val)
        return num if math.isfinite(num) else default
    except (ValueError, TypeError):
        return default


def compute_trade_holding_nights(entry_date: Any, exit_date: Any) -> int:
    """
    Counts overnight holding nights between entry_date and exit_date in America/New_York
    calendar dates. Intraday, missing, malformed, or inverted dates return 0.
    """
    entry_ny = to_ny_date_str(entry_date)
    exit_ny = to_ny_date_str(exit_date)
    if not entry_ny or not exit_ny:
        return 0
    return max(0, (date.fromisoformat(exit_ny) - date.fromisoformat(entry_ny)).days)


def compute_trade_interest_fee(trade: Dict[str, Any]) -> Dict[str, Any]:
    """
    Computes Moomoo Paper Trading Rule #16 overnight interest fees for a single closed trade.
    - SHORT: 6.0%/yr on short notional (`total_cost` when positive, else `sell_price * quantity`).
    - LONG: 4.8%/yr only when explicit `borrowed_amount > 0` is present.
    """
    if not isinstance(trade, dict):
        return {"margin_interest": 0.0, "short_interest": 0.0, "holding_nights": 0}

    holding_nights = compute_trade_holding_nights(trade.get("entry_date"), trade.get("exit_date"))
    if holding_nights <= 0:
        return {"margin_interest": 0.0, "short_interest": 0.0, "holding_nights": 0}

    side = str(trade.get("side") or "").strip().upper()
    margin_interest = 0.0
    short_interest = 0.0

    if side == "SHORT":
        total_cost = _safe_float(trade.get("total_cost"), 0.0)
        if total_cost > 0.0:
            short_notional = total_cost
        else:
            sell_p = _safe_float(trade.get("sell_price"), 0.0)
            qty_t = _safe_float(trade.get("quantity"), 0.0)
            short_notional = (sell_p * qty_t) if (sell_p > 0.0 and qty_t > 0.0) else 0.0
        short_interest = float(
            MoomooFeeModel.calculate_short_interest(short_notional, days=holding_nights)["interest_usd"]
        )
    elif side == "LONG":
        borrowed_amount = _safe_float(trade.get("borrowed_amount"), 0.0)
        if borrowed_amount > 0.0:
            margin_interest = float(
                MoomooFeeModel.calculate_margin_interest(borrowed_amount, days=holding_nights)["interest_usd"]
            )

    return {
        "margin_interest": round(margin_interest, 2),
        "short_interest": round(short_interest, 2),
        "holding_nights": holding_nights,
    }


def _build_anomalies(
    session_orders: List[Dict[str, Any]],
    session_cycles: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detects cancelled orders, cutoff breaches, late entries, and DISPATCH_FAILED cycles."""
    anomalies: List[Dict[str, Any]] = []

    for ord_row in session_orders:
        status = str(ord_row.get("status") or "").strip().upper()
        side = str(ord_row.get("order_side") or "").strip().upper()
        symbol = str(ord_row.get("symbol") or "").strip()
        order_id = str(ord_row.get("order_id") or "")
        cycle_id = str(ord_row.get("cycle_id") or "")
        created_at = ord_row.get("created_at")

        if status in ("CANCELLED", "CANCELED", "FAILED", "REJECTED"):
            anomalies.append({
                "type": "CANCELLED_ORDER",
                "severity": "warning",
                "symbol": symbol,
                "order_id": order_id,
                "cycle_id": cycle_id,
                "timestamp": created_at,
                "message": f"{side} {symbol} order {order_id} ended with status {status}.",
            })

        # Check BUY timing boundaries in America/New_York
        if side == "BUY" and status not in ("REJECTED", "FAILED"):
            dt_utc = parse_iso_datetime(created_at)
            if dt_utc is not None:
                ny_time = dt_utc.astimezone(NY_TZ).time()
                if ny_time > ENTRY_CUTOFF_TIME:
                    anomalies.append({
                        "type": "CUTOFF_BREACH",
                        "severity": "high",
                        "symbol": symbol,
                        "order_id": order_id,
                        "cycle_id": cycle_id,
                        "timestamp": created_at,
                        "message": (
                            f"BUY {symbol} submitted at {ny_time.strftime('%H:%M:%S')} NY "
                            f"(past 14:45:00 NY cutoff)."
                        ),
                    })
                elif ny_time < ENTRY_WINDOW_START:
                    anomalies.append({
                        "type": "CUTOFF_BREACH",
                        "severity": "high",
                        "symbol": symbol,
                        "order_id": order_id,
                        "cycle_id": cycle_id,
                        "timestamp": created_at,
                        "message": (
                            f"BUY {symbol} submitted at {ny_time.strftime('%H:%M:%S')} NY "
                            f"(before 09:45:00 NY entry window)."
                        ),
                    })
                elif LATE_ENTRY_START <= ny_time <= ENTRY_CUTOFF_TIME:
                    anomalies.append({
                        "type": "LATE_ENTRY",
                        "severity": "info",
                        "symbol": symbol,
                        "order_id": order_id,
                        "cycle_id": cycle_id,
                        "timestamp": created_at,
                        "message": (
                            f"BUY {symbol} submitted near cutoff at {ny_time.strftime('%H:%M:%S')} NY "
                            f"(14:30-14:45 window)."
                        ),
                    })

    failed_cycles = [
        c for c in session_cycles
        if str(c.get("status") or "").strip().upper() == "DISPATCH_FAILED"
    ]
    for cyc in failed_cycles:
        err = str(cyc.get("dispatch_error") or "Unknown dispatch failure").strip()
        anomalies.append({
            "type": "DISPATCH_FAILED",
            "severity": "high",
            "symbol": None,
            "order_id": None,
            "cycle_id": str(cyc.get("cycle_id") or ""),
            "timestamp": cyc.get("created_at"),
            "message": f"Cycle {cyc.get('cycle_id')} failed dispatch: {err[:200]}",
        })

    return anomalies


def _format_rate_pct(rate: Any, default_rate: float) -> str:
    try:
        val = float(rate)
        if not math.isfinite(val) or val <= 0.0:
            val = default_rate
    except (TypeError, ValueError):
        val = default_rate
    pct_str = f"{val * 100.0:.4f}".rstrip("0").rstrip(".")
    return f"{pct_str}.0" if "." not in pct_str else pct_str


def render_retrospective_markdown(record: Dict[str, Any], summary: Dict[str, Any]) -> str:
    """Renders a concise markdown summary of the session retrospective."""
    fee_cfg = MoomooFeeModel.get_config()
    margin_rate_label = _format_rate_pct(
        summary.get("margin_interest_rate", fee_cfg.get("margin_interest_rate", 0.048)),
        0.048,
    )
    short_rate_label = _format_rate_pct(
        summary.get("short_interest_rate", fee_cfg.get("short_interest_rate", 0.06)),
        0.06,
    )
    lines: List[str] = [
        f"# Session Retrospective — {record['trade_date']}",
        "",
        f"- **Generated At:** `{record['created_at']}`",
        f"- **Max Buying Power:** `${record['max_buying_power']:.2f}`",
        f"- **Orders Count:** `{record['orders_count']}` (Filled: `{summary.get('filled_orders_count', 0)}`, Cancelled: `{summary.get('cancelled_orders_count', 0)}`)",
        f"- **Cycles:** `{summary.get('cycles_total', 0)}` (Completed: `{summary.get('cycles_completed', 0)}`, Dispatch Failed: `{summary.get('cycles_dispatch_failed', 0)}`)",
        "",
        "## P&L Summary (Gross vs Net After Moomoo Fees)",
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        f"| Gross Realized P&L | ${record['gross_pnl']:+.2f} |",
        f"| Estimated Moomoo Fees | ${record['est_fees']:.2f} |",
        f"| Net Realized P&L | ${record['net_pnl']:+.2f} |",
        f"| Margin Financing Interest ({margin_rate_label}%/yr) | ${summary.get('margin_interest', 0.0):.2f} |",
        f"| Short Selling Interest ({short_rate_label}%/yr) | ${summary.get('short_interest', 0.0):.2f} |",
        f"| Total Interest Fees | ${summary.get('total_interest_fees', 0.0):.2f} |",
        f"| Net P&L After Interest | ${summary.get('net_pnl_after_interest', record['net_pnl']):+.2f} |",
        f"| Total Cost Basis | ${summary.get('total_cost_basis', 0.0):.2f} |",
        f"| Fee Drag % (Fees / Cost Basis) | {record['fee_drag_pct']:.2f}% |",
        "",
    ]

    per_ticker = summary.get("per_ticker") or []
    if per_ticker:
        lines.extend([
            "## Per-Ticker Breakdown",
            "",
            "| Symbol | Cost Basis | Proceeds | Gross P&L | Est. Fees | Net P&L | Fee Drag % | Avg Slippage |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for row in per_ticker:
            slip = row.get("avg_entry_slippage")
            slip_str = f"${slip:+.4f}" if slip is not None else "—"
            lines.append(
                f"| `{row['symbol']}` | ${row['cost_basis']:.2f} | ${row['proceeds']:.2f} | "
                f"${row['gross_pnl']:+.2f} | ${row['est_fees']:.2f} | ${row['net_pnl']:+.2f} | "
                f"{row['fee_drag_pct']:.2f}% | {slip_str} |"
            )
        lines.append("")

    anomalies = summary.get("anomalies") or []
    lines.extend(["## Anomalies", ""])
    if not anomalies:
        lines.append("- None detected.")
    else:
        for a in anomalies[:50]:
            lines.append(f"- **[{a['type']}]** {a['message']}")
        if len(anomalies) > 50:
            lines.append(f"- ...and {len(anomalies) - 50} more anomalies.")

    return "\n".join(lines).strip() + "\n"


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        num = float(val)
        return int(num) if math.isfinite(num) else default
    except (ValueError, TypeError, OverflowError):
        return default


def _resolve_order_qty(order: Dict[str, Any]) -> int:
    """Returns positive dealt_qty when valid, else positive quantity, else 0 (rejects bool/NaN/negative)."""
    dq = _safe_int(order.get("dealt_qty"), 0)
    if dq > 0:
        return dq
    q = _safe_int(order.get("quantity"), 0)
    return q if q > 0 else 0


def _resolve_order_fee(order: Dict[str, Any]) -> float:
    """Resolves a single order's estimated fee using the same field-resolution rules as normalization."""
    est_fee = order.get("estimated_fee")
    if est_fee is not None and not isinstance(est_fee, bool) and str(est_fee).strip() != "":
        parsed_est = _safe_float(est_fee, float("nan"))
        if math.isfinite(parsed_est) and parsed_est >= 0.0:
            return round(parsed_est, 2)
        logger.warning(
            "Invalid estimated_fee '%r' on order %s; falling back to calculated fee.",
            est_fee,
            order.get("order_id") or order.get("client_order_id") or "unknown",
        )
    elif isinstance(est_fee, bool) or (est_fee is not None and str(est_fee).strip() == ""):
        logger.warning(
            "Invalid estimated_fee '%r' on order %s; falling back to calculated fee.",
            est_fee,
            order.get("order_id") or order.get("client_order_id") or "unknown",
        )
    side = str(order.get("order_side") or "").strip().upper()
    entry_p = _safe_float(order.get("entry_price"), 0.0)
    dealt_avg = _safe_float(order.get("dealt_avg_price"), 0.0)
    ref_price = dealt_avg if dealt_avg > 0.0 else entry_p
    ref_qty = _resolve_order_qty(order)
    return round(max(0.0, compute_order_estimated_fee(ref_price, ref_qty, side=side) or 0.0), 2)


def _split_order_id_tokens(raw_ids: Any) -> List[str]:
    """Splits comma-separated order ID refs and drops empty or 'N/A (...)' sentinel tokens."""
    if not raw_ids:
        return []
    tokens: List[str] = []
    for part in str(raw_ids).split(","):
        tok = part.strip()
        if not tok or tok.upper().startswith("N/A"):
            continue
        tokens.append(tok)
    return tokens


def build_session_retrospective(
    trade_date: str,
    orders: List[Dict[str, Any]],
    closed_trades: List[Dict[str, Any]],
    cycles: List[Dict[str, Any]],
    default_max_buying_power: float = 0.0,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Computes a complete retrospective record for a single US/Eastern trade_date.
    Filters orders, closed_trades (by exit_date), and cycles to trade_date in America/New_York.
    """
    clean_date = validate_trade_date(trade_date)
    ts_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)

    session_orders = [
        o for o in (orders or [])
        if to_ny_date_str(o.get("created_at")) == clean_date
    ]
    session_trades = [
        t for t in (closed_trades or [])
        if to_ny_date_str(t.get("exit_date") or t.get("entry_date")) == clean_date
    ]
    session_cycles = [
        c for c in (cycles or [])
        if to_ny_date_str(c.get("created_at")) == clean_date
    ]

    # Determine max_buying_power snapshot for this session
    bp_snapshots = [
        _safe_float(o.get("max_buying_power_snapshot"), 0.0)
        for o in session_orders
        if o.get("max_buying_power_snapshot") is not None
    ]
    bp_snapshots = [v for v in bp_snapshots if v > 0.0]
    max_buying_power = round(bp_snapshots[-1] if bp_snapshots else max(0.0, _safe_float(default_max_buying_power, 0.0)), 2)

    # Order telemetry normalization
    normalized_orders: List[Dict[str, Any]] = []
    filled_count = 0
    cancelled_count = 0
    buy_count = 0
    sell_count = 0
    order_fee_total = 0.0

    ticker_map: Dict[str, Dict[str, Any]] = {}

    def _ensure_ticker(sym: str) -> Dict[str, Any]:
        key = str(sym or "UNKNOWN").strip().upper() or "UNKNOWN"
        if key not in ticker_map:
            ticker_map[key] = {
                "symbol": key,
                "cost_basis": 0.0,
                "proceeds": 0.0,
                "gross_pnl": 0.0,
                "est_fees": 0.0,
                "net_pnl": 0.0,
                "margin_interest": 0.0,
                "short_interest": 0.0,
                "total_interest_fees": 0.0,
                "net_pnl_after_interest": 0.0,
                "fee_drag_pct": 0.0,
                "orders_count": 0,
                "trades_count": 0,
                "slippages": [],
            }
        return ticker_map[key]

    for o in session_orders:
        status = str(o.get("status") or "").strip().upper()
        side = str(o.get("order_side") or "").strip().upper()
        qty = _safe_int(o.get("quantity"), 0)
        dealt_qty = _safe_int(o.get("dealt_qty"), 0)
        entry_p = _safe_float(o.get("entry_price"), 0.0)
        dealt_avg = _safe_float(o.get("dealt_avg_price"), 0.0)
        mkt_p = _safe_float(o.get("market_price"), 0.0) if o.get("market_price") is not None else None
        ref_price = dealt_avg if dealt_avg > 0.0 else entry_p
        ref_qty = _resolve_order_qty(o)

        est_fee = _resolve_order_fee(o)

        actual_fee = round(_safe_float(o.get("actual_fee"), 0.0), 2) if o.get("actual_fee") is not None else None

        slippage = o.get("entry_slippage")
        if slippage is None:
            slippage = compute_entry_slippage(dealt_avg, mkt_p)
        else:
            slippage = round(_safe_float(slippage, 0.0), 4)

        if status == "FILLED":
            filled_count += 1
            if est_fee is not None:
                order_fee_total += est_fee
        elif status in ("CANCELLED", "CANCELED", "FAILED", "REJECTED"):
            cancelled_count += 1

        if side == "BUY":
            buy_count += 1
        elif side == "SELL":
            sell_count += 1

        t_bucket = _ensure_ticker(o.get("symbol"))
        t_bucket["orders_count"] += 1
        if slippage is not None:
            t_bucket["slippages"].append(slippage)

        normalized_orders.append({
            "order_id": o.get("order_id"),
            "client_order_id": o.get("client_order_id"),
            "cycle_id": o.get("cycle_id"),
            "symbol": o.get("symbol"),
            "order_side": side,
            "quantity": qty,
            "dealt_qty": dealt_qty,
            "entry_price": round(entry_p, 4),
            "dealt_avg_price": round(dealt_avg, 4) if dealt_avg > 0 else None,
            "market_price": round(mkt_p, 4) if mkt_p is not None and mkt_p > 0 else None,
            "entry_slippage": slippage,
            "estimated_fee": est_fee,
            "actual_fee": actual_fee,
            "max_buying_power_snapshot": (
                round(_safe_float(o.get("max_buying_power_snapshot"), 0.0), 2)
                if o.get("max_buying_power_snapshot") is not None
                else None
            ),
            "status": status,
            "source": o.get("source"),
            "created_at": o.get("created_at"),
        })

    # Build lookup over ALL orders (not just session_orders) so multi-day SWING entry orders resolve cleanly.
    order_by_id: Dict[str, Dict[str, Any]] = {}
    for o in (orders or []):
        for key_field in ("order_id", "client_order_id"):
            val = o.get(key_field)
            if val is not None:
                key = str(val).strip()
                if not key:
                    continue
                if key in order_by_id and order_by_id[key] is not o:
                    logger.warning(
                        "Retrospective %s: duplicate %s key '%s' in orders lookup; keeping first record.",
                        clean_date, key_field, key,
                    )
                    continue
                order_by_id[key] = o

    # Aggregate realized P&L from closed round-trip trades on this trade_date.
    # - Preferred: when entry_lot_allocations is provided and all entry/exit IDs resolve cleanly,
    #   allocate each entry order's fee strictly by (alloc_qty / entry_order_qty). This prevents
    #   both same-day and cross-day double-counting even for mixed multi-lot partial exits.
    # - Fallback (legacy fixtures without entry_lot_allocations): deduplicate entry tokens by
    #   canonical order ID before applying pro-rata (single entry) or charged-fee ledger (multi-lot).
    # - Exit orders: count each canonical exit order_id fee once per ticker.
    # - Incomplete order-ID match: fall back to t["fees_usd"] minus any shared exit order fees
    #   already charged to a sibling trade in this session.
    total_cost_basis = 0.0
    total_proceeds = 0.0
    gross_pnl = 0.0
    est_fees = 0.0
    total_margin_interest = 0.0
    total_short_interest = 0.0
    counted_exit_ids_by_ticker: Dict[str, set] = {}
    entry_fee_charged_by_ticker: Dict[str, Dict[str, float]] = {}

    # Pre-seed exit fee shares already consumed by prior-day flip-closing trades so cross-day
    # legacy multi-entry trades do not double-count the opening portion of a flip order's fee.
    for prev_t in (closed_trades or []):
        prev_ny = to_ny_date_str(prev_t.get("exit_date") or prev_t.get("entry_date"))
        if not prev_ny or prev_ny >= clean_date:
            continue
        prev_sym = str(prev_t.get("symbol") or "UNKNOWN").strip().upper() or "UNKNOWN"
        prev_qty = _safe_float(prev_t.get("quantity"), 0.0)
        if prev_qty <= 0.0:
            continue
        prev_charged = entry_fee_charged_by_ticker.setdefault(prev_sym, {})
        seen_prev_cids: set = set()
        for tok in _split_order_id_tokens(prev_t.get("exit_order_id")):
            mo = order_by_id.get(tok)
            if mo is None:
                continue
            cid = str(mo.get("order_id") or mo.get("client_order_id") or tok).strip()
            if cid in seen_prev_cids:
                continue
            seen_prev_cids.add(cid)
            ord_fee = _resolve_order_fee(mo)
            ord_qty = float(_resolve_order_qty(mo))
            if ord_qty > 0.0 and prev_qty < ord_qty:
                share = round(ord_fee * (prev_qty / ord_qty), 2)
                prev_charged[cid] = round(min(ord_fee, prev_charged.get(cid, 0.0) + share), 2)

    for t in session_trades:
        cost = _safe_float(t.get("total_cost"), 0.0)
        qty_t = _safe_float(t.get("quantity"), 0.0)
        sell_p = _safe_float(t.get("sell_price"), 0.0)
        proceeds = _safe_float(t.get("total_proceeds"), sell_p * qty_t)
        g_pnl = _safe_float(t.get("realized_pnl_usd"), 0.0)
        interest_info = compute_trade_interest_fee(t)
        t_margin_int = interest_info["margin_interest"]
        t_short_int = interest_info["short_interest"]

        t_bucket = _ensure_ticker(t.get("symbol"))
        sym_key = t_bucket["symbol"]
        seen_exit_oids = counted_exit_ids_by_ticker.setdefault(sym_key, set())
        charged_entry_fees = entry_fee_charged_by_ticker.setdefault(sym_key, {})

        exit_tokens = _split_order_id_tokens(t.get("exit_order_id"))
        resolved_exits_map: Dict[str, Dict[str, Any]] = {}
        missing_exit = False
        for tok in exit_tokens:
            mo = order_by_id.get(tok)
            if mo is None:
                missing_exit = True
            else:
                cid = str(mo.get("order_id") or mo.get("client_order_id") or tok).strip()
                resolved_exits_map[cid] = mo

        raw_allocs = t.get("entry_lot_allocations")
        used_allocations = False
        resolved_allocs: List[tuple] = []
        missing_entry = False

        if isinstance(raw_allocs, list) and raw_allocs:
            for item in raw_allocs:
                if not isinstance(item, dict):
                    missing_entry = True
                    continue
                tok = str(item.get("order_id") or "").strip()
                aq = _safe_float(item.get("qty"), 0.0)
                if not tok or tok.upper().startswith("N/A") or aq <= 0.0:
                    missing_entry = True
                    continue
                mo = order_by_id.get(tok)
                if mo is None:
                    missing_entry = True
                else:
                    cid = str(mo.get("order_id") or mo.get("client_order_id") or tok).strip()
                    resolved_allocs.append((cid, mo, aq))
            used_allocations = bool(resolved_allocs) and not missing_entry

        if used_allocations and resolved_exits_map and not missing_exit:
            trade_fee = 0.0
            for cid, mo, aq in resolved_allocs:
                order_fee = _resolve_order_fee(mo)
                order_qty = float(_resolve_order_qty(mo))
                already = charged_entry_fees.get(cid, 0.0)
                remaining_fee = max(0.0, order_fee - already)
                if order_qty > 0.0:
                    share = min(remaining_fee, order_fee * (aq / order_qty))
                else:
                    share = remaining_fee
                charged_entry_fees[cid] = already + share
                trade_fee += share
            for cid, mo in resolved_exits_map.items():
                exit_fee = _resolve_order_fee(mo)
                exit_qty = float(_resolve_order_qty(mo))
                already = charged_entry_fees.get(cid, 0.0)
                remaining_fee = max(0.0, exit_fee - already)
                if remaining_fee <= 0.0:
                    continue
                if len(resolved_exits_map) == 1 and exit_qty > 0.0 and 0.0 < qty_t < exit_qty:
                    share = min(remaining_fee, exit_fee * (qty_t / exit_qty))
                else:
                    share = remaining_fee
                charged_entry_fees[cid] = already + share
                if charged_entry_fees[cid] + 1e-9 >= exit_fee:
                    seen_exit_oids.add(cid)
                trade_fee += share
        else:
            # Legacy path (no entry_lot_allocations): deduplicate canonical entry IDs before branching
            entry_tokens = _split_order_id_tokens(t.get("entry_order_id"))
            resolved_entries_map: Dict[str, Dict[str, Any]] = {}
            missing_entry_legacy = False
            for tok in entry_tokens:
                mo = order_by_id.get(tok)
                if mo is None:
                    missing_entry_legacy = True
                else:
                    cid = str(mo.get("order_id") or mo.get("client_order_id") or tok).strip()
                    resolved_entries_map[cid] = mo

            if resolved_entries_map and resolved_exits_map and not missing_entry_legacy and not missing_exit:
                trade_fee = 0.0
                if len(resolved_entries_map) == 1:
                    cid, mo = next(iter(resolved_entries_map.items()))
                    order_fee = _resolve_order_fee(mo)
                    order_qty = float(_resolve_order_qty(mo))
                    already = charged_entry_fees.get(cid, 0.0)
                    remaining_fee = max(0.0, order_fee - already)
                    if order_qty > 0.0 and qty_t > 0.0 and qty_t < order_qty:
                        share = min(remaining_fee, order_fee * (qty_t / order_qty))
                    else:
                        share = remaining_fee
                    charged_entry_fees[cid] = already + share
                    trade_fee += share
                else:
                    for cid, mo in resolved_entries_map.items():
                        order_fee = _resolve_order_fee(mo)
                        already = charged_entry_fees.get(cid, 0.0)
                        remaining_fee = max(0.0, order_fee - already)
                        if remaining_fee > 0.0:
                            charged_entry_fees[cid] = order_fee
                            trade_fee += remaining_fee

                for cid, mo in resolved_exits_map.items():
                    exit_fee = _resolve_order_fee(mo)
                    exit_qty = float(_resolve_order_qty(mo))
                    already = charged_entry_fees.get(cid, 0.0)
                    remaining_fee = max(0.0, exit_fee - already)
                    if remaining_fee <= 0.0:
                        continue
                    if len(resolved_exits_map) == 1 and exit_qty > 0.0 and 0.0 < qty_t < exit_qty:
                        share = min(remaining_fee, exit_fee * (qty_t / exit_qty))
                    else:
                        share = remaining_fee
                    charged_entry_fees[cid] = already + share
                    if charged_entry_fees[cid] + 1e-9 >= exit_fee:
                        seen_exit_oids.add(cid)
                    trade_fee += share
            else:
                if (resolved_entries_map or resolved_exits_map) and (missing_entry_legacy or missing_exit):
                    logger.warning(
                        "Retrospective %s (%s): incomplete order-ID match (entry_missing=%s, exit_missing=%s); falling back to trade.fees_usd.",
                        clean_date, sym_key, missing_entry_legacy, missing_exit,
                    )
                fallback_fee = _safe_float(t.get("fees_usd"), 0.0)
                # Avoid double-counting shared exit/entry orders already charged to a sibling trade,
                # while keeping partial entry shares proportional so subsequent clean trades retain their share.
                already_counted_exit_fee = sum(
                    _resolve_order_fee(mo)
                    for cid, mo in resolved_exits_map.items()
                    if cid in seen_exit_oids
                )
                deducted_entry_fee = 0.0
                pending_entry_updates: List[tuple] = []
                for cid, mo in resolved_entries_map.items():
                    order_fee = _resolve_order_fee(mo)
                    order_qty = float(_resolve_order_qty(mo))
                    already = charged_entry_fees.get(cid, 0.0)
                    share = (
                        order_fee * (qty_t / order_qty)
                        if len(resolved_entries_map) == 1 and order_qty > 0.0 and 0.0 < qty_t < order_qty
                        else order_fee
                    )
                    # Deduct any overlap already charged to sibling trades (with float-drift epsilon)
                    if already + 1e-9 >= order_fee:
                        deducted_entry_fee += min(share, already)
                    elif already > 0.0:
                        deducted_entry_fee += min(already, max(0.0, already + share - order_fee))
                        pending_entry_updates.append((cid, min(order_fee, already + share)))
                    else:
                        pending_entry_updates.append((cid, min(order_fee, share)))
                trade_fee = max(0.0, fallback_fee - already_counted_exit_fee - deducted_entry_fee)
                # Only mark resolved exit/entry IDs as charged when fallback trade_fee actually covered fees
                if trade_fee > 0.0:
                    fee_budget = trade_fee
                    for cid, mo in resolved_exits_map.items():
                        if cid not in seen_exit_oids and fee_budget > 0.0:
                            seen_exit_oids.add(cid)
                            fee_budget = max(0.0, fee_budget - _resolve_order_fee(mo))
                    for cid, new_charged in pending_entry_updates:
                        if fee_budget <= 0.0:
                            break
                        prev = charged_entry_fees.get(cid, 0.0)
                        delta = max(0.0, new_charged - prev)
                        applied = min(delta, fee_budget)
                        if applied > 0.0:
                            charged_entry_fees[cid] = prev + applied
                            fee_budget = max(0.0, fee_budget - applied)

        total_cost_basis += cost
        total_proceeds += proceeds
        gross_pnl += g_pnl
        est_fees += trade_fee
        total_margin_interest += t_margin_int
        total_short_interest += t_short_int

        t_bucket["cost_basis"] += cost
        t_bucket["proceeds"] += proceeds
        t_bucket["gross_pnl"] += g_pnl
        t_bucket["est_fees"] += trade_fee
        t_bucket["net_pnl"] += (g_pnl - trade_fee)
        t_bucket["margin_interest"] += t_margin_int
        t_bucket["short_interest"] += t_short_int
        t_bucket["trades_count"] += 1

    # If no round-trips closed today but orders filled today, still report filled order fees
    if not session_trades and order_fee_total > 0.0:
        est_fees = order_fee_total

    total_cost_basis = round(total_cost_basis, 2)
    total_proceeds = round(total_proceeds, 2)
    gross_pnl = round(gross_pnl, 2)
    est_fees = round(est_fees, 2)
    net_pnl = round(gross_pnl - est_fees, 2)
    total_margin_interest = round(total_margin_interest, 2)
    total_short_interest = round(total_short_interest, 2)
    total_interest_fees = round(total_margin_interest + total_short_interest, 2)
    net_pnl_after_interest = round(net_pnl - total_interest_fees, 2)
    fee_drag_pct = round((est_fees / total_cost_basis) * 100.0, 2) if total_cost_basis > 0.0 else 0.0

    per_ticker: List[Dict[str, Any]] = []
    for sym, bucket in sorted(ticker_map.items()):
        cb = round(bucket["cost_basis"], 2)
        pr = round(bucket["proceeds"], 2)
        gp = round(bucket["gross_pnl"], 2)
        ef = round(bucket["est_fees"], 2)
        np_val = round(gp - ef, 2)
        mi = round(bucket["margin_interest"], 2)
        si = round(bucket["short_interest"], 2)
        ti = round(mi + si, 2)
        np_after_int = round(np_val - ti, 2)
        fd_pct = round((ef / cb) * 100.0, 2) if cb > 0.0 else 0.0
        slips = bucket["slippages"]
        avg_slip = round(sum(slips) / len(slips), 4) if slips else None
        per_ticker.append({
            "symbol": sym,
            "cost_basis": cb,
            "proceeds": pr,
            "gross_pnl": gp,
            "est_fees": ef,
            "net_pnl": np_val,
            "margin_interest": mi,
            "short_interest": si,
            "total_interest_fees": ti,
            "net_pnl_after_interest": np_after_int,
            "fee_drag_pct": fd_pct,
            "orders_count": bucket["orders_count"],
            "trades_count": bucket["trades_count"],
            "avg_entry_slippage": avg_slip,
        })

    anomalies = _build_anomalies(session_orders, session_cycles)

    cycles_completed = sum(1 for c in session_cycles if str(c.get("status") or "").upper() == "COMPLETED")
    cycles_failed = sum(1 for c in session_cycles if str(c.get("status") or "").upper() == "DISPATCH_FAILED")

    fee_cfg = MoomooFeeModel.get_config()
    margin_rate = float(fee_cfg.get("margin_interest_rate", 0.048))
    short_rate = float(fee_cfg.get("short_interest_rate", 0.06))
    summary: Dict[str, Any] = {
        "trade_date": clean_date,
        "max_buying_power": max_buying_power,
        "orders_count": len(session_orders),
        "filled_orders_count": filled_count,
        "cancelled_orders_count": cancelled_count,
        "buy_orders_count": buy_count,
        "sell_orders_count": sell_count,
        "closed_trades_count": len(session_trades),
        "total_cost_basis": total_cost_basis,
        "total_proceeds": total_proceeds,
        "gross_pnl": gross_pnl,
        "est_fees": est_fees,
        "net_pnl": net_pnl,
        "margin_interest": total_margin_interest,
        "short_interest": total_short_interest,
        "total_interest_fees": total_interest_fees,
        "net_pnl_after_interest": net_pnl_after_interest,
        "margin_interest_rate": margin_rate,
        "short_interest_rate": short_rate,
        "fee_drag_pct": fee_drag_pct,
        "cycles_total": len(session_cycles),
        "cycles_completed": cycles_completed,
        "cycles_dispatch_failed": cycles_failed,
        "anomalies_count": len(anomalies),
        "anomalies": anomalies,
        "per_ticker": per_ticker,
        "orders": normalized_orders,
    }

    record: Dict[str, Any] = {
        "trade_date": clean_date,
        "max_buying_power": max_buying_power,
        "orders_count": len(session_orders),
        "gross_pnl": gross_pnl,
        "est_fees": est_fees,
        "net_pnl": net_pnl,
        "fee_drag_pct": fee_drag_pct,
        "created_at": ts_utc.isoformat(),
    }
    summary_md = render_retrospective_markdown(record, summary)
    record["summary_json"] = json.dumps(summary, separators=(",", ":"))
    record["summary_md"] = summary_md
    record["summary"] = summary
    return record
