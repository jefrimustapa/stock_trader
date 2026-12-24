"""Regression, BVA, and dynamic override tests for auto-adjusted position limits,
strict fee-drag % gate, shared hard_rules_guide, and screener healthcheck."""

import math
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge.src.config import BridgeConfig, resolve_position_limits
from bridge.src.fee_model import MoomooFeeModel
from bridge.src.paperclip_dispatcher import PaperclipDispatcher
from bridge.src.routes.agents import _build_danial_hard_rules_guide


class TestResolvePositionLimitsBVA(unittest.TestCase):
    def test_tiers_and_boundaries(self):
        cases = [
            (250.0, 2, 0.50),
            (599.99, 2, 0.50),
            (600.0, 3, 0.3333),
            (1000.0, 3, 0.3333),
            (1499.99, 3, 0.3333),
            (1500.0, 4, 0.25),
            (2499.99, 4, 0.25),
            (2500.0, 5, 0.20),
            (10000.0, 5, 0.20),
        ]
        for ceiling, exp_cnt, exp_pct in cases:
            with self.subTest(ceiling=ceiling):
                res = resolve_position_limits(ceiling)
                self.assertEqual(res["max_concurrent_positions"], exp_cnt)
                self.assertEqual(res["max_position_equity_pct"], exp_pct)

    def test_invalid_inputs_fail_safe_to_conservative_tier(self):
        for bad in (None, 0, 0.0, -500.0, True, False, "abc", float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad=bad):
                res = resolve_position_limits(bad)
                self.assertEqual(res["max_concurrent_positions"], 5)
                self.assertEqual(res["max_position_equity_pct"], 0.20)


class TestFeeDragGatePctAndOverrides(unittest.TestCase):
    def test_payx_20261222_regression_rejected(self):
        res = MoomooFeeModel.evaluate_fee_drag_gate(
            entry_price=110.42,
            target_price=119.13,
            quantity=1,
            include_stamp_duty=False,
        )
        self.assertFalse(res["passed"])
        self.assertIn("fee drag", res["reason"].lower())
        self.assertGreater(res["fee_drag_pct"], 1.0)

    def test_unrounded_comparison_blocks_value_just_above_cap(self):
        # Craft a round-trip fee ratio slightly above 1.000% that rounds to 1.00%
        with patch.object(
            MoomooFeeModel,
            "calculate_roundtrip_fee",
            return_value={"total_fee": 2.008},
        ):
            res = MoomooFeeModel.evaluate_fee_drag_gate(
                entry_price=100.0,
                target_price=120.0,
                quantity=2,  # notional = $200.00 -> raw drag = 1.004% (rounds to 1.00%)
                max_fee_drag_pct=1.0,
            )
            self.assertFalse(res["passed"])
            self.assertEqual(res["fee_drag_pct"], 1.0)
            self.assertIn("1.004%", res["reason"])

    def test_runtime_config_overrides_are_respected(self):
        with patch.object(BridgeConfig, "FEE_GATE_MIN_NOTIONAL", 250.0), patch.object(
            BridgeConfig, "FEE_GATE_MAX_FEE_DRAG_PCT", 0.8
        ):
            res_small = MoomooFeeModel.evaluate_fee_drag_gate(
                entry_price=100.0, target_price=110.0, quantity=2, include_stamp_duty=False
            )
            self.assertFalse(res_small["passed"])
            self.assertEqual(res_small["min_notional"], 250.0)
            self.assertEqual(res_small["max_fee_drag_pct"], 0.8)
            self.assertIn("$250.00", res_small["reason"])

            res_ok = MoomooFeeModel.evaluate_fee_drag_gate(
                entry_price=100.0, target_price=110.0, quantity=3, include_stamp_duty=False
            )
            self.assertTrue(res_ok["passed"])
            self.assertLessEqual(res_ok["fee_drag_pct"], 0.8)

    def test_invalid_config_values_fall_back_safely(self):
        for bad in (None, 0, -1.0, True, False, "bad", float("nan"), float("inf")):
            with self.subTest(bad=bad):
                with patch.object(BridgeConfig, "FEE_GATE_MIN_NOTIONAL", bad):
                    self.assertEqual(BridgeConfig.get_fee_gate_min_notional(), 100.0)
                with patch.object(BridgeConfig, "FEE_GATE_MAX_FEE_DRAG_PCT", bad):
                    self.assertEqual(BridgeConfig.get_fee_gate_max_fee_drag_pct(), 1.0)
        with patch.object(BridgeConfig, "FEE_GATE_MAX_FEE_DRAG_PCT", 15.0):
            self.assertEqual(BridgeConfig.get_fee_gate_max_fee_drag_pct(), 1.0)

    def test_explicit_invalid_overrides_fall_back_safely(self):
        for bad in (True, False, -5.0, 0.0, float("nan"), float("inf"), "bad"):
            with self.subTest(bad=bad):
                res = MoomooFeeModel.evaluate_fee_drag_gate(
                    entry_price=110.42,
                    target_price=119.13,
                    quantity=1,
                    min_notional=bad,
                    max_fee_drag_pct=bad,
                    include_stamp_duty=False,
                )
                self.assertFalse(res["passed"])
                self.assertEqual(res["min_notional"], 100.0)
                self.assertEqual(res["max_fee_drag_pct"], 1.0)

    def test_invalid_trade_inputs_fail_closed_with_clear_reason(self):
        cases = [
            (float("nan"), 120.0, 2),
            (100.0, float("inf"), 2),
            (100.0, 120.0, True),
            (100.0, 120.0, 1.5),
            (0.0, 120.0, 2),
            (100.0, 120.0, 0),
        ]
        for entry, target, qty in cases:
            with self.subTest(entry=entry, target=target, qty=qty):
                res = MoomooFeeModel.evaluate_fee_drag_gate(
                    entry_price=entry,
                    target_price=target,
                    quantity=qty,
                    include_stamp_duty=False,
                )
                self.assertFalse(res["passed"])
                self.assertIn("finite positive", res["reason"].lower())

    def test_nan_roundtrip_fee_fails_closed(self):
        with patch.object(
            MoomooFeeModel,
            "calculate_roundtrip_fee",
            return_value={"total_fee": float("nan")},
        ):
            res = MoomooFeeModel.evaluate_fee_drag_gate(
                entry_price=100.0,
                target_price=120.0,
                quantity=3,
            )
            self.assertFalse(res["passed"])
            self.assertIn("non-finite", res["reason"].lower())


class TestHardRulesGuideAndDispatcher(unittest.TestCase):
    def test_hard_rules_guide_reflects_auto_adjusted_ceiling_and_fee_gate(self):
        with patch.object(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.01), patch.object(
            BridgeConfig, "FEE_GATE_MIN_NOTIONAL", 125.0
        ), patch.object(BridgeConfig, "FEE_GATE_MAX_FEE_DRAG_PCT", 0.9):
            guide = _build_danial_hard_rules_guide(buying_ceiling=1000.0)
            self.assertEqual(guide["max_single_trade_risk_pct"], 1.0)
            self.assertEqual(guide["max_concurrent_positions"], 3)
            self.assertEqual(guide["max_position_equity_pct"], 33.33)
            self.assertEqual(guide["fee_gate_min_notional"], 125.0)
            self.assertEqual(guide["fee_gate_max_fee_drag_pct"], 0.9)
            self.assertIn("2_max_position_size_le_33_33pct_equity", guide["rules"])
            self.assertIn("3_max_concurrent_positions_le_3_tradable_only", guide["rules"])

    def test_haziq_prompt_includes_live_fee_drag_and_risk_limits(self):
        dispatcher = PaperclipDispatcher(api_key="test-key", bridge_base_url="http://localhost:8000")
        with patch.object(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.01), patch.object(
            BridgeConfig, "FEE_GATE_MIN_NOTIONAL", 120.0
        ), patch.object(BridgeConfig, "FEE_GATE_MAX_FEE_DRAG_PCT", 0.95):
            _, desc = dispatcher._build_l2_task_spec(
                cycle_id="CYC-1",
                flow_type="BUY",
                symbols=["US.NVDA"],
                l1_evaluations=[],
            )
            self.assertIn("1% equity", desc)
            self.assertIn("0.95%", desc)
            self.assertIn("$120", desc)
            self.assertIn("hard_rules_guide", desc)

    def test_danial_l3_prompt_includes_live_limits_note(self):
        dispatcher = PaperclipDispatcher(api_key="test-key", bridge_base_url="http://localhost:8000")
        with patch.object(BridgeConfig, "MAX_SINGLE_TRADE_RISK_PCT", 0.01), patch.object(
            BridgeConfig, "FEE_GATE_MIN_NOTIONAL", 120.0
        ), patch.object(BridgeConfig, "FEE_GATE_MAX_FEE_DRAG_PCT", 0.95):
            _, desc = dispatcher._build_l3_task_spec(
                cycle_id="CYC-1",
                symbol="US.NVDA",
                order_proposal={"symbol": "US.NVDA"},
            )
            self.assertIn("1% equity", desc)
            self.assertIn("0.95%", desc)
            self.assertIn("$120", desc)
            self.assertIn("hard_rules_guide", desc)


class TestMaxConcurrentPositionsEnforcement(unittest.TestCase):
    def test_blocks_fourth_new_symbol_at_1000_ceiling(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_positions = lambda: [
                {"code": "US.AAA", "qty": 2, "can_sell_qty": 2},
                {"code": "US.BBB", "qty": 2, "can_sell_qty": 2},
                {"code": "US.CCC", "qty": 2, "can_sell_qty": 2},
            ]
            pipeline = _make_pipeline(Path(td), client)
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-CONC",
                symbol="US.DDD",
                order_req_data=_base_order("US.DDD", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.DDD"),
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("MAX_CONCURRENT_POSITIONS", res["message"])
            self.assertIn("limit (3)", res["message"])

    def test_malformed_rows_and_empty_code_do_not_bypass_or_inflate_count(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            calls = {"n": 0}

            def bad_positions():
                calls["n"] += 1
                return [
                    {"code": "", "qty": 5, "can_sell_qty": 5},
                    {"code": "US.BAD", "qty": "not-a-num", "can_sell_qty": 1},
                    {"code": "US.BOOL", "qty": True, "can_sell_qty": 1},
                ]

            client.query_positions = bad_positions
            pipeline = _make_pipeline(Path(td), client)
            # Option A: malformed position rows retry 3x then fail closed (never BUY)
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-MALFORMED",
                symbol="US.CCC",
                order_req_data=_base_order("US.CCC", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.CCC"),
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("MAX_CONCURRENT_POSITIONS_UNAVAILABLE", res["message"])
            self.assertEqual(calls["n"], 3)

    def test_retry_succeeds_on_third_attempt_for_transient_moomoo_glitch(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            calls = {"n": 0}

            def flaky_positions():
                calls["n"] += 1
                if calls["n"] < 3:
                    raise RuntimeError(f"transient glitch #{calls['n']}")
                return [{"code": "US.AAA", "qty": 2, "can_sell_qty": 2}]

            client.query_positions = flaky_positions
            pipeline = _make_pipeline(Path(td), client)
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-RETRY-OK",
                symbol="US.CCC",
                order_req_data=_base_order("US.CCC", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.CCC"),
                mode="DAY",
            )
            self.assertEqual(res["status"], "FILLED")
            self.assertEqual(calls["n"], 3)

    def test_danial_audit_sees_broker_held_positions_for_concurrent_cap(self):
        import tempfile
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from unittest.mock import patch
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_positions = lambda: [
                {"code": "US.AAA", "qty": 2, "can_sell_qty": 2},
                {"code": "US.BBB", "qty": 2, "can_sell_qty": 2},
                {"code": "US.CCC", "qty": 2, "can_sell_qty": 2},
            ]
            pipeline = _make_pipeline(Path(td), client)
            now_ny = datetime(2026, 12, 22, 11, 0, 0, tzinfo=ZoneInfo("America/New_York"))
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=client):
                audit = pipeline.evaluate_danial_compliance(
                    candidate=_base_candidate("US.DDD"),
                    haziq_res={
                        "passed": True,
                        "entry_price": 50.0,
                        "stop_loss_price": 48.5,
                        "take_profit_price": 58.0,
                        "allocated_shares": 6,
                        "quantity": 6,
                    },
                    account_equity=1000.0,
                    now_ny=now_ny,
                    mock_market_window=True,
                    trading_mode="DAY",
                )
            self.assertFalse(audit["passed"])
            self.assertIn("MAX_CONCURRENT_POSITIONS", audit["rejection_reason"])

    def test_broker_positions_exception_fails_closed(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        def boom():
            raise RuntimeError("OpenD timeout")

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_positions = boom
            pipeline = _make_pipeline(Path(td), client)
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-FAILCLOSED",
                symbol="US.EEE",
                order_req_data=_base_order("US.EEE", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.EEE"),
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("MAX_CONCURRENT_POSITIONS_UNAVAILABLE", res["message"])

    def test_stale_positions_flag_fails_closed(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client._positions_stale = True
            pipeline = _make_pipeline(Path(td), client)
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-STALE-POS",
                symbol="US.FFF",
                order_req_data=_base_order("US.FFF", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.FFF"),
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("MAX_CONCURRENT_POSITIONS_UNAVAILABLE", res["message"])
            self.assertIn("stale", res["message"].lower())

    def test_combined_cap_sums_broker_held_and_pending_buy_value(self):
        import tempfile
        from datetime import datetime, timezone
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            # Broker holds 2 shares ($100 at entry $50) not passed in candidate
            client.query_positions = lambda: [
                {"code": "US.AAA", "qty": 2, "can_sell_qty": 2},
            ]
            # Live Moomoo pending BUY for 2 shares ($100)
            client.query_orders = lambda raise_on_error=False: [
                {
                    "order_id": "OID-P1",
                    "code": "US.AAA",
                    "trd_side": "BUY",
                    "order_status": "SUBMITTED",
                    "qty": 2,
                    "dealt_qty": 0,
                    "price": 50.0,
                }
            ]
            pipeline = _make_pipeline(Path(td), client)
            # DB holds matching stop_loss metadata for OID-P1 only
            with pipeline._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "ORD-PEND-1", "OID-P1", "CYC-P1", "US.AAA", "BUY",
                        2, 50.0, 48.5, 58.0, "PENDING", "CONNECTED", "pending",
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                conn.commit()
            # New BUY for 3 shares ($150): combined = $100 broker + $100 pending + $150 new = $350 > $333.30 cap
            scale_candidate = _base_candidate("US.AAA")
            scale_candidate["allow_scale_in"] = True
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-SCALE-CAP",
                symbol="US.AAA",
                order_req_data=_base_order("US.AAA", entry=50.0, sl=48.5, qty=3),
                take_profit_price=58.0,
                candidate=scale_candidate,
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("COMBINED_POSITION_CAP", res["message"])
            self.assertIn("$350.00", res["message"])


class TestMoomooOnlyOrderGuardrails(unittest.TestCase):
    def _seed_stale_paper_sim_buys(self, pipeline, symbols):
        with pipeline._get_connection() as conn:
            for idx, sym in enumerate(symbols, start=1):
                conn.execute(
                    """
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"STALE-CID-{idx}", f"SIM-ORD-{idx}", "CYC-STALE", sym, "BUY",
                        100, 30.0, 28.0, 35.0, "SUBMITTED_PAPER_SIM", "CONNECTED",
                        "stale sim order", "2026-11-16T14:58:13.773079+00:00",
                    ),
                )
            conn.commit()

    def test_stale_sqlite_paper_sim_rows_do_not_block_audit_or_submit(self):
        import tempfile
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from unittest.mock import patch
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            pipeline = _make_pipeline(Path(td), client)
            self._seed_stale_paper_sim_buys(
                pipeline, ["US.WWB", "US.TXNM", "US.SMA", "US.GRDN", "US.NATL"]
            )
            now_ny = datetime(2026, 12, 24, 11, 0, 0, tzinfo=ZoneInfo("America/New_York"))
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=client):
                audit = pipeline.evaluate_danial_compliance(
                    candidate=_base_candidate("US.CBLL"),
                    haziq_res={
                        "passed": True,
                        "entry_price": 50.0,
                        "stop_loss_price": 48.5,
                        "take_profit_price": 58.0,
                        "allocated_shares": 6,
                        "quantity": 6,
                    },
                    account_equity=1000.0,
                    now_ny=now_ny,
                    mock_market_window=True,
                    trading_mode="DAY",
                )
            self.assertTrue(audit["passed"], msg=str(audit))

            # Duplicate-order check also ignores stale SQLite BUY row for US.NATL
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-STALE-FREE",
                symbol="US.NATL",
                order_req_data=_base_order("US.NATL", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.NATL"),
                mode="DAY",
            )
            self.assertEqual(res["status"], "FILLED")

    def test_three_live_moomoo_pending_buys_block_fourth_and_dedup_held_symbol(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_positions = lambda: [{"code": "US.AAA", "qty": 2, "can_sell_qty": 2}]
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "O1", "code": "US.AAA", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 50.0},
                {"order_id": "O2", "code": "US.BBB", "trd_side": "BUY", "order_status": "WAITING_SUBMIT", "qty": 2, "dealt_qty": 0, "price": 50.0},
                {"order_id": "O3", "code": "US.CCC", "trd_side": "BUY", "order_status": "FILLED_PART", "qty": 5, "dealt_qty": 3, "price": 50.0},
                # Terminal / SELL / BUY_BACK rows must be ignored
                {"order_id": "O4", "code": "US.TERM1", "trd_side": "BUY", "order_status": "FILLED_ALL", "qty": 2, "dealt_qty": 2, "price": 50.0},
                {"order_id": "O5", "code": "US.TERM2", "trd_side": "BUY", "order_status": "CANCELLED_ALL", "qty": 2, "dealt_qty": 0, "price": 50.0},
                {"order_id": "O6", "code": "US.SELL1", "trd_side": "SELL", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 50.0},
                {"order_id": "O7", "code": "US.COVER", "trd_side": "BUY_BACK", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 50.0},
            ]
            pipeline = _make_pipeline(Path(td), client)
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-MOOMOO-CAP",
                symbol="US.DDD",
                order_req_data=_base_order("US.DDD", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.DDD"),
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("MAX_CONCURRENT_POSITIONS", res["message"])
            self.assertIn("(3)", res["message"])

            # Malformed non-terminal BUY rows MUST fail closed (never silently dropped)
            for bad_row in [
                {"order_id": "O8", "code": "US.BADQ", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": True, "dealt_qty": 0, "price": 50.0},
                {"order_id": "O9", "code": "US.NEGQ", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": -3, "dealt_qty": 0, "price": 50.0},
                {"order_id": "O10", "code": "US.NANQ", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": float("nan"), "dealt_qty": 0, "price": 50.0},
                {"order_id": "O11", "code": "US.STRQ", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": "bad", "dealt_qty": 0, "price": 50.0},
                {"order_id": "O12", "code": "", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 50.0},
            ]:
                client.query_orders = lambda raise_on_error=False, row=bad_row: [row]
                bad_res = pipeline._submit_approved_buy_order(
                    cycle_id="CYC-MALFORMED-FAILCLOSED",
                    symbol="US.DDD",
                    order_req_data=_base_order("US.DDD", entry=50.0, sl=48.5, qty=6),
                    take_profit_price=58.0,
                    candidate=_base_candidate("US.DDD"),
                    mode="DAY",
                )
                self.assertFalse(bad_res["success"], msg=f"Should fail closed for {bad_row}")
                self.assertIn("MAX_CONCURRENT_POSITIONS_UNAVAILABLE", bad_res["message"])

            # TOCTOU duplicate-BUY re-check inside L4 submit lock blocks repeat BUY when allow_scale_in is False
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "ODUP", "code": "US.DUP", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": 1, "dealt_qty": 0, "price": 50.0},
            ]
            dup_res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-DUP-L4",
                symbol="US.DUP",
                order_req_data=_base_order("US.DUP", entry=50.0, sl=48.5, qty=2),
                take_profit_price=58.0,
                candidate=_base_candidate("US.DUP"),
                mode="DAY",
            )
            self.assertFalse(dup_res["success"])
            self.assertIn("DUPLICATE_ACTIVE_ORDER", dup_res["message"])

    def test_unknown_status_counts_as_pending_and_logs_warning(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "OU1", "code": "US.UNK", "trd_side": "BUY", "order_status": "UNKNOWN", "qty": 4, "dealt_qty": 1, "price": 25.0},
            ]
            pipeline = _make_pipeline(Path(td), client)
            with self.assertLogs("bridge.src.agent_pipeline", level="WARNING") as cm:
                live = pipeline._fetch_live_pending_buy_orders(client)
            self.assertEqual(len(live), 1)
            self.assertEqual(live[0]["code"], "US.UNK")
            self.assertEqual(live[0]["remaining_qty"], 3.0)
            self.assertTrue(any("UNKNOWN" in line for line in cm.output))

            # Blank/missing order_status on BUY is treated as UNKNOWN (fail-closed)
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "OBLANK", "code": "US.BLK", "trd_side": "BUY", "order_status": "", "qty": 2, "dealt_qty": 0, "price": 20.0},
            ]
            with self.assertLogs("bridge.src.agent_pipeline", level="WARNING") as cm2:
                live_blank = pipeline._fetch_live_pending_buy_orders(client)
            self.assertEqual(len(live_blank), 1)
            self.assertEqual(live_blank[0]["order_status"], "UNKNOWN")
            self.assertTrue(any("UNKNOWN" in line for line in cm2.output))

    def test_lowercase_symbol_matches_uppercase_live_order_in_danial(self):
        import tempfile
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from unittest.mock import patch
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "OUP", "code": "US.AAPL", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 50.0},
            ]
            pipeline = _make_pipeline(Path(td), client)
            now_ny = datetime(2026, 12, 24, 11, 0, 0, tzinfo=ZoneInfo("America/New_York"))
            haziq = {"passed": True, "entry_price": 50.0, "stop_loss_price": 48.5, "take_profit_price": 58.0, "allocated_shares": 6, "quantity": 6}
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=client):
                audit = pipeline.evaluate_danial_compliance(
                    candidate=_base_candidate(" us.aapl "),
                    haziq_res=haziq,
                    account_equity=1000.0,
                    now_ny=now_ny,
                    mock_market_window=True,
                    trading_mode="DAY",
                )
            self.assertFalse(audit["passed"])
            self.assertIn("active Moomoo order", audit["rejection_reason"])

    def test_unmatched_live_pending_buy_uses_3pct_risk_fallback_and_partial_qty(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "OID-LIVE-ONLY", "code": "US.AAA", "trd_side": "BUY", "order_status": "FILLED_PART", "qty": 10, "dealt_qty": 4, "price": 50.0},
            ]
            pipeline = _make_pipeline(Path(td), client)
            # Stale unmatched SQLite row must be ignored
            self._seed_stale_paper_sim_buys(pipeline, ["US.AAA"])
            with self.assertLogs("bridge.src.agent_pipeline", level="WARNING") as cm:
                exp = pipeline._get_existing_symbol_exposure("US.AAA", {}, 50.0, client=client)
            # Remaining qty 6 * $50 = $300 value; 3% fallback risk = 6 * $1.50 = $9.00
            self.assertAlmostEqual(exp["pending_buy_value"], 300.0, places=2)
            self.assertAlmostEqual(exp["pending_buy_risk"], 9.0, places=2)
            self.assertTrue(any("3%" in line for line in cm.output))

    def test_query_orders_error_and_non_ret_ok_and_missing_attr_fail_closed(self):
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from bridge.src.moomoo_client import MoomooClient
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_order, _base_candidate

        # 1. MoomooClient non-RET_OK raises when raise_on_error=True
        mc = MoomooClient("127.0.0.1", 11111)
        mc._connected = True
        mc.trd_env = "SIMULATE"
        fake_ctx = MagicMock()
        fake_ctx.order_list_query.return_value = (-1, "backend failure")
        mc.get_trade_context = lambda: fake_ctx
        mc.get_simulate_account_ids = lambda: [12345]
        with self.assertRaises(RuntimeError):
            mc.query_orders(raise_on_error=True)

        # 2. Disconnected MoomooClient raises when raise_on_error=True
        mc._connected = False
        with self.assertRaises(RuntimeError):
            mc.query_orders(raise_on_error=True)

        # 3. Missing query_orders attr fails closed in submit guardrail
        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            pipeline = _make_pipeline(Path(td), client)
            with self.assertRaises(RuntimeError):
                pipeline._fetch_live_pending_buy_orders(SimpleNamespace())

            def boom(raise_on_error=False):
                raise RuntimeError("OpenD order query timeout")

            client.query_orders = boom
            res = pipeline._submit_approved_buy_order(
                cycle_id="CYC-ORD-ERR",
                symbol="US.ERR",
                order_req_data=_base_order("US.ERR", entry=50.0, sl=48.5, qty=6),
                take_profit_price=58.0,
                candidate=_base_candidate("US.ERR"),
                mode="DAY",
            )
            self.assertFalse(res["success"])
            self.assertIn("MAX_CONCURRENT_POSITIONS_UNAVAILABLE", res["message"])

    def test_haziq_synthesis_fails_closed_when_query_orders_raises(self):
        import tempfile
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)

            def boom(raise_on_error=False):
                raise RuntimeError("OpenD order query down")

            client.query_orders = boom
            pipeline = _make_pipeline(Path(td), client)
            haziq = pipeline.evaluate_haziq_synthesis(
                candidate={"symbol": "US.HZQ", "current_price": 50.0, "atr_14": 1.0, "trading_mode": "DAY"},
                tariq_res={"passed": True, "score": 80.0},
                nawwar_res={"passed": True, "score": 80.0},
                account_equity=1000.0,
            )
            self.assertFalse(haziq["passed"])
            self.assertEqual(haziq["action"], "SKIP")
            self.assertEqual(haziq["allocated_shares"], 0)
            self.assertIn("MAX_CONCURRENT_POSITIONS_UNAVAILABLE", haziq["reason"])

    def test_danial_duplicate_check_ignores_delisted_and_sell_blocks_live_buy(self):
        import tempfile
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from unittest.mock import patch
        from tests.test_retro_20261222_fixes import _FakeMoomooClient, _make_pipeline, _base_candidate

        with tempfile.TemporaryDirectory() as td:
            client = _FakeMoomooClient(1000.0)
            client.query_positions = lambda: [
                {"code": "US.BOW", "qty": 2, "can_sell_qty": 2, "is_delisted": True, "is_tradable": False, "sec_status": "DELISTED"},
            ]
            client.query_orders = lambda raise_on_error=False: [
                {"order_id": "OS1", "code": "US.BOW", "trd_side": "SELL", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 34.0},
                {"order_id": "OB1", "code": "US.LIVE", "trd_side": "BUY", "order_status": "SUBMITTED", "qty": 2, "dealt_qty": 0, "price": 50.0},
            ]
            pipeline = _make_pipeline(Path(td), client)
            now_ny = datetime(2026, 12, 24, 11, 0, 0, tzinfo=ZoneInfo("America/New_York"))
            haziq = {"passed": True, "entry_price": 50.0, "stop_loss_price": 48.5, "take_profit_price": 58.0, "allocated_shares": 6, "quantity": 6}
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=client):
                audit_bow = pipeline.evaluate_danial_compliance(
                    candidate=_base_candidate("US.BOW"),
                    haziq_res=haziq,
                    account_equity=1000.0,
                    now_ny=now_ny,
                    mock_market_window=True,
                    trading_mode="DAY",
                )
                audit_live = pipeline.evaluate_danial_compliance(
                    candidate=_base_candidate("US.LIVE"),
                    haziq_res=haziq,
                    account_equity=1000.0,
                    now_ny=now_ny,
                    mock_market_window=True,
                    trading_mode="DAY",
                )
            bow_checks = {c["rule"]: c for c in audit_bow["rule_checks"]}
            self.assertTrue(bow_checks["Active Position Control (Avoid Duplicate Buys)"]["passed"], msg=str(bow_checks))
            self.assertTrue(bow_checks["3_max_concurrent_positions_le_3_tradable_only"]["passed"], msg=str(bow_checks))
            self.assertIn("(1)", bow_checks["3_max_concurrent_positions_le_3_tradable_only"]["detail"])
            self.assertFalse(audit_live["passed"])
            self.assertIn("active Moomoo order", audit_live["rejection_reason"])


class TestScreenerHealthcheckConfig(unittest.TestCase):
    def test_docker_compose_screener_healthcheck_uses_proc_not_pgrep(self):
        compose_text = Path("docker-compose.yml").read_text(encoding="utf-8")
        self.assertNotIn("pgrep", compose_text)
        self.assertIn("src.main", compose_text)
        self.assertIn("/proc", compose_text)
        self.assertIn("os.getpid()", compose_text)


if __name__ == "__main__":
    unittest.main()
