"""
Unit, Boundary Value Analysis (BVA), and E2E tests for Watchlist Change & Cooldown Filter.
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig


class TestWatchlistChangeFilterBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.db_path = self.tmp_path / "test_agent_activity.sqlite"
        self.watchlist_path = self.tmp_path / "watchlist.json"

        self.mock_moomoo = MagicMock()
        self.mock_moomoo.is_connected.return_value = False
        self.mock_moomoo.query_positions.return_value = []
        self.mock_moomoo.get_account_info.return_value = {"total_assets": 100000.0}
        self.mock_moomoo.get_account_equity.return_value = 100000.0

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_moomoo)
        self.pipeline.get_pause_buying_status = MagicMock(return_value=False)
        self.pipeline.get_new_stock_buying_limit = MagicMock(return_value=5000.0)
        self.pipeline.get_max_buying_power_limit = MagicMock(return_value=100000.0)

        self._orig_watchlist_path = BridgeConfig.WATCHLIST_PATH
        self._orig_cooldown = BridgeConfig.WATCHLIST_COOLDOWN_MINUTES
        self._orig_price_delta = BridgeConfig.WATCHLIST_PRICE_DELTA_PCT
        self._orig_rvol_delta = BridgeConfig.WATCHLIST_RVOL_DELTA_PCT

        BridgeConfig.WATCHLIST_PATH = self.watchlist_path
        BridgeConfig.WATCHLIST_COOLDOWN_MINUTES = 30
        BridgeConfig.WATCHLIST_PRICE_DELTA_PCT = 1.5
        BridgeConfig.WATCHLIST_RVOL_DELTA_PCT = 25.0

    def tearDown(self):
        BridgeConfig.WATCHLIST_PATH = self._orig_watchlist_path
        BridgeConfig.WATCHLIST_COOLDOWN_MINUTES = self._orig_cooldown
        BridgeConfig.WATCHLIST_PRICE_DELTA_PCT = self._orig_price_delta
        BridgeConfig.WATCHLIST_RVOL_DELTA_PCT = self._orig_rvol_delta
        if hasattr(self, "pipeline") and self.pipeline is not None:
            self.pipeline.close()
        self.tmp_dir.cleanup()

    def _write_watchlist(self, items):
        self.watchlist_path.write_text(json.dumps({"watchlist": items}), encoding="utf-8")

    # =========================================================================
    # 1. BVA: Cooldown Time Boundary (29m59s vs 30m00s)
    # =========================================================================
    def test_bva_cooldown_time_boundary(self):
        t0 = datetime(2026, 12, 18, 15, 0, 0, tzinfo=timezone.utc)
        self.pipeline._record_watchlist_dispatch([{"symbol": "US.RNW", "price": 10.0, "rvol": 2.0}], t0)

        # 29m59s later -> skip
        kept_before, skipped_before = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.RNW", "price": 10.0, "rvol": 2.0}],
            t0 + timedelta(minutes=29, seconds=59),
        )
        self.assertEqual(len(kept_before), 0)
        self.assertEqual(skipped_before, 1)

        # 30m00s later -> keep
        kept_at, skipped_at = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.RNW", "price": 10.0, "rvol": 2.0}],
            t0 + timedelta(minutes=30),
        )
        self.assertEqual([c["symbol"] for c in kept_at], ["US.RNW"])
        self.assertEqual(skipped_at, 0)

    # =========================================================================
    # 2. BVA: Price Delta Boundary (1.49% vs 1.50%)
    # =========================================================================
    def test_bva_price_delta_boundary(self):
        t0 = datetime(2026, 12, 18, 15, 0, 0, tzinfo=timezone.utc)
        self.pipeline._record_watchlist_dispatch([{"symbol": "US.JAN", "price": 100.0, "rvol": 2.0}], t0)

        # +1.49% -> skip
        kept_low, skipped_low = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.JAN", "price": 101.49, "rvol": 2.0}],
            t0 + timedelta(minutes=5),
        )
        self.assertEqual(len(kept_low), 0)
        self.assertEqual(skipped_low, 1)

        # +1.50% -> keep
        kept_hit, skipped_hit = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.JAN", "price": 101.50, "rvol": 2.0}],
            t0 + timedelta(minutes=5),
        )
        self.assertEqual([c["symbol"] for c in kept_hit], ["US.JAN"])
        self.assertEqual(skipped_hit, 0)

    # =========================================================================
    # 3. BVA: RVOL Delta Boundary (+24.9% vs +25.0%)
    # =========================================================================
    def test_bva_rvol_delta_boundary(self):
        t0 = datetime(2026, 12, 18, 15, 0, 0, tzinfo=timezone.utc)
        self.pipeline._record_watchlist_dispatch([{"symbol": "US.SLN", "price": 20.0, "rvol": 2.0}], t0)

        # +24.9% (2.498) -> skip
        kept_low, skipped_low = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.SLN", "price": 20.0, "rvol": 2.498}],
            t0 + timedelta(minutes=5),
        )
        self.assertEqual(len(kept_low), 0)
        self.assertEqual(skipped_low, 1)

        # +25.0% (2.50) -> keep
        kept_hit, skipped_hit = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.SLN", "price": 20.0, "rvol": 2.50}],
            t0 + timedelta(minutes=5),
        )
        self.assertEqual([c["symbol"] for c in kept_hit], ["US.SLN"])
        self.assertEqual(skipped_hit, 0)

    # =========================================================================
    # 4. Branch: Trading Day Reset & Disabled Cooldown (0)
    # =========================================================================
    def test_new_trading_day_resets_and_zero_disables_filter(self):
        t_day1 = datetime(2026, 12, 18, 20, 55, 0, tzinfo=timezone.utc)  # 15:55 ET Dec 18
        t_day2 = datetime(2026, 12, 19, 14, 30, 0, tzinfo=timezone.utc)  # 09:30 ET Dec 19
        self.pipeline._record_watchlist_dispatch([{"symbol": "US.FROG", "price": 30.0, "rvol": 1.5}], t_day1)

        # Different trading day -> keep even if price unchanged
        kept_day2, skipped_day2 = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.FROG", "price": 30.0, "rvol": 1.5}],
            t_day2,
        )
        self.assertEqual([c["symbol"] for c in kept_day2], ["US.FROG"])
        self.assertEqual(skipped_day2, 0)

        # Disabled cooldown (0) -> keep immediately
        self.pipeline._record_watchlist_dispatch([{"symbol": "US.FROG", "price": 30.0, "rvol": 1.5}], t_day2)
        BridgeConfig.WATCHLIST_COOLDOWN_MINUTES = 0
        kept_off, skipped_off = self.pipeline._filter_watchlist_changes(
            [{"symbol": "US.FROG", "price": 30.0, "rvol": 1.5}],
            t_day2 + timedelta(minutes=1),
        )
        self.assertEqual([c["symbol"] for c in kept_off], ["US.FROG"])
        self.assertEqual(skipped_off, 0)

    # =========================================================================
    # 5. E2E: Real dispatch_pipeline_cycle skips unchanged & keeps SELL/new
    # =========================================================================
    def test_e2e_dispatch_pipeline_cycle_change_filter(self):
        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "triggered"},
            "l1_nawwar": {"status": "triggered"},
        }

        self._write_watchlist([
            {"symbol": "US.RNW", "price": 10.0, "rvol": 2.0},
            {"symbol": "US.CRTO", "price": 25.0, "rvol": 1.8},
        ])

        t1 = datetime(2026, 12, 18, 15, 0, 0, tzinfo=timezone.utc)
        t2 = t1 + timedelta(minutes=5)
        t3 = t1 + timedelta(minutes=10)

        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = t1
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            res1 = self.pipeline.dispatch_pipeline_cycle(wake_agents=True)

        self.assertEqual(res1["status"], "DISPATCHED_TO_PAPERCLIP")
        self.assertEqual(res1["candidates_dispatched"], 2)
        self.assertEqual(self.pipeline.dispatcher.dispatch_l1_agents.call_count, 1)

        with self.pipeline._get_connection() as conn:
            conn.execute("UPDATE simulation_cycles SET status = 'COMPLETED' WHERE cycle_id = ?", (res1["cycle_id"],))
            conn.commit()

        # Cycle 2: exact same watchlist 5m later -> skipped -> NO_CANDIDATES, 0 wakeups
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = t2
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            res2 = self.pipeline.dispatch_pipeline_cycle(wake_agents=True)

        self.assertEqual(res2["status"], "NO_CANDIDATES")
        self.assertEqual(res2["candidates_dispatched"], 0)
        self.assertEqual(self.pipeline.dispatcher.dispatch_l1_agents.call_count, 1)

        # Cycle 3: 1 new symbol (US.JAN) added -> only US.JAN dispatched
        self._write_watchlist([
            {"symbol": "US.RNW", "price": 10.0, "rvol": 2.0},
            {"symbol": "US.CRTO", "price": 25.0, "rvol": 1.8},
            {"symbol": "US.JAN", "price": 15.0, "rvol": 3.0},
        ])
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = t3
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            res3 = self.pipeline.dispatch_pipeline_cycle(wake_agents=True)

        self.assertEqual(res3["status"], "DISPATCHED_TO_PAPERCLIP")
        self.assertEqual([c["symbol"] for c in res3["candidates"]], ["US.JAN"])
        self.assertEqual(self.pipeline.dispatcher.dispatch_l1_agents.call_count, 2)

        with self.pipeline._get_connection() as conn:
            conn.execute("UPDATE simulation_cycles SET status = 'COMPLETED' WHERE cycle_id = ?", (res3["cycle_id"],))
            conn.commit()

        # Explicit candidates=[...] bypasses filter
        res_explicit = self.pipeline.dispatch_pipeline_cycle(
            candidates=[{"symbol": "US.RNW", "price": 10.0}],
            wake_agents=True,
        )
        self.assertEqual(res_explicit["status"], "DISPATCHED_TO_PAPERCLIP")
        self.assertEqual([c["symbol"] for c in res_explicit["candidates"]], ["US.RNW"])
        self.assertEqual(self.pipeline.dispatcher.dispatch_l1_agents.call_count, 3)

    def test_e2e_held_position_sell_monitoring_never_suppressed(self):
        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {
            "l1_tariq": {"status": "triggered"},
            "l1_nawwar": {"status": "triggered"},
        }
        self._write_watchlist([{"symbol": "US.RNW", "price": 10.0, "rvol": 2.0}])
        t1 = datetime(2026, 12, 18, 15, 0, 0, tzinfo=timezone.utc)
        self.pipeline._record_watchlist_dispatch([{"symbol": "US.RNW", "price": 10.0, "rvol": 2.0}], t1)

        # US.RNW is held; BUY scale-in is skipped by cooldown, but SELL monitoring must run
        self.mock_moomoo.is_connected.return_value = True
        self.mock_moomoo.query_positions.return_value = [
            {"code": "US.RNW", "qty": 10, "can_sell_qty": 10, "nominal_price": 10.0, "cost_price": 9.8, "is_tradable": True}
        ]
        with patch("bridge.src.agent_pipeline.datetime") as mock_dt:
            mock_dt.now.return_value = t1 + timedelta(minutes=5)
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            res = self.pipeline.dispatch_pipeline_cycle(include_active_positions=True, wake_agents=True)

        self.assertEqual(res["status"], "DISPATCHED_TO_PAPERCLIP")
        self.assertEqual(res["flow_type"], "SELL")
        self.assertEqual([c["symbol"] for c in res["candidates"]], ["US.RNW"])


if __name__ == "__main__":
    unittest.main()
