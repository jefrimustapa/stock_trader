"""Authenticated FastAPI routes for read-only backtest runs and K-line cache status (Phase 2)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..backtest_engine import BacktestConfig
from ..backtest_store import (
    BacktestQueueFullError,
    BacktestStorageConfigError,
    MAX_FETCH_LIMIT,
    get_backtest_store,
)
from ..security import authenticate_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/backtest", tags=["Backtest Engine"])


def _get_store_safe():
    try:
        return get_backtest_store()
    except BacktestStorageConfigError as exc:
        logger.error("Backtest storage configuration error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Backtest storage configuration error",
        ) from exc


class BacktestRunRequest(BaseModel):
    from_date: str = Field(..., description="Start NY trade date (YYYY-MM-DD)")
    to_date: str = Field(..., description="End NY trade date (YYYY-MM-DD)")
    source: str = Field("orders", description="Replay source: orders or candidates")
    trading_mode: str = Field("ALL", description="Trading mode filter: ALL, DAY, or SWING")
    interval: str = Field("5m", description="K-line interval: 1m, 5m, 15m, or day")
    entry_start: Optional[str] = Field(None, description="Optional naive NY entry start (HH:MM:SS)")
    entry_cutoff: Optional[str] = Field(None, description="Optional naive NY entry cutoff (HH:MM:SS)")
    eod_cutoff: str = Field("15:50:00", description="DAY EOD cutoff time (HH:MM:SS NY)")
    min_rvol: Optional[float] = Field(None, ge=0.0, description="Optional minimum rvol_15m filter")
    sl_pct: float = Field(0.02, gt=0.0, lt=1.0, description="Fallback stop-loss fraction (0 < x < 1)")
    tp_pct: float = Field(0.04, gt=0.0, lt=1.0, description="Fallback take-profit fraction (0 < x < 1)")
    slippage_bps: float = Field(0.0, ge=0.0, lt=10000.0, description="Conservative slippage in bps")
    default_quantity: int = Field(10, gt=0, description="Default shares for candidate replay")
    starting_equity: float = Field(10000.0, gt=0.0, description="Starting equity in USD")
    allow_fetch: bool = Field(False, description="Allow live OpenD K-line fetch on cache miss")
    max_new_fetches: int = Field(20, ge=0, le=MAX_FETCH_LIMIT, description="Maximum new OpenD K-line fetches")
    engine_mode: Literal["replay", "full_system"] = Field("replay", description="Backtest engine mode: replay or full_system")
    data_provider: Literal["yahoo", "moomoo_subscribed"] = Field("yahoo", description="Full system K-line provider: yahoo or moomoo_subscribed")
    decision_engine: Literal["rule_based", "llm"] = Field("rule_based", description="Full system decision engine: rule_based or llm")
    include_news: bool = Field(False, description="Fetch point-in-time historical news (strict <= cutoff)")
    symbols: Optional[List[str]] = Field(None, max_length=20, description="Optional ticker list override (max 20)")


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
def start_backtest_run(
    req: BacktestRunRequest,
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Queue an asynchronous read-only backtest run and return 202 with its run_id."""
    try:
        cfg = BacktestConfig(
            from_date=req.from_date,
            to_date=req.to_date,
            source=req.source,
            trading_mode=req.trading_mode,
            interval=req.interval,
            entry_start=req.entry_start,
            entry_cutoff=req.entry_cutoff,
            eod_cutoff=req.eod_cutoff,
            min_rvol=req.min_rvol,
            sl_pct=req.sl_pct,
            tp_pct=req.tp_pct,
            slippage_bps=req.slippage_bps,
            default_quantity=req.default_quantity,
            starting_equity=req.starting_equity,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    try:
        store = _get_store_safe()
        return store.submit_run(
            config=cfg,
            allow_fetch=req.allow_fetch,
            max_new_fetches=req.max_new_fetches,
            caller=caller,
            engine_mode=req.engine_mode,
            data_provider=req.data_provider,
            decision_engine=req.decision_engine,
            include_news=req.include_news,
            symbols=req.symbols,
        )
    except BacktestStorageConfigError as exc:
        logger.error("Backtest storage configuration error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Backtest storage configuration error",
        ) from exc
    except BacktestQueueFullError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except RuntimeError as exc:
        logger.error("Backtest executor unavailable: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Backtest executor unavailable",
        ) from exc
    except ValueError as exc:
        logger.error("Backtest configuration/store error: %s", exc)
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc


@router.get("/runs")
def list_backtest_runs(
    limit: int = Query(20, ge=1, le=100, description="Maximum runs to return (1-100)"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """List recent backtest runs with summaries only (excludes full trade lists)."""
    store = _get_store_safe()
    data = store.list_runs(limit=limit, offset=offset)
    data["caller"] = caller
    return data


@router.get("/runs/{run_id}")
def get_backtest_run_detail(
    run_id: str,
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Return full details and result payload for a single backtest run."""
    store = _get_store_safe()
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Backtest run '{run_id}' not found",
        )
    run["viewer"] = caller
    return run


@router.delete("/runs/{run_id}")
def delete_backtest_run(
    run_id: str,
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Delete a completed or failed backtest run. Rejects active PENDING/RUNNING jobs with 409."""
    store = _get_store_safe()
    outcome = store.delete_run(run_id)
    if outcome == "NOT_FOUND":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Backtest run '{run_id}' not found",
        )
    if outcome == "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Backtest run '{run_id}' is currently active and cannot be deleted",
        )
    return {"deleted": True, "run_id": run_id, "caller": caller}


@router.get("/cache-status")
def get_backtest_cache_status(
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Return local K-line cache statistics and live OpenD quota (fail-closed if unavailable)."""
    store = _get_store_safe()
    data = store.cache_status()
    data["caller"] = caller
    return data
