"""Regression and BVA tests for 2026-12-28 retrospective audit fixes (AC1-AC5)."""

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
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


class TestRetro20261228ProfitImprovements(unittest.TestCase):
    """BVA, branch, dynamic-override, and 5-counter E2E replay tests for AC1-AC5."""

    def _call_buy_guardrail(
        self,
        pipeline,
        *,
        symbol="US.TEST",
        entry_price=10.0,
        sl=9.70,
        tp=10.60,
        qty=30,
        rsi_14=60.0,
        vr20=1.20,
        resistance_level=10.50,
        atr_14=0.15,
        atr_14_pct=None,
        mode="DAY",
        now_ny=None,
    ):
        ts_ny = now_ny or datetime(2026, 12, 28, 10, 30, 0, tzinfo=NY_TZ)
        tariq = {
            "passed": True,
            "s_tech": 80.0,
            "indicators": {"rsi_14": rsi_14, "volume_ratio_20": vr20},
        }
        if resistance_level is not None:
            tariq["resistance_level"] = resistance_level
        if atr_14 is not None:
            tariq["atr_14"] = atr_14

        candidate = {
            "symbol": symbol,
            "trading_mode": mode,
            "account_equity": 1000.0,
            "price": entry_price,
            "market_price": entry_price,
            "adv_20": 5_000_000,
            "adv20": 5_000_000,
            "avg_volume_20": 5_000_000,
            "created_at": ts_ny.isoformat(),
        }
        if atr_14_pct is not None:
            candidate["setup_metrics"] = {"atr_14_pct": atr_14_pct}

        import uuid
        order_req_data = {
            "client_order_id": f"ORD-{symbol}-{uuid.uuid4().hex[:8]}",
            "symbol": symbol,
            "order_side": "BUY",
            "quantity": qty,
            "entry_price": entry_price,
            "stop_loss_price": sl,
            "time_in_force": "DAY",
            "trading_mode": mode,
        }
        mock_client = pipeline.moomoo_client
        mock_client.submit_order.return_value = {"order_id": "ORD-PASS", "status": "FILLED"}
        mock_client.query_orders.return_value = []
        mock_client.get_stock_quote.return_value = {"price": entry_price, "last_price": entry_price, "adv20": 5_000_000, "volume": 5_000_000}
        pipeline.get_max_buying_power_limit = lambda: 1000.0
        pipeline.get_pause_buying_status = lambda: False
        pipeline.hard_rules_engine.validate_all = MagicMock(return_value=None)
        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = ts_ny
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            mock_dt.side_effect = lambda *args, **kwargs: datetime(*args, **kwargs)
            return pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol=symbol,
                order_req_data=order_req_data,
                take_profit_price=tp,
                candidate=candidate,
                mode=mode,
                tariq_analysis=tariq,
                nawwar_analysis={"passed": True, "s_sent_norm": 70.0, "earnings_today": False},
                candidate_created_at=ts_ny.isoformat(),
            )

    def test_ac1_post_tp1_trailing_tightens_on_gain_and_late_session(self):
        cases = [
            # (label, mode, is_short, hwm_or_lwm, cost, atr, ny_hour_min, curr_price, expect_exit)
            ("day_long_7_99pct_wide", "DAY", False, 10.799, 10.00, 0.20, (12, 0), 10.45, False),  # stop=10.799-0.40=10.40
            ("day_long_8_00pct_tight", "DAY", False, 10.80, 10.00, 0.20, (12, 0), 10.55, True),   # stop=10.80-0.25=10.55
            ("day_long_1430_tight", "DAY", False, 10.40, 10.00, 0.20, (14, 30), 10.15, True),     # stop=10.40-0.25=10.15
            ("day_short_8_00pct_tight", "DAY", True, 9.20, 10.00, 0.20, (12, 0), 9.45, True),     # stop=9.20+0.25=9.45
            ("swing_long_10pct_stays_wide", "SWING", False, 11.00, 10.00, 0.20, (14, 30), 10.65, False),  # stop=10.60
        ]
        for label, mode, is_short, wm, cost, atr, (hh, mm), curr, expect_exit in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                qty = -10 if is_short else 10
                entry_side = "SELL" if is_short else "BUY"
                exit_side = "BUY" if is_short else "SELL"
                mock_client = _make_mock_client(
                    positions=[{"code": "US.USAR", "qty": qty, "can_sell_qty": 10, "cost_price": cost, "nominal_price": curr}],
                    submit_res={"order_id": "EXIT-TR", "status": "FILLED"},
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
                        "ORD-EN", "1001", "CYC-1", "US.USAR", entry_side,
                        20, 20, cost, cost, 9.50 if not is_short else 10.50, 10.40 if not is_short else 9.60,
                        "FILLED", mode, "AGENT_PIPELINE", "2026-12-28T14:48:00+00:00",
                    ))
                    conn.execute("""
                        INSERT INTO paper_orders (
                            client_order_id, order_id, cycle_id, symbol, order_side,
                            quantity, dealt_qty, entry_price, dealt_avg_price,
                            stop_loss_price, take_profit_price, status, opend_status, trading_mode, source, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?, ?)
                    """, (
                        "ORD-TP1", "1002", "EXIT-1", "US.USAR", exit_side,
                        10, 10, cost, cost, 0.0, 0.0,
                        "FILLED", mode, "EXIT_SENTINEL_TP1", "2026-12-28T16:00:00+00:00",
                    ))
                    conn.execute("""
                        INSERT INTO exit_sentinel_watermarks (symbol, position_side, high_water_mark, low_water_mark, updated_at, phase)
                        VALUES (?, ?, ?, ?, ?, 'POST_TP1')
                    """, (
                        "US.USAR", "SHORT" if is_short else "LONG",
                        cost if is_short else wm, wm if is_short else cost,
                        "2026-12-28T16:30:00+00:00",
                    ))
                    conn.commit()
                with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
                     patch.object(pipeline, "get_trading_enabled_status", return_value=True), \
                     patch.object(pipeline, "_is_day_eod_flatten_window", return_value=False):
                    exits = pipeline.evaluate_exit_sentinel(
                        mock_market_prices={"US.USAR": curr},
                        atrs={"US.USAR": atr},
                        now_ny=datetime(2026, 12, 28, hh, mm, 0, tzinfo=NY_TZ),
                    )
                self.assertEqual(len(exits) > 0, expect_exit, msg=f"{label}: exits={exits}")

    def test_ac2_ac3_day_entry_quality_and_volatility_bva(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(BridgeConfig, "RULE1_INCLUDE_FEES", False), \
             patch.object(BridgeConfig, "DAY_REJECT_WIDE_ATR_SL", False):
            pipeline = _make_pipeline(tmp)
            # RSI boundary: 70.0 pass vs 70.1 reject
            self.assertEqual(self._call_buy_guardrail(pipeline, rsi_14=70.0)["status"], "FILLED")
            rej_rsi = self._call_buy_guardrail(pipeline, rsi_14=70.1)
            self.assertEqual(rej_rsi["status"], "REJECTED")
            self.assertIn("OVERBOUGHT_RSI", rej_rsi["message"])

            # VR20 boundary: 0.80 pass vs 0.79 reject
            self.assertEqual(self._call_buy_guardrail(pipeline, vr20=0.80)["status"], "FILLED")
            rej_vr = self._call_buy_guardrail(pipeline, vr20=0.79)
            self.assertEqual(rej_vr["status"], "REJECTED")
            self.assertIn("LOW_VOLUME_BREAKOUT", rej_vr["message"])

            # Resistance headroom boundary: 2.50% pass vs 2.49% reject vs negative vs invalid
            self.assertEqual(self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=10.25)["status"], "FILLED")
            rej_hr = self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=10.249)
            self.assertEqual(rej_hr["status"], "REJECTED")
            self.assertIn("RESISTANCE_HEADROOM", rej_hr["message"])
            self.assertIn("RESISTANCE_HEADROOM", self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=9.80)["message"])
            self.assertIn("RESISTANCE_HEADROOM", self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=True)["message"])
            self.assertIn("RESISTANCE_HEADROOM", self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=float("nan"))["message"])

            # ATR% boundary: 0.80% pass vs 0.79% reject vs setup_metrics fallback vs missing (warn & skip)
            self.assertEqual(self._call_buy_guardrail(pipeline, entry_price=10.0, atr_14=0.08)["status"], "FILLED")
            rej_atr = self._call_buy_guardrail(pipeline, entry_price=10.0, atr_14=0.079)
            self.assertEqual(rej_atr["status"], "REJECTED")
            self.assertIn("LOW_VOLATILITY_ATR", rej_atr["message"])
            self.assertEqual(self._call_buy_guardrail(pipeline, entry_price=10.0, atr_14=None, atr_14_pct=0.80)["status"], "FILLED")
            self.assertIn("LOW_VOLATILITY_ATR", self._call_buy_guardrail(pipeline, entry_price=10.0, atr_14=None, atr_14_pct=0.79)["message"])
            self.assertEqual(self._call_buy_guardrail(pipeline, entry_price=10.0, atr_14=None, atr_14_pct=None)["status"], "FILLED")
            self.assertIn("LOW_VOLATILITY_ATR", self._call_buy_guardrail(pipeline, entry_price=10.0, atr_14=float("inf"))["message"])

    def test_ac2_dynamic_override_config(self):
        from bridge.src.config import BridgeConfig

        with tempfile.TemporaryDirectory() as tmp:
            pipeline = _make_pipeline(tmp)
            with patch.object(BridgeConfig, "DAY_MIN_RESISTANCE_HEADROOM_PCT", 5.0), \
                 patch.object(BridgeConfig, "DAY_MIN_ATR_PCT", 2.0):
                res = self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=10.40, atr_14=0.25)
                self.assertEqual(res["status"], "REJECTED")
                self.assertIn("RESISTANCE_HEADROOM", res["message"])
                res2 = self._call_buy_guardrail(pipeline, entry_price=10.0, resistance_level=10.60, atr_14=0.15)
                self.assertEqual(res2["status"], "REJECTED")
                self.assertIn("LOW_VOLATILITY_ATR", res2["message"])

    def test_ac4_post_tp1_early_exit_cooldown(self):
        from datetime import timedelta, timezone
        from bridge.src.config import BridgeConfig

        now_utc = datetime.now(timezone.utc)
        for label, age_s, cooldown_s, held_qty, tp1_side, expect_defer in [
            ("long_599s_defers", 599, 600, 29, "SELL", True),
            ("long_600s_allows", 600, 600, 29, "SELL", False),
            ("cooldown_0_disables", 10, 0, 29, "SELL", False),
            ("future_skew_warns_and_allows", -30, 600, 29, "SELL", False),
            ("short_100s_defers", 100, 600, -29, "BUY", True),
        ]:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                mock_client = _make_mock_client(
                    positions=[{"code": "US.NLST", "qty": held_qty, "can_sell_qty": abs(held_qty), "cost_price": 5.77, "nominal_price": 6.17}],
                    submit_res={"order_id": "EXIT-EE", "status": "FILLED"},
                )
                pipeline = _make_pipeline(tmp, mock_client=mock_client)
                with pipeline._get_connection() as conn:
                    conn.execute("INSERT INTO simulation_cycles (cycle_id, created_at, status) VALUES ('CYC-EE', ?, 'RUNNING')", (now_utc.isoformat(),))
                    conn.execute("""
                        INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at)
                        VALUES ('CYC-EE', 'US.NLST', 'SELL', ?, 'PENDING_L2', ?)
                    """, (json.dumps({"symbol": "US.NLST", "held_qty": held_qty, "trading_mode": "DAY"}), now_utc.isoformat()))
                    conn.execute("""
                        INSERT INTO paper_orders (
                            client_order_id, order_id, cycle_id, symbol, order_side,
                            quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                            status, opend_status, trading_mode, source, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', 'DAY', 'EXIT_SENTINEL_TP1', ?)
                    """, (
                        "EXIT-TP1", "5555", "EXIT-1", "US.NLST", tp1_side,
                        28, 28, 6.145, 0.0, 0.0, "FILLED", (now_utc - timedelta(seconds=age_s)).isoformat(),
                    ))
                    conn.commit()
                with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
                     patch.object(BridgeConfig, "POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS", cooldown_s):
                    res = pipeline.record_agent_deliberation(
                        cycle_id="CYC-EE",
                        symbol="US.NLST",
                        agent="haziq",
                        analysis={"held_action": "EXIT_REQUEST", "quantity": abs(held_qty), "exit_price": 6.17, "reason": "exhaustion"},
                        wake_next=False,
                    )
                if expect_defer:
                    self.assertEqual(res.get("final_decision"), "POST_TP1_COOLDOWN_ACTIVE")
                    mock_client.submit_order.assert_not_called()
                else:
                    self.assertEqual(res.get("final_decision"), "AGENT_EARLY_EXIT_DISPATCHED")
                    mock_client.submit_order.assert_called_once()

    def test_ac4_post_tp1_cooldown_scoped_to_active_entry_and_float_validation(self):
        from datetime import timedelta, timezone
        from bridge.src.config import BridgeConfig

        with patch.object(BridgeConfig, "POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS", 12.9):
            self.assertEqual(BridgeConfig.get_post_tp1_early_exit_cooldown_seconds(), 600)

        now_utc = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.NLST", "qty": 20, "can_sell_qty": 20, "cost_price": 6.00, "nominal_price": 6.10}],
                submit_res={"order_id": "EXIT-EE2", "status": "FILLED"},
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            with pipeline._get_connection() as conn:
                conn.execute("INSERT INTO simulation_cycles (cycle_id, created_at, status) VALUES ('CYC-RE', ?, 'RUNNING')", (now_utc.isoformat(),))
                conn.execute("""
                    INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at)
                    VALUES ('CYC-RE', 'US.NLST', 'SELL', ?, 'PENDING_L2', ?)
                """, (json.dumps({"symbol": "US.NLST", "held_qty": 20, "trading_mode": "DAY"}), now_utc.isoformat()))
                # Trade #1 TP1 filled 10s ago
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', 'DAY', 'EXIT_SENTINEL_TP1', ?)
                """, (
                    "EXIT-TP1-OLD", "5550", "EXIT-0", "US.NLST", "SELL",
                    28, 28, 6.145, 0.0, 0.0, "FILLED", (now_utc - timedelta(seconds=10)).isoformat(),
                ))
                # Fresh Trade #2 entry with source=NULL inserted AFTER Trade #1 TP1
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', 'DAY', NULL, ?)
                """, (
                    "ORD-NEW-ENTRY", "5560", "CYC-NEW", "US.NLST", "BUY",
                    20, 20, 6.00, 5.80, 6.40, "FILLED", now_utc.isoformat(),
                ))
                conn.commit()
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client):
                res = pipeline.record_agent_deliberation(
                    cycle_id="CYC-RE",
                    symbol="US.NLST",
                    agent="haziq",
                    analysis={"held_action": "EXIT_REQUEST", "quantity": 20, "exit_price": 6.10, "reason": "risk"},
                    wake_next=False,
                )
            self.assertEqual(res.get("final_decision"), "AGENT_EARLY_EXIT_DISPATCHED")
            mock_client.submit_order.assert_called_once()

    def test_ac1_post_tp1_uses_active_entry_price_not_distorted_cost_price(self):
        # Broker cost_price=5.869 (distorted), active entry=6.402, hwm=6.915 (+8.01% vs 6.402; +17.8% vs 5.869)
        # If gain_pct erroneously used cost_price=5.869, 1.25x tight stop = 6.915-0.25=6.665 would trigger at 6.60.
        # Using hwm=6.88 (+7.47% vs active entry 6.402, +17.2% vs distorted cost_price 5.869), 2.0x stop = 6.48 stays open at 6.65.
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.USAR", "qty": 20, "can_sell_qty": 20, "cost_price": 5.869, "nominal_price": 6.60}],
                submit_res={"order_id": "EXIT-TR", "status": "FILLED"},
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, dealt_avg_price,
                        stop_loss_price, take_profit_price, status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', 'DAY', 'AGENT_PIPELINE', ?)
                """, (
                    "ORD-EN", "1001", "CYC-1", "US.USAR", "BUY",
                    40, 40, 6.41, 6.402, 6.16, 6.91, "FILLED", "2026-12-28T14:48:00+00:00",
                ))
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, dealt_avg_price,
                        stop_loss_price, take_profit_price, status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', 'DAY', 'EXIT_SENTINEL_TP1', ?)
                """, (
                    "ORD-TP1", "1002", "EXIT-1", "US.USAR", "SELL",
                    20, 20, 6.935, 6.935, 0.0, 0.0, "FILLED", "2026-12-28T17:20:00+00:00",
                ))
                conn.execute("""
                    INSERT INTO exit_sentinel_watermarks (symbol, position_side, high_water_mark, low_water_mark, updated_at, phase)
                    VALUES ('US.USAR', 'LONG', 6.88, 6.405, '2026-12-28T17:30:00+00:00', 'POST_TP1')
                """)
                conn.commit()
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
                 patch.object(pipeline, "get_trading_enabled_status", return_value=True), \
                 patch.object(pipeline, "_is_day_eod_flatten_window", return_value=False):
                exits = pipeline.evaluate_exit_sentinel(
                    mock_market_prices={"US.USAR": 6.60},
                    atrs={"US.USAR": 0.20},
                    now_ny=datetime(2026, 12, 28, 12, 45, 0, tzinfo=NY_TZ),
                )
            # With active entry 6.402 -> gain 7.47% < 8% -> 2.0x stop = 6.48 -> NO exit at 6.60
            # (If distorted cost_price 5.869 were used -> gain 17.2% >= 8% -> 1.25x stop = 6.63 -> FALSE exit!)
            self.assertEqual(len(exits), 0)

            # Invalid TRAILING_ATR_MULTIPLIER (NaN / bool) safely falls back to 2.0 without crashing
            from bridge.src.config import BridgeConfig
            for bad_mult in (float("nan"), True):
                with patch.object(BridgeConfig, "TRAILING_ATR_MULTIPLIER", bad_mult), \
                     patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=mock_client), \
                     patch.object(pipeline, "get_trading_enabled_status", return_value=True), \
                     patch.object(pipeline, "_is_day_eod_flatten_window", return_value=False):
                    exits_bad = pipeline.evaluate_exit_sentinel(
                        mock_market_prices={"US.USAR": 6.60},
                        atrs={"US.USAR": 0.20},
                        now_ny=datetime(2026, 12, 28, 12, 45, 0, tzinfo=NY_TZ),
                    )
                    self.assertEqual(len(exits_bad), 0, msg=f"bad_mult={bad_mult!r}")

    def test_ac5_cancel_db_filled_returns_already_filled_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = _make_pipeline(tmp)
            with pipeline._get_connection() as conn:
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, trading_mode, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'FILLED', 'CONNECTED', 'DAY', 'EXIT_SENTINEL_TP1', ?)
                """, ("CID-DBF", "7777", "EXIT-DBF", "US.NLST", "SELL", 10, 10, 6.10, 0.0, 0.0, "2026-12-28T16:00:00+00:00"))
                conn.commit()
            res = pipeline.cancel_paper_order("7777")
            self.assertFalse(res["success"])
            self.assertTrue(res.get("already_filled"))
            self.assertEqual(res.get("dealt_qty"), 10)
            self.assertEqual(res.get("status"), "FILLED")

    def test_ac5_trade_route_returns_409_on_retry_deferred(self):
        from fastapi import HTTPException
        from bridge.src.routes.trade import ExitTradeRequest, request_position_exit

        mock_pipeline = MagicMock()
        mock_pipeline.execute_position_exit.return_value = {
            "success": True,
            "skipped": True,
            "retry_next_cycle": True,
            "status": "RETRY_DEFERRED",
            "message": "Deferring replacement SELL exit",
        }
        req = ExitTradeRequest(symbol="US.NLST", quantity=29, reason="test")
        with patch("bridge.src.agent_pipeline.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.trade.BridgeConfig.get_trading_enabled", return_value=True):
            with self.assertRaises(HTTPException) as ctx:
                request_position_exit(req)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertTrue(ctx.exception.detail["retry_next_cycle"])

    def test_e2e_replay_2026_12_28_five_counters(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(BridgeConfig, "RULE1_INCLUDE_FEES", False), \
             patch.object(BridgeConfig, "DAY_REJECT_WIDE_ATR_SL", False):
            pipeline = _make_pipeline(tmp)
            # US.USAR: RSI 59.81, VR20 2.85, res 7.06 (+10.1%), ATR 0.209 (3.26%) -> PASS
            self.assertEqual(
                self._call_buy_guardrail(
                    pipeline, symbol="US.USAR", entry_price=6.41, sl=6.16, tp=6.91, qty=40,
                    rsi_14=59.81, vr20=2.85, resistance_level=7.06, atr_14=0.209,
                )["status"],
                "FILLED",
            )
            # US.NLST: RSI 71.39 -> REJECT (above 70.0 cap)
            self.assertIn(
                "OVERBOUGHT_RSI",
                self._call_buy_guardrail(
                    pipeline, symbol="US.NLST", entry_price=5.77, sl=5.65, tp=6.09, qty=57,
                    rsi_14=71.39, vr20=1.27, resistance_level=6.09, atr_14=0.126,
                )["message"],
            )
            # US.KSS: entry 23.62 > res 23.28 -> REJECT
            self.assertIn(
                "RESISTANCE_HEADROOM",
                self._call_buy_guardrail(
                    pipeline, symbol="US.KSS", entry_price=23.62, sl=23.15, tp=24.56, qty=14,
                    rsi_14=68.68, vr20=0.95, resistance_level=23.28, atr_14=0.31,
                )["message"],
            )
            # US.UUUU: RSI 73.58 -> REJECT
            self.assertIn(
                "OVERBOUGHT_RSI",
                self._call_buy_guardrail(
                    pipeline, symbol="US.UUUU", entry_price=7.16, sl=6.96, tp=7.56, qty=46,
                    rsi_14=73.58, vr20=1.10, resistance_level=7.29, atr_14=0.132,
                )["message"],
            )
            # US.TEO: VR20 0.56 < 0.80 -> REJECT
            self.assertIn(
                "LOW_VOLUME_BREAKOUT",
                self._call_buy_guardrail(
                    pipeline, symbol="US.TEO", entry_price=11.24, sl=11.02, tp=11.68, qty=29,
                    rsi_14=59.82, vr20=0.56, resistance_level=11.60, atr_14=0.147,
                )["message"],
            )


if __name__ == "__main__":
    unittest.main()
