"""
Unit & Boundary Value Analysis (BVA) Test Suite for Container Logs Viewer (HOM-408 / Issue #36)
Covers SDLC Step 3:
- BVA for limit/all_time/start_time/end_time/before cursor pagination and Docker fallback
- BVA for container whitelist mapping and invalid container rejection (400)
- BVA for log level detection and filtering (ALL, INFO, WARN, ERROR, DEBUG)
- BVA for keyword search filtering (case-insensitive substring match)
- Secret sanitization verification (tokens, passwords, JWTs, ANSI codes)
- Docker stream demultiplexing (8-byte header demux and raw fallback)
"""

import importlib
import logging
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import bridge.src.config as config_mod
from bridge.src.config import BridgeConfig
from bridge.src.persistent_logs import (
    SanitizingRotatingFileHandler,
    UTCRFC3339Formatter,
    detect_stream_from_line,
    read_persistent_log_records,
)
from bridge.src.routes.logs import (
    CONTAINER_MAP,
    AVAILABLE_SERVICES,
    sanitize_log_text,
    detect_log_level,
    demux_docker_stream,
    parse_rfc3339_timestamp,
    get_container_logs,
    router,
)
from bridge.src.security import authenticate_request


class TestLogsSanitizationAndParsing(unittest.TestCase):
    """Tests log string sanitization, level detection, and Docker stream demuxing."""

    def setUp(self):
        BridgeConfig.BRIDGE_SERVICE_TOKEN = "super-secret-service-token-777"
        BridgeConfig.PAPERCLIP_BRIDGE_SECRET = "super-secret-bridge-token-888"
        BridgeConfig.PAPERCLIP_API_KEY = "super-secret-api-key-999"

    def test_sanitize_env_secrets_masked(self):
        raw = "Connecting with token super-secret-service-token-777 and api key super-secret-api-key-999"
        sanitized = sanitize_log_text(raw)
        self.assertNotIn("super-secret-service-token-777", sanitized)
        self.assertNotIn("super-secret-api-key-999", sanitized)
        self.assertIn("[REDACTED_SECRET]", sanitized)

    def test_sanitize_bearer_and_jwt_tokens(self):
        jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.doNotLeakThisSignature"
        raw = f"Header: Bearer {jwt} processed successfully."
        sanitized = sanitize_log_text(raw)
        self.assertNotIn("doNotLeakThisSignature", sanitized)
        self.assertIn("[REDACTED", sanitized)

    def test_sanitize_password_json_and_query(self):
        raw1 = 'User payload: {"login_account": "trader1", "password": "MySecretPassword123!"}'
        raw2 = "Connecting to redis://user:SecretPass999@localhost:6379"
        raw3 = "POST /login?user=admin&password=HiddenPassword456"

        s1 = sanitize_log_text(raw1)
        s2 = sanitize_log_text(raw2)
        s3 = sanitize_log_text(raw3)

        self.assertNotIn("MySecretPassword123!", s1)
        self.assertNotIn("HiddenPassword456", s3)
        self.assertIn("[REDACTED]", s1)
        self.assertIn("[REDACTED]", s3)

    def test_sanitize_strips_ansi_codes(self):
        ansi_str = "\x1b[31m[ERROR]\x1b[0m Connection \x1b[1;32mfailed\x1b[0m"
        clean = sanitize_log_text(ansi_str)
        self.assertNotIn("\x1b[31m", clean)
        self.assertNotIn("\x1b[0m", clean)
        self.assertEqual(clean, "[ERROR] Connection failed")

    def test_detect_log_level_bva(self):
        self.assertEqual(detect_log_level("[ERROR] Connection aborted"), "ERROR")
        self.assertEqual(detect_log_level("2026-11-27 ERROR: Failed to place order"), "ERROR")
        self.assertEqual(detect_log_level("[WARN] Slippage exceeded 0.5%"), "WARN")
        self.assertEqual(detect_log_level("[WARNING] High volatility detected"), "WARN")
        self.assertEqual(detect_log_level("[DEBUG] Checking cache entry US.AAPL"), "DEBUG")
        self.assertEqual(detect_log_level("[INFO] Tariq evaluated 5 candidates"), "INFO")
        self.assertEqual(detect_log_level("Ordinary unformatted output"), "INFO")

    def test_demux_docker_stream_multiplexed(self):
        # Frame 1: stdout, 18 bytes
        msg1 = b"Stdout line one\n"
        header1 = struct.pack(">BxxxI", 1, len(msg1))

        # Frame 2: stderr, 18 bytes
        msg2 = b"Stderr error msg\n"
        header2 = struct.pack(">BxxxI", 2, len(msg2))

        payload = header1 + msg1 + header2 + msg2
        records = demux_docker_stream(payload)

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["stream"], "stdout")
        self.assertEqual(records[0]["raw"], "Stdout line one")
        self.assertEqual(records[1]["stream"], "stderr")
        self.assertEqual(records[1]["raw"], "Stderr error msg")

    def test_demux_docker_stream_raw_fallback(self):
        raw = b"Unframed raw log message line 1\nUnframed raw log message line 2\n"
        records = demux_docker_stream(raw)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["raw"], "Unframed raw log message line 1")
        self.assertEqual(records[1]["raw"], "Unframed raw log message line 2")

    def test_parse_rfc3339_timestamp(self):
        line = "2026-11-27T00:22:19.964681288Z [INFO] Engine started successfully"
        ts, msg = parse_rfc3339_timestamp(line)
        self.assertEqual(ts, "2026-11-27T00:22:19.964681288Z")
        self.assertEqual(msg, "[INFO] Engine started successfully")

        # Line without timestamp
        line2 = "[INFO] Plain line without timestamp"
        ts2, msg2 = parse_rfc3339_timestamp(line2)
        self.assertIsNone(ts2)
        self.assertEqual(msg2, line2)


class TestContainerLogsEndpointBVA(unittest.TestCase):
    """BVA tests for container mapping, tail limits, and filtering logic."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_log_file = BridgeConfig.BRIDGE_LOG_FILE
        self._orig_log_dir = BridgeConfig.BRIDGE_LOG_DIR
        self._orig_backup_count = BridgeConfig.BRIDGE_LOG_BACKUP_COUNT
        BridgeConfig.BRIDGE_SERVICE_TOKEN = "test-token"
        BridgeConfig.PAPERCLIP_BRIDGE_SECRET = "test-secret"
        BridgeConfig.DOCKER_SOCKET_PATH = "/var/run/docker.sock"
        BridgeConfig.BRIDGE_LOG_DIR = Path(self._tmpdir.name)
        BridgeConfig.BRIDGE_LOG_FILE = Path(self._tmpdir.name) / "bridge.log"
        BridgeConfig.BRIDGE_LOG_BACKUP_COUNT = 3

    def tearDown(self):
        BridgeConfig.BRIDGE_LOG_FILE = self._orig_log_file
        BridgeConfig.BRIDGE_LOG_DIR = self._orig_log_dir
        BridgeConfig.BRIDGE_LOG_BACKUP_COUNT = self._orig_backup_count
        self._tmpdir.cleanup()

    def test_container_whitelist_mapping(self):
        self.assertEqual(CONTAINER_MAP["bridge"], "stock_mcp_bridge")
        self.assertEqual(CONTAINER_MAP["daemon"], "stock_screener_daemon")
        self.assertEqual(CONTAINER_MAP["dashboard"], "stock_trading_dashboard")
        self.assertEqual(CONTAINER_MAP["opend"], "stock_moomoo_opend")

    @patch("bridge.src.routes.logs.os.path.exists", return_value=True)
    @patch("bridge.src.routes.logs.UnixSocketHTTPConnection")
    def test_invalid_container_returns_400(self, mock_conn, mock_exists):
        with self.assertRaises(HTTPException) as ctx:
            get_container_logs(
                container="malicious_container_name",
                start_time=None,
                end_time=None,
                all_time=True,
                limit=50,
                before=None,
                level="ALL",
                search=None,
                agent_tier=None,
                caller="test_caller",
            )
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("Invalid container", ctx.exception.detail)

    @patch("bridge.src.routes.logs.os.path.exists", return_value=True)
    @patch("bridge.src.routes.logs.UnixSocketHTTPConnection")
    def test_docker_fallback_filtering(self, mock_conn_cls, mock_exists):
        # No persistent file exists -> falls back to Docker Engine API
        mock_conn = MagicMock()
        mock_conn_cls.return_value = mock_conn
        mock_res = MagicMock()
        mock_res.status = 200

        sample_lines = [
            b"2026-11-27T00:01:00Z [INFO] System initialized\n",
            b"2026-11-27T00:02:00Z [WARN] Memory usage at 75%\n",
            b"2026-11-27T00:03:00Z [ERROR] Broker connection dropped\n",
            b"2026-11-27T00:04:00Z [INFO] Tariq evaluated AAPL\n",
            b"2026-11-27T00:05:00Z [DEBUG] Cache cleared\n",
        ]
        raw_payload = b"".join(struct.pack(">BxxxI", 1, len(l)) + l for l in sample_lines)
        mock_res.read.return_value = raw_payload
        mock_conn.getresponse.return_value = mock_res

        # 1. Level filter: ERROR
        res_error = get_container_logs(
            container="bridge",
            start_time=None,
            end_time=None,
            all_time=True,
            limit=100,
            before=None,
            level="ERROR",
            search=None,
            agent_tier=None,
            caller="test_caller",
        )
        self.assertEqual(res_error["log_source"], "docker")
        self.assertEqual(res_error["total_lines"], 1)
        self.assertEqual(res_error["total_matching"], 1)
        self.assertEqual(res_error["returned_lines"], 1)
        self.assertEqual(res_error["logs"][0]["level"], "ERROR")
        self.assertIn("Broker connection dropped", res_error["logs"][0]["message"])

        # 2. Level filter: WARN
        res_warn = get_container_logs(
            container="bridge",
            start_time=None,
            end_time=None,
            all_time=True,
            limit=100,
            before=None,
            level="WARN",
            search=None,
            agent_tier=None,
            caller="test_caller",
        )
        self.assertEqual(res_warn["returned_lines"], 1)
        self.assertEqual(res_warn["logs"][0]["level"], "WARN")

        # 3. Keyword filter: "Tariq"
        res_search = get_container_logs(
            container="bridge",
            start_time=None,
            end_time=None,
            all_time=True,
            limit=100,
            before=None,
            level="ALL",
            search="tariq",
            agent_tier=None,
            caller="test_caller",
        )
        self.assertEqual(res_search["returned_lines"], 1)
        self.assertIn("Tariq", res_search["logs"][0]["message"])

        # 4. Keyword filter: nonexistent substring
        res_empty = get_container_logs(
            container="bridge",
            start_time=None,
            end_time=None,
            all_time=True,
            limit=100,
            before=None,
            level="ALL",
            search="nonexistent_keyword_xyz",
            agent_tier=None,
            caller="test_caller",
        )
        self.assertEqual(res_empty["total_lines"], 0)
        self.assertEqual(res_empty["total_matching"], 0)
        self.assertEqual(res_empty["returned_lines"], 0)


class TestPersistentBridgeLogs(unittest.TestCase):
    """Tests persistent rotated file logging, redaction, multiline parsing, fallback, and E2E API."""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.log_dir = Path(self._tmpdir.name) / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.log_dir / "bridge.log"

        self._orig_log_dir = BridgeConfig.BRIDGE_LOG_DIR
        self._orig_log_file = BridgeConfig.BRIDGE_LOG_FILE
        self._orig_backup_count = BridgeConfig.BRIDGE_LOG_BACKUP_COUNT
        self._orig_max_bytes = BridgeConfig.BRIDGE_LOG_MAX_BYTES
        self._orig_docker_sock = BridgeConfig.DOCKER_SOCKET_PATH
        self._orig_token = BridgeConfig.BRIDGE_SERVICE_TOKEN
        self._orig_api_key = BridgeConfig.PAPERCLIP_API_KEY

        BridgeConfig.BRIDGE_LOG_DIR = self.log_dir
        BridgeConfig.BRIDGE_LOG_FILE = self.log_file
        BridgeConfig.BRIDGE_LOG_BACKUP_COUNT = 5
        BridgeConfig.BRIDGE_LOG_MAX_BYTES = 1024 * 1024
        BridgeConfig.BRIDGE_SERVICE_TOKEN = "persist-secret-token-999"
        BridgeConfig.PAPERCLIP_API_KEY = "pcp_board_secret_value_123"
        BridgeConfig.DOCKER_SOCKET_PATH = "/nonexistent/docker.sock"

    def tearDown(self):
        BridgeConfig.BRIDGE_LOG_DIR = self._orig_log_dir
        BridgeConfig.BRIDGE_LOG_FILE = self._orig_log_file
        BridgeConfig.BRIDGE_LOG_BACKUP_COUNT = self._orig_backup_count
        BridgeConfig.BRIDGE_LOG_MAX_BYTES = self._orig_max_bytes
        BridgeConfig.DOCKER_SOCKET_PATH = self._orig_docker_sock
        BridgeConfig.BRIDGE_SERVICE_TOKEN = self._orig_token
        BridgeConfig.PAPERCLIP_API_KEY = self._orig_api_key
        self._tmpdir.cleanup()

    def test_persistent_handler_writes_rfc3339_and_redacts_secrets(self):
        handler = SanitizingRotatingFileHandler(
            filename=str(self.log_file),
            maxBytes=10240,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(UTCRFC3339Formatter())

        test_logger = logging.getLogger("test.persistent.redact")
        test_logger.setLevel(logging.INFO)
        test_logger.propagate = False
        test_logger.handlers = [handler]
        try:
            test_logger.info(
                "[Dispatcher] TRIGGER api_key=pcp_board_secret_value_123 "
                "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.secretSig "
                "token persist-secret-token-999 password=MyRawPassword!"
            )
            handler.flush()
        finally:
            handler.close()
            test_logger.handlers = []

        disk_content = self.log_file.read_text(encoding="utf-8")
        self.assertNotIn("pcp_board_secret_value_123", disk_content)
        self.assertNotIn("persist-secret-token-999", disk_content)
        self.assertNotIn("secretSig", disk_content)
        self.assertNotIn("MyRawPassword!", disk_content)
        self.assertIn("[REDACTED", disk_content)

        ts, msg = parse_rfc3339_timestamp(disk_content.strip())
        self.assertIsNotNone(ts)
        self.assertTrue(ts.endswith("Z"))
        self.assertIn("[Dispatcher] TRIGGER", msg)

    def test_rotation_order_and_dynamic_override(self):
        handler = SanitizingRotatingFileHandler(
            filename=str(self.log_file),
            maxBytes=160,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(UTCRFC3339Formatter())

        test_logger = logging.getLogger("test.persistent.rotate")
        test_logger.setLevel(logging.INFO)
        test_logger.propagate = False
        test_logger.handlers = [handler]
        try:
            for i in range(6):
                test_logger.info("[Dispatcher] Cycle %d payload %s", i, "x" * 60)
                handler.flush()
        finally:
            handler.close()
            test_logger.handlers = []

        self.assertTrue((self.log_dir / "bridge.log.1").exists())
        records = read_persistent_log_records(self.log_file, backup_count=2)
        indices = []
        for rec in records:
            for i in range(6):
                if f"Cycle {i} " in rec["raw"]:
                    indices.append(i)
        self.assertTrue(len(indices) >= 2)
        self.assertEqual(indices, sorted(indices))

    def test_stream_mapping_for_levels(self):
        self.assertEqual(detect_stream_from_line("2026-12-25T00:00:00Z [INFO] [BridgeL4] ok"), "stdout")
        self.assertEqual(detect_stream_from_line("2026-12-25T00:00:00Z [WARN] [BridgeL4] warn"), "stderr")
        self.assertEqual(detect_stream_from_line("2026-12-25T00:00:00Z [WARNING] [BridgeL4] warning"), "stderr")
        self.assertEqual(detect_stream_from_line("2026-12-25T00:00:00Z [ERROR] [BridgeL4] err"), "stderr")
        self.assertEqual(detect_stream_from_line("2026-12-25T00:00:00Z [CRITICAL] [BridgeL4] crit"), "stderr")
        self.assertEqual(detect_stream_from_line("2026-12-25T00:00:00Z [INFO] [BridgeL4] msg mentions [ERROR] text"), "stdout")

    def test_multiline_traceback_preserves_timestamp_and_cursor(self):
        self.log_file.write_text(
            "2026-12-20T10:00:00.000000Z [ERROR] [BridgeL4] [Dispatcher] Crash happened\n"
            "Traceback (most recent call last):\n"
            "  File 'app.py', line 42, in run\n"
            "RuntimeError: boom\n"
            "2026-12-20T10:05:00.000000Z [INFO] [BridgeL4] [Dispatcher] Recovered\n",
            encoding="utf-8",
        )

        records = read_persistent_log_records(self.log_file, backup_count=1)
        self.assertEqual(len(records), 2)
        self.assertIn("Traceback", records[0]["raw"])
        self.assertEqual(records[0]["stream"], "stderr")

        # Verify parse_rfc3339_timestamp handles multiline with re.DOTALL
        ts, msg = parse_rfc3339_timestamp(records[0]["raw"])
        self.assertEqual(ts, "2026-12-20T10:00:00.000000Z")
        self.assertIn("RuntimeError: boom", msg)

        # Verify time-range and before cursor preserve multiline traceback
        res = get_container_logs(
            container="bridge",
            start_time="2026-12-20T09:59:00Z",
            end_time="2026-12-20T10:06:00Z",
            all_time=False,
            limit=10,
            before="2026-12-20T10:05:00.000000Z",
            level="ERROR",
            search=None,
            agent_tier="dispatcher",
            caller="test_caller",
        )
        self.assertEqual(res["log_source"], "persistent")
        self.assertEqual(res["returned_lines"], 1)
        self.assertIn("RuntimeError: boom", res["logs"][0]["message"])

    def test_concurrent_missing_rotated_file_skipped_safely(self):
        self.log_file.write_text(
            "2026-12-25T01:00:00.000000Z [INFO] [BridgeL4] [Dispatcher] Active\n",
            encoding="utf-8",
        )
        backup1 = self.log_dir / "bridge.log.1"
        backup1.write_text("2026-12-25T00:00:00.000000Z [INFO] [BridgeL4] Old\n", encoding="utf-8")

        orig_open = Path.open

        def flaky_open(path_self, *args, **kwargs):
            if path_self.name == "bridge.log.1":
                raise FileNotFoundError("rotated mid-read")
            return orig_open(path_self, *args, **kwargs)

        with patch.object(Path, "open", flaky_open):
            records = read_persistent_log_records(self.log_file, backup_count=2)

        self.assertEqual(len(records), 1)
        self.assertIn("Active", records[0]["raw"])

    @patch("bridge.src.routes.logs.os.path.exists", return_value=True)
    @patch("bridge.src.routes.logs.UnixSocketHTTPConnection")
    def test_empty_file_and_unreadable_file_fall_back_to_docker(self, mock_conn_cls, mock_exists):
        mock_conn = MagicMock()
        mock_conn_cls.return_value = mock_conn
        mock_res = MagicMock()
        mock_res.status = 200
        line = b"2026-12-25T02:00:00Z [INFO] From docker\n"
        mock_res.read.return_value = struct.pack(">BxxxI", 1, len(line)) + line
        mock_conn.getresponse.return_value = mock_res

        # Empty persistent file -> falls back to docker
        self.log_file.write_text("", encoding="utf-8")
        res_empty = get_container_logs(
            container="bridge",
            start_time=None,
            end_time=None,
            all_time=True,
            limit=50,
            before=None,
            level="ALL",
            search=None,
            agent_tier=None,
            caller="test_caller",
        )
        self.assertEqual(res_empty["log_source"], "docker")
        self.assertEqual(res_empty["returned_lines"], 1)

        # Unreadable persistent file -> falls back to docker
        with patch("bridge.src.routes.logs.read_persistent_log_records", side_effect=PermissionError("denied")):
            res_err = get_container_logs(
                container="bridge",
                start_time=None,
                end_time=None,
                all_time=True,
                limit=50,
                before=None,
                level="ALL",
                search=None,
                agent_tier=None,
                caller="test_caller",
            )
        self.assertEqual(res_err["log_source"], "docker")
        self.assertEqual(res_err["returned_lines"], 1)

    def test_invalid_env_overrides_fall_back_to_defaults(self):
        orig_max = os.environ.get("BRIDGE_LOG_MAX_BYTES")
        orig_bak = os.environ.get("BRIDGE_LOG_BACKUP_COUNT")
        try:
            for bad_val in ("0", "-5", "abc"):
                os.environ["BRIDGE_LOG_MAX_BYTES"] = bad_val
                os.environ["BRIDGE_LOG_BACKUP_COUNT"] = bad_val
                reloaded = importlib.reload(config_mod)
                self.assertEqual(reloaded.BridgeConfig.BRIDGE_LOG_MAX_BYTES, 10 * 1024 * 1024)
                self.assertEqual(reloaded.BridgeConfig.BRIDGE_LOG_BACKUP_COUNT, 10)

            os.environ["BRIDGE_LOG_MAX_BYTES"] = "2048"
            os.environ["BRIDGE_LOG_BACKUP_COUNT"] = "4"
            reloaded = importlib.reload(config_mod)
            self.assertEqual(reloaded.BridgeConfig.BRIDGE_LOG_MAX_BYTES, 2048)
            self.assertEqual(reloaded.BridgeConfig.BRIDGE_LOG_BACKUP_COUNT, 4)
        finally:
            if orig_max is None:
                os.environ.pop("BRIDGE_LOG_MAX_BYTES", None)
            else:
                os.environ["BRIDGE_LOG_MAX_BYTES"] = orig_max
            if orig_bak is None:
                os.environ.pop("BRIDGE_LOG_BACKUP_COUNT", None)
            else:
                os.environ["BRIDGE_LOG_BACKUP_COUNT"] = orig_bak
            importlib.reload(config_mod)

    def test_configure_logging_handles_unwritable_dir(self):
        import bridge.src.main as main_mod

        root_logger = logging.getLogger()
        orig_handlers = list(root_logger.handlers)
        try:
            root_logger.handlers = []
            with patch.object(Path, "mkdir", side_effect=PermissionError("read-only fs")):
                main_mod.configure_logging()
            # Still configures stdout/stderr handlers without raising
            self.assertGreaterEqual(len(root_logger.handlers), 2)
        finally:
            for h in list(root_logger.handlers):
                if isinstance(h, logging.FileHandler):
                    h.close()
            root_logger.handlers = orig_handlers

    def test_e2e_api_returns_persisted_dispatcher_logs_without_docker_socket(self):
        # Regression + E2E: Docker socket does not exist, yet All Time bridge API returns persisted logs
        handler = SanitizingRotatingFileHandler(
            filename=str(self.log_file),
            maxBytes=10240,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(UTCRFC3339Formatter())

        test_logger = logging.getLogger("test.persistent.e2e")
        test_logger.setLevel(logging.INFO)
        test_logger.propagate = False
        test_logger.handlers = [handler]
        try:
            test_logger.info("[Dispatcher] [Tariq] [L1] Dispatching AAPL analysis cycle=CYC-1")
            test_logger.info("[Haziq] [L2] Evaluating AAPL")
            test_logger.warning("[Danial] [L3] Audit Danial risk check")
            handler.flush()
        finally:
            handler.close()
            test_logger.handlers = []

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[authenticate_request] = lambda: "e2e_tester"
        client = TestClient(app)

        resp = client.get("/api/v1/system/logs?container=bridge&all_time=true&agent_tier=dispatcher")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["log_source"], "persistent")
        self.assertEqual(data["total_matching"], 1)
        self.assertEqual(data["returned_lines"], 1)
        self.assertIn("[Dispatcher]", data["logs"][0]["message"])

        # Pagination check with limit=1
        resp_all = client.get("/api/v1/system/logs?container=bridge&all_time=true&limit=1")
        self.assertEqual(resp_all.status_code, 200)
        page1 = resp_all.json()
        self.assertEqual(page1["total_matching"], 3)
        self.assertTrue(page1["has_more"])
        self.assertIsNotNone(page1["next_cursor"])

        resp_prev = client.get(
            f"/api/v1/system/logs?container=bridge&all_time=true&limit=10&before={page1['next_cursor']}"
        )
        self.assertEqual(resp_prev.status_code, 200)
        self.assertGreaterEqual(resp_prev.json()["returned_lines"], 1)


if __name__ == "__main__":
    unittest.main()
