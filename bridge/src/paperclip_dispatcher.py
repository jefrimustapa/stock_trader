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
import math
import logging
import os
import threading
import time
import urllib.request
import urllib.error
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set

from .config import BridgeConfig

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
AGENT_LOG_TAGS: Dict[str, str] = {
    "tariq": "[Tariq] [L1]",
    "nawwar": "[Nawwar] [L1]",
    "haziq": "[Haziq] [L2]",
    "danial": "[Danial] [L3]",
}
ACTIVE_REMOTE_STATUSES = {"running", "queued"}


def format_agent_tag(agent_key_or_id: Optional[str]) -> str:
    """Maps an agent key or UUID to its dashboard-compatible bracketed log tag."""
    raw = str(agent_key_or_id or "").strip()
    key = AGENT_ID_TO_KEY.get(raw, raw.lower())
    return AGENT_LOG_TAGS.get(key, "[Dispatcher]")


def format_log_context(
    run_id: Optional[str] = None,
    ticker: Optional[str] = None,
    duration_ms: Optional[float] = None,
) -> str:
    """Formats standardized run_id, ticker, and optional duration_ms correlation fields."""
    clean_run_id = str(run_id or "").strip() or "none"
    clean_ticker = str(ticker or "").strip() or "N/A"
    parts = [f"run_id={clean_run_id}", f"ticker={clean_ticker}"]
    if duration_ms is not None:
        parts.append(f"duration_ms={duration_ms:.2f}")
    return " ".join(parts)


def _extract_ticker_from_context(context: Optional[Dict[str, Any]], ticker: Optional[str] = None) -> str:
    """Extracts a concise ticker label from explicit ticker or dispatcher context."""
    if ticker and str(ticker).strip():
        return str(ticker).strip()
    if isinstance(context, dict):
        if context.get("symbol"):
            return str(context["symbol"]).strip() or "N/A"
        symbols = context.get("symbols")
        if isinstance(symbols, list) and symbols:
            joined = ",".join(str(s).strip() for s in symbols if str(s).strip())
            if joined:
                return joined
    return "N/A"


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

    def __init__(
        self,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        company_id: Optional[str] = None,
        project_id: Optional[str] = None,
        bridge_base_url: Optional[str] = None,
    ):
        cfg = None
        try:
            from .config import BridgeConfig
            cfg = BridgeConfig
        except Exception:
            cfg = None

        if api_url is None and cfg is not None:
            api_url = getattr(cfg, "PAPERCLIP_API_URL", None)
        if api_key is None and cfg is not None:
            api_key = getattr(cfg, "PAPERCLIP_API_KEY", None)
        if company_id is None and cfg is not None:
            company_id = getattr(cfg, "PAPERCLIP_COMPANY_ID", None)
        if project_id is None and cfg is not None:
            project_id = getattr(cfg, "PAPERCLIP_PROJECT_ID", None)
        if bridge_base_url is None and cfg is not None:
            bridge_base_url = getattr(cfg, "BRIDGE_PUBLIC_URL", None)

        self.api_url = (api_url if api_url is not None and api_url != "" else os.environ.get("PAPERCLIP_API_URL", "https://crew.julietmike.net")).rstrip("/")
        self.api_key = os.environ.get("PAPERCLIP_API_KEY", "") if api_key is None else api_key
        self.company_id = (company_id if company_id is not None and company_id != "" else os.environ.get("PAPERCLIP_COMPANY_ID", "737f3f15-a06b-4506-95a8-06436dc0feae")).strip()
        self.project_id = (project_id if project_id is not None and project_id != "" else os.environ.get("PAPERCLIP_PROJECT_ID", "8af41923-d30b-4697-b41b-d0e0f2240062")).strip()
        self.bridge_base_url = (bridge_base_url if bridge_base_url is not None and bridge_base_url != "" else os.environ.get("BRIDGE_PUBLIC_URL", "http://127.0.0.1:8005")).rstrip("/")
        self.run_id = os.environ.get("PAPERCLIP_RUN_ID", "")
        self._in_flight_agents: Set[str] = set()
        self._lock = threading.Lock()
        self._is_running: bool = False
        self._agent_states: Dict[str, Dict[str, Any]] = self._make_default_agent_states()
        self._cycle_agent_states: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._cycle_state_order: List[str] = []
        self._max_cycle_states: int = 20

    @staticmethod
    def _make_default_agent_states() -> Dict[str, Dict[str, Any]]:
        """Creates a fresh idle agent state map for all registered Paperclip agents."""
        return {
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

    def _get_or_create_cycle_states_locked(self, cycle_id: str) -> Dict[str, Dict[str, Any]]:
        """Returns per-cycle agent state map, evicting oldest entries beyond _max_cycle_states."""
        if cycle_id not in self._cycle_agent_states:
            self._cycle_agent_states[cycle_id] = self._make_default_agent_states()
            self._cycle_state_order.append(cycle_id)
            while len(self._cycle_state_order) > self._max_cycle_states:
                oldest = self._cycle_state_order.pop(0)
                self._cycle_agent_states.pop(oldest, None)
        return self._cycle_agent_states[cycle_id]

    @staticmethod
    def _apply_state_update(
        entry: Dict[str, Any],
        status: str,
        now_iso: str,
        reason: Optional[str] = None,
        cycle_id: Optional[str] = None,
        paperclip_status: Optional[str] = None,
    ) -> None:
        entry["status"] = status
        entry["last_updated_at"] = now_iso
        if reason is not None:
            entry["reason"] = reason
        if cycle_id is not None:
            entry["last_cycle_id"] = cycle_id
        if paperclip_status is not None:
            entry["paperclip_status"] = paperclip_status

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
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            if key not in self._agent_states:
                return
            self._apply_state_update(
                self._agent_states[key],
                status=status,
                now_iso=now_iso,
                reason=reason,
                cycle_id=cycle_id,
                paperclip_status=paperclip_status,
            )
            if cycle_id:
                cycle_states = self._get_or_create_cycle_states_locked(cycle_id)
                if key in cycle_states:
                    self._apply_state_update(
                        cycle_states[key],
                        status=status,
                        now_iso=now_iso,
                        reason=reason,
                        cycle_id=cycle_id,
                        paperclip_status=paperclip_status,
                    )

    def get_agent_status(
        self,
        agent_id: str,
        timeout: float = 4.0,
        cycle_id: Optional[str] = None,
        ticker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Queries Paperclip GET /api/agents/:agentId for live agent run state."""
        tag = format_agent_tag(agent_id)
        corr = format_log_context(run_id=cycle_id or self.run_id, ticker=ticker)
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
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            detail = _extract_http_error_detail(err_body)
            logger.warning(
                "[Dispatcher] %s FAILURE %s action=status_check http_status=%s detail=%s",
                tag,
                corr,
                e.code,
                detail or e.reason,
            )
            return {"status": "unknown", "agent_id": agent_id, "error": f"HTTP {e.code}"}
        except (ValueError, TypeError) as e:
            logger.warning(
                "[Dispatcher] %s FAILURE %s action=status_check error=malformed_json detail=%s",
                tag,
                corr,
                e,
            )
            return {"status": "unknown", "agent_id": agent_id, "error": str(e)}
        except Exception as e:
            logger.warning(
                "[Dispatcher] %s FAILURE %s action=status_check error=%s",
                tag,
                corr,
                e,
            )
            return {"status": "unknown", "agent_id": agent_id, "error": str(e)}

    def get_agent_states(
        self,
        refresh_remote: bool = False,
        cycle_id: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Returns a snapshot of per-agent Paperclip statuses, optionally scoped to cycle_id."""
        if refresh_remote and self.api_key:
            for key, meta in AGENT_REGISTRY.items():
                remote = self.get_agent_status(meta["agent_id"], timeout=2.5)
                remote_status = remote.get("status", "unknown")
                if remote_status != "unknown":
                    with self._lock:
                        targets = [self._agent_states[key]]
                        if cycle_id:
                            cycle_states = self._get_or_create_cycle_states_locked(cycle_id)
                            if key in cycle_states:
                                targets.append(cycle_states[key])
                        for cur in targets:
                            cur["paperclip_status"] = remote_status
                            if remote_status in ACTIVE_REMOTE_STATUSES and cur["status"] not in ("skipped_running", "triggered"):
                                cur["status"] = "analyzing"
                                cur["reason"] = f"Paperclip agent {remote_status}"
                            elif remote_status == "idle" and cur["status"] in ("analyzing", "triggered"):
                                cur["status"] = "idle"
                                cur["reason"] = "Idle"
        with self._lock:
            if cycle_id:
                cycle_states = self._cycle_agent_states.get(cycle_id)
                if cycle_states is None:
                    return self._make_default_agent_states()
                return {k: dict(v) for k, v in cycle_states.items()}
            return {k: dict(v) for k, v in self._agent_states.items()}

    def _skip_if_remote_active(
        self,
        agent_id: str,
        cycle_id: Optional[str] = None,
        ticker: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Checks Paperclip remote status and returns SKIPPED_RUNNING dict if agent is running or queued."""
        if not self.api_key:
            return None
        tag = format_agent_tag(agent_id)
        corr = format_log_context(run_id=cycle_id or self.run_id, ticker=ticker)
        remote_info = self.get_agent_status(agent_id, cycle_id=cycle_id, ticker=ticker)
        remote_status = remote_info.get("status", "unknown")
        if remote_status in ACTIVE_REMOTE_STATUSES or not remote_status or remote_status == "unknown":
            msg = f"Skipped: Paperclip agent status is {remote_status}"
            logger.info("[Dispatcher] %s SKIPPED_RUNNING %s remote_status=%s", tag, corr, remote_status)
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

    def create_agent_task(
        self,
        agent_id: str,
        title: str,
        description: str,
        cycle_id: Optional[str] = None,
        priority: str = "medium",
        timeout: float = 10.0,
        ticker: Optional[str] = None,
        emit_trigger: bool = True,
    ) -> Dict[str, Any]:
        """
        Creates a Paperclip issue assigned to `agent_id` with status='todo'.
        Paperclip automatically wakes the assignee with PAPERCLIP_TASK_ID and
        PAPERCLIP_WAKE_REASON=issue_assigned so the agent receives actionable task context.
        """
        tag = format_agent_tag(agent_id)
        effective_run_id = cycle_id or self.run_id or "none"
        corr = format_log_context(run_id=effective_run_id, ticker=ticker)

        if emit_trigger:
            logger.info("[Dispatcher] %s TRIGGER %s source=create_agent_task", tag, corr)

        if not self.api_key:
            logger.warning("[Dispatcher] %s SKIPPED_NO_API_KEY %s reason=PAPERCLIP_API_KEY_missing", tag, corr)
            return {"status": "SKIPPED", "agent_id": agent_id, "reason": "No API key"}
        if not self.company_id:
            logger.error("[Dispatcher] %s FAILURE %s error=no_company_id", tag, corr)
            return {"status": "ERROR", "agent_id": agent_id, "reason": "No PAPERCLIP_COMPANY_ID configured"}

        url = f"{self.api_url}/api/companies/{self.company_id}/issues"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.run_id:
            headers["X-Paperclip-Run-Id"] = self.run_id

        body: Dict[str, Any] = {
            "title": title,
            "description": description,
            "status": "todo",
            "priority": priority,
            "assigneeAgentId": agent_id,
        }
        if self.project_id:
            body["projectId"] = self.project_id

        payload = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        start_ns = time.monotonic_ns()

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8") if getattr(resp, "length", None) != 0 else ""
                resp_data = json.loads(raw) if raw else {}
                duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
                issue_id = resp_data.get("id")
                identifier = resp_data.get("identifier")
                logger.info(
                    "[Dispatcher] %s COMPLETION %s status=SUCCESS issue=%s title=%s",
                    tag,
                    format_log_context(run_id=effective_run_id, ticker=ticker, duration_ms=duration_ms),
                    identifier or issue_id or "unknown",
                    title,
                )
                self.update_agent_state(
                    agent_id,
                    status="triggered",
                    reason=f"Task assigned ({identifier or issue_id or 'created'})",
                    cycle_id=cycle_id,
                    paperclip_status="queued",
                )
                return {
                    "status": "SUCCESS",
                    "agent_id": agent_id,
                    "issue_id": issue_id,
                    "identifier": identifier,
                    "response": resp_data,
                }
        except urllib.error.HTTPError as e:
            duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
            err_body = e.read().decode("utf-8", errors="replace")
            detail = _extract_http_error_detail(err_body)
            reason = f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code}"
            logger.error(
                "[Dispatcher] %s FAILURE %s action=create_agent_task http_status=%s reason=%s",
                tag,
                format_log_context(run_id=effective_run_id, ticker=ticker, duration_ms=duration_ms),
                e.code,
                reason,
            )
            self.update_agent_state(agent_id, status="error", reason=reason, cycle_id=cycle_id)
            result: Dict[str, Any] = {"status": "ERROR", "agent_id": agent_id, "code": e.code, "reason": reason}
            if detail:
                result["detail"] = detail
            return result
        except (ValueError, TypeError) as e:
            duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
            logger.error(
                "[Dispatcher] %s FAILURE %s action=create_agent_task error=malformed_json detail=%s",
                tag,
                format_log_context(run_id=effective_run_id, ticker=ticker, duration_ms=duration_ms),
                e,
            )
            self.update_agent_state(agent_id, status="error", reason=f"Malformed JSON: {e}", cycle_id=cycle_id)
            return {"status": "ERROR", "agent_id": agent_id, "error": f"Malformed JSON: {e}"}
        except Exception as e:
            duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
            logger.error(
                "[Dispatcher] %s FAILURE %s action=create_agent_task error=%s",
                tag,
                format_log_context(run_id=effective_run_id, ticker=ticker, duration_ms=duration_ms),
                e,
            )
            self.update_agent_state(agent_id, status="error", reason=str(e), cycle_id=cycle_id)
            return {"status": "ERROR", "agent_id": agent_id, "error": str(e)}

    def invoke_agent_heartbeat(
        self,
        agent_id: str,
        reason: str = "cycle_event",
        check_in_flight: bool = True,
        context: Optional[Dict[str, Any]] = None,
        check_remote_status: bool = False,
        task_title: Optional[str] = None,
        task_description: Optional[str] = None,
        task_priority: str = "medium",
        ticker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Wakes the specified Paperclip agent.
        When `task_title` and `task_description` are provided, creates an assigned Paperclip
        issue (status='todo') so the agent wakes with PAPERCLIP_TASK_ID and full instructions
        instead of a contextless ctx:none heartbeat. Otherwise calls heartbeat/invoke.
        """
        cycle_id = (context or {}).get("cycle_id")
        effective_run_id = cycle_id or self.run_id or "none"
        effective_ticker = _extract_ticker_from_context(context, ticker=ticker)
        tag = format_agent_tag(agent_id)
        corr = format_log_context(run_id=effective_run_id, ticker=effective_ticker)

        logger.info("[Dispatcher] %s TRIGGER %s source=%s", tag, corr, reason)

        if check_in_flight:
            with self._lock:
                if agent_id in self._in_flight_agents:
                    logger.warning("[Dispatcher] %s SKIPPED_IN_FLIGHT %s reason=already_in_flight", tag, corr)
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
                logger.warning("[Dispatcher] %s SKIPPED_NO_API_KEY %s reason=PAPERCLIP_API_KEY_missing", tag, corr)
                return {"status": "SKIPPED", "agent_id": agent_id, "reason": "No API key"}

            if check_remote_status:
                remote_info = self.get_agent_status(agent_id, cycle_id=cycle_id, ticker=effective_ticker)
                remote_status = remote_info.get("status", "unknown")
                if remote_status in ACTIVE_REMOTE_STATUSES:
                    msg = f"Skipped: Paperclip agent is currently {remote_status}"
                    logger.info("[Dispatcher] %s SKIPPED_RUNNING %s remote_status=%s", tag, corr, remote_status)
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

            if task_title and task_description:
                return self.create_agent_task(
                    agent_id=agent_id,
                    title=task_title,
                    description=task_description,
                    cycle_id=cycle_id,
                    priority=task_priority,
                    ticker=effective_ticker,
                    emit_trigger=False,
                )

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
            start_ns = time.monotonic_ns()

            try:
                with urllib.request.urlopen(req, timeout=10.0) as resp:
                    raw = resp.read().decode("utf-8") if getattr(resp, "length", None) != 0 else ""
                    resp_data = json.loads(raw) if raw else {}
                    duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
                    logger.info(
                        "[Dispatcher] %s COMPLETION %s status=SUCCESS http_status=%s",
                        tag,
                        format_log_context(run_id=effective_run_id, ticker=effective_ticker, duration_ms=duration_ms),
                        resp.status,
                    )
                    self.update_agent_state(
                        agent_id,
                        status="triggered",
                        reason=f"Triggered ({reason})",
                        cycle_id=cycle_id,
                        paperclip_status="running",
                    )
                    return {"status": "SUCCESS", "agent_id": agent_id, "response": resp_data}
            except urllib.error.HTTPError as e:
                duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
                err_body = e.read().decode("utf-8", errors="replace")
                detail = _extract_http_error_detail(err_body)
                reason = f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code}"
                logger.error(
                    "[Dispatcher] %s FAILURE %s action=heartbeat_invoke http_status=%s reason=%s",
                    tag,
                    format_log_context(run_id=effective_run_id, ticker=effective_ticker, duration_ms=duration_ms),
                    e.code,
                    reason,
                )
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
            except (ValueError, TypeError) as e:
                duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
                logger.error(
                    "[Dispatcher] %s FAILURE %s action=heartbeat_invoke error=malformed_json detail=%s",
                    tag,
                    format_log_context(run_id=effective_run_id, ticker=effective_ticker, duration_ms=duration_ms),
                    e,
                )
                self.update_agent_state(
                    agent_id,
                    status="error",
                    reason=f"Malformed JSON: {e}",
                    cycle_id=cycle_id,
                )
                return {"status": "ERROR", "agent_id": agent_id, "error": f"Malformed JSON: {e}"}
            except Exception as e:
                duration_ms = (time.monotonic_ns() - start_ns) / 1_000_000.0
                logger.error(
                    "[Dispatcher] %s FAILURE %s action=heartbeat_invoke error=%s",
                    tag,
                    format_log_context(run_id=effective_run_id, ticker=effective_ticker, duration_ms=duration_ms),
                    e,
                )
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

    def _build_execution_instructions(
        self,
        get_url: str,
        get_desc: str,
        post_url: str,
        post_desc: str,
        payload_example: str,
    ) -> str:
        """Builds concise 2-turn execution instructions shared across L1, L2, and L3 tasks."""
        return (
            f"### Execution Instructions (2 turns max)\n"
            f"Use `/paperclip/bin/trade-cli` (uses `$PAPERCLIP_BRIDGE_SECRET` and auto-marks Paperclip task `done`). "
            f"Do NOT run `checkout`, extra `GET` verification, comment reads, or multiple `python3 -c` probes, and do NOT search or read repository source files or skill files.\n"
            f"1. **Turn 1 (`run_command` #1):** {get_desc}:\n"
            f"   `/paperclip/bin/trade-cli fetch --url {get_url}`\n"
            f"2. **Turn 2 (`run_command` #2):** Submit payload via stdin (no `/tmp` file) with `/paperclip/bin/trade-cli submit --url {post_url} --file - <<'EOF'` "
            f"({post_desc}; auto-chains `PATCH $PAPERCLIP_API_URL/api/issues/$PAPERCLIP_TASK_ID` `done`):\n"
            f"   `POST {post_url}`\n"
            f"   ```json\n"
            f"{payload_example}\n"
            f"   ```\n"
        )

    def _build_l1_task_spec(
        self,
        agent_key: str,
        cycle_id: str,
        flow_type: str,
        symbols: List[str],
    ) -> tuple[str, str]:
        """Builds Paperclip task title and instructions for L1 Tariq or Nawwar."""
        symbols_str = ", ".join(symbols) if symbols else "pending candidates"
        base = self.bridge_base_url
        active_mode = BridgeConfig.get_trading_mode()
        scoring = BridgeConfig.get_mode_scoring_rules(active_mode)
        if agent_key == "tariq":
            title = f"[Trade L1 Technical] {flow_type} ({cycle_id}): {symbols_str}"
            analysis_example = (
                f'{{"agent": "Tariq", "trading_mode": "{active_mode}", "passed": true, "s_tech": 85.0, '
                '"wyckoff_phase": "ACCUMULATION_PHASE_C", "smc_fvg_confluence": "Bullish FVG", '
                '"support_level": 135.0, "resistance_level": 165.0, "structural_breakdown": false, '
                '"indicators": {"rsi_14": 54.0, "volume_ratio_20": 1.25}, "notes": "Technical summary"}'
            )
            min_vr_note = (
                f", DAY min volume_ratio_20 >= {scoring['min_volume_ratio_20']:.2f}"
                if scoring["min_volume_ratio_20"] is not None
                else ""
            )
            max_rsi_note = (
                f", DAY max rsi_14 <= {scoring['day_max_rsi_14']:.1f}"
                if scoring.get("day_max_rsi_14") is not None
                else ""
            )
            role_instr = (
                f"Perform L1 Technical Analysis in `{active_mode}` mode "
                f"(gate: `s_tech >= {scoring['min_s_tech']:.1f}`{min_vr_note}{max_rsi_note}; follow `scoring_rules` from cycle-context). "
                "Include all fields: trading_mode, s_tech, passed, wyckoff_phase, smc_fvg_confluence, "
                "support_level, resistance_level, structural_breakdown, indicators (with rsi_14, volume_ratio_20), notes."
            )
        else:
            title = f"[Trade L1 Sentiment] {flow_type} ({cycle_id}): {symbols_str}"
            earnings_note_field = '"earnings_within_5d": false, "earnings_within_14d": false,' if active_mode == "SWING" else '"earnings_within_5d": false,'
            earnings_fields_list = "earnings_within_5d, earnings_within_14d" if active_mode == "SWING" else "earnings_within_5d"
            analysis_example = (
                f'{{"agent": "Nawwar", "trading_mode": "{active_mode}", "passed": true, '
                f'"s_sent_norm": {max(82.0, scoring["min_s_sent_norm"]):.1f}, "s_sent_raw": 64.0, "sentiment_label": "BULLISH", '
                f'{earnings_note_field} "earnings_today": false, "fomc_macro_risk": false, "buyout_hard_block": false, '
                '"news_source": "finnhub", "news_headline": "Headline summary", "notes": "Sentiment summary"}'
            )
            role_instr = (
                f"Perform L1 Sentiment & Corporate Buyout Screening in `{active_mode}` mode "
                f"(gate: `s_sent_norm >= {scoring['min_s_sent_norm']:.1f}` / `s_sent_raw >= {scoring['min_s_sent_raw']:.1f}`, "
                f"no earnings within {scoring['earnings_gate_days']}d; follow `scoring_rules` from cycle-context). "
                f"Include all fields: trading_mode, s_sent_norm, s_sent_raw, sentiment_label, passed, "
                f"{earnings_fields_list}, earnings_today, fomc_macro_risk, buyout_hard_block, news_source, news_headline, notes."
            )

        sample_symbol = symbols[0] if symbols else "US.NVDA"
        if flow_type == "SELL":
            flow_note = "Flow note: `SELL` positions — evaluate exit/hold risk and trend breakdown signals for held positions."
        elif flow_type == "MIXED":
            flow_note = "Flow note: `MIXED` — evaluate entry quality for `BUY` candidates and exit/hold risk for `SELL` positions."
        else:
            flow_note = "Flow note: `BUY` candidates — evaluate entry criteria and set `passed: true/false`."

        payload_example = (
            f"   {{\n"
            f"     \"cycle_id\": \"{cycle_id}\",\n"
            f"     \"agent\": \"{agent_key}\",\n"
            f"     \"items\": [\n"
            f"       {{\"symbol\": \"{sample_symbol}\", \"analysis\": {analysis_example}}}\n"
            f"     ],\n"
            f"     \"wake_next\": true\n"
            f"   }}"
        )
        instructions = self._build_execution_instructions(
            get_url=f"{base}/api/v1/agents/cycle-context?cycle_id={cycle_id}&agent={agent_key}",
            get_desc="Fetch all cycle candidates and precomputed market context in **one** call",
            post_url=f"{base}/api/v1/agents/deliberations/batch",
            post_desc="Submit deliberations for **all** symbols in **one** batch call",
            payload_example=payload_example,
        )
        description = (
            f"Pipeline Cycle: `{cycle_id}`\n"
            f"Flow Type: `{flow_type}`\n"
            f"Symbols: `{symbols_str}`\n\n"
            f"### Objective\n{role_instr}\n{flow_note}\n\n"
            f"{instructions}"
        )
        return title[:180], description

    def _build_l2_task_spec(
        self,
        cycle_id: str,
        flow_type: str,
        symbols: List[str],
        l1_evaluations: List[Dict[str, Any]],
    ) -> tuple[str, str]:
        """Builds Paperclip task title and instructions for L2 Haziq."""
        symbols_str = ", ".join(symbols) if symbols else "L1-passed candidates"
        base = self.bridge_base_url
        title = f"[Trade L2 Synthesis] {flow_type} ({cycle_id}): {symbols_str}"
        active_mode = BridgeConfig.get_trading_mode()
        scoring = BridgeConfig.get_mode_scoring_rules(active_mode)
        day_max_sl_pct_label = f"{BridgeConfig.get_day_mode_max_sl_pct() * 100.0:.2f}".rstrip("0").rstrip(".")
        rule1_pct_label = f"{BridgeConfig.get_max_single_trade_risk_pct() * 100.0:.2f}".rstrip("0").rstrip(".")
        fee_min_notional = BridgeConfig.get_fee_gate_min_notional()
        fee_max_drag_pct = BridgeConfig.get_fee_gate_max_fee_drag_pct()
        fee_min_label = f"${fee_min_notional:.0f}" if fee_min_notional == int(fee_min_notional) else f"${fee_min_notional:.2f}"
        sl_note = (
            f"in DAY mode use 15m intraday ATR (not daily) with SL <= {day_max_sl_pct_label}% of entry"
            if active_mode == "DAY"
            else "in SWING mode use daily ATR"
        )
        scoring_note = (
            f"Mode `{active_mode}` formula: `S_total = {scoring['formula_label']}`; "
            f"gates: `S_total >= {scoring['min_s_total']:.1f}`, `S_tech >= {scoring['min_s_tech']:.1f}`, "
            f"`S_sent_norm >= {scoring['min_s_sent_norm']:.1f}`; "
            f"SL = {scoring['sl_atr_multiplier']:.1f}*ATR, TP1 R:R >= 1:{scoring['tp1_rr_ratio']:.1f}"
        )
        limits_note = (
            f"{scoring_note}; Rule 1 risk cap <= {rule1_pct_label}% equity, "
            f"{sl_note}, "
            f"fee-drag <= {fee_max_drag_pct:.2f}% (min {fee_min_label}), "
            "and follow `scoring_rules` + `hard_rules_guide` for auto-adjusted position cap / max concurrent count"
        )
        ex_sl = (
            math.ceil((145.0 * (1.0 - BridgeConfig.get_day_mode_max_sl_pct()) * 100.0) - 1e-9) / 100.0
            if active_mode == "DAY"
            else 135.0
        )
        ex_tp = round(145.0 + scoring["tp1_rr_ratio"] * (145.0 - ex_sl), 2)
        if flow_type == "SELL":
            analysis_example = (
                f'{{"agent": "Haziq", "trading_mode": "{active_mode}", "held_action": "HOLD", '
                '"quantity": 0, "thesis": "Maintain position", "reason": "Maintain position"}'
            )
            decision_note = (
                'For `SELL` positions, set `"held_action"` to `"HOLD"` or `"EXIT_REQUEST"` '
                '(with `"quantity"` for exits), `"trading_mode"`, `"thesis"`, and `"reason"`.'
            )
        elif flow_type == "MIXED":
            analysis_example = (
                f'{{"agent": "Haziq", "trading_mode": "{active_mode}", "passed": true, "s_total": 86.0, '
                f'"entry_price": 145.0, "stop_loss_price": {ex_sl}, "take_profit_price": {ex_tp}, '
                '"allocated_shares": 10, "position_value": 1450.0, "account_equity_used": 25000.0, '
                '"quantity": 10, "thesis": "BUY synthesis summary"}'
            )
            decision_note = (
                'This batch is `MIXED`. For `BUY` candidates, set `"passed": true/false` with `trading_mode`, '
                '`s_total`, `entry_price`, `stop_loss_price`, `take_profit_price`, `allocated_shares`, '
                f'`position_value`, `account_equity_used`, `quantity`, and `thesis` ({limits_note}). '
                'For `SELL` positions, set `"held_action"` to `"HOLD"` or `"EXIT_REQUEST"` (with `"quantity"`), `trading_mode`, `thesis`, and `reason`.'
            )
        else:
            analysis_example = (
                f'{{"agent": "Haziq", "trading_mode": "{active_mode}", "passed": true, "s_total": 86.0, '
                f'"entry_price": 145.0, "stop_loss_price": {ex_sl}, "take_profit_price": {ex_tp}, '
                '"allocated_shares": 10, "position_value": 1450.0, "account_equity_used": 25000.0, '
                '"quantity": 10, "thesis": "Synthesis summary"}'
            )
            decision_note = (
                'For `BUY` candidates, set `"passed": true/false` with `trading_mode`, `s_total`, '
                '`entry_price`, `stop_loss_price`, `take_profit_price`, `allocated_shares`, '
                f'`position_value`, `account_equity_used`, `quantity`, and `thesis` ({limits_note}).'
            )

        compact_evals = []
        for ev in l1_evaluations:
            t = ev.get("tariq") if isinstance(ev.get("tariq"), dict) else {}
            n = ev.get("nawwar") if isinstance(ev.get("nawwar"), dict) else {}
            compact_evals.append({
                "symbol": ev.get("symbol"),
                "flow_type": ev.get("flow_type"),
                "s_tech": t.get("s_tech"),
                "s_sent_norm": n.get("s_sent_norm"),
            })
        eval_summary = json.dumps(compact_evals, default=str)
        sample_symbol = symbols[0] if symbols else "US.NVDA"
        payload_example = (
            f"   {{\n"
            f"     \"cycle_id\": \"{cycle_id}\",\n"
            f"     \"agent\": \"haziq\",\n"
            f"     \"items\": [\n"
            f"       {{\"symbol\": \"{sample_symbol}\", \"analysis\": {analysis_example}}}\n"
            f"     ],\n"
            f"     \"wake_next\": true\n"
            f"   }}"
        )
        instructions = self._build_execution_instructions(
            get_url=f"{base}/api/v1/agents/cycle-context?cycle_id={cycle_id}&agent=haziq",
            get_desc="Fetch candidates, L1 deliberations, compact technicals, positions, accounts, and `hard_rules_guide` in **one** call",
            post_url=f"{base}/api/v1/agents/deliberations/batch",
            post_desc=f"{decision_note} Submit L2 decisions for **all** symbols in **one** batch call",
            payload_example=payload_example,
        )
        description = (
            f"Pipeline Cycle: `{cycle_id}`\n"
            f"Flow Type: `{flow_type}`\n"
            f"Symbols: `{symbols_str}`\n\n"
            f"### L1 Summary\n```json\n{eval_summary}\n```\n\n"
            f"{instructions}"
        )
        return title[:180], description

    def _build_l3_task_spec(
        self,
        cycle_id: str,
        symbol: str,
        order_proposal: Dict[str, Any],
    ) -> tuple[str, str]:
        """Builds Paperclip task title and instructions for L3 Danial."""
        base = self.bridge_base_url
        title = f"[Trade L3 Risk Audit] {symbol} ({cycle_id})"
        proposal_summary = json.dumps(order_proposal, default=str)[:1500]
        rule1_name = BridgeConfig.format_rule1_name()
        rule1_pct_label = f"{BridgeConfig.get_max_single_trade_risk_pct() * 100.0:.2f}".rstrip("0").rstrip(".")
        fee_min_notional = BridgeConfig.get_fee_gate_min_notional()
        fee_max_drag_pct = BridgeConfig.get_fee_gate_max_fee_drag_pct()
        fee_min_label = f"${fee_min_notional:.0f}" if fee_min_notional == int(fee_min_notional) else f"${fee_min_notional:.2f}"
        limits_note = (
            f"Rule 1 risk cap <= {rule1_pct_label}% equity, "
            f"fee-drag <= {fee_max_drag_pct:.2f}% (min {fee_min_label}), "
            "and follow `scoring_rules` + `hard_rules_guide` for auto-adjusted position cap / max concurrent count"
        )
        active_mode = BridgeConfig.get_trading_mode()
        ex_sl = (
            math.ceil((100.0 * (1.0 - BridgeConfig.get_day_mode_max_sl_pct()) * 100.0) - 1e-9) / 100.0
            if active_mode == "DAY"
            else 95.0
        )
        payload_example = (
            f"   {{\n"
            f"     \"cycle_id\": \"{cycle_id}\",\n"
            f"     \"symbol\": \"{symbol}\",\n"
            f"     \"agent\": \"danial\",\n"
            f"     \"analysis\": {{\n"
            f"       \"agent\": \"Danial\",\n"
            f"       \"trading_mode\": \"{active_mode}\",\n"
            f"       \"passed\": true,\n"
            f"       \"rule_checks\": [{{\"rule\": \"{rule1_name}\", \"passed\": true, \"detail\": \"Risk <= {rule1_pct_label}% (enforced hard cap)\"}}],\n"
            f"       \"notes\": \"Compliance audit summary\",\n"
            f"       \"rejection_reason\": null,\n"
            f"       \"order_request\": {{\"client_order_id\": \"ORD-{cycle_id}-{symbol}\", \"symbol\": \"{symbol}\", \"order_side\": \"BUY\", \"quantity\": 1, \"entry_price\": 100.0, \"stop_loss_price\": {ex_sl}}}\n"
            f"     }},\n"
            f"     \"wake_next\": true\n"
            f"   }}"
        )
        instructions = self._build_execution_instructions(
            get_url=f"{base}/api/v1/agents/cycle-context?cycle_id={cycle_id}&agent=danial",
            get_desc="Review deliberations, positions, accounts, and `hard_rules_guide` in **one** call",
            post_url=f"{base}/api/v1/agents/deliberations",
            post_desc=(
                "Audit against the 10 Hard Rules and submit "
                f"({limits_note}; include all rule_checks, notes, and rejection_reason if passed=false)"
            ),
            payload_example=payload_example,
        )
        description = (
            f"Pipeline Cycle: `{cycle_id}`\n"
            f"Symbol: `{symbol}`\n"
            f"Flow Type: `BUY`\n\n"
            f"### L2 Order Proposal\n```json\n{proposal_summary}\n```\n\n"
            f"{instructions}"
        )
        return title[:180], description

    def dispatch_l1_agents(
        self,
        candidates: List[Dict[str, Any]],
        cycle_id: Optional[str] = None,
        flow_type: str = "BUY",
        target_agents: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """
        Wakes L1 Tariq and L1 Nawwar in parallel to evaluate candidates (Buying or Selling) on-demand.
        When target_agents is provided, only the specified L1 agents are woken.
        """
        if target_agents is None:
            target_keys = {"tariq", "nawwar"}
        else:
            target_keys = {
                AGENT_ID_TO_KEY.get(str(t).strip(), str(t).strip().lower())
                for t in target_agents
                if str(t).strip()
            }

        symbols = [str(c.get("symbol")).strip() for c in candidates if c.get("symbol")]
        ticker_label = ",".join(symbols) if symbols else "N/A"
        effective_run_id = cycle_id or self.run_id or "none"
        corr = format_log_context(run_id=effective_run_id, ticker=ticker_label)

        if not candidates:
            logger.warning(
                "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] SKIPPED_EMPTY_CANDIDATES %s flow_type=%s",
                corr,
                flow_type,
            )

        logger.info(
            "[Dispatcher] [Tariq] [L1] [Nawwar] [L1] Dispatching L1 %s analysis for %d candidates %s targets=%s",
            flow_type,
            len(candidates),
            corr,
            ",".join(sorted(target_keys)) or "none",
        )
        ctx = {
            "cycle_id": cycle_id,
            "flow_type": flow_type,
            "symbols": symbols,
        } if cycle_id else None

        tariq_kwargs: Dict[str, Any] = {"ticker": ticker_label}
        nawwar_kwargs: Dict[str, Any] = {"ticker": ticker_label}
        if ctx:
            tariq_kwargs["context"] = ctx
            nawwar_kwargs["context"] = ctx
        if cycle_id:
            t_title, t_desc = self._build_l1_task_spec("tariq", cycle_id, flow_type, symbols)
            n_title, n_desc = self._build_l1_task_spec("nawwar", cycle_id, flow_type, symbols)
            tariq_kwargs.update({"task_title": t_title, "task_description": t_desc})
            nawwar_kwargs.update({"task_title": n_title, "task_description": n_desc})

        if "tariq" in target_keys:
            res_tariq = self._skip_if_remote_active(
                TARIQ_AGENT_ID, cycle_id=cycle_id, ticker=ticker_label
            ) or self.invoke_agent_heartbeat(
                TARIQ_AGENT_ID, reason="l1_technical_analysis", **tariq_kwargs
            )
        else:
            res_tariq = {"status": "SKIPPED_NOT_TARGETED", "agent_id": TARIQ_AGENT_ID}

        if "nawwar" in target_keys:
            res_nawwar = self._skip_if_remote_active(
                NAWWAR_AGENT_ID, cycle_id=cycle_id, ticker=ticker_label
            ) or self.invoke_agent_heartbeat(
                NAWWAR_AGENT_ID, reason="l1_sentiment_analysis", **nawwar_kwargs
            )
        else:
            res_nawwar = {"status": "SKIPPED_NOT_TARGETED", "agent_id": NAWWAR_AGENT_ID}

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
        symbols = [str(e.get("symbol")).strip() for e in l1_evaluations if e.get("symbol")]
        ticker_label = ",".join(symbols) if symbols else "N/A"
        effective_run_id = cycle_id or self.run_id or "none"
        corr = format_log_context(run_id=effective_run_id, ticker=ticker_label)

        logger.info(
            "[Dispatcher] [Haziq] [L2] Aggregating %d L1 %s evaluations and waking L2 Haziq %s",
            len(l1_evaluations),
            flow_type,
            corr,
        )
        ctx = {
            "cycle_id": cycle_id,
            "flow_type": flow_type,
            "symbols": symbols,
        } if cycle_id else None
        kwargs: Dict[str, Any] = {"ticker": ticker_label}
        if ctx:
            kwargs["context"] = ctx
        if cycle_id:
            h_title, h_desc = self._build_l2_task_spec(cycle_id, flow_type, symbols, l1_evaluations)
            kwargs.update({"task_title": h_title, "task_description": h_desc})
        res_haziq = self._skip_if_remote_active(
            HAZIQ_AGENT_ID, cycle_id=cycle_id, ticker=ticker_label
        ) or self.invoke_agent_heartbeat(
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
        symbol = str(order_proposal.get("symbol") or "").strip() or "UNKNOWN"
        effective_run_id = cycle_id or self.run_id or "none"
        corr = format_log_context(run_id=effective_run_id, ticker=symbol)
        logger.info(
            "[Dispatcher] [Haziq] [L2] [Danial] [L3] Handoff order proposal to Danial %s",
            corr,
        )
        ctx = {"cycle_id": cycle_id, "symbol": symbol, "flow_type": "BUY"} if cycle_id else None
        kwargs: Dict[str, Any] = {"ticker": symbol}
        if ctx:
            kwargs["context"] = ctx
        if cycle_id:
            d_title, d_desc = self._build_l3_task_spec(cycle_id, symbol, order_proposal)
            kwargs.update({"task_title": d_title, "task_description": d_desc})
        res_danial = self._skip_if_remote_active(
            DANIAL_AGENT_ID, cycle_id=cycle_id, ticker=symbol
        ) or self.invoke_agent_heartbeat(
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
