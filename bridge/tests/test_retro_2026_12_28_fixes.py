"""Regression and BVA tests for 2026-12-28 retrospective audit fixes (AC1-AC4)."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.retrospective import build_session_retrospective

NY_TZ = ZoneInfo("America/New_York")


def _make_mock_client(positions=None, cancel_res=None, submit_res=None):
    client = MagicMock()
    client.is_connected.return_value = True
    client.get_connection_status.return_value = "CONNECTED"
    client._positions_stale = False
    client.query_positions.return_value = positions if positions is not None else []
    client.get_account_info.return_value = {
        "total_assets": 100000.0,
        "cash": 100000.0,
        "buying_power": 100000.0,
    }
    client.get_open_orders.return_value = []
    client.cancel_order.return_value = cancel_res or {"success": True, "message": "cancelled"}
    client.submit_order.return_value = submit_res or {"order_id": "3359291", "status": "FILLED"}
    return client


def _make_pipeline(tmpdir: str, mock_client=None) -> AgentPipeline:
    db_path = Path(tmpdir) / "agent_activity.sqlite"
    client = mock_client or _make_mock_client()
    return AgentPipeline(db_path=db_path, moomoo_client=client)


class TestRetro20261228Fixes(unittest.TestCase):
    # --- AC1: TP1 breakeven SL update scoped strictly to active entry order id ---

    def test_ac1_tp1_breakeven_sl_only_updates_active_entry_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.USAR", "qty": 40, "can_sell_qty": 40, "cost_price": 5.869, "nominal_price": 6.95}],
                submit_res={"order_id": "3359291", "status": "FILLED"},
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, dealt_avg_price,
                        stop_loss_price, take_profit_price, status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?, ?)
                """, (
                    "ORD-DEC23", "3356260", "CYC-DEC23", "US.USAR", "BUY",
                    9, 9, 6.425, 6.425, 5.37, 8.03, "FILLED", "DAY", "AGENT_PIPELINE",
                    "2026-12-23T14:47:56+00:00",
                ))
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, dealt_avg_price,
                        stop_loss_price, take_profit_price, status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?, ?)
                """, (
                    "ORD-DEC28", "3358868", "CYC-DEC28", "US.USAR", "BUY",
                    40, 40, 6.41, 6.402, 6.16, 6.91, "FILLED", "DAY", "AGENT_PIPELINE",
                    "2026-12-28T14:48:33+00:00",
                ))
                conn.commit()

            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
                 patch.object(pipeline, "get_trading_enabled_status", return_value=True), \
                 patch.object(pipeline, "_is_day_eod_flatten_window", return_value=False), \
                 patch.object(pipeline, "_evaluate_tp1_fee_eligibility", return_value={"eligible": True, "tp_qty": 20}):
                exits = pipeline.evaluate_exit_sentinel(
                    mock_market_prices={"US.USAR": 6.95},
                    atrs={"US.USAR": 0.15},
                    now_ny=datetime(2026, 12, 28, 12, 20, 0, tzinfo=NY_TZ),
                )

            self.assertEqual(len(exits), 1)
            self.assertTrue(exits[0]["success"])
            with pipeline._get_connection() as conn:
                dec23 = conn.execute("SELECT stop_loss_price FROM paper_orders WHERE order_id='3356260'").fetchone()
                dec28 = conn.execute("SELECT stop_loss_price FROM paper_orders WHERE order_id='3358868'").fetchone()
            self.assertAlmostEqual(dec23["stop_loss_price"], 5.37, places=2)
            self.assertGreater(dec28["stop_loss_price"], 6.16)

    def test_ac1_bva_tp1_failure_and_skipped_do_not_update_sl(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.USAR", "qty": 40, "can_sell_qty": 40, "cost_price": 6.402, "nominal_price": 6.95}],
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, dealt_avg_price,
                        stop_loss_price, take_profit_price, status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?, ?)
                """, (
                    "ORD-DEC28", "3358868", "CYC-DEC28", "US.USAR", "BUY",
                    40, 40, 6.41, 6.402, 6.16, 6.91, "FILLED", "DAY", "AGENT_PIPELINE",
                    "2026-12-28T14:48:33+00:00",
                ))
                conn.commit()

            for exit_ret in (
                {"success": False, "status": "REJECTED"},
                {"success": True, "skipped": True, "retry_next_cycle": True, "status": "RETRY_DEFERRED"},
            ):
                with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
                     patch.object(pipeline, "get_trading_enabled_status", return_value=True), \
                     patch.object(pipeline, "_is_day_eod_flatten_window", return_value=False), \
                     patch.object(pipeline, "_evaluate_tp1_fee_eligibility", return_value={"eligible": True, "tp_qty": 20}), \
                     patch.object(pipeline, "execute_position_exit", return_value=exit_ret):
                    pipeline.evaluate_exit_sentinel(
                        mock_market_prices={"US.USAR": 6.95},
                        atrs={"US.USAR": 0.15},
                        now_ny=datetime(2026, 12, 28, 12, 20, 0, tzinfo=NY_TZ),
                    )
                with pipeline._get_connection() as conn:
                    row = conn.execute("SELECT stop_loss_price FROM paper_orders WHERE order_id='3358868'").fetchone()
                self.assertAlmostEqual(row["stop_loss_price"], 6.16, places=2)

    # --- AC2: Retrospective fee deduplication & exact lot allocation ---

    def test_ac2_partial_exits_do_not_double_count_buy_fee(self):
        orders = [
            {"order_id": "B1", "client_order_id": "CB1", "symbol": "US.NLST",
             "order_side": "BUY", "quantity": 57, "dealt_qty": 57,
             "entry_price": 5.77, "dealt_avg_price": 5.77, "estimated_fee": 1.26,
             "status": "FILLED", "created_at": "2026-12-28T16:11:34+00:00"},
            {"order_id": "S1", "client_order_id": "CS1", "symbol": "US.NLST",
             "order_side": "SELL", "quantity": 28, "dealt_qty": 28,
             "entry_price": 6.145, "dealt_avg_price": 6.145, "estimated_fee": 1.14,
             "status": "FILLED", "created_at": "2026-12-28T16:52:21+00:00"},
            {"order_id": "S2", "client_order_id": "CS2", "symbol": "US.NLST",
             "order_side": "SELL", "quantity": 29, "dealt_qty": 29,
             "entry_price": 6.175, "dealt_avg_price": 6.175, "estimated_fee": 1.15,
             "status": "FILLED", "created_at": "2026-12-28T16:53:03+00:00"},
        ]
        closed_trades = [
            {"symbol": "US.NLST", "entry_order_id": "B1", "exit_order_id": "S1",
             "entry_lot_allocations": [{"order_id": "B1", "qty": 28}],
             "entry_date": "2026-12-28T16:11:34+00:00", "exit_date": "2026-12-28T16:52:21+00:00",
             "quantity": 28, "total_cost": 161.56, "total_proceeds": 172.06, "realized_pnl_usd": 10.50, "fees_usd": 2.27},
            {"symbol": "US.NLST", "entry_order_id": "B1", "exit_order_id": "S2",
             "entry_lot_allocations": [{"order_id": "B1", "qty": 29}],
             "entry_date": "2026-12-28T16:11:34+00:00", "exit_date": "2026-12-28T16:53:03+00:00",
             "quantity": 29, "total_cost": 167.33, "total_proceeds": 179.08, "realized_pnl_usd": 11.75, "fees_usd": 2.27},
        ]
        rec = build_session_retrospective("2026-12-28", orders=orders, closed_trades=closed_trades, cycles=[])
        self.assertAlmostEqual(rec["est_fees"], 3.55, places=2)
        self.assertAlmostEqual(rec["net_pnl"], round(22.25 - 3.55, 2), places=2)
        summary = json.loads(rec["summary_json"])
        self.assertAlmostEqual(summary["per_ticker"][0]["est_fees"], 3.55, places=2)

    def test_ac2_cross_session_multilot_partial_uses_entry_lot_allocations(self):
        orders = [
            {"order_id": "ML_B1", "symbol": "US.AMD", "order_side": "BUY", "quantity": 10, "dealt_qty": 10,
             "entry_price": 100.0, "dealt_avg_price": 100.0, "estimated_fee": 1.00, "status": "FILLED",
             "created_at": "2026-12-24T15:00:00+00:00"},
            {"order_id": "ML_B2", "symbol": "US.AMD", "order_side": "BUY", "quantity": 10, "dealt_qty": 10,
             "entry_price": 101.0, "dealt_avg_price": 101.0, "estimated_fee": 1.00, "status": "FILLED",
             "created_at": "2026-12-24T15:10:00+00:00"},
            {"order_id": "ML_S1", "symbol": "US.AMD", "order_side": "SELL", "quantity": 15, "dealt_qty": 15,
             "entry_price": 105.0, "dealt_avg_price": 105.0, "estimated_fee": 1.10, "status": "FILLED",
             "created_at": "2026-12-28T16:00:00+00:00"},
            {"order_id": "ML_S2", "symbol": "US.AMD", "order_side": "SELL", "quantity": 5, "dealt_qty": 5,
             "entry_price": 106.0, "dealt_avg_price": 106.0, "estimated_fee": 1.05, "status": "FILLED",
             "created_at": "2026-12-29T16:00:00+00:00"},
        ]
        closed_trades = [
            {"symbol": "US.AMD", "entry_order_id": "ML_B1, ML_B2", "exit_order_id": "ML_S1",
             "entry_lot_allocations": [{"order_id": "ML_B1", "qty": 10}, {"order_id": "ML_B2", "qty": 5}],
             "entry_date": "2026-12-24T15:00:00+00:00", "exit_date": "2026-12-28T16:00:00+00:00",
             "quantity": 15, "total_cost": 1505.0, "total_proceeds": 1575.0, "realized_pnl_usd": 70.0, "fees_usd": 3.10},
            {"symbol": "US.AMD", "entry_order_id": "ML_B2", "exit_order_id": "ML_S2",
             "entry_lot_allocations": [{"order_id": "ML_B2", "qty": 5}],
             "entry_date": "2026-12-24T15:10:00+00:00", "exit_date": "2026-12-29T16:00:00+00:00",
             "quantity": 5, "total_cost": 505.0, "total_proceeds": 530.0, "realized_pnl_usd": 25.0, "fees_usd": 2.05},
        ]
        day1 = build_session_retrospective("2026-12-28", orders=orders, closed_trades=closed_trades, cycles=[])
        day2 = build_session_retrospective("2026-12-29", orders=orders, closed_trades=closed_trades, cycles=[])
        # Day 1: B1(10/10=1.00) + B2(5/10=0.50) + S1(1.10) = 2.60
        # Day 2: B2(5/10=0.50) + S2(1.05) = 1.55
        # Combined: 4.15 EXACT
        self.assertAlmostEqual(day1["est_fees"], 2.60, places=2)
        self.assertAlmostEqual(day2["est_fees"], 1.55, places=2)
        self.assertAlmostEqual(day1["est_fees"] + day2["est_fees"], 4.15, places=2)

    def test_ac2_bva_duplicate_entry_tokens_and_shared_exit_fallback(self):
        orders = [
            {"order_id": "D1", "symbol": "US.DUP", "order_side": "BUY", "quantity": 10, "dealt_qty": 10,
             "entry_price": 50.0, "dealt_avg_price": 50.0, "estimated_fee": 2.00, "status": "FILLED",
             "created_at": "2026-12-28T15:00:00+00:00"},
            {"order_id": "DS1", "symbol": "US.DUP", "order_side": "SELL", "quantity": 5, "dealt_qty": 5,
             "entry_price": 55.0, "dealt_avg_price": 55.0, "estimated_fee": 1.00, "status": "FILLED",
             "created_at": "2026-12-28T16:00:00+00:00"},
        ]
        # Duplicate token "D1, D1" must still prorate 5/10 * 2.00 = 1.00 (+ exit 1.00 = 2.00)
        dup_trades = [
            {"symbol": "US.DUP", "entry_order_id": "D1, D1", "exit_order_id": "DS1",
             "entry_date": "2026-12-28T15:00:00+00:00", "exit_date": "2026-12-28T16:00:00+00:00",
             "quantity": 5, "total_cost": 250.0, "total_proceeds": 275.0, "realized_pnl_usd": 25.0, "fees_usd": 3.00},
        ]
        dup_rec = build_session_retrospective("2026-12-28", orders=orders, closed_trades=dup_trades, cycles=[])
        self.assertAlmostEqual(dup_rec["est_fees"], 2.00, places=2)

        # Sibling trade sharing DS1 with missing legacy entry must NOT double-count DS1 ($1.00)
        sib_trades = [
            {"symbol": "US.DUP", "entry_order_id": "D1", "exit_order_id": "DS1",
             "entry_date": "2026-12-28T15:00:00+00:00", "exit_date": "2026-12-28T16:00:00+00:00",
             "quantity": 10, "total_cost": 500.0, "total_proceeds": 550.0, "realized_pnl_usd": 50.0, "fees_usd": 3.00},
            {"symbol": "US.DUP", "entry_order_id": "MISSING_LEGACY", "exit_order_id": "DS1",
             "entry_date": "2026-12-20T15:00:00+00:00", "exit_date": "2026-12-28T16:00:00+00:00",
             "quantity": 5, "total_cost": 240.0, "total_proceeds": 275.0, "realized_pnl_usd": 35.0, "fees_usd": 2.00},
        ]
        sib_rec = build_session_retrospective("2026-12-28", orders=orders, closed_trades=sib_trades, cycles=[])
        # Trade 1: 2.00 + 1.00 = 3.00; Trade 2: max(0, 2.00 - 1.00) = 1.00; Total = 4.00
        self.assertAlmostEqual(sib_rec["est_fees"], 4.00, places=2)

        # Clean partial trade (5/10 of D1 = $1.00) + fallback sibling referencing D1, D2
        # with fees_usd carrying full D1 ($2.00) + exit ($1.00) = $3.00: overlap is $1.00
        mix_orders = orders + [
            {"order_id": "D2", "symbol": "US.DUP", "order_side": "BUY", "quantity": 5, "dealt_qty": 5,
             "entry_price": 51.0, "dealt_avg_price": 51.0, "estimated_fee": 1.00, "status": "FILLED",
             "created_at": "2026-12-28T15:10:00+00:00"},
        ]
        mix_trades = [
            {"symbol": "US.DUP", "entry_order_id": "D1", "exit_order_id": "DS1",
             "entry_lot_allocations": [{"order_id": "D1", "qty": 5}],
             "entry_date": "2026-12-28T15:00:00+00:00", "exit_date": "2026-12-28T16:00:00+00:00",
             "quantity": 5, "total_cost": 250.0, "total_proceeds": 275.0, "realized_pnl_usd": 25.0, "fees_usd": 2.00},
            {"symbol": "US.DUP", "entry_order_id": "D1, D2", "exit_order_id": "MISSING_S2",
             "entry_date": "2026-12-28T15:00:00+00:00", "exit_date": "2026-12-28T16:30:00+00:00",
             "quantity": 10, "total_cost": 505.0, "total_proceeds": 550.0, "realized_pnl_usd": 45.0, "fees_usd": 4.00},
        ]
        mix_rec = build_session_retrospective("2026-12-28", orders=mix_orders, closed_trades=mix_trades, cycles=[])
        # Trade 1: 1.00 + 1.00 = 2.00; Trade 2: max(0, 4.00 - 1.00 overlap) = 3.00; Total = 5.00
        self.assertAlmostEqual(mix_rec["est_fees"], 5.00, places=2)

    def test_ac2_bva_multi_lot_comma_separated_and_empty_session(self):
        orders = [
            {"order_id": "B1", "symbol": "US.AAPL", "order_side": "BUY", "quantity": 5, "dealt_qty": 5,
             "entry_price": 100.0, "dealt_avg_price": 100.0, "estimated_fee": 1.05, "status": "FILLED",
             "created_at": "2026-12-28T15:00:00+00:00"},
            {"order_id": "B2", "symbol": "US.AAPL", "order_side": "BUY", "quantity": 5, "dealt_qty": 5,
             "entry_price": 102.0, "dealt_avg_price": 102.0, "estimated_fee": 1.05, "status": "FILLED",
             "created_at": "2026-12-28T15:30:00+00:00"},
            {"order_id": "S1", "symbol": "US.AAPL", "order_side": "SELL", "quantity": 10, "dealt_qty": 10,
             "entry_price": 105.0, "dealt_avg_price": 105.0, "estimated_fee": 1.12, "status": "FILLED",
             "created_at": "2026-12-28T17:00:00+00:00"},
            {"order_id": "OPEN1", "symbol": "US.MSFT", "order_side": "BUY", "quantity": 2, "dealt_qty": 2,
             "entry_price": 400.0, "dealt_avg_price": 400.0, "estimated_fee": 1.02, "status": "FILLED",
             "created_at": "2026-12-28T18:00:00+00:00"},
        ]
        closed_trades = [
            {"symbol": "US.AAPL", "entry_order_id": "B1, B2", "exit_order_id": "S1",
             "entry_date": "2026-12-28T15:00:00+00:00", "exit_date": "2026-12-28T17:00:00+00:00",
             "quantity": 10, "total_cost": 1010.0, "total_proceeds": 1050.0, "realized_pnl_usd": 40.0, "fees_usd": 9.99}
        ]
        rec = build_session_retrospective("2026-12-28", orders=orders, closed_trades=closed_trades, cycles=[])
        self.assertAlmostEqual(rec["est_fees"], 3.22, places=2)
        self.assertAlmostEqual(rec["net_pnl"], 36.78, places=2)

        empty_rec = build_session_retrospective("2026-12-28", orders=[], closed_trades=[], cycles=[])
        self.assertEqual(empty_rec["est_fees"], 0.0)
        self.assertEqual(empty_rec["fee_drag_pct"], 0.0)

    # --- AC3: FILLED_ALL cancel race fails closed (RETRY_DEFERRED, zero oversell risk) ---

    def test_ac3_filled_all_marks_filled_invalidates_cache_and_defers_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.NLST", "qty": 100, "can_sell_qty": 100, "cost_price": 5.77, "nominal_price": 6.17}],
                cancel_res={
                    "success": False,
                    "error": "OpenD modify_order failed (-1): US.NLST Limit order 3359254, current status is FILLED_ALL, operation Cancel is not supported.",
                },
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?, ?, ?)
                """, (
                    "EXIT-TP1", "3359254", "EXIT-20261228", "US.NLST", "SELL",
                    50, 20, 6.145, 0.0, 0.0, "SUBMITTED", "Position Exit [EXIT_SENTINEL_TP1]",
                    "DAY", "EXIT_SENTINEL_TP1", "2026-12-28T16:52:21+00:00",
                ))
                conn.commit()

            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client):
                res = pipeline.execute_position_exit(
                    symbol="US.NLST",
                    quantity=100,
                    reason="L2_EARLY_EXIT",
                    exit_price=6.17,
                )

            self.assertTrue(res["success"])
            self.assertTrue(res.get("skipped"))
            self.assertTrue(res.get("retry_next_cycle"))
            self.assertEqual(res["status"], "RETRY_DEFERRED")
            mock_client.invalidate_positions_cache.assert_called_once()
            mock_client.submit_order.assert_not_called()

            with pipeline._get_connection() as conn:
                tp1_row = conn.execute("SELECT status, dealt_qty, message FROM paper_orders WHERE order_id='3359254'").fetchone()
            self.assertEqual(tp1_row["status"], "FILLED")
            self.assertEqual(tp1_row["dealt_qty"], 50)
            self.assertNotIn("Auto-cancelled", tp1_row["message"])

    def test_ac3_bva_non_filled_cancel_error_blocks_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.NLST", "qty": 50, "can_sell_qty": 50, "cost_price": 5.77, "nominal_price": 6.17}],
                cancel_res={"success": False, "error": "OpenD cancel timeout"},
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, message, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?, ?, ?)
                """, (
                    "EXIT-TP1", "9002", "EXIT-20261228", "US.NLST", "SELL",
                    50, 0, 6.145, 0.0, 0.0, "SUBMITTED", "TP1 Exit",
                    "DAY", "EXIT_SENTINEL_TP1", "2026-12-28T16:52:21+00:00",
                ))
                conn.commit()

            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client):
                res = pipeline.execute_position_exit(
                    symbol="US.NLST", quantity=50, reason="L2_EARLY_EXIT", exit_price=6.17
                )

            self.assertFalse(res["success"])
            self.assertEqual(res["status"], "REJECTED")
            mock_client.submit_order.assert_not_called()
            with pipeline._get_connection() as conn:
                row = conn.execute("SELECT status FROM paper_orders WHERE order_id='9002'").fetchone()
            self.assertEqual(row["status"], "SUBMITTED")

    # --- AC4: Watermark entry_price resolution ---

    def test_ac4_resolve_watermark_entry_price_variants(self):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE t (dealt_avg_price REAL, entry_price REAL)")
        con.execute("INSERT INTO t VALUES (6.402, 6.410)")
        row_both = con.execute("SELECT * FROM t").fetchone()
        self.assertAlmostEqual(AgentPipeline._resolve_watermark_entry_price(row_both, 5.869), 6.402)
        self.assertAlmostEqual(
            AgentPipeline._resolve_watermark_entry_price({"dealt_avg_price": 0, "entry_price": 6.410}, 5.869),
            6.410,
        )
        self.assertAlmostEqual(
            AgentPipeline._resolve_watermark_entry_price({"dealt_avg_price": None, "entry_price": None}, 5.869),
            5.869,
        )
        self.assertAlmostEqual(AgentPipeline._resolve_watermark_entry_price(None, 5.869), 5.869)
        con.close()


if __name__ == "__main__":
    unittest.main()
