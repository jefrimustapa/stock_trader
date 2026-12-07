"""
Unit, BVA & Integration Tests for HOM-555:
- Bridge <-> Trader agent Paperclip task handoff (Tariq, Nawwar, Haziq, Danial)
- Feedback loop via /api/v1/agents/candidates and /api/v1/agents/deliberations
- 60s dispatch spam guard (CYCLE_PENDING_SKIPPED) and stale-cycle timeout (STALE_TIMEOUT)
- Cycle completion on terminal rejection / HOLD / execution
"""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.main import app
from bridge.src.paperclip_dispatcher import (
    DANIAL_AGENT_ID,
    HAZIQ_AGENT_ID,
    NAWWAR_AGENT_ID,
    TARIQ_AGENT_ID,
    PaperclipDispatcher,
)


def _mock_http_response(payload: dict, status: int = 200):
    raw = json.dumps(payload).encode("utf-8")
    resp = MagicMock()
    resp.status = status
    resp.length = len(raw)
    resp.read.return_value = raw
    cm = MagicMock()
    cm.__enter__.return_value = resp
    return cm


class TestHom555BridgeTraderHandoffBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hom555.sqlite"
        self.dispatcher = PaperclipDispatcher(
            api_url="https://test.crew.example",
            api_key="test-paperclip-key",
            company_id="comp-123",
            project_id="proj-456",
            bridge_base_url="http://127.0.0.1:8005",
        )
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.trd_env = "SIMULATE"
        self.mock_client.submit_order.return_value = {"order_id": "OPEND-BUY-555", "status": "SUBMITTED"}

    def tearDown(self):
        self.tmp_dir.cleanup()

    @patch("urllib.request.urlopen")
    def test_dispatch_l1_creates_assigned_paperclip_tasks_with_context(self, mock_urlopen):
        """L1 dispatch with cycle_id creates assigned Paperclip issues for Tariq & Nawwar."""
        posted_bodies = []

        def side_effect(req, timeout=10.0):
            url = req.full_url
            method = req.get_method()
            if method == "GET":
                return _mock_http_response({"status": "idle"})
            if method == "POST" and url.endswith("/api/companies/comp-123/issues"):
                body = json.loads(req.data.decode("utf-8"))
                posted_bodies.append(body)
                return _mock_http_response({
                    "id": f"issue-{len(posted_bodies)}",
                    "identifier": f"HOM-90{len(posted_bodies)}",
                })
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

        mock_urlopen.side_effect = side_effect

        res = self.dispatcher.dispatch_l1_agents(
            [{"symbol": "US.NVDA"}, {"symbol": "US.AAPL"}],
            cycle_id="CYC-20261207-170000-abc123",
            flow_type="BUY",
        )

        self.assertEqual(res["l1_tariq"]["status"], "SUCCESS")
        self.assertEqual(res["l1_tariq"]["issue_id"], "issue-1")
        self.assertEqual(res["l1_nawwar"]["status"], "SUCCESS")
        self.assertEqual(res["l1_nawwar"]["issue_id"], "issue-2")
        self.assertEqual(len(posted_bodies), 2)

        for body, expected_agent in zip(posted_bodies, [TARIQ_AGENT_ID, NAWWAR_AGENT_ID]):
            self.assertEqual(body["assigneeAgentId"], expected_agent)
            self.assertEqual(body["projectId"], "proj-456")
            self.assertEqual(body["status"], "todo")
            self.assertIn("CYC-20261207-170000-abc123", body["description"])
            self.assertIn("US.NVDA", body["description"])
            self.assertIn("http://127.0.0.1:8005/api/v1/agents/candidates", body["description"])
            self.assertIn("http://127.0.0.1:8005/api/v1/agents/deliberations", body["description"])
            self.assertIn("$PAPERCLIP_BRIDGE_SECRET", body["description"])

    @patch("urllib.request.urlopen")
    def test_l2_haziq_and_l3_danial_create_assigned_paperclip_tasks(self, mock_urlopen):
        """L2 Haziq and L3 Danial handoffs create assigned Paperclip issues when cycle_id is set."""
        posted_bodies = []

        def side_effect(req, timeout=10.0):
            if req.get_method() == "GET":
                return _mock_http_response({"status": "idle"})
            if req.get_method() == "POST" and req.full_url.endswith("/api/companies/comp-123/issues"):
                body = json.loads(req.data.decode("utf-8"))
                posted_bodies.append(body)
                return _mock_http_response({"id": f"issue-{len(posted_bodies)}", "identifier": f"HOM-91{len(posted_bodies)}"})
            raise AssertionError(f"Unexpected HTTP call: {req.get_method()} {req.full_url}")

        mock_urlopen.side_effect = side_effect

        res_haziq = self.dispatcher.aggregate_and_wake_haziq(
            [{"symbol": "US.NVDA", "tariq": {"passed": True}, "nawwar": {"passed": True}}],
            cycle_id="CYC-555",
            flow_type="BUY",
        )
        res_danial = self.dispatcher.haziq_wake_danial(
            {"symbol": "US.NVDA", "haziq": {"passed": True}},
            cycle_id="CYC-555",
        )

        self.assertEqual(res_haziq["l2_haziq"]["status"], "SUCCESS")
        self.assertEqual(res_danial["l3_danial"]["status"], "SUCCESS")
        self.assertEqual(posted_bodies[0]["assigneeAgentId"], HAZIQ_AGENT_ID)
        self.assertIn("CYC-555", posted_bodies[0]["description"])
        self.assertEqual(posted_bodies[1]["assigneeAgentId"], DANIAL_AGENT_ID)
        self.assertIn("US.NVDA", posted_bodies[1]["description"])

    def test_dispatch_spam_guard_skips_active_cycle_and_recovers_on_stale_timeout(self):
        """60s dispatch loop skips while DISPATCHED_TO_PAPERCLIP is active, then recovers after stale timeout."""
        mock_disp = MagicMock()
        mock_disp.dispatch_l1_agents.return_value = {"l1_tariq": {"status": "SUCCESS"}, "l1_nawwar": {"status": "SUCCESS"}}
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client, dispatcher=mock_disp)

        try:
            with patch.object(pipeline, "get_pause_buying_status", return_value=False):
                first = pipeline.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 140.0}],
                    force_market_hours=True,
                )
            self.assertEqual(first["status"], "DISPATCHED_TO_PAPERCLIP")
            first_cycle_id = first["cycle_id"]
            self.assertEqual(mock_disp.dispatch_l1_agents.call_count, 1)

            # Second call immediately after -> CYCLE_PENDING_SKIPPED
            with patch.object(pipeline, "get_pause_buying_status", return_value=False):
                second = pipeline.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 140.0}],
                    force_market_hours=True,
                )
            self.assertEqual(second["status"], "CYCLE_PENDING_SKIPPED")
            self.assertEqual(second["active_cycle_id"], first_cycle_id)
            self.assertEqual(mock_disp.dispatch_l1_agents.call_count, 1)

            # Age the active cycle past AGENT_CYCLE_STALE_TIMEOUT_SECONDS -> marks STALE_TIMEOUT and dispatches new cycle
            stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=BridgeConfig.AGENT_CYCLE_STALE_TIMEOUT_SECONDS + 60)).isoformat()
            with sqlite3.connect(str(self.db_path)) as conn:
                conn.execute("UPDATE simulation_cycles SET created_at = ? WHERE cycle_id = ?", (stale_ts, first_cycle_id))
                conn.commit()

            with patch.object(pipeline, "get_pause_buying_status", return_value=False):
                third = pipeline.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 141.0}],
                    force_market_hours=True,
                )
            self.assertEqual(third["status"], "DISPATCHED_TO_PAPERCLIP")
            self.assertNotEqual(third["cycle_id"], first_cycle_id)
            self.assertEqual(mock_disp.dispatch_l1_agents.call_count, 2)

            with sqlite3.connect(str(self.db_path)) as conn:
                row = conn.execute("SELECT status FROM simulation_cycles WHERE cycle_id = ?", (first_cycle_id,)).fetchone()
                self.assertEqual(row[0], "STALE_TIMEOUT")
        finally:
            pipeline.close()

    def test_cycle_marked_completed_when_all_candidates_reach_terminal_rejection(self):
        """When all candidates are rejected at L1/L2 (no order placed), cycle status transitions to COMPLETED."""
        mock_disp = MagicMock()
        mock_disp.dispatch_l1_agents.return_value = {"l1_tariq": {"status": "SUCCESS"}, "l1_nawwar": {"status": "SUCCESS"}}
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client, dispatcher=mock_disp)

        try:
            with patch.object(pipeline, "get_pause_buying_status", return_value=False):
                disp = pipeline.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.AAPL", "price": 180.0}],
                    force_market_hours=True,
                )
            cycle_id = disp["cycle_id"]

            pipeline.record_agent_deliberation(cycle_id, "US.AAPL", "tariq", {"agent": "Tariq", "passed": False, "s_tech": 30.0})
            # Only Tariq submitted so far -> cycle still DISPATCHED_TO_PAPERCLIP
            with sqlite3.connect(str(self.db_path)) as conn:
                status_mid = conn.execute("SELECT status FROM simulation_cycles WHERE cycle_id = ?", (cycle_id,)).fetchone()[0]
            self.assertEqual(status_mid, "DISPATCHED_TO_PAPERCLIP")

            # Nawwar submits -> both L1 done, rejected -> cycle transitions to COMPLETED
            pipeline.record_agent_deliberation(cycle_id, "US.AAPL", "nawwar", {"agent": "Nawwar", "passed": True, "s_sent_norm": 80.0})
            with sqlite3.connect(str(self.db_path)) as conn:
                status_end = conn.execute("SELECT status FROM simulation_cycles WHERE cycle_id = ?", (cycle_id,)).fetchone()[0]
            self.assertEqual(status_end, "COMPLETED")

            # Next dispatch proceeds immediately without CYCLE_PENDING_SKIPPED
            with patch.object(pipeline, "get_pause_buying_status", return_value=False):
                next_disp = pipeline.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.MSFT", "price": 410.0}],
                    force_market_hours=True,
                )
            self.assertEqual(next_disp["status"], "DISPATCHED_TO_PAPERCLIP")
        finally:
            pipeline.close()

    def test_candidates_status_filter_and_full_feedback_loop_api(self):
        """E2E API: GET /candidates?status=PENDING_L1 filters properly and POST /deliberations advances cycle."""
        mock_disp = MagicMock()
        mock_disp.dispatch_l1_agents.return_value = {"l1_tariq": {"status": "SUCCESS"}}
        mock_disp.aggregate_and_wake_haziq.return_value = {"l2_haziq": {"status": "SUCCESS"}}
        pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client, dispatcher=mock_disp)

        try:
            with patch.object(BridgeConfig, "PAPERCLIP_BRIDGE_SECRET", "test-secret"), \
                 patch("bridge.src.routes.agents.get_agent_pipeline", return_value=pipeline):
                client = TestClient(app)
                headers = {"Authorization": "Bearer test-secret"}

                resp_run = client.post(
                    "/api/v1/agents/pipeline-run",
                    json={"candidates": [{"symbol": "US.NVDA", "price": 145.0}], "force_market_hours": True},
                    headers=headers,
                )
                self.assertEqual(resp_run.status_code, 200)
                cycle_id = resp_run.json()["cycle_id"]

                resp_pending = client.get(f"/api/v1/agents/candidates?cycle_id={cycle_id}&status=PENDING_L1", headers=headers)
                self.assertEqual(resp_pending.status_code, 200)
                self.assertEqual(resp_pending.json()["count"], 1)

                client.post(
                    "/api/v1/agents/deliberations",
                    json={"cycle_id": cycle_id, "symbol": "US.NVDA", "agent": "tariq", "analysis": {"passed": True, "s_tech": 88.0}},
                    headers=headers,
                )
                # No longer PENDING_L1
                resp_pending_after = client.get(f"/api/v1/agents/candidates?cycle_id={cycle_id}&status=PENDING_L1", headers=headers)
                self.assertEqual(resp_pending_after.status_code, 200)
                self.assertEqual(resp_pending_after.json()["count"], 0)
        finally:
            pipeline.close()


if __name__ == "__main__":
    unittest.main()
