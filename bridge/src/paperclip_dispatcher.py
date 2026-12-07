"""
Paperclip Agent Dispatcher Module (HOM-317 / HOM-392)
Orchestrates wake chain across Paperclip-registered AI agents:
- L1 Tariq (Technical) & L1 Nawwar (Sentiment) triggered in parallel on-demand.
- Dispatcher aggregates L1 scores (S_tech & S_sent) and wakes L2 Haziq (Trader) once per batch.
- L2 Haziq finalizes position sizing & Stop Loss/Take Profit, then wakes L3 Danial (Risk Gatekeeper).
- L3 Danial executes audit of 10 Hard Rules and relays order to Moomoo OpenD Paper Trading.

Pure On-Demand:
- No artificial cooldown timer.
- In-flight concurrency lock to safely reject overlapping duplicate triggers.
"""

import json
import logging
import os
import threading
import urllib.request
import urllib.error
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

# Registered Paperclip agent IDs (HOM-317)
TARIQ_AGENT_ID = "9c686b86-0a97-46ae-9705-edb8840a5440"   # L1 Technical (gemini-4-hydrogen-medium)
NAWWAR_AGENT_ID = "82e5a99e-368c-4f5f-b18d-b5ecaafbc40f"  # L1 Sentiment (gemini-3.8-flash-medium)
HAZIQ_AGENT_ID = "612c7171-d5f1-405b-9be3-aca66e24b7db"   # L2 Trader / Portfolio Lead (gemini-4-hydrogen-medium)
DANIAL_AGENT_ID = "bcbd0bd4-b10b-4000-b0a7-c21fc6147336"  # L3 Risk Gatekeeper (gemini-3.8-flash-medium)

AGENT_REGISTRY: Dict[str, Dict[str, str]] = {
    "tariq": {"agent_id": TARIQ_AGENT_ID, "name": "Tariq", "role": "L1 Technical"},
    "nawwar": {"agent_id": NAWWAR_AGENT_ID, "name": "Nawwar", "role": "L1 Sentiment"},
    "haziq": {"agent_id": HAZIQ_AGENT_ID, "name": "Haziq", "role": "L2 Trader"},
    "danial": {"agent_id": DANIAL_AGENT_ID, "name": "Danial", "role": "L3 Risk Gatekeeper"},
}
AGENT_ID_TO_KEY: Dict[str, str] = {v["agent_id"]: k for k, v in AGENT_REGISTRY.items()}
ACTIVE_REMOTE_STATUSES = {"running", "queued"}


def _extract_http_error_detail(err_body: str, max_len: int = 200) -> str:
    """Extracts a concise error detail string from a Paperclip HTTP error body."""
    raw = (err_body or "").strip()
    if not raw:
        return ""
    detail = raw
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            for key in ("error", "detail", "message"):
                val = parsed.get(key)
                if isinstance(val, str) and val.strip():
                    detail = val.strip()
                    break
    except (ValueError, TypeError):
        pass
    detail = " ".join(detail.split())
    if len(detail) > max_len:
        return detail[: max_len - 3] + "..."
    return detail


class PaperclipDispatcher:
    """
    Manages on-demand heartbeat/wake triggers and deliberative pipeline handoffs
    between Paperclip agents Tariq, Nawwar, Haziq, and Danial.
    Pure on-demand execution: triggers immediately without cooldown timer.
    Enforces in-flight concurrency lock to safely reject overlapping duplicate triggers.
    """

    def __init__(self, api_url: Optional[str] = None, api_key: Optional[str] = None):
        if api_url is None:
            try:
                from .config import BridgeConfig
                api_url = getattr(BridgeConfig, "PAPERCLIP_API_URL", None)
            except Exception:
                api_url = None
        if api_key is None:
            try:
                from .config import BridgeConfig
                api_key = getattr(BridgeConfig, "PAPERCLIP_API_KEY", None)
            except Exception:
                api_key = None

        self.api_url = (api_url if api_url is not None and api_url != "" else os.environ.get("PAPERCLIP_API_URL", "https://crew.julietmike.net")).rstrip("/")
        self.api_key = os.environ.get("PAPERCLIP_API_KEY", "") if api_key is None else api_key
        self.run_id = os.environ.get("PAPERCLIP_RUN_ID", "")
        self._in_flight_agents: Set[str] = set()
        self._lock = threading.Lock()
        self._is_running: bool = False
        self._agent_states: Dict[str, Dict[str, Any]] = {
            key: {
                "key": key,
                "agent_id": meta["agent_id"],
                "name": meta["name"],
                "role": meta["role"],
                "status": "idle",
                "paperclip_status": "unknown",
                "last_updated_at": None,
                "last_cycle_id": None,
                "reason": "Idle",
            }
            for key, meta in AGENT_REGISTRY.items()
        }

    def update_agent_state(
        self,
        agent_key_or_id: str,
        status: str,
        reason: Optional[str] = None,
        cycle_id: Optional[str] = None,
        paperclip_status: Optional[str] = None,
    ) -> None:
        """Updates tracked runtime status for a registered Paperclip agent."""
        key = AGENT_ID_TO_KEY.get(agent_key_or_id, str(agent_key_or_id).lower())
        with self._lock:
            if key not in self._agent_states:
                return
            entry = self._agent_states[key]
            entry["status"] = status
            entry["last_updated_at"] = datetime.now(timezone.utc).isoformat()
            if reason is not None:
                entry["reason"] = reason
            if cycle_id is not None:
                entry["last_cycle_id"] = cycle_id
            if paperclip_status is not None:
                entry["paperclip_status"] = paperclip_status

    def get_agent_status(self, agent_id: str, timeout: float = 4.0) -> Dict[str, Any]:
        """Queries Paperclip GET /api/agents/:agentId for live agent run state."""
        if not self.api_key:
            return {"status": "unknown", "agent_id": agent_id, "reason": "No API key"}
        url = f"{self.api_url}/api/agents/{agent_id}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        if self.run_id:
            headers["X-Paperclip-Run-Id"] = self.run_id
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                data = json.loads(raw) if raw else {}
                remote_status = str(data.get("status") or "unknown").strip().lower()
                return {
                    "status": remote_status,
                    "agent_id": agent_id,
                    "name": data.get("name"),
                    "last_heartbeat_at": data.get("lastHeartbeatAt"),
                }
        except Exception as e:
            logger.warning("[Dispatcher] Failed to query Paperclip status for agent %s: %s", agent_id, e)
            return {"status": "unknown", "agent_id": agent_id, "error": str(e)}

    def get_agent_states(self, refresh_remote: bool = False) -> Dict[str, Dict[str, Any]]:
        """Returns a snapshot of per-agent Paperclip statuses, optionally refreshing live state."""
        if refresh_remote and self.api_key:
            for key, meta in AGENT_REGISTRY.items():
                remote = self.get_agent_status(meta["agent_id"], timeout=2.5)
                remote_status = remote.get("status", "unknown")
                if remote_status != "unknown":
                    with self._lock:
                        cur = self._agent_states[key]
                        cur["paperclip_status"] = remote_status
                        if remote_status in ACTIVE_REMOTE_STATUSES and cur["status"] not in ("skipped_running", "triggered"):
                            cur["status"] = "analyzing"
                            cur["reason"] = f"Paperclip agent {remote_status}"
                        elif remote_status == "idle" and cur["status"] in ("analyzing", "triggered"):
                            cur["status"] = "idle"
                            cur["reason"] = "Idle"
        with self._lock:
            return {k: dict(v) for k, v in self._agent_states.items()}

    def _skip_if_remote_active(self, agent_id: str, cycle_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Checks Paperclip remote status and returns SKIPPED_RUNNING dict if agent is running or queued."""
        if not self.api_key:
            return None
        remote_info = self.get_agent_status(agent_id)
        remote_status = remote_info.get("status", "unknown")
        if remote_status in ACTIVE_REMOTE_STATUSES:
            msg = f"Skipped: Paperclip agent is currently {remote_status}"
            logger.info("[Dispatcher] Agent %s is %s on Paperclip; skipping wake.", agent_id, remote_status)
            self.update_agent_state(
                agent_id,
                status="skipped_running",
                reason=msg,
                cycle_id=cycle_id,
                paperclip_status=remote_status,
            )
            return {
                "status": "SKIPPED_RUNNING",
                "agent_id": agent_id,
                "remote_status": remote_status,
                "reason": msg,
            }
        return None

    def is_in_flight(self, agent_id: str) -> bool:
        """Checks if the given agent is currently executing an in-flight heartbeat."""
        with self._lock:
            return agent_id in self._in_flight_agents

    def set_in_flight(self, agent_id: str, in_flight: bool = True) -> None:
        """Manually sets or clears the in-flight status for an agent."""
        with self._lock:
            if in_flight:
                self._in_flight_agents.add(agent_id)
            else:
                self._in_flight_agents.discard(agent_id)

    def reset_in_flight(self) -> None:
        """Clears all in-flight locks."""
        with self._lock:
            self._in_flight_agents.clear()
            self._is_running = False

    def acquire_lock(self, agent_id: str) -> bool:
        """Attempts to acquire the in-flight lock for an agent. Returns True if acquired, False if already in-flight."""
        with self._lock:
            if agent_id in self._in_flight_agents:
                return False
            self._in_flight_agents.add(agent_id)
            return True

    def release_lock(self, agent_id: str) -> None:
        """Releases the in-flight lock for an agent."""
        with self._lock:
            self._in_flight_agents.discard(agent_id)

    @contextmanager
    def in_flight_lock(self, agent_id: str):
        """Context manager to scope an in-flight execution lock for an agent."""
        acquired = self.acquire_lock(agent_id)
        if not acquired:
            raise RuntimeError(f"Agent {agent_id} is already in-flight")
        try:
            yield
        finally:
            self.release_lock(agent_id)

    def invoke_agent_heartbeat(
        self,
        agent_id: str,
        reason: str = "cycle_event",
        check_in_flight: bool = True,
        context: Optional[Dict[str, Any]] = None,
        check_remote_status: bool = False,
    ) -> Dict[str, Any]:
        """
        Calls POST /api/agents/:agentId/heartbeat/invoke to wake up the specified agent.
        Pure on-demand execution: executes immediately without cooldown timer.
        Enforces in-flight concurrency lock and optional remote Paperclip running-guard
        to skip waking agents that are still running or queued.
        """
        cycle_id = (context or {}).get("cycle_id")
        if check_in_flight:
            with self._lock:
                if agent_id in self._in_flight_agents:
                    logger.info("[Dispatcher] Agent %s is already in-flight; skipping duplicate trigger.", agent_id)
                    return {
                        "status": "IN_PROGRESS_SKIPPED",
                        "agent_id": agent_id,
                        "reason": "Agent execution already in progress"
                    }
                self._in_flight_agents.add(agent_id)
            need_release = True
        else:
            need_release = False

        try:
            if not self.api_key:
                logger.warning("PAPERCLIP_API_KEY not configured; skipping remote agent wake for %s", agent_id)
                return {"status": "SKIPPED", "agent_id": agent_id, "reason": "No API key"}

            if check_remote_status:
                remote_info = self.get_agent_status(agent_id)
                remote_status = remote_info.get("status", "unknown")
                if remote_status in ACTIVE_REMOTE_STATUSES:
                    msg = f"Skipped: Paperclip agent is currently {remote_status}"
                    logger.info("[Dispatcher] Agent %s is %s on Paperclip; skipping wake.", agent_id, remote_status)
                    self.update_agent_state(
                        agent_id,
                        status="skipped_running",
                        reason=msg,
                        cycle_id=cycle_id,
                        paperclip_status=remote_status,
                    )
                    return {
                        "status": "SKIPPED_RUNNING",
                        "agent_id": agent_id,
                        "remote_status": remote_status,
                        "reason": msg,
                    }

            url = f"{self.api_url}/api/agents/{agent_id}/heartbeat/invoke"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            if self.run_id:
                headers["X-Paperclip-Run-Id"] = self.run_id

            body: Dict[str, Any] = {"reason": reason}
            if context:
                body["context"] = context
            payload = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")

            try:
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8")) if resp.length else {}
                    logger.info("Successfully invoked agent heartbeat for %s: %s", agent_id, resp.status)
                    self.update_agent_state(
                        agent_id,
                        status="triggered",
                        reason=f"Triggered ({reason})",
                        cycle_id=cycle_id,
                        paperclip_status="running",
                    )
                    return {"status": "SUCCESS", "agent_id": agent_id, "response": resp_data}
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")
                detail = _extract_http_error_detail(err_body)
                reason = f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code}"
                logger.error("HTTP error invoking heartbeat for agent %s: %s %s", agent_id, e.code, err_body)
                self.update_agent_state(
                    agent_id,
                    status="error",
                    reason=reason,
                    cycle_id=cycle_id,
                )
                result: Dict[str, Any] = {
                    "status": "ERROR",
                    "agent_id": agent_id,
                    "code": e.code,
                    "reason": reason,
                }
                if detail:
                    result["detail"] = detail
                return result
            except Exception as e:
                logger.error("Failed to invoke agent heartbeat for %s: %s", agent_id, e)
                self.update_agent_state(
                    agent_id,
                    status="error",
                    reason=str(e),
                    cycle_id=cycle_id,
                )
                return {"status": "ERROR", "agent_id": agent_id, "error": str(e)}
        finally:
            if need_release:
                with self._lock:
                    self._in_flight_agents.discard(agent_id)

    def dispatch_l1_agents(
        self,
        candidates: List[Dict[str, Any]],
        cycle_id: Optional[str] = None,
        flow_type: str = "BUY"
    ) -> Dict[str, Any]:
        """
        Wakes L1 Tariq and L1 Nawwar in parallel to evaluate candidates (Buying or Selling) on-demand.
        """
        logger.info(
            "[Dispatcher] Dispatching on-demand L1 %s analysis for %d candidates (cycle=%s) to Tariq & Nawwar...",
            flow_type, len(candidates), cycle_id or "adhoc"
        )
        ctx = {
            "cycle_id": cycle_id,
            "flow_type": flow_type,
            "symbols": [c.get("symbol") for c in candidates if c.get("symbol")],
        } if cycle_id else None
        kwargs = {"context": ctx} if ctx else {}
        res_tariq = self._skip_if_remote_active(TARIQ_AGENT_ID, cycle_id=cycle_id) or self.invoke_agent_heartbeat(
            TARIQ_AGENT_ID, reason="l1_technical_analysis", **kwargs
        )
        res_nawwar = self._skip_if_remote_active(NAWWAR_AGENT_ID, cycle_id=cycle_id) or self.invoke_agent_heartbeat(
            NAWWAR_AGENT_ID, reason="l1_sentiment_analysis", **kwargs
        )
        return {
            "l1_tariq": res_tariq,
            "l1_nawwar": res_nawwar,
            "cycle_id": cycle_id,
            "flow_type": flow_type,
        }

    def aggregate_and_wake_haziq(
        self,
        l1_evaluations: List[Dict[str, Any]],
        cycle_id: Optional[str] = None,
        flow_type: str = "BUY"
    ) -> Dict[str, Any]:
        """
        Called when L1 technical (Tariq) and sentiment (Nawwar) analyses are complete.
        Aggregates candidate evaluations into a single batch and wakes L2 Haziq (Portfolio Lead / Trader).
        """
        logger.info(
            "[Dispatcher] Aggregating %d L1 %s evaluations (cycle=%s) and waking L2 Haziq in batch...",
            len(l1_evaluations), flow_type, cycle_id or "adhoc"
        )
        ctx = {
            "cycle_id": cycle_id,
            "flow_type": flow_type,
            "symbols": [e.get("symbol") for e in l1_evaluations if e.get("symbol")],
        } if cycle_id else None
        kwargs = {"context": ctx} if ctx else {}
        res_haziq = self._skip_if_remote_active(HAZIQ_AGENT_ID, cycle_id=cycle_id) or self.invoke_agent_heartbeat(
            HAZIQ_AGENT_ID, reason="l2_portfolio_synthesis", **kwargs
        )
        return {
            "l2_haziq": res_haziq,
            "candidates_count": len(l1_evaluations),
            "cycle_id": cycle_id,
            "flow_type": flow_type,
        }

    def haziq_wake_danial(
        self,
        order_proposal: Dict[str, Any],
        cycle_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Called by Haziq once BUY trade decision (candidate selection, position sizing, SL/TP)
        is finalized. Hands off order proposal to L3 Danial for hard-rules compliance audit.
        """
        symbol = order_proposal.get("symbol", "UNKNOWN")
        logger.info("[Haziq -> Danial] Handoff order proposal for %s (cycle=%s) to Danial for Hard Rules audit...", symbol, cycle_id or "adhoc")
        ctx = {"cycle_id": cycle_id, "symbol": symbol, "flow_type": "BUY"} if cycle_id else None
        kwargs = {"context": ctx} if ctx else {}
        res_danial = self._skip_if_remote_active(DANIAL_AGENT_ID, cycle_id=cycle_id) or self.invoke_agent_heartbeat(
            DANIAL_AGENT_ID, reason="l3_risk_compliance_audit", **kwargs
        )
        return {
            "l3_danial": res_danial,
            "symbol": symbol,
            "cycle_id": cycle_id,
        }


_dispatcher_instance: Optional[PaperclipDispatcher] = None

def get_dispatcher() -> PaperclipDispatcher:
    global _dispatcher_instance
    if _dispatcher_instance is None:
        _dispatcher_instance = PaperclipDispatcher()
    return _dispatcher_instance
