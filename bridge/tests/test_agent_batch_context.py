import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

# Ensure bridge/ is on sys.path so `src.*` imports resolve identically to Docker
BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from src.main import app  # noqa: E402
from src.paperclip_dispatcher import PaperclipDispatcher  # noqa: E402
from src.security import authenticate_request  # noqa: E402


def _make_candles(count: int = 60) -> list[dict]:
    base_day = datetime.now(timezone.utc).date() - timedelta(days=count)
    candles = []
    for i in range(count):
        close = 100.0 + (i * 0.5)
        candles.append(
            {
                "time_key": (base_day + timedelta(days=i + 1)).isoformat(),
                "open": round(close - 0.4, 2),
                "high": round(close + 0.8, 2),
                "low": round(close - 0.9, 2),
                "close": round(close, 2),
                "volume": 100000 + (i * 1000),
            }
        )
    return candles


class TestAgentBatchContext(unittest.TestCase):
    def setUp(self) -> None:
        app.dependency_overrides[authenticate_request] = lambda: "test-caller"
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def _mock_pipeline(self) -> MagicMock:
        pipeline = MagicMock()
        pipeline.get_pause_buying_status.return_value = False
        pipeline.get_pending_candidates.return_value = {
            "cycle_id": "CYC-TEST-1",
            "count": 2,
            "candidates": [
                {"symbol": "US.AAPL", "status": "PENDING_L1"},
                {"symbol": "US.NVDA", "status": "PENDING_L1"},
            ],
        }
        pipeline.get_deliberations.return_value = {
            "cycle_id": "CYC-TEST-1",
            "deliberations": [{"symbol": "US.AAPL", "tariq": {"s_tech": 85}}],
        }
        return pipeline

    def _mock_moomoo(self) -> MagicMock:
        moomoo = MagicMock()
        moomoo.is_connected.return_value = True
        moomoo.get_history_kline.return_value = {
            "status": "OK",
            "candles": _make_candles(60),
        }
        moomoo.get_news_for_symbol.return_value = {
            "status": "OK",
            "items": [{"title": "Positive earnings outlook"}],
        }
        moomoo.get_earnings_calendar.return_value = {"status": "OK", "earnings": []}
        return moomoo

    def test_cycle_context_tariq_returns_compact_technicals(self) -> None:
        pipeline = self._mock_pipeline()
        moomoo = self._mock_moomoo()

        with (
            patch("src.routes.agents.get_agent_pipeline", return_value=pipeline),
            patch("src.routes.market.get_agent_pipeline", return_value=pipeline),
            patch("src.routes.market.get_moomoo_client", return_value=moomoo),
        ):
            resp = self.client.get(
                "/api/v1/agents/cycle-context?cycle_id=CYC-TEST-1&agent=tariq&trailing_bars=5"
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["symbols"], ["US.AAPL", "US.NVDA"])
        self.assertIn("technicals", body)
        self.assertNotIn("sentiments", body)
        aapl = body["technicals"]["US.AAPL"]
        self.assertNotIn("candles", aapl)
        self.assertEqual(len(aapl["recent_candles"]), 5)
        self.assertIn("rsi_14", aapl["indicators"])
        self.assertIn("ema_20", aapl["indicators"])
        self.assertIn("ema_50", aapl["indicators"])
        self.assertIsNotNone(aapl["atr_14"])

    def test_cycle_context_nawwar_haziq_danial_and_invalid(self) -> None:
        pipeline = self._mock_pipeline()
        moomoo = self._mock_moomoo()

        with (
            patch("src.routes.agents.get_agent_pipeline", return_value=pipeline),
            patch("src.routes.market.get_agent_pipeline", return_value=pipeline),
            patch("src.routes.market.get_moomoo_client", return_value=moomoo),
            patch("src.routes.trade.get_positions", return_value={"positions": []}),
            patch("src.routes.trade.get_accounts_list", return_value={"accounts": []}),
        ):
            r_nawwar = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-TEST-1&agent=nawwar")
            r_haziq = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-TEST-1&agent=haziq")
            r_danial = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-TEST-1&agent=danial")
            r_bad = self.client.get("/api/v1/agents/cycle-context?cycle_id=CYC-TEST-1&agent=unknown")

        self.assertEqual(r_nawwar.status_code, 200)
        self.assertIn("sentiments", r_nawwar.json())
        self.assertNotIn("technicals", r_nawwar.json())

        self.assertEqual(r_haziq.status_code, 200)
        haziq_body = r_haziq.json()
        for key in ("technicals", "sentiments", "deliberations", "positions", "accounts"):
            self.assertIn(key, haziq_body)

        self.assertEqual(r_danial.status_code, 200)
        danial_body = r_danial.json()
        for key in ("deliberations", "positions", "accounts"):
            self.assertIn(key, danial_body)
        self.assertNotIn("technicals", danial_body)

        self.assertEqual(r_bad.status_code, 400)

    def test_batch_deliberations_submits_all_and_wakes_only_on_last(self) -> None:
        pipeline = self._mock_pipeline()
        pipeline.record_agent_deliberation.side_effect = [
            {"status": "OK", "symbol": "US.AAPL"},
            {"status": "OK", "symbol": "US.NVDA"},
        ]

        with patch("src.routes.agents.get_agent_pipeline", return_value=pipeline):
            resp = self.client.post(
                "/api/v1/agents/deliberations/batch",
                json={
                    "cycle_id": "CYC-TEST-1",
                    "agent": "tariq",
                    "items": [
                        {"symbol": "US.AAPL", "analysis": {"passed": True, "s_tech": 85}},
                        {"symbol": "US.NVDA", "analysis": {"passed": False, "s_tech": 40}},
                    ],
                    "wake_next": True,
                },
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["submitted"], 2)
        calls = pipeline.record_agent_deliberation.call_args_list
        self.assertEqual(calls[0].kwargs["wake_next"], False)
        self.assertEqual(calls[1].kwargs["wake_next"], True)

    def test_dispatcher_prompts_reference_batch_endpoints(self) -> None:
        dispatcher = PaperclipDispatcher(bridge_base_url="http://mcp-bridge:8000")
        _, l1_desc = dispatcher._build_l1_task_spec("tariq", "CYC-1", "BUY", ["US.AAPL", "US.NVDA"])
        _, l2_desc = dispatcher._build_l2_task_spec("CYC-1", "BUY", ["US.AAPL"], [])
        _, l3_desc = dispatcher._build_l3_task_spec("CYC-1", "US.AAPL", {"symbol": "US.AAPL"})

        self.assertIn("/api/v1/agents/cycle-context?cycle_id=CYC-1&agent=tariq", l1_desc)
        self.assertIn("/api/v1/agents/deliberations/batch", l1_desc)
        self.assertIn("/api/v1/agents/cycle-context?cycle_id=CYC-1&agent=haziq", l2_desc)
        self.assertIn("/api/v1/agents/deliberations/batch", l2_desc)
        self.assertIn("/api/v1/agents/cycle-context?cycle_id=CYC-1&agent=danial", l3_desc)

    def test_dispatcher_prompts_enforce_two_turn_contract_and_bva(self) -> None:
        dispatcher = PaperclipDispatcher(bridge_base_url="http://mcp-bridge:8000")
        specs = [
            dispatcher._build_l1_task_spec("tariq", "CYC-BVA-1", "BUY", ["US.AAPL"]),
            dispatcher._build_l1_task_spec("nawwar", "CYC-BVA-2", "SELL", []),
            dispatcher._build_l1_task_spec("tariq", "CYC-BVA-3", "MIXED", ["US.NVDA", "US.TSLA"]),
            dispatcher._build_l2_task_spec("CYC-BVA-4", "BUY", [], []),
            dispatcher._build_l3_task_spec("CYC-BVA-5", "US.AAPL", {"symbol": "US.AAPL", "note": "x" * 2000}),
        ]
        for title, desc in specs:
            self.assertLessEqual(len(title), 180)
            self.assertIn("2 turns max", desc)
            self.assertIn("Turn 1 (`run_command` #1)", desc)
            self.assertIn("Turn 2 (`run_command` #2)", desc)
            self.assertIn("/paperclip/bin/trade-cli", desc)
            self.assertIn("PATCH $PAPERCLIP_API_URL/api/issues/$PAPERCLIP_TASK_ID", desc)
            self.assertIn("Do NOT run `checkout`", desc)

        self.assertIn("pending candidates", specs[1][1])
        self.assertIn("US.NVDA", specs[1][1])
        self.assertIn("L1-passed candidates", specs[3][1])
        self.assertIn("/api/v1/agents/deliberations", specs[4][1])




class TestAsyncWakeAndTradeCli(unittest.TestCase):
    def test_async_wake_returns_fast_across_l1_and_l2_sites(self) -> None:
        import tempfile
        import time
        from src.agent_pipeline import AgentPipeline

        called = []

        class SlowDispatcher:
            def update_agent_state(self, *args, **kwargs):
                pass

            def aggregate_and_wake_haziq(self, batch, cycle_id=None, flow_type=None):
                time.sleep(1.0)
                called.append(("haziq", cycle_id, len(batch)))
                return {"status": "DISPATCHED"}

            def haziq_wake_danial(self, item, cycle_id=None):
                time.sleep(1.0)
                called.append(("danial", cycle_id, item["symbol"]))
                return {"status": "DISPATCHED"}

        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = AgentPipeline(
                db_path=Path(tmpdir) / "activity.db",
                moomoo_client=MagicMock(),
                dispatcher=SlowDispatcher(),
            )
            # 1) L1 without cand_row -> aggregate_and_wake_haziq
            pipeline.record_agent_deliberation(
                cycle_id="CYC-ASYNC-1",
                symbol="US.AAPL",
                agent="tariq",
                analysis={"agent": "Tariq", "passed": True, "s_tech": 85.0},
                wake_next=False,
                async_wake=True,
            )
            t0 = time.monotonic()
            res_l1 = pipeline.record_agent_deliberation(
                cycle_id="CYC-ASYNC-1",
                symbol="US.AAPL",
                agent="nawwar",
                analysis={"agent": "Nawwar", "passed": True, "s_sent_norm": 85.0},
                wake_next=True,
                async_wake=True,
            )
            elapsed_l1 = time.monotonic() - t0
            self.assertLess(elapsed_l1, 0.5)
            self.assertEqual(res_l1["wake"], {"status": "QUEUED_ASYNC"})

            # 2) L2 passed -> haziq_wake_danial
            t1 = time.monotonic()
            res_l2 = pipeline.record_agent_deliberation(
                cycle_id="CYC-ASYNC-1",
                symbol="US.AAPL",
                agent="haziq",
                analysis={
                    "agent": "Haziq",
                    "passed": True,
                    "s_total": 85.0,
                    "entry_price": 100.0,
                    "stop_loss_price": 95.0,
                    "take_profit_price": 110.0,
                    "quantity": 10,
                },
                wake_next=True,
                async_wake=True,
            )
            elapsed_l2 = time.monotonic() - t1
            self.assertLess(elapsed_l2, 0.5)
            self.assertEqual(res_l2["wake"], {"status": "QUEUED_ASYNC"})

            pipeline._wake_executor.shutdown(wait=True)
            self.assertEqual(len(called), 2)
            self.assertEqual(called[0][0], "haziq")
            self.assertEqual(called[1][0], "danial")

    def test_batch_endpoint_passes_async_wake_true(self) -> None:
        mock_pipeline = MagicMock()
        mock_pipeline.record_agent_deliberation.return_value = {"status": "OK", "wake": {"status": "QUEUED_ASYNC"}}
        with (
            patch("src.routes.agents.get_agent_pipeline", return_value=mock_pipeline),
            patch("src.routes.agents.authenticate_request", return_value="test"),
        ):
            app.dependency_overrides.clear()
            from src.security import authenticate_request
            app.dependency_overrides[authenticate_request] = lambda: "test"
            try:
                client = TestClient(app)
                resp = client.post(
                    "/api/v1/agents/deliberations/batch",
                    json={
                        "cycle_id": "CYC-ASYNC-2",
                        "agent": "tariq",
                        "items": [
                            {"symbol": "US.AAPL", "analysis": {"passed": True}},
                            {"symbol": "US.NVDA", "analysis": {"passed": True}},
                        ],
                        "wake_next": True,
                    },
                )
            finally:
                app.dependency_overrides.clear()
        self.assertEqual(resp.status_code, 200)
        calls = mock_pipeline.record_agent_deliberation.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].kwargs["async_wake"])
        self.assertTrue(calls[1].kwargs["async_wake"])

    def test_trade_cli_bva_and_submit(self) -> None:
        import json
        import os
        import tempfile
        from scripts import trade_cli

        # Missing args on fetch
        with patch.dict(os.environ, {"PAPERCLIP_BRIDGE_SECRET": "sec"}, clear=True):
            self.assertEqual(trade_cli.main(["fetch"]), 2)
            with patch.object(trade_cli, "_http_json", return_value=(200, {"ok": True})) as m_get:
                self.assertEqual(trade_cli.main(["fetch", "--url", "http://mcp-bridge:8000/api/v1/agents/cycle-context?cycle_id=C1&agent=tariq"]), 0)
                self.assertEqual(m_get.call_args.args[1], "http://mcp-bridge:8000/api/v1/agents/cycle-context?cycle_id=C1&agent=tariq")

        # Missing secret
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(trade_cli.main(["fetch", "--cycle-id", "C1", "--agent", "tariq"]), 2)

        # Missing file & invalid JSON
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_json = Path(tmpdir) / "bad.json"
            bad_json.write_text("{not-json")
            good_json = Path(tmpdir) / "good.json"
            good_json.write_text(json.dumps({"cycle_id": "C1", "agent": "tariq", "items": []}))

            with patch.dict(os.environ, {"PAPERCLIP_BRIDGE_SECRET": "sec"}, clear=True):
                self.assertEqual(trade_cli.main(["submit", "--url", "http://x", "--file", str(Path(tmpdir) / "missing.json")]), 2)
                self.assertEqual(trade_cli.main(["submit", "--url", "http://x", "--file", str(bad_json)]), 2)

            with (
                patch.dict(
                    os.environ,
                    {
                        "PAPERCLIP_BRIDGE_SECRET": "sec",
                        "PAPERCLIP_API_URL": "http://pc:3100",
                        "PAPERCLIP_API_KEY": "k1",
                        "PAPERCLIP_TASK_ID": "t1",
                        "PAPERCLIP_RUN_ID": "r1",
                    },
                    clear=True,
                ),
                patch.object(trade_cli, "_http_json", side_effect=[(200, {"status": "OK"}), (200, {"id": "t1"})]) as m_http,
            ):
                rc = trade_cli.main(["submit", "--url", "http://mcp-bridge:8000/api/v1/agents/deliberations/batch", "--file", str(good_json)])
                self.assertEqual(rc, 0)
                self.assertEqual(m_http.call_count, 2)
                self.assertEqual(m_http.call_args_list[0].args[0], "POST")
                self.assertEqual(m_http.call_args_list[1].args[0], "PATCH")


if __name__ == "__main__":
    unittest.main()
