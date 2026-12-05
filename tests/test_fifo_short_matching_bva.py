"""
Regression, Unit & Boundary Value Analysis (BVA) Test Suite for:
1. FIFO SHORT matching (SELL open -> BUY cover) in AgentPipeline._match_trades_and_enrich_orders()
2. Position flip (LONG -> SHORT and SHORT -> LONG) and partial close/cover
3. Non-FILLED order peek behavior without mutating queues
4. MoomooClient.query_positions() lock serialization, 2s TTL cache, and single retry
5. US papertrade stamp duty default (false)
"""

import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.moomoo_client import MoomooClient, RET_OK


class TestFifoShortMatchingBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_fifo_short.sqlite"
        mock_moomoo = MagicMock()
        mock_moomoo.is_connected.return_value = False
        mock_moomoo.query_positions.return_value = []
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=mock_moomoo)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _insert_order(
        self,
        order_id: str,
        symbol: str,
        order_side: str,
        quantity: int,
        entry_price: float,
        status: str = "FILLED",
        created_at: str = "2026-12-01T15:00:00+00:00",
    ):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, created_at, time_in_force, trading_mode, source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"CLI-{order_id}",
                    order_id,
                    "CYC-TEST",
                    symbol,
                    order_side,
                    quantity,
                    entry_price,
                    0.0,
                    0.0,
                    status,
                    "CONNECTED",
                    "OK",
                    created_at,
                    "DAY",
                    "DAY",
                    "AGENT_PIPELINE",
                ),
            )
            conn.commit()

    def test_regression_short_fifo_sell_then_buy_cover(self):
        """Regression (HOM-500): SELL 40 @ 485.38 then BUY 40 @ 448.54 must match as SHORT trade."""
        self._insert_order(
            "ORD-SELL-1", "US.MSFT", "SELL", 40, 485.38, "FILLED", "2026-12-01T15:00:00+00:00"
        )
        self._insert_order(
            "ORD-BUY-COVER-1", "US.MSFT", "BUY", 40, 448.54, "FILLED", "2026-12-02T15:30:00+00:00"
        )

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            enriched, closed = self.pipeline._match_trades_and_enrich_orders(conn)

        self.assertEqual(len(closed), 1, "SHORT round-trip must produce 1 closed trade")
        trade = closed[0]
        self.assertEqual(trade["side"], "SHORT")
        self.assertEqual(trade["symbol"], "US.MSFT")
        self.assertEqual(trade["quantity"], 40)
        self.assertEqual(trade["entry_order_id"], "ORD-SELL-1")
        self.assertEqual(trade["exit_order_id"], "ORD-BUY-COVER-1")
        self.assertAlmostEqual(trade["realized_pnl_usd"], round((485.38 - 448.54) * 40, 2), places=2)

        buy_entry = [o for o in enriched.values() if o["order_id"] == "ORD-BUY-COVER-1"][0]
        self.assertIsNotNone(buy_entry["realized_pnl_usd"])
        self.assertAlmostEqual(buy_entry["realized_pnl_usd"], 1473.60, places=2)

    def test_bva_short_partial_cover_fifo_order(self):
        """BVA: Multiple SHORT entries covered partially across two BUY orders in FIFO order."""
        self._insert_order("S1", "US.NVDA", "SELL", 60, 120.0, "FILLED", "2026-12-01T14:00:00+00:00")
        self._insert_order("S2", "US.NVDA", "SELL", 40, 110.0, "FILLED", "2026-12-01T14:10:00+00:00")
        self._insert_order("B1", "US.NVDA", "BUY", 80, 100.0, "FILLED", "2026-12-01T15:00:00+00:00")
        self._insert_order("B2", "US.NVDA", "BUY", 20, 105.0, "FILLED", "2026-12-01T16:00:00+00:00")

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            _, closed = self.pipeline._match_trades_and_enrich_orders(conn)

        self.assertEqual(len(closed), 2)
        # Latest exit first: B2 (20 from S2 @ 110 -> 105 = +100)
        self.assertEqual(closed[0]["exit_order_id"], "B2")
        self.assertEqual(closed[0]["side"], "SHORT")
        self.assertAlmostEqual(closed[0]["realized_pnl_usd"], 100.0, places=2)
        # B1: 60 @ 120 + 20 @ 110 = 9400 entry vs 80 @ 100 = 8000 cover -> +1400
        self.assertEqual(closed[1]["exit_order_id"], "B1")
        self.assertEqual(closed[1]["side"], "SHORT")
        self.assertAlmostEqual(closed[1]["realized_pnl_usd"], 1400.0, places=2)

    def test_bva_long_to_short_position_flip(self):
        """BVA: BUY 50 @ 100, SELL 80 @ 110 (closes 50 LONG, opens 30 SHORT), BUY 30 @ 105 (closes 30 SHORT)."""
        self._insert_order("L1", "US.AAPL", "BUY", 50, 100.0, "FILLED", "2026-12-01T14:00:00+00:00")
        self._insert_order("FLIP", "US.AAPL", "SELL", 80, 110.0, "FILLED", "2026-12-01T15:00:00+00:00")
        self._insert_order("COV", "US.AAPL", "BUY", 30, 105.0, "FILLED", "2026-12-01T16:00:00+00:00")

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            _, closed = self.pipeline._match_trades_and_enrich_orders(conn)

        self.assertEqual(len(closed), 2)
        self.assertEqual(closed[0]["side"], "SHORT")
        self.assertEqual(closed[0]["quantity"], 30)
        self.assertAlmostEqual(closed[0]["realized_pnl_usd"], 150.0, places=2)

        self.assertEqual(closed[1]["side"], "LONG")
        self.assertEqual(closed[1]["quantity"], 50)
        self.assertAlmostEqual(closed[1]["realized_pnl_usd"], 500.0, places=2)

    def test_bva_zero_qty_and_non_filled_short_cover(self):
        """BVA: Zero qty orders and CANCELLED BUY cover must not mutate sell_queues."""
        self._insert_order("S-OPEN", "US.TSLA", "SELL", 10, 300.0, "FILLED", "2026-12-01T14:00:00+00:00")
        self._insert_order("B-ZERO", "US.TSLA", "BUY", 0, 290.0, "FILLED", "2026-12-01T14:05:00+00:00")
        self._insert_order("B-CANC", "US.TSLA", "BUY", 10, 290.0, "CANCELLED", "2026-12-01T14:10:00+00:00")
        self._insert_order("B-FILL", "US.TSLA", "BUY", 10, 280.0, "FILLED", "2026-12-01T14:20:00+00:00")

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            _, closed = self.pipeline._match_trades_and_enrich_orders(conn)

        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["exit_order_id"], "B-FILL")
        self.assertAlmostEqual(closed[0]["realized_pnl_usd"], 200.0, places=2)

    def test_config_stamp_duty_default_false(self):
        """US papertrade stamp duty default must be False when env is unset."""
        self.assertFalse(BridgeConfig.MOOMOO_INCLUDE_STAMP_DUTY)

    def test_get_closed_trades_computes_today_realized_summary_in_ny_tz(self):
        """get_closed_trades() computes today_net_realized_pnl for trades closed on current NY trading day."""
        from datetime import datetime, timedelta, timezone
        from zoneinfo import ZoneInfo

        ny_tz = ZoneInfo("America/New_York")
        now_ny = datetime.now(ny_tz)
        today_iso = now_ny.astimezone(timezone.utc).isoformat()
        old_iso = (now_ny - timedelta(days=3)).astimezone(timezone.utc).isoformat()

        self._insert_order("ORD-OLD-BUY", "US.AAPL", "BUY", 10, 100.0, "FILLED", old_iso)
        self._insert_order("ORD-OLD-SELL", "US.AAPL", "SELL", 10, 105.0, "FILLED", old_iso)
        self._insert_order("ORD-TODAY-BUY", "US.MSFT", "BUY", 5, 400.0, "FILLED", today_iso)
        self._insert_order("ORD-TODAY-SELL", "US.MSFT", "SELL", 5, 410.0, "FILLED", today_iso)

        res = self.pipeline.get_closed_trades(page=1, limit=10)
        summary = res["summary"]
        self.assertEqual(summary["trade_count"], 2)
        self.assertEqual(summary["today_trade_count"], 1)
        self.assertEqual(summary["today_gross_realized_pnl"], 50.0)
        self.assertAlmostEqual(
            summary["today_net_realized_pnl"],
            round(50.0 - summary["today_fees"], 2),
            places=2,
        )


class _FakeDataFrame:
    def __init__(self, rows):
        self._rows = rows
        self.empty = len(rows) == 0

    def iterrows(self):
        for idx, row in enumerate(self._rows):
            yield idx, row


class TestMoomooQueryPositionsConcurrency(unittest.TestCase):
    def _make_client(self):
        client = MoomooClient.__new__(MoomooClient)
        client.lock = threading.RLock()
        client._connected = True
        client.trd_env = "SIMULATE"
        client._account_id = "3123530"
        client._last_positions = []
        client._last_positions_ts = 0.0
        client._positions_stale = False
        client._positions_stale_reason = None
        client._positions_cached_at = None
        client._positions_last_good_at = None
        client._positions_cache_ts = 0.0
        client._positions_cache_ttl = 2.0
        client._query_lock = threading.Lock()
        client._positions_inflight = False
        client._positions_cond = threading.Condition(client._query_lock)
        client._positions_flight_seq = 0
        client._consecutive_position_failures = 0
        client._last_reconnect_ts = 0.0
        client._reconnect_cooldown_sec = 5.0
        client._retry_max_attempts = 3
        client._retry_base_delay_sec = 0.01
        client._retry_jitter_sec = 0.0
        client._last_error = None
        return client

    def test_regression_query_positions_serialized_and_cached(self):
        """Concurrent query_positions() calls must serialize via self.lock and use 2s TTL cache."""
        client = self._make_client()
        in_flight = 0
        max_concurrent = 0
        call_count = 0
        state_lock = threading.Lock()

        df = _FakeDataFrame([
            {
                "position_id": "1",
                "code": "US.AAPL",
                "stock_name": "Apple",
                "qty": 10,
                "can_sell_qty": 10,
                "cost_price": 200.0,
                "nominal_price": 205.0,
                "pl_val": 50.0,
                "pl_ratio": 2.5,
            }
        ])

        def fake_query(**kwargs):
            nonlocal in_flight, max_concurrent, call_count
            with state_lock:
                in_flight += 1
                call_count += 1
                max_concurrent = max(max_concurrent, in_flight)
            time.sleep(0.05)
            with state_lock:
                in_flight -= 1
            return (RET_OK, df)

        mock_ctx = MagicMock()
        mock_ctx.position_list_query.side_effect = fake_query
        client.get_trade_context = MagicMock(return_value=mock_ctx)

        results = []
        threads = [threading.Thread(target=lambda: results.append(client.query_positions())) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(max_concurrent, 1, "OpenD position_list_query must never run concurrently")
        self.assertEqual(call_count, 1, "Subsequent calls within 2s TTL must hit cache")
        self.assertEqual(len(results), 4)
        self.assertEqual(results[0][0]["code"], "US.AAPL")

    def test_query_positions_single_retry_on_transient_error(self):
        """Transient non-OK ret_code triggers one retry after 0.15s before falling back."""
        client = self._make_client()
        df = _FakeDataFrame([
            {
                "position_id": "2",
                "code": "US.MSFT",
                "stock_name": "Microsoft",
                "qty": 5,
                "can_sell_qty": 5,
                "cost_price": 400.0,
                "nominal_price": 410.0,
                "pl_val": 50.0,
                "pl_ratio": 2.5,
            }
        ])
        mock_ctx = MagicMock()
        mock_ctx.position_list_query.side_effect = [(-1, None), (RET_OK, df)]
        client.get_trade_context = MagicMock(return_value=mock_ctx)

        res = client.query_positions()
        self.assertEqual(mock_ctx.position_list_query.call_count, 2)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["code"], "US.MSFT")

    def test_connect_uses_ttl_cache_and_force_bypass(self):
        """Repeated connect() calls within 15s TTL return cached True without re-probing OpenD."""
        client = self._make_client()
        client._connected = False
        client._last_connect_ts = 0.0
        client._connect_ttl = 15.0
        client._connect_unlocked = MagicMock(side_effect=lambda: setattr(client, "_connected", True) or setattr(client, "_last_connect_ts", time.time()) or True)

        self.assertTrue(client.connect())
        self.assertTrue(client.connect())
        self.assertTrue(client.connect())
        self.assertEqual(client._connect_unlocked.call_count, 1)

        # force=True bypasses the TTL cache
        self.assertTrue(client.connect(force=True))
        self.assertEqual(client._connect_unlocked.call_count, 2)

    def test_get_connection_status_backs_off_after_connect_error(self):
        """After a CONNECT_ERROR attempt, get_connection_status() does not immediately re-call connect()."""
        client = self._make_client()
        client._connected = False
        client._opend_manager = None
        client._get_opend_manager = MagicMock(return_value=None)
        client._last_status = "CONNECT_ERROR"
        client._last_connect_attempt_ts = time.time()
        client.connect = MagicMock(return_value=False)

        status = client.get_connection_status()
        self.assertEqual(status, "CONNECT_ERROR")
        self.assertEqual(client.connect.call_count, 0)

    def test_query_positions_includes_today_pl_val(self):
        """query_positions() extracts today_pl_val for today unrealized P&L calculation."""
        import pandas as pd
        client = self._make_client()
        mock_ctx = MagicMock()
        df = pd.DataFrame([{
            "position_id": "123",
            "code": "US.AAPL",
            "stock_name": "Apple",
            "qty": 10,
            "can_sell_qty": 10,
            "cost_price": 180.0,
            "nominal_price": 185.0,
            "pl_val": 50.0,
            "pl_ratio": 2.78,
            "today_pl_val": 12.5,
        }])
        mock_ctx.position_list_query.return_value = (RET_OK, df)
        client.get_trade_context = MagicMock(return_value=mock_ctx)

        res = client.query_positions()
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["today_pl_val"], 12.5)


if __name__ == "__main__":
    unittest.main()
