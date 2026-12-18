import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..config import BridgeConfig
from ..security import authenticate_request
from ..moomoo_client import get_moomoo_client

router = APIRouter(tags=["Health & Monitoring"])


def _check_sqlite_health(db_path: Path) -> bool:
    """Verify SQLite DB directory/file is readable via SELECT 1."""
    if not db_path.exists():
        return True
    try:
        conn = sqlite3.connect(str(db_path), timeout=2.0)
        conn.execute("SELECT 1").fetchone()
        conn.close()
        return True
    except Exception:
        return False


def _compute_age_seconds(iso_ts: Optional[str]) -> Optional[float]:
    """Return age in seconds from an ISO-8601 timestamp, or None if invalid."""
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, round((datetime.now(timezone.utc) - dt).total_seconds(), 1))
    except Exception:
        return None


@router.get("/health")
def get_health(request: Request):
    """Health probe checking readiness, SQLite DBs, background tasks, and PAPERCLIP_API_KEY."""
    warnings: List[str] = []
    ready = getattr(request.app.state, "ready", True)
    db_ok = _check_sqlite_health(BridgeConfig.AGENT_ACTIVITY_DB)

    bg_tasks = getattr(request.app.state, "background_tasks", None) or {}
    dead_tasks = [
        name
        for name, task in bg_tasks.items()
        if hasattr(task, "done") and task.done() and not (hasattr(task, "cancelled") and task.cancelled())
    ]

    paperclip_key_ok = bool(BridgeConfig.PAPERCLIP_API_KEY and BridgeConfig.PAPERCLIP_API_KEY.strip())
    if not paperclip_key_ok:
        warnings.append("PAPERCLIP_API_KEY_missing")

    checks: Dict[str, Any] = {
        "ready": bool(ready),
        "db_ok": db_ok,
        "paperclip_api_key_configured": paperclip_key_ok,
        "dead_background_tasks": dead_tasks,
    }

    if not ready or not db_ok or dead_tasks:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "service": "mcp-bridge",
                "checks": checks,
                "warnings": warnings,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )

    overall_status = "degraded" if warnings else "healthy"
    return {
        "status": overall_status,
        "service": "mcp-bridge",
        "checks": checks,
        "warnings": warnings,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/status")
def get_status(caller: str = Depends(authenticate_request)):
    """
    Status probe reporting circuit breaker, sentinel states, Paperclip readiness,
    watchlist freshness, and live OpenD connection & account info.
    """
    moomoo_client = get_moomoo_client()
    account_info: Dict[str, Any] = {
        "status": "disconnected",
        "env": BridgeConfig.MOOMOO_TRD_ENV,
        "account_id": "N/A",
        "cash_balance": None,
        "total_equity": None,
        "buying_power": None,
    }
    try:
        moomoo_client.connect()
        fetched = moomoo_client.get_account_info(probe=False)
        if isinstance(fetched, dict):
            account_info.update(fetched)
    except Exception as e:
        account_info["error_message"] = str(e)

    sentinel_info: Dict[str, Any] = {}
    if BridgeConfig.SENTINEL_STATUS_PATH.exists():
        try:
            with open(BridgeConfig.SENTINEL_STATUS_PATH, "r", encoding="utf-8") as f:
                sentinel_info = json.load(f)
        except Exception:
            sentinel_info = {"error": "Failed reading sentinel status file"}

    sentinel_age = _compute_age_seconds(sentinel_info.get("timestamp") if isinstance(sentinel_info, dict) else None)
    sentinel_stale = sentinel_age is not None and sentinel_age > 30.0

    watchlist_gen_at: Optional[str] = None
    if BridgeConfig.WATCHLIST_PATH.exists():
        try:
            w_data = json.loads(BridgeConfig.WATCHLIST_PATH.read_text(encoding="utf-8"))
            watchlist_gen_at = w_data.get("generated_at")
        except Exception:
            pass
    watchlist_age = _compute_age_seconds(watchlist_gen_at)

    recent_dispatch_failures = 0
    if BridgeConfig.AGENT_ACTIVITY_DB.exists():
        try:
            conn = sqlite3.connect(str(BridgeConfig.AGENT_ACTIVITY_DB), timeout=2.0)
            row = conn.execute(
                "SELECT COUNT(*) FROM simulation_cycles WHERE status = 'DISPATCH_FAILED' AND created_at >= datetime('now', '-1 hour')"
            ).fetchone()
            conn.close()
            recent_dispatch_failures = int(row[0]) if row else 0
        except Exception:
            pass

    market_status = {
        "raw_state": "UNAVAILABLE",
        "label": "Unavailable",
        "category": "unavailable",
        "is_open": False,
        "source": "moomoo_opend",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        fetched_market_status = moomoo_client.get_us_market_status()
        if isinstance(fetched_market_status, dict):
            market_status = fetched_market_status
    except Exception:
        pass

    return {
        "service": "mcp-bridge",
        "caller": caller,
        "environment": account_info.get("env", BridgeConfig.MOOMOO_TRD_ENV),
        "trd_env": account_info.get("env", BridgeConfig.MOOMOO_TRD_ENV),
        "trading_mode": BridgeConfig.get_trading_mode(),
        "trading_enabled": BridgeConfig.get_trading_enabled(),
        "paperclip_configured": bool(BridgeConfig.PAPERCLIP_API_KEY and BridgeConfig.PAPERCLIP_API_KEY.strip()),
        "paperclip_api_url": BridgeConfig.PAPERCLIP_API_URL,
        "recent_dispatch_failures": recent_dispatch_failures,
        "opend_target": f"{BridgeConfig.OPEND_HOST}:{BridgeConfig.OPEND_PORT}",
        "opend_status": account_info.get("status", "disconnected"),
        "account_id": account_info.get("account_id", "N/A"),
        "cash_balance": account_info.get("cash_balance"),
        "total_equity": account_info.get("total_equity"),
        "buying_power": account_info.get("buying_power"),
        "account_info": account_info,
        "market_status": market_status,
        "sentinel": sentinel_info,
        "sentinel_age_seconds": sentinel_age,
        "sentinel_stale": sentinel_stale,
        "watchlist_generated_at": watchlist_gen_at,
        "watchlist_age_seconds": watchlist_age,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@router.get("/metrics")
def get_metrics(caller: str = Depends(authenticate_request)):
    """Reports metrics for downstream agent observability."""
    return {
        "uptime_ok": True,
        "quota_tracker_attached": True,
        "caller": caller
    }


@router.get("/api/v1/screener/moomoo-quota")
def get_moomoo_quota(caller: str = Depends(authenticate_request)):
    """
    Returns real 30-day K-line quota from Moomoo OpenAPI (OpenQuoteContext).
    Strict fail-closed semantics:
    - If OpenD is disconnected or unauthenticated, returns status UNAVAILABLE and null quotas.
    """
    moomoo_client = get_moomoo_client()
    quota_res = moomoo_client.get_kline_quota()
    quota_res["caller"] = caller
    quota_res["timestamp"] = datetime.now(timezone.utc).isoformat()
    return quota_res

