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
        self.pipeline.reconcile_positions_with_orders = lambda: {"reconciled": False}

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
    ):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OK', 'DAY', 'DAY', 'AGENT_PIPELINE', ?)
                """,
                (
                    client_order_id,
                    order_id,
                    f"CYC_{order_id}",
                    symbol,
                    side,
                    qty,
                    price,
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
        # Initial position sell without prior BUY lot -> buy_price is None
        self._insert_order("C1", "O1", "US.AAPL", "SELL", 10, 150.0, "2026-12-01 10:00:00")

        res = self.pipeline.get_closed_trades()
        trade = res["trades"][0]
        expected_sell_fee = MoomooFeeModel.calculate_order_fee(
            price=150.0, quantity=10, side="SELL"
        )["total_fee"]

        self.assertIsNone(trade["buy_price"])
        self.assertEqual(trade["realized_pnl_usd"], 0.0)
        self.assertEqual(trade["fees_usd"], expected_sell_fee)
        self.assertEqual(trade["net_realized_pnl_usd"], round(-expected_sell_fee, 2))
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


if __name__ == "__main__":
    unittest.main()
