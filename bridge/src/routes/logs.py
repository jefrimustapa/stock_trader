"""
Container Logs Management API Route (HOM-408 / Issue #36)
Queries Docker Engine API over Unix socket (/var/run/docker.sock) to fetch runtime logs
for system containers with secret sanitization, log level filtering, and keyword search.
"""

import http.client
import json
import logging
import os
import re
import socket
import struct
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..config import BridgeConfig
from ..opend_manager import UnixSocketHTTPConnection
from ..security import authenticate_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/system", tags=["System & Container Logs"])

# Whitelisted stock trader service mapping
CONTAINER_MAP: Dict[str, str] = {
    "bridge": "stock_mcp_bridge",
    "stock_mcp_bridge": "stock_mcp_bridge",
    "daemon": "stock_screener_daemon",
    "screener": "stock_screener_daemon",
    "stock_screener_daemon": "stock_screener_daemon",
    "dashboard": "stock_trading_dashboard",
    "stock_trading_dashboard": "stock_trading_dashboard",
    "dashboard_beta": "stock_trading_dashboard_beta",
    "stock_trading_dashboard_beta": "stock_trading_dashboard_beta",
    "opend": "stock_moomoo_opend",
    "moomoo_opend": "stock_moomoo_opend",
    "stock_moomoo_opend": "stock_moomoo_opend",
}

AVAILABLE_SERVICES = [
    {
        "id": "bridge",
        "container_name": "stock_mcp_bridge",
        "label": "Bridge",
        "description": "L1-L4 Agent Pipeline & Sentinel",
    },
    {
        "id": "daemon",
        "container_name": "stock_screener_daemon",
        "label": "Screener Daemon",
        "description": "L0 Cloud Screener Daemon",
    },
    {
        "id": "dashboard",
        "container_name": "stock_trading_dashboard",
        "label": "Trading Dashboard",
        "description": "Web & API Proxy",
    },
    {
        "id": "opend",
        "container_name": "stock_moomoo_opend",
        "label": "Moomoo OpenD",
        "description": "Broker Gateway",
    },
]


def sanitize_log_text(text: str) -> str:
    """
    Sanitizes sensitive tokens, passwords, and keys from raw log text.
    Replaces credentials with [REDACTED] markers.
    """
    if not text:
        return ""

    # 1. Direct environment secrets replacement
    env_secrets = [
        BridgeConfig.BRIDGE_SERVICE_TOKEN,
        BridgeConfig.PAPERCLIP_BRIDGE_SECRET,
        BridgeConfig.PAPERCLIP_API_KEY,
        os.getenv("PERSONAL_GITHUB_PAT", ""),
        os.getenv("FORWARD_AUTH_SECRET", ""),
        os.getenv("MOOMOO_LOGIN_PWD_MD5", ""),
        os.getenv("MOOMOO_LOGIN_ACCOUNT", ""),
    ]
    for s in env_secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "[REDACTED_SECRET]")

    # 2. Bearer tokens
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9_\-\.]{8,}", r"\1[REDACTED_TOKEN]", text)

    # 3. JWT string patterns (eyJ...)
    text = re.sub(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]*", "[REDACTED_JWT]", text)

    # 4. JSON password / secret fields
    text = re.sub(
        r'(?i)("?(?:password|pwd|secret|api_key|token|pat|auth_token)"?\s*[:=]\s*["\'])(?:(?!\1).)+?(["\'])',
        r"\1[REDACTED]\2",
        text,
    )

    # 5. Key-value credentials (e.g. password=XYZ)
    text = re.sub(r"(?i)(password|pwd|token|secret|pat)=[^&\s]+", r"\1=[REDACTED]", text)

    # Strip ANSI escape codes
    ansi_escape = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
    text = ansi_escape.sub("", text)

    return text


def detect_log_level(line: str) -> str:
    """Detects standard log level from line text."""
    upper = line.upper()
    if any(k in upper for k in ["[ERROR]", "ERROR:", "LEVEL=ERROR", "CRITICAL", "EXCEPTION", "FATAL"]):
        return "ERROR"
    if any(k in upper for k in ["[WARN]", "[WARNING]", "WARN:", "WARNING:", "LEVEL=WARN"]):
        return "WARN"
    if any(k in upper for k in ["[DEBUG]", "DEBUG:", "LEVEL=DEBUG", "TRACE"]):
        return "DEBUG"
    if any(k in upper for k in ["[INFO]", "INFO:", "LEVEL=INFO"]):
        return "INFO"
    return "INFO"


def demux_docker_stream(raw_data: bytes) -> List[Dict[str, Any]]:
    """
    Demultiplexes Docker Engine API multiplexed stdout/stderr stream.
    Each frame has an 8-byte header:
    - Byte 0: stream type (0 = stdin, 1 = stdout, 2 = stderr)
    - Bytes 1-3: zeros
    - Bytes 4-7: 32-bit big-endian payload length
    """
    records: List[Dict[str, Any]] = []
    idx = 0
    total = len(raw_data)

    while idx < total:
        if idx + 8 <= total and raw_data[idx] in (0, 1, 2) and raw_data[idx + 1 : idx + 4] == b"\x00\x00\x00":
            stream_code = raw_data[idx]
            stream_name = "stderr" if stream_code == 2 else "stdout"
            frame_len = struct.unpack(">I", raw_data[idx + 4 : idx + 8])[0]
            idx += 8
            payload = raw_data[idx : idx + frame_len].decode("utf-8", errors="replace")
            idx += frame_len

            # Split payload lines if multiline frame
            for line in payload.splitlines():
                if line.strip():
                    records.append({"stream": stream_name, "raw": line})
        else:
            # Fallback for non-multiplexed raw stream (e.g. TTY enabled containers)
            remaining = raw_data[idx:].decode("utf-8", errors="replace")
            for line in remaining.splitlines():
                if line.strip():
                    records.append({"stream": "stdout", "raw": line})
            break

    return records


AGENT_TIER_REGEXES: Dict[str, re.Pattern] = {
    "dispatcher": re.compile(r"\[Dispatcher\]", re.IGNORECASE),
    "tariq": re.compile(r"\[Tariq\]", re.IGNORECASE),
    "nawwar": re.compile(r"\[Nawwar\]", re.IGNORECASE),
    "haziq": re.compile(r"\[Haziq\]", re.IGNORECASE),
    "danial": re.compile(r"(?:\[Danial\]|\bAudit Danial\b)", re.IGNORECASE),
    "bridge_order": re.compile(r"(?:\[(?:BridgeL4|Bridge|Order)\]|Order placed)", re.IGNORECASE),
    "exit_sentinel": re.compile(r"(?:\[Exit\s*Sentinel\]|\bEXIT SENTINEL\b)", re.IGNORECASE),
}

_ISO_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$"
)


def parse_iso_timestamp(value: str, param_name: str) -> Tuple[datetime, int]:
    """
    Parses an ISO-8601 / RFC3339 timestamp string into (UTC datetime, epoch nanoseconds).
    Supports up to 9 fractional digits (nanoseconds) and 'Z' or '+/-HH:MM' offsets.
    """
    if not value or not isinstance(value, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO-8601 timestamp for '{param_name}'.",
        )
    raw = value.strip()
    m = _ISO_TS_RE.match(raw)
    if not m:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO-8601 timestamp for '{param_name}': {value}",
        )
    year, month, day, hour, minute, second, frac, tz = m.groups()
    frac_padded = (frac or "").ljust(9, "0")[:9]
    micro = int(frac_padded[:6])
    nano_rem = int(frac_padded[6:9])

    tzinfo = timezone.utc
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        tz_h, tz_m = int(tz[1:3]), int(tz[4:6])
        tzinfo = timezone(timedelta(hours=sign * tz_h, minutes=sign * tz_m))

    try:
        dt = datetime(
            int(year), int(month), int(day),
            int(hour), int(minute), int(second),
            micro, tzinfo=tzinfo,
        ).astimezone(timezone.utc)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid date/time value for '{param_name}': {exc}",
        ) from exc

    epoch_sec = int(dt.timestamp())
    epoch_ns = epoch_sec * 1_000_000_000 + dt.microsecond * 1_000 + nano_rem
    return dt, epoch_ns


def parse_rfc3339_timestamp(line: str) -> tuple[Optional[str], str]:
    """Extracts leading RFC3339 timestamp prepended by Docker when timestamps=true."""
    # Pattern: 2026-11-27T00:22:19.964681288Z <rest of line>
    match = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)\s+(.*)$", line)
    if match:
        return match.group(1), match.group(2)
    return None, line


def matches_agent_tiers(message: str, tiers: List[str]) -> bool:
    """Returns True if message matches any of the requested agent tier IDs."""
    if not tiers:
        return True
    if not message:
        return False
    for tier_id in tiers:
        pattern = AGENT_TIER_REGEXES.get(tier_id)
        if pattern and pattern.search(message):
            return True
    return False


def _build_docker_logs_endpoint(
    container_name: str,
    since_sec: Optional[int],
    until_sec: Optional[int],
) -> str:
    params = ["stdout=true", "stderr=true", "timestamps=true"]
    if since_sec is not None and since_sec > 0:
        params.append(f"since={since_sec}")
    if until_sec is not None and until_sec > 0:
        params.append(f"until={until_sec}")
    return f"/containers/{container_name}/logs?{'&'.join(params)}"


@router.get("/logs")
def get_container_logs(
    container: str = Query("bridge", description="Container identifier or alias (bridge, daemon, dashboard, opend)"),
    start_time: Optional[str] = Query(None, description="ISO-8601 start timestamp (default: now - 7d)"),
    end_time: Optional[str] = Query(None, description="ISO-8601 end timestamp (default: now)"),
    all_time: bool = Query(False, description="Fetch from container start, ignoring start_time"),
    limit: int = Query(300, ge=1, le=2000, description="Max log lines per chunk (1-2000)"),
    before: Optional[str] = Query(None, description="ISO-8601 cursor timestamp for loading older chunks"),
    level: str = Query("ALL", description="Log level filter: ALL, INFO, WARN, ERROR, DEBUG"),
    search: Optional[str] = Query(None, description="Case-insensitive keyword substring filter"),
    agent_tier: Optional[str] = Query(None, description="Comma-separated agent tier IDs for bridge container"),
    caller: str = Depends(authenticate_request),
):
    """
    Fetches sanitized container logs with time-range filtering, server-side
    level/search/agent_tier filtering, and cursor-based pagination.
    """
    norm_container = container.strip().lower()
    target_container_name = CONTAINER_MAP.get(norm_container)

    # Security check: Whitelist check
    if not target_container_name:
        if norm_container in CONTAINER_MAP.values() or norm_container.startswith("hom-408-"):
            target_container_name = norm_container
        else:
            allowed = list(set(CONTAINER_MAP.keys()))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid container '{container}'. Allowed: {', '.join(sorted(allowed))}",
            )

    now_dt = datetime.now(timezone.utc)
    if all_time:
        start_dt = None
        start_ns = None
    elif start_time and start_time.strip():
        start_dt, start_ns = parse_iso_timestamp(start_time, "start_time")
    else:
        start_dt = now_dt - timedelta(days=7)
        start_ns = int(start_dt.timestamp()) * 1_000_000_000 + start_dt.microsecond * 1_000

    if end_time and end_time.strip():
        end_dt, end_ns = parse_iso_timestamp(end_time, "end_time")
    else:
        end_dt = now_dt
        end_ns = int(end_dt.timestamp()) * 1_000_000_000 + end_dt.microsecond * 1_000

    if start_ns is not None and start_ns > end_ns:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="'start_time' must be less than or equal to 'end_time'.",
        )

    before_ns: Optional[int] = None
    if before and before.strip():
        _, before_ns = parse_iso_timestamp(before, "before")

    docker_socket = BridgeConfig.DOCKER_SOCKET_PATH
    if not os.path.exists(docker_socket):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Docker socket '{docker_socket}' is not accessible on host.",
        )

    since_sec = int(start_dt.timestamp()) if start_dt else None
    until_sec = int(end_dt.timestamp()) + 1
    endpoint = _build_docker_logs_endpoint(target_container_name, since_sec, until_sec)

    try:
        conn = UnixSocketHTTPConnection(docker_socket)
        conn.request("GET", endpoint)
        res = conn.getresponse()

        if res.status == 404 and target_container_name == "stock_trading_dashboard":
            conn.close()
            conn = UnixSocketHTTPConnection(docker_socket)
            target_container_name = "stock_trading_dashboard_beta"
            endpoint = _build_docker_logs_endpoint(target_container_name, since_sec, until_sec)
            conn.request("GET", endpoint)
            res = conn.getresponse()

        if res.status != 200:
            err_body = res.read().decode("utf-8", errors="replace")
            conn.close()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Docker Engine returned status {res.status} for container '{target_container_name}': {err_body}",
            )

        raw_data = res.read()
        conn.close()
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to read logs from Docker API: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to communicate with Docker Engine API: {str(e)}",
        )

    # Demux frames and apply all filters server-side before slicing by limit
    stream_records = demux_docker_stream(raw_data)

    norm_level = level.strip().upper()
    search_keyword = search.strip().lower() if search and search.strip() else None
    requested_tiers = [
        t.strip().lower()
        for t in (agent_tier or "").split(",")
        if t.strip()
    ]
    apply_tier_filter = bool(requested_tiers) and target_container_name == "stock_mcp_bridge"

    matching_in_range: List[Tuple[Optional[int], Dict[str, Any]]] = []
    for item in stream_records:
        raw_line = item["raw"]
        ts, msg = parse_rfc3339_timestamp(raw_line)
        ts_ns: Optional[int] = None
        if ts:
            try:
                _, ts_ns = parse_iso_timestamp(ts, "log_timestamp")
            except HTTPException:
                ts_ns = None

        # Precise time-range bounds check
        if ts_ns is not None:
            if start_ns is not None and ts_ns < start_ns:
                continue
            if ts_ns > end_ns:
                continue

        sanitized_msg = sanitize_log_text(msg)
        detected_level = detect_log_level(sanitized_msg)

        # Log level filter
        if norm_level != "ALL":
            if norm_level == "WARN" and detected_level not in ("WARN", "WARNING"):
                continue
            elif norm_level != "WARN" and detected_level != norm_level:
                continue

        # Keyword search filter
        if search_keyword and search_keyword not in sanitized_msg.lower():
            continue

        # Agent tier filter (Bridge container only)
        if apply_tier_filter and not matches_agent_tiers(sanitized_msg, requested_tiers):
            continue

        matching_in_range.append((
            ts_ns,
            {
                "timestamp": ts,
                "level": detected_level,
                "stream": item["stream"],
                "message": sanitized_msg,
            },
        ))

    total_matching = len(matching_in_range)

    if before_ns is not None:
        eligible = [
            entry for ts_ns, entry in matching_in_range
            if ts_ns is not None and ts_ns < before_ns
        ]
    else:
        eligible = [entry for _, entry in matching_in_range]

    has_more = len(eligible) > limit
    sliced_logs = eligible[-limit:] if limit > 0 else []
    next_cursor = sliced_logs[0]["timestamp"] if (has_more and sliced_logs) else None

    return {
        "container": target_container_name,
        "service_id": norm_container,
        "total_lines": total_matching,
        "total_matching": total_matching,
        "returned_lines": len(sliced_logs),
        "has_more": has_more,
        "next_cursor": next_cursor,
        "start_time": start_dt.isoformat().replace("+00:00", "Z") if start_dt else None,
        "end_time": end_dt.isoformat().replace("+00:00", "Z"),
        "all_time": all_time,
        "limit": limit,
        "before": before,
        "level_filter": norm_level,
        "search_filter": search,
        "agent_tier_filter": requested_tiers,
        "logs": sliced_logs,
        "available_services": AVAILABLE_SERVICES,
    }


@router.get("/containers")
def list_available_containers(caller: str = Depends(authenticate_request)):
    """
    Returns available containers and their active runtime status via Docker socket.
    """
    docker_socket = BridgeConfig.DOCKER_SOCKET_PATH
    services_with_status = []

    for svc in AVAILABLE_SERVICES:
        c_name = svc["container_name"]
        container_status = "UNKNOWN"
        try:
            if os.path.exists(docker_socket):
                conn = UnixSocketHTTPConnection(docker_socket)
                conn.request("GET", f"/containers/{c_name}/json")
                res = conn.getresponse()
                if res.status == 200:
                    data = json.loads(res.read().decode("utf-8", errors="replace"))
                    container_status = data.get("State", {}).get("Status", "UNKNOWN").upper()
                elif res.status == 404 and svc["id"] == "dashboard":
                    # Check beta container
                    conn.close()
                    conn = UnixSocketHTTPConnection(docker_socket)
                    conn.request("GET", "/containers/stock_trading_dashboard_beta/json")
                    res2 = conn.getresponse()
                    if res2.status == 200:
                        data = json.loads(res2.read().decode("utf-8", errors="replace"))
                        container_status = data.get("State", {}).get("Status", "UNKNOWN").upper()
                        c_name = "stock_trading_dashboard_beta"
                    else:
                        container_status = "NOT_FOUND"
                else:
                    container_status = "NOT_FOUND"
                conn.close()
        except Exception as e:
            logger.warning("Failed to query status for %s: %s", c_name, e)
            container_status = "ERROR"

        services_with_status.append({
            **svc,
            "container_name": c_name,
            "status": container_status,
        })

    return {"services": services_with_status}
