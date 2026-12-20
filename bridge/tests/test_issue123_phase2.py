"""
Regression & BVA tests for Issue #123:
- Configurable allow_scale_in & retention policy getters
- Rule 3 delisted/non-tradable position exclusion
- DAY BUY rvol_15m >= min_rvol fail-closed gate
- daily_baseline INSERT OR IGNORE + circuit breaker latch
- exit_sentinel_watermarks PRE_TP1/POST_TP1 isolation & stale pruning
- Retention preview/cleanup/VACUUM guards & BVA bounds
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.agent_pipeline import AgentPipeline
from src.config import BridgeConfig
from src.hard_rules import HardRulesEngine


class TestIssue123Phase2(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.shared_dir = Path(self.tmpdir.name)
        self.config_db = self.shared_dir / "screener_config.sqlite"
        self.activity_db = self.shared_dir / "agent_activity.sqlite"
        self.baseline_db = self.shared_dir / "equity_baseline.sqlite"
        self._init_config_db()

        self.patch_shared = patch.object(BridgeConfig, "SHARED_DATA_DIR", self.shared_dir)
        self.patch_activity = patch.object(BridgeConfig, "AGENT_ACTIVITY_DB", self.activity_db)
        self.patch_baseline = patch.object(BridgeConfig, "EQUITY_BASELINE_DB", self.baseline_db)
        self.patch_shared.start()
        self.patch_activity.start()
        self.patch_baseline.start()

        self.pipeline = AgentPipeline(db_path=self.activity_db)
        self.hard_rules = self.pipeline.hard_rules_engine

    def tearDown(self) -> None:
        self.patch_shared.stop()
        self.patch_activity.stop()
        self.patch_baseline.stop()
        self.tmpdir.cleanup()

    def _init_config_db(self) -> None:
        conn = sqlite3.connect(str(self.config_db))
        conn.execute(
            """
            CREATE TABLE screener_config (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                min_rvol REAL NOT NULL DEFAULT 0.5,
                trading_enabled INTEGER NOT NULL DEFAULT 1,
                pause_buying INTEGER NOT NULL DEFAULT 0,
                allow_scale_in INTEGER NOT NULL DEFAULT 1,
                retention_enabled INTEGER NOT NULL DEFAULT 0,
                deliberations_retention_days INTEGER NOT NULL DEFAULT 14,
                cycles_retention_days INTEGER NOT NULL DEFAULT 30,
                keep_order_linked_deliberations INTEGER NOT NULL DEFAULT 1,
                prune_backup_files INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute("INSERT INTO screener_config (id) VALUES (1)")
        conn.commit()
        conn.close()

    def _update_config(self, **kwargs) -> None:
        conn = sqlite3.connect(str(self.config_db))
        sets = ", ".join(f"{k} = ?" for k in kwargs)
        conn.execute(f"UPDATE screener_config SET {sets} WHERE id = 1", tuple(kwargs.values()))
        conn.commit()
        conn.close()

    def test_allow_scale_in_config_toggle(self) -> None:
        self.assertTrue(BridgeConfig.get_allow_scale_in())
        self._update_config(allow_scale_in=0)
        self.assertFalse(self.pipeline.get_allow_scale_in_status())
        self._update_config(allow_scale_in=1)
        self.assertTrue(self.pipeline.get_allow_scale_in_status())

    def test_is_tradable_position_excludes_delisted(self) -> None:
        self.assertTrue(AgentPipeline._is_tradable_position({"code": "US.AAPL", "qty": 10}))
        self.assertFalse(AgentPipeline._is_tradable_position({"code": "US.BOW", "qty": 5, "is_delisted": True}))
        self.assertFalse(AgentPipeline._is_tradable_position({"code": "US.XYZ", "qty": 5, "is_tradable": False}))
        self.assertFalse(AgentPipeline._is_tradable_position(None))

    def test_daily_baseline_insert_or_ignore_and_cb_latch(self) -> None:
        td = "2026-12-18"
        created_first = self.hard_rules.ensure_daily_baseline(td, 100000.0)
        self.assertTrue(created_first)
        created_second = self.hard_rules.ensure_daily_baseline(td, 88000.0)
        self.assertFalse(created_second)
        self.assertEqual(self.hard_rules.get_verified_equity(td), 100000.0)

        # Drop > 5% latches circuit breaker
        self.hard_rules.update_current_equity(td, 94000.0)
        self.assertTrue(self.hard_rules.get_circuit_breaker_status(td))

        # Recovery later the same day must NOT unlatch circuit breaker
        self.hard_rules.update_current_equity(td, 99500.0)
        self.assertTrue(self.hard_rules.get_circuit_breaker_status(td))
        self.assertEqual(self.hard_rules.get_verified_equity(td), 99500.0)

    def test_watermark_phase_reset_and_stale_prune(self) -> None:
        # Pre-TP1 spike to 120.0
        hwm, lwm = self.pipeline._update_chandelier_watermark("US.NVDA", False, 100.0, phase="PRE_TP1")
        self.assertEqual((hwm, lwm), (100.0, 100.0))
        hwm, lwm = self.pipeline._update_chandelier_watermark("US.NVDA", False, 120.0, phase="PRE_TP1")
        self.assertEqual((hwm, lwm), (120.0, 100.0))

        # Transition into POST_TP1 resets watermark to current_price (105.0)
        hwm, lwm = self.pipeline._update_chandelier_watermark("US.NVDA", False, 105.0, phase="POST_TP1")
        self.assertEqual((hwm, lwm), (105.0, 105.0))

        # Track another symbol then prune stale
        self.pipeline._update_chandelier_watermark("US.OLD", False, 50.0, phase="PRE_TP1")
        pruned = self.pipeline._prune_stale_watermarks({"US.NVDA"})
        self.assertEqual(pruned, 1)

        with self.pipeline._get_connection() as conn:
            rows = [r["symbol"] for r in conn.execute("SELECT symbol FROM exit_sentinel_watermarks").fetchall()]
        self.assertEqual(rows, ["US.NVDA"])

    def _seed_retention_data(self, now: datetime) -> None:
        old_ts = (now - timedelta(days=45)).isoformat()
        fresh_ts = (now - timedelta(days=2)).isoformat()
        with self.pipeline._get_connection() as conn:
            conn.execute(
                "INSERT INTO simulation_cycles (cycle_id, created_at, status) VALUES (?, ?, 'COMPLETED')",
                ("CYC-OLD-NO-ORDER", old_ts),
            )
            conn.execute(
                "INSERT INTO simulation_cycles (cycle_id, created_at, status) VALUES (?, ?, 'COMPLETED')",
                ("CYC-OLD-WITH-ORDER", old_ts),
            )
            conn.execute(
                "INSERT INTO simulation_cycles (cycle_id, created_at, status) VALUES (?, ?, 'COMPLETED')",
                ("CYC-FRESH", fresh_ts),
            )
            conn.execute(
                """
                INSERT INTO agent_deliberations
                    (cycle_id, symbol, timestamp, stage_reached, final_decision,
                     tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit, order_id)
                VALUES (?, ?, ?, 'L3', 'REJECT', '{}', '{}', '{}', '{}', NULL)
                """,
                ("CYC-OLD-NO-ORDER", "US.AAA", old_ts),
            )
            conn.execute(
                """
                INSERT INTO agent_deliberations
                    (cycle_id, symbol, timestamp, stage_reached, final_decision,
                     tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit, order_id)
                VALUES (?, ?, ?, 'L3', 'BUY', '{}', '{}', '{}', '{}', 'ORD-123')
                """,
                ("CYC-OLD-WITH-ORDER", "US.BBB", old_ts),
            )
            conn.execute(
                """
                INSERT INTO agent_deliberations
                    (cycle_id, symbol, timestamp, stage_reached, final_decision,
                     tariq_analysis, nawwar_analysis, haziq_synthesis, danial_audit, order_id)
                VALUES (?, ?, ?, 'L3', 'HOLD', '{}', '{}', '{}', '{}', NULL)
                """,
                ("CYC-FRESH", "US.CCC", fresh_ts),
            )
            conn.commit()

        # Create old and fresh backup files
        old_bak = self.shared_dir / "agent_activity.sqlite.bak"
        old_bak.write_bytes(b"old-backup-data")
        old_mtime = (now - timedelta(days=45)).timestamp()
        os.utime(old_bak, (old_mtime, old_mtime))

        fresh_bak = self.shared_dir / "recent.backup"
        fresh_bak.write_bytes(b"fresh-backup")

    def test_retention_bva_bounds(self) -> None:
        for invalid in (0, -1, 366):
            with self.assertRaises(ValueError):
                self.pipeline.preview_retention_cleanup(overrides={"deliberations_retention_days": invalid})
            with self.assertRaises(ValueError):
                self.pipeline.preview_retention_cleanup(overrides={"cycles_retention_days": invalid})
        ok_min = self.pipeline.preview_retention_cleanup(overrides={"deliberations_retention_days": 1, "cycles_retention_days": 1})
        ok_max = self.pipeline.preview_retention_cleanup(overrides={"deliberations_retention_days": 365, "cycles_retention_days": 365})
        self.assertTrue(ok_min["dry_run"])
        self.assertTrue(ok_max["dry_run"])

    def test_retention_preview_cleanup_and_backup_policy(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
        self._seed_retention_data(now)

        # Keep order-linked=True, prune_backup_files=False
        preview = self.pipeline.preview_retention_cleanup(
            overrides={
                "deliberations_retention_days": 14,
                "cycles_retention_days": 30,
                "keep_order_linked_deliberations": True,
                "prune_backup_files": False,
            },
            now_utc=now,
        )
        self.assertEqual(preview["would_delete"]["deliberations"], 1)
        self.assertEqual(preview["would_delete"]["cycles"], 1)
        self.assertEqual(preview["would_delete"]["backup_files"], 0)
        self.assertEqual(preview["preserved_order_linked_deliberations"], 1)

        res = self.pipeline.run_retention_cleanup(
            overrides={
                "deliberations_retention_days": 14,
                "cycles_retention_days": 30,
                "keep_order_linked_deliberations": True,
                "prune_backup_files": False,
            },
            run_vacuum=True,
            now_utc=now,
        )
        self.assertEqual(res["deleted"]["deliberations"], 1)
        self.assertEqual(res["deleted"]["cycles"], 1)
        self.assertEqual(res["deleted"]["backup_files"], 0)
        self.assertEqual(res["vacuum_status"], "completed")
        self.assertTrue((self.shared_dir / "agent_activity.sqlite.bak").exists())

        # Second run with 0 deletions skips VACUUM
        res2 = self.pipeline.run_retention_cleanup(
            overrides={
                "deliberations_retention_days": 14,
                "cycles_retention_days": 30,
                "keep_order_linked_deliberations": True,
                "prune_backup_files": True,
            },
            run_vacuum=True,
            now_utc=now,
        )
        self.assertEqual(res2["deleted"]["deliberations"], 0)
        self.assertEqual(res2["deleted"]["backup_files"], 1)
        self.assertEqual(res2["vacuum_status"], "skipped_no_deletions")
        self.assertFalse((self.shared_dir / "agent_activity.sqlite.bak").exists())
        self.assertTrue((self.shared_dir / "recent.backup").exists())

    def test_retention_vacuum_skipped_when_cycle_active(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
        self._seed_retention_data(now)
        with self.pipeline._get_connection() as conn:
            conn.execute(
                "INSERT INTO simulation_cycles (cycle_id, created_at, status) VALUES ('CYC-ACTIVE', ?, 'RUNNING')",
                (now.isoformat(),),
            )
            conn.commit()
        res = self.pipeline.run_retention_cleanup(
            overrides={"deliberations_retention_days": 14, "cycles_retention_days": 30},
            run_vacuum=True,
            now_utc=now,
        )
        self.assertEqual(res["vacuum_status"], "skipped_active_cycle")

    def test_day_rvol_gate_blocks_low_and_missing_rvol(self) -> None:
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_account_equity.return_value = 100000.0
        mock_client.query_positions.return_value = [
            {"code": "US.BOW", "qty": 10, "is_delisted": True, "is_tradable": False, "cost_price": 10.0, "nominal_price": 10.0},
            {"code": "US.AAPL", "qty": 5, "is_delisted": False, "is_tradable": True, "cost_price": 150.0, "nominal_price": 152.0},
        ]
        self.pipeline.moomoo_client = mock_client
        self.pipeline.dispatcher = MagicMock()
        self.pipeline.dispatcher.dispatch_l1_agents.return_value = {"status": "DISPATCHED"}
        self._update_config(min_rvol=0.5, allow_scale_in=0)

        watchlist = [
            {"symbol": "US.LOW", "price": 20.0, "rvol_15m": 0.35},
            {"symbol": "US.EDGE", "price": 20.0, "rvol_15m": 0.49},
            {"symbol": "US.NONE", "price": 20.0},
            {"symbol": "US.PASS", "price": 20.0, "rvol_15m": 0.50},
            {"symbol": "US.AAPL", "price": 152.0, "rvol_15m": 0.80},
        ]

        with patch.object(self.pipeline, "load_watchlist_candidates", return_value=watchlist), \
             patch.object(self.pipeline, "_filter_watchlist_changes", return_value=(watchlist, 0)):
            self.pipeline._execute_dispatch_pipeline_cycle_body(trading_mode="DAY", include_active_positions=True)

        import json
        with self.pipeline._get_connection() as conn:
            cyc = conn.execute("SELECT monitored_positions FROM simulation_cycles ORDER BY id DESC LIMIT 1").fetchone()
            rows = conn.execute("SELECT symbol, flow_type, candidate_json FROM pipeline_candidates").fetchall()

        # US.BOW (delisted) must be excluded from monitored_positions count
        self.assertEqual(cyc["monitored_positions"], 1)
        buy_syms = [r["symbol"] for r in rows if r["flow_type"] == "BUY"]
        self.assertNotIn("US.LOW", buy_syms)
        self.assertNotIn("US.EDGE", buy_syms)
        self.assertNotIn("US.NONE", buy_syms)
        self.assertIn("US.PASS", buy_syms)
        aapl_row = next(r for r in rows if r["symbol"] == "US.AAPL")
        aapl = json.loads(aapl_row["candidate_json"])
        self.assertFalse(aapl["allow_scale_in"])
        # daily_baseline must have auto-initialized from broker_equity
        today_ny = datetime.now(timezone.utc).astimezone(__import__("zoneinfo").ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
        self.assertEqual(self.hard_rules.get_verified_equity(today_ny), 100000.0)


if __name__ == "__main__":
    unittest.main()
