import os
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.hard_rules import HardRulesEngine

NY_TZ = ZoneInfo("America/New_York")


class MockMoomooClient:
    def __init__(self, positions=None, quotes=None, quote_error=None):
        self._positions = positions or []
        self._quotes = quotes or {}
        self._quote_error = quote_error
        self._orders = []
        self.quote_calls = []
        self.trd_env = "SIMULATE"

    def is_connected(self):
        return True

    def get_connection_status(self):
        return "CONNECTED"

    def query_positions(self):
        return list(self._positions)

    def query_orders(self):
        return list(self._orders)

    def get_account_equity(self):
        return 100000.0

    def get_stock_quote(self, symbol):
        self.quote_calls.append(symbol)
        if self._quote_error is not None:
            raise self._quote_error
        return self._quotes.get(symbol)

    def submit_order(self, order_dict):
        order_id = f"MOCK-ORD-{len(self._orders) + 1}"
        record = dict(order_dict)
        record["order_id"] = order_id
        record["status"] = "SUBMITTED"
        self._orders.append(record)
        return {
            "status": "SUBMITTED",
            "order_id": order_id,
            "message": "Order accepted by mock OpenD",
        }

    def get_cur_kline_with_sub(self, symbol, num=30, ktype="K_5M", **kwargs):
        return []

    def get_news_for_symbol(self, symbol):
        return []


class TestEarlyExitLivePriceBVA(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="hom445_test_")
        self.db_path = Path(self.test_dir) / "test_trading.db"
        self.rules_db_path = Path(self.test_dir) / "test_rules.db"
        self.hard_rules = HardRulesEngine(db_path=self.rules_db_path)
        self.client = MockMoomooClient()
        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.client,
        )
        self.pipeline.hard_rules_engine = self.hard_rules
        self.pipeline.trading_mode = "DAY"

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _seed_held_position(self, symbol="US.NVDA", qty=10, cost_price=135.34, nominal_price=148.25, quote_price=148.25):
        self.client._positions = [
            {
                "code": symbol,
                "qty": qty,
                "cost_price": cost_price,
                "nominal_price": nominal_price,
            }
        ]
        if quote_price is not None:
            self.client._quotes[symbol] = {"cur_price": quote_price, "price": quote_price}

    def test_regression_l2_early_exit_uses_live_market_price_not_cost_price(self):
        """
        Regression (HOM-445): Held position with cost_price=135.34 and nominal_price=148.25
        must execute L2_EARLY_EXIT SELL at live quote/nominal price (148.25), not 135.34.
        """
        self._seed_held_position(
            symbol="US.NVDA",
            qty=10,
            cost_price=135.34,
            nominal_price=148.25,
            quote_price=148.25,
        )
        now_ny = datetime(2026, 11, 22, 10, 30, tzinfo=NY_TZ)

        with patch.object(self.pipeline, "get_pause_buying_status", return_value=True), \
             patch.object(self.pipeline, "load_watchlist_candidates", return_value=[]), \
             patch.object(self.pipeline, "evaluate_tariq_technical", return_value={"passed": True, "score": 60, "rationale": "ok"}), \
             patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"passed": False, "score": 25, "rationale": "threat detected"}), \
             patch.object(self.pipeline, "evaluate_haziq_synthesis", return_value={
                 "passed": False,
                 "score": 40,
                 "held_action": "EXIT_REQUEST",
                 "rationale": "Early threat exit triggered",
             }):
            result = self.pipeline._execute_simulation_cycle_body(
                candidates=None,
                mock_market_window=True,
                force_simulation=True,
                wake_agents=False,
                include_active_positions=True,
            )

        self.assertEqual(result["summary"]["orders_placed"], 1)
        self.assertEqual(len(self.client._orders), 1)
        submitted = self.client._orders[0]
        self.assertEqual(submitted["order_side"], "SELL")
        self.assertEqual(submitted["entry_price"], 148.25)
        self.assertIn("US.NVDA", self.client.quote_calls)

        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT order_side, entry_price, source FROM paper_orders WHERE symbol = ? AND order_side = 'SELL'",
                ("US.NVDA",),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(float(row["entry_price"]), 148.25)
        self.assertEqual(row["source"], "AGENT_EARLY_EXIT")

    def test_l2_early_exit_fetches_fresh_quote_when_quote_differs_from_nominal(self):
        """
        L2_EARLY_EXIT passes exit_price=None so execute_position_exit fetches fresh quote (149.10)
        instead of using stale position snapshot nominal_price (148.25) or cost_price (135.34).
        """
        self._seed_held_position(
            symbol="US.NVDA",
            qty=10,
            cost_price=135.34,
            nominal_price=148.25,
            quote_price=149.10,
        )
        now_ny = datetime(2026, 11, 22, 10, 30, tzinfo=NY_TZ)

        with patch.object(self.pipeline, "get_pause_buying_status", return_value=True), \
             patch.object(self.pipeline, "load_watchlist_candidates", return_value=[]), \
             patch.object(self.pipeline, "evaluate_tariq_technical", return_value={"passed": True, "score": 60, "rationale": "ok"}), \
             patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"passed": False, "score": 20, "rationale": "threat"}), \
             patch.object(self.pipeline, "evaluate_haziq_synthesis", return_value={
                 "passed": False,
                 "score": 35,
                 "held_action": "EXIT_REQUEST",
                 "rationale": "Exit at live quote",
             }):
            result = self.pipeline._execute_simulation_cycle_body(
                candidates=None,
                mock_market_window=True,
                force_simulation=True,
                wake_agents=False,
                include_active_positions=True,
            )

        self.assertEqual(result["orders"][0]["entry_price"], 149.10)
        self.assertEqual(self.client._orders[0]["entry_price"], 149.10)

    def test_bva_execute_position_exit_quote_failure_falls_back_to_nominal_then_cost(self):
        """
        BVA: When exit_price=None and get_stock_quote raises or returns None,
        execute_position_exit falls back to nominal_price (>0) before cost_price.
        When nominal_price is 0 or None, it falls back to cost_price.
        """
        # Case 1: get_stock_quote raises, nominal_price > 0 -> uses nominal_price (148.25)
        self._seed_held_position(symbol="US.AAPL", qty=5, cost_price=135.34, nominal_price=148.25, quote_price=None)
        self.client._quote_error = RuntimeError("Quote timeout")
        res1 = self.pipeline.execute_position_exit(symbol="US.AAPL", quantity=5, reason="AGENT_EARLY_EXIT", exit_price=None)
        self.assertTrue(res1["success"])
        self.assertEqual(res1["exit_price"], 148.25)

        # Case 2: get_stock_quote returns None, nominal_price == 0 -> uses cost_price (135.34)
        self._seed_held_position(symbol="US.MSFT", qty=5, cost_price=135.34, nominal_price=0.0, quote_price=None)
        self.client._quote_error = None
        res2 = self.pipeline.execute_position_exit(symbol="US.MSFT", quantity=5, reason="AGENT_EARLY_EXIT", exit_price=None)
        self.assertTrue(res2["success"])
        self.assertEqual(res2["exit_price"], 135.34)

        # Case 3: nominal_price is None -> uses cost_price (135.34)
        self.client._positions = [{"code": "US.GOOG", "qty": 5, "cost_price": 135.34, "nominal_price": None}]
        res3 = self.pipeline.execute_position_exit(symbol="US.GOOG", quantity=5, reason="AGENT_EARLY_EXIT", exit_price=None)
        self.assertTrue(res3["success"])
        self.assertEqual(res3["exit_price"], 135.34)

    def test_bva_held_candidate_price_when_buying_active_and_paused(self):
        """
        BVA: Verify held candidate 'price' uses nominal_price (>0) in both
        is_buying_paused=True and is_buying_paused=False (include_active_positions=True),
        and watchlist candidate with missing/<=0 price falls back to nominal_price then cost_price.
        """
        self.client._positions = [
            {"code": "US.NVDA", "qty": 10, "cost_price": 135.34, "nominal_price": 148.25},
            {"code": "US.AMD", "qty": 5, "cost_price": 120.00, "nominal_price": 0.0},
        ]
        self.client._quotes = {
            "US.NVDA": {"cur_price": 148.25, "price": 148.25},
            "US.AMD": {"cur_price": 120.00, "price": 120.00},
        }
        now_ny = datetime(2026, 11, 22, 10, 30, tzinfo=NY_TZ)

        captured_prices = {}

        def capture_tariq(cand, trading_mode="PAPER"):
            captured_prices[cand["symbol"]] = cand.get("price")
            return {"passed": True, "score": 70, "rationale": "ok"}

        # Branch A: is_buying_paused=True
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=True), \
             patch.object(self.pipeline, "load_watchlist_candidates", return_value=[]), \
             patch.object(self.pipeline, "evaluate_tariq_technical", side_effect=capture_tariq), \
             patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"passed": True, "score": 70, "rationale": "ok"}), \
             patch.object(self.pipeline, "evaluate_haziq_synthesis", return_value={"passed": True, "score": 70, "held_action": "HOLD", "rationale": "ok"}):
            self.pipeline._execute_simulation_cycle_body(
                candidates=None,
                mock_market_window=True,
                force_simulation=True,
                wake_agents=False,
                include_active_positions=True,
            )

        self.assertEqual(captured_prices["US.NVDA"], 148.25)
        self.assertEqual(captured_prices["US.AMD"], 120.00)

        # Branch B: is_buying_paused=False, US.NVDA in watchlist with price=0, US.AMD monitoring-only
        captured_prices.clear()
        watchlist = [{"symbol": "US.NVDA", "price": 0.0}]
        with patch.object(self.pipeline, "get_pause_buying_status", return_value=False), \
             patch.object(self.pipeline, "load_watchlist_candidates", return_value=watchlist), \
             patch.object(self.pipeline, "evaluate_tariq_technical", side_effect=capture_tariq), \
             patch.object(self.pipeline, "evaluate_nawwar_sentiment", return_value={"passed": True, "score": 70, "rationale": "ok"}), \
             patch.object(self.pipeline, "evaluate_haziq_synthesis", return_value={"passed": True, "score": 70, "held_action": "HOLD", "rationale": "ok"}), \
             patch.object(self.pipeline, "evaluate_danial_compliance", return_value={"passed": False, "rejection_reason": "test", "client_order_id": "C1"}):
            self.pipeline._execute_simulation_cycle_body(
                candidates=None,
                mock_market_window=True,
                force_simulation=True,
                wake_agents=False,
                include_active_positions=True,
            )

        self.assertEqual(captured_prices["US.NVDA"], 148.25)
        self.assertEqual(captured_prices["US.AMD"], 120.00)

    def test_evaluate_exit_sentinel_uses_nominal_price_fallback_when_quote_fails(self):
        """
        Audit check: evaluate_exit_sentinel initializes current_price from nominal_price (>0)
        before cost_price when quote lookup fails.
        """
        self._seed_held_position(symbol="US.TSLA", qty=10, cost_price=200.0, nominal_price=250.0, quote_price=None)
        self.client._quote_error = RuntimeError("Quote unavailable")
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("BUY-1", "ORD-1", "CYC-1", "US.TSLA", "BUY", 10, 200.0, 190.0, 240.0, "FILLED", "CONNECTED", "buy", "DAY", "PAPER", "TEST", "2026-11-22T10:00:00Z"),
            )
            conn.commit()

        exits = self.pipeline.evaluate_exit_sentinel()
        self.assertEqual(len(exits), 1)
        self.assertEqual(exits[0]["reason"], "EXIT_SENTINEL_TP1")
        self.assertEqual(exits[0]["exit_price"], 250.0)


if __name__ == "__main__":
    unittest.main()
