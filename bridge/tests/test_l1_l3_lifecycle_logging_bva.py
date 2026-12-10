import io
import json
import logging
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

# Ensure bridge/ is on sys.path so `src.*` imports resolve identically to Docker
BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from src.agent_pipeline import AgentPipeline  # noqa: E402
from src.main import FlushingStreamHandler, app, configure_logging  # noqa: E402
from src.paperclip_dispatcher import (  # noqa: E402
    DANIAL_AGENT_ID,
    HAZIQ_AGENT_ID,
    NAWWAR_AGENT_ID,
    TARIQ_AGENT_ID,
    PaperclipDispatcher,
    format_agent_tag,
    format_log_context,
)
from src.routes.logs import AGENT_TIER_REGEXES  # noqa: E402
from src.security import authenticate_request  # noqa: E402


class _ListLogHandler(logging.Handler):
    """Captures formatted log records for assertion."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[tuple[int, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append((record.levelno, self.format(record)))


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.length = len(body)

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestL1L3LifecycleLoggingBVA(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_bridge.sqlite"
        self.config_db_path = Path(self._tmpdir.name) / "screener_config.sqlite"
        self.log_handler = _ListLogHandler()
        self.log_handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        root = logging.getLogger()
        self._prev_handlers = list(root.handlers)
        self._prev_level = root.level
        root.setLevel(logging.DEBUG)
        root.addHandler(self.log_handler)

    def tearDown(self) -> None:
        root = logging.getLogger()
        root.removeHandler(self.log_handler)
        root.handlers = self._prev_handlers
        root.setLevel(self._prev_level)
        self._tmpdir.cleanup()

    def _messages(self) -> list[str]:
        return [msg for _, msg in self.log_handler.records]

    def test_format_agent_tag_and_context_bva(self) -> None:
        self.assertEqual(format_agent_tag("tariq"), "[Tariq] [L1]")
        self.assertEqual(format_agent_tag(TARIQ_AGENT_ID), "[Tariq] [L1]")
        self.assertEqual(format_agent_tag("nawwar"), "[Nawwar] [L1]")
        self.assertEqual(format_agent_tag(NAWWAR_AGENT_ID), "[Nawwar] [L1]")
        self.assertEqual(format_agent_tag("haziq"), "[Haziq] [L2]")
        self.assertEqual(format_agent_tag(HAZIQ_AGENT_ID), "[Haziq] [L2]")
        self.assertEqual(format_agent_tag("danial"), "[Danial] [L3]")
        self.assertEqual(format_agent_tag(DANIAL_AGENT_ID), "[Danial] [L3]")
        self.assertEqual(format_agent_tag(""), "[Dispatcher]")
        self.assertEqual(format_agent_tag(None), "[Dispatcher]")
        self.assertEqual(format_agent_tag("unknown-agent"), "[Dispatcher]")

        self.assertEqual(format_log_context(None, None), "run_id=none ticker=N/A")
        self.assertEqual(format_log_context("", "   "), "run_id=none ticker=N/A")
        self.assertEqual(
            format_log_context("CYC-1", "US.NVDA", duration_ms=12.345),
            "run_id=CYC-1 ticker=US.NVDA duration_ms=12.35",
        )

        # Verify every agent tag matches the dashboard/bridge AGENT_TIER_REGEXES
        for key in ("tariq", "nawwar", "haziq", "danial"):
            tag = format_agent_tag(key)
            self.assertIsNotNone(AGENT_TIER_REGEXES[key].search(tag), f"{tag} failed regex for {key}")

    def test_configure_logging_flushes_stdout_and_stderr(self) -> None:
        fake_out = MagicMock(wraps=io.StringIO())
        fake_err = MagicMock(wraps=io.StringIO())
        with patch.object(sys, "stdout", fake_out), patch.object(sys, "stderr", fake_err):
            configure_logging()
            root = logging.getLogger()
            self.assertTrue(all(isinstance(h, FlushingStreamHandler) for h in root.handlers))
            test_logger = logging.getLogger("test.flush")
            test_logger.info("[Tariq] [L1] flush stdout check")
            test_logger.error("[Danial] [L3] flush stderr check")
            self.assertGreaterEqual(fake_out.flush.call_count, 1)
            self.assertGreaterEqual(fake_err.flush.call_count, 1)

    def test_dispatcher_success_and_error_branches(self) -> None:
        disp = PaperclipDispatcher(
            api_url="https://paperclip.local",
            api_key="test-key",
            company_id="comp-1",
            project_id="proj-1",
        )

        # 1. Success heartbeat invoke
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b'{"ok": true}', 200)):
            res = disp.invoke_agent_heartbeat(
                TARIQ_AGENT_ID,
                reason="l1_technical_analysis",
                context={"cycle_id": "CYC-OK", "symbols": ["US.NVDA"]},
            )
        self.assertEqual(res["status"], "SUCCESS")
        msgs = "\n".join(self._messages())
        self.assertIn("[Tariq] [L1] TRIGGER run_id=CYC-OK ticker=US.NVDA", msgs)
        self.assertIn("[Tariq] [L1] COMPLETION run_id=CYC-OK ticker=US.NVDA duration_ms=", msgs)
        self.assertIsNotNone(AGENT_TIER_REGEXES["tariq"].search(msgs))

        # 2. 401 Unauthorized HTTPError
        self.log_handler.records.clear()
        http_err = urllib.error.HTTPError(
            url="https://paperclip.local/api/agents/x/heartbeat/invoke",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b'{"error": "Unauthorized"}'),
        )
        with patch("urllib.request.urlopen", side_effect=http_err):
            res_401 = disp.invoke_agent_heartbeat(
                NAWWAR_AGENT_ID,
                context={"cycle_id": "CYC-401", "symbol": "US.AAPL"},
            )
        self.assertEqual(res_401["status"], "ERROR")
        self.assertEqual(res_401["code"], 401)
        msgs = "\n".join(self._messages())
        self.assertIn("[Nawwar] [L1] FAILURE run_id=CYC-401 ticker=US.AAPL duration_ms=", msgs)
        self.assertIn("http_status=401", msgs)

        # 3. TimeoutError
        self.log_handler.records.clear()
        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            res_to = disp.invoke_agent_heartbeat(
                HAZIQ_AGENT_ID,
                context={"cycle_id": "CYC-TO", "symbol": "US.MSFT"},
            )
        self.assertEqual(res_to["status"], "ERROR")
        msgs = "\n".join(self._messages())
        self.assertIn("[Haziq] [L2] FAILURE run_id=CYC-TO ticker=US.MSFT duration_ms=", msgs)
        self.assertIn("timed out", msgs)

        # 4. Malformed JSON response
        self.log_handler.records.clear()
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b"{bad-json", 200)):
            res_bad_json = disp.create_agent_task(
                DANIAL_AGENT_ID,
                title="Audit",
                description="Desc",
                cycle_id="CYC-JSON",
                ticker="US.AMD",
            )
        self.assertEqual(res_bad_json["status"], "ERROR")
        msgs = "\n".join(self._messages())
        self.assertIn("[Danial] [L3] FAILURE run_id=CYC-JSON ticker=US.AMD duration_ms=", msgs)
        self.assertIn("error=malformed_json", msgs)

        # 5. SKIPPED_RUNNING remote active
        self.log_handler.records.clear()
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b'{"status": "running"}', 200)):
            res_skip = disp._skip_if_remote_active(TARIQ_AGENT_ID, cycle_id="CYC-RUN", ticker="US.TSLA")
        self.assertEqual(res_skip["status"], "SKIPPED_RUNNING")
        self.assertIn("[Tariq] [L1] SKIPPED_RUNNING run_id=CYC-RUN ticker=US.TSLA", "\n".join(self._messages()))

        # 6. IN_PROGRESS_SKIPPED (in-flight lock)
        self.log_handler.records.clear()
        disp.set_in_flight(HAZIQ_AGENT_ID, True)
        res_inflight = disp.invoke_agent_heartbeat(
            HAZIQ_AGENT_ID,
            context={"cycle_id": "CYC-LOCK", "symbol": "US.NVDA"},
        )
        disp.set_in_flight(HAZIQ_AGENT_ID, False)
        self.assertEqual(res_inflight["status"], "IN_PROGRESS_SKIPPED")
        self.assertIn("[Haziq] [L2] SKIPPED_IN_FLIGHT run_id=CYC-LOCK ticker=US.NVDA", "\n".join(self._messages()))

        # 7. Empty candidates + no API key
        self.log_handler.records.clear()
        disp_nokey = PaperclipDispatcher(api_url="https://paperclip.local", api_key="")
        res_empty = disp_nokey.dispatch_l1_agents([], cycle_id="CYC-EMPTY", flow_type="BUY")
        self.assertEqual(res_empty["l1_tariq"]["status"], "SKIPPED")
        msgs = "\n".join(self._messages())
        self.assertIn("SKIPPED_EMPTY_CANDIDATES run_id=CYC-EMPTY ticker=N/A", msgs)
        self.assertIn("[Tariq] [L1] SKIPPED_NO_API_KEY run_id=CYC-EMPTY ticker=N/A", msgs)
        self.assertIn("[Nawwar] [L1] SKIPPED_NO_API_KEY run_id=CYC-EMPTY ticker=N/A", msgs)

    def _make_pipeline(self, pause_buying: bool = False) -> AgentPipeline:
        fake_moomoo = MagicMock()
        fake_moomoo.is_connected.return_value = False
        fake_moomoo.get_account_equity.return_value = 100000.0
        fake_moomoo.query_positions.return_value = []
        disp = PaperclipDispatcher(
            api_url="https://paperclip.local",
            api_key="test-key",
            company_id="comp-1",
            project_id="proj-1",
        )
        pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=fake_moomoo,
            dispatcher=disp,
        )
        pipeline.get_pause_buying_status = lambda: pause_buying  # type: ignore[method-assign]
        return pipeline

    def test_pipeline_skip_and_handoff_visibility(self) -> None:
        pipeline = self._make_pipeline(pause_buying=False)

        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b'{"id":"iss-1","identifier":"HOM-1"}', 200)):
            cyc = pipeline.dispatch_pipeline_cycle(
                candidates=[{"symbol": "US.NVDA", "price": 120.0}],
                include_active_positions=False,
                force_market_hours=True,
                wake_agents=True,
            )
            cycle_id = cyc["cycle_id"]

            # L1 rejection between Tariq/Nawwar and Haziq
            pipeline.record_agent_deliberation(cycle_id, "US.NVDA", "tariq", {"passed": False, "s_tech": 40.0})
            pipeline.record_agent_deliberation(cycle_id, "US.NVDA", "nawwar", {"passed": True, "s_sent_norm": 80.0})
            msgs = "\n".join(self._messages())
            self.assertIn(f"[Haziq] [L2] SKIPPED_HANDOFF run_id={cycle_id} ticker=US.NVDA reason=REJECTED_TARIQ_TECHNICAL_SCORE", msgs)

            # L2 rejection between Haziq and Danial
            self.log_handler.records.clear()
            pipeline.record_agent_deliberation(cycle_id, "US.AAPL", "haziq", {"passed": False, "s_total": 55.0})
            msgs = "\n".join(self._messages())
            self.assertIn(f"[Danial] [L3] SKIPPED_HANDOFF run_id={cycle_id} ticker=US.AAPL reason=REJECTED_HAZIQ_COMPOSITE_THRESHOLD", msgs)

            # Pause buying active blocks Danial L4 execution
            self.log_handler.records.clear()
            pipeline.get_pause_buying_status = lambda: True  # type: ignore[method-assign]
            res_paused = pipeline.record_agent_deliberation(cycle_id, "US.MSFT", "danial", {"passed": True})
            self.assertEqual(res_paused["final_decision"], "ABORTED_L4_PAUSE_BUYING_ACTIVE")
            msgs = "\n".join(self._messages())
            self.assertIn(f"[Danial] [L3] SKIPPED_PAUSE_BUYING run_id={cycle_id} ticker=US.MSFT", msgs)

            # Malformed stored JSON in agent_deliberations triggers FAILURE log
            self.log_handler.records.clear()
            with pipeline._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO agent_deliberations (
                        cycle_id, symbol, timestamp, stage_reached, final_decision,
                        tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit
                    ) VALUES (?, 'US.BAD', '2026-12-10T00:00:00Z', 'L1_PENDING', 'PENDING', '{bad', '{}', '{}', '{}')
                    """,
                    (cycle_id,),
                )
                conn.commit()
            with self.assertRaises(ValueError):
                pipeline.record_agent_deliberation(cycle_id, "US.BAD", "nawwar", {"passed": True})
            msgs = "\n".join(self._messages())
            self.assertIn(f"[Nawwar] [L1] FAILURE run_id={cycle_id} ticker=US.BAD duration_ms=", msgs)

    def test_e2e_fastapi_full_l1_to_l3_run(self) -> None:
        pipeline = self._make_pipeline(pause_buying=False)
        pipeline._submit_approved_buy_order = lambda **kwargs: {  # type: ignore[method-assign]
            "order_id": "ORD-E2E-1",
            "client_order_id": "CLI-E2E-1",
            "status": "SUBMITTED",
        }

        app.dependency_overrides[authenticate_request] = lambda: "test-user"
        try:
            with patch("src.routes.agents.get_agent_pipeline", return_value=pipeline), \
                 patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(b'{"id":"iss-e2e","identifier":"HOM-99"}', 200)):
                client = TestClient(app)

                run_resp = client.post(
                    "/api/v1/agents/pipeline-run",
                    json={
                        "candidates": [{"symbol": "US.NVDA", "price": 130.0}],
                        "include_active_positions": False,
                        "force_market_hours": True,
                        "wake_agents": True,
                    },
                )
                self.assertEqual(run_resp.status_code, 200)
                cycle_id = run_resp.json()["cycle_id"]

                for agent_name, analysis in (
                    ("tariq", {"passed": True, "s_tech": 85.0}),
                    ("nawwar", {"passed": True, "s_sent_norm": 82.0}),
                    ("haziq", {"passed": True, "s_total": 84.0, "entry_price": 130.0, "stop_loss_price": 122.0, "take_profit_price": 150.0, "allocated_shares": 5}),
                    ("danial", {"passed": True, "order_request": {"symbol": "US.NVDA", "entry_price": 130.0, "stop_loss_price": 122.0, "quantity": 5}}),
                ):
                    r = client.post(
                        "/api/v1/agents/deliberations",
                        json={
                            "cycle_id": cycle_id,
                            "symbol": "US.NVDA",
                            "agent": agent_name,
                            "analysis": analysis,
                            "wake_next": True,
                        },
                    )
                    self.assertEqual(r.status_code, 200, r.text)

                # Invalid agent triggers 400 + structured FAILURE log
                bad_r = client.post(
                    "/api/v1/agents/deliberations",
                    json={
                        "cycle_id": cycle_id,
                        "symbol": "US.NVDA",
                        "agent": "unknown",
                        "analysis": {},
                    },
                )
                self.assertEqual(bad_r.status_code, 400)
        finally:
            app.dependency_overrides.clear()

        msgs = "\n".join(self._messages())
        for expected_tag in ("[Tariq] [L1]", "[Nawwar] [L1]", "[Haziq] [L2]", "[Danial] [L3]"):
            self.assertIn(f"{expected_tag} TRIGGER run_id={cycle_id} ticker=US.NVDA", msgs)
            self.assertIn(f"{expected_tag} COMPLETION run_id={cycle_id} ticker=US.NVDA duration_ms=", msgs)
        for tier_key in ("dispatcher", "tariq", "nawwar", "haziq", "danial"):
            self.assertIsNotNone(AGENT_TIER_REGEXES[tier_key].search(msgs))


if __name__ == "__main__":
    unittest.main()
