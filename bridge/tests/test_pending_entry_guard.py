"""Unit, BVA, race-condition, dynamic-override, and E2E tests for Pending Entry Guard."""

import math
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig

NY_TZ = ZoneInfo("America/New_York")


class _FakeMoomooClient:
    def __init__(self, connected=True, cancel_responses=None, quotes=None, live_orders=None):
        self.trd_env = "SIMULATE"
        self._connected = connected
        self._cancel_responses = dict(cancel_responses or {})
        self._quotes = dict(quotes or {})
        self._live_orders = list(live_orders or [])
        self.cancelled_orders = []
        self.invalidate_calls = 0

    def is_connected(self):
        return self._connected

    def query_positions(self):
        return []

    def query_orders(self):
        return list(self._live_orders)

    def get_stock_quote(self, symbol):
        val = self._quotes.get(symbol)
        if isinstance(val, Exception):
            raise val
        return val

    def cancel_order(self, order_id):
        self.cancelled_orders.append(order_id)
        resp = self._cancel_responses.get(order_id, {"success": True, "message": "cancelled"})
        if isinstance(resp, Exception):
            raise resp
        return resp

    def invalidate_positions_cache(self):
        self.invalidate_calls += 1


class TestPendingEntryGuard(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "agent_activity.sqlite"
        self.client = _FakeMoomooClient()
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.client)
        self.pipeline.trading_mode = "DAY"
        self.pipeline.get_trading_enabled_status = lambda: True
        self.now_ny = datetime(2026, 12, 29, 10, 30, 0, tzinfo=NY_TZ)  # Tuesday RTH
        self.now_utc = self.now_ny.astimezone(timezone.utc)
        self.rth_schedule = {
            "is_trading_day": True,
            "regular_open": datetime(2026, 12, 29, 9, 30, 0, tzinfo=NY_TZ).time(),
            "regular_close": datetime(2026, 12, 29, 16, 0, 0, tzinfo=NY_TZ).time(),
            "day_eod_cutoff": datetime(2026, 12, 29, 15, 50, 0, tzinfo=NY_TZ).time(),
        }

    def tearDown(self):
        self._tmpdir.cleanup()

    def _insert_order(
        self,
        order_id,
        symbol="US.NGL",
        side="BUY",
        qty=20,
        dealt_qty=0,
        entry_price=16.52,
        sl=16.22,
        tp=17.12,
        status="SUBMITTED",
        trading_mode="DAY",
        source="AGENT_PIPELINE",
        created_at=None,
    ):
        ts = created_at or (self.now_utc - timedelta(minutes=5)).isoformat()
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity, dealt_qty,
                    entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', 'initial', 'DAY', ?, ?, ?)
                """,
                (
                    f"CLI-{order_id}", order_id, "CYC-TEST", symbol, side, qty, dealt_qty,
                    entry_price, entry_price, sl, tp, status, trading_mode, source, ts,
                ),
            )
            conn.commit()

    def _get_order(self, order_id):
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            return dict(
                conn.execute("SELECT * FROM paper_orders WHERE order_id = ?", (order_id,)).fetchone()
            )

    def test_stale_ttl_boundary_and_filters(self):
        # Exact TTL boundary (20m) -> cancelled
        self._insert_order("O-EXACT", created_at=(self.now_utc - timedelta(minutes=20)).isoformat())
        # Just under TTL (19m59s) -> kept open
        self._insert_order("O-FRESH", symbol="US.AAA", created_at=(self.now_utc - timedelta(minutes=19, seconds=59)).isoformat())
        # Non-DAY / non-BUY / exit source / partial fill -> ignored
        self._insert_order("O-SWING", symbol="US.SWG", trading_mode="SWING", created_at=(self.now_utc - timedelta(minutes=60)).isoformat())
        self._insert_order("O-SELL", symbol="US.SEL", side="SELL", created_at=(self.now_utc - timedelta(minutes=60)).isoformat())
        self._insert_order("O-EXIT", symbol="US.EXT", source="EXIT_SENTINEL_SL", created_at=(self.now_utc - timedelta(minutes=60)).isoformat())
        self._insert_order("O-EARLY", symbol="US.ERL", source="AGENT_EARLY_EXIT", created_at=(self.now_utc - timedelta(minutes=60)).isoformat())
        self._insert_order("O-PART", symbol="US.PRT", dealt_qty=5, created_at=(self.now_utc - timedelta(minutes=60)).isoformat())
        # Case-insensitive lowercase day/buy with PENDING status -> still cancelled
        self._insert_order("O-LOWER", symbol="US.LOW", side="buy", trading_mode="day", status="PENDING", created_at=(self.now_utc - timedelta(minutes=25)).isoformat())

        res = self.pipeline.guard_pending_buy_orders(
            mock_market_prices={"US.NGL": 16.55, "US.AAA": 16.55, "US.LOW": 16.55},
            now_ny=self.now_ny,
            schedule=self.rth_schedule,
        )
        cancelled_ids = {r["order_id"] for r in res if r["status"] == "CANCELLED"}
        self.assertEqual(cancelled_ids, {"O-EXACT", "O-LOWER"})
        self.assertIn("STALE_ENTRY_TTL", self._get_order("O-EXACT")["message"])
        self.assertEqual(self._get_order("O-FRESH")["status"], "SUBMITTED")
        self.assertEqual(self._get_order("O-SWING")["status"], "SUBMITTED")
        self.assertEqual(self._get_order("O-SELL")["status"], "SUBMITTED")
        self.assertEqual(self._get_order("O-EXIT")["status"], "SUBMITTED")
        self.assertEqual(self._get_order("O-EARLY")["status"], "SUBMITTED")
        self.assertEqual(self._get_order("O-PART")["status"], "SUBMITTED")

        # TTL=0 disables TTL cancellation in guard_pending_buy_orders()
        with patch.object(BridgeConfig, "PENDING_BUY_TTL_MINUTES", 0):
            res_no_ttl = self.pipeline.guard_pending_buy_orders(
                mock_market_prices={"US.AAA": 16.55},
                now_ny=self.now_ny + timedelta(minutes=30),
                schedule=self.rth_schedule,
            )
        self.assertEqual(res_no_ttl, [])
        self.assertEqual(self._get_order("O-FRESH")["status"], "SUBMITTED")

    def test_sl_breach_falling_knife_and_runaway_guards(self):
        # SL breach equality (16.22 == SL)
        self._insert_order("O-SL", symbol="US.SLB", entry_price=16.52, sl=16.22, tp=17.12)
        # Falling knife drop equality: 100 * (1 - 0.015) = 98.50 (with SL much lower at 95.0)
        self._insert_order("O-DROP", symbol="US.DRP", entry_price=100.0, sl=95.0, tp=105.0)
        # Runaway % equality: 100 * (1 + 0.02) = 102.00
        self._insert_order("O-RUN", symbol="US.RUN", entry_price=100.0, sl=96.0, tp=110.0)
        # Runaway via TP equality (TP 101.50 < 102.00)
        self._insert_order("O-TP", symbol="US.TP", entry_price=100.0, sl=96.0, tp=101.5)
        # Healthy inside band
        self._insert_order("O-OK", symbol="US.OK", entry_price=100.0, sl=96.0, tp=105.0)

        res = self.pipeline.guard_pending_buy_orders(
            mock_market_prices={
                "US.SLB": 16.22,
                "US.DRP": 98.50,
                "US.RUN": 102.00,
                "US.TP": 101.50,
                "US.OK": 100.50,
            },
            now_ny=self.now_ny,
            schedule=self.rth_schedule,
        )
        reasons = {r["order_id"]: r["reason"] for r in res}
        self.assertEqual(reasons, {
            "O-SL": "SL_BREACH_GUARD",
            "O-DROP": "FALLING_KNIFE_DROP",
            "O-RUN": "RUNAWAY_PRICE_GUARD",
            "O-TP": "RUNAWAY_PRICE_GUARD",
        })
        self.assertEqual(self._get_order("O-OK")["status"], "SUBMITTED")

    def test_invalid_prices_and_clock_skew_safe(self):
        # Future created_at (clock skew) + invalid DB SL/TP=0
        self._insert_order(
            "O-SKEW",
            symbol="US.SKW",
            entry_price=100.0,
            sl=0.0,
            tp=0.0,
            created_at=(self.now_utc + timedelta(minutes=10)).isoformat(),
        )
        # Bad live quotes: NaN, inf, bool, negative, zero
        for oid, sym in [
            ("O-NAN", "US.NAN"),
            ("O-INF", "US.INF"),
            ("O-BOOL", "US.BOL"),
            ("O-NEG", "US.NEG"),
            ("O-ZERO", "US.ZER"),
        ]:
            self._insert_order(oid, symbol=sym, entry_price=100.0, sl=95.0, tp=105.0)

        res = self.pipeline.guard_pending_buy_orders(
            mock_market_prices={
                "US.SKW": 100.1,
                "US.NAN": math.nan,
                "US.INF": math.inf,
                "US.BOL": True,
                "US.NEG": -10.0,
                "US.ZER": 0.0,
            },
            now_ny=self.now_ny,
            schedule=self.rth_schedule,
        )
        self.assertEqual(res, [])
        for oid in ("O-SKEW", "O-NAN", "O-INF", "O-BOOL", "O-NEG", "O-ZERO"):
            self.assertEqual(self._get_order(oid)["status"], "SUBMITTED")

    def test_filled_all_race_variants_mark_filled_and_invalidate_cache(self):
        self.client._cancel_responses = {
            "O-MSG": {"success": False, "message": "Broker returned FILLED_ALL"},
            "O-ERR": {"success": False, "error": "cancel rejected: FILLED_ALL"},
            "O-EXC": RuntimeError("OpenD FILLED_ALL race"),
            "O-FAIL": {"success": False, "error": "OpenD timeout"},
        }
        for oid, sym in [
            ("O-MSG", "US.M1"),
            ("O-ERR", "US.E1"),
            ("O-EXC", "US.X1"),
            ("O-FAIL", "US.F1"),
        ]:
            self._insert_order(
                oid, symbol=sym, qty=25, dealt_qty=0,
                created_at=(self.now_utc - timedelta(minutes=30)).isoformat(),
            )

        res = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        statuses = {r["order_id"]: r["status"] for r in res}
        self.assertEqual(statuses, {"O-MSG": "FILLED", "O-ERR": "FILLED", "O-EXC": "FILLED"})
        for oid in ("O-MSG", "O-ERR", "O-EXC"):
            row = self._get_order(oid)
            self.assertEqual(row["status"], "FILLED")
            self.assertEqual(row["dealt_qty"], 25)
        self.assertEqual(self._get_order("O-FAIL")["status"], "SUBMITTED")
        self.assertEqual(self.client.invalidate_calls, 3)

    def test_disconnected_broker_fails_closed_keeps_order_open(self):
        self.client._connected = False
        self._insert_order("O-OFF", created_at=(self.now_utc - timedelta(minutes=25)).isoformat())
        res = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        self.assertEqual(res, [])
        self.assertEqual(self._get_order("O-OFF")["status"], "SUBMITTED")
        self.assertEqual(self.client.cancelled_orders, [])

    def test_malformed_cancel_payload_fails_closed(self):
        self.client._cancel_responses = {
            "O-EMPTY": {},
            "O-ERRONLY": {"error": "timeout"},
            "O-NONE": None,
            "O-BOOL": False,
        }
        for oid, sym in [
            ("O-EMPTY", "US.M1"),
            ("O-ERRONLY", "US.E1"),
            ("O-NONE", "US.N1"),
            ("O-BOOL", "US.B1"),
        ]:
            self._insert_order(oid, symbol=sym, created_at=(self.now_utc - timedelta(minutes=25)).isoformat())

        res = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        self.assertEqual(res, [])
        for oid in ("O-EMPTY", "O-ERRONLY", "O-NONE", "O-BOOL"):
            self.assertEqual(self._get_order(oid)["status"], "SUBMITTED")

    def test_toctou_live_broker_partial_and_filled_guard(self):
        self._insert_order("O-PART-LIVE", symbol="US.PL", qty=20, dealt_qty=0, created_at=(self.now_utc - timedelta(minutes=30)).isoformat())
        self._insert_order("O-FULL-LIVE", symbol="US.FL", qty=20, dealt_qty=0, created_at=(self.now_utc - timedelta(minutes=30)).isoformat())
        self.client._live_orders = [
            {"order_id": "O-PART-LIVE", "order_status": "FILLED_PART", "dealt_qty": 5},
            {"order_id": "O-FULL-LIVE", "order_status": "FILLED_ALL", "dealt_qty": 20},
        ]

        res = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        self.assertEqual(self.client.cancelled_orders, [])
        self.assertEqual(self._get_order("O-PART-LIVE")["status"], "SUBMITTED")
        self.assertEqual(self._get_order("O-FULL-LIVE")["status"], "FILLED")
        self.assertEqual(self._get_order("O-FULL-LIVE")["dealt_qty"], 20)
        self.assertIn("LIVE_ALREADY_FILLED", self._get_order("O-FULL-LIVE")["message"])
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["status"], "FILLED")
        self.assertEqual(self.client.invalidate_calls, 1)

    def test_cur_price_zero_falls_back_to_valid_price(self):
        self._insert_order("O-FB", symbol="US.FB", entry_price=16.52, sl=16.22, tp=17.12)
        self.client._quotes["US.FB"] = {"cur_price": 0.0, "price": 16.10}
        res = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["reason"], "SL_BREACH_GUARD")
        self.assertEqual(self._get_order("O-FB")["status"], "CANCELLED")

    def test_query_orders_error_and_bad_live_dealt_qty_fail_closed(self):
        self._insert_order("O-QERR", symbol="US.QE", created_at=(self.now_utc - timedelta(minutes=30)).isoformat())

        def _boom(raise_on_error=False):
            raise RuntimeError("OpenD RPC failed")

        with patch.object(self.client, "query_orders", side_effect=_boom):
            res = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        self.assertEqual(res, [])
        self.assertEqual(self._get_order("O-QERR")["status"], "SUBMITTED")
        self.assertEqual(self.client.cancelled_orders, [])

        # FILLED_PART with dealt_qty=0, NaN, and bool all fail closed
        for oid, sym, lo in [
            ("O-FP0", "US.FP0", {"order_id": "O-FP0", "order_status": "FILLED_PART", "dealt_qty": 0}),
            ("O-DNAN", "US.DN", {"order_id": "O-DNAN", "order_status": "SUBMITTED", "dealt_qty": math.nan}),
            ("O-DBOOL", "US.DB", {"order_id": "O-DBOOL", "order_status": "SUBMITTED", "dealt_qty": True}),
            ("O-DBAD", "US.BX", {"order_id": "O-DBAD", "order_status": "SUBMITTED", "dealt_qty": "bad"}),
        ]:
            self._insert_order(oid, symbol=sym, created_at=(self.now_utc - timedelta(minutes=30)).isoformat())
            self.client._live_orders.append(lo)

        res2 = self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule)
        cancelled_ids = {r["order_id"] for r in res2}
        self.assertEqual(cancelled_ids, {"O-QERR"})
        for oid in ("O-FP0", "O-DNAN", "O-DBOOL", "O-DBAD"):
            self.assertEqual(self._get_order(oid)["status"], "SUBMITTED")

    def test_naive_created_at_treated_as_ny_tz(self):
        # 5 minutes ago in naive NY time -> fresh (must NOT be misread as UTC and cancelled)
        naive_ny_fresh = (self.now_ny - timedelta(minutes=5)).replace(tzinfo=None).isoformat()
        self._insert_order("O-NAIVE-FRESH", symbol="US.NF", created_at=naive_ny_fresh)
        # 25 minutes ago in naive NY time -> stale -> cancelled
        naive_ny_stale = (self.now_ny - timedelta(minutes=25)).replace(tzinfo=None).isoformat()
        self._insert_order("O-NAIVE-STALE", symbol="US.NS", created_at=naive_ny_stale)

        res = self.pipeline.guard_pending_buy_orders(
            mock_market_prices={"US.NF": 16.55, "US.NS": 16.55},
            now_ny=self.now_ny,
            schedule=self.rth_schedule,
        )
        self.assertEqual([r["order_id"] for r in res], ["O-NAIVE-STALE"])
        self.assertEqual(self._get_order("O-NAIVE-FRESH")["status"], "SUBMITTED")

    def test_skips_outside_rth_weekend_and_disabled(self):
        self._insert_order("O-WK", created_at=(self.now_utc - timedelta(minutes=60)).isoformat())
        # Weekend
        self.assertEqual(
            self.pipeline.guard_pending_buy_orders(
                now_ny=self.now_ny,
                schedule={**self.rth_schedule, "is_trading_day": False},
            ),
            [],
        )
        # Pre-market
        pre_ny = datetime(2026, 12, 29, 9, 29, 0, tzinfo=NY_TZ)
        self.assertEqual(
            self.pipeline.guard_pending_buy_orders(now_ny=pre_ny, schedule=self.rth_schedule),
            [],
        )
        # Disabled flag
        with patch.object(BridgeConfig, "PENDING_ENTRY_GUARD_ENABLED", False):
            self.assertEqual(
                self.pipeline.guard_pending_buy_orders(now_ny=self.now_ny, schedule=self.rth_schedule),
                [],
            )
        self.assertEqual(self._get_order("O-WK")["status"], "SUBMITTED")

    def test_dynamic_runtime_config_overrides_and_fallbacks(self):
        self._insert_order(
            "O-TTL5",
            symbol="US.T5",
            entry_price=100.0,
            sl=95.0,
            tp=110.0,
            created_at=(self.now_utc - timedelta(minutes=6)).isoformat(),
        )
        self._insert_order(
            "O-R1",
            symbol="US.R1",
            entry_price=100.0,
            sl=95.0,
            tp=110.0,
            created_at=(self.now_utc - timedelta(minutes=1)).isoformat(),
        )
        self._insert_order(
            "O-D1",
            symbol="US.D1",
            entry_price=100.0,
            sl=95.0,
            tp=110.0,
            created_at=(self.now_utc - timedelta(minutes=1)).isoformat(),
        )
        with (
            patch.object(BridgeConfig, "PENDING_BUY_TTL_MINUTES", 5),
            patch.object(BridgeConfig, "PENDING_BUY_RUNAWAY_PCT", 0.01),
            patch.object(BridgeConfig, "PENDING_BUY_BEARISH_DROP_PCT", 0.01),
        ):
            res = self.pipeline.guard_pending_buy_orders(
                mock_market_prices={"US.T5": 100.0, "US.R1": 101.0, "US.D1": 99.0},
                now_ny=self.now_ny,
                schedule=self.rth_schedule,
            )
        reasons = {r["order_id"]: r["reason"] for r in res}
        self.assertEqual(reasons, {
            "O-TTL5": "STALE_ENTRY_TTL",
            "O-R1": "RUNAWAY_PRICE_GUARD",
            "O-D1": "FALLING_KNIFE_DROP",
        })

        # TTL=0 disables TTL check; invalid overrides fall back cleanly
        with (
            patch.object(BridgeConfig, "PENDING_BUY_TTL_MINUTES", 0),
            patch.object(BridgeConfig, "PENDING_BUY_RUNAWAY_PCT", True),
            patch.object(BridgeConfig, "PENDING_BUY_BEARISH_DROP_PCT", -0.5),
            patch.object(BridgeConfig, "PENDING_ENTRY_GUARD_ENABLED", "maybe"),
        ):
            self.assertEqual(BridgeConfig.get_pending_buy_ttl_minutes(), 0)
            self.assertEqual(BridgeConfig.get_pending_buy_runaway_pct(), 0.02)
            self.assertEqual(BridgeConfig.get_pending_buy_bearish_drop_pct(), 0.015)
            self.assertTrue(BridgeConfig.get_pending_entry_guard_enabled())

    def test_e2e_evaluate_exit_sentinel_invokes_guard(self):
        self._insert_order(
            "3360296",
            symbol="US.NGL",
            qty=20,
            entry_price=16.52,
            sl=16.22,
            tp=17.12,
            created_at=(self.now_utc - timedelta(minutes=21)).isoformat(),
        )
        self._insert_order(
            "3360297",
            symbol="US.FALL",
            qty=10,
            entry_price=20.00,
            sl=19.50,
            tp=21.00,
            created_at=(self.now_utc - timedelta(minutes=2)).isoformat(),
        )
        self.client._quotes["US.FALL"] = {"cur_price": 19.45}

        with patch.object(self.pipeline, "get_us_session_schedule", return_value=self.rth_schedule):
            self.pipeline.evaluate_exit_sentinel(now_ny=self.now_ny)

        self.assertIn("3360296", self.client.cancelled_orders)
        self.assertIn("3360297", self.client.cancelled_orders)
        self.assertEqual(self._get_order("3360296")["status"], "CANCELLED")
        self.assertIn("STALE_ENTRY_TTL", self._get_order("3360296")["message"])
        self.assertEqual(self._get_order("3360297")["status"], "CANCELLED")
        self.assertIn("SL_BREACH_GUARD", self._get_order("3360297")["message"])


if __name__ == "__main__":
    unittest.main()
