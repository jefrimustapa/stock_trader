"""Authenticated FastAPI routes for read-only backtest runs and K-line cache status (Phase 2)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator

from ..backtest_engine import BacktestConfig
from ..backtest_store import (
    BacktestQueueFullError,
    BacktestStorageConfigError,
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
    interval: Optional[str] = Field(None, description="K-line interval: 1m, 5m, 15m, or day (omit in full_system DAY for live-like auto selection)")
    entry_start: Optional[str] = Field(None, description="Optional naive NY entry start (HH:MM:SS)")
    entry_cutoff: Optional[str] = Field(None, description="Optional naive NY entry cutoff (HH:MM:SS)")
    eod_cutoff: str = Field("15:50:00", description="DAY EOD cutoff time (HH:MM:SS NY)")
    min_rvol: Optional[float] = Field(None, ge=0.0, description="Optional minimum rvol_15m filter")
    max_rvol: Optional[float] = Field(None, ge=0.1, le=100.0, description="Optional maximum RVOL filter (0.1-100.0)")
    min_price: Optional[float] = Field(None, ge=5.0, le=10_000.0, description="Optional minimum price filter ($5-$10000, Rule 4 floor)")
    min_volume: Optional[float] = Field(None, ge=50_000.0, le=1_000_000_000.0, description="Optional minimum average daily volume filter (50k-1B)")
    max_candidates_per_lane: Optional[int] = Field(None, ge=1, le=20, description="Optional dual-lane Stage 3 K-line cap per lane (1-20)")
    sl_pct: float = Field(0.02, gt=0.0, lt=1.0, description="Fallback stop-loss fraction (0 < x < 1)")
    tp_pct: float = Field(0.04, gt=0.0, lt=1.0, description="Fallback take-profit fraction (0 < x < 1)")
    slippage_bps: float = Field(0.0, ge=0.0, lt=10000.0, description="Conservative slippage in bps")
    starting_equity: float = Field(10000.0, gt=0.0, description="Starting equity in USD")
    mode_exit_enforcement_enabled: Optional[bool] = Field(
        None,
        description="Optional override for mode-specific exit rules (DAY 15:50 NY EOD close / SWING overnight hold)",
    )
    allow_scale_in: Optional[bool] = Field(
        None,
        description="Optional override allowing scale-in BUY signals on already held positions",
    )
    max_buying_power: Optional[float] = Field(
        None,
        ge=50.0,
        le=100_000_000.0,
        description="Optional effective capital ceiling override in USD ($50 - $100M)",
    )
    scan_interval_seconds: Optional[int] = Field(
        None,
        ge=60,
        le=3600,
        description="Optional intraday scan interval override in seconds (60-3600)",
    )
    allow_fetch: bool = Field(False, description="Allow live OpenD K-line fetch on cache miss")
    max_new_fetches: Optional[int] = Field(None, ge=0, description="Optional maximum new OpenD K-line fetches (None = unlimited)")
    engine_mode: Literal["replay", "full_system"] = Field("replay", description="Backtest engine mode: replay or full_system")
    data_provider: Literal["moomoo_subscribed"] = Field("moomoo_subscribed", description="Full system K-line provider: moomoo_subscribed (Moomoo OpenD only)")
    decision_engine: Literal["rule_based", "llm"] = Field("rule_based", description="Full system decision engine: rule_based or llm")
    include_news: bool = Field(True, description="Fetch point-in-time historical news (strict <= cutoff)")
    symbols: Optional[List[str]] = Field(None, max_length=20, description="Optional ticker list override (max 20)")

    @field_validator(
        "max_candidates_per_lane",
        "max_new_fetches",
        "scan_interval_seconds",
        "max_buying_power",
        "min_rvol",
        "max_rvol",
        "min_price",
        "min_volume",
        mode="before",
    )
    @classmethod
    def _reject_bool_nums(cls, v: Any) -> Any:
        if isinstance(v, bool):
            raise ValueError("Boolean values are not allowed for numeric fields")
        return v

    @field_validator("mode_exit_enforcement_enabled", "allow_scale_in", mode="before")
    @classmethod
    def _require_strict_bool(cls, v: Any) -> Any:
        if v is not None and not isinstance(v, bool):
            raise ValueError("Value must be a strict boolean (true/false) or null")
        return v


@router.post("/run", status_code=status.HTTP_202_ACCEPTED)
def start_backtest_run(
    req: BacktestRunRequest,
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Queue an asynchronous read-only backtest run and return 202 with its run_id."""
    try:
        # Preserve None for full_system so run_full_system_backtest resolves against effective live mode
        # and populates meta.interval_fallback_reason accurately.
        effective_req_interval = req.interval
        if req.engine_mode != "full_system" and (
            effective_req_interval is None or not str(effective_req_interval).strip()
        ):
            effective_req_interval = "day" if str(req.trading_mode or "").upper() == "SWING" else "5m"
        cfg = BacktestConfig(
            from_date=req.from_date,
            to_date=req.to_date,
            source=req.source,
            trading_mode=req.trading_mode,
            interval=effective_req_interval,
            entry_start=req.entry_start,
            entry_cutoff=req.entry_cutoff,
            eod_cutoff=req.eod_cutoff,
            min_rvol=req.min_rvol,
            max_rvol=req.max_rvol,
            min_price=req.min_price,
            min_volume=req.min_volume,
            max_candidates_per_lane=req.max_candidates_per_lane,
            sl_pct=req.sl_pct,
            tp_pct=req.tp_pct,
            slippage_bps=req.slippage_bps,
            starting_equity=req.starting_equity,
            mode_exit_enforcement_enabled=req.mode_exit_enforcement_enabled,
            allow_scale_in=req.allow_scale_in,
            max_buying_power=req.max_buying_power,
            scan_interval_seconds=req.scan_interval_seconds,
            defer_default_window_check=(req.engine_mode == "full_system"),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    try:
        store = _get_store_safe()
        # Cross-check effective min_rvol <= max_rvol and interval constraints for full_system.
        if req.engine_mode == "full_system":
            from ..backtest_simulator import load_active_screener_config, resolve_effective_base_interval
            from ..config import BridgeConfig

            sibling_screener = store.source_db_path.parent / "screener_config.sqlite"
            scr_db_path = (
                sibling_screener
                if sibling_screener.exists()
                else (BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite")
            )
            scr_cfg = load_active_screener_config(scr_db_path)
            eff_mode_check = str(req.trading_mode or "ALL").strip().upper()
            if eff_mode_check == "ALL":
                eff_mode_check = str(scr_cfg.get("trading_mode") or "DAY").strip().upper()
            # Pre-flight validation: fail closed with HTTP 422 on invalid DAY/day or unsupported range requests.
            resolve_effective_base_interval(
                eff_mode_check, req.data_provider, req.from_date, req.interval
            )
            eff_min_rvol = float(req.min_rvol) if req.min_rvol is not None else float(scr_cfg.get("min_rvol") or 0.0)
            eff_max_rvol = float(req.max_rvol) if req.max_rvol is not None else scr_cfg.get("max_rvol")
            if eff_max_rvol is not None and eff_min_rvol > eff_max_rvol:
                raise HTTPException(
                    status_code=422,
                    detail=f"Effective min_rvol ({eff_min_rvol}) exceeds effective max_rvol ({eff_max_rvol})",
                )
            if eff_mode_check == "DAY":
                eff_entry_start = (
                    cfg.entry_start
                    if cfg.entry_start is not None
                    else BridgeConfig._parse_entry_time_ny(scr_cfg.get("entry_start"), "entry_start", "09:45:00")
                )
                eff_entry_cutoff = (
                    cfg.entry_cutoff
                    if cfg.entry_cutoff is not None
                    else BridgeConfig._parse_entry_time_ny(scr_cfg.get("entry_cutoff"), "entry_cutoff", "14:45:00")
                )
                if eff_entry_start >= eff_entry_cutoff:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Effective DAY entry_start ({eff_entry_start}) must be < entry_cutoff ({eff_entry_cutoff})",
                    )
                if cfg.eod_cutoff <= eff_entry_start:
                    raise HTTPException(
                        status_code=422,
                        detail=f"eod_cutoff ({cfg.eod_cutoff}) must be > effective DAY entry_start ({eff_entry_start})",
                    )
                if eff_entry_cutoff > cfg.eod_cutoff:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Effective DAY entry_cutoff ({eff_entry_cutoff}) must be <= eod_cutoff ({cfg.eod_cutoff})",
                    )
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


@router.post("/runs/{run_id}/cancel")
def cancel_backtest_run(
    run_id: str,
    caller: str = Depends(authenticate_request),
) -> Dict[str, Any]:
    """Cancel a PENDING run immediately or request cooperative stop for a RUNNING full_system run."""
    store = _get_store_safe()
    res = store.cancel_run(run_id)
    outcome = res.get("outcome")
    if outcome == "NOT_FOUND":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Backtest run '{run_id}' not found",
        )
    if outcome == "UNSUPPORTED_RUNNING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Running legacy replay backtest '{run_id}' cannot be cancelled mid-run",
        )
    if outcome == "NOT_ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Backtest run '{run_id}' is not active (status={res.get('status')})",
        )
    return {
        "run_id": run_id,
        "status": res.get("status"),
        "cancel_requested": bool(res.get("cancel_requested", False)),
        "caller": caller,
    }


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
