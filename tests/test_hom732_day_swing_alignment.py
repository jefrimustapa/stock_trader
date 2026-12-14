"""
BVA and branch coverage tests for HOM-732:
Align DAY vs SWING execution, risk, exits, and order tagging.
"""

import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pandas as pd

from bridge.src.agent_pipeline import AgentPipeline, calculate_composite_score
from bridge.src.config import BridgeConfig
from bridge.src.hard_rules import HardRulesEngine, HardRuleViolation, OrderRequest
from bridge.src.moomoo_client import MoomooClient, TimeInForce
from bridge.src.reconciliation import PositionReconciler
from screener.src.cloud_screener import CloudScreener

NY_TZ = ZoneInfo("America/New_York")


class _StubClient:
    def __init__(self, candles=None):
        self.candles = candles or []
        self.kline_calls = []
        self.released = []
        self._positions = []
        self._orders = []
        self.cancelled_ids = []
        self._seq = 0

    def is_connected(self):
        return True

    def connect(self):
        return True

    def get_connection_status(self):
        return "CONNECTED"

    def get_history_kline(self, symbol, interval="day", num=60):
        self.kline_calls.append(("history", symbol, interval, num))
        return {"status": "OK", "candles": self.candles}

    def get_cur_kline_with_sub(self, symbol, interval="day", num=60):
        self.kline_calls.append(("cur", symbol, interval, num))
        return {"status": "OK", "candles": self.candles}

    def release_kline_subscription(self, symbol, interval="day"):
        self.released.append((symbol, interval))

    def query_positions(self):
        return list(self._positions)

    def get_positions_meta(self):
        return {"stale": False}

    def get_stock_quote(self, symbol):
        return {}

    def submit_order(self, order_dict):
        return self.place_order(order_dict)

    def place_order(self, order_dict):
        self._seq += 1
        oid = f"MOCK-732-{self._seq}"
        self._orders.append({**order_dict, "order_id": oid})
        return {"order_id": oid, "status": "SUBMITTED", "opend_status": "CONNECTED", "error": None}

    def cancel_order(self, order_id):
        self.cancelled_ids.append(order_id)
        return {"success": True, "order_id": order_id}


class TestHOM732Alignment(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.orig_shared = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.SHARED_DATA_DIR = Path(self.temp_dir)
        self.db_path = Path(self.temp_dir) / "pipeline.sqlite"
        self.config_db = Path(self.temp_dir) / "screener_config.sqlite"
        with sqlite3.connect(str(self.config_db)) as conn:
            conn.execute("""
                CREATE TABLE screener_config (
                    id INTEGER PRIMARY KEY,
                    trading_mode TEXT NOT NULL,
                    trading_enabled INTEGER NOT NULL DEFAULT 1,
                    mode_exit_enforcement_enabled INTEGER NOT NULL DEFAULT 0,
                    pause_buying INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute(
                "INSERT INTO screener_config (id, trading_mode, trading_enabled, mode_exit_enforcement_enabled, pause_buying) VALUES (1, 'DAY', 1, 0, 0)"
            )
            conn.commit()
        self.client = _StubClient()
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.client)

    def tearDown(self):
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # --- Priority 1: Intraday K-lines & ATR ---
    def test_p1_tariq_interval_day_vs_swing(self):
        # Intraday bars with ~0.50 true range
        candles = [
            {"open": 100.0, "high": 100.5, "low": 100.0, "close": 100.3, "volume": 1000}
            for _ in range(20)
        ]
        self.client.candles = candles

        res_day = self.pipeline.evaluate_tariq_technical({"symbol": "US.AAPL", "price": 100.3}, trading_mode="DAY")
        self.assertEqual(self.client.kline_calls[-1], ("history", "US.AAPL", "15m", 60))
        self.assertAlmostEqual(res_day["atr_14"], 0.50, places=2)

        res_swing = self.pipeline.evaluate_tariq_technical({"symbol": "US.MSFT", "price": 100.3}, trading_mode="SWING")
        self.assertEqual(self.client.kline_calls[-1], ("history", "US.MSFT", "day", 60))
        self.assertAlmostEqual(res_swing["atr_14"], 0.50, places=2)

    # --- Priority 2: Scoring, Risk Cap, TP1 R:R, Screener interest_zone ---
    def test_p2_composite_weights_and_sent_gate_bva(self):
        self.assertAlmostEqual(calculate_composite_score(80.0, 50.0, trading_mode="DAY"), 74.0, places=2)
        self.assertAlmostEqual(calculate_composite_score(80.0, 50.0, trading_mode="SWING"), 69.5, places=2)

        cand = {"symbol": "US.NVDA", "price": 100.0}
        tariq = {"s_tech": 80.0, "atr_14": 1.0}

        # DAY gate boundary: 50.0 passes, 49.9 fails
        pass_day = self.pipeline.evaluate_haziq_synthesis(cand, tariq, {"s_sent_norm": 50.0}, 100_000.0, trading_mode="DAY")
        fail_day = self.pipeline.evaluate_haziq_synthesis(cand, tariq, {"s_sent_norm": 49.9}, 100_000.0, trading_mode="DAY")
        self.assertTrue(pass_day["passed"])
        self.assertFalse(fail_day["passed"])
        self.assertLessEqual(pass_day["actual_risk_amount"], 1000.0)
        self.assertGreaterEqual(pass_day["rr_ratio"], 2.0)

        # SWING gate boundary: 80.0 passes, 79.9 fails
        pass_swing = self.pipeline.evaluate_haziq_synthesis(cand, tariq, {"s_sent_norm": 80.0}, 100_000.0, trading_mode="SWING")
        fail_swing = self.pipeline.evaluate_haziq_synthesis(cand, tariq, {"s_sent_norm": 79.9}, 100_000.0, trading_mode="SWING")
        self.assertTrue(pass_swing["passed"])
        self.assertFalse(fail_swing["passed"])
        self.assertGreaterEqual(pass_swing["rr_ratio"], 3.0)

    def test_p2_hard_rule1_day_risk_cap_1_0_pct(self):
        engine = HardRulesEngine(db_path=Path(self.temp_dir) / "hr.sqlite")
        equity = 100_000.0
        ok_order = OrderRequest(client_order_id="D-OK", symbol="US.AMD", quantity=50, entry_price=120.0, stop_loss_price=100.0, trading_mode="DAY")
        bad_order = OrderRequest(client_order_id="D-BAD", symbol="US.AMD", quantity=51, entry_price=120.0, stop_loss_price=100.0, trading_mode="DAY")
        engine.validate_rule1_max_risk(ok_order, equity)
        with self.assertRaises(HardRuleViolation):
            engine.validate_rule1_max_risk(bad_order, equity)

    def test_p2_screener_intraday_interest_zone(self):
        tracker = MagicMock()
        tracker.can_request_symbol.return_value = True
        screener = CloudScreener(quota_tracker=tracker, output_file=Path(self.temp_dir) / "wl.json", trading_mode="DAY")
        momentum = [
            {"symbol": "US.RVOL", "price": 50.0, "change_pct": 1.5, "adv_20": 5e6, "rs_spy": 1.2, "rvol_15m": 2.5, "lane": "MOMENTUM", "lane_score": 80.0},
            {"symbol": "US.GAP", "price": 50.0, "change_pct": 4.2, "adv_20": 5e6, "rs_spy": 1.2, "rvol_15m": 1.4, "lane": "MOMENTUM", "lane_score": 78.0},
            {"symbol": "US.ORB", "price": 50.0, "change_pct": 1.8, "adv_20": 5e6, "rs_spy": 1.1, "rvol_15m": 1.4, "lane": "MOMENTUM", "lane_score": 75.0},
        ]
        out = screener.enrich_kline_gate(momentum, [])
        zones = {s.symbol: s.interest_zone for s in out}
        self.assertEqual(zones["US.RVOL"], "INTRADAY_RVOL_SURGE")
        self.assertEqual(zones["US.GAP"], "INTRADAY_GAP_MOMENTUM")
        self.assertEqual(zones["US.ORB"], "INTRADAY_OPENING_RANGE")

    # --- Priority 3: time_in_force passed to OpenD ---
    def test_p3_moomoo_client_passes_time_in_force(self):
        client = MoomooClient(host="127.0.0.1", port=11111, trd_env="SIMULATE")
        client._connected = True
        client._account_id = "12345"
        fake_ctx = MagicMock()
        fake_ctx.place_order.return_value = (0, pd.DataFrame([{"order_id": "ORD-999"}]))
        client.get_trade_context = MagicMock(return_value=fake_ctx)

        res_day = client.submit_order({
            "client_order_id": "C-DAY",
            "symbol": "US.AAPL",
            "quantity": 5,
            "entry_price": 150.0,
            "order_side": "BUY",
            "time_in_force": "DAY",
        })
        self.assertEqual(res_day["time_in_force"], "DAY")
        expected_day = TimeInForce.DAY if TimeInForce is not None else "DAY"
        self.assertEqual(fake_ctx.place_order.call_args.kwargs["time_in_force"], expected_day)

        res_gtc = client.submit_order({
            "client_order_id": "C-SWING",
            "symbol": "US.MSFT",
            "quantity": 5,
            "entry_price": 300.0,
            "order_side": "BUY",
            "time_in_force": "GTC",
        })
        self.assertEqual(res_gtc["time_in_force"], "GTC")
        expected_gtc = TimeInForce.GTC if TimeInForce is not None else "GTC"
        self.assertEqual(fake_ctx.place_order.call_args.kwargs["time_in_force"], expected_gtc)

    # --- Priority 4: Mode-locked exits + 15:50 NY cancel & flatten ---
    def test_p4_mode_locked_exit_and_1550_ny_cutoff(self):
        # Global mode is DAY, but position was opened as SWING -> MUST NOT auto-flatten at 15:51 NY
        self.client._positions = [
            {"code": "US.SWG", "qty": 10, "cost_price": 100.0},
            {"code": "US.DAYP", "qty": 10, "cost_price": 100.0},
        ]
        with self.pipeline._get_connection() as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status,
                    time_in_force, trading_mode, source, created_at
                ) VALUES
                ('c-swg', 'o-swg', 'cyc-1', 'US.SWG', 'BUY', 10, 100.0, 95.0, 115.0, 'FILLED', 'FILLED', 'GTC', 'SWING', 'AGENT_PIPELINE', '2026-12-10T15:00:00Z'),
                ('c-dayp', 'o-dayp', 'cyc-1', 'US.DAYP', 'BUY', 10, 100.0, 98.0, 104.0, 'FILLED', 'FILLED', 'DAY', 'DAY', 'AGENT_PIPELINE', '2026-12-10T15:00:00Z'),
                ('c-day-open', 'o-day-open', 'cyc-1', 'US.OPEN', 'BUY', 5, 50.0, 49.0, 52.0, 'SUBMITTED', 'SUBMITTED', 'DAY', 'DAY', 'AGENT_PIPELINE', '2026-12-10T15:00:00Z'),
                ('c-swg-open', 'o-swg-open', 'cyc-1', 'US.SWGOPEN', 'BUY', 5, 50.0, 45.0, 65.0, 'SUBMITTED', 'SUBMITTED', 'GTC', 'SWING', 'AGENT_PIPELINE', '2026-12-10T15:00:00Z')
            """)
            conn.commit()

        # Global dashboard mode = SWING, enforcement flag = 0; still flatten DAY and keep SWING!
        with sqlite3.connect(str(self.config_db)) as conn:
            conn.execute("UPDATE screener_config SET trading_mode = 'SWING', mode_exit_enforcement_enabled = 0 WHERE id = 1")
            conn.commit()

        # At 15:49:59 NY -> nothing cancelled, nothing flattened
        exits_before = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.SWG": 100.5, "US.DAYP": 100.5},
            now_ny=datetime(2026, 12, 10, 15, 49, 59, tzinfo=NY_TZ),
        )
        self.assertEqual(exits_before, [])
        self.assertEqual(self.client.cancelled_ids, [])

        # At 15:50:00 NY -> cancels unfilled DAY order, flattens open DAY position, leaves SWING untouched
        exits_at = self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.SWG": 100.5, "US.DAYP": 100.5},
            now_ny=datetime(2026, 12, 10, 15, 50, 0, tzinfo=NY_TZ),
        )
        self.assertEqual(self.client.cancelled_ids, ["o-day-open"])
        self.assertEqual(len(exits_at), 1)
        self.assertEqual(exits_at[0]["symbol"], "US.DAYP")
        self.assertEqual(exits_at[0]["reason"], "EXIT_SENTINEL_DAY_TIME_EXIT")

        with self.pipeline._get_connection() as conn:
            statuses = {
                r["order_id"]: r["status"]
                for r in conn.execute("SELECT order_id, status FROM paper_orders").fetchall()
            }
        self.assertEqual(statuses["o-day-open"], "CANCELLED")
        self.assertEqual(statuses["o-swg-open"], "SUBMITTED")

    def test_p4_reconciler_uses_position_trading_mode(self):
        worker = PositionReconciler(status_file=Path(self.temp_dir) / "recon.json", trading_mode="DAY")
        corrections = worker.reconcile_positions(
            broker_positions=[
                {"symbol": "US.SWG", "quantity": 10, "entry_price": 100.0, "trading_mode": "SWING"},
                {"symbol": "US.DAY", "quantity": 10, "entry_price": 100.0, "trading_mode": "DAY"},
            ],
            broker_orders=[],
        )
        by_sym = {c["symbol"]: c["time_in_force"] for c in corrections}
        self.assertEqual(by_sym["US.SWG"], "GTC")
        self.assertEqual(by_sym["US.DAY"], "DAY")

    # --- Priority 5: One-time SQLite migration & /trade/positions trading_mode ---
    def test_p5_one_time_swing_backfill_idempotent(self):
        legacy_db = Path(self.temp_dir) / "legacy.sqlite"
        with sqlite3.connect(str(legacy_db)) as conn:
            conn.execute("""
                CREATE TABLE simulation_cycles (
                    cycle_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL,
                    trading_mode TEXT DEFAULT 'DAY'
                )
            """)
            conn.execute("""
                CREATE TABLE paper_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_order_id TEXT UNIQUE NOT NULL,
                    order_id TEXT NOT NULL,
                    cycle_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    order_side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss_price REAL NOT NULL,
                    take_profit_price REAL NOT NULL,
                    status TEXT NOT NULL,
                    opend_status TEXT NOT NULL,
                    trading_mode TEXT DEFAULT 'DAY',
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("INSERT INTO simulation_cycles VALUES ('legacy-c1', '2026-12-01T00:00:00Z', 'COMPLETED', 'DAY')")
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status, trading_mode, created_at
                ) VALUES ('leg-1', 'o-leg-1', 'legacy-c1', 'US.AAPL', 'BUY', 10, 100.0, 95.0, 115.0, 'FILLED', 'FILLED', 'DAY', '2026-12-01T00:00:00Z')
            """)
            conn.commit()

        # First init migrates legacy rows to SWING
        pipe1 = AgentPipeline(db_path=legacy_db, moomoo_client=self.client)
        with pipe1._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT trading_mode FROM paper_orders WHERE order_id = 'o-leg-1'").fetchone()["trading_mode"], "SWING")
            self.assertEqual(conn.execute("SELECT trading_mode FROM simulation_cycles WHERE cycle_id = 'legacy-c1'").fetchone()["trading_mode"], "SWING")
            # Insert a new DAY order post-migration
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status, trading_mode, created_at
                ) VALUES ('new-1', 'o-new-1', 'legacy-c1', 'US.NVDA', 'BUY', 5, 120.0, 118.0, 124.0, 'FILLED', 'FILLED', 'DAY', '2026-12-14T15:00:00Z')
            """)
            conn.commit()

        # Second init MUST NOT overwrite the new DAY order
        pipe2 = AgentPipeline(db_path=legacy_db, moomoo_client=self.client)
        with pipe2._get_connection() as conn:
            self.assertEqual(conn.execute("SELECT trading_mode FROM paper_orders WHERE order_id = 'o-new-1'").fetchone()["trading_mode"], "DAY")


if __name__ == "__main__":
    unittest.main()
