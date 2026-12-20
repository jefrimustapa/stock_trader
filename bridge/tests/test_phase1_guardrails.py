"""Regression & BVA tests for Phase 1 (#122):
- Enforce hard_rules (incl. Rule 6 14:45 NY cutoff), combined scale-in risk/cap, and fee-drag gate
  in AgentPipeline._submit_approved_buy_order().
- Prevent caller from incrementing orders_placed or recording APPROVED_FOR_EXECUTION when rejected.
- Guard cancel_unfilled_day_orders() and evaluate_exit_sentinel() with active Mon-Fri [15:50, 16:00) NY window.
- Pass order_type='MARKET' only to client.submit_order() (after OrderRequest validation) on EXIT_SENTINEL_DAY_TIME_EXIT.
- Map optional order_type='MARKET' -> OrderType.MARKET in MoomooClient.submit_order().
- Update _build_danial_hard_rules_guide() with DAY trading window and Fee-Drag Gate.
"""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.hard_rules import HardRulesEngine
from bridge.src.moomoo_client import MoomooClient, OrderType
from bridge.src.routes.agents import _build_danial_hard_rules_guide

NY_TZ = ZoneInfo("America/New_York")


class _FakeMoomooClient:
    def __init__(self, positions=None, open_orders=None):
        self.trd_env = "SIMULATE"
        self.submitted_orders = []
        self.cancelled_orders = []
        self._positions = positions or []
        self._open_orders = open_orders or []

    def is_connected(self):
        return True

    def connect(self):
        return True

    def get_connection_status(self):
        return "CONNECTED"

    def query_positions(self):
        return list(self._positions)

    def get_stock_quote(self, symbol):
        return {"cur_price": 31.55, "price": 31.55, "is_tradable": True, "is_delisted": False}

    def query_orders(self):
        return list(self._open_orders)

    def submit_order(self, order_dict):
        self.submitted_orders.append(dict(order_dict))
        return {
            "order_id": f"MOCK-{len(self.submitted_orders)}",
            "client_order_id": order_dict.get("client_order_id"),
            "status": "SUBMITTED",
            "opend_status": "CONNECTED",
            "error": None,
        }

    def cancel_order(self, order_id):
        self.cancelled_orders.append(order_id)
        return {"success": True}


class TestPhase1Guardrails(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.activity_db = Path(self._tmpdir.name) / "agent_activity.sqlite"
        self.equity_db = Path(self._tmpdir.name) / "equity_baseline.sqlite"
        self.client = _FakeMoomooClient()
        self.pipeline = AgentPipeline(
            db_path=self.activity_db,
            moomoo_client=self.client,
        )
        self.pipeline.trading_mode = "DAY"
        self.pipeline.hard_rules_engine = HardRulesEngine(self.equity_db)
        self.pipeline.get_max_buying_power_limit = lambda: 1000.0
        self.pipeline.get_pause_buying_status = lambda: False

    def tearDown(self):
        self._tmpdir.cleanup()

    def _seed_cycle_and_candidate(self, cycle_id="CYC-TEST-1", symbol="US.CBLL", price=31.62, adv_20=10_000_000):
        import json
        now_iso = "2026-12-18T20:40:00+00:00"
        cand = {
            "symbol": symbol,
            "price": price,
            "nominal_price": price,
            "adv_20": adv_20,
            "flow_type": "BUY",
            "trading_mode": "DAY",
            "account_equity": 1000.0,
        }
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO simulation_cycles (
                    cycle_id, created_at, status, total_candidates, trading_mode
                ) VALUES (?, ?, 'IN_PROGRESS', 1, 'DAY')
                """,
                (cycle_id, now_iso),
            )
            conn.execute(
                """
                INSERT INTO pipeline_candidates (
                    cycle_id, symbol, flow_type, candidate_json, status, created_at
                ) VALUES (?, ?, 'BUY', ?, 'PENDING_L3', ?)
                """,
                (cycle_id, symbol, json.dumps(cand), now_iso),
            )
        return cand

    def _seed_open_day_order(self, order_id="ORD-OPEN-1", symbol="US.CCL", qty=1, price=31.55):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, trading_mode, source, created_at
                ) VALUES (?, ?, 'CYC-1', ?, 'BUY', ?, ?, 29.0, 35.0,
                          'SUBMITTED', 'CONNECTED', 'test', 'DAY', 'AGENT_PIPELINE', '2026-12-18T19:00:00+00:00')
                """,
                (f"CID-{order_id}", order_id, symbol, qty, price),
            )

    def _seed_filled_day_buy(self, order_id="ORD-FILL-1", symbol="US.CCL", qty=1, price=31.425):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, trading_mode, source, created_at
                ) VALUES (?, ?, 'CYC-1', ?, 'BUY', ?, ?, 29.84, 33.80,
                          'FILLED', 'CONNECTED', 'test', 'DAY', 'AGENT_PIPELINE', '2026-12-18T19:07:09+00:00')
                """,
                (f"CID-{order_id}", order_id, symbol, qty, price),
            )

    def test_eod_flatten_window_bva(self):
        self.assertTrue(hasattr(self.pipeline, "_is_day_eod_flatten_window"))
        fn = self.pipeline._is_day_eod_flatten_window
        self.assertFalse(fn(datetime(2026, 12, 18, 15, 49, 59, tzinfo=NY_TZ)))  # Fri 15:49:59
        self.assertTrue(fn(datetime(2026, 12, 18, 15, 50, 0, tzinfo=NY_TZ)))    # Fri 15:50:00
        self.assertTrue(fn(datetime(2026, 12, 18, 15, 59, 59, tzinfo=NY_TZ)))   # Fri 15:59:59
        self.assertFalse(fn(datetime(2026, 12, 18, 16, 0, 0, tzinfo=NY_TZ)))    # Fri 16:00:00
        self.assertFalse(fn(datetime(2026, 12, 18, 20, 1, 0, tzinfo=NY_TZ)))    # Fri 20:01:00
        self.assertFalse(fn(datetime(2026, 12, 19, 20, 1, 0, tzinfo=NY_TZ)))    # Sat 20:01:00
        self.assertFalse(fn(datetime(2026, 12, 20, 20, 1, 0, tzinfo=NY_TZ)))    # Sun 20:01:00

    def test_cancel_unfilled_day_orders_skips_weekend(self):
        self._seed_open_day_order()
        sat_ny = datetime(2026, 12, 19, 20, 1, 0, tzinfo=NY_TZ)
        cancelled = self.pipeline.cancel_unfilled_day_orders(now_ny=sat_ny)
        self.assertEqual(cancelled, [])
        self.assertEqual(self.client.cancelled_orders, [])

    def test_exit_sentinel_skips_weekend_resubmit(self):
        self._seed_filled_day_buy()
        self.client._positions = [
            {"code": "US.CCL", "qty": 1, "can_sell_qty": 1, "cost_price": 31.425, "nominal_price": 31.25}
        ]
        sat_ny = datetime(2026, 12, 19, 20, 1, 0, tzinfo=NY_TZ)
        exits = self.pipeline.evaluate_exit_sentinel(now_ny=sat_ny, mock_market_prices={"US.CCL": 31.25})
        self.assertEqual(exits, [])
        self.assertEqual(self.client.submitted_orders, [])

    def test_execute_position_exit_eod_uses_market_order(self):
        self._seed_filled_day_buy()
        self.client._positions = [
            {"code": "US.CCL", "qty": 1, "can_sell_qty": 1, "cost_price": 31.425, "nominal_price": 31.55}
        ]
        res = self.pipeline.execute_position_exit(
            symbol="US.CCL",
            quantity=1,
            reason="EXIT_SENTINEL_DAY_TIME_EXIT",
            exit_price=31.55,
        )
        self.assertTrue(res["success"])
        self.assertEqual(len(self.client.submitted_orders), 1)
        self.assertEqual(self.client.submitted_orders[0].get("order_type"), "MARKET")
        self.assertGreater(self.client.submitted_orders[0].get("entry_price", 0), 0)

    def test_submit_approved_buy_rejects_after_1445_ny(self):
        cand = self._seed_cycle_and_candidate(price=31.62)
        order_req = {
            "client_order_id": "ORD-LATE-1",
            "symbol": "US.CBLL",
            "quantity": 5,
            "entry_price": 31.62,
            "stop_loss_price": 30.16,
            "order_side": "BUY",
            "time_in_force": "DAY",
            "trading_mode": "DAY",
        }
        fri_late = datetime(2026, 12, 18, 15, 40, 34, tzinfo=NY_TZ)
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = fri_late
            mock_dt.fromisoformat = datetime.fromisoformat
            mock_dt.strptime = datetime.strptime
            res = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST-1",
                symbol="US.CBLL",
                order_req_data=order_req,
                take_profit_price=35.0,
                candidate=cand,
                mode="DAY",
            )
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "REJECTED")
        self.assertIn("RULE_6", res["message"].upper() if "RULE_6" in res["message"].upper() else "TRADING WINDOW")
        self.assertEqual(self.client.submitted_orders, [])

    def test_submit_approved_buy_rejects_fee_drag_micro_order(self):
        self.pipeline.get_max_buying_power_limit = lambda: 250.0
        cand = self._seed_cycle_and_candidate(price=31.62)
        cand["account_equity"] = 250.0
        order_req = {
            "client_order_id": "ORD-MICRO-1",
            "symbol": "US.CBLL",
            "quantity": 1,
            "entry_price": 31.62,
            "stop_loss_price": 30.16,
            "order_side": "BUY",
            "time_in_force": "DAY",
            "trading_mode": "DAY",
        }
        fri_ok = datetime(2026, 12, 18, 14, 10, 0, tzinfo=NY_TZ)
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = fri_ok
            mock_dt.fromisoformat = datetime.fromisoformat
            mock_dt.strptime = datetime.strptime
            res = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST-1",
                symbol="US.CBLL",
                order_req_data=order_req,
                take_profit_price=33.86,
                candidate=cand,
                mode="DAY",
            )
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "REJECTED")
        self.assertIn("NOTIONAL", res["message"].upper())
        self.assertEqual(self.client.submitted_orders, [])

    def test_submit_approved_buy_rejects_combined_scale_in_exposure(self):
        self.pipeline.get_max_buying_power_limit = lambda: 1000.0
        self._seed_filled_day_buy(order_id="ORD-SIND-1", symbol="US.SIND", qty=9, price=11.12)
        cand = self._seed_cycle_and_candidate(symbol="US.SIND", price=11.76, adv_20=9_000_000)
        cand["is_held"] = True
        cand["allow_scale_in"] = True
        self.client._positions = [
            {"code": "US.SIND", "qty": 9, "can_sell_qty": 9, "cost_price": 11.12, "nominal_price": 11.76}
        ]
        # Existing 9 * 11.76 = $105.84; adding 10 * 11.76 = $117.60 -> $223.44 > $200.00 (20% cap)
        order_req = {
            "client_order_id": "ORD-SCALE-OVER",
            "symbol": "US.SIND",
            "quantity": 10,
            "entry_price": 11.76,
            "stop_loss_price": 10.76,
            "order_side": "BUY",
            "time_in_force": "DAY",
            "trading_mode": "DAY",
        }
        fri_ok = datetime(2026, 12, 18, 14, 20, 0, tzinfo=NY_TZ)
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = fri_ok
            mock_dt.fromisoformat = datetime.fromisoformat
            mock_dt.strptime = datetime.strptime
            res = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST-1",
                symbol="US.SIND",
                order_req_data=order_req,
                take_profit_price=14.28,
                candidate=cand,
                mode="DAY",
            )
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "REJECTED")
        self.assertEqual(self.client.submitted_orders, [])

    def test_danial_caller_does_not_increment_orders_placed_on_rejection(self):
        cand = self._seed_cycle_and_candidate(price=31.62)
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                UPDATE pipeline_candidates SET status = 'PENDING_L3'
                WHERE cycle_id = 'CYC-TEST-1' AND symbol = 'US.CBLL'
                """
            )
        analysis = {
            "agent": "Danial",
            "passed": True,
            "rule_checks": [],
            "order_request": {
                "client_order_id": "ORD-DANIAL-LATE",
                "symbol": "US.CBLL",
                "quantity": 5,
                "entry_price": 31.62,
                "stop_loss_price": 30.16,
                "order_side": "BUY",
                "time_in_force": "DAY",
                "trading_mode": "DAY",
            },
        }
        fri_late = datetime(2026, 12, 18, 15, 40, 34, tzinfo=NY_TZ)
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = fri_late
            mock_dt.fromisoformat = datetime.fromisoformat
            mock_dt.strptime = datetime.strptime
            self.pipeline._record_agent_deliberation_body(
                cycle_id="CYC-TEST-1",
                sym="US.CBLL",
                ticker_label="CBLL",
                agent_key="danial",
                tag="L3",
                analysis=analysis,
                wake_next=False,
                async_wake=False,
                now_utc=fri_late,
                start_ns=0,
            )
        with self.pipeline._get_connection() as conn:
            cyc = conn.execute(
                "SELECT passed_l3, orders_placed FROM simulation_cycles WHERE cycle_id = 'CYC-TEST-1'"
            ).fetchone()
            delib = conn.execute(
                "SELECT final_decision FROM agent_deliberations WHERE cycle_id = 'CYC-TEST-1' AND symbol = 'US.CBLL'"
            ).fetchone()
        self.assertEqual(cyc["passed_l3"], 0)
        self.assertEqual(cyc["orders_placed"], 0)
        self.assertIsNotNone(delib)
        self.assertTrue(delib["final_decision"].startswith("REJECTED_BACKEND_GUARDRAIL"))

    def test_moomoo_client_maps_market_order_type(self):
        client = MoomooClient(host="127.0.0.1", port=11111)
        client._connected = True
        client._account_id = "3123530"
        mock_ctx = MagicMock()
        import pandas as pd
        mock_ctx.place_order.return_value = (0, pd.DataFrame([{"order_id": "999"}]))
        client.get_trade_context = lambda: mock_ctx
        resp = client.submit_order({
            "client_order_id": "CID-MKT-1",
            "symbol": "US.CCL",
            "quantity": 1,
            "entry_price": 31.55,
            "order_side": "SELL",
            "time_in_force": "DAY",
            "order_type": "MARKET",
        })
        self.assertEqual(resp["status"], "SUBMITTED")
        _, kwargs = mock_ctx.place_order.call_args
        expected_mkt = OrderType.MARKET if OrderType else "MARKET"
        self.assertEqual(kwargs["order_type"], expected_mkt)

        # Default order_type should map to NORMAL
        client.submit_order({
            "client_order_id": "CID-NRM-1",
            "symbol": "US.CCL",
            "quantity": 1,
            "entry_price": 31.55,
            "order_side": "BUY",
            "time_in_force": "DAY",
        })
        _, kwargs_default = mock_ctx.place_order.call_args
        expected_nrm = OrderType.NORMAL if OrderType else "NORMAL"
        self.assertEqual(kwargs_default["order_type"], expected_nrm)

    def test_danial_hard_rules_guide_includes_day_window_and_fee_drag(self):
        guide = _build_danial_hard_rules_guide()
        rules_text = " ".join(guide.get("rules", []))
        self.assertIn("1445", rules_text.replace(":", ""))
        self.assertIn("fee_drag", rules_text.lower())

    def test_submit_approved_buy_rejects_extra_order_request_field_cleanly(self):
        cand = self._seed_cycle_and_candidate(price=31.62)
        order_req = {
            "client_order_id": "ORD-EXTRA-1",
            "symbol": "US.CBLL",
            "quantity": 5,
            "entry_price": 31.62,
            "stop_loss_price": 30.16,
            "order_side": "BUY",
            "time_in_force": "DAY",
            "trading_mode": "DAY",
            "order_type": "MARKET",  # forbidden extra field on OrderRequest
        }
        res = self.pipeline._submit_approved_buy_order(
            cycle_id="CYC-TEST-1",
            symbol="US.CBLL",
            order_req_data=order_req,
            take_profit_price=35.0,
            candidate=cand,
            mode="DAY",
        )
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "REJECTED")
        self.assertIn("INVALID_ORDER_REQUEST", res["message"])
        self.assertEqual(self.client.submitted_orders, [])


if __name__ == "__main__":
    unittest.main()
