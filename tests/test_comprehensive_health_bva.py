"""
Comprehensive BVA, branch, and E2E tests for all 19 health & readiness checks.
"""

import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.config import BridgeConfig
from bridge.src.paperclip_dispatcher import (
    DANIAL_AGENT_ID,
    HAZIQ_AGENT_ID,
    NAWWAR_AGENT_ID,
    TARIQ_AGENT_ID,
)
from bridge.src.routes.health import _probe_paperclip_auth, _reset_paperclip_probe_cache, router as health_router
from bridge.src.security import authenticate_request


class TestComprehensiveHealthBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self._orig = {
            "SHARED_DATA_DIR": BridgeConfig.SHARED_DATA_DIR,
            "AGENT_ACTIVITY_DB": BridgeConfig.AGENT_ACTIVITY_DB,
            "EQUITY_BASELINE_DB": BridgeConfig.EQUITY_BASELINE_DB,
            "WATCHLIST_PATH": BridgeConfig.WATCHLIST_PATH,
            "SENTINEL_STATUS_PATH": BridgeConfig.SENTINEL_STATUS_PATH,
            "OPEND_SESSION_DATA_DIR": BridgeConfig.OPEND_SESSION_DATA_DIR,
            "RSA_KEY_PATH": BridgeConfig.RSA_KEY_PATH,
            "ENABLE_PROTO_ENCRYPT": BridgeConfig.ENABLE_PROTO_ENCRYPT,
            "PAPERCLIP_API_KEY": BridgeConfig.PAPERCLIP_API_KEY,
            "FINNHUB_API_KEY": BridgeConfig.FINNHUB_API_KEY,
        }
        BridgeConfig.SHARED_DATA_DIR = self.tmp_path
        BridgeConfig.AGENT_ACTIVITY_DB = self.tmp_path / "agent_activity.sqlite"
        BridgeConfig.EQUITY_BASELINE_DB = self.tmp_path / "equity_baseline.sqlite"
        BridgeConfig.WATCHLIST_PATH = self.tmp_path / "watchlist.json"
        BridgeConfig.SENTINEL_STATUS_PATH = self.tmp_path / "sentinel_status.json"
        BridgeConfig.OPEND_SESSION_DATA_DIR = self.tmp_path
        BridgeConfig.RSA_KEY_PATH = self.tmp_path / "rsa_key.pem"
        BridgeConfig.RSA_KEY_PATH.write_text("rsa", encoding="utf-8")
        BridgeConfig.ENABLE_PROTO_ENCRYPT = True
        BridgeConfig.PAPERCLIP_API_KEY = "valid-key"
        _reset_paperclip_probe_cache()

        self.app = FastAPI()
        self.app.include_router(health_router)
        self.app.dependency_overrides[authenticate_request] = lambda: "test-caller"
        self.app.state.ready = True
        self.app.state.background_tasks = {}
        self.client = TestClient(self.app)

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(BridgeConfig, k, v)
        _reset_paperclip_probe_cache()
        self.tmp_dir.cleanup()

    def test_paperclip_probe_401_marks_degraded_and_caches_60s(self):
        err = urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)
        with patch("bridge.src.routes.health.urllib.request.urlopen", side_effect=err) as mock_open, \
             patch("bridge.src.routes.health.os.path.exists", return_value=True):
            r1 = self.client.get("/health")
            r2 = self.client.get("/health")
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["status"], "degraded")
        self.assertIn("PAPERCLIP_API_KEY_invalid", r1.json()["warnings"])
        self.assertFalse(r1.json()["checks"]["paperclip_auth_ok"])
        self.assertEqual(mock_open.call_count, 1)  # 60s cache hit on r2
        self.assertEqual(r2.json()["status"], "degraded")

    def test_paperclip_probe_verifies_4_trade_agents_and_200_healthy(self):
        agents_payload = [
            {"id": TARIQ_AGENT_ID, "status": "idle"},
            {"id": NAWWAR_AGENT_ID, "status": "idle"},
            {"id": HAZIQ_AGENT_ID, "status": "idle"},
            {"id": DANIAL_AGENT_ID, "status": "idle"},
        ]
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.read.return_value = json.dumps(agents_payload).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        with patch("bridge.src.routes.health.urllib.request.urlopen", return_value=mock_resp), \
             patch("bridge.src.routes.health.os.path.exists", return_value=True):
            r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["status"], "healthy")
        self.assertTrue(r.json()["checks"]["paperclip_auth_ok"])

    def test_corrupted_screener_config_db_triggers_503_unhealthy(self):
        (self.tmp_path / "screener_config.sqlite").write_text("not-a-sqlite-db", encoding="utf-8")
        with patch("bridge.src.routes.health._probe_paperclip_auth", return_value={"ok": True, "status_code": 200, "error": None, "missing_agents": []}), \
             patch("bridge.src.routes.health.os.path.exists", return_value=True):
            r = self.client.get("/health")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["status"], "unhealthy")
        self.assertFalse(r.json()["checks"]["dbs"]["screener_config"])

    def test_missing_rsa_key_and_dispatch_failures_mark_degraded(self):
        BridgeConfig.RSA_KEY_PATH.unlink()
        conn = sqlite3.connect(str(BridgeConfig.AGENT_ACTIVITY_DB))
        conn.execute("CREATE TABLE simulation_cycles (cycle_id TEXT, status TEXT, dispatch_error TEXT, created_at TEXT)")
        conn.execute("INSERT INTO simulation_cycles VALUES ('CYC-1', 'DISPATCH_FAILED', 'HTTP 401', datetime('now'))")
        conn.commit()
        conn.close()

        with patch("bridge.src.routes.health._probe_paperclip_auth", return_value={"ok": True, "status_code": 200, "error": None, "missing_agents": []}), \
             patch("bridge.src.routes.health.os.path.exists", return_value=True):
            r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "degraded")
        self.assertIn("RSA_KEY_missing", data["warnings"])
        self.assertIn("RECENT_DISPATCH_FAILURES", data["warnings"])
        self.assertEqual(data["checks"]["last_dispatch_error"], "HTTP 401")

    def test_status_reports_quota_idle_mode_watchlist_source_and_finnhub(self):
        (self.tmp_path / ".idle_mode").write_text("1", encoding="utf-8")
        BridgeConfig.WATCHLIST_PATH.write_text(
            json.dumps({"generated_at": datetime.now(timezone.utc).isoformat(), "source": "REAL", "watchlist": []}),
            encoding="utf-8",
        )
        q_conn = sqlite3.connect(str(self.tmp_path / "quota_tracker.sqlite"))
        q_conn.execute("CREATE TABLE kline_symbol_requests (symbol TEXT, expires_at TEXT)")
        q_conn.execute("INSERT INTO kline_symbol_requests VALUES ('US.AAPL', datetime('now', '+10 days'))")
        q_conn.commit()
        q_conn.close()
        BridgeConfig.FINNHUB_API_KEY = "fh-key"

        mock_client = MagicMock()
        mock_client.get_account_info.return_value = {"status": "disconnected", "env": "SIMULATE"}
        mock_client.get_us_market_status.return_value = {"is_open": False}

        with patch("bridge.src.routes.health.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.health._probe_paperclip_auth", return_value={"ok": True, "status_code": 200, "error": None, "missing_agents": []}):
            r = self.client.get("/status")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["opend_idle_mode"])
        self.assertEqual(d["watchlist_source"], "REAL")
        self.assertEqual(d["kline_quota_remaining"], 99)
        self.assertTrue(d["finnhub_configured"])
        self.assertTrue(d["paperclip_auth_ok"])


if __name__ == "__main__":
    unittest.main()
