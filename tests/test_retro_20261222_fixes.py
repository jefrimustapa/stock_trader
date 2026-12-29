"""
Regression, BVA, branch, dynamic-override, and E2E tests for 2026-12-22 retrospective fixes:
- Rule 1 single source of truth (BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT)
- L3 auto-chain with bounded retry when Danial reports SKIPPED_RUNNING
- Backend BUY entry guards: STALE_SIGNAL, LOW_VOLUME_BREAKOUT (DAY), SAME_DAY_EARNINGS_COOLDOWN
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.hard_rules import HardRulesEngine, HardRuleViolation, OrderRequest
from bridge.src.paperclip_dispatcher import PaperclipDispatcher
from bridge.src.routes.agents import _build_danial_hard_rules_guide


class _FakeMoomooClient:
    def __init__(self, equity=1000.0):
        self.equity = equity
        self.trd_env = "SIMULATE"
        self.submitted = []

    def is_connected(self):
        return True

    def connect(self):
        return True

    def get_connection_status(self):
        return "CONNECTED"

    def get_account_equity(self):
        return self.equity

    def query_positions(self):
        return []

    def query_orders(self, raise_on_error: bool = False):
        return []

    def submit_order(self, order_req_data):
        self.submitted.append(order_req_data)
        return {
            "order_id": f"OID-{len(self.submitted)}",
            "status": "FILLED",
            "dealt_qty": order_req_data["quantity"],
            "dealt_avg_price": order_req_data["entry_price"],
        }


def _make_pipeline(tmp_dir: Path, client: _FakeMoomooClient, dispatcher=None):
    db_path = tmp_dir / "agent_activity.sqlite"
    eb_path = tmp_dir / "equity_baseline.sqlite"
    hre = HardRulesEngine(db_path=eb_path)
    pipeline = AgentPipeline(
        db_path=db_path,
        moomoo_client=client,
        dispatcher=dispatcher,
    )
    pipeline.hard_rules_engine = hre
    pipeline.get_max_buying_power_limit = lambda: 1000.0
    pipeline.get_pause_buying_status = lambda: False
    pipeline.hard_rules_engine.validate_all = MagicMock(return_value=None)
    return pipeline


def _base_order(symbol="US.TEST", entry=50.0, sl=48.0, qty=3):
    return {
        "client_order_id": f"CID-{symbol}",
        "symbol": symbol,
        "order_side": "BUY",
        "quantity": qty,
        "entry_price": entry,
        "stop_loss_price": sl,
    }


def _base_candidate(symbol="US.TEST", adv_20=5_000_000):
    return {
        "symbol": symbol,
        "account_equity": 1000.0,
        "adv_20": adv_20,
        "trading_mode": "DAY",
    }


class TestRule1SingleSourceOfTruth(unittest.TestCase):
    def test_default_rule1_is_1pct_across_all_surfaces(self):
        with patch.object(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.01):
            self.assertEqual(BridgeConfig.format_rule1_name(), "1_single_trade_risk_le_1pct_equity")
            guide = _build_danial_hard_rules_guide()
            self.assertEqual(guide["rules"][0], "1_single_trade_risk_le_1pct_equity")
            self.assertEqual(guide["max_single_trade_risk_pct"], 1.0)

            disp = PaperclipDispatcher()
            _, l2_desc = disp._build_l2_task_spec("CYC-1", "BUY", ["US.AAA"], [{"symbol": "US.AAA", "flow_type": "BUY"}])
            _, l2_mixed = disp._build_l2_task_spec("CYC-1", "MIXED", ["US.AAA"], [{"symbol": "US.AAA", "flow_type": "BUY"}])
            _, l3_desc = disp._build_l3_task_spec("CYC-1", "US.AAA", {"symbol": "US.AAA"})
            self.assertIn("<= 1% equity", l2_desc)
            self.assertIn("<= 1% equity", l2_mixed)
            self.assertIn("1_single_trade_risk_le_1pct_equity", l3_desc)

    def test_dynamic_override_1_5pct_updates_hard_rules_guides_prompts_and_combined_cap(self):
        with patch.object(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.015):
            # 1) HardRulesEngine allows $14.00 (1.4% of $1,000) when override is 1.5%
            with tempfile.TemporaryDirectory() as td:
                hre = HardRulesEngine(db_path=Path(td) / "eb.sqlite")
                req = OrderRequest(
                    client_order_id="CID-OVR",
                    symbol="US.MP",
                    order_side="BUY",
                    quantity=2,
                    entry_price=50.0,
                    stop_loss_price=43.0,  # $14 risk = 1.4%
                )
                hre.validate_rule1_max_risk(req, 1000.0)

                # Reject $16.00 (1.6% > 1.5%)
                req_hi = OrderRequest(
                    client_order_id="CID-HI",
                    symbol="US.MP",
                    order_side="BUY",
                    quantity=2,
                    entry_price=50.0,
                    stop_loss_price=42.0,  # $16 risk = 1.6%
                )
                with self.assertRaises(HardRuleViolation) as ctx:
                    hre.validate_rule1_max_risk(req_hi, 1000.0)
                self.assertIn("1.5%", ctx.exception.message)

                # 2) COMBINED_RISK_CAP in _submit_approved_buy_order uses 1.5% ($15.00), not 2.0% ($20.00)
                client = _FakeMoomooClient(1000.0)
                pipeline = _make_pipeline(Path(td), client)
                res = pipeline._submit_approved_buy_order(
                    cycle_id="CYC-OVR",
                    symbol="US.MP",
                    order_req_data=_base_order("US.MP", entry=50.0, sl=42.0, qty=2),  # $16 risk > $15
                    take_profit_price=66.0,
                    candidate=_base_candidate("US.MP"),
                    mode="DAY",
                    tariq_analysis={"indicators": {"rsi_14": 60.0, "volume_ratio_20": 1.2}},
                    nawwar_analysis={"earnings_today": False},
                    candidate_created_at=datetime.now(timezone.utc).isoformat(),
                )
                self.assertFalse(res["success"])
                self.assertIn("COMBINED_RISK_CAP", res["message"])
                self.assertIn("1.5% cap ($15.00)", res["message"])

            # 3) Guide & prompts follow 1.5%
            self.assertEqual(BridgeConfig.format_rule1_name(), "1_single_trade_risk_le_1_5pct_equity")
            guide = _build_danial_hard_rules_guide()
            self.assertEqual(guide["rules"][0], "1_single_trade_risk_le_1_5pct_equity")
            self.assertEqual(guide["max_single_trade_risk_pct"], 1.5)

            disp = PaperclipDispatcher()
            _, l2_desc = disp._build_l2_task_spec("CYC-1", "BUY", ["US.AAA"], [{"symbol": "US.AAA", "flow_type": "BUY"}])
            _, l3_desc = disp._build_l3_task_spec("CYC-1", "US.AAA", {"symbol": "US.AAA"})
            self.assertIn("<= 1.5% equity", l2_desc)
            self.assertIn("1_single_trade_risk_le_1_5pct_equity", l3_desc)
            self.assertIn("earnings_today", disp._build_l1_task_spec("nawwar", "CYC-1", [{"symbol": "US.AAA"}], "BUY")[1])
            self.assertIn("volume_ratio_20", disp._build_l1_task_spec("tariq", "CYC-1", [{"symbol": "US.AAA"}], "BUY")[1])


class TestRetro20261222EntryGuards(unittest.TestCase):
    def _run_submit(self, mode="DAY", age_s=30, vr20=1.2, earnings_today=False, cooldown=True, raw_ts="AUTO"):
        with tempfile.TemporaryDirectory() as td, \
             patch.object(BridgeConfig, "MAX_SIGNAL_AGE_SECONDS", 180), \
             patch.object(BridgeConfig, "MIN_VOLUME_RATIO_20", 0.5), \
             patch.object(BridgeConfig, "SAME_DAY_EARNINGS_COOLDOWN_ENABLED", cooldown):
            client = _FakeMoomooClient(1000.0)
            pipeline = _make_pipeline(Path(td), client)
            created_at = (
                (datetime.now(timezone.utc) - timedelta(seconds=age_s)).isoformat()
                if raw_ts == "AUTO"
                else raw_ts
            )
            tariq = {"indicators": {"rsi_14": 60.0} if vr20 is None else {"rsi_14": 60.0, "volume_ratio_20": vr20}}
            nawwar = {"earnings_today": earnings_today}
            return pipeline._submit_approved_buy_order(
                cycle_id="CYC-BVA",
                symbol="US.TEST",
                order_req_data=_base_order("US.TEST", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.TEST"),
                mode=mode,
                tariq_analysis=tariq,
                nawwar_analysis=nawwar,
                candidate_created_at=created_at,
            )

    def test_signal_age_bva(self):
        self.assertEqual(self._run_submit(age_s=179)["status"], "FILLED")
        self.assertEqual(self._run_submit(age_s=179.9)["status"], "FILLED")
        r_stale = self._run_submit(age_s=181)
        self.assertFalse(r_stale["success"])
        self.assertIn("STALE_SIGNAL", r_stale["message"])
        # Missing / invalid timestamps warn and allow (no crash)
        self.assertEqual(self._run_submit(raw_ts=None)["status"], "FILLED")
        self.assertEqual(self._run_submit(raw_ts="not-a-timestamp")["status"], "FILLED")
        # Future timestamp logs warning without crashing
        future_ts = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
        with self.assertLogs("bridge.src.agent_pipeline", level="WARNING") as cm:
            self.assertEqual(self._run_submit(raw_ts=future_ts)["status"], "FILLED")
        self.assertTrue(any("Future candidate_created_at" in msg for msg in cm.output))

    def test_runtime_risk_pct_cap_enforced_in_getter(self):
        with patch.object(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 1.0):
            with self.assertLogs("bridge.src.config", level="WARNING"):
                self.assertEqual(BridgeConfig.get_max_single_trade_risk_pct(), 0.01)

    def test_low_volume_breakout_bva_and_mode_isolation(self):
        for bad_vr in (0.07, 0.15, 0.49):
            res = self._run_submit(mode="DAY", vr20=bad_vr)
            self.assertFalse(res["success"], f"expected reject for vr20={bad_vr}")
            self.assertIn("LOW_VOLUME_BREAKOUT", res["message"])
        self.assertEqual(self._run_submit(mode="DAY", vr20=0.50)["status"], "FILLED")
        self.assertEqual(self._run_submit(mode="DAY", vr20=None)["status"], "FILLED")
        self.assertEqual(self._run_submit(mode="DAY", vr20=True)["status"], "FILLED")
        r_nan = self._run_submit(mode="DAY", vr20=float("nan"))
        self.assertFalse(r_nan["success"])
        self.assertIn("non-finite", r_nan["message"])
        self.assertEqual(self._run_submit(mode="SWING", vr20=0.07)["status"], "FILLED")

    def test_same_day_earnings_cooldown(self):
        res_block = self._run_submit(earnings_today=True, cooldown=True)
        self.assertFalse(res_block["success"])
        self.assertIn("SAME_DAY_EARNINGS_COOLDOWN", res_block["message"])
        self.assertEqual(self._run_submit(earnings_today=True, cooldown=False)["status"], "FILLED")
        self.assertEqual(self._run_submit(earnings_today=False, cooldown=True)["status"], "FILLED")


class TestL3AutoChainAndE2E(unittest.TestCase):
    def test_two_l2_passed_symbols_auto_chain_with_running_retry_no_reconciler(self):
        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            wake_calls = []

            def fake_wake(proposal, cycle_id=None):
                wake_calls.append((proposal["symbol"], cycle_id))
                # First attempt sees Danial still finishing symbol 1 (SKIPPED_RUNNING)
                if len(wake_calls) == 1:
                    return {"l3_danial": {"status": "SKIPPED_RUNNING"}, "symbol": proposal["symbol"]}
                return {"l3_danial": {"status": "DISPATCHED"}, "symbol": proposal["symbol"]}

            dispatcher = MagicMock()
            dispatcher.haziq_wake_danial.side_effect = fake_wake
            pipeline = _make_pipeline(Path(td), client, dispatcher=dispatcher)

            now_iso = datetime.now(timezone.utc).isoformat()
            cid = "CYC-CHAIN-E2E"
            with pipeline._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO simulation_cycles (
                        cycle_id, created_at, status, total_candidates,
                        passed_l1, passed_l2, passed_l3, orders_placed, trading_mode
                    ) VALUES (?, ?, 'DISPATCHED_TO_PAPERCLIP', 2, 2, 2, 0, 0, 'DAY')
                    """,
                    (cid, now_iso),
                )
                for sym in ("US.MP", "US.PAYX"):
                    conn.execute(
                        """
                        INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at)
                        VALUES (?, ?, 'BUY', ?, 'L2_PASSED', ?)
                        """,
                        (cid, sym, json.dumps(_base_candidate(sym)), now_iso),
                    )
                    conn.execute(
                        """
                        INSERT INTO agent_deliberations (
                            cycle_id, symbol, timestamp, stage_reached, final_decision,
                            tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit
                        ) VALUES (?, ?, ?, 'L2_PASSED', 'PENDING_L3_DANIAL', ?, ?, ?, '{}')
                        """,
                        (
                            cid,
                            sym,
                            now_iso,
                            json.dumps({"indicators": {"rsi_14": 60.0, "volume_ratio_20": 1.2}}),
                            json.dumps({"earnings_today": False}),
                            json.dumps({"passed": True, "take_profit_price": 58.0, "entry_price": 50.0, "stop_loss_price": 48.5, "quantity": 6}),
                        ),
                    )
                conn.commit()

            # Danial finishes US.MP -> auto-chain must retry and wake US.PAYX without calling _check_or_expire_active_cycle
            with patch("bridge.src.agent_pipeline.time_mod.sleep", return_value=None):
                res1 = pipeline.record_agent_deliberation(
                    cycle_id=cid,
                    symbol="US.MP",
                    agent="danial",
                    analysis={"passed": False, "rejection_reason": "Rule 1 test reject"},
                    wake_next=True,
                    async_wake=False,
                )
            self.assertEqual(wake_calls, [("US.PAYX", cid), ("US.PAYX", cid)])
            self.assertEqual(res1["wake"]["l3_danial"]["status"], "DISPATCHED")

            # Danial finishes US.PAYX -> order fills -> cycle becomes COMPLETED
            res2 = pipeline.record_agent_deliberation(
                cycle_id=cid,
                symbol="US.PAYX",
                agent="danial",
                analysis={
                    "passed": True,
                    "order_request": _base_order("US.PAYX", entry=50.0, sl=48.5, qty=6),
                },
                wake_next=True,
                async_wake=False,
            )
            self.assertEqual(res2["stage_reached"], "L4_DISPATCH")
            with pipeline._get_connection() as conn:
                status = conn.execute("SELECT status FROM simulation_cycles WHERE cycle_id = ?", (cid,)).fetchone()["status"]
            self.assertEqual(status, "COMPLETED")

    def test_l3_auto_chain_async_wake_path(self):
        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            import threading
            done_evt = threading.Event()
            seen = []

            def fake_wake(proposal, cycle_id=None):
                seen.append((proposal["symbol"], cycle_id))
                done_evt.set()
                return {"l3_danial": {"status": "DISPATCHED"}}

            dispatcher = MagicMock()
            dispatcher.haziq_wake_danial.side_effect = fake_wake
            pipeline = _make_pipeline(Path(td), client, dispatcher=dispatcher)
            now_iso = datetime.now(timezone.utc).isoformat()
            cid = "CYC-ASYNC-CHAIN"
            with pipeline._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO simulation_cycles (
                        cycle_id, created_at, status, total_candidates,
                        passed_l1, passed_l2, passed_l3, orders_placed, trading_mode
                    ) VALUES (?, ?, 'DISPATCHED_TO_PAPERCLIP', 2, 2, 2, 0, 0, 'DAY')
                    """,
                    (cid, now_iso),
                )
                for sym in ("US.AAA", "US.BBB"):
                    conn.execute(
                        "INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at) VALUES (?, ?, 'BUY', ?, 'L2_PASSED', ?)",
                        (cid, sym, json.dumps(_base_candidate(sym)), now_iso),
                    )
                    conn.execute(
                        "INSERT INTO agent_deliberations (cycle_id, symbol, timestamp, stage_reached, final_decision, tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit) VALUES (?, ?, ?, 'L2_PASSED', 'PENDING_L3_DANIAL', '{}', '{}', ?, '{}')",
                        (cid, sym, now_iso, json.dumps({"passed": True, "take_profit_price": 58.0, "entry_price": 50.0, "stop_loss_price": 48.0, "quantity": 3})),
                    )
                conn.commit()
            res = pipeline.record_agent_deliberation(
                cycle_id=cid,
                symbol="US.AAA",
                agent="danial",
                analysis={"passed": False, "rejection_reason": "reject"},
                wake_next=True,
                async_wake=True,
            )
            self.assertEqual(res["wake"]["status"], "QUEUED_ASYNC")
            self.assertTrue(done_evt.wait(timeout=3.0))
            self.assertEqual(seen, [("US.BBB", cid)])


if __name__ == "__main__":
    unittest.main()
