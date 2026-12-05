"""
Unit, Regression & Boundary Value Analysis (BVA) Test Suite for
Closed Trades Market Price Snapshot (HOM-511).

Covers:
- Regression: get_closed_trades() returns buy_market_price and sell_market_price
- Single BUY lot + SELL with valid positive market_price
- Multiple BUY lots with different market_price values (weighted average across matched FIFO qty)
- Partial missing market_price across multiple BUY lots (weights only valid > 0 lots)
- Legacy orders with market_price = None, 0, or negative -> returns None
- last_known_buy_by_sym fallback when active BUY queue is depleted
- Initial-position SELL with no prior BUY -> buy_market_price = None, sell_market_price preserved
- FastAPI /agents/closed-trades endpoint exposes buy_market_price and sell_market_price
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.routes.agents import router
from bridge.src.security import authenticate_request

app = FastAPI()
app.include_router(router)
app.dependency_overrides[authenticate_request] = lambda: "test-user"


class TestClosedTradesMarketPriceBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_closed_trades_mkt_price.sqlite"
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
        market_price=None,
        status: str = "FILLED",
    ):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OK', 'DAY', 'DAY', 'AGENT_PIPELINE', ?)
                """,
                (
                    client_order_id,
                    order_id,
                    f"CYC_{order_id}",
                    symbol,
                    side,
                    qty,
                    price,
                    market_price,
                    round(price * 0.95, 2),
                    round(price * 1.10, 2),
                    status,
                    status,
                    created_at,
                ),
            )
            conn.commit()

    def test_single_round_trip_returns_buy_and_sell_market_price(self):
        self._insert_order("C1", "O1", "US.AAPL", "BUY", 10, 150.25, "2026-12-01 10:00:00", market_price=150.10)
        self._insert_order("C2", "O2", "US.AAPL", "SELL", 10, 155.40, "2026-12-01 11:00:00", market_price=155.55)

        res = self.pipeline.get_closed_trades()
        self.assertEqual(len(res["trades"]), 1)
        trade = res["trades"][0]
        self.assertEqual(trade["buy_price"], 150.25)
        self.assertEqual(trade["buy_market_price"], 150.10)
        self.assertEqual(trade["sell_price"], 155.40)
        self.assertEqual(trade["sell_market_price"], 155.55)

    def test_multiple_buy_lots_weighted_buy_market_price(self):
        # Lot 1: 10 shares @ market_price 100.00
        # Lot 2: 30 shares @ market_price 120.00
        # Sell 40 shares -> weighted buy_market_price = (10*100 + 30*120) / 40 = 4600 / 40 = 115.00
        self._insert_order("C1", "O1", "US.NVDA", "BUY", 10, 100.50, "2026-12-01 09:00:00", market_price=100.00)
        self._insert_order("C2", "O2", "US.NVDA", "BUY", 30, 120.50, "2026-12-01 09:30:00", market_price=120.00)
        self._insert_order("C3", "O3", "US.NVDA", "SELL", 40, 130.00, "2026-12-01 11:00:00", market_price=130.25)

        res = self.pipeline.get_closed_trades()
        self.assertEqual(len(res["trades"]), 1)
        trade = res["trades"][0]
        self.assertEqual(trade["buy_market_price"], 115.00)
        self.assertEqual(trade["sell_market_price"], 130.25)

    def test_partial_missing_buy_lot_market_price_weights_valid_lots_only(self):
        # Lot 1: 10 shares @ market_price None (legacy)
        # Lot 2: 20 shares @ market_price 200.50
        # Sell 30 shares -> only valid lot contributes -> 200.50
        self._insert_order("C1", "O1", "US.MSFT", "BUY", 10, 195.00, "2026-12-01 09:00:00", market_price=None)
        self._insert_order("C2", "O2", "US.MSFT", "BUY", 20, 200.00, "2026-12-01 09:30:00", market_price=200.50)
        self._insert_order("C3", "O3", "US.MSFT", "SELL", 30, 210.00, "2026-12-01 11:00:00", market_price=209.85)

        res = self.pipeline.get_closed_trades()
        trade = res["trades"][0]
        self.assertEqual(trade["buy_market_price"], 200.50)
        self.assertEqual(trade["sell_market_price"], 209.85)

    def test_bva_legacy_none_zero_negative_market_price_returns_none(self):
        self._insert_order("C1", "O1", "US.AMD", "BUY", 10, 100.0, "2026-12-01 09:00:00", market_price=None)
        self._insert_order("C2", "O2", "US.AMD", "SELL", 10, 105.0, "2026-12-01 10:00:00", market_price=0.0)

        self._insert_order("C3", "O3", "US.TSLA", "BUY", 5, 200.0, "2026-12-01 09:00:00", market_price=-5.0)
        self._insert_order("C4", "O4", "US.TSLA", "SELL", 5, 210.0, "2026-12-01 10:00:00", market_price=None)

        res = self.pipeline.get_closed_trades()
        by_sym = {t["symbol"]: t for t in res["trades"]}
        self.assertIsNone(by_sym["US.AMD"]["buy_market_price"])
        self.assertIsNone(by_sym["US.AMD"]["sell_market_price"])
        self.assertIsNone(by_sym["US.TSLA"]["buy_market_price"])
        self.assertIsNone(by_sym["US.TSLA"]["sell_market_price"])

    def test_last_known_buy_fallback_and_initial_position_sell(self):
        # 1. Buy 10 @ mkt 50.25, Sell 10 (depletes queue), then Sell 5 more (hits last_known_buy_by_sym)
        self._insert_order("C1", "O1", "US.PLTR", "BUY", 10, 50.0, "2026-12-01 09:00:00", market_price=50.25)
        self._insert_order("C2", "O2", "US.PLTR", "SELL", 10, 55.0, "2026-12-01 10:00:00", market_price=55.10)
        self._insert_order("C3", "O3", "US.PLTR", "SELL", 5, 56.0, "2026-12-01 11:00:00", market_price=56.20)

        # 2. Initial position SELL with no prior BUY
        self._insert_order("C4", "O4", "US.META", "SELL", 5, 500.0, "2026-12-01 12:00:00", market_price=500.75)

        res = self.pipeline.get_closed_trades()
        pltr_trades = [t for t in res["trades"] if t["symbol"] == "US.PLTR"]
        self.assertEqual(len(pltr_trades), 2)
        # Latest first (O3)
        self.assertEqual(pltr_trades[0]["buy_market_price"], 50.25)
        self.assertEqual(pltr_trades[0]["sell_market_price"], 56.20)

        meta_trade = next(t for t in res["trades"] if t["symbol"] == "US.META")
        self.assertIsNone(meta_trade["buy_market_price"])
        self.assertEqual(meta_trade["sell_market_price"], 500.75)

    def test_api_endpoint_returns_buy_and_sell_market_price(self):
        self._insert_order("C1", "O1", "US.AAPL", "BUY", 10, 180.0, "2026-12-01 09:00:00", market_price=179.95)
        self._insert_order("C2", "O2", "US.AAPL", "SELL", 10, 185.0, "2026-12-01 10:00:00", market_price=185.15)

        from bridge.src.routes import agents as agents_route
        orig_getter = agents_route.get_agent_pipeline
        agents_route.get_agent_pipeline = lambda: self.pipeline
        try:
            client = TestClient(app)
            resp = client.get("/api/v1/agents/closed-trades?page=1&limit=10")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(len(data["trades"]), 1)
            self.assertEqual(data["trades"][0]["buy_market_price"], 179.95)
            self.assertEqual(data["trades"][0]["sell_market_price"], 185.15)
        finally:
            agents_route.get_agent_pipeline = orig_getter


if __name__ == "__main__":
    unittest.main()
