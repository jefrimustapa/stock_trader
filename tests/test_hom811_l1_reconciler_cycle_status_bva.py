"""
BVA, regression, and E2E tests for HOM-811:
1. L1 partial-dispatch reconciler when Tariq or Nawwar was SKIPPED_RUNNING.
2. Cycle-scoped agent status snapshots so expired-cycle completions do not appear on the active cycle.
"""

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.paperclip_dispatcher import (
    HAZIQ_AGENT_ID,
    NAWWAR_AGENT_ID,
    TARIQ_AGENT_ID,
    PaperclipDispatcher,
)


def _mock_http_response(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class TestHom811L1ReconcilerAndCycleStatusBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hom811.sqlite"
        self.mock_dispatcher = MagicMock()
        self.mock_dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SKIPPED_RUNNING"},
            "l1_nawwar": {"status": "SUCCESS"},
        }
        self.mock_dispatcher.aggregate_and_wake_haziq.return_value = {
            "l2_haziq": {"status": "SUCCESS"},
        }
        self.mock_dispatcher.get_agent_status.return_value = {"status": "idle"}

        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_positions.return_value = []
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.trd_env = "SIMULATE"

        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.mock_client,
            dispatcher=self.mock_dispatcher,
        )

    def tearDown(self):
        self.pipeline.close()
        self.tmp_dir.cleanup()

    def test_l1_reconciler_wakes_missing_tariq_once_idle(self):
        """Regression: When Tariq was SKIPPED_RUNNING and Nawwar finished, reconciler wakes Tariq once idle."""
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[
                    {"symbol": "US.NVDA", "price": 120.0},
                    {"symbol": "US.AAPL", "price": 210.0},
                ],
                include_active_positions=False,
                force_market_hours=True,
            )
        self.assertEqual(disp["status"], "DISPATCHED_TO_PAPERCLIP")
        cycle_id = disp["cycle_id"]

        # Nawwar completes both symbols -> both sit in L1_NAWWAR_RECEIVED
        self.pipeline.record_agent_deliberation(cycle_id, "US.NVDA", "nawwar", {"passed": True, "s_sent_norm": 82})
        self.pipeline.record_agent_deliberation(cycle_id, "US.AAPL", "nawwar", {"passed": True, "s_sent_norm": 79})

        self.mock_dispatcher.dispatch_l1_agents.reset_mock()
        self.mock_dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "SKIPPED_NOT_TARGETED"},
        }

        # While Tariq is still running old cycle -> reconciler must NOT wake Tariq
        self.mock_dispatcher.get_agent_status.return_value = {"status": "running"}
        res_busy = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_busy["status"], "CYCLE_PENDING_SKIPPED")
        self.assertNotIn("reconciled_l1_agents", res_busy)
        self.mock_dispatcher.dispatch_l1_agents.assert_not_called()

        # Once Tariq is idle -> reconciler wakes Tariq only
        self.mock_dispatcher.get_agent_status.return_value = {"status": "idle"}
        res_idle = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_idle["status"], "CYCLE_PENDING_SKIPPED")
        self.assertEqual(res_idle.get("reconciled_l1_agents"), ["tariq"])
        self.mock_dispatcher.dispatch_l1_agents.assert_called_once()
        call_kwargs = self.mock_dispatcher.dispatch_l1_agents.call_args[1]
        self.assertEqual(call_kwargs["cycle_id"], cycle_id)
        self.assertEqual(call_kwargs["target_agents"], ["tariq"])
        reconciled_syms = [c["symbol"] for c in self.mock_dispatcher.dispatch_l1_agents.call_args[0][0]]
        self.assertEqual(reconciled_syms, ["US.NVDA", "US.AAPL"])

    def test_l1_reconciler_wakes_missing_nawwar_once_idle_and_skips_when_queued(self):
        """BVA: L1_TARIQ_RECEIVED wakes Nawwar when idle and skips when queued."""
        self.mock_dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "SUCCESS"},
            "l1_nawwar": {"status": "SKIPPED_RUNNING"},
        }
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.MSFT", "price": 400.0}],
                include_active_positions=False,
                force_market_hours=True,
            )
        cycle_id = disp["cycle_id"]
        self.pipeline.record_agent_deliberation(cycle_id, "US.MSFT", "tariq", {"passed": True, "s_tech": 88})

        self.mock_dispatcher.dispatch_l1_agents.reset_mock()
        self.mock_dispatcher.get_agent_status.return_value = {"status": "queued"}
        res_queued = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertNotIn("reconciled_l1_agents", res_queued)
        self.mock_dispatcher.dispatch_l1_agents.assert_not_called()

        self.mock_dispatcher.get_agent_status.return_value = {"status": "idle"}
        res_idle = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_idle.get("reconciled_l1_agents"), ["nawwar"])
        self.mock_dispatcher.dispatch_l1_agents.assert_called_once()
        self.assertEqual(self.mock_dispatcher.dispatch_l1_agents.call_args[1]["target_agents"], ["nawwar"])

    def test_l1_reconciler_both_missing_pending_l1_wakes_only_idle_agents(self):
        """BVA: PENDING_L1 with Tariq idle and Nawwar running wakes only Tariq; both idle wakes both."""
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False):
            disp = self.pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.TSLA", "price": 250.0}],
                include_active_positions=False,
                force_market_hours=True,
            )
        cycle_id = disp["cycle_id"]
        self.mock_dispatcher.dispatch_l1_agents.reset_mock()

        def status_side_effect(agent_id, cycle_id=None):
            if agent_id == TARIQ_AGENT_ID:
                return {"status": "idle"}
            if agent_id == NAWWAR_AGENT_ID:
                return {"status": "running"}
            return {"status": "idle"}

        self.mock_dispatcher.get_agent_status.side_effect = status_side_effect
        res_partial = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_partial.get("reconciled_l1_agents"), ["tariq"])
        self.assertEqual(self.mock_dispatcher.dispatch_l1_agents.call_args[1]["target_agents"], ["tariq"])

        self.mock_dispatcher.dispatch_l1_agents.reset_mock()
        self.mock_dispatcher.get_agent_status.side_effect = None
        self.mock_dispatcher.get_agent_status.return_value = {"status": "idle"}
        res_both = self.pipeline._check_or_expire_active_cycle(datetime.now(timezone.utc))
        self.assertEqual(res_both.get("reconciled_l1_agents"), ["tariq", "nawwar"])
        self.assertEqual(self.mock_dispatcher.dispatch_l1_agents.call_args[1]["target_agents"], ["tariq", "nawwar"])

    def test_cycle_scoped_agent_states_ignores_expired_cycle_completion(self):
        """Regression: Late completion from expired cycle N must not show COMPLETED on active cycle N+1."""
        dispatcher = PaperclipDispatcher(api_url="http://mock", api_key="test-key")
        dispatcher.update_agent_state("tariq", status="triggered", reason="Woken CYC-1", cycle_id="CYC-1")
        dispatcher.update_agent_state("tariq", status="skipped_running", reason="Busy on CYC-1", cycle_id="CYC-2")

        # Late completion from CYC-1 arrives after CYC-2 started
        dispatcher.update_agent_state("tariq", status="completed", reason="Deliberation submitted", cycle_id="CYC-1")

        cyc2_states = dispatcher.get_agent_states(refresh_remote=False, cycle_id="CYC-2")
        self.assertEqual(cyc2_states["tariq"]["status"], "skipped_running")
        self.assertNotEqual(cyc2_states["tariq"]["status"], "completed")

        cyc1_states = dispatcher.get_agent_states(refresh_remote=False, cycle_id="CYC-1")
        self.assertEqual(cyc1_states["tariq"]["status"], "completed")

        # Fallback cycle_id=None still returns global snapshot
        fallback_states = dispatcher.get_agent_states(refresh_remote=False)
        self.assertEqual(fallback_states["tariq"]["status"], "completed")

    def test_get_recent_activity_scopes_agent_statuses_to_latest_cycle(self):
        """Regression: get_recent_activity passes latest_cycle_id so old-cycle completions do not leak."""
        dispatcher = PaperclipDispatcher(api_url="http://mock", api_key="")
        pipe = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client, dispatcher=dispatcher)
        try:
            with patch.object(pipe, "get_pause_buying_status", return_value=False):
                d1 = pipe.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 120.0}],
                    include_active_positions=False,
                    force_market_hours=True,
                )
            cyc1 = d1["cycle_id"]
            with sqlite3.connect(str(self.db_path)) as conn:
                conn.execute("UPDATE simulation_cycles SET status = 'STALE_TIMEOUT' WHERE cycle_id = ?", (cyc1,))
                conn.commit()

            with patch.object(pipe, "get_pause_buying_status", return_value=False):
                d2 = pipe.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.AAPL", "price": 210.0}],
                    include_active_positions=False,
                    force_market_hours=True,
                )
            cyc2 = d2["cycle_id"]

            # Expired CYC-1 submits a late deliberation
            pipe.record_agent_deliberation(cyc1, "US.NVDA", "tariq", {"passed": True, "s_tech": 80}, wake_next=False)

            activity = pipe.get_recent_activity(limit=5)
            self.assertEqual(activity["latest_cycle_id"], cyc2)
            self.assertNotEqual(activity["agent_statuses"]["tariq"]["status"], "completed")
            self.assertEqual(activity["agent_statuses"]["tariq"]["status"], "idle")
        finally:
            pipe.close()

    @patch("urllib.request.urlopen")
    def test_dispatch_l1_agents_target_agents_filters_correctly(self, mock_urlopen):
        """BVA: dispatch_l1_agents with target_agents=['tariq'] only wakes Tariq."""
        def side_effect(req, timeout=10.0):
            url = req.full_url
            method = req.get_method()
            if method == "GET" and TARIQ_AGENT_ID in url:
                return _mock_http_response({"id": TARIQ_AGENT_ID, "status": "idle"})
            if method == "POST" and "/issues" in url:
                return _mock_http_response({"id": "issue-tariq-1", "identifier": "HOM-901"})
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

        mock_urlopen.side_effect = side_effect
        dispatcher = PaperclipDispatcher(api_url="http://mock", api_key="test-key")
        res = dispatcher.dispatch_l1_agents(
            [{"symbol": "US.NVDA"}],
            cycle_id="CYC-TARGET",
            flow_type="BUY",
            target_agents=["tariq"],
        )
        self.assertEqual(res["l1_tariq"]["status"], "SUCCESS")
        self.assertEqual(res["l1_nawwar"]["status"], "SKIPPED_NOT_TARGETED")

    def test_cycle_state_eviction_bounded_to_20(self):
        """BVA: _cycle_agent_states keeps at most 20 recent cycles."""
        dispatcher = PaperclipDispatcher(api_url="http://mock", api_key="")
        for i in range(25):
            dispatcher.update_agent_state("tariq", status="triggered", reason=f"c{i}", cycle_id=f"CYC-{i}")
        self.assertLessEqual(len(dispatcher._cycle_agent_states), 20)
        self.assertNotIn("CYC-0", dispatcher._cycle_agent_states)
        self.assertIn("CYC-24", dispatcher._cycle_agent_states)

    @patch("urllib.request.urlopen")
    def test_e2e_partial_l1_reconciler_to_l2_handoff(self, mock_urlopen):
        """E2E: Partial L1 dispatch -> reconciler wakes Tariq -> L1 completes -> L2 Haziq wakes -> activity clean."""
        state = {"tariq_remote": "running", "nawwar_remote": "idle", "haziq_remote": "idle"}

        def side_effect(req, timeout=10.0):
            url = req.full_url
            method = req.get_method()
            if method == "GET" and TARIQ_AGENT_ID in url:
                return _mock_http_response({"id": TARIQ_AGENT_ID, "status": state["tariq_remote"]})
            if method == "GET" and NAWWAR_AGENT_ID in url:
                return _mock_http_response({"id": NAWWAR_AGENT_ID, "status": state["nawwar_remote"]})
            if method == "GET" and HAZIQ_AGENT_ID in url:
                return _mock_http_response({"id": HAZIQ_AGENT_ID, "status": state["haziq_remote"]})
            if method == "GET":
                return _mock_http_response({"id": "other", "status": "idle"})
            if method == "POST" and "/issues" in url:
                return _mock_http_response({"id": "issue-e2e-1", "identifier": "HOM-902"})
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

        mock_urlopen.side_effect = side_effect
        dispatcher = PaperclipDispatcher(api_url="http://mock", api_key="test-key")
        pipe = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client, dispatcher=dispatcher)
        try:
            with patch.object(pipe, "get_pause_buying_status", return_value=False):
                disp = pipe.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 120.0}],
                    include_active_positions=False,
                    force_market_hours=True,
                )
            self.assertEqual(disp["status"], "DISPATCHED_TO_PAPERCLIP")
            cyc_id = disp["cycle_id"]
            self.assertEqual(disp["dispatch"]["l1_tariq"]["status"], "SKIPPED_RUNNING")
            self.assertEqual(disp["dispatch"]["l1_nawwar"]["status"], "SUCCESS")

            # Nawwar submits -> still pending Tariq
            pipe.record_agent_deliberation(cyc_id, "US.NVDA", "nawwar", {"passed": True, "s_sent_norm": 82})

            # Tariq finishes old cycle -> becomes idle -> next dispatch_pipeline_cycle reconciles Tariq
            state["tariq_remote"] = "idle"
            with patch.object(pipe, "get_pause_buying_status", return_value=False):
                rec = pipe.dispatch_pipeline_cycle(
                    candidates=[{"symbol": "US.NVDA", "price": 120.0}],
                    include_active_positions=False,
                    force_market_hours=True,
                )
            self.assertEqual(rec["status"], "CYCLE_PENDING_SKIPPED")
            self.assertEqual(rec["reconciled_l1_agents"], ["tariq"])
            self.assertEqual(rec["reconcile_result"]["l1_tariq"]["status"], "SUCCESS")

            # Tariq submits -> L1 barrier met -> Haziq woken
            res_t = pipe.record_agent_deliberation(cyc_id, "US.NVDA", "tariq", {"passed": True, "s_tech": 85})
            self.assertEqual(res_t["stage_reached"], "L1_PASSED")
            self.assertEqual(res_t["wake"]["l2_haziq"]["status"], "SUCCESS")

            activity = pipe.get_recent_activity(limit=5)
            self.assertEqual(activity["latest_cycle_id"], cyc_id)
            self.assertEqual(activity["agent_statuses"]["tariq"]["status"], "completed")
            self.assertEqual(activity["agent_statuses"]["nawwar"]["status"], "completed")
        finally:
            pipe.close()


if __name__ == "__main__":
    unittest.main()
