"""
BVA, unit, and Compose env-isolation tests for HOM-552.
Verifies:
1. PaperclipDispatcher surfaces HTTP error details from HTTPError bodies.
2. docker-compose.yml loads PAPERCLIP_API_KEY for mcp-bridge from .env (env_file)
   and cannot inherit a calling shell's PAPERCLIP_API_KEY JWT.
"""

import io
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from bridge.src.paperclip_dispatcher import (
    PaperclipDispatcher,
    TARIQ_AGENT_ID,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_http_error(code: int, body: bytes, msg: str = "Error") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url="https://test.crew.example/api/agents/test/heartbeat/invoke",
        code=code,
        msg=msg,
        hdrs=None,
        fp=io.BytesIO(body),
    )


class TestDispatcherHttpErrorDetailBVA(unittest.TestCase):
    def setUp(self):
        self.dispatcher = PaperclipDispatcher(
            api_url="https://test.crew.example",
            api_key="pcp_board_test_key",
        )

    @patch("urllib.request.urlopen")
    def test_http_403_json_error_detail_surfaced(self, mock_urlopen):
        mock_urlopen.side_effect = _make_http_error(
            403, b'{"error":"Agent can only invoke itself"}'
        )

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID, reason="l1_technical_analysis")
        self.assertEqual(res["status"], "ERROR")
        self.assertEqual(res["code"], 403)
        self.assertEqual(res["detail"], "Agent can only invoke itself")
        self.assertEqual(res["reason"], "HTTP 403: Agent can only invoke itself")

        state = self.dispatcher.get_agent_states()["tariq"]
        self.assertEqual(state["status"], "error")
        self.assertEqual(state["reason"], "HTTP 403: Agent can only invoke itself")

    @patch("urllib.request.urlopen")
    def test_http_401_json_message_detail_surfaced(self, mock_urlopen):
        mock_urlopen.side_effect = _make_http_error(
            401, b'{"message":"Unauthorized"}'
        )

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID)
        self.assertEqual(res["reason"], "HTTP 401: Unauthorized")
        self.assertEqual(res["detail"], "Unauthorized")

    @patch("urllib.request.urlopen")
    def test_http_403_json_detail_field_surfaced(self, mock_urlopen):
        mock_urlopen.side_effect = _make_http_error(
            403, b'{"detail":"Forbidden scope"}'
        )

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID)
        self.assertEqual(res["reason"], "HTTP 403: Forbidden scope")
        self.assertEqual(res["detail"], "Forbidden scope")

    @patch("urllib.request.urlopen")
    def test_http_502_plain_text_body_surfaced(self, mock_urlopen):
        mock_urlopen.side_effect = _make_http_error(502, b"  Bad Gateway \n")

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID)
        self.assertEqual(res["reason"], "HTTP 502: Bad Gateway")
        self.assertEqual(res["detail"], "Bad Gateway")

    @patch("urllib.request.urlopen")
    def test_http_500_empty_body_omits_colon(self, mock_urlopen):
        mock_urlopen.side_effect = _make_http_error(500, b"")

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID)
        self.assertEqual(res["reason"], "HTTP 500")
        self.assertNotIn("detail", res)

    @patch("urllib.request.urlopen")
    def test_http_error_long_body_truncated(self, mock_urlopen):
        long_msg = "x" * 250
        mock_urlopen.side_effect = _make_http_error(500, long_msg.encode("utf-8"))

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID)
        self.assertLessEqual(len(res["detail"]), 200)
        self.assertTrue(res["detail"].endswith("..."))

    @patch("urllib.request.urlopen")
    def test_http_error_invalid_utf8_bytes_safe(self, mock_urlopen):
        mock_urlopen.side_effect = _make_http_error(500, b"\xff\xfeinvalid")

        res = self.dispatcher.invoke_agent_heartbeat(TARIQ_AGENT_ID)
        self.assertEqual(res["status"], "ERROR")
        self.assertTrue(res["reason"].startswith("HTTP 500: "))


class TestDockerComposeApiKeyIsolation(unittest.TestCase):
    def test_compose_file_uses_env_file_and_no_shell_paperclip_api_key(self):
        compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertNotIn("PAPERCLIP_API_KEY=${PAPERCLIP_API_KEY", compose_text)
        self.assertIn("env_file:", compose_text)
        self.assertIn(".env", compose_text)

    @unittest.skipUnless(shutil.which("docker"), "docker CLI not available")
    def test_docker_compose_config_ignores_shell_paperclip_api_key(self):
        compose_src = REPO_ROOT / "docker-compose.yml"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            shutil.copy2(compose_src, tmp_path / "docker-compose.yml")
            (tmp_path / ".env").write_text(
                "\n".join([
                    "PAPERCLIP_BRIDGE_SECRET=test-bridge-secret",
                    "BRIDGE_SERVICE_TOKEN=test-service-token",
                    "AUTHENTIK_CLIENT_ID=stock-trader",
                    "PAPERCLIP_API_KEY=pcp_board_from_dotenv",
                ]) + "\n",
                encoding="utf-8",
            )

            env = os.environ.copy()
            env["PAPERCLIP_API_KEY"] = "eyJ_shell_agent_jwt_should_not_override"

            proc = subprocess.run(
                ["docker", "compose", "config"],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertNotIn("eyJ_shell_agent_jwt_should_not_override", proc.stdout)
            self.assertIn("pcp_board_from_dotenv", proc.stdout)
