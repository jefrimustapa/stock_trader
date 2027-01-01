import json
import logging
import math
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from ..config import BridgeConfig
from ..security import authenticate_request
from ..hard_rules import (
    HardRulesEngine,
    OrderRequest,
    HardRuleViolation,
    resolve_market_price,
    resolve_effective_equity,
    build_unavailable_schedule,
)
from ..moomoo_client import get_moomoo_client
from ..agent_pipeline import get_agent_pipeline

logger = logging.getLogger(__name__)
NY_TZ = ZoneInfo("America/New_York")

router = APIRouter(prefix="/api/v1/trade", tags=["Trading Operations"])

# Initialize engine with shared SQLite path and moomoo client
engine = HardRulesEngine(BridgeConfig.EQUITY_BASELINE_DB)
moomoo_client = get_moomoo_client()


class SwitchAccountRequest(BaseModel):
    account_id: str = Field(..., min_length=1, description="Target trading account ID")


class ExitTradeRequest(BaseModel):
    symbol: str = Field(..., min_length=1, description="Stock symbol to exit (e.g. US.NVDA)")
    quantity: Optional[int] = Field(None, gt=0, description="Quantity to sell. If omitted, full position is closed.")
    reason: str = Field(default="AGENT_EARLY_EXIT", description="Exit reason: AGENT_EARLY_EXIT, MANUAL_LIQUIDATION, STOP_LOSS, TAKE_PROFIT")
    limit_price: Optional[float] = Field(None, gt=0, description="Optional limit price. If omitted, market exit.")


class ExitTradeResponse(BaseModel):
    status: str
    symbol: str
    quantity: int
    exit_price: float
    order_id: str
    client_order_id: str
    message: str


class TradeSubmitResponse(BaseModel):
    status: str
    client_order_id: str
    order_id: str
    symbol: str
    quantity: int
    entry_price: float
    market_price: Optional[float] = None
    stop_loss_price: float
    opend_status: str
    message: str


def _load_market_watchlist() -> Dict[str, Any]:
    """Loads verified stock market metrics from watchlist.json."""
    if BridgeConfig.WATCHLIST_PATH.exists():
        try:
            with open(BridgeConfig.WATCHLIST_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                stocks = data.get("watchlist", [])
                return {s.get("symbol"): s for s in stocks if "symbol" in s}
        except Exception as e:
            logger.warning("Could not read watchlist for ADV20 verification: %s", e)
    return {}


def _resolve_trade_market_price(
    client: Any,
    symbol: str,
    market_cache: Dict[str, Any],
) -> Optional[float]:
    """Resolve current market price snapshot from live quote or watchlist cache."""
    quote_price = None
    if client and hasattr(client, "is_connected") and client.is_connected() and hasattr(client, "get_stock_quote"):
        try:
            quote = client.get_stock_quote(symbol)
            if isinstance(quote, dict):
                quote_price = resolve_market_price(quote.get("cur_price"), quote.get("price"))
        except Exception:
            quote_price = None

    bare_sym = symbol.split(".")[-1] if "." in symbol else symbol
    cached = market_cache.get(symbol) or market_cache.get(bare_sym) or {}
    return resolve_market_price(
        quote_price,
        cached.get("price") if isinstance(cached, dict) else None,
        cached.get("nominal_price") if isinstance(cached, dict) else None,
    )


@router.post("/submit", response_model=TradeSubmitResponse)
def submit_trade(
    order: OrderRequest,
    caller: str = Depends(authenticate_request)
):
    """
    Evaluates order against Danial Risk Audit checks before dispatching to OpenD gateway.
    Integrity Guarantee: Account equity is NEVER accepted as a client parameter;
    it is fetched strictly from the verified broker baseline/OpenD.
    """
    if not BridgeConfig.get_trading_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "rule_code": "TRADING_DISABLED",
                "error": "Trading is currently disabled in Settings. All L0-L4 buy and sell operations are halted."
            }
        )
    now_ny = datetime.now(NY_TZ)
    trade_date = now_ny.strftime("%Y-%m-%d")

    client = get_moomoo_client()
    # Fetch verified account equity strictly from OpenD broker or verified local baseline (Fail-Closed)
    broker_equity = client.get_account_equity()
    baseline_equity = engine.get_verified_equity(trade_date, fallback=None)
    account_equity = broker_equity or baseline_equity

    if account_equity is None or account_equity <= 0:
        logger.error("Fail-closed: Unable to verify account equity from OpenD broker or official daily baseline.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "rule_code": "EQUITY_UNVERIFIED",
                "error": "Account equity cannot be verified from broker or official daily baseline (Fail-Closed mode). Order rejected."
            }
        )
    current_equity = account_equity
    allocated_equity: Optional[float] = None
    session_schedule: Optional[dict] = None
    pipeline = None
    try:
        pipeline = get_agent_pipeline()
    except Exception as exc:
        logger.warning("Could not obtain agent pipeline for %s: %s", order.symbol, exc)
    if pipeline is not None:
        try:
            allocated_equity = pipeline.get_max_buying_power_limit()
        except Exception as exc:
            logger.warning("Could not resolve buying power limit for %s: %s", order.symbol, exc)
            allocated_equity = None
        try:
            session_schedule = pipeline.get_us_session_schedule(now_ny=now_ny)
        except Exception as exc:
            logger.warning("Could not resolve US session schedule for %s: %s", order.symbol, exc)
            session_schedule = build_unavailable_schedule(now_ny.date())
    else:
        session_schedule = build_unavailable_schedule(now_ny.date())

    # Load market data cache for Rule 5 ADV20 verification
    market_cache = _load_market_watchlist()

    # Refresh clock immediately after blocking broker/schedule/watchlist I/O to prevent TOCTOU cutoff bypass
    check_now_ny = datetime.now(NY_TZ)
    if check_now_ny.date() != now_ny.date():
        session_schedule = build_unavailable_schedule(check_now_ny.date())
    now_ny = check_now_ny
    trade_date = now_ny.strftime("%Y-%m-%d")

    cfg_entry_start, cfg_entry_cutoff = BridgeConfig.get_entry_window()
    try:
        engine.validate_all(
            order=order,
            account_equity=account_equity,
            trade_date=trade_date,
            current_equity=current_equity,
            check_time_ny=now_ny,
            market_data_cache=market_cache,
            allocated_equity=allocated_equity,
            session_schedule=session_schedule,
            entry_start=cfg_entry_start,
            entry_cutoff=cfg_entry_cutoff,
        )
    except HardRuleViolation as e:
        raise HTTPException(
            status_code=e.status_code,
            detail={"rule_code": e.rule_code, "error": e.message}
        )

    # Enforce DAY-mode max stop-loss % cap on direct BUY submissions
    if str(order.order_side or "").strip().upper() == "BUY":
        order_mode_clean = str(order.trading_mode or "").strip().upper()
        db_mode_clean = str(BridgeConfig.get_trading_mode() or "").strip().upper()
        if "DAY" in (db_mode_clean, order_mode_clean):
            if db_mode_clean == "DAY" and (
                order_mode_clean == "SWING" or str(order.time_in_force or "").strip().upper() == "GTC"
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "rule_code": "DAY_MODE_MISMATCH",
                        "error": "SWING/GTC BUY orders are blocked while active trading_mode is DAY.",
                    },
                )
            day_max_sl_pct = BridgeConfig.get_day_mode_max_sl_pct()
            sl_dist_pct = (order.entry_price - order.stop_loss_price) / order.entry_price
            if not math.isfinite(sl_dist_pct) or sl_dist_pct > day_max_sl_pct + 1e-9:
                dist_label = f"{sl_dist_pct * 100.0:.2f}%" if math.isfinite(sl_dist_pct) else "non-finite"
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "rule_code": "DAY_MODE_MAX_SL_CAP",
                        "error": (
                            f"Stop-loss distance {dist_label} "
                            f"exceeds DAY cap {day_max_sl_pct * 100.0:.2f}%."
                        ),
                    },
                )

    # Dispatch to OpenD gateway
    gateway_resp = client.submit_order(order.model_dump())
    opend_status = client.get_connection_status()

    if gateway_resp.get("status") == "REJECTED" or not client.is_connected():
        logger.error("OpenD order dispatch rejected (fail-closed): %s", gateway_resp.get("error", "Gateway disconnected"))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "rule_code": "OPEND_DISCONNECTED",
                "error": gateway_resp.get("error", f"OpenD gateway is not connected or authenticated ({opend_status}). Order rejected."),
                "opend_status": opend_status
            }
        )

    # Resolve market price snapshot at order submission time
    market_price = _resolve_trade_market_price(client, order.symbol, market_cache)

    # Register as processed for idempotency
    engine.register_order_processed(order, market_price=market_price)

    # Record day trade strictly when completing an intraday round-trip position closure
    engine.register_order_and_record_day_trade_if_roundtrip(trade_date, order)

    final_order_id = gateway_resp.get("order_id", f"ORD-{order.client_order_id[:8]}")
    final_status = gateway_resp.get("status", "ACCEPTED")
    try:
        from ..telegram_notifier import notify_trade_order
        notify_trade_order(
            symbol=order.symbol,
            order_side=str(order.order_side or "BUY"),
            quantity=order.quantity,
            price=order.entry_price,
            stop_loss_price=order.stop_loss_price,
            take_profit_price=getattr(order, "take_profit_price", None),
            source="MANUAL_API",
            trading_mode=str(order.trading_mode or BridgeConfig.get_trading_mode()),
            status=final_status,
            order_id=final_order_id,
            is_exit=str(order.order_side or "").strip().upper() == "SELL",
            timestamp=datetime.now(timezone.utc),
        )
    except Exception as _tg_err:
        logger.warning("Telegram trade alert dispatch failed for %s: %s", order.symbol, type(_tg_err).__name__)

    return TradeSubmitResponse(
        status=final_status,
        client_order_id=order.client_order_id,
        order_id=final_order_id,
        symbol=order.symbol,
        quantity=order.quantity,
        entry_price=order.entry_price,
        market_price=market_price,
        stop_loss_price=order.stop_loss_price,
        opend_status=opend_status,
        message=f"Order verified against Danial Risk Audit and recorded. OpenD Status: {opend_status}."
    )


@router.post("/exit-request", response_model=ExitTradeResponse)
def request_position_exit(
    payload: ExitTradeRequest,
    caller: str = Depends(authenticate_request)
):
    """
    Submits an exit request for an open position to OpenD gateway (Seksyen 3.3 D Blueprint).
    Cancels pending open orders, places SELL order, and records day trade round-trip if intraday.
    """
    if not BridgeConfig.get_trading_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "rule_code": "TRADING_DISABLED",
                "error": "Trading is currently disabled in Settings. Position exit requests are halted."
            }
        )
    from ..agent_pipeline import get_agent_pipeline
    pipeline = get_agent_pipeline()
    result = pipeline.execute_position_exit(
        symbol=payload.symbol,
        quantity=payload.quantity,
        reason=payload.reason,
        exit_price=payload.limit_price
    )
    if not result.get("success"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": result.get("message", f"Failed to exit position for {payload.symbol}"),
                "symbol": payload.symbol
            }
        )
    if result.get("skipped") or result.get("retry_next_cycle"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "status": result.get("status", "RETRY_DEFERRED"),
                "error": result.get("message", f"Exit deferred for {payload.symbol}; retry next cycle."),
                "symbol": payload.symbol,
                "retry_next_cycle": bool(result.get("retry_next_cycle")),
            }
        )

    return ExitTradeResponse(
        status="ACCEPTED",
        symbol=result["symbol"],
        quantity=result["quantity"],
        exit_price=result["exit_price"],
        order_id=result["order_id"],
        client_order_id=result["client_order_id"],
        message=result["message"]
    )


@router.post("/kill-switch")
def trigger_kill_switch(caller: str = Depends(authenticate_request)):
    """
    Emergency Rule 8 Kill Switch.
    Honestly and accurately reports OpenD daemon connectivity state.
    """
    client = get_moomoo_client()
    result = engine.execute_rule8_kill_switch(moomoo_client=client)
    return result


def _coerce_positive_price(val: Any) -> Optional[float]:
    """Coerce a price field to a finite positive float, or None."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    return num


def _parse_utc_timestamp(val: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime, or None."""
    if not val or not isinstance(val, str):
        return None
    raw = val.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _build_positions_response(caller: str, force_refresh: bool = False):
    """Returns open positions with honest gateway connection status, attribution, and TP1/SL targets."""
    client = get_moomoo_client()
    raw_positions = client.query_positions(force_refresh=force_refresh)
    opend_status = client.get_connection_status()
    pos_meta = client.get_positions_meta() if hasattr(client, "get_positions_meta") else {}

    from ..agent_pipeline import get_agent_pipeline
    pipeline = get_agent_pipeline()

    include_broker_import = BridgeConfig.get_exit_sentinel_include_broker_import()
    enriched_positions = []
    with pipeline._get_connection() as conn:
        for p in raw_positions:
            pos_dict = dict(p)
            code = str(pos_dict.get("code", "")).strip()
            clean_sym = code.split(".")[-1] if "." in code else code
            raw_qty_val = pos_dict.get("qty")
            if raw_qty_val is None or isinstance(raw_qty_val, bool):
                raw_qty = 0.0
            else:
                try:
                    raw_qty = float(raw_qty_val)
                    if not math.isfinite(raw_qty):
                        raw_qty = 0.0
                except (TypeError, ValueError):
                    raw_qty = 0.0
            is_short = raw_qty < 0 or str(pos_dict.get("side") or "").strip().upper() == "SHORT"
            entry_side = "SELL" if is_short else "BUY"
            exit_side = "BUY" if is_short else "SELL"
            pos_side = "SHORT" if is_short else "LONG"

            order_row = conn.execute("""
                SELECT order_id, cycle_id, source, trading_mode, created_at
                FROM paper_orders
                WHERE symbol = ? OR symbol = ?
                ORDER BY id DESC LIMIT 1
            """, (code, clean_sym)).fetchone()

            if order_row:
                pos_dict["source"] = order_row["source"]
                pos_dict["order_id"] = order_row["order_id"]
                pos_dict["cycle_id"] = order_row["cycle_id"]
                pos_dict["trading_mode"] = order_row["trading_mode"]
                pos_dict["attribution_date"] = order_row["created_at"]
            else:
                pos_dict["source"] = None
                pos_dict["order_id"] = None
                pos_dict["cycle_id"] = None
                pos_dict["trading_mode"] = None
                pos_dict["attribution_date"] = None

            entry_row = conn.execute("""
                SELECT id, quantity, stop_loss_price, take_profit_price, trading_mode, source, position_episode_id, created_at
                FROM paper_orders
                WHERE (symbol = ? OR symbol = ?)
                  AND order_side = ?
                  AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                  AND COALESCE(source, '') NOT IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                  AND status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED')
                ORDER BY CASE WHEN status = 'FILLED' THEN 0 ELSE 1 END, id DESC LIMIT 1
            """, (code, clean_sym, entry_side)).fetchone()

            if (
                entry_row
                and not include_broker_import
                and str(entry_row["source"] or "").strip().upper() == "BROKER_IMPORT"
            ):
                entry_row = None

            if entry_row:
                closing_row = conn.execute("""
                    SELECT id FROM paper_orders
                    WHERE (symbol = ? OR symbol = ?)
                      AND order_side = ?
                      AND id > ?
                      AND status = 'FILLED'
                      AND (
                        (COALESCE(source, '') LIKE 'EXIT_SENTINEL%' AND COALESCE(source, '') != 'EXIT_SENTINEL_TP1')
                        OR COALESCE(source, '') IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                      )
                    LIMIT 1
                """, (code, clean_sym, exit_side, entry_row["id"])).fetchone()
                if closing_row:
                    entry_row = None
                else:
                    last_close = conn.execute("""
                        SELECT COALESCE(MAX(id), 0) AS max_id
                        FROM paper_orders
                        WHERE (symbol = ? OR symbol = ?)
                          AND order_side = ?
                          AND id < ?
                          AND status = 'FILLED'
                          AND (
                            (COALESCE(source, '') LIKE 'EXIT_SENTINEL%' AND COALESCE(source, '') != 'EXIT_SENTINEL_TP1')
                            OR COALESCE(source, '') IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                          )
                    """, (code, clean_sym, exit_side, entry_row["id"])).fetchone()
                    leg_start_id = int(last_close["max_id"] or 0) if last_close else 0
                    first_entry = conn.execute("""
                        SELECT COALESCE(MIN(id), 0) AS min_id
                        FROM paper_orders
                        WHERE (symbol = ? OR symbol = ?)
                          AND order_side = ?
                          AND id > ?
                          AND status = 'FILLED'
                          AND COALESCE(source, '') NOT LIKE 'EXIT_SENTINEL%'
                          AND COALESCE(source, '') NOT IN ('AGENT_EARLY_EXIT', 'MANUAL_LIQUIDATION')
                    """, (code, clean_sym, entry_side, leg_start_id)).fetchone()
                    first_entry_id = int(first_entry["min_id"] or 0) if first_entry else 0
                    if first_entry_id > 0:
                        leg_totals = conn.execute("""
                            SELECT
                                COALESCE(SUM(CASE WHEN order_side = ? THEN COALESCE(quantity, 0) ELSE 0 END), 0) AS entered_qty,
                                COALESCE(SUM(CASE WHEN order_side = ? AND id > ? THEN COALESCE(quantity, 0) ELSE 0 END), 0) AS exited_qty
                            FROM paper_orders
                            WHERE (symbol = ? OR symbol = ?)
                              AND id >= ?
                              AND status = 'FILLED'
                        """, (entry_side, exit_side, first_entry_id, code, clean_sym, first_entry_id)).fetchone()
                        entered_qty = int(leg_totals["entered_qty"] or 0) if leg_totals else 0
                        exited_qty = int(leg_totals["exited_qty"] or 0) if leg_totals else 0
                        if entered_qty > 0 and exited_qty >= entered_qty:
                            entry_row = None

            sl_price = _coerce_positive_price(entry_row["stop_loss_price"]) if entry_row else None
            tp_price = _coerce_positive_price(entry_row["take_profit_price"]) if entry_row else None
            tp1_hit = False

            if entry_row:
                if entry_row["trading_mode"]:
                    pos_dict["trading_mode"] = entry_row["trading_mode"]

                entry_ep_id = (
                    str(entry_row["position_episode_id"] or "").strip() or None
                    if "position_episode_id" in entry_row.keys()
                    else None
                )
                if entry_ep_id:
                    tp1_order_row = conn.execute("""
                        SELECT id FROM paper_orders
                        WHERE (symbol = ? OR symbol = ?)
                          AND position_episode_id = ?
                          AND order_side = ?
                          AND source = 'EXIT_SENTINEL_TP1'
                          AND (
                              status NOT IN ('CANCELLED', 'CANCELED', 'REJECTED', 'EXPIRED', 'FAILED', 'SUBMITTED', 'PENDING')
                              OR COALESCE(dealt_qty, 0) > 0
                          )
                        LIMIT 1
                    """, (code, clean_sym, entry_ep_id, exit_side)).fetchone()
                else:
                    tp1_order_row = conn.execute("""
                        SELECT id FROM paper_orders
                        WHERE (symbol = ? OR symbol = ?)
                          AND order_side = ?
                          AND id > ?
                          AND (source = 'EXIT_SENTINEL_TP1' OR message LIKE '%TP1%')
                          AND status = 'FILLED'
                        LIMIT 1
                    """, (code, clean_sym, exit_side, entry_row["id"])).fetchone()

                if tp1_order_row:
                    tp1_hit = True
                elif entry_ep_id:
                    wm_ep_row = conn.execute("""
                        SELECT 1 FROM exit_sentinel_watermarks
                        WHERE (symbol = ? OR symbol = ?)
                          AND position_side = ?
                          AND position_episode_id = ?
                          AND phase = 'POST_TP1'
                        LIMIT 1
                    """, (code, clean_sym, pos_side, entry_ep_id)).fetchone()
                    if wm_ep_row:
                        tp1_hit = True
                else:
                    wm_rows = conn.execute("""
                        SELECT updated_at FROM exit_sentinel_watermarks
                        WHERE (symbol = ? OR symbol = ?)
                          AND position_side = ?
                          AND (position_episode_id IS NULL OR position_episode_id = '')
                          AND phase = 'POST_TP1'
                        ORDER BY updated_at DESC
                    """, (code, clean_sym, pos_side)).fetchall()
                    entry_dt = _parse_utc_timestamp(entry_row["created_at"])
                    if entry_dt is not None:
                        for wm_row in wm_rows:
                            wm_dt = _parse_utc_timestamp(wm_row["updated_at"])
                            if wm_dt is not None and wm_dt >= entry_dt:
                                tp1_hit = True
                                break

            pos_dict["stop_loss_price"] = sl_price
            pos_dict["take_profit_price"] = tp_price
            pos_dict["tp1_hit"] = tp1_hit
            enriched_positions.append(pos_dict)

    return {
        "opend_status": opend_status,
        "stale": bool(pos_meta.get("stale", False)),
        "is_stale": bool(pos_meta.get("is_stale", False)),
        "stale_reason": pos_meta.get("stale_reason"),
        "cached_at": pos_meta.get("cached_at"),
        "last_good_at": pos_meta.get("last_good_at"),
        "positions": enriched_positions
    }


@router.get("/positions")
def get_positions(caller: str = Depends(authenticate_request)):
    """Returns open positions with honest gateway connection status and transaction attribution."""
    return _build_positions_response(caller=caller, force_refresh=False)


@router.get("/accounts")
def get_accounts_list(caller: str = Depends(authenticate_request)):
    """
    Returns available trading accounts and active account ID (Seksyen 3.5.B Blueprint).
    """
    client = get_moomoo_client()
    if not client.is_connected():
        client.connect()
    return {
        "status": client.get_connection_status(),
        "env": client.trd_env,
        "current_account_id": client._account_id if client._account_id else "N/A",
        "accounts": client.get_accounts()
    }


@router.post("/switch-account")
def switch_trading_account(
    payload: SwitchAccountRequest,
    caller: str = Depends(authenticate_request)
):
    """
    Dynamically switches active acc_id (e.g. Paper Trading 1 vs 2) via SDK
    without restarting container (Seksyen 3.5.B Blueprint).
    """
    client = get_moomoo_client()
    success, msg = client.switch_account(payload.account_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=msg
        )
    return {
        "status": "SUCCESS",
        "message": msg,
        "account_info": client.get_account_info()
    }


@router.get("/orders")
def get_orders_history(caller: str = Depends(authenticate_request)):
    """
    Returns list of orders and paper trading history (combining processed_orders
    and OpenD queries).
    """
    client = get_moomoo_client()
    opend_orders = client.query_orders()
    from ..agent_pipeline import get_agent_pipeline
    pipeline = get_agent_pipeline()
    paper_orders = pipeline.get_paper_orders(limit=50)

    market_price_by_oid = {
        str(o["order_id"]): o.get("market_price")
        for o in paper_orders
        if o.get("order_id") and o.get("market_price") is not None
    }
    enriched_broker_orders = []
    for b_ord in opend_orders:
        item = dict(b_ord)
        oid = str(item.get("order_id", ""))
        item["market_price"] = resolve_market_price(item.get("market_price"), market_price_by_oid.get(oid))
        enriched_broker_orders.append(item)

    return {
        "opend_status": client.get_connection_status(),
        "env": client.trd_env,
        "broker_orders": enriched_broker_orders,
        "paper_orders": paper_orders
    }

