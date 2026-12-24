"""
Regression & BVA Test Suite for Moomoo OpenD Paper Trading Orders Table Upgrade.

Regression tests MUST fail on unpatched code before fixes:
- filter="closed" includes SHORT cover (BUY FILLED) orders with matched sell lot.
- Filled matched round-trip orders include fees_usd, net_realized_pnl_usd, net_realized_pnl_pct.
- Unfilled SHORT cover orders have fees_usd=None and net_realized_pnl_usd=None.
- Opening BUY and opening SHORT SELL orders have exit_trigger=None (not "Agent Exit").
- Summary object is returned over full filtered result set before pagination.
- Filters: source, trading_mode, date_from, date_to.
- Allowlisted sorting: sort_by, sort_dir.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline


class TestOrdersTableUpgradeBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_orders_upgrade.sqlite"
        self.pipeline = AgentPipeline(db_path=self.db_path)
        self.pipeline.sync_broker_orders = lambda: {"synced": False}

        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    dealt_qty, dealt_avg_price, created_at
                ) VALUES
                ('CLI_L_BUY1', 'ORD_L_BUY1', 'CYC_1', 'US.NVDA', 'BUY', 10, 100.0, 100.0, 95.0, 115.0,
                 'FILLED', 'FILLED_ALL', 'OK', 'DAY', 'DAY', 'AGENT_PIPELINE', 10, 100.5, '2026-12-20 14:30:00+00:00'),
                ('CLI_L_SELL1', 'ORD_L_SELL1', 'EXIT_1', 'US.NVDA', 'SELL', 10, 110.0, 110.0, 0.0, 0.0,
                 'FILLED', 'FILLED_ALL', 'Position Exit [TAKE_PROFIT]: TP1 hit', 'DAY', 'DAY', 'TAKE_PROFIT', 10, 110.0, '2026-12-20 16:00:00+00:00'),
                ('CLI_S_OPEN', 'ORD_S_OPEN', 'CYC_2', 'US.TSLA', 'SELL', 5, 250.0, 250.0, 260.0, 230.0,
                 'FILLED', 'FILLED_ALL', 'Short entry', 'DAY', 'SWING', 'AGENT_PIPELINE', 5, 250.0, '2026-12-21 15:00:00+00:00'),
                ('CLI_S_COVER', 'ORD_S_COVER', 'EXIT_2', 'US.TSLA', 'BUY', 5, 240.0, 240.0, 0.0, 0.0,
                 'FILLED', 'FILLED_ALL', 'Position Exit [CHANDELIER]: Trailing stop', 'DAY', 'SWING', 'CHANDELIER_TRAILING', 5, 240.0, '2026-12-22 15:30:00+00:00'),
                ('CLI_S_OPEN2', 'ORD_S_OPEN2', 'CYC_3', 'US.AMD', 'SELL', 4, 150.0, 150.0, 155.0, 140.0,
                 'FILLED', 'FILLED_ALL', 'Short entry 2', 'DAY', 'DAY', 'BROKER_IMPORT', 4, 150.0, '2026-12-23 14:30:00+00:00'),
                ('CLI_S_COV_PEND', 'ORD_S_COV_PEND', 'EXIT_3', 'US.AMD', 'BUY', 4, 148.0, 149.0, 0.0, 0.0,
                 'SUBMITTED', 'SUBMITTED', 'Cover pending', 'DAY', 'DAY', 'MANUAL_EXIT', 0, 0.0, '2026-12-23 15:00:00+00:00'),
                ('CLI_EVEN_BUY', 'ORD_EVEN_BUY', 'CYC_4', 'US.AAPL', 'BUY', 2, 200.0, 200.0, 195.0, 210.0,
                 'FILLED', 'FILLED_ALL', 'OK', 'DAY', 'DAY', 'AGENT_PIPELINE', 2, 200.0, '2026-12-24 14:30:00+00:00'),
                ('CLI_EVEN_SELL', 'ORD_EVEN_SELL', 'EXIT_4', 'US.AAPL', 'SELL', 2, 200.0, 200.0, 0.0, 0.0,
                 'FILLED', 'FILLED_ALL', 'Stop loss scratch', 'DAY', 'DAY', 'STOP_LOSS', 2, 200.0, '2026-12-24 15:00:00+00:00')
                """
            )
            conn.commit()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_regression_closed_filter_includes_short_cover(self):
        res = self.pipeline.get_paper_orders(limit=50, filter="closed", return_meta=True)
        ids = {o["order_id"] for o in res["orders"]}
        self.assertIn("ORD_L_SELL1", ids)
        self.assertIn("ORD_S_COVER", ids, "Closed filter must include SHORT cover BUY FILLED orders")
        self.assertIn("ORD_EVEN_SELL", ids)
        self.assertNotIn("ORD_S_COV_PEND", ids)
        self.assertNotIn("ORD_L_BUY1", ids)

    def test_regression_enriched_orders_include_fees_and_net_pnl_for_filled(self):
        res = self.pipeline.get_paper_orders(limit=50, return_meta=True)
        by_id = {o["order_id"]: o for o in res["orders"]}

        long_exit = by_id["ORD_L_SELL1"]
        self.assertIsNotNone(long_exit.get("fees_usd"))
        self.assertGreater(long_exit["fees_usd"], 0.0)
        self.assertAlmostEqual(
            long_exit["net_realized_pnl_usd"],
            round(long_exit["realized_pnl_usd"] - long_exit["fees_usd"], 2),
            places=2,
        )
        self.assertIsNotNone(long_exit.get("net_realized_pnl_pct"))

        short_cover = by_id["ORD_S_COVER"]
        self.assertIsNotNone(short_cover.get("fees_usd"))
        self.assertGreater(short_cover["fees_usd"], 0.0)
        self.assertAlmostEqual(
            short_cover["net_realized_pnl_usd"],
            round(short_cover["realized_pnl_usd"] - short_cover["fees_usd"], 2),
            places=2,
        )

    def test_regression_unfilled_short_cover_has_no_fees_or_net_pnl(self):
        res = self.pipeline.get_paper_orders(limit=50, return_meta=True)
        by_id = {o["order_id"]: o for o in res["orders"]}
        pending_cover = by_id["ORD_S_COV_PEND"]
        self.assertIsNone(pending_cover.get("fees_usd"))
        self.assertIsNone(pending_cover.get("net_realized_pnl_usd"))
        self.assertIsNone(pending_cover.get("net_realized_pnl_pct"))

    def test_regression_opening_orders_have_no_exit_trigger(self):
        res = self.pipeline.get_paper_orders(limit=50, return_meta=True)
        by_id = {o["order_id"]: o for o in res["orders"]}
        self.assertIsNone(by_id["ORD_L_BUY1"].get("exit_trigger"))
        self.assertIsNone(by_id["ORD_S_OPEN"].get("exit_trigger"))
        self.assertIsNone(by_id["ORD_S_OPEN2"].get("exit_trigger"))
        self.assertEqual(by_id["ORD_L_SELL1"].get("exit_trigger"), "Take Profit")
        self.assertEqual(by_id["ORD_S_COVER"].get("exit_trigger"), "Chandelier Trailing Stop")

    def test_bva_slippage_and_notional(self):
        res = self.pipeline.get_paper_orders(limit=50, return_meta=True)
        by_id = {o["order_id"]: o for o in res["orders"]}
        # ORD_L_BUY1: entry=100.0, dealt_avg=100.5 -> +0.5% slippage, notional=1005.0
        self.assertAlmostEqual(by_id["ORD_L_BUY1"]["slippage_pct"], 0.5, places=2)
        self.assertAlmostEqual(by_id["ORD_L_BUY1"]["notional_usd"], 1005.0, places=2)
        # ORD_S_COV_PEND: dealt_avg=0.0 -> slippage None, notional uses entry_price (4*148=592)
        self.assertIsNone(by_id["ORD_S_COV_PEND"]["slippage_pct"])
        self.assertAlmostEqual(by_id["ORD_S_COV_PEND"]["notional_usd"], 592.0, places=2)

    def test_bva_filters_source_mode_and_dates(self):
        res_mode = self.pipeline.get_paper_orders(limit=50, trading_mode="SWING", return_meta=True)
        self.assertEqual({o["order_id"] for o in res_mode["orders"]}, {"ORD_S_OPEN", "ORD_S_COVER"})

        res_src = self.pipeline.get_paper_orders(limit=50, source="BROKER_IMPORT", return_meta=True)
        self.assertEqual({o["order_id"] for o in res_src["orders"]}, {"ORD_S_OPEN2"})

        res_date = self.pipeline.get_paper_orders(
            limit=50, date_from="2026-12-22", date_to="2026-12-23", return_meta=True
        )
        self.assertEqual(
            {o["order_id"] for o in res_date["orders"]},
            {"ORD_S_COVER", "ORD_S_OPEN2", "ORD_S_COV_PEND"},
        )

        # date_from > date_to -> empty result, no crash
        res_empty = self.pipeline.get_paper_orders(
            limit=50, date_from="2026-12-24", date_to="2026-12-20", return_meta=True
        )
        self.assertEqual(res_empty["total"], 0)
        self.assertEqual(res_empty["summary"]["total"], 0)
        self.assertEqual(res_empty["summary"]["net_pnl_usd"], 0.0)

        # Invalid ISO date strings -> fail-safe empty result (never silently bypass date filter)
        res_bad_date = self.pipeline.get_paper_orders(
            limit=50, date_from="not-a-date", date_to="2099-99-99", return_meta=True
        )
        self.assertEqual(res_bad_date["total"], 0)
        self.assertEqual(res_bad_date["summary"]["total"], 0)

    def test_bva_sorting_allowlist_and_directions(self):
        res_sym_asc = self.pipeline.get_paper_orders(
            limit=50, sort_by="symbol", sort_dir="asc", return_meta=True
        )
        symbols = [o["symbol"] for o in res_sym_asc["orders"]]
        self.assertEqual(symbols, sorted(symbols))

        res_qty_desc = self.pipeline.get_paper_orders(
            limit=50, sort_by="quantity", sort_dir="desc", return_meta=True
        )
        qtys = [o["quantity"] for o in res_qty_desc["orders"]]
        self.assertEqual(qtys, sorted(qtys, reverse=True))

        # Unknown sort_by falls back cleanly to created_at/id DESC
        res_fallback = self.pipeline.get_paper_orders(
            limit=50, sort_by="DROP TABLE paper_orders", sort_dir="invalid", return_meta=True
        )
        self.assertEqual(res_fallback["total"], 8)

    def test_summary_aggregates_over_full_filtered_set(self):
        res = self.pipeline.get_paper_orders(page=1, limit=2, filter="closed", return_meta=True)
        self.assertEqual(len(res["orders"]), 2)
        self.assertEqual(res["total"], 3)
        s = res["summary"]
        self.assertEqual(s["total"], 3)
        self.assertEqual(s["filled_count"], 3)
        # ORD_L_SELL1: net > 0 (win), ORD_S_COVER: net > 0 (win), ORD_EVEN_SELL: gross=0.0 minus fees > 0 => net < 0 (loss)
        self.assertEqual(s["win_count"], 2)
        self.assertEqual(s["loss_count"], 1)
        self.assertEqual(s["even_count"], 0)
        self.assertGreater(s["gross_pnl_usd"], 0.0)
        self.assertGreater(s["total_fees_usd"], 0.0)
        self.assertAlmostEqual(
            s["net_pnl_usd"],
            round(s["gross_pnl_usd"] - s["total_fees_usd"], 2),
            places=2,
        )

    def test_empty_database_summary_no_crash(self):
        empty_dir = tempfile.TemporaryDirectory()
        try:
            empty_pipe = AgentPipeline(db_path=Path(empty_dir.name) / "empty.sqlite")
            empty_pipe.sync_broker_orders = lambda: {"synced": False}
            res = empty_pipe.get_paper_orders(limit=10, return_meta=True)
            self.assertEqual(res["total"], 0)
            self.assertEqual(res["orders"], [])
            self.assertEqual(res["summary"]["total"], 0)
            self.assertEqual(res["summary"]["net_pnl_usd"], 0.0)
        finally:
            empty_dir.cleanup()

    def test_regression_cancelled_unmatched_sell_excluded_from_breakeven_and_sorted_bottom(self):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    dealt_qty, dealt_avg_price, created_at
                ) VALUES (
                    'CLI_CAN_SELL', 'ORD_CAN_SELL', 'EXIT_99', 'US.META', 'SELL', 3, 500.0, 500.0, 0.0, 0.0,
                    'CANCELLED', 'CANCELLED_ALL', 'Cancelled exit', 'DAY', 'DAY', 'AGENT_PIPELINE', 0, 0.0, '2026-12-24 16:00:00+00:00'
                )
                """
            )
            conn.commit()
        res_be = self.pipeline.get_paper_orders(limit=50, pnl_filter="breakeven", return_meta=True)
        self.assertNotIn("ORD_CAN_SELL", {o["order_id"] for o in res_be["orders"]})
        res_sorted_asc = self.pipeline.get_paper_orders(limit=50, sort_by="pnl", sort_dir="asc", return_meta=True)
        self.assertFalse(res_sorted_asc["orders"][-1]["is_closed_roundtrip"])
        res_sorted_desc = self.pipeline.get_paper_orders(limit=50, sort_by="pnl", sort_dir="desc", return_meta=True)
        self.assertFalse(res_sorted_desc["orders"][-1]["is_closed_roundtrip"])

    def test_regression_malformed_entry_price_no_crash(self):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    dealt_qty, dealt_avg_price, created_at
                ) VALUES (
                    'CLI_BAD_PX', 'ORD_BAD_PX', 'CYC_BAD', 'US.NFLX', 'BUY', 1, 'not-a-number', NULL, 0.0, 0.0,
                    'CANCELLED', 'CANCELLED_ALL', 'Bad price row', 'DAY', 'DAY', 'AGENT_PIPELINE', 0, 0.0, '2026-12-24 17:00:00+00:00'
                )
                """
            )
            conn.commit()
        res = self.pipeline.get_paper_orders(limit=50, return_meta=True)
        by_id = {o["order_id"]: o for o in res["orders"]}
        self.assertEqual(by_id["ORD_BAD_PX"]["price"], 0.0)
        self.assertEqual(by_id["ORD_BAD_PX"]["executed_price"], 0.0)
        self.assertEqual(by_id["ORD_BAD_PX"]["notional_usd"], 0.0)

    def test_regression_negative_price_and_limit_cap_and_eff_price_basis(self):
        # ORD_L_BUY1 had entry_price=100.0, dealt_avg_price=100.5 -> FIFO cost basis for ORD_L_SELL1 must use 100.5
        res = self.pipeline.get_paper_orders(limit=9999, return_meta=True)
        self.assertEqual(res["limit"], 500)
        by_id = {o["order_id"]: o for o in res["orders"]}
        self.assertAlmostEqual(by_id["ORD_L_SELL1"]["cost_price"], 100.5, places=2)
        self.assertAlmostEqual(by_id["ORD_L_SELL1"]["realized_pnl_usd"], 95.0, places=2)

        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source,
                    dealt_qty, dealt_avg_price, created_at
                ) VALUES (
                    'CLI_NEG_PX', 'ORD_NEG_PX', 'CYC_NEG', 'US.GOOG', 'BUY', 2, -15.0, 100.0, 0.0, 0.0,
                    'CANCELLED', 'CANCELLED_ALL', 'Neg price', 'DAY', 'DAY', 'AGENT_PIPELINE', 0, 0.0, '2026-12-24 18:00:00+00:00'
                )
                """
            )
            conn.commit()
        res_neg = self.pipeline.get_paper_orders(limit=50, return_meta=True)
        neg_row = {o["order_id"]: o for o in res_neg["orders"]}["ORD_NEG_PX"]
        self.assertEqual(neg_row["price"], 0.0)
        self.assertEqual(neg_row["executed_price"], 0.0)
        self.assertEqual(neg_row["notional_usd"], 0.0)


if __name__ == "__main__":
    unittest.main()
