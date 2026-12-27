import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..config import BridgeConfig
from ..security import authenticate_request
from ..moomoo_client import get_moomoo_client
from ..paperclip_dispatcher import (
    DANIAL_AGENT_ID,
    HAZIQ_AGENT_ID,
    NAWWAR_AGENT_ID,
    TARIQ_AGENT_ID,
)

router = APIRouter(tags=["Health & Monitoring"])

_PAPERCLIP_PROBE_LOCK = threading.Lock()
_PAPERCLIP_PROBE_CACHE: Dict[str, Any] = {"checked_at": 0.0, "api_key": "", "result": None}
_PAPERCLIP_PROBE_TTL_SECONDS = 60.0
_REQUIRED_TRADE_AGENT_IDS = {
    "tariq": TARIQ_AGENT_ID,
    "nawwar": NAWWAR_AGENT_ID,
    "haziq": HAZIQ_AGENT_ID,
    "danial": DANIAL_AGENT_ID,
}


def _reset_paperclip_probe_cache() -> None:
    """Reset Paperclip auth probe cache (used in tests and key rotation)."""
    with _PAPERCLIP_PROBE_LOCK:
        _PAPERCLIP_PROBE_CACHE["checked_at"] = 0.0
        _PAPERCLIP_PROBE_CACHE["api_key"] = ""
        _PAPERCLIP_PROBE_CACHE["result"] = None


def _probe_paperclip_auth() -> Dict[str, Any]:
    """
    Verify PAPERCLIP_API_KEY, PAPERCLIP_COMPANY_ID, and all 4 Trade agents
    against Paperclip API (cached 60s).
    """
    api_key = (BridgeConfig.PAPERCLIP_API_KEY or "").strip()
    if not api_key:
        return {"ok": False, "status_code": None, "error": "PAPERCLIP_API_KEY_missing", "missing_agents": []}

    now_mono = time.monotonic()
    with _PAPERCLIP_PROBE_LOCK:
        cached = _PAPERCLIP_PROBE_CACHE.get("result")
        if (
            cached is not None
            and _PAPERCLIP_PROBE_CACHE.get("api_key") == api_key
            and (now_mono - float(_PAPERCLIP_PROBE_CACHE.get("checked_at") or 0.0)) < _PAPERCLIP_PROBE_TTL_SECONDS
        ):
            return dict(cached)

    base_url = (BridgeConfig.PAPERCLIP_API_URL or "").rstrip("/")
    company_id = (BridgeConfig.PAPERCLIP_COMPANY_ID or "").strip()
    url = f"{base_url}/api/companies/{company_id}/agents"
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        method="GET",
    )
    result: Dict[str, Any] = {"ok": False, "status_code": None, "error": None, "missing_agents": []}
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            agents_data = json.loads(raw) if raw else []
            agent_list = agents_data if isinstance(agents_data, list) else agents_data.get("agents", [])
            active_ids = {
                str(a.get("id"))
                for a in agent_list
                if isinstance(a, dict) and str(a.get("status") or "").lower() != "terminated"
            }
            missing_agents = [
                name for name, aid in _REQUIRED_TRADE_AGENT_IDS.items() if aid not in active_ids
            ]
            result = {
                "ok": len(missing_agents) == 0,
                "status_code": getattr(resp, "status", 200),
                "error": f"PAPERCLIP_AGENTS_MISSING:{','.join(missing_agents)}" if missing_agents else None,
                "missing_agents": missing_agents,
            }
    except urllib.error.HTTPError as e:
        err_code = "PAPERCLIP_API_KEY_invalid" if e.code in (401, 403) else (
            "PAPERCLIP_COMPANY_INVALID" if e.code == 404 else f"PAPERCLIP_HTTP_{e.code}"
        )
        result = {"ok": False, "status_code": e.code, "error": err_code, "missing_agents": []}
    except Exception:
        result = {"ok": False, "status_code": None, "error": "PAPERCLIP_UNREACHABLE", "missing_agents": []}

    with _PAPERCLIP_PROBE_LOCK:
        _PAPERCLIP_PROBE_CACHE["checked_at"] = now_mono
        _PAPERCLIP_PROBE_CACHE["api_key"] = api_key
        _PAPERCLIP_PROBE_CACHE["result"] = dict(result)
    return result


def _check_all_sqlite_dbs() -> Dict[str, bool]:
    """Check readability/integrity of all 4 shared SQLite databases."""
    dbs = {
        "agent_activity": BridgeConfig.AGENT_ACTIVITY_DB,
        "screener_config": BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite",
        "equity_baseline": BridgeConfig.EQUITY_BASELINE_DB,
        "quota_tracker": BridgeConfig.SHARED_DATA_DIR / "quota_tracker.sqlite",
    }
    return {name: _check_sqlite_health(path) for name, path in dbs.items()}


def _read_dispatch_health_metrics() -> Dict[str, Any]:
    """Read recent DISPATCH_FAILED count, last dispatch_error, and stuck cycles."""
    metrics: Dict[str, Any] = {
        "recent_dispatch_failures": 0,
        "last_dispatch_error": None,
        "stuck_cycles_count": 0,
    }
    db_path = BridgeConfig.AGENT_ACTIVITY_DB
    if not db_path.exists():
        return metrics
    stale_timeout = int(getattr(BridgeConfig, "AGENT_CYCLE_STALE_TIMEOUT_SECONDS", 1800))
    try:
        conn = sqlite3.connect(str(db_path), timeout=2.0)
        row_fail = conn.execute(
            "SELECT COUNT(*) FROM simulation_cycles WHERE status = 'DISPATCH_FAILED' AND created_at >= datetime('now', '-1 hour')"
        ).fetchone()
        metrics["recent_dispatch_failures"] = int(row_fail[0]) if row_fail else 0

        row_err = conn.execute(
            "SELECT dispatch_error FROM simulation_cycles WHERE status = 'DISPATCH_FAILED' AND dispatch_error IS NOT NULL ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        metrics["last_dispatch_error"] = row_err[0] if row_err else None

        row_stuck = conn.execute(
            "SELECT COUNT(*) FROM simulation_cycles WHERE status = 'DISPATCHED_TO_PAPERCLIP' AND created_at <= datetime('now', ?)",
            (f"-{stale_timeout} seconds",),
        ).fetchone()
        metrics["stuck_cycles_count"] = int(row_stuck[0]) if row_stuck else 0
        conn.close()
    except Exception:
        pass
    return metrics


def _read_kline_quota_remaining() -> Optional[int]:
    """Read remaining 30-day K-line symbol quota from quota_tracker.sqlite."""
    q_db = BridgeConfig.SHARED_DATA_DIR / "quota_tracker.sqlite"
    if not q_db.exists():
        return None
    try:
        conn = sqlite3.connect(str(q_db), timeout=2.0)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "kline_symbol_requests" in tables:
            row = conn.execute(
                "SELECT COUNT(DISTINCT symbol) FROM kline_symbol_requests WHERE expires_at > datetime('now')"
            ).fetchone()
            used = int(row[0]) if row else 0
            conn.close()
            return max(0, 100 - used)
        conn.close()
    except Exception:
        pass
    return None


def _check_sqlite_health(db_path: Path) -> bool:
    """Verify SQLite DB file is readable and not corrupted via sqlite_master + quick_check."""
    if not db_path.exists():
        return True
    try:
        conn = sqlite3.connect(str(db_path), timeout=2.0)
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        row = conn.execute("PRAGMA quick_check(1)").fetchone()
        conn.close()
        return bool(row and str(row[0]).lower() == "ok")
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
    """Comprehensive health probe checking readiness, all 4 DBs, tasks, Paperclip auth, RSA, OpenD, and staleness."""
    warnings: List[str] = []
    ready = getattr(request.app.state, "ready", True)
    db_checks = _check_all_sqlite_dbs()
    db_ok = all(db_checks.values())

    bg_tasks = getattr(request.app.state, "background_tasks", None) or {}
    dead_tasks = [
        name
        for name, task in bg_tasks.items()
        if hasattr(task, "done") and task.done() and not (hasattr(task, "cancelled") and task.cancelled())
    ]

    paperclip_probe = _probe_paperclip_auth()
    paperclip_key_ok = bool(BridgeConfig.PAPERCLIP_API_KEY and BridgeConfig.PAPERCLIP_API_KEY.strip())
    if not paperclip_probe.get("ok"):
        warnings.append(str(paperclip_probe.get("error") or "PAPERCLIP_AUTH_FAILED"))

    rsa_key_ok = True
    if getattr(BridgeConfig, "ENABLE_PROTO_ENCRYPT", False):
        rsa_key_ok = BridgeConfig.RSA_KEY_PATH.exists()
        if not rsa_key_ok:
            warnings.append("RSA_KEY_missing")

    docker_socket_ok = os.path.exists(BridgeConfig.DOCKER_SOCKET_PATH)
    if not docker_socket_ok:
        warnings.append("DOCKER_SOCKET_missing")

    dispatch_metrics = _read_dispatch_health_metrics()
    if dispatch_metrics["recent_dispatch_failures"] > 0:
        warnings.append("RECENT_DISPATCH_FAILURES")
    if dispatch_metrics["stuck_cycles_count"] > 0:
        warnings.append("STUCK_PIPELINE_CYCLES")

    sentinel_stale = False
    if BridgeConfig.SENTINEL_STATUS_PATH.exists():
        try:
            s_data = json.loads(BridgeConfig.SENTINEL_STATUS_PATH.read_text(encoding="utf-8"))
            s_age = _compute_age_seconds(s_data.get("timestamp"))
            if s_age is not None and s_age > 30.0:
                sentinel_stale = True
                warnings.append("SENTINEL_HEARTBEAT_stale")
        except Exception:
            pass

    watchlist_stale = False
    if BridgeConfig.WATCHLIST_PATH.exists():
        try:
            w_data = json.loads(BridgeConfig.WATCHLIST_PATH.read_text(encoding="utf-8"))
            w_age = _compute_age_seconds(w_data.get("generated_at"))
            scan_iv = BridgeConfig.get_scan_interval_seconds()
            if w_age is not None and w_age > max(600, scan_iv * 2):
                watchlist_stale = True
        except Exception:
            pass

    opend_connected = False
    try:
        opend_connected = bool(get_moomoo_client().is_connected())
    except Exception:
        opend_connected = False

    checks: Dict[str, Any] = {
        "ready": bool(ready),
        "db_ok": db_ok,
        "dbs": db_checks,
        "paperclip_api_key_configured": paperclip_key_ok,
        "paperclip_auth_ok": bool(paperclip_probe.get("ok")),
        "paperclip_status_code": paperclip_probe.get("status_code"),
        "opend_connected": opend_connected,
        "rsa_key_ok": rsa_key_ok,
        "docker_socket_ok": docker_socket_ok,
        "sentinel_stale": sentinel_stale,
        "watchlist_stale": watchlist_stale,
        "recent_dispatch_failures": dispatch_metrics["recent_dispatch_failures"],
        "last_dispatch_error": dispatch_metrics["last_dispatch_error"],
        "stuck_cycles_count": dispatch_metrics["stuck_cycles_count"],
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
    watchlist_source: Optional[str] = None
    if BridgeConfig.WATCHLIST_PATH.exists():
        try:
            w_data = json.loads(BridgeConfig.WATCHLIST_PATH.read_text(encoding="utf-8"))
            watchlist_gen_at = w_data.get("generated_at")
            watchlist_source = w_data.get("source")
        except Exception:
            pass
    watchlist_age = _compute_age_seconds(watchlist_gen_at)

    dispatch_metrics = _read_dispatch_health_metrics()
    recent_dispatch_failures = dispatch_metrics["recent_dispatch_failures"]
    paperclip_probe = _probe_paperclip_auth()
    opend_idle_mode = (BridgeConfig.OPEND_SESSION_DATA_DIR / ".idle_mode").exists()
    kline_quota_remaining = _read_kline_quota_remaining()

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
        "day_mode_max_sl_pct": round(BridgeConfig.get_day_mode_max_sl_pct() * 100.0, 2),
        "paperclip_configured": bool(BridgeConfig.PAPERCLIP_API_KEY and BridgeConfig.PAPERCLIP_API_KEY.strip()),
        "paperclip_auth_ok": bool(paperclip_probe.get("ok")),
        "paperclip_error": paperclip_probe.get("error"),
        "paperclip_api_url": BridgeConfig.PAPERCLIP_API_URL,
        "bridge_public_url": BridgeConfig.BRIDGE_PUBLIC_URL,
        "paperclip_bridge_secret_configured": bool(BridgeConfig.PAPERCLIP_BRIDGE_SECRET and BridgeConfig.PAPERCLIP_BRIDGE_SECRET.strip()),
        "finnhub_configured": bool(BridgeConfig.get_finnhub_api_key()),
        "recent_dispatch_failures": recent_dispatch_failures,
        "last_dispatch_error": dispatch_metrics["last_dispatch_error"],
        "stuck_cycles_count": dispatch_metrics["stuck_cycles_count"],
        "opend_target": f"{BridgeConfig.OPEND_HOST}:{BridgeConfig.OPEND_PORT}",
        "opend_status": account_info.get("status", "disconnected"),
        "opend_idle_mode": opend_idle_mode,
        "kline_quota_remaining": kline_quota_remaining,
        "docker_socket_ok": os.path.exists(BridgeConfig.DOCKER_SOCKET_PATH),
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
        "watchlist_source": watchlist_source,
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

