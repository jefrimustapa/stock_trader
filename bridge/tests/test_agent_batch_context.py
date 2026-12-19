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
            self.assertIn("curl -sS --fail-with-body", desc)
            self.assertIn("PATCH $PAPERCLIP_API_URL/api/issues/$PAPERCLIP_TASK_ID", desc)
            self.assertIn("Do NOT run `checkout`", desc)

        self.assertIn("pending candidates", specs[1][1])
        self.assertIn("US.NVDA", specs[1][1])
        self.assertIn("L1-passed candidates", specs[3][1])
        self.assertIn("/api/v1/agents/deliberations", specs[4][1])


if __name__ == "__main__":
    unittest.main()
