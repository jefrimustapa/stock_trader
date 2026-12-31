"""
Agent Operations & Real Paperclip Pipeline API Routes (HOM-537)
Endpoints for monitoring Tariq, Nawwar, Haziq, Danial deliberative pipeline
and dispatching real Paperclip agent cycles for Buying and Selling.
"""

import logging
import math
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..security import authenticate_request
from ..agent_pipeline import get_agent_pipeline
from ..paperclip_dispatcher import format_agent_tag, format_log_context

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/agents", tags=["Agent Coordination & Pipeline"])


class PipelineRunRequest(BaseModel):
    candidates: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description="Optional list of candidate stocks to evaluate. If omitted, loads from watchlist.json and held positions."
    )
    force_market_hours: bool = Field(
        default=True,
        description="Bypasses US market time window restriction for manual or automated testing."
    )
    include_active_positions: bool = Field(
        default=True,
        description="Include held broker positions for Selling / Exit Watch deliberation."
    )
    wake_agents: bool = Field(
        default=True,
        description="Enables on-demand Paperclip agent wake dispatch."
    )


class DeliberationSubmitRequest(BaseModel):
    cycle_id: str = Field(..., description="Pipeline cycle ID")
    symbol: str = Field(..., description="Stock symbol (e.g. US.NVDA)")
    agent: str = Field(..., description="Agent name: tariq, nawwar, haziq, or danial")
    analysis: Dict[str, Any] = Field(..., description="Structured agent deliberation payload")
    wake_next: bool = Field(default=True, description="Automatically wake next Paperclip agent stage")


class BatchDeliberationItem(BaseModel):
    symbol: str = Field(..., description="Stock symbol (e.g. US.NVDA)")
    analysis: Dict[str, Any] = Field(..., description="Structured agent deliberation payload")


class BatchDeliberationSubmitRequest(BaseModel):
    cycle_id: str = Field(..., description="Pipeline cycle ID")
    agent: str = Field(..., description="Agent name: tariq, nawwar, haziq, or danial")
    items: List[BatchDeliberationItem] = Field(..., min_length=1, description="List of symbol deliberations")
    wake_next: bool = Field(default=True, description="Automatically wake next Paperclip agent stage after the final item")


@router.get("/activity")
def get_agent_activity(
    limit: int = 10,
    caller: str = Depends(authenticate_request)
):
    """
    Returns latest pipeline cycle, deliberation details for Tariq, Nawwar, Haziq, Danial,
    and history of broker orders executed.
    """
    try:
        pipeline = get_agent_pipeline()
        return pipeline.get_recent_activity(limit=limit)
    except Exception as e:
        logger.error("Error retrieving agent activity: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal mendapatkan data aktiviti ejen: {str(e)}"
        )


@router.get("/deliberations")
def get_agent_deliberations(
    cycle_id: Optional[str] = Query(None, description="Optional pipeline cycle ID"),
    symbol: Optional[str] = Query(None, description="Optional stock symbol (e.g. US.DSGR or DSGR)"),
    limit: int = Query(50, ge=1, le=100, description="Max deliberation records to return"),
    caller: str = Depends(authenticate_request)
):
    """
    Returns agent deliberations with full transparency into Nawwar news source,
    news confidence level, and corporate buyout screening status.
    """
    try:
        pipeline = get_agent_pipeline()
        return pipeline.get_deliberations(cycle_id=cycle_id, symbol=symbol, limit=limit)
    except Exception as e:
        logger.error("Error retrieving agent deliberations: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch deliberations: {str(e)}"
        )


@router.post("/pipeline-run")
def trigger_pipeline_run(
    payload: Optional[PipelineRunRequest] = None,
    caller: str = Depends(authenticate_request)
):
    """
    Dispatches an end-to-end real Paperclip agent pipeline cycle:
    - Buying: L0 Screener -> L1 Tariq & Nawwar -> L2 Haziq -> L3 Danial -> L4 BUY.
    - Selling: Held positions -> L1 Tariq & Nawwar -> L2 Haziq (HOLD vs EXIT_REQUEST) -> L4 SELL.
    """
    try:
        pipeline = get_agent_pipeline()
        req = payload or PipelineRunRequest()
        result = pipeline.dispatch_pipeline_cycle(
            candidates=req.candidates,
            include_active_positions=req.include_active_positions,
            force_market_hours=req.force_market_hours,
            wake_agents=req.wake_agents
        )
        return result
    except Exception as e:
        logger.error(
            "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] FAILURE %s error=pipeline_dispatch_error detail=%s",
            format_log_context(run_id="none", ticker="N/A"),
            e,
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Agent pipeline dispatch error: {str(e)}"
        )


@router.get("/candidates")
def get_pipeline_candidates(
    cycle_id: Optional[str] = Query(None, description="Optional pipeline cycle ID"),
    flow_type: Optional[str] = Query(None, description="Optional flow filter: BUY or SELL"),
    status_filter: Optional[str] = Query(None, alias="status", description="Optional candidate status filter (e.g. PENDING_L1)"),
    caller: str = Depends(authenticate_request)
):
    """Returns pending Buying/Selling candidates for real Paperclip agents to evaluate."""
    try:
        pipeline = get_agent_pipeline()
        return pipeline.get_pending_candidates(cycle_id=cycle_id, flow_type=flow_type, status_filter=status_filter)
    except Exception as e:
        logger.error("Error retrieving pipeline candidates: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch pipeline candidates: {str(e)}"
        )


def _compact_technical_entry(payload: Dict[str, Any], summary_only: bool = False) -> Dict[str, Any]:
    """Strip redundant metadata from technicals payload to keep cycle-context under 6 KB."""
    indicators = payload.get("indicators") if isinstance(payload.get("indicators"), dict) else {}
    if summary_only:
        return {
            "kline_fresh": payload.get("kline_fresh"),
            "atr_14": payload.get("atr_14"),
            "vwap": payload.get("vwap"),
            "session_high": payload.get("session_high"),
            "latest_close": indicators.get("latest_close"),
        }
    compact: Dict[str, Any] = {
        "data_source": payload.get("data_source"),
        "kline_interval": payload.get("kline_interval"),
        "trading_mode": payload.get("trading_mode"),
        "kline_fresh": payload.get("kline_fresh"),
        "stale_reason": payload.get("stale_reason"),
        "atr_14": payload.get("atr_14"),
        "vwap": payload.get("vwap"),
        "session_high": payload.get("session_high"),
        "support_levels": payload.get("support_levels", []),
        "resistance_levels": payload.get("resistance_levels", []),
        "indicators": indicators,
    }
    recent = payload.get("recent_candles")
    if recent:
        compact["recent_candles"] = recent
    return compact


def _compact_sentiment_entry(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Cap news headlines and strip redundant metadata from sentiments payload."""
    raw_news = payload.get("news") if isinstance(payload.get("news"), list) else []
    compact_news = []
    for item in raw_news[:3]:
        if isinstance(item, dict):
            entry = dict(item)
            if isinstance(entry.get("title"), str) and len(entry["title"]) > 120:
                entry["title"] = entry["title"][:117] + "..."
            compact_news.append(entry)
        else:
            compact_news.append(str(item)[:120])
    return {
        "news_count": payload.get("news_count", len(raw_news)),
        "news": compact_news,
        "earnings": payload.get("earnings"),
        "hard_gate_pass": payload.get("hard_gate_pass"),
    }


def _build_danial_hard_rules_guide(
    buying_ceiling: Optional[float] = None,
    scoring_rules: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return concise Hard Rules reference and live dynamic limits for L2 Haziq & L3 Danial."""
    from ..config import BridgeConfig, resolve_position_limits

    pos_limits = resolve_position_limits(buying_ceiling)
    max_pos_count = int(pos_limits["max_concurrent_positions"])
    max_pos_pct = float(pos_limits["max_position_equity_pct"])
    max_pos_pct_label = f"{max_pos_pct * 100.0:.2f}".rstrip("0").rstrip(".").replace(".", "_")
    required_keys = {
        "trading_mode",
        "kline_interval",
        "max_adv20_order_pct",
        "daily_drawdown_limit_pct",
        "min_share_price_usd",
        "earnings_gate_days",
        "day_mode_max_sl_pct",
        "max_single_trade_risk_pct",
    }
    def _is_valid_pos_num(v: Any) -> bool:
        return (
            not isinstance(v, bool)
            and isinstance(v, (int, float))
            and math.isfinite(float(v))
            and float(v) > 0.0
        )

    if (
        isinstance(scoring_rules, dict)
        and required_keys.issubset(scoring_rules.keys())
        and str(scoring_rules.get("trading_mode") or "").strip().upper() in ("DAY", "SWING")
        and _is_valid_pos_num(scoring_rules.get("max_adv20_order_pct"))
        and _is_valid_pos_num(scoring_rules.get("daily_drawdown_limit_pct"))
        and _is_valid_pos_num(scoring_rules.get("min_share_price_usd"))
    ):
        resolved_rules = dict(scoring_rules)
        resolved_rules["trading_mode"] = str(resolved_rules["trading_mode"]).strip().upper()
    else:
        resolved_rules = BridgeConfig.get_mode_scoring_rules()
    active_mode = str(resolved_rules["trading_mode"])
    adv_pct_label = f"{resolved_rules['max_adv20_order_pct']:.2f}".rstrip("0").rstrip(".").replace(".", "_")
    dd_pct_label = f"{resolved_rules['daily_drawdown_limit_pct']:.2f}".rstrip("0").rstrip(".").replace(".", "_")
    price_label = f"{resolved_rules['min_share_price_usd']:.2f}".rstrip("0").rstrip(".").replace(".", "_")
    window_rule = (
        "day_trading_window_0945_1445_ny"
        if active_mode == "DAY"
        else "swing_trading_window_0930_1600_ny"
    )
    return {
        "rule_checks_item_schema": {"rule": "string", "passed": "boolean", "detail": "string"},
        "trading_mode": active_mode,
        "kline_interval": resolved_rules["kline_interval"],
        "scoring_rules": resolved_rules,
        "day_mode_max_sl_pct": resolved_rules["day_mode_max_sl_pct"],
        "max_single_trade_risk_pct": resolved_rules["max_single_trade_risk_pct"],
        "max_concurrent_positions": max_pos_count,
        "max_position_equity_pct": round(max_pos_pct * 100.0, 2),
        "fee_gate_min_notional": BridgeConfig.get_fee_gate_min_notional(),
        "fee_gate_max_fee_drag_pct": BridgeConfig.get_fee_gate_max_fee_drag_pct(),
        "rules": [
            BridgeConfig.format_rule1_name(),
            f"2_max_position_size_le_{max_pos_pct_label}pct_equity",
            f"3_max_concurrent_positions_le_{max_pos_count}_tradable_only",
            f"4_min_share_price_ge_{price_label}_usd",
            f"5_order_qty_le_{adv_pct_label}pct_adv20",
            "6_pdt_day_trades_lt_4_if_equity_lt_25k",
            f"7_no_earnings_within_{resolved_rules['earnings_gate_days']}_days",
            f"8_daily_drawdown_le_{dd_pct_label}pct",
            "9_no_active_kill_switch_or_pause_buying",
            "10_stop_loss_valid_and_positive_rr",
            window_rule,
            "fee_drag_and_min_notional_gate",
        ],
    }


@router.get("/cycle-context")
def get_agent_cycle_context(
    cycle_id: str = Query(..., description="Pipeline cycle ID"),
    agent: str = Query(..., description="Agent role: tariq, nawwar, haziq, or danial"),
    num: int = Query(60, ge=15, le=250, description="Lookback bars used to compute technical indicators"),
    trailing_bars: int = Query(0, ge=0, le=60, description="Number of trailing raw bars to include per symbol"),
    caller: str = Depends(authenticate_request),
):
    """
    Returns all cycle data required for an agent role in a single HTTP request,
    avoiding per-symbol and per-endpoint tool-call loops.
    """
    role = agent.strip().lower()
    if role not in {"tariq", "nawwar", "haziq", "danial"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported agent '{agent}'. Expected one of: tariq, nawwar, haziq, danial.",
        )

    try:
        from .market import build_candidate_kline_payload, build_candidate_sentiment_payload
        from .trade import _build_positions_response, get_accounts_list

        pipeline = get_agent_pipeline()
        candidates_resp = pipeline.get_pending_candidates(cycle_id=cycle_id)
        candidate_rows = candidates_resp.get("candidates", []) if isinstance(candidates_resp, dict) else []
        stage_filter_by_role = {
            "haziq": {"L1_PASSED", "L1_SELL_EVALUATED"},
            "danial": {"L2_PASSED"},
        }
        allowed_statuses = stage_filter_by_role.get(role)
        filtered_rows = (
            [r for r in candidate_rows if str(r.get("pipeline_status") or "").upper() in allowed_statuses]
            if allowed_statuses
            else candidate_rows
        )
        if allowed_statuses and not filtered_rows:
            filtered_rows = candidate_rows

        symbols: List[str] = []
        seen = set()
        for row in filtered_rows:
            sym = str(row.get("symbol", "")).strip()
            if sym and sym not in seen:
                seen.add(sym)
                symbols.append(sym)

        from ..config import BridgeConfig
        scoring_rules = BridgeConfig.get_mode_scoring_rules()
        bundle: Dict[str, Any] = {
            "cycle_id": cycle_id,
            "agent": role,
            "symbols": symbols,
            "candidates": candidates_resp,
            "scoring_rules": scoring_rules,
        }

        if role in {"tariq", "haziq"}:
            summary_only = role == "haziq"
            bundle["technicals"] = {
                sym: _compact_technical_entry(
                    build_candidate_kline_payload(
                        symbol=sym,
                        num=num,
                        caller=caller,
                        include_candles=False,
                        trailing_bars=trailing_bars,
                    ),
                    summary_only=summary_only,
                )
                for sym in symbols
            }

        if role == "nawwar":
            bundle["sentiments"] = {
                sym: _compact_sentiment_entry(
                    build_candidate_sentiment_payload(symbol=sym, caller=caller)
                )
                for sym in symbols
            }

        if role in {"haziq", "danial"}:
            bundle["deliberations"] = pipeline.get_deliberations(cycle_id=cycle_id, limit=100)
            positions_resp = _build_positions_response(caller=caller, force_refresh=True)
            bundle["positions"] = positions_resp
            raw_pos_list = []
            if isinstance(positions_resp, dict):
                raw_pos_list = positions_resp.get("positions") or positions_resp.get("data") or []
            elif isinstance(positions_resp, list):
                raw_pos_list = positions_resp
            excluded_non_tradable = []
            tradable_symbols = set()
            for pos in raw_pos_list:
                if not isinstance(pos, dict):
                    continue
                raw_qty = pos.get("qty", 0)
                if isinstance(raw_qty, bool):
                    continue
                try:
                    qty_val = float(raw_qty or 0)
                    if not math.isfinite(qty_val) or qty_val == 0:
                        continue
                except (TypeError, ValueError):
                    logger.warning("Skipping position with non-numeric qty in cycle-context: %r", raw_qty)
                    continue
                sym = str(pos.get("code") or pos.get("symbol") or "").strip()
                if pipeline._is_tradable_position(pos):
                    if sym:
                        tradable_symbols.add(sym)
                else:
                    if sym:
                        excluded_non_tradable.append(sym)
            bundle["tradable_positions_count"] = len(tradable_symbols)
            bundle["excluded_non_tradable_symbols"] = excluded_non_tradable
            bundle["accounts"] = get_accounts_list(caller=caller)

        if role in {"haziq", "danial"}:
            buying_ceiling = None
            try:
                buying_ceiling = pipeline.get_max_buying_power_limit()
            except Exception as exc:
                logger.warning("Failed to resolve max_buying_power for hard_rules_guide: %s", exc)
            bundle["hard_rules_guide"] = _build_danial_hard_rules_guide(
                buying_ceiling=buying_ceiling,
                scoring_rules=scoring_rules,
            )

        return bundle
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error building cycle context for %s (%s): %s", agent, cycle_id, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch cycle context: {str(e)}",
        )


@router.post("/deliberations")
def submit_agent_deliberation(
    payload: DeliberationSubmitRequest,
    caller: str = Depends(authenticate_request)
):
    """Records a real Paperclip agent deliberation (Tariq, Nawwar, Haziq, or Danial) and advances the pipeline."""
    try:
        pipeline = get_agent_pipeline()
        return pipeline.record_agent_deliberation(
            cycle_id=payload.cycle_id,
            symbol=payload.symbol,
            agent=payload.agent,
            analysis=payload.analysis,
            wake_next=payload.wake_next,
            async_wake=True,
        )
    except ValueError as e:
        tag = format_agent_tag(payload.agent)
        corr = format_log_context(run_id=payload.cycle_id, ticker=payload.symbol)
        logger.warning("%s FAILURE %s error=validation_error detail=%s", tag, corr, e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        tag = format_agent_tag(payload.agent)
        corr = format_log_context(run_id=payload.cycle_id, ticker=payload.symbol)
        logger.error("%s FAILURE %s error=unhandled_deliberation_error detail=%s", tag, corr, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record agent deliberation: {str(e)}"
        )


@router.post("/deliberations/batch")
def submit_agent_deliberations_batch(
    payload: BatchDeliberationSubmitRequest,
    caller: str = Depends(authenticate_request),
):
    """Records multiple symbol deliberations for a cycle in a single request."""
    try:
        pipeline = get_agent_pipeline()
        agent_key = str(payload.agent or "").strip().lower()
        if agent_key not in ("tariq", "nawwar", "haziq", "danial"):
            raise ValueError(f"Unsupported agent '{payload.agent}'. Must be one of: tariq, nawwar, haziq, danial.")
        for idx, item in enumerate(payload.items):
            if not str(item.symbol or "").strip():
                raise ValueError(f"Batch item {idx} has an empty symbol.")
            if not isinstance(item.analysis, dict):
                raise ValueError(f"Batch item {idx} analysis must be a JSON object.")
        results = []
        last_idx = len(payload.items) - 1
        for idx, item in enumerate(payload.items):
            should_wake = payload.wake_next if agent_key == "haziq" else (payload.wake_next and idx == last_idx)
            res = pipeline.record_agent_deliberation(
                cycle_id=payload.cycle_id,
                symbol=item.symbol,
                agent=payload.agent,
                analysis=item.analysis,
                wake_next=should_wake,
                async_wake=True,
            )
            results.append(res)
        return {
            "status": "OK",
            "cycle_id": payload.cycle_id,
            "agent": payload.agent,
            "submitted": len(results),
            "results": results,
        }
    except ValueError as e:
        tag = format_agent_tag(payload.agent)
        corr = format_log_context(run_id=payload.cycle_id, ticker="BATCH")
        logger.warning("%s FAILURE %s error=validation_error detail=%s", tag, corr, e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )
    except Exception as e:
        tag = format_agent_tag(payload.agent)
        corr = format_log_context(run_id=payload.cycle_id, ticker="BATCH")
        logger.error("%s FAILURE %s error=unhandled_batch_deliberation_error detail=%s", tag, corr, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to record batch agent deliberations: {str(e)}",
        )


@router.get("/orders")
def get_agent_paper_orders(
    page: int = Query(1, ge=1, description="Page number (1-based)"),
    limit: int = Query(50, ge=0, le=500, description="Max orders per page (capped at 500)"),
    symbol: Optional[str] = Query(None, description="Filter orders by symbol (e.g. AAPL or US.AAPL)"),
    status: Optional[str] = Query(None, description="Filter by order status (e.g. FILLED, SUBMITTED)"),
    side: Optional[str] = Query(None, description="Filter by order side (BUY, SELL)"),
    filter: Optional[str] = Query(None, description="Filter preset: all, active, open, closed"),
    search: Optional[str] = Query(None, description="Search term across symbol, order id, client id, or thesis"),
    qty_filter: Optional[str] = Query(None, description="Filter by quantity range: 1-10, 11-50, 51-200, 200+"),
    pnl_filter: Optional[str] = Query(None, description="Filter by P/L result: profit, loss, breakeven"),
    source: Optional[str] = Query(None, description="Filter by source (e.g. AGENT_PIPELINE, BROKER_IMPORT, AUTOMATED, MANUAL)"),
    trading_mode: Optional[str] = Query(None, description="Filter by trading mode (DAY, SWING)"),
    date_from: Optional[str] = Query(None, description="Filter orders created on/after YYYY-MM-DD"),
    date_to: Optional[str] = Query(None, description="Filter orders created on/before YYYY-MM-DD"),
    sort_by: Optional[str] = Query(None, description="Sort column: created_at, symbol, pnl, quantity, status, price"),
    sort_dir: Optional[str] = Query(None, description="Sort direction: asc, desc"),
    caller: str = Depends(authenticate_request)
):
    """Returns list of paper trading orders created by agent pipeline with server-side pagination and audit details."""
    try:
        pipeline = get_agent_pipeline()
        res = pipeline.get_paper_orders(
            limit=limit,
            symbol=symbol,
            page=page,
            status=status,
            side=side,
            filter=filter,
            search=search,
            qty_filter=qty_filter,
            pnl_filter=pnl_filter,
            source=source,
            trading_mode=trading_mode,
            date_from=date_from,
            date_to=date_to,
            sort_by=sort_by,
            sort_dir=sort_dir,
            return_meta=True
        )
        return {
            "status": "OK",
            "count": len(res["orders"]),
            "orders": res["orders"],
            "total": res["total"],
            "page": res["page"],
            "limit": res["limit"],
            "total_pages": res["total_pages"],
            "summary": res.get("summary", {})
        }
    except Exception as e:
        logger.error("Error retrieving agent orders: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch agent order list: {str(e)}"
        )


@router.get("/closed-trades")
def get_agent_closed_trades(
    page: int = Query(1, ge=1, description="Page number (1-based)"),
    limit: int = Query(10, ge=1, description="Max trades per page"),
    symbol: Optional[str] = Query(None, description="Filter by symbol"),
    result: Optional[str] = Query(None, description="Filter by result (win, loss, even)"),
    caller: str = Depends(authenticate_request)
):
    """Returns list of completed round-trip paper trades with FIFO P&L and duration."""
    try:
        pipeline = get_agent_pipeline()
        res = pipeline.get_closed_trades(
            page=page,
            limit=limit,
            symbol=symbol,
            result=result
        )
        return {
            "status": "OK",
            "count": len(res["trades"]),
            "trades": res["trades"],
            "total": res["total"],
            "page": res["page"],
            "limit": res["limit"],
            "total_pages": res["total_pages"],
            "summary": res["summary"],
        }
    except Exception as e:
        logger.error("Error retrieving closed trades: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal mendapatkan senarai dagangan selesai: {str(e)}"
        )


@router.post("/orders/{order_id}/cancel")
def cancel_agent_paper_order(
    order_id: str,
    caller: str = Depends(authenticate_request)
):
    """Cancels a pending or submitted paper trading order."""
    try:
        pipeline = get_agent_pipeline()
        res = pipeline.cancel_paper_order(order_id)
        if not res.get("success"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=res.get("message", "Failed to cancel order.")
            )
        return res
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error cancelling order %s: %s", order_id, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error cancelling order: {str(e)}"
        )


class PauseBuyingRequest(BaseModel):
    paused: bool = Field(..., description="Whether new stock purchases are paused (monitor & maintain existing only)")


@router.get("/pause-buying")
def get_pause_buying(caller: str = Depends(authenticate_request)):
    """Returns current state of pause_buying."""
    try:
        pipeline = get_agent_pipeline()
        is_paused = pipeline.get_pause_buying_status()
        return {
            "status": "OK",
            "pause_buying": is_paused,
            "caller": caller
        }
    except Exception as e:
        logger.error("Error reading pause_buying: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to read pause buying status: {str(e)}"
        )


@router.post("/pause-buying")
def set_pause_buying(
    payload: PauseBuyingRequest,
    caller: str = Depends(authenticate_request)
):
    """
    Updates pause_buying flag in screener_config.sqlite.
    When paused, L1-L4 agents perform market analysis and portfolio monitoring,
    but Danial rejects all new BUY orders.
    """
    import sqlite3
    from datetime import datetime, timezone
    from ..config import BridgeConfig
    config_db = BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite"
    if not config_db.exists():
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database screener_config.sqlite not found."
        )

    val = 1 if payload.paused else 0
    now = datetime.now(timezone.utc).isoformat()
    try:
        conn = sqlite3.connect(str(config_db), timeout=5.0)
        cur = conn.cursor()
        cur.execute("UPDATE screener_config SET pause_buying = ?, updated_at = ?, updated_by = ? WHERE id = 1", (val, now, caller))
        conn.commit()
        conn.close()
        logger.info("pause_buying updated to %s by %s", payload.paused, caller)
        return {
            "status": "OK",
            "pause_buying": payload.paused,
            "message": "New purchases paused. Agents L1-L4 will only analyze market and monitor existing positions." if payload.paused else "New purchases resumed. Full pipeline operational."
        }
    except Exception as e:
        logger.error("Failed to update pause_buying: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update pause buying status: {str(e)}"
        )


class RetentionCleanupRequest(BaseModel):
    deliberations_retention_days: Optional[int] = Field(default=None, ge=1, le=365)
    cycles_retention_days: Optional[int] = Field(default=None, ge=1, le=365)
    keep_order_linked_deliberations: Optional[bool] = None
    prune_backup_files: Optional[bool] = None
    run_vacuum: bool = True


@router.get("/retention/status")
def get_retention_status(caller: str = Depends(authenticate_request)):
    """Returns current data retention policy, row counts, and DB/backup storage sizes."""
    try:
        pipeline = get_agent_pipeline()
        return pipeline.get_retention_status()
    except Exception as e:
        logger.error("Error reading retention status: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to read retention status: {str(e)}",
        )


@router.post("/retention/preview")
def preview_retention_cleanup(
    payload: Optional[RetentionCleanupRequest] = None,
    caller: str = Depends(authenticate_request),
):
    """Dry-run preview of rows and backup files eligible for retention cleanup."""
    try:
        pipeline = get_agent_pipeline()
        overrides = payload.model_dump(exclude_none=True, exclude={"run_vacuum"}) if payload else None
        return pipeline.preview_retention_cleanup(overrides=overrides)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error("Error previewing retention cleanup: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to preview retention cleanup: {str(e)}",
        )


@router.post("/retention/run")
def run_retention_cleanup(
    payload: Optional[RetentionCleanupRequest] = None,
    caller: str = Depends(authenticate_request),
):
    """Executes data retention cleanup and controlled VACUUM."""
    try:
        pipeline = get_agent_pipeline()
        overrides = payload.model_dump(exclude_none=True, exclude={"run_vacuum"}) if payload else None
        run_vacuum = payload.run_vacuum if payload is not None else True
        result = pipeline.run_retention_cleanup(overrides=overrides, run_vacuum=run_vacuum)
        logger.info(
            "[Retention] Manual cleanup by %s: deleted deliberations=%d cycles=%d backups=%d vacuum=%s",
            caller,
            result["deleted"]["deliberations"],
            result["deleted"]["cycles"],
            result["deleted"]["backup_files"],
            result["vacuum_status"],
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error("Error executing retention cleanup: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to run retention cleanup: {str(e)}",
        )


class RetrospectiveGenerateRequest(BaseModel):
    trade_date: Optional[str] = Field(
        default=None,
        description="Optional US/Eastern trade date (YYYY-MM-DD). Defaults to today in America/New_York."
    )


@router.get("/retrospectives")
def list_retrospectives(
    limit: int = Query(30, ge=1, le=365, description="Maximum number of sessions to return"),
    caller: str = Depends(authenticate_request),
):
    """Lists stored post-session retrospectives newest first."""
    try:
        pipeline = get_agent_pipeline()
        items = pipeline.list_session_retrospectives(limit=limit)
        return {"retrospectives": items, "total": len(items)}
    except Exception as e:
        logger.error("Error listing retrospectives: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to list retrospectives: {str(e)}",
        )


@router.post("/retrospectives/generate")
def generate_retrospective(
    payload: Optional[RetrospectiveGenerateRequest] = None,
    caller: str = Depends(authenticate_request),
):
    """Generates and stores a session retrospective on demand for a given NY trade date."""
    try:
        pipeline = get_agent_pipeline()
        trade_date = payload.trade_date if payload else None
        record = pipeline.generate_session_retrospective(trade_date=trade_date)
        logger.info(
            "[Retrospective] Generated %s by %s: orders=%d net=$%.2f fee_drag=%.2f%%",
            record["trade_date"],
            caller,
            record["orders_count"],
            record["net_pnl"],
            record["fee_drag_pct"],
        )
        return record
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error("Error generating retrospective: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate retrospective: {str(e)}",
        )


@router.get("/retrospectives/{trade_date}")
def get_retrospective_detail(
    trade_date: str,
    caller: str = Depends(authenticate_request),
):
    """Returns full retrospective detail (summary, per-ticker, orders, anomalies, markdown) for trade_date."""
    try:
        pipeline = get_agent_pipeline()
        record = pipeline.get_session_retrospective(trade_date)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No retrospective found for trade_date '{trade_date}'.",
            )
        return record
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error fetching retrospective %s: %s", trade_date, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch retrospective: {str(e)}",
        )


