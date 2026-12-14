"""
Regression, BVA, Branch Coverage, and E2E tests for HOM-838:
Skip delisted, suspended, non-tradable, and zero can_sell_qty positions
from SELL analysis and exit execution.
"""

import math
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import pydantic
except ImportError:
    class _MockBaseModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    mock_pydantic = MagicMock()
    mock_pydantic.BaseModel = _MockBaseModel
    mock_pydantic.Field = lambda *args, **kwargs: None
    sys.modules["pydantic"] = mock_pydantic

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.moomoo_client import MoomooClient, _evaluate_security_tradability


class _FakeSeries(dict):
    """Minimal pandas-Series-like row for testing DataFrame parsing."""
    pass


class _FakeDataFrame:
    def __init__(self, rows):
        self._rows = [_FakeSeries(r) for r in rows]

    @property
    def empty(self):
        return len(self._rows) == 0

    @property
    def iloc(self):
        return self._rows

    def iterrows(self):
        for idx, row in enumerate(self._rows):
            yield idx, row


class TestSkipDelistedZeroSellBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pipeline.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.get_market_status.return_value = {
            "category": "regular",
            "is_open": True,
            "is_tradable": True,
        }
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_positions.return_value = []
        self.mock_client.submit_order.return_value = {"order_id": "ORD-SELL-1", "status": "FILLED"}
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        self.tmp_dir.cleanup()

    def _insert_order(self, symbol, order_side, qty, entry_price, sl, tp, status="FILLED", trading_mode="SWING"):
        with self.pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"CID-{symbol}-{order_side}-{status}",
                f"OID-{symbol}-{order_side}-{status}",
                "CYCLE-1",
                symbol,
                order_side,
                qty,
                entry_price,
                sl,
                tp,
                status,
                "CONNECTED",
                f"Test {order_side}",
                "DAY",
                trading_mode,
                "AGENT_PIPELINE",
                datetime.now(timezone.utc).isoformat()
            ))
            conn.commit()

    # --- 1. MoomooClient tradability & parsing ---

    def test_evaluate_tradability_nan_safety_and_delisted_name_fallback(self):
        """NaN suspension/delisting flags must not trigger false non-tradable; (Delisted) name must trigger."""
        normal = _evaluate_security_tradability(
            sec_status=float("nan"),
            stock_status=None,
            suspension=float("nan"),
            delisting=float("nan"),
            stock_name="Apple Inc.",
        )
        self.assertFalse(normal["is_delisted"])
        self.assertFalse(normal["is_suspended"])
        self.assertTrue(normal["is_tradable"])

        delisted_by_name = _evaluate_security_tradability(
            sec_status=None,
            stock_status=None,
            suspension=0,
            delisting=0,
            stock_name="BOW (Delisted)",
        )
        self.assertTrue(delisted_by_name["is_delisted"])
        self.assertFalse(delisted_by_name["is_tradable"])
        self.assertEqual(delisted_by_name["sec_status"], "DELISTED")

        suspended_by_flag = _evaluate_security_tradability(
            sec_status="NORMAL",
            suspension=True,
            stock_name="Test Corp",
        )
        self.assertTrue(suspended_by_flag["is_suspended"])
        self.assertFalse(suspended_by_flag["is_tradable"])

    def test_moomoo_client_parse_positions_df_and_get_stock_quote_metadata(self):
        """_parse_positions_df and get_stock_quote attach tradability metadata and preserve can_sell_qty."""
        client = MoomooClient(host="127.0.0.1", port=11111)
        df_pos = _FakeDataFrame([
            {
                "position_id": "1",
                "code": "US.BOW",
                "stock_name": "BOW (Delisted)",
                "qty": 2,
                "can_sell_qty": 0,
                "cost_price": 38.0,
                "nominal_price": 0.0,
            },
            {
                "position_id": "2",
                "code": "US.AAPL",
                "stock_name": "Apple",
                "qty": 2,
                "can_sell_qty": 2,
                "cost_price": 180.0,
                "nominal_price": 190.0,
                "suspension": float("nan"),
            },
        ])
        parsed = client._parse_positions_df(df_pos)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["can_sell_qty"], 0)
        self.assertTrue(parsed[0]["is_delisted"])
        self.assertFalse(parsed[0]["is_tradable"])
        self.assertEqual(parsed[1]["can_sell_qty"], 2)
        self.assertFalse(parsed[1]["is_delisted"])
        self.assertTrue(parsed[1]["is_tradable"])

        fake_quote_ctx = MagicMock()
        fake_quote_ctx.get_market_snapshot.return_value = (
            0,  # RET_OK
            _FakeDataFrame([{
                "last_price": 38.5,
                "sec_status": "DELISTED",
                "stock_name": "BOW (Delisted)",
            }]),
        )
        client.get_quote_context = MagicMock(return_value=fake_quote_ctx)
        quote = client.get_stock_quote("US.BOW")
        self.assertTrue(quote["is_delisted"])
        self.assertFalse(quote["is_tradable"])
        self.assertEqual(quote["sec_status"], "DELISTED")

    # --- 2. Regression & BVA in execute_position_exit ---

    def test_execute_position_exit_rejects_delisted_us_bow_regression(self):
        """Regression (US.BOW): delisted + can_sell_qty=0 returns REJECTED without calling OpenD submit_order."""
        self.mock_client.query_positions.return_value = [{
            "code": "US.BOW",
            "stock_name": "BOW (Delisted)",
            "qty": 2,
            "can_sell_qty": 0,
            "cost_price": 38.0,
            "nominal_price": 38.0,
            "is_delisted": True,
            "is_tradable": False,
        }]
        res = self.pipeline.execute_position_exit(symbol="US.BOW", quantity=2, reason="EXIT_SENTINEL_SL")
        self.assertFalse(res["success"])
        self.assertEqual(res["status"], "REJECTED")
        self.mock_client.submit_order.assert_not_called()
        self.mock_client.get_stock_quote.assert_not_called()

    def test_execute_position_exit_bva_can_sell_qty(self):
        """BVA: can_sell_qty=0 -> REJECTED; can_sell_qty=1 with qty=2 -> capped to 1; can_sell_qty=2 -> full 2."""
        # BVA 0: can_sell_qty == 0 (tradable long) -> REJECTED
        self.mock_client.query_positions.return_value = [{
            "code": "US.NVDA",
            "stock_name": "NVIDIA",
            "qty": 2,
            "can_sell_qty": 0,
            "cost_price": 100.0,
            "nominal_price": 105.0,
            "is_delisted": False,
            "is_tradable": True,
        }]
        res0 = self.pipeline.execute_position_exit(symbol="US.NVDA", quantity=2, reason="EXIT_SENTINEL_TP1")
        self.assertFalse(res0["success"])
        self.assertEqual(res0["status"], "REJECTED")
        self.mock_client.submit_order.assert_not_called()

        # BVA 1: can_sell_qty == 1 with qty == 2 -> capped to 1
        self.mock_client.submit_order.reset_mock()
        self.mock_client.query_positions.return_value = [{
            "code": "US.NVDA",
            "stock_name": "NVIDIA",
            "qty": 2,
            "can_sell_qty": 1,
            "cost_price": 100.0,
            "nominal_price": 110.0,
            "is_delisted": False,
            "is_tradable": True,
        }]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 110.0, "is_tradable": True, "is_delisted": False}
        res1 = self.pipeline.execute_position_exit(symbol="US.NVDA", quantity=2, reason="EXIT_SENTINEL_TP1")
        self.assertTrue(res1["success"])
        self.assertEqual(res1["quantity"], 1)
        self.assertEqual(self.mock_client.submit_order.call_args[0][0]["quantity"], 1)

        # BVA 2: can_sell_qty == 2 with qty == 2 -> full 2
        self.mock_client.submit_order.reset_mock()
        self.mock_client.query_positions.return_value = [{
            "code": "US.AAPL",
            "stock_name": "Apple",
            "qty": 2,
            "can_sell_qty": 2,
            "cost_price": 180.0,
            "nominal_price": 190.0,
            "is_delisted": False,
            "is_tradable": True,
        }]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 190.0, "is_tradable": True, "is_delisted": False}
        res2 = self.pipeline.execute_position_exit(symbol="US.AAPL", quantity=2, reason="EXIT_SENTINEL_TP1")
        self.assertTrue(res2["success"])
        self.assertEqual(res2["quantity"], 2)

    def test_execute_position_exit_delisted_or_suspended_with_nonzero_can_sell_qty(self):
        """Branch: is_delisted/stock_name (Delisted)/suspension=True with can_sell_qty=2 -> REJECTED."""
        for label, pos in [
            ("delisted_flag", {"code": "US.X1", "qty": 2, "can_sell_qty": 2, "is_delisted": True}),
            ("delisted_name", {"code": "US.X2", "stock_name": "Foo (Delisted)", "qty": 2, "can_sell_qty": 2}),
            ("suspended", {"code": "US.X3", "qty": 2, "can_sell_qty": 2, "is_suspended": True}),
        ]:
            with self.subTest(label=label):
                self.mock_client.submit_order.reset_mock()
                self.mock_client.query_positions.return_value = [pos]
                res = self.pipeline.execute_position_exit(symbol=pos["code"], quantity=2, reason="EXIT_SENTINEL_SL")
                self.assertFalse(res["success"])
                self.assertEqual(res["status"], "REJECTED")
                self.mock_client.submit_order.assert_not_called()

    def test_execute_position_exit_short_with_zero_can_sell_qty_allows_buy_cover(self):
        """Branch: Short position (qty=-2, exit_side=BUY) with can_sell_qty=0 allows BUY cover if tradable."""
        self.mock_client.query_positions.return_value = [{
            "code": "US.MSFT",
            "stock_name": "Microsoft",
            "qty": -2,
            "can_sell_qty": 0,
            "cost_price": 420.0,
            "nominal_price": 400.0,
            "is_delisted": False,
            "is_tradable": True,
        }]
        self.mock_client.get_stock_quote.return_value = {"cur_price": 400.0, "is_tradable": True, "is_delisted": False}
        res = self.pipeline.execute_position_exit(symbol="US.MSFT", quantity=2, reason="EXIT_SENTINEL_TP1")
        self.assertTrue(res["success"])
        self.assertEqual(res["order_side"], "BUY")
        self.assertEqual(res["quantity"], 2)

    # --- 3. E2E Simulation Cycle + L4 Exit Sentinel ---

    def test_e2e_simulation_cycle_and_exit_sentinel_skip_bow_process_aapl(self):
        """
        E2E: Mock OpenD returns US.BOW (delisted, can_sell_qty=0) and US.AAPL (tradable, can_sell_qty=2).
        Verify US.BOW produces zero L1/L2/order calls while US.AAPL proceeds normally.
        """
        self._insert_order("US.BOW", "BUY", 2, entry_price=40.0, sl=38.0, tp=45.0, trading_mode="SWING")
        self._insert_order("US.AAPL", "BUY", 2, entry_price=180.0, sl=175.0, tp=195.0, trading_mode="SWING")

        self.mock_client.query_positions.return_value = [
            {
                "code": "US.BOW",
                "stock_name": "BOW (Delisted)",
                "qty": 2,
                "can_sell_qty": 0,
                "cost_price": 40.0,
                "nominal_price": 35.0,  # Below SL=38.0, would trigger SL if not skipped!
                "is_delisted": True,
                "is_tradable": False,
                "sec_status": "DELISTED",
            },
            {
                "code": "US.AAPL",
                "stock_name": "Apple",
                "qty": 2,
                "can_sell_qty": 2,
                "cost_price": 180.0,
                "nominal_price": 196.0,  # Above TP=195.0, should trigger TP1!
                "is_delisted": False,
                "is_tradable": True,
                "sec_status": "NORMAL",
            },
        ]
        self.mock_client.get_stock_quote.side_effect = lambda sym: (
            {"symbol": "US.AAPL", "cur_price": 196.0, "price": 196.0, "is_delisted": False, "is_tradable": True}
            if sym == "US.AAPL"
            else {"symbol": sym, "cur_price": 35.0, "price": 35.0, "is_delisted": True, "is_tradable": False}
        )

        # 1. Run simulation cycle (watchlist empty, monitoring active positions)
        self.pipeline.load_watchlist_candidates = MagicMock(return_value=[])
        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "DISPATCHED"},
            "l1_nawwar": {"status": "DISPATCHED"},
        }
        cycle_res = self.pipeline.dispatch_pipeline_cycle(
            include_active_positions=True,
            force_market_hours=True,
            wake_agents=True,
        )

        self.assertEqual(cycle_res["status"], "DISPATCHED_TO_PAPERCLIP")
        dispatched_candidates = self.pipeline.dispatcher.dispatch_l1_agents.call_args[0][0]
        dispatched_symbols = [c["symbol"] for c in dispatched_candidates]
        self.assertNotIn("US.BOW", dispatched_symbols)
        self.assertIn("US.AAPL", dispatched_symbols)

        # 2. Run L4 Exit Sentinel
        sentinel_res = self.pipeline.evaluate_portfolio_positions(
            mock_market_prices={"US.BOW": 35.0, "US.AAPL": 196.0}
        )
        exited_symbols = [e["symbol"] for e in sentinel_res]
        self.assertNotIn("US.BOW", exited_symbols)
        self.assertIn("US.AAPL", exited_symbols)
        submitted_syms = [call[0][0]["symbol"] for call in self.mock_client.submit_order.call_args_list]
        self.assertNotIn("US.BOW", submitted_syms)
        self.assertIn("US.AAPL", submitted_syms)


if __name__ == "__main__":
    unittest.main()
