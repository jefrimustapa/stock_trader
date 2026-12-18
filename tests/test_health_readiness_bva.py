"""
Regression, BVA, and E2E tests for Bridge /health, /status, startup, and sentinel readiness.
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.config import BridgeConfig
from bridge.src.reconciliation import PositionReconciler
from bridge.src.routes.health import router as health_router
from bridge.src.security import authenticate_request


class TestHealthReadinessBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.sentinel_path = self.tmp_path / "sentinel_status.json"
        self.watchlist_path = self.tmp_path / "watchlist.json"
        self.activity_db = self.tmp_path / "agent_activity.sqlite"

        self._orig_api_key = BridgeConfig.PAPERCLIP_API_KEY
        self._orig_sentinel = BridgeConfig.SENTINEL_STATUS_PATH
        self._orig_watchlist = BridgeConfig.WATCHLIST_PATH
        self._orig_activity_db = BridgeConfig.AGENT_ACTIVITY_DB
        self._orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        self._orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        self._orig_rsa_key = BridgeConfig.RSA_KEY_PATH

        BridgeConfig.SHARED_DATA_DIR = self.tmp_path
        BridgeConfig.SENTINEL_STATUS_PATH = self.sentinel_path
        BridgeConfig.WATCHLIST_PATH = self.watchlist_path
        BridgeConfig.AGENT_ACTIVITY_DB = self.activity_db
        BridgeConfig.EQUITY_BASELINE_DB = self.tmp_path / "equity_baseline.sqlite"
        BridgeConfig.RSA_KEY_PATH = self.tmp_path / "rsa_key.pem"
        BridgeConfig.RSA_KEY_PATH.write_text("dummy-key", encoding="utf-8")

        self.app = FastAPI()
        self.app.include_router(health_router)
        self.app.dependency_overrides[authenticate_request] = lambda: "test-caller"
        self.app.state.ready = True
        self.app.state.background_tasks = {}
        self.client = TestClient(self.app)

    def tearDown(self):
        BridgeConfig.PAPERCLIP_API_KEY = self._orig_api_key
        BridgeConfig.SENTINEL_STATUS_PATH = self._orig_sentinel
        BridgeConfig.WATCHLIST_PATH = self._orig_watchlist
        BridgeConfig.AGENT_ACTIVITY_DB = self._orig_activity_db
        BridgeConfig.SHARED_DATA_DIR = self._orig_shared_dir
        BridgeConfig.EQUITY_BASELINE_DB = self._orig_equity_db
        BridgeConfig.RSA_KEY_PATH = self._orig_rsa_key
        self.tmp_dir.cleanup()

    # =========================================================================
    # 1. Import smoke test: bridge.src.main must import without NameError
    # =========================================================================
    def test_main_module_imports_and_lifespan_starts_cleanly(self):
        import importlib
        mod = importlib.import_module("bridge.src.main")
        self.assertTrue(hasattr(mod, "app"))
        orig_bs = BridgeConfig.PAPERCLIP_BRIDGE_SECRET
        orig_st = BridgeConfig.BRIDGE_SERVICE_TOKEN
        try:
            BridgeConfig.PAPERCLIP_BRIDGE_SECRET = "s1"
            BridgeConfig.BRIDGE_SERVICE_TOKEN = "s2"
            with TestClient(mod.app) as tc:
                self.assertTrue(getattr(mod.app.state, "ready", False))
                self.assertIn("agent_pipeline", getattr(mod.app.state, "background_tasks", {}))
                r = tc.get("/health")
                self.assertEqual(r.status_code, 200)
        finally:
            BridgeConfig.PAPERCLIP_BRIDGE_SECRET = orig_bs
            BridgeConfig.BRIDGE_SERVICE_TOKEN = orig_st

    # =========================================================================
    # 2. /health: degraded when PAPERCLIP_API_KEY missing, 503 when task dead
    # =========================================================================
    def test_health_degraded_without_paperclip_key_and_503_on_dead_task(self):
        BridgeConfig.PAPERCLIP_API_KEY = ""
        r_deg = self.client.get("/health")
        self.assertEqual(r_deg.status_code, 200)
        d_deg = r_deg.json()
        self.assertEqual(d_deg["status"], "degraded")
        self.assertIn("PAPERCLIP_API_KEY_missing", d_deg.get("warnings", []))

        BridgeConfig.PAPERCLIP_API_KEY = "test-paperclip-key"
        with patch("bridge.src.routes.health._probe_paperclip_auth", return_value={"ok": True, "status_code": 200, "error": None, "missing_agents": []}), \
             patch("bridge.src.routes.health.os.path.exists", return_value=True):
            r_ok = self.client.get("/health")
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["status"], "healthy")

        dead_task = MagicMock()
        dead_task.done.return_value = True
        dead_task.cancelled.return_value = False
        self.app.state.background_tasks = {"agent_pipeline": dead_task}
        r_503 = self.client.get("/health")
        self.assertEqual(r_503.status_code, 503)
        self.assertEqual(r_503.json()["status"], "unhealthy")

    # =========================================================================
    # 3. /status: survives OpenD connect() failure, checks sentinel_stale BVA
    # =========================================================================
    def test_status_handles_opend_error_and_sentinel_staleness_bva(self):
        mock_client = MagicMock()
        mock_client.connect.side_effect = RuntimeError("OpenD unreachable")
        mock_client.get_account_info.return_value = {
            "status": "disconnected",
            "env": "SIMULATE",
            "account_id": "N/A",
            "cash_balance": None,
            "total_equity": None,
            "buying_power": None,
        }
        mock_client.get_us_market_status.side_effect = RuntimeError("No market status")
        BridgeConfig.PAPERCLIP_API_KEY = ""

        # Boundary 29s -> sentinel_stale=False
        ts_fresh = (datetime.now(timezone.utc) - timedelta(seconds=29)).isoformat()
        self.sentinel_path.write_text(json.dumps({"timestamp": ts_fresh, "status": "ACTIVE"}), encoding="utf-8")
        with patch("bridge.src.routes.health.get_moomoo_client", return_value=mock_client):
            r_fresh = self.client.get("/status")
        self.assertEqual(r_fresh.status_code, 200)
        data_fresh = r_fresh.json()
        self.assertFalse(data_fresh["paperclip_configured"])
        self.assertFalse(data_fresh["sentinel_stale"])

        # Boundary 31s -> sentinel_stale=True
        ts_stale = (datetime.now(timezone.utc) - timedelta(seconds=31)).isoformat()
        self.sentinel_path.write_text(json.dumps({"timestamp": ts_stale, "status": "ACTIVE"}), encoding="utf-8")
        with patch("bridge.src.routes.health.get_moomoo_client", return_value=mock_client):
            r_stale = self.client.get("/status")
        self.assertEqual(r_stale.status_code, 200)
        self.assertTrue(r_stale.json()["sentinel_stale"])

    # =========================================================================
    # 4. validate_secrets logs ERROR when PAPERCLIP_API_KEY missing
    # =========================================================================
    def test_validate_secrets_logs_error_when_paperclip_key_missing(self):
        orig_bs = BridgeConfig.PAPERCLIP_BRIDGE_SECRET
        orig_st = BridgeConfig.BRIDGE_SERVICE_TOKEN
        try:
            BridgeConfig.PAPERCLIP_BRIDGE_SECRET = "s1"
            BridgeConfig.BRIDGE_SERVICE_TOKEN = "s2"
            BridgeConfig.PAPERCLIP_API_KEY = ""
            with self.assertLogs("bridge.src.config", level="ERROR") as cm:
                BridgeConfig.validate_secrets()
            self.assertTrue(any("PAPERCLIP_API_KEY" in m for m in cm.output))
        finally:
            BridgeConfig.PAPERCLIP_BRIDGE_SECRET = orig_bs
            BridgeConfig.BRIDGE_SERVICE_TOKEN = orig_st

    # =========================================================================
    # 5. PositionReconciler.emit_heartbeat uses live trading_mode
    # =========================================================================
    def test_emit_heartbeat_uses_live_trading_mode(self):
        rec = PositionReconciler(status_file=self.sentinel_path, trading_mode="DAY")
        with patch.object(BridgeConfig, "get_trading_mode", return_value="SWING"):
            rec.emit_heartbeat()
        data = json.loads(self.sentinel_path.read_text(encoding="utf-8"))
        self.assertEqual(data["trading_mode"], "SWING")


if __name__ == "__main__":
    unittest.main()
