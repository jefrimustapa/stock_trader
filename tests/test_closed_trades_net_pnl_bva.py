"""
Unit & Boundary Value Analysis (BVA) Test Suite for Net Realized P&L (HOM-466)
Covers:
- Empty closed trades boundary (zero trades)
- Winning round-trip trade with round-trip Moomoo fees
- Losing round-trip trade (net loss deepens by fees)
- Break-even / fee-flipped trade (gross >= 0 becomes net < 0 after fees)
- Missing buy_price (Initial Position fallback -> SELL-leg fee only)
- Multi-trade aggregate summary invariance across pagination and filters
- FastAPI /closed-trades endpoint returns summary + per-trade net fields
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.fee_model import MoomooFeeModel
from bridge.src.routes.agents import router
from bridge.src.security import authenticate_request
from fastapi import FastAPI
from fastapi.testclient import TestClient

app = FastAPI()
app.include_router(router)
app.dependency_overrides[authenticate_request] = lambda: "test-user"


class TestClosedTradesNetPnlBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_net_realized_pnl.sqlite"
        self.pipeline = AgentPipeline(db_path=self.db_path)
        self.pipeline.sync_broker_orders = lambda: {"synced": False}

    def tearDown(self):
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def _insert_order(
        self,
        client_order_id: str,
        order_id: str,
        symbol: str,
        side: str,
        qty: int,
        price: float,
        created_at: str,
        status: str = "FILLED",
        dealt_qty: int = None,
        dealt_avg_price: float = None,
        estimated_fee: float = None,
    ):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, dealt_qty, entry_price, dealt_avg_price, estimated_fee,
                    stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OK', 'DAY', 'DAY', 'AGENT_PIPELINE', ?)
                """,
                (
                    client_order_id,
                    order_id,
                    f"CYC_{order_id}",
                    symbol,
                    side,
                    qty,
                    qty if dealt_qty is None else dealt_qty,
                    price,
                    dealt_avg_price,
                    estimated_fee,
                    round(price * 0.95, 2),
                    round(price * 1.10, 2),
                    status,
                    status,
                    created_at,
                ),
            )
            conn.commit()

    def test_bva_empty_closed_trades_summary_is_zero(self):
        res = self.pipeline.get_closed_trades(page=1, limit=10)
        self.assertEqual(res["total"], 0)
        self.assertEqual(res["trades"], [])
        summary = res["summary"]
        self.assertEqual(summary["total_gross_realized_pnl"], 0.0)
        self.assertEqual(summary["total_fees"], 0.0)
        self.assertEqual(summary["total_net_realized_pnl"], 0.0)
        self.assertEqual(summary["total_net_realized_pnl_pct"], 0.0)
        self.assertEqual(summary["trade_count"], 0)

    def test_bva_winning_trade_deducts_roundtrip_fees(self):
        self._insert_order("C1", "O1", "US.NVDA", "BUY", 10, 100.0, "2026-12-01 10:00:00")
        self._insert_order("C2", "O2", "US.NVDA", "SELL", 10, 120.0, "2026-12-01 11:00:00")

        res = self.pipeline.get_closed_trades()
        self.assertEqual(len(res["trades"]), 1)
        trade = res["trades"][0]

        expected_fee = MoomooFeeModel.calculate_roundtrip_fee(
            entry_price=100.0, quantity=10, exit_price=120.0
        )["total_fee"]
        expected_gross = 200.0
        expected_net = round(expected_gross - expected_fee, 2)
        expected_net_pct = round((expected_net / 1000.0) * 100, 2)

        self.assertEqual(trade["realized_pnl_usd"], expected_gross)
        self.assertEqual(trade["fees_usd"], expected_fee)
        self.assertEqual(trade["net_realized_pnl_usd"], expected_net)
        self.assertEqual(trade["net_realized_pnl_pct"], expected_net_pct)
        self.assertEqual(trade["net_result"], "win")

    def test_bva_losing_trade_deepens_net_loss_by_fees(self):
        self._insert_order("C1", "O1", "US.TSLA", "BUY", 10, 200.0, "2026-12-01 10:00:00")
        self._insert_order("C2", "O2", "US.TSLA", "SELL", 10, 190.0, "2026-12-01 11:00:00")

        res = self.pipeline.get_closed_trades()
        trade = res["trades"][0]
        expected_fee = MoomooFeeModel.calculate_roundtrip_fee(
            entry_price=200.0, quantity=10, exit_price=190.0
        )["total_fee"]

        self.assertEqual(trade["realized_pnl_usd"], -100.0)
        self.assertEqual(trade["fees_usd"], expected_fee)
        self.assertEqual(trade["net_realized_pnl_usd"], round(-100.0 - expected_fee, 2))
        self.assertEqual(trade["net_result"], "loss")

    def test_bva_breakeven_trade_flips_negative_after_fees(self):
        # Buy 5 @ 50.00, Sell 5 @ 50.00 -> gross 0.00, net < 0 after fees
        self._insert_order("C1", "O1", "US.AMD", "BUY", 5, 50.0, "2026-12-01 10:00:00")
        self._insert_order("C2", "O2", "US.AMD", "SELL", 5, 50.0, "2026-12-01 11:00:00")

        res = self.pipeline.get_closed_trades()
        trade = res["trades"][0]
        self.assertEqual(trade["realized_pnl_usd"], 0.0)
        self.assertGreater(trade["fees_usd"], 0.0)
        self.assertLess(trade["net_realized_pnl_usd"], 0.0)
        self.assertEqual(trade["result"], "even")
        self.assertEqual(trade["net_result"], "loss")

    def test_bva_missing_buy_price_deducts_sell_fee_only(self):
        # Bare SELL without prior BUY lot opens a SHORT lot (not a closed trade)
        self._insert_order("C1", "O1", "US.AAPL", "SELL", 10, 150.0, "2026-12-01 10:00:00")
        res_bare = self.pipeline.get_closed_trades()
        self.assertEqual(len(res_bare["trades"]), 0)

        # Zero-price entry matched by filled SELL -> exit-leg fee only
        self._insert_order("C2", "O2", "US.MSFT", "BUY", 10, 0.0, "2026-12-01 10:05:00")
        self._insert_order("C3", "O3", "US.MSFT", "SELL", 10, 150.0, "2026-12-01 11:00:00")

        res = self.pipeline.get_closed_trades()
        self.assertEqual(len(res["trades"]), 1)
        trade = res["trades"][0]
        expected_sell_fee = MoomooFeeModel.calculate_order_fee(
            price=150.0, quantity=10, side="SELL"
        )["total_fee"]

        self.assertEqual(trade["symbol"], "US.MSFT")
        self.assertEqual(trade["fees_usd"], expected_sell_fee)
        self.assertEqual(trade["net_realized_pnl_usd"], round(trade["realized_pnl_usd"] - expected_sell_fee, 2))
        self.assertEqual(trade["net_realized_pnl_pct"], 0.0)

    def test_bva_multi_trade_summary_invariant_under_pagination_and_filter(self):
        self._insert_order("C1", "O1", "US.NVDA", "BUY", 10, 100.0, "2026-12-01 10:00:00")
        self._insert_order("C2", "O2", "US.NVDA", "SELL", 10, 120.0, "2026-12-01 11:00:00")
        self._insert_order("C3", "O3", "US.TSLA", "BUY", 5, 200.0, "2026-12-01 12:00:00")
        self._insert_order("C4", "O4", "US.TSLA", "SELL", 5, 180.0, "2026-12-01 13:00:00")

        full = self.pipeline.get_closed_trades(page=1, limit=10)
        paged = self.pipeline.get_closed_trades(page=1, limit=1, symbol="NVDA")

        self.assertEqual(len(paged["trades"]), 1)
        self.assertEqual(paged["summary"], full["summary"])

        fee1 = MoomooFeeModel.calculate_roundtrip_fee(100.0, 10, 120.0)["total_fee"]
        fee2 = MoomooFeeModel.calculate_roundtrip_fee(200.0, 5, 180.0)["total_fee"]
        expected_gross = round(200.0 - 100.0, 2)
        expected_fees = round(fee1 + fee2, 2)
        expected_net = round(expected_gross - expected_fees, 2)

        self.assertEqual(full["summary"]["total_gross_realized_pnl"], expected_gross)
        self.assertEqual(full["summary"]["total_fees"], expected_fees)
        self.assertEqual(full["summary"]["total_net_realized_pnl"], expected_net)
        self.assertEqual(full["summary"]["trade_count"], 2)

    def test_api_closed_trades_returns_summary(self):
        self._insert_order("C1", "O1", "US.NVDA", "BUY", 10, 100.0, "2026-12-01 10:00:00")
        self._insert_order("C2", "O2", "US.NVDA", "SELL", 10, 110.0, "2026-12-01 11:00:00")

        from bridge.src.routes import agents as agents_route
        orig_getter = agents_route.get_agent_pipeline
        agents_route.get_agent_pipeline = lambda: self.pipeline
        try:
            client = TestClient(app)
            resp = client.get("/api/v1/agents/closed-trades")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertIn("summary", data)
            self.assertEqual(data["summary"]["total_gross_realized_pnl"], 100.0)
            self.assertGreater(data["summary"]["total_fees"], 0.0)
            self.assertEqual(
                data["summary"]["total_net_realized_pnl"],
                round(100.0 - data["summary"]["total_fees"], 2),
            )
            self.assertIn("net_realized_pnl_usd", data["trades"][0])
            self.assertIn("fees_usd", data["trades"][0])
        finally:
            agents_route.get_agent_pipeline = orig_getter

    def _fetch_all_orders(self):
        with self.pipeline._get_connection() as conn:
            cur = conn.execute("SELECT * FROM paper_orders ORDER BY created_at ASC, id ASC")
            return [dict(r) for r in cur.fetchall()]

    def _build_retro(self, trade_date: str):
        from bridge.src.retrospective import build_session_retrospective
        orders = self._fetch_all_orders()
        closed = self.pipeline.get_closed_trades(page=1, limit=1000)["trades"]
        return build_session_retrospective(
            trade_date=trade_date,
            orders=orders,
            closed_trades=closed,
            cycles=[],
        )

    def test_regression_partial_exit_long_matches_retrospective_no_double_count(self):
        """Regression: 1 BUY closed by 2 partial SELLs must NOT double-count fixed BUY order fee."""
        self._insert_order("C1", "O1", "US.NVDA", "BUY", 10, 100.0, "2026-12-28T15:00:00+00:00")
        self._insert_order("C2", "O2", "US.NVDA", "SELL", 5, 105.0, "2026-12-28T16:00:00+00:00")
        self._insert_order("C3", "O3", "US.NVDA", "SELL", 5, 108.0, "2026-12-28T17:00:00+00:00")

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")

        buy_fee = MoomooFeeModel.calculate_order_fee(100.0, 10, "BUY")["total_fee"]
        sell1_fee = MoomooFeeModel.calculate_order_fee(105.0, 5, "SELL")["total_fee"]
        sell2_fee = MoomooFeeModel.calculate_order_fee(108.0, 5, "SELL")["total_fee"]
        expected_total_fees = round(buy_fee + sell1_fee + sell2_fee, 2)

        self.assertEqual(len(res["trades"]), 2)
        self.assertEqual(res["summary"]["total_fees"], expected_total_fees)
        self.assertEqual(retro["est_fees"], expected_total_fees)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_bva_three_way_partial_exit_zero_cent_drift(self):
        """3-way split (3 + 3 + 4) flushes residual entry fee on final leg with zero cent drift."""
        self._insert_order("C1", "O1", "US.AMD", "BUY", 10, 33.33, "2026-12-28T15:00:00+00:00", estimated_fee=1.00)
        self._insert_order("C2", "O2", "US.AMD", "SELL", 3, 34.00, "2026-12-28T16:00:00+00:00", estimated_fee=1.05)
        self._insert_order("C3", "O3", "US.AMD", "SELL", 3, 34.50, "2026-12-28T16:30:00+00:00", estimated_fee=1.05)
        self._insert_order("C4", "O4", "US.AMD", "SELL", 4, 35.00, "2026-12-28T17:00:00+00:00", estimated_fee=1.10)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        expected_total_fees = round(1.00 + 1.05 + 1.05 + 1.10, 2)

        self.assertEqual(len(res["trades"]), 3)
        self.assertEqual(res["summary"]["total_fees"], expected_total_fees)
        self.assertEqual(retro["est_fees"], expected_total_fees)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_bva_multi_lot_entry_single_exit_counts_exit_fee_once(self):
        """2 BUY orders closed by 1 SELL order count the SELL order fee exactly once."""
        self._insert_order("C1", "O1", "US.TSLA", "BUY", 4, 200.0, "2026-12-28T15:00:00+00:00")
        self._insert_order("C2", "O2", "US.TSLA", "BUY", 6, 210.0, "2026-12-28T15:30:00+00:00")
        self._insert_order("C3", "O3", "US.TSLA", "SELL", 10, 220.0, "2026-12-28T17:00:00+00:00")

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")

        buy1_fee = MoomooFeeModel.calculate_order_fee(200.0, 4, "BUY")["total_fee"]
        buy2_fee = MoomooFeeModel.calculate_order_fee(210.0, 6, "BUY")["total_fee"]
        sell_fee = MoomooFeeModel.calculate_order_fee(220.0, 10, "SELL")["total_fee"]
        expected_total_fees = round(buy1_fee + buy2_fee + sell_fee, 2)

        self.assertEqual(len(res["trades"]), 1)
        self.assertEqual(res["summary"]["total_fees"], expected_total_fees)
        self.assertEqual(retro["est_fees"], expected_total_fees)

    def test_bva_short_cover_partial_exits_match_retrospective(self):
        """1 SHORT SELL closed by 2 partial BUY covers pro-rates the SHORT entry fee."""
        self._insert_order("C1", "O1", "US.QQQ", "SELL", 10, 500.0, "2026-12-28T15:00:00+00:00")
        self._insert_order("C2", "O2", "US.QQQ", "BUY", 4, 495.0, "2026-12-28T16:00:00+00:00")
        self._insert_order("C3", "O3", "US.QQQ", "BUY", 6, 490.0, "2026-12-28T17:00:00+00:00")

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")

        entry_fee = MoomooFeeModel.calculate_order_fee(500.0, 10, "SELL")["total_fee"]
        cov1_fee = MoomooFeeModel.calculate_order_fee(495.0, 4, "BUY")["total_fee"]
        cov2_fee = MoomooFeeModel.calculate_order_fee(490.0, 6, "BUY")["total_fee"]
        expected_total_fees = round(entry_fee + cov1_fee + cov2_fee, 2)

        self.assertEqual(len(res["trades"]), 2)
        self.assertEqual(res["summary"]["total_fees"], expected_total_fees)
        self.assertEqual(retro["est_fees"], expected_total_fees)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_bva_dynamic_estimated_fee_override_parity(self):
        """Explicit DB estimated_fee overrides propagate identically to closed-trades and retrospective."""
        self._insert_order("C1", "O1", "US.META", "BUY", 10, 500.0, "2026-12-28T15:00:00+00:00", estimated_fee=2.75)
        self._insert_order("C2", "O2", "US.META", "SELL", 5, 510.0, "2026-12-28T16:00:00+00:00", estimated_fee=3.10)
        self._insert_order("C3", "O3", "US.META", "SELL", 5, 512.0, "2026-12-28T17:00:00+00:00", estimated_fee=3.20)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        expected_total_fees = round(2.75 + 3.10 + 3.20, 2)

        self.assertEqual(res["summary"]["total_fees"], expected_total_fees)
        self.assertEqual(retro["est_fees"], expected_total_fees)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_bva_flip_order_long_to_short_and_cover(self):
        """Flip SELL 10 (closes 6 LONG + opens 4 SHORT) then BUY 4 matches retrospective with zero double-count."""
        self._insert_order("C1", "O1", "US.SPY", "BUY", 6, 400.0, "2026-12-28T15:00:00+00:00", estimated_fee=2.00)
        self._insert_order("C2", "O2", "US.SPY", "SELL", 10, 405.0, "2026-12-28T16:00:00+00:00", estimated_fee=3.00)
        self._insert_order("C3", "O3", "US.SPY", "BUY", 4, 402.0, "2026-12-28T17:00:00+00:00", estimated_fee=1.50)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        # Trade 1 (LONG close): 2.00 (entry BUY 6) + 3.00 * (6/10) = 1.80 -> 3.80
        # Trade 2 (SHORT cover): 3.00 * (4/10) = 1.20 (pro-rated SHORT lot) + 1.50 (cover BUY 4) -> 2.70
        # Exact total order fees = 2.00 + 3.00 + 1.50 = 6.50
        self.assertEqual(len(res["trades"]), 2)
        self.assertEqual(res["summary"]["total_fees"], 6.50)
        self.assertEqual(retro["est_fees"], 6.50)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_bva_zero_price_entry_explicit_estimated_fee_parity(self):
        """Zero-price entry with explicit estimated_fee > 0 is preserved in both closed-trades and retrospective."""
        self._insert_order("C1", "O1", "US.INTC", "BUY", 10, 0.0, "2026-12-28T15:00:00+00:00", estimated_fee=1.99)
        self._insert_order("C2", "O2", "US.INTC", "SELL", 10, 10.0, "2026-12-28T16:00:00+00:00", estimated_fee=2.00)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        self.assertEqual(res["summary"]["total_fees"], 3.99)
        self.assertEqual(retro["est_fees"], 3.99)

    def test_bva_resolve_order_fee_clamps_negative_and_handles_nan_qty(self):
        """_resolve_order_fee falls back on negative/empty/bad estimated_fee and handles NaN/inf/bool qty."""
        from bridge.src.retrospective import _resolve_order_fee, _resolve_order_qty
        self.assertEqual(
            _resolve_order_fee({"estimated_fee": -5.0, "order_side": "BUY", "quantity": 100, "entry_price": 10.0}),
            MoomooFeeModel.calculate_order_fee(10.0, 100, "BUY")["total_fee"],
        )
        self.assertEqual(_resolve_order_fee({"estimated_fee": -2.0}), 0.0)
        self.assertEqual(
            _resolve_order_fee({"estimated_fee": "", "order_side": "BUY", "quantity": 10, "entry_price": 100.0}),
            MoomooFeeModel.calculate_order_fee(100.0, 10, "BUY")["total_fee"],
        )
        self.assertEqual(
            _resolve_order_fee({"estimated_fee": None, "quantity": float("nan"), "dealt_qty": float("inf"), "entry_price": 10.0}),
            0.0,
        )
        self.assertEqual(
            _resolve_order_fee({"estimated_fee": None, "quantity": "abc", "dealt_qty": "10.5", "entry_price": 10.0}),
            MoomooFeeModel.calculate_order_fee(10.0, 10, "BUY")["total_fee"],
        )
        self.assertEqual(_resolve_order_qty({"dealt_qty": True, "quantity": 10}), 10)
        self.assertEqual(_resolve_order_qty({"dealt_qty": -5, "quantity": 10}), 10)

    def test_bva_shared_exit_order_pro_rates_full_fee_in_retrospective(self):
        """2 trades sharing 1 exit order_id must charge 100% of the exit order fee (not drop 60%)."""
        from bridge.src.retrospective import build_session_retrospective
        orders = [
            {"order_id": "B1", "symbol": "US.XYZ", "order_side": "BUY", "quantity": 40, "dealt_qty": 40, "entry_price": 10.0, "estimated_fee": 1.00, "status": "FILLED", "created_at": "2026-12-28T15:00:00+00:00"},
            {"order_id": "B2", "symbol": "US.XYZ", "order_side": "BUY", "quantity": 60, "dealt_qty": 60, "entry_price": 10.0, "estimated_fee": 1.00, "status": "FILLED", "created_at": "2026-12-28T15:30:00+00:00"},
            {"order_id": "S1", "symbol": "US.XYZ", "order_side": "SELL", "quantity": 100, "dealt_qty": 100, "entry_price": 11.0, "estimated_fee": 2.00, "status": "FILLED", "created_at": "2026-12-28T16:00:00+00:00"},
        ]
        closed_trades = [
            {"symbol": "US.XYZ", "quantity": 40, "total_cost": 400.0, "sell_price": 11.0, "realized_pnl_usd": 40.0, "entry_order_id": "B1", "entry_lot_allocations": [{"order_id": "B1", "qty": 40}], "exit_order_id": "S1", "exit_date": "2026-12-28T16:00:00+00:00"},
            {"symbol": "US.XYZ", "quantity": 60, "total_cost": 600.0, "sell_price": 11.0, "realized_pnl_usd": 60.0, "entry_order_id": "B2", "entry_lot_allocations": [{"order_id": "B2", "qty": 60}], "exit_order_id": "S1", "exit_date": "2026-12-28T16:00:00+00:00"},
        ]
        retro = build_session_retrospective("2026-12-28", orders=orders, closed_trades=closed_trades, cycles=[])
        self.assertEqual(retro["est_fees"], 4.00)

    def test_bva_partial_fill_flip_order_uses_dealt_qty_for_fifo(self):
        """Partial-fill flip BUY (qty=100, dealt_qty=40) covering SHORT 30 opens LONG 10 (not phantom 70)."""
        self._insert_order("CS1", "S1", "US.PLTR", "SELL", 30, 10.0, "2026-12-28T15:00:00+00:00", dealt_qty=30, estimated_fee=1.99)
        self._insert_order("CB1", "B1", "US.PLTR", "BUY", 100, 9.0, "2026-12-28T16:00:00+00:00", dealt_qty=40, estimated_fee=2.00)
        self._insert_order("CS2", "S2", "US.PLTR", "SELL", 10, 11.0, "2026-12-28T17:00:00+00:00", dealt_qty=10, estimated_fee=1.99)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        # Trade 1 (SHORT cover 30): 1.99 + 1.50 = 3.49
        # Trade 2 (LONG close 10): 0.50 + 1.99 = 2.49
        # Total = 5.98
        self.assertEqual(len(res["trades"]), 2)
        self.assertEqual(res["summary"]["total_fees"], 5.98)
        self.assertEqual(retro["est_fees"], 5.98)

    def test_bva_cross_day_legacy_multi_entry_flip_no_double_count(self):
        """Legacy multi-entry trade on Day 2 deducts prior-day flip exit fee charged on Day 1."""
        from bridge.src.retrospective import build_session_retrospective
        orders = [
            {"order_id": "S1", "symbol": "US.ARM", "order_side": "SELL", "quantity": 50, "dealt_qty": 50, "entry_price": 100.0, "estimated_fee": 2.00, "status": "FILLED", "created_at": "2026-12-28T15:00:00+00:00"},
            {"order_id": "B1", "symbol": "US.ARM", "order_side": "BUY", "quantity": 100, "dealt_qty": 100, "entry_price": 98.0, "estimated_fee": 4.00, "status": "FILLED", "created_at": "2026-12-28T16:00:00+00:00"},
            {"order_id": "B2", "symbol": "US.ARM", "order_side": "BUY", "quantity": 50, "dealt_qty": 50, "entry_price": 99.0, "estimated_fee": 2.00, "status": "FILLED", "created_at": "2026-12-29T15:00:00+00:00"},
            {"order_id": "S2", "symbol": "US.ARM", "order_side": "SELL", "quantity": 100, "dealt_qty": 100, "entry_price": 105.0, "estimated_fee": 2.00, "status": "FILLED", "created_at": "2026-12-29T16:00:00+00:00"},
        ]
        closed_trades = [
            {"symbol": "US.ARM", "quantity": 50, "total_cost": 5000.0, "sell_price": 100.0, "realized_pnl_usd": 100.0, "entry_order_id": "S1", "exit_order_id": "B1", "exit_date": "2026-12-28T16:00:00+00:00"},
            {"symbol": "US.ARM", "quantity": 100, "total_cost": 9850.0, "sell_price": 105.0, "realized_pnl_usd": 650.0, "entry_order_id": "B1, B2", "exit_order_id": "S2", "exit_date": "2026-12-29T16:00:00+00:00"},
        ]
        retro_d2 = build_session_retrospective("2026-12-29", orders=orders, closed_trades=closed_trades, cycles=[])
        # Remaining B1 fee (2.00) + B2 fee (2.00) + S2 fee (2.00) = 6.00 (NOT 8.00)
        self.assertEqual(retro_d2["est_fees"], 6.00)

    def test_bva_three_equal_one_share_exits_exact_cent_flush(self):
        """BUY 3 ($1.00 fee) exited as 1+1+1 ($1.00 each) flushes residual $0.34 on final exit -> exact $4.00."""
        self._insert_order("C1", "O1", "US.MU", "BUY", 3, 10.0, "2026-12-28T15:00:00+00:00", estimated_fee=1.00)
        self._insert_order("C2", "O2", "US.MU", "SELL", 1, 12.0, "2026-12-28T16:00:00+00:00", estimated_fee=1.00)
        self._insert_order("C3", "O3", "US.MU", "SELL", 1, 12.0, "2026-12-28T16:30:00+00:00", estimated_fee=1.00)
        self._insert_order("C4", "O4", "US.MU", "SELL", 1, 12.0, "2026-12-28T17:00:00+00:00", estimated_fee=1.00)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        self.assertEqual(res["summary"]["total_fees"], 4.00)
        self.assertEqual(retro["est_fees"], 4.00)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_bva_odd_cent_flip_order_conserves_cents(self):
        """Odd-cent 50/50 flip (SELL 6 with $1.01 fee closing 3 LONG + opening 3 SHORT) conserves exact $1.01."""
        self._insert_order("C1", "O1", "US.IWM", "BUY", 3, 200.0, "2026-12-28T15:00:00+00:00", estimated_fee=1.00)
        self._insert_order("C2", "O2", "US.IWM", "SELL", 6, 205.0, "2026-12-28T16:00:00+00:00", estimated_fee=1.01)
        self._insert_order("C3", "O3", "US.IWM", "BUY", 3, 202.0, "2026-12-28T17:00:00+00:00", estimated_fee=1.00)

        res = self.pipeline.get_closed_trades(page=1, limit=100)
        retro = self._build_retro("2026-12-28")
        # Exact total order fees = 1.00 + 1.01 + 1.00 = 3.01 (NOT 3.02)
        self.assertEqual(res["summary"]["total_fees"], 3.01)
        self.assertEqual(retro["est_fees"], 3.01)
        self.assertEqual(res["summary"]["total_net_realized_pnl"], retro["net_pnl"])

    def test_e2e_api_closed_trades_matches_retrospective_endpoint(self):
        """E2E: /api/v1/agents/closed-trades and /api/v1/agents/retrospectives/{date} match."""
        self._insert_order("C1", "O1", "US.NVDA", "BUY", 10, 100.0, "2026-12-28T15:00:00+00:00")
        self._insert_order("C2", "O2", "US.NVDA", "SELL", 5, 106.0, "2026-12-28T16:00:00+00:00")
        self._insert_order("C3", "O3", "US.NVDA", "SELL", 5, 109.0, "2026-12-28T17:00:00+00:00")

        from bridge.src.routes import agents as agents_route
        orig_getter = agents_route.get_agent_pipeline
        agents_route.get_agent_pipeline = lambda: self.pipeline
        try:
            client = TestClient(app)
            ct_resp = client.get("/api/v1/agents/closed-trades?page=1&limit=100")
            self.assertEqual(ct_resp.status_code, 200)
            ct_data = ct_resp.json()

            gen_resp = client.post("/api/v1/agents/retrospectives/generate", json={"trade_date": "2026-12-28"})
            self.assertEqual(gen_resp.status_code, 200)
            ret_resp = client.get("/api/v1/agents/retrospectives/2026-12-28")
            self.assertEqual(ret_resp.status_code, 200)
            ret_data = ret_resp.json()

            self.assertEqual(ct_data["summary"]["total_gross_realized_pnl"], ret_data["gross_pnl"])
            self.assertEqual(ct_data["summary"]["total_fees"], ret_data["est_fees"])
            self.assertEqual(ct_data["summary"]["total_net_realized_pnl"], ret_data["net_pnl"])
        finally:
            agents_route.get_agent_pipeline = orig_getter


if __name__ == "__main__":
    unittest.main()
