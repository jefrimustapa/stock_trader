"""
Unit and BVA tests for HOM-544:
- Skip waking Paperclip agents that are currently running or queued.
- Configurable agent dispatch interval (10..3600s) via screener_config.sqlite.
- Dispatch loop countdown telemetry and per-agent Paperclip status in get_recent_activity().
"""

import io
import json
import logging
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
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


class TestHom544RunningGuardAndTelemetryBVA(unittest.TestCase):
    def setUp(self):
        self.dispatcher = PaperclipDispatcher(
            api_url="https://test.crew.example",
            api_key="test-key",
        )
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "agent_activity.sqlite"
        self.orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.SHARED_DATA_DIR = Path(self.tmp_dir.name)

    def tearDown(self):
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared_dir
        self.tmp_dir.cleanup()

    @patch("urllib.request.urlopen")
    def test_dispatch_l1_skips_running_and_queued_wakes_idle(self, mock_urlopen):
        """Running/queued agents must be skipped with SKIPPED_RUNNING; idle agents are woken."""
        def side_effect(req, timeout=10.0):
            url = req.full_url
            method = req.get_method()
            if method == "GET" and TARIQ_AGENT_ID in url:
                return _mock_http_response({"id": TARIQ_AGENT_ID, "status": "running"})
            if method == "GET" and NAWWAR_AGENT_ID in url:
                return _mock_http_response({"id": NAWWAR_AGENT_ID, "status": "queued"})
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

        mock_urlopen.side_effect = side_effect

        res = self.dispatcher.dispatch_l1_agents([{"symbol": "US.NVDA"}], cycle_id="CYC-1")
        self.assertEqual(res["l1_tariq"]["status"], "SKIPPED_RUNNING")
        self.assertEqual(res["l1_nawwar"]["status"], "SKIPPED_RUNNING")

        states = self.dispatcher.get_agent_states(refresh_remote=False)
        self.assertEqual(states["tariq"]["status"], "skipped_running")
        self.assertEqual(states["nawwar"]["status"], "skipped_running")

    @patch("urllib.request.urlopen")
    def test_dispatch_l1_wakes_idle_agent_and_skips_running_peer(self, mock_urlopen):
        """Mixed state: Tariq running -> skipped; Nawwar idle -> woken."""
        def side_effect(req, timeout=10.0):
            url = req.full_url
            method = req.get_method()
            if method == "GET" and TARIQ_AGENT_ID in url:
                return _mock_http_response({"id": TARIQ_AGENT_ID, "status": "running"})
            if method == "GET" and NAWWAR_AGENT_ID in url:
                return _mock_http_response({"id": NAWWAR_AGENT_ID, "status": "idle"})
            if method == "POST" and "/issues" in url:
                return _mock_http_response({"id": "issue-nawwar-1", "identifier": "HOM-999"})
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")

        mock_urlopen.side_effect = side_effect

        res = self.dispatcher.dispatch_l1_agents([{"symbol": "US.AAPL"}], cycle_id="CYC-2")
        self.assertEqual(res["l1_tariq"]["status"], "SKIPPED_RUNNING")
        self.assertEqual(res["l1_nawwar"]["status"], "SUCCESS")

        states = self.dispatcher.get_agent_states(refresh_remote=False)
        self.assertEqual(states["tariq"]["status"], "skipped_running")
        self.assertEqual(states["nawwar"]["status"], "triggered")

    @patch("urllib.request.urlopen")
    def test_haziq_and_danial_skip_when_running(self, mock_urlopen):
        """L2 Haziq and L3 Danial also respect the Paperclip running-guard."""
        def side_effect(req, timeout=10.0):
            url = req.full_url
            if req.get_method() == "GET" and HAZIQ_AGENT_ID in url:
                return _mock_http_response({"id": HAZIQ_AGENT_ID, "status": "running"})
            if req.get_method() == "GET" and DANIAL_AGENT_ID in url:
                return _mock_http_response({"id": DANIAL_AGENT_ID, "status": "running"})
            raise AssertionError(f"Unexpected HTTP call: {req.get_method()} {url}")

        mock_urlopen.side_effect = side_effect

        res_haziq = self.dispatcher.aggregate_and_wake_haziq([{"symbol": "US.MSFT"}], cycle_id="CYC-3")
        res_danial = self.dispatcher.haziq_wake_danial({"symbol": "US.MSFT"}, cycle_id="CYC-3")

        self.assertEqual(res_haziq["l2_haziq"]["status"], "SKIPPED_RUNNING")
        self.assertEqual(res_danial["l3_danial"]["status"], "SKIPPED_RUNNING")

    def test_dispatch_interval_bva_clamping_and_live_reload(self):
        """BVA for agent_dispatch_interval_seconds: default 60, min 10, max 3600, live SQLite update."""
        # Missing DB -> default 60
        self.assertEqual(BridgeConfig.get_agent_dispatch_interval_seconds(), 60)

        config_db = Path(self.tmp_dir.name) / "screener_config.sqlite"
        conn = sqlite3.connect(str(config_db))
        conn.execute(
            "CREATE TABLE screener_config (id INTEGER PRIMARY KEY, agent_dispatch_interval_seconds INTEGER)"
        )
        conn.execute("INSERT INTO screener_config (id, agent_dispatch_interval_seconds) VALUES (1, 10)")
        conn.commit()
        self.assertEqual(BridgeConfig.get_agent_dispatch_interval_seconds(), 10)

        # Below min -> clamped to 10
        conn.execute("UPDATE screener_config SET agent_dispatch_interval_seconds = 9 WHERE id = 1")
        conn.commit()
        self.assertEqual(BridgeConfig.get_agent_dispatch_interval_seconds(), 10)

        # Max boundary -> 3600
        conn.execute("UPDATE screener_config SET agent_dispatch_interval_seconds = 3600 WHERE id = 1")
        conn.commit()
        self.assertEqual(BridgeConfig.get_agent_dispatch_interval_seconds(), 3600)

        # Above max -> clamped to 3600
        conn.execute("UPDATE screener_config SET agent_dispatch_interval_seconds = 3601 WHERE id = 1")
        conn.commit()
        self.assertEqual(BridgeConfig.get_agent_dispatch_interval_seconds(), 3600)

        # Live change -> 25
        conn.execute("UPDATE screener_config SET agent_dispatch_interval_seconds = 25 WHERE id = 1")
        conn.commit()
        conn.close()
        self.assertEqual(BridgeConfig.get_agent_dispatch_interval_seconds(), 25)

    def test_pipeline_telemetry_and_agent_statuses_in_activity(self):
        """get_recent_activity() exposes dispatch_telemetry and agent_statuses."""
        mock_moomoo = MagicMock()
        mock_moomoo.is_connected.return_value = False
        pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=mock_moomoo,
            dispatcher=self.dispatcher,
        )
        pipeline.update_dispatch_telemetry(
            loop_state="sleeping",
            interval_seconds=45,
            last_dispatch_at="2026-12-06T16:00:00+00:00",
            next_dispatch_at="2026-12-06T16:00:45+00:00",
        )
        self.dispatcher.update_agent_state("tariq", "skipped_running", reason="Skipped: running", cycle_id="CYC-9")

        activity = pipeline.get_recent_activity(limit=5)
        self.assertIn("dispatch_telemetry", activity)
        self.assertIn("agent_statuses", activity)
        self.assertEqual(activity["dispatch_telemetry"]["loop_state"], "sleeping")
        self.assertEqual(activity["dispatch_telemetry"]["next_dispatch_at"], "2026-12-06T16:00:45+00:00")
        self.assertEqual(activity["agent_statuses"]["tariq"]["status"], "skipped_running")
        self.assertIn("nawwar", activity["agent_statuses"])
        self.assertIn("haziq", activity["agent_statuses"])
        self.assertIn("danial", activity["agent_statuses"])

    def test_bridge_logging_routes_info_to_stdout_and_warning_to_stderr(self):
        """Regression (HOM-544): INFO logs must go to stdout, WARNING/ERROR to stderr."""
        from bridge.src.main import configure_logging

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        root_logger = logging.getLogger()
        orig_handlers = list(root_logger.handlers)
        orig_level = root_logger.level
        try:
            with patch.object(sys, "stdout", out_buf), patch.object(sys, "stderr", err_buf):
                configure_logging()
                test_logger = logging.getLogger("test.hom544.logging")
                test_logger.info("info-check")
                test_logger.warning("warn-check")
                test_logger.error("error-check")
        finally:
            root_logger.handlers = orig_handlers
            root_logger.setLevel(orig_level)

        self.assertIn("info-check", out_buf.getvalue())
        self.assertNotIn("info-check", err_buf.getvalue())
        self.assertIn("warn-check", err_buf.getvalue())
        self.assertIn("error-check", err_buf.getvalue())
        self.assertNotIn("warn-check", out_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
