"""Regression, BVA, and branch tests for positions cache invalidation,
urgent exit marketable limit buffer, and exact FIFO cost basis rounding."""

import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.fee_model import MoomooFeeModel
from bridge.src.moomoo_client import MoomooClient
from bridge.src.routes.agents import get_agent_cycle_context


def _make_pipeline(tmpdir: str, mock_client=None) -> AgentPipeline:
    db_path = Path(tmpdir) / "agent_activity.sqlite"
    if mock_client is None:
        client = MagicMock()
        client.is_connected.return_value = True
        client.get_connection_status.return_value = "CONNECTED"
        client.trd_env = "SIMULATE"
        client.query_positions.return_value = []
        client.get_positions_meta.return_value = {"stale": False, "is_stale": False}
    else:
        client = mock_client
    pipeline = AgentPipeline(db_path=db_path, moomoo_client=client)
    pipeline.trading_mode = "DAY"
    pipeline.get_trading_enabled_status = lambda: True
    pipeline.get_max_buying_power_limit = lambda: 1000.0
    return pipeline


class TestPositionsCacheInvalidation(unittest.TestCase):
    def _make_client(self) -> MoomooClient:
        client = MoomooClient.__new__(MoomooClient)
        client.trd_env = "SIMULATE"
        client._account_id = 3123530
        client._trade_ctx = MagicMock()
        client._positions_cond = __import__("threading").Condition()
        client._positions_cache_ts = 0.0
        client._positions_cached_at = None
        client._positions_cache_ttl = 2.0
        client._positions_stale = False
        client._positions_stale_reason = None
        client._positions_inflight = False
        client._positions_flight_seq = 0
        client._last_positions = []
        client._last_positions_ts = 0.0
        client._last_good_positions_at = None
        return client

    def test_submit_order_invalidates_positions_cache(self):
        client = self._make_client()
        calls = {"n": 0}

        def fake_exec():
            calls["n"] += 1
            pos = [{"code": "US.USAR", "qty": 9}] if calls["n"] > 1 else []
            client._last_positions = pos
            client._positions_cache_ts = __import__("time").monotonic()
            client._positions_stale = False
            return list(pos)

        client._execute_positions_query = fake_exec

        # First call populates cache
        self.assertEqual(client.query_positions(), [])
        self.assertEqual(calls["n"], 1)

        # Within TTL without submit_order -> cache hit
        self.assertEqual(client.query_positions(), [])
        self.assertEqual(calls["n"], 1)

        # Accepted submit_order must invalidate cache
        client._trade_ctx.place_order.return_value = (0, pd.DataFrame([{"order_id": "3356260"}]))
        client.is_connected = lambda: True
        client._connected = True
        client.get_trade_context = lambda: client._trade_ctx
        client._ensure_trade_unlocked = lambda: True
        client._normalize_symbol = lambda s: s
        client._resolve_order_type = lambda x: "NORMAL"
        client._resolve_tif = lambda x: "DAY"
        with patch("bridge.src.moomoo_client.RET_OK", 0):
            resp = client.submit_order({
                "client_order_id": "CID-1",
                "symbol": "US.USAR",
                "quantity": 9,
                "entry_price": 6.425,
                "order_side": "BUY",
                "time_in_force": "DAY",
            })
        self.assertEqual(resp["order_id"], "3356260")
        self.assertEqual(resp["status"], "SUBMITTED")

        # Next query_positions() must bypass stale cache and fetch fresh data
        self.assertEqual(client.query_positions(), [{"code": "US.USAR", "qty": 9}])
        self.assertEqual(calls["n"], 2)

        # Invalid / non-finite / bool prices must be REJECTED (never reach place_order)
        for bad_px in (float("nan"), float("inf"), True, 0.0, -1.0):
            bad_resp = client.submit_order({
                "client_order_id": "CID-BAD",
                "symbol": "US.USAR",
                "quantity": 1,
                "entry_price": bad_px,
                "order_side": "BUY",
                "time_in_force": "DAY",
            })
            self.assertEqual(bad_resp["status"], "REJECTED")
        # REJECTED submit_order must NOT invalidate the cache
        ts_before_reject = client._positions_cache_ts
        client._trade_ctx.place_order.return_value = (-1, "rejected")
        with patch("bridge.src.moomoo_client.RET_OK", 0):
            rej = client.submit_order({
                "client_order_id": "CID-REJ",
                "symbol": "US.USAR",
                "quantity": 1,
                "entry_price": 6.425,
                "order_side": "BUY",
                "time_in_force": "DAY",
            })
        self.assertEqual(rej["status"], "REJECTED")
        self.assertEqual(client._positions_cache_ts, ts_before_reject)

    def test_post_invalidation_multi_waiter_requeries_instead_of_returning_stale(self):
        import threading
        import time

        client = self._make_client()
        started_a = threading.Event()
        release_a = threading.Event()
        calls = {"n": 0}
        results = {}

        def fake_exec():
            calls["n"] += 1
            my_call = calls["n"]
            if my_call == 1:
                started_a.set()
                release_a.wait(timeout=5.0)
                pos = [{"code": "US.STALE", "qty": 1}]
            else:
                pos = [{"code": "US.FRESH", "qty": 9}]
            with client._positions_cond:
                client._last_positions = pos
                if getattr(client, "_positions_cache_epoch", 0) == getattr(client, "_positions_inflight_epoch", 0):
                    client._positions_cache_ts = time.monotonic()
                else:
                    client._positions_cache_ts = 0.0
                client._positions_stale = False
            return list(pos)

        client._execute_positions_query = fake_exec

        t_a = threading.Thread(target=lambda: results.setdefault("a", client.query_positions()))
        t_a.start()
        self.assertTrue(started_a.wait(timeout=2.0))

        # Order succeeds while A is in-flight -> bumps epoch from 0 -> 1
        client.invalidate_positions_cache()

        # Both B and C enter AFTER invalidation while A is still in-flight
        t_b = threading.Thread(target=lambda: results.setdefault("b", client.query_positions(force_refresh=False)))
        t_c = threading.Thread(target=lambda: results.setdefault("c", client.query_positions(force_refresh=False)))
        t_b.start()
        t_c.start()
        time.sleep(0.05)

        release_a.set()
        t_a.join(timeout=5.0)
        t_b.join(timeout=5.0)
        t_c.join(timeout=5.0)

        self.assertEqual(results["b"], [{"code": "US.FRESH", "qty": 9}])
        self.assertEqual(results["c"], [{"code": "US.FRESH", "qty": 9}])
        self.assertEqual(calls["n"], 2)

    def test_force_refresh_bypasses_ttl_cache_while_default_hits_cache(self):
        client = self._make_client()
        calls = {"n": 0}

        def fake_exec():
            calls["n"] += 1
            client._last_positions = [{"code": "US.MP", "qty": calls["n"]}]
            client._positions_cache_ts = __import__("time").monotonic()
            client._positions_stale = False
            return list(client._last_positions)

        client._execute_positions_query = fake_exec

        self.assertEqual(client.query_positions()[0]["qty"], 1)
        self.assertEqual(client.query_positions(force_refresh=False)[0]["qty"], 1)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(client.query_positions(force_refresh=True)[0]["qty"], 2)
        self.assertEqual(calls["n"], 2)

    def test_invalidate_during_inflight_query_clears_cache_ts(self):
        client = self._make_client()

        def fake_exec():
            # Simulate submit_order() finishing while query is in flight
            client.invalidate_positions_cache()
            client._last_positions = [{"code": "US.OLD", "qty": 1}]
            client._positions_cache_ts = __import__("time").monotonic()
            client._positions_stale = False
            return list(client._last_positions)

        client._execute_positions_query = fake_exec
        client.query_positions()
        # Because epoch changed during query, _positions_cache_ts must be cleared to 0.0
        self.assertEqual(client._positions_cache_ts, 0.0)

    def test_cycle_context_requests_fresh_positions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_client = MagicMock()
            mock_client.is_connected.return_value = True
            mock_client.get_connection_status.return_value = "CONNECTED"
            mock_client.query_positions.return_value = [
                {"code": "US.USAR", "qty": 9, "is_delisted": False, "is_tradable": True},
                {"code": "US.UUUU", "qty": 13, "is_delisted": False, "is_tradable": True},
                {"code": "US.BOW", "qty": 2, "is_delisted": True, "is_tradable": False},
            ]
            mock_client.get_positions_meta.return_value = {"stale": False, "is_stale": False}
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            pipeline.get_pending_candidates = lambda cycle_id: {"candidates": []}
            pipeline.get_deliberations = lambda cycle_id, limit=100: []

            with (
                patch("bridge.src.routes.agents.get_agent_pipeline", return_value=pipeline),
                patch("bridge.src.routes.trade.get_agent_pipeline", return_value=pipeline),
                patch("bridge.src.routes.trade.get_moomoo_client", return_value=mock_client),
                patch("bridge.src.routes.trade.get_accounts_list", return_value={"accounts": []}),
            ):
                ctx = get_agent_cycle_context(
                    cycle_id="CYC-TEST", agent="danial", num=60, trailing_bars=0, caller="test"
                )
            mock_client.query_positions.assert_called_once_with(force_refresh=True)
            self.assertEqual(ctx["tradable_positions_count"], 2)
            self.assertEqual(ctx["excluded_non_tradable_symbols"], ["US.BOW"])


class TestUrgentExitMarketableLimitBuffer(unittest.TestCase):
    def _setup_exit_client(self, symbol: str, qty: int, quote_price: float) -> MagicMock:
        client = MagicMock()
        client.is_connected.return_value = True
        client.get_connection_status.return_value = "CONNECTED"
        client.trd_env = "SIMULATE"
        client.query_positions.return_value = [{
            "code": symbol,
            "qty": qty,
            "can_sell_qty": abs(qty),
            "cost_price": quote_price,
            "nominal_price": quote_price,
            "is_delisted": False,
            "is_tradable": True,
        }]
        client.get_stock_quote.return_value = {
            "code": symbol,
            "cur_price": quote_price,
            "price": quote_price,
            "is_delisted": False,
            "is_tradable": True,
        }
        client.submit_order.return_value = {
            "order_id": "9001001",
            "status": "SUBMITTED",
            "error": None,
        }
        return client

    def test_l2_early_exit_sell_uses_market_order_and_unbuffered_price(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.UUUU", qty=13, quote_price=6.9702)
            pipeline = _make_pipeline(tmpdir, mock_client=client)

            res = pipeline.execute_position_exit(
                symbol="US.UUUU",
                quantity=13,
                reason="DAY mode mandatory 15:45 NY time exit imminent (15:42 NY)",
            )
            self.assertTrue(res["success"])
            submitted = client.submit_order.call_args[0][0]
            self.assertEqual(submitted["order_type"], "MARKET")
            self.assertAlmostEqual(submitted["entry_price"], 6.9702, places=4)
            self.assertAlmostEqual(res["exit_price"], 6.9702, places=4)

            with pipeline._get_connection() as conn:
                row = conn.execute(
                    "SELECT entry_price, market_price, message FROM paper_orders WHERE order_id = ?",
                    ("9001001",),
                ).fetchone()
            self.assertAlmostEqual(row["entry_price"], 6.9702, places=4)
            self.assertAlmostEqual(row["market_price"], 6.9702, places=4)

    def test_l2_early_exit_buy_cover_uses_market_order(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.TEST", qty=-5, quote_price=20.00)
            pipeline = _make_pipeline(tmpdir, mock_client=client)

            res = pipeline.execute_position_exit(
                symbol="US.TEST",
                quantity=5,
                reason="AGENT_EARLY_EXIT",
            )
            self.assertTrue(res["success"])
            submitted = client.submit_order.call_args[0][0]
            self.assertEqual(submitted["order_type"], "MARKET")
            self.assertEqual(submitted["entry_price"], 20.00)
            self.assertEqual(res["exit_price"], 20.00)

    def test_exit_sentinel_day_time_exit_remains_market(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.UUUU", qty=13, quote_price=6.945)
            pipeline = _make_pipeline(tmpdir, mock_client=client)

            res = pipeline.execute_position_exit(
                symbol="US.UUUU",
                quantity=13,
                reason="EXIT_SENTINEL_DAY_TIME_EXIT",
            )
            self.assertTrue(res["success"])
            submitted = client.submit_order.call_args[0][0]
            self.assertEqual(submitted["order_type"], "MARKET")
            self.assertEqual(submitted["entry_price"], 6.945)

    def test_explicit_exit_price_stays_limit_order(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.UUUU", qty=13, quote_price=6.9702)
            pipeline = _make_pipeline(tmpdir, mock_client=client)

            for raw_px in (7.10, "7.10", __import__("decimal").Decimal("7.10")):
                res = pipeline.execute_position_exit(
                    symbol="US.UUUU",
                    quantity=13,
                    reason="AGENT_EARLY_EXIT",
                    exit_price=raw_px,
                )
                self.assertTrue(res["success"])
                submitted = client.submit_order.call_args[0][0]
                self.assertNotEqual(submitted.get("order_type"), "MARKET")
                self.assertEqual(submitted["entry_price"], 7.10)

            # Invalid explicit exit_price (0.0, NaN, inf, bool, bad str) MUST fail closed (never escalate to MARKET)
            calls_before = client.submit_order.call_count
            for bad_px in (0.0, -5.0, float("nan"), float("inf"), False, "7.1O"):
                res_bad = pipeline.execute_position_exit(
                    symbol="US.UUUU",
                    quantity=13,
                    reason="AGENT_EARLY_EXIT",
                    exit_price=bad_px,
                )
                self.assertFalse(res_bad["success"])
                self.assertEqual(res_bad["status"], "REJECTED")
            self.assertEqual(client.submit_order.call_count, calls_before)

    def test_tiny_price_sell_clamps_valid_sl(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.PENNY", qty=10, quote_price=0.02)
            pipeline = _make_pipeline(tmpdir, mock_client=client)

            res = pipeline.execute_position_exit(
                symbol="US.PENNY",
                quantity=10,
                reason="AGENT_EARLY_EXIT",
            )
            self.assertTrue(res["success"])
            submitted = client.submit_order.call_args[0][0]
            self.assertEqual(submitted["order_type"], "MARKET")
            self.assertEqual(submitted["entry_price"], 0.02)
            self.assertGreaterEqual(submitted["stop_loss_price"], 0.01)

    def test_matching_open_limit_exit_is_skipped_for_limit_only(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.UUUU", qty=13, quote_price=6.9702)
            pipeline = _make_pipeline(tmpdir, mock_client=client)

            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, time_in_force, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    "EXIT-EXIST", "8888", "EXIT-20261223", "US.UUUU", "SELL",
                    13, 6.97, 0.0, 0.0, "SUBMITTED", "CONNECTED", "existing", "DAY", "DAY",
                    "AGENT_EARLY_EXIT", "2026-12-23T20:42:58+00:00",
                ))
                conn.commit()

            # Explicit limit exit matches existing 6.97 order -> skipped
            res_lim = pipeline.execute_position_exit(
                symbol="US.UUUU",
                quantity=13,
                reason="AGENT_EARLY_EXIT",
                exit_price=6.97,
            )
            self.assertTrue(res_lim["success"])
            self.assertTrue(res_lim.get("skipped"))
            client.submit_order.assert_not_called()

            # Urgent MARKET exit must NOT be blocked by a passive limit order
            res_mkt = pipeline.execute_position_exit(
                symbol="US.UUUU",
                quantity=13,
                reason="EXIT_SENTINEL_DAY_TIME_EXIT",
            )
            self.assertTrue(res_mkt["success"])
            self.assertFalse(res_mkt.get("skipped", False))
            self.assertEqual(client.submit_order.call_args[0][0]["order_type"], "MARKET")

            # A second back-to-back MARKET exit while first MARKET order is still SUBMITTED must be skipped
            res_mkt_dup = pipeline.execute_position_exit(
                symbol="US.UUUU",
                quantity=13,
                reason="AGENT_EARLY_EXIT",
            )
            self.assertTrue(res_mkt_dup["success"])
            self.assertTrue(res_mkt_dup.get("skipped"))
            self.assertEqual(client.submit_order.call_count, 1)

    def test_failed_cancel_aborts_replacement_market_exit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.UUUU", qty=13, quote_price=6.9702)
            pipeline = _make_pipeline(tmpdir, mock_client=client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, time_in_force, trading_mode, source, order_type, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    "EXIT-PART", "7777", "EXIT-20261223", "US.UUUU", "SELL",
                    5, 6.97, 0.0, 0.0, "SUBMITTED", "CONNECTED", "partial", "DAY", "DAY",
                    "AGENT_EARLY_EXIT", "MARKET", "2026-12-23T20:42:58+00:00",
                ))
                conn.commit()
            pipeline.cancel_paper_order = MagicMock(return_value={"success": False, "error": "broker timeout"})
            res = pipeline.execute_position_exit(symbol="US.UUUU", quantity=13, reason="AGENT_EARLY_EXIT")
            self.assertFalse(res["success"])
            self.assertEqual(res["status"], "REJECTED")
            client.submit_order.assert_not_called()

    def test_sub_dollar_dedup_uses_4_decimal_precision(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            client = self._setup_exit_client("US.SUB", qty=100, quote_price=0.5010)
            pipeline = _make_pipeline(tmpdir, mock_client=client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, time_in_force, trading_mode, source, order_type, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    "EXIT-SUB", "7778", "EXIT-20261223", "US.SUB", "SELL",
                    100, 0.5010, 0.0, 0.0, "SUBMITTED", "CONNECTED", "sub limit", "DAY", "DAY",
                    "AGENT_EARLY_EXIT", "NORMAL", "2026-12-23T20:42:58+00:00",
                ))
                conn.commit()
            # 0.5049 != 0.5010 at 4 decimals -> must NOT falsely match
            self.assertIsNone(pipeline._find_matching_open_exit_order("US.SUB", "SELL", 100, 0.5049))
            self.assertIsNotNone(pipeline._find_matching_open_exit_order("US.SUB", "SELL", 100, 0.5010))


class TestExactFifoCostBasisRounding(unittest.TestCase):
    def _insert_order(self, pipeline: AgentPipeline, **kw):
        defaults = dict(
            cycle_id="CYC-1",
            stop_loss_price=0.0,
            take_profit_price=0.0,
            status="FILLED",
            opend_status="CONNECTED",
            message="test",
            time_in_force="DAY",
            trading_mode="DAY",
            source="AGENT_PIPELINE",
            dealt_qty=kw["quantity"],
            dealt_avg_price=kw["entry_price"],
            market_price=kw["entry_price"],
        )
        defaults.update(kw)
        with pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, dealt_qty, entry_price, dealt_avg_price, market_price,
                    stop_loss_price, take_profit_price, status, opend_status, message,
                    time_in_force, trading_mode, source, created_at
                ) VALUES (
                    :client_order_id, :order_id, :cycle_id, :symbol, :order_side,
                    :quantity, :dealt_qty, :entry_price, :dealt_avg_price, :market_price,
                    :stop_loss_price, :take_profit_price, :status, :opend_status, :message,
                    :time_in_force, :trading_mode, :source, :created_at
                )
            """, defaults)
            conn.commit()

    def test_2026_12_23_long_trades_total_cost_basis_matches_fifo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir)
            self._insert_order(pipeline, client_order_id="B1", order_id="3356260", symbol="US.USAR", order_side="BUY", quantity=9, entry_price=6.425, created_at="2026-12-23T14:47:56+00:00")
            self._insert_order(pipeline, client_order_id="B2", order_id="3356261", symbol="US.UUUU", order_side="BUY", quantity=13, entry_price=6.725, created_at="2026-12-23T14:48:29+00:00")
            self._insert_order(pipeline, client_order_id="B3", order_id="3356281", symbol="US.MP", order_side="BUY", quantity=2, entry_price=43.62, created_at="2026-12-23T14:58:57+00:00")
            self._insert_order(pipeline, client_order_id="S1", order_id="3356788", symbol="US.MP", order_side="SELL", quantity=2, entry_price=43.91, created_at="2026-12-23T20:42:57+00:00")
            self._insert_order(pipeline, client_order_id="S2", order_id="3356789", symbol="US.USAR", order_side="SELL", quantity=9, entry_price=6.665, created_at="2026-12-23T20:42:58+00:00")
            self._insert_order(pipeline, client_order_id="S3", order_id="3356806", symbol="US.UUUU", order_side="SELL", quantity=13, entry_price=6.945, created_at="2026-12-23T20:50:25+00:00")

            with patch.object(MoomooFeeModel, "calculate_order_fee", wraps=MoomooFeeModel.calculate_order_fee) as fee_spy:
                data = pipeline.get_closed_trades(limit=50)

            # Exact unrounded FIFO cost: 9*6.425=57.825 -> 57.82 (vs old 9*6.42=57.78),
            # 13*6.725=87.425 -> 87.42 (vs old 13*6.72=87.36), 2*43.62=87.24.
            # Sum of per-trade rounded costs is 232.48 (vs old 232.38, exact raw sum 232.49).
            self.assertEqual(data["summary"]["total_cost_basis"], 232.48)
            by_sym = {t["symbol"]: t for t in data["trades"]}
            self.assertEqual(by_sym["US.USAR"]["total_cost"], 57.82)
            self.assertEqual(by_sym["US.UUUU"]["total_cost"], 87.42)
            self.assertEqual(by_sym["US.MP"]["total_cost"], 87.24)
            # Fee model must receive unrounded BUY entry prices (6.425, 6.725, 43.62)
            buy_entries = sorted(
                round(c.kwargs["price"], 4)
                for c in fee_spy.call_args_list
                if c.kwargs.get("side") == "BUY"
            )
            self.assertEqual(buy_entries, [6.425, 6.725, 43.62])

            # Retrospective aggregator must report the same 232.48 total_cost_basis
            from bridge.src.retrospective import build_session_retrospective
            retro = build_session_retrospective(
                trade_date="2026-12-23",
                orders=[],
                closed_trades=data["trades"],
                cycles=[],
                default_max_buying_power=1000.0,
            )
            self.assertEqual(retro["summary"]["total_cost_basis"], 232.48)

    def test_short_cover_xx5_rounding_matches_matched_cost_sum(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir)
            self._insert_order(pipeline, client_order_id="SH1", order_id="5001", symbol="US.XYZ", order_side="SELL", quantity=9, entry_price=6.425, created_at="2026-12-23T14:50:00+00:00")
            self._insert_order(pipeline, client_order_id="CV1", order_id="5002", symbol="US.XYZ", order_side="BUY", quantity=9, entry_price=6.20, created_at="2026-12-23T16:50:00+00:00")

            with patch.object(MoomooFeeModel, "calculate_order_fee", wraps=MoomooFeeModel.calculate_order_fee) as fee_spy:
                data = pipeline.get_closed_trades(limit=50)

            self.assertEqual(data["trades"][0]["total_cost"], 57.82)
            sell_entries = [
                round(c.kwargs["price"], 4)
                for c in fee_spy.call_args_list
                if c.kwargs.get("side") == "SELL"
            ]
            self.assertEqual(sell_entries, [6.425])

    def test_sub_half_cent_cost_guard(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir)
            self._insert_order(pipeline, client_order_id="SB1", order_id="6001", symbol="US.MICRO", order_side="BUY", quantity=100, entry_price=0.004, created_at="2026-12-23T14:50:00+00:00")
            self._insert_order(pipeline, client_order_id="SS1", order_id="6002", symbol="US.MICRO", order_side="SELL", quantity=100, entry_price=0.01, created_at="2026-12-23T16:50:00+00:00")

            with patch.object(MoomooFeeModel, "calculate_order_fee", wraps=MoomooFeeModel.calculate_order_fee) as fee_spy:
                data = pipeline.get_closed_trades(limit=50)

            self.assertEqual(data["trades"][0]["total_cost"], 0.40)
            buy_entries = [
                round(c.kwargs["price"], 4)
                for c in fee_spy.call_args_list
                if c.kwargs.get("side") == "BUY"
            ]
            self.assertEqual(buy_entries, [0.004])


if __name__ == "__main__":
    unittest.main()
