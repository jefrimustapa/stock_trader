"""
Unit & BVA tests for /api/v1/trade/positions TP1 / SL / tp1_hit enrichment.
Uses an in-memory / temporary SQLite database matching agent_pipeline.py schema.
"""
import math
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import sys

BRIDGE_ROOT = Path(__file__).resolve().parents[1]
if str(BRIDGE_ROOT) not in sys.path:
    sys.path.insert(0, str(BRIDGE_ROOT))

from src.routes import trade as trade_routes


class _FakePipeline:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


class _FakeMoomooClient:
    def __init__(self, positions):
        self._positions = positions

    def query_positions(self, force_refresh=False):
        return self._positions

    def get_connection_status(self):
        return "CONNECTED"

    def get_positions_meta(self):
        return {"stale": False, "is_stale": False}


def _init_db(db_path: Path):
    conn = sqlite3.connect(str(db_path))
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
            stop_loss_price REAL,
            take_profit_price REAL,
            status TEXT NOT NULL,
            opend_status TEXT NOT NULL,
            message TEXT,
            trading_mode TEXT DEFAULT 'DAY',
            source TEXT DEFAULT 'AGENT_PIPELINE',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE exit_sentinel_watermarks (
            symbol TEXT PRIMARY KEY,
            position_side TEXT NOT NULL,
            high_water_mark REAL,
            low_water_mark REAL,
            phase TEXT NOT NULL DEFAULT 'POST_TP1',
            updated_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


class TestPositionsTp1Enrichment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "agent_test.db"
        _init_db(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def _insert_order(
        self,
        cid,
        symbol,
        side,
        sl,
        tp,
        status="FILLED",
        source="AGENT_PIPELINE",
        mode="SWING",
        message="",
        created_at="2026-12-28T10:00:00+00:00",
        quantity=10,
    ):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            """
            INSERT INTO paper_orders (
                client_order_id, order_id, cycle_id, symbol, order_side,
                quantity, entry_price, stop_loss_price, take_profit_price,
                status, opend_status, message, trading_mode, source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cid, f"ORD-{cid}", "CYC-1", symbol, side, quantity, 10.0, sl, tp, status, "CONNECTED", message, mode, source, created_at),
        )
        conn.commit()
        conn.close()

    def _insert_watermark(self, symbol, position_side, phase="POST_TP1", updated_at="2026-12-28T12:00:00+00:00"):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            "INSERT OR REPLACE INTO exit_sentinel_watermarks (symbol, position_side, high_water_mark, low_water_mark, phase, updated_at) VALUES (?, ?, 12.0, 9.0, ?, ?)",
            (symbol, position_side, phase, updated_at),
        )
        conn.commit()
        conn.close()

    def _call(self, positions):
        fake_client = _FakeMoomooClient(positions)
        fake_pipeline = _FakePipeline(self.db_path)
        with patch.object(trade_routes, "get_moomoo_client", return_value=fake_client), \
             patch("src.agent_pipeline.get_agent_pipeline", return_value=fake_pipeline):
            return trade_routes._build_positions_response(caller="test", force_refresh=False)

    def test_long_and_short_enrichment_and_reconciliation(self):
        self._insert_order("c1", "US.UUUU", "BUY", 6.80, 7.80, mode="SWING")
        # Opposite-side order for US.KSS short should be ignored for SL/TP
        self._insert_order("c2", "US.KSS", "BUY", 20.0, 28.0, mode="DAY")
        self._insert_order("c3", "US.KSS", "SELL", 25.0, 21.0, mode="DAY")

        res = self._call([
            {"code": "US.UUUU", "qty": 46},
            {"code": "US.KSS", "qty": -14},
            {"code": "US.BOW", "qty": 2},
        ])
        by_sym = {p["code"]: p for p in res["positions"]}

        self.assertEqual(by_sym["US.UUUU"]["stop_loss_price"], 6.80)
        self.assertEqual(by_sym["US.UUUU"]["take_profit_price"], 7.80)
        self.assertFalse(by_sym["US.UUUU"]["tp1_hit"])

        self.assertEqual(by_sym["US.KSS"]["stop_loss_price"], 25.0)
        self.assertEqual(by_sym["US.KSS"]["take_profit_price"], 21.0)
        self.assertFalse(by_sym["US.KSS"]["tp1_hit"])

        self.assertIsNone(by_sym["US.BOW"]["stop_loss_price"])
        self.assertIsNone(by_sym["US.BOW"]["take_profit_price"])
        self.assertFalse(by_sym["US.BOW"]["tp1_hit"])

    def test_cancelled_and_invalid_values_coerced_to_none(self):
        self._insert_order("c1", "US.NVDA", "BUY", 90.0, 120.0, status="FILLED")
        self._insert_order("c2", "US.NVDA", "BUY", 80.0, 150.0, status="CANCELLED")
        self._insert_order("c3", "US.AMD", "BUY", 0.0, -5.0, status="FILLED")
        self._insert_order("c4", "US.INTC", "BUY", None, None, status="FILLED")

        res = self._call([
            {"code": "US.NVDA", "qty": 5},
            {"code": "US.AMD", "qty": 5},
            {"code": "US.INTC", "qty": 5},
        ])
        by_sym = {p["code"]: p for p in res["positions"]}

        self.assertEqual(by_sym["US.NVDA"]["stop_loss_price"], 90.0)
        self.assertEqual(by_sym["US.NVDA"]["take_profit_price"], 120.0)
        self.assertIsNone(by_sym["US.AMD"]["stop_loss_price"])
        self.assertIsNone(by_sym["US.AMD"]["take_profit_price"])
        self.assertIsNone(by_sym["US.INTC"]["stop_loss_price"])
        self.assertIsNone(by_sym["US.INTC"]["take_profit_price"])

    def test_tp1_hit_scoping_reentry_side_timestamp_and_symbol_format(self):
        # 1. Re-entered symbol: prior TP1 exit has id < entry_row.id -> False
        self._insert_order("re1", "US.AAA", "SELL", 0, 0, source="EXIT_SENTINEL_TP1", created_at="2026-12-27T15:00:00+00:00")
        self._insert_order("re2", "US.AAA", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00+00:00")

        # 2. Active TP1 partial exit (qty 5 < entry qty 10) with bare symbol "BBB" and id > entry_row.id -> True
        self._insert_order("tp1", "US.BBB", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00+00:00", quantity=10)
        self._insert_order("tp2", "BBB", "SELL", 0, 0, source="EXIT_SENTINEL_TP1", created_at="2026-12-28T11:00:00+00:00", quantity=5)

        # 3. Watermark POST_TP1 matching side & updated_at >= entry created_at (bare vs US.) -> True
        self._insert_order("wm1", "US.CCC", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00Z")
        self._insert_watermark("CCC", "LONG", phase="POST_TP1", updated_at="2026-12-28T10:30:00+00:00")

        # 4. Watermark with opposite position_side -> False
        self._insert_order("opp1", "US.DDD", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00+00:00")
        self._insert_watermark("US.DDD", "SHORT", phase="POST_TP1", updated_at="2026-12-28T11:00:00+00:00")

        # 5. Stale watermark updated before entry -> False
        self._insert_order("st1", "US.EEE", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00+00:00")
        self._insert_watermark("US.EEE", "LONG", phase="POST_TP1", updated_at="2026-12-27T16:00:00+00:00")

        # 6. Cancelled TP1 exit -> False
        self._insert_order("cx1", "US.FFF", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00+00:00")
        self._insert_order("cx2", "US.FFF", "SELL", 0, 0, status="CANCELLED", source="EXIT_SENTINEL_TP1", created_at="2026-12-28T11:00:00+00:00")

        res = self._call([
            {"code": "US.AAA", "qty": 10},
            {"code": "US.BBB", "qty": 10},
            {"code": "US.CCC", "qty": 10},
            {"code": "US.DDD", "qty": 10},
            {"code": "US.EEE", "qty": 10},
            {"code": "US.FFF", "qty": 10},
        ])
        by_sym = {p["code"]: p for p in res["positions"]}

        self.assertFalse(by_sym["US.AAA"]["tp1_hit"])
        self.assertTrue(by_sym["US.BBB"]["tp1_hit"])
        self.assertTrue(by_sym["US.CCC"]["tp1_hit"])
        self.assertFalse(by_sym["US.DDD"]["tp1_hit"])
        self.assertFalse(by_sym["US.EEE"]["tp1_hit"])
        self.assertFalse(by_sym["US.FFF"]["tp1_hit"])

    def test_dual_watermark_exit_source_exclusion_and_trading_mode_priority(self):
        # 1. Dual watermark rows (stale US.GGG + fresh GGG) -> must pick fresh -> True
        self._insert_order("dw1", "US.GGG", "BUY", 9.0, 12.0, created_at="2026-12-28T10:00:00+00:00")
        self._insert_watermark("US.GGG", "LONG", phase="POST_TP1", updated_at="2026-12-27T10:00:00+00:00")
        self._insert_watermark("GGG", "LONG", phase="POST_TP1", updated_at="2026-12-28T11:00:00+00:00")

        # 2. Exit sentinel and AGENT_EARLY_EXIT SELL rows must not be treated as SHORT entry_row
        self._insert_order("ex1", "US.HHH", "SELL", 9.5, 11.0, source="EXIT_SENTINEL_STOP_LOSS", mode="SWING")
        self._insert_order("ex2", "US.JJJ", "SELL", 8.5, 10.5, source="AGENT_EARLY_EXIT", mode="SWING")

        # 3. Cancelled later order must not shadow active entry_row trading_mode
        self._insert_order("tm1", "US.III", "BUY", 9.0, 12.0, status="FILLED", mode="SWING")
        self._insert_order("tm2", "US.III", "BUY", 8.0, 13.0, status="CANCELLED", mode="DAY")

        res = self._call([
            {"code": "US.GGG", "qty": 10},
            {"code": "US.HHH", "qty": -5},
            {"code": "US.JJJ", "qty": -5},
            {"code": "US.III", "qty": "10", "side": "LONG"},
        ])
        by_sym = {p["code"]: p for p in res["positions"]}

        self.assertTrue(by_sym["US.GGG"]["tp1_hit"])
        self.assertIsNone(by_sym["US.HHH"]["stop_loss_price"])
        self.assertIsNone(by_sym["US.HHH"]["take_profit_price"])
        self.assertIsNone(by_sym["US.JJJ"]["stop_loss_price"])
        self.assertIsNone(by_sym["US.JJJ"]["take_profit_price"])
        self.assertEqual(by_sym["US.III"]["trading_mode"], "SWING")

        # 4. Direct helper BVA: NaN, inf, -inf, bool, non-positive
        self.assertIsNone(trade_routes._coerce_positive_price(float("nan")))
        self.assertIsNone(trade_routes._coerce_positive_price(float("inf")))
        self.assertIsNone(trade_routes._coerce_positive_price(float("-inf")))
        self.assertIsNone(trade_routes._coerce_positive_price(True))
        self.assertIsNone(trade_routes._coerce_positive_price(0))
        self.assertIsNone(trade_routes._coerce_positive_price(-1.5))
        self.assertEqual(trade_routes._coerce_positive_price("7.6"), 7.6)

    def test_closed_prior_trade_and_broker_import_exclusion(self):
        # 1. Prior agent trade closed by real Exit Sentinel sources (CHANDELIER_TRAILING / STOP_LOSS) -> suppress stale TP1/SL
        self._insert_order("cl1", "US.KKK", "BUY", 9.0, 12.0, quantity=10, created_at="2026-12-27T10:00:00+00:00")
        self._insert_order("cl2", "US.KKK", "SELL", 0, 0, source="EXIT_SENTINEL_TP1", quantity=5, created_at="2026-12-27T12:00:00+00:00")
        self._insert_order("cl3", "US.KKK", "SELL", 0, 0, source="EXIT_SENTINEL_CHANDELIER_TRAILING", quantity=5, created_at="2026-12-27T14:00:00+00:00")

        # 1b. Split close across partial TP1 (5) + manual exit (5) == entry (10) -> suppress stale TP1/SL
        self._insert_order("sp1", "US.NNN", "BUY", 10.0, 14.0, quantity=10, created_at="2026-12-27T10:00:00+00:00")
        self._insert_order("sp2", "US.NNN", "SELL", 0, 0, source="EXIT_SENTINEL_TP1", quantity=5, created_at="2026-12-27T12:00:00+00:00")
        self._insert_order("sp3", "US.NNN", "SELL", 0, 0, source="AGENT_PIPELINE", quantity=5, created_at="2026-12-27T13:00:00+00:00")

        # 2. BROKER_IMPORT synthetic TP1/SL excluded when EXIT_SENTINEL_INCLUDE_BROKER_IMPORT is false
        self._insert_order("bi1", "US.MMM", "BUY", 18.0, 23.0, source="BROKER_IMPORT", quantity=10)

        with patch.object(trade_routes.BridgeConfig, "get_exit_sentinel_include_broker_import", return_value=False):
            res_default = self._call([
                {"code": "US.KKK", "qty": 10},
                {"code": "US.NNN", "qty": 10},
                {"code": "US.MMM", "qty": 10},
            ])
        by_default = {p["code"]: p for p in res_default["positions"]}
        self.assertIsNone(by_default["US.KKK"]["stop_loss_price"])
        self.assertIsNone(by_default["US.KKK"]["take_profit_price"])
        self.assertFalse(by_default["US.KKK"]["tp1_hit"])
        self.assertIsNone(by_default["US.NNN"]["stop_loss_price"])
        self.assertIsNone(by_default["US.NNN"]["take_profit_price"])
        self.assertFalse(by_default["US.NNN"]["tp1_hit"])
        self.assertIsNone(by_default["US.MMM"]["stop_loss_price"])
        self.assertIsNone(by_default["US.MMM"]["take_profit_price"])

        # 3. Dynamic override: when EXIT_SENTINEL_INCLUDE_BROKER_IMPORT is true, BROKER_IMPORT targets are shown
        with patch.object(trade_routes.BridgeConfig, "get_exit_sentinel_include_broker_import", return_value=True):
            res_enabled = self._call([{"code": "US.MMM", "qty": 10}])
        self.assertEqual(res_enabled["positions"][0]["stop_loss_price"], 18.0)
        self.assertEqual(res_enabled["positions"][0]["take_profit_price"], 23.0)

        # 4. Unfilled SUBMITTED TP1/closing order must not prematurely mark tp1_hit or hide active SL/TP
        self._insert_order("sub1", "US.PPP", "BUY", 14.0, 18.0, status="FILLED", quantity=10)
        self._insert_order("sub2", "US.PPP", "SELL", 0, 0, status="SUBMITTED", source="EXIT_SENTINEL_TP1", quantity=5)
        self._insert_order("sub3", "US.QQQ", "BUY", 19.0, 25.0, status="FILLED", quantity=10)
        self._insert_order("sub4", "US.QQQ", "SELL", 0, 0, status="PENDING", source="MANUAL_LIQUIDATION", quantity=10)
        # 5. MANUAL_LIQUIDATION SELL row must not be treated as SHORT entry_row
        self._insert_order("ml1", "US.RRR", "SELL", 10.0, 15.0, status="FILLED", source="MANUAL_LIQUIDATION", quantity=10)

        with patch.object(trade_routes.BridgeConfig, "get_exit_sentinel_include_broker_import", return_value=False):
            res_unfilled = self._call([
                {"code": "US.PPP", "qty": 10},
                {"code": "US.QQQ", "qty": 10},
                {"code": "US.RRR", "qty": -10},
            ])
        by_u = {p["code"]: p for p in res_unfilled["positions"]}
        self.assertEqual(by_u["US.PPP"]["take_profit_price"], 18.0)
        self.assertFalse(by_u["US.PPP"]["tp1_hit"])
        self.assertEqual(by_u["US.QQQ"]["take_profit_price"], 25.0)
        self.assertEqual(by_u["US.QQQ"]["stop_loss_price"], 19.0)
        self.assertIsNone(by_u["US.RRR"]["stop_loss_price"])
        self.assertIsNone(by_u["US.RRR"]["take_profit_price"])

        # 6. Scale-in (BUY 10, BUY 5, partial SELL 5) keeps TP1/SL active (10 still open)
        self._insert_order("si1", "US.SSS", "BUY", 9.0, 13.0, status="FILLED", quantity=10)
        self._insert_order("si2", "US.SSS", "BUY", 9.5, 13.5, status="FILLED", quantity=5)
        self._insert_order("si3", "US.SSS", "SELL", 0, 0, status="FILLED", source="EXIT_SENTINEL_TP1", quantity=5)

        # 7. Unfilled SUBMITTED entry must not shadow an active FILLED entry
        self._insert_order("sh1", "US.TTT", "BUY", 20.0, 26.0, status="FILLED", quantity=10)
        self._insert_order("sh2", "US.TTT", "BUY", 15.0, 30.0, status="SUBMITTED", quantity=5)

        with patch.object(trade_routes.BridgeConfig, "get_exit_sentinel_include_broker_import", return_value=False):
            res_scale = self._call([
                {"code": "US.SSS", "qty": 10},
                {"code": "US.TTT", "qty": 10},
            ])
        by_s = {p["code"]: p for p in res_scale["positions"]}
        self.assertEqual(by_s["US.SSS"]["take_profit_price"], 13.5)
        self.assertTrue(by_s["US.SSS"]["tp1_hit"])
        self.assertEqual(by_s["US.TTT"]["take_profit_price"], 26.0)
        self.assertEqual(by_s["US.TTT"]["stop_loss_price"], 20.0)


if __name__ == "__main__":
    unittest.main()
