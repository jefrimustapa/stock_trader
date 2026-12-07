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

    def create_agent_task(
        self,
        agent_id: str,
        title: str,
        description: str,
        cycle_id: Optional[str] = None,
        priority: str = "medium",
        timeout: float = 10.0,
    ) -> Dict[str, Any]:
        """
        Creates a Paperclip issue assigned to `agent_id` with status='todo'.
        Paperclip automatically wakes the assignee with PAPERCLIP_TASK_ID and
        PAPERCLIP_WAKE_REASON=issue_assigned so the agent receives actionable task context.
        """
        if not self.api_key:
            return {"status": "SKIPPED", "agent_id": agent_id, "reason": "No API key"}
        if not self.company_id:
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

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8") if getattr(resp, "length", None) != 0 else ""
                resp_data = json.loads(raw) if raw else {}
                issue_id = resp_data.get("id")
                identifier = resp_data.get("identifier")
                logger.info(
                    "Created Paperclip task %s (%s) for agent %s (cycle=%s)",
                    identifier or issue_id or "unknown",
                    title,
                    agent_id,
                    cycle_id or "adhoc",
                )
                self.update_agent_state(
                    agent_id,
                    status="triggered",
                    reason=f"Task assigned ({identifier or issue_id or 'created'})",
                    cycle_id=cycle_id,
                    paperclip_status="running",
                )
                return {
                    "status": "SUCCESS",
                    "agent_id": agent_id,
                    "issue_id": issue_id,
                    "identifier": identifier,
                    "response": resp_data,
                }
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            detail = _extract_http_error_detail(err_body)
            reason = f"HTTP {e.code}: {detail}" if detail else f"HTTP {e.code}"
            logger.error("HTTP error creating task for agent %s: %s %s", agent_id, e.code, err_body)
            self.update_agent_state(agent_id, status="error", reason=reason, cycle_id=cycle_id)
            result: Dict[str, Any] = {"status": "ERROR", "agent_id": agent_id, "code": e.code, "reason": reason}
            if detail:
                result["detail"] = detail
            return result
        except Exception as e:
            logger.error("Failed to create Paperclip task for agent %s: %s", agent_id, e)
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
    ) -> Dict[str, Any]:
        """
        Wakes the specified Paperclip agent.
        When `task_title` and `task_description` are provided, creates an assigned Paperclip
        issue (status='todo') so the agent wakes with PAPERCLIP_TASK_ID and full instructions
        instead of a contextless ctx:none heartbeat. Otherwise calls heartbeat/invoke.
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

            if task_title and task_description:
                return self.create_agent_task(
                    agent_id=agent_id,
                    title=task_title,
                    description=task_description,
                    cycle_id=cycle_id,
                    priority=task_priority,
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
        if agent_key == "tariq":
            title = f"[Trade L1 Technical] {flow_type} ({cycle_id}): {symbols_str}"
            analysis_example = (
                '{"agent": "Tariq", "passed": true, "s_tech": 85.0, '
                '"indicators": {"rsi": 54.0}, "rationale": "Technical summary"}'
            )
            role_instr = "Perform L1 Technical Analysis (trend, momentum, support/resistance, S_tech 0-100)."
        else:
            title = f"[Trade L1 Sentiment] {flow_type} ({cycle_id}): {symbols_str}"
            analysis_example = (
                '{"agent": "Nawwar", "passed": true, "s_sent_norm": 82.0, '
                '"buyout_hard_block": false, "news_source": "finnhub", "rationale": "Sentiment summary"}'
            )
            role_instr = "Perform L1 Sentiment & Corporate Buyout Screening (S_sent_norm 0-100, buyout_hard_block)."

        description = (
            f"Pipeline Cycle: `{cycle_id}`\n"
            f"Flow Type: `{flow_type}`\n"
            f"Symbols: `{symbols_str}`\n\n"
            f"### Objective\n{role_instr}\n\n"
            f"### Bridge API Instructions\n"
            f"Use header `Authorization: Bearer $PAPERCLIP_BRIDGE_SECRET` for all Bridge requests.\n"
            f"1. Fetch `PENDING_L1` candidates:\n"
            f"   `GET {base}/api/v1/agents/candidates?cycle_id={cycle_id}`\n"
            f"2. Submit your deliberation for **each** symbol in the cycle:\n"
            f"   `POST {base}/api/v1/agents/deliberations`\n"
            f"   ```json\n"
            f"   {{\n"
            f"     \"cycle_id\": \"{cycle_id}\",\n"
            f"     \"symbol\": \"US.NVDA\",\n"
            f"     \"agent\": \"{agent_key}\",\n"
            f"     \"analysis\": {analysis_example},\n"
            f"     \"wake_next\": true\n"
            f"   }}\n"
            f"   ```\n"
            f"3. Mark this Paperclip task `done` after submitting all symbols.\n"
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
        if flow_type == "SELL":
            analysis_example = '{"agent": "Haziq", "held_action": "HOLD", "reason": "Maintain position"}'
            decision_note = 'For `SELL` positions, set `"held_action"` to `"HOLD"` or `"EXIT_REQUEST"` (with `"quantity"`).'
        else:
            analysis_example = (
                '{"agent": "Haziq", "passed": true, "s_total": 86.0, '
                '"entry_price": 145.0, "stop_loss_price": 135.0, "take_profit_price": 165.0, '
                '"quantity": 10, "rationale": "Synthesis summary"}'
            )
            decision_note = 'For `BUY` candidates, set `"passed": true/false` with `s_total`, sizing, SL, and TP.'

        eval_summary = json.dumps(l1_evaluations[:10], default=str)
        description = (
            f"Pipeline Cycle: `{cycle_id}`\n"
            f"Flow Type: `{flow_type}`\n"
            f"Symbols: `{symbols_str}`\n\n"
            f"### L1 Summary\n```json\n{eval_summary}\n```\n\n"
            f"### Bridge API Instructions\n"
            f"Use header `Authorization: Bearer $PAPERCLIP_BRIDGE_SECRET`.\n"
            f"1. Inspect candidates & L1 deliberations:\n"
            f"   - `GET {base}/api/v1/agents/candidates?cycle_id={cycle_id}`\n"
            f"   - `GET {base}/api/v1/agents/deliberations?cycle_id={cycle_id}`\n"
            f"2. {decision_note}\n"
            f"3. Submit L2 decision for each symbol:\n"
            f"   `POST {base}/api/v1/agents/deliberations`\n"
            f"   ```json\n"
            f"   {{\n"
            f"     \"cycle_id\": \"{cycle_id}\",\n"
            f"     \"symbol\": \"{symbols[0] if symbols else 'US.NVDA'}\",\n"
            f"     \"agent\": \"haziq\",\n"
            f"     \"analysis\": {analysis_example},\n"
            f"     \"wake_next\": true\n"
            f"   }}\n"
            f"   ```\n"
            f"4. Mark this Paperclip task `done` after submitting.\n"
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
        description = (
            f"Pipeline Cycle: `{cycle_id}`\n"
            f"Symbol: `{symbol}`\n"
            f"Flow Type: `BUY`\n\n"
            f"### L2 Order Proposal\n```json\n{proposal_summary}\n```\n\n"
            f"### Bridge API Instructions\n"
            f"Use header `Authorization: Bearer $PAPERCLIP_BRIDGE_SECRET`.\n"
            f"1. Review deliberations: `GET {base}/api/v1/agents/deliberations?cycle_id={cycle_id}&symbol={symbol}`\n"
            f"2. Audit against the 10 Hard Rules and submit:\n"
            f"   `POST {base}/api/v1/agents/deliberations`\n"
            f"   ```json\n"
            f"   {{\n"
            f"     \"cycle_id\": \"{cycle_id}\",\n"
            f"     \"symbol\": \"{symbol}\",\n"
            f"     \"agent\": \"danial\",\n"
            f"     \"analysis\": {{\n"
            f"       \"agent\": \"Danial\",\n"
            f"       \"passed\": true,\n"
            f"       \"rule_checks\": [],\n"
            f"       \"order_request\": {{\"client_order_id\": \"ORD-{cycle_id}-{symbol}\", \"symbol\": \"{symbol}\", \"order_side\": \"BUY\", \"quantity\": 1, \"entry_price\": 100.0, \"stop_loss_price\": 95.0}}\n"
            f"     }},\n"
            f"     \"wake_next\": true\n"
            f"   }}\n"
            f"   ```\n"
            f"3. Mark this Paperclip task `done` after submitting.\n"
        )
        return title[:180], description

    def dispatch_l1_agents(
        self,
        candidates: List[Dict[str, Any]],
        cycle_id: Optional[str] = None,
        flow_type: str = "BUY"
    ) -> Dict[str, Any]:
        """
        Wakes L1 Tariq and L1 Nawwar in parallel to evaluate candidates (Buying or Selling) on-demand.
        """
        symbols = [c.get("symbol") for c in candidates if c.get("symbol")]
        logger.info(
            "[Dispatcher] Dispatching on-demand L1 %s analysis for %d candidates (cycle=%s) to Tariq & Nawwar...",
            flow_type, len(candidates), cycle_id or "adhoc"
        )
        ctx = {
            "cycle_id": cycle_id,
            "flow_type": flow_type,
            "symbols": symbols,
        } if cycle_id else None

        tariq_kwargs: Dict[str, Any] = {"context": ctx} if ctx else {}
        nawwar_kwargs: Dict[str, Any] = {"context": ctx} if ctx else {}
        if cycle_id:
            t_title, t_desc = self._build_l1_task_spec("tariq", cycle_id, flow_type, symbols)
            n_title, n_desc = self._build_l1_task_spec("nawwar", cycle_id, flow_type, symbols)
            tariq_kwargs.update({"task_title": t_title, "task_description": t_desc})
            nawwar_kwargs.update({"task_title": n_title, "task_description": n_desc})

        res_tariq = self._skip_if_remote_active(TARIQ_AGENT_ID, cycle_id=cycle_id) or self.invoke_agent_heartbeat(
            TARIQ_AGENT_ID, reason="l1_technical_analysis", **tariq_kwargs
        )
        res_nawwar = self._skip_if_remote_active(NAWWAR_AGENT_ID, cycle_id=cycle_id) or self.invoke_agent_heartbeat(
            NAWWAR_AGENT_ID, reason="l1_sentiment_analysis", **nawwar_kwargs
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
        symbols = [e.get("symbol") for e in l1_evaluations if e.get("symbol")]
        logger.info(
            "[Dispatcher] Aggregating %d L1 %s evaluations (cycle=%s) and waking L2 Haziq in batch...",
            len(l1_evaluations), flow_type, cycle_id or "adhoc"
        )
        ctx = {
            "cycle_id": cycle_id,
            "flow_type": flow_type,
            "symbols": symbols,
        } if cycle_id else None
        kwargs: Dict[str, Any] = {"context": ctx} if ctx else {}
        if cycle_id:
            h_title, h_desc = self._build_l2_task_spec(cycle_id, flow_type, symbols, l1_evaluations)
            kwargs.update({"task_title": h_title, "task_description": h_desc})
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
        kwargs: Dict[str, Any] = {"context": ctx} if ctx else {}
        if cycle_id:
            d_title, d_desc = self._build_l3_task_spec(cycle_id, symbol, order_proposal)
            kwargs.update({"task_title": d_title, "task_description": d_desc})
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
