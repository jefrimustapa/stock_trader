"""
Tests for explicit position_episode_id migration and episode-scoped TP1 tracking.

Verifies:
- Idempotent ALTER TABLE migration on legacy SQLite DBs without position_episode_id.
- Immunity to pre-history net_qty overshoot drift across non-EXIT_SENTINEL_* closes.
- Scale-in reuse and fresh episode ID minting via _resolve_or_create_episode_id.
- Watermark archive/reset on EPISODE_CHANGE.
- Legacy NULL position_episode_id fallback to PR #191 chronological replay.
- /api/v1/trade/positions parity (tp1_order_row & wm_rows scoped by position_episode_id).
"""

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge.src.agent_pipeline import AgentPipeline


class _MockMoomooClient:
    def __init__(self, positions=None, quotes=None):
        self._positions = positions or []
        self._quotes = quotes or {}
        self.trd_env = "SIMULATE"

    def is_connected(self):
        return True

    def get_connection_status(self):
        return "CONNECTED"

    def query_positions(self, force_refresh=False):
        return list(self._positions)

    def query_orders(self, **kwargs):
        return []

    def get_stock_quote(self, symbol):
        return self._quotes.get(symbol, {})

    def submit_order(self, order_dict):
        return {"status": "SUBMITTED", "order_id": "MOCK-EP-1", "message": "ok"}

    def get_cur_kline_with_sub(self, symbol, num=30, ktype="K_5M", **kwargs):
        return []

    def cancel_order(self, order_id):
        return {"success": True, "order_id": order_id, "status": "CANCELLED"}


class TestPositionEpisodeId(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "test_episode.sqlite"
        self.mock_client = _MockMoomooClient()
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _insert_order(
        self,
        *,
        client_order_id: str,
        order_id: str,
        cycle_id: str,
        symbol: str,
        order_side: str,
        quantity: int,
        entry_price: float,
        sl_price: float = 0.0,
        tp_price: float = 0.0,
        status: str = "FILLED",
        source: str = "AGENT_PIPELINE",
        message: str = "test",
        trading_mode: str = "DAY",
        created_at: str = "2026-12-29T14:45:00+00:00",
        dealt_qty=None,
        position_episode_id=None,
    ) -> int:
        with self.pipeline._get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode,
                    source, position_episode_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, 'DAY', ?, ?, ?, ?)
                """,
                (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, dealt_qty, entry_price, sl_price, tp_price, status,
                    message, trading_mode, source, position_episode_id, created_at,
                ),
            )
            return int(cur.lastrowid)

    def _get_wm(self, symbol: str):
        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM exit_sentinel_watermarks WHERE symbol = ?",
                (symbol,),
            ).fetchone()
            return dict(row) if row else None

    def _run_sentinel(self, *, atrs=None):
        with patch.object(self.pipeline, "_is_day_eod_flatten_window", return_value=False), \
             patch.object(self.pipeline, "execute_position_exit", return_value={"success": True}) as mock_exit:
            exits = self.pipeline.evaluate_exit_sentinel(atrs=atrs or {"US.USAR": 0.15})
        return exits, mock_exit

    def test_migration_is_idempotent_on_legacy_db(self):
        legacy_db = Path(self.temp_dir) / "legacy.sqlite"
        with sqlite3.connect(legacy_db) as conn:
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
                    message TEXT,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE exit_sentinel_watermarks (
                    symbol TEXT PRIMARY KEY,
                    position_side TEXT NOT NULL,
                    high_water_mark REAL,
                    low_water_mark REAL,
                    updated_at TEXT NOT NULL
                )
            """)
        # Init twice to prove idempotency
        p1 = AgentPipeline(db_path=legacy_db, moomoo_client=self.mock_client)
        p2 = AgentPipeline(db_path=legacy_db, moomoo_client=self.mock_client)
        with p2._get_connection() as conn:
            p_cols = {r["name"] for r in conn.execute("PRAGMA table_info(paper_orders)").fetchall()}
            w_cols = {r["name"] for r in conn.execute("PRAGMA table_info(exit_sentinel_watermarks)").fetchall()}
            idx = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_paper_orders_sym_episode'"
            ).fetchone()
        self.assertIn("position_episode_id", p_cols)
        self.assertIn("position_episode_id", w_cols)
        self.assertIsNotNone(idx)
        self.assertIsNotNone(p1)

    def test_resolve_or_create_episode_id_mint_vs_reuse(self):
        self._insert_order(
            client_order_id="ORD-EP-1", order_id="O1", cycle_id="C1",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.0, position_episode_id="EP-ACTIVE-1",
        )
        with self.pipeline._get_connection() as conn:
            reused = self.pipeline._resolve_or_create_episode_id(
                conn, "US.USAR", "BUY", reuse_active=True
            )
            fresh = self.pipeline._resolve_or_create_episode_id(
                conn, "US.USAR", "BUY", reuse_active=False
            )
        self.assertEqual(reused, "EP-ACTIVE-1")
        self.assertTrue(fresh.startswith("EP-"))
        self.assertNotEqual(fresh, "EP-ACTIVE-1")

    def test_prehistory_overshoot_cannot_leak_or_drop_tp1_with_episode_ids(self):
        """
        With explicit position_episode_id, even an unrecorded pre-history overshoot
        during MANUAL_LIQUIDATION on EP-1 CANNOT leak stale TP1 into EP-2 or drop EP-2's TP1.
        """
        # EP-1: BUY 100 -> TP1 SELL 50 -> MANUAL_LIQUIDATION SELL 100 (overshoots net_qty to -50!)
        self._insert_order(
            client_order_id="EP1-B1", order_id="E1B", cycle_id="C1",
            symbol="US.USAR", order_side="BUY", quantity=100, dealt_qty=100,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            position_episode_id="EP-1", created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EP1-TP1", order_id="E1T", cycle_id="X1",
            symbol="US.USAR", order_side="SELL", quantity=50, dealt_qty=50,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            position_episode_id="EP-1", created_at="2026-12-28T16:00:00+00:00",
        )
        self._insert_order(
            client_order_id="EP1-ML", order_id="E1M", cycle_id="X1",
            symbol="US.USAR", order_side="SELL", quantity=100, dealt_qty=100,
            entry_price=7.50, source="MANUAL_LIQUIDATION",
            position_episode_id="EP-1", created_at="2026-12-28T17:00:00+00:00",
        )
        # EP-2: BUY 40 (replayed net_qty would be -10!)
        self._insert_order(
            client_order_id="EP2-B1", order_id="E2B", cycle_id="C2",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            position_episode_id="EP-2", created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 40, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})
        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        wm = self._get_wm("US.USAR")
        self.assertEqual(wm["phase"], "PRE_TP1")
        self.assertEqual(wm["position_episode_id"], "EP-2")

        # Now EP-2 hits its own TP1 -> MUST immediately recognize POST_TP1 despite net_qty=-30!
        self._insert_order(
            client_order_id="EP2-TP1", order_id="E2T", cycle_id="X2",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=8.10, source="EXIT_SENTINEL_TP1",
            position_episode_id="EP-2", created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 20, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        exits2, mock_exit2 = self._run_sentinel(atrs={"US.USAR": 0.15})
        self.assertEqual(len(exits2), 1)
        self.assertEqual(mock_exit2.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        wm2 = self._get_wm("US.USAR")
        self.assertEqual(wm2["phase"], "POST_TP1")
        self.assertEqual(wm2["position_episode_id"], "EP-2")

    def test_watermark_archives_and_resets_on_episode_change(self):
        self.pipeline._update_chandelier_watermark(
            "US.USAR", False, 10.0, phase="POST_TP1", position_episode_id="EP-1"
        )
        hwm, lwm = self.pipeline._update_chandelier_watermark(
            "US.USAR", False, 7.50, phase="PRE_TP1", position_episode_id="EP-2"
        )
        self.assertEqual((hwm, lwm), (7.50, 7.50))
        wm = self._get_wm("US.USAR")
        self.assertEqual(wm["position_episode_id"], "EP-2")
        self.assertEqual(wm["phase"], "PRE_TP1")
        with self.pipeline._get_connection() as conn:
            arch = conn.execute(
                "SELECT exit_reason FROM position_excursion_history WHERE symbol = 'US.USAR' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(arch["exit_reason"], "EPISODE_CHANGE")

    def test_legacy_null_episode_id_falls_back_to_replay(self):
        """Legacy rows with position_episode_id=NULL still use PR #191 chronological replay."""
        self._insert_order(
            client_order_id="LEG-1", order_id="L1", cycle_id="CL1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            position_episode_id=None, created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="LEG-TP1", order_id="L2", cycle_id="XL1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            position_episode_id=None, created_at="2026-12-28T16:00:00+00:00",
        )
        self._insert_order(
            client_order_id="LEG-EOD", order_id="L3", cycle_id="XL1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.50, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            position_episode_id=None, created_at="2026-12-28T20:50:00+00:00",
        )
        self._insert_order(
            client_order_id="LEG-NEW", order_id="L4", cycle_id="CL2",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            position_episode_id=None, created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})
        self.assertEqual(exits, [])
        mock_exit.assert_not_called()

    def test_routes_positions_scopes_tp1_and_watermark_by_episode_id(self):
        """Stale EP-1 POST_TP1 watermark must NOT mark EP-2 as tp1_hit=True in /api/v1/trade/positions."""
        from bridge.src.routes.trade import _build_positions_response
        self._insert_order(
            client_order_id="R-EP1-TP1", order_id="RT1", cycle_id="XR1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            position_episode_id="EP-1", created_at="2026-12-29T14:40:00+00:00",
        )
        self._insert_order(
            client_order_id="R-EP2-BUY", order_id="RB2", cycle_id="CR2",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            position_episode_id="EP-2", created_at="2026-12-29T14:45:00+00:00",
        )
        # Stale EP-1 POST_TP1 watermark with updated_at AFTER EP-2 entry
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO exit_sentinel_watermarks
                    (symbol, position_side, high_water_mark, low_water_mark, phase, position_episode_id, updated_at)
                VALUES ('US.USAR', 'LONG', 7.90, 7.50, 'POST_TP1', 'EP-1', '2026-12-29T14:46:00+00:00')
                """
            )
            conn.commit()
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.60}
        ]
        with patch("bridge.src.agent_pipeline.get_agent_pipeline", return_value=self.pipeline), \
             patch("bridge.src.routes.trade.get_moomoo_client", return_value=self.mock_client):
            resp = _build_positions_response("test")
        pos = next(p for p in resp["positions"] if p["code"] == "US.USAR")
        self.assertFalse(pos["tp1_hit"])

    def test_unfilled_submitted_tp1_does_not_arm_post_tp1(self):
        """Resting SUBMITTED EXIT_SENTINEL_TP1 with dealt_qty=0 must NOT set tp1_hit=True."""
        self._insert_order(
            client_order_id="UF-EP-B1", order_id="UB1", cycle_id="CU1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            position_episode_id="EP-UF", created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="UF-EP-TP1", order_id="UT1", cycle_id="XU1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=0,
            entry_price=8.05, status="SUBMITTED", source="EXIT_SENTINEL_TP1",
            position_episode_id="EP-UF", created_at="2026-12-29T15:00:00+00:00",
        )
        # Note: open_exit_row skips active SUBMITTED exits in evaluate_exit_sentinel;
        # verify routes/trade.py does NOT mark tp1_hit=True either.
        from bridge.src.routes.trade import _build_positions_response
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 40, "cost_price": 7.565, "nominal_price": 7.60}
        ]
        with patch("bridge.src.agent_pipeline.get_agent_pipeline", return_value=self.pipeline), \
             patch("bridge.src.routes.trade.get_moomoo_client", return_value=self.mock_client):
            resp = _build_positions_response("test")
        pos = next(p for p in resp["positions"] if p["code"] == "US.USAR")
        self.assertFalse(pos["tp1_hit"])

    def test_watermark_resets_when_legacy_none_replaces_tagged_episode(self):
        """Legacy NULL episode updating a symbol previously tagged EP-1 must archive & reset."""
        self.pipeline._update_chandelier_watermark(
            "US.USAR", False, 10.0, phase="POST_TP1", position_episode_id="EP-1"
        )
        hwm, lwm = self.pipeline._update_chandelier_watermark(
            "US.USAR", False, 7.50, phase="POST_TP1", position_episode_id=None
        )
        self.assertEqual((hwm, lwm), (7.50, 7.50))
        wm = self._get_wm("US.USAR")
        self.assertIsNone(wm["position_episode_id"])

    def test_watermark_resets_when_tagged_episode_replaces_legacy_none(self):
        """Legacy NULL POST_TP1 watermark MUST archive & reset when EP-2 replaces it."""
        self.pipeline._update_chandelier_watermark(
            "US.USAR", False, 10.0, phase="POST_TP1", position_episode_id=None
        )
        hwm, lwm = self.pipeline._update_chandelier_watermark(
            "US.USAR", False, 7.50, phase="POST_TP1", position_episode_id="EP-2"
        )
        self.assertEqual((hwm, lwm), (7.50, 7.50))
        wm = self._get_wm("US.USAR")
        self.assertEqual(wm["position_episode_id"], "EP-2")

    def test_resolve_does_not_reuse_closed_episode_even_when_reuse_active_true(self):
        """A closed episode (with EXIT_SENTINEL_* non-TP1 exit) must NEVER be reused."""
        self._insert_order(
            client_order_id="CL-EP-1", order_id="CL1", cycle_id="CC1",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.0, position_episode_id="EP-CLOSED",
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="CL-EP-CLOSE", order_id="CL2", cycle_id="XC1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.50, source="EXIT_SENTINEL_STOP_LOSS",
            position_episode_id="EP-CLOSED",
            created_at="2026-12-28T16:00:00+00:00",
        )
        with self.pipeline._get_connection() as conn:
            fresh = self.pipeline._resolve_or_create_episode_id(
                conn, "US.USAR", "BUY", reuse_active=True
            )
        self.assertTrue(fresh.startswith("EP-"))
        self.assertNotEqual(fresh, "EP-CLOSED")

    def test_resolve_scale_in_onto_legacy_null_keeps_null(self):
        """Scaling into an active NULL legacy episode returns None (does not mint or resurrect old EP)."""
        self._insert_order(
            client_order_id="LG-OLD", order_id="LGO", cycle_id="CLG0",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=6.50, position_episode_id="EP-OLD",
            created_at="2026-12-27T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="LG-CUR", order_id="LGC", cycle_id="CLG1",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.00, position_episode_id=None,
            created_at="2026-12-29T14:45:00+00:00",
        )
        with self.pipeline._get_connection() as conn:
            res = self.pipeline._resolve_or_create_episode_id(
                conn, "US.USAR", "BUY", reuse_active=True
            )
        self.assertIsNone(res)

    def test_resolve_does_not_reuse_episode_flattened_by_manual_liquidation(self):
        """An episode closed to net_qty=0 via MANUAL_LIQUIDATION must mint a fresh ID."""
        self._insert_order(
            client_order_id="MLC-1", order_id="MC1", cycle_id="CMC1",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.00, position_episode_id="EP-ML-CLOSED",
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="MLC-2", order_id="MC2", cycle_id="XMC1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.40, source="MANUAL_LIQUIDATION", position_episode_id="EP-ML-CLOSED",
            created_at="2026-12-28T16:00:00+00:00",
        )
        with self.pipeline._get_connection() as conn:
            res = self.pipeline._resolve_or_create_episode_id(
                conn, "US.USAR", "BUY", reuse_active=True
            )
        self.assertTrue(res.startswith("EP-"))
        self.assertNotEqual(res, "EP-ML-CLOSED")

    def test_scale_in_after_tp1_with_episode_id_stays_post_tp1(self):
        """Scale-in sharing EP-2 after EXIT_SENTINEL_TP1 stays in POST_TP1."""
        self._insert_order(
            client_order_id="SC-EP-1", order_id="SC1", cycle_id="CS1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            position_episode_id="EP-SC", created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="SC-EP-TP1", order_id="SC2", cycle_id="XS1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            position_episode_id="EP-SC", created_at="2026-12-29T15:00:00+00:00",
        )
        self._insert_order(
            client_order_id="SC-EP-ADD", order_id="SC3", cycle_id="CS2",
            symbol="US.USAR", order_side="BUY", quantity=10, dealt_qty=10,
            entry_price=7.70, sl_price=7.40, tp_price=8.30,
            position_episode_id="EP-SC", created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 30, "cost_price": 7.23, "nominal_price": 7.20}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.20, "price": 7.20}}
        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})
        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_wm("US.USAR")["phase"], "POST_TP1")


if __name__ == "__main__":
    unittest.main()
