"""Unit & BVA tests for configurable entry_start and entry_cutoff settings."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date, time
from pathlib import Path
from unittest.mock import patch

from bridge.src.backtest_engine import BacktestConfig
from bridge.src.backtest_simulator import load_active_screener_config, resolve_sim_session_window
from bridge.src.config import BridgeConfig
from bridge.src.hard_rules import resolve_rule6_window


def _make_full_day_schedule(d: date) -> dict:
    return {
        "source": "moomoo_opend",
        "is_trading_day": True,
        "trade_date_type": "WHOLE",
        "date": d.isoformat(),
        "regular_open": "09:30:00",
        "regular_close": "16:00:00",
        "day_eod_cutoff": "15:50:00",
    }


def _make_half_day_schedule(d: date) -> dict:
    return {
        "source": "moomoo_opend",
        "is_trading_day": True,
        "trade_date_type": "HALF",
        "date": d.isoformat(),
        "regular_open": "09:30:00",
        "regular_close": "13:00:00",
        "day_eod_cutoff": "12:50:00",
    }


class TestEntryWindowSettings(unittest.TestCase):
    def _create_screener_db(self, tmpdir: Path, entry_start=None, entry_cutoff=None) -> Path:
        db_path = tmpdir / "screener_config.sqlite"
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY,
                trading_mode TEXT,
                min_price REAL,
                max_price REAL,
                min_rvol REAL,
                max_rvol REAL,
                min_volume REAL,
                max_candidates_per_lane INTEGER,
                max_buying_power REAL,
                scan_interval_seconds INTEGER,
                entry_start TEXT,
                entry_cutoff TEXT,
                mode_exit_enforcement_enabled INTEGER,
                allow_scale_in INTEGER
            )
            """
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO screener_config
            (id, trading_mode, min_price, max_price, min_rvol, max_rvol, min_volume,
             max_candidates_per_lane, max_buying_power, scan_interval_seconds,
             entry_start, entry_cutoff, mode_exit_enforcement_enabled, allow_scale_in)
            VALUES (1, 'DAY', 10.0, NULL, 1.3, 20.0, 1000000.0, 5, 100000.0, 300, ?, ?, 0, 1)
            """,
            (entry_start, entry_cutoff),
        )
        conn.commit()
        conn.close()
        return db_path

    def test_parse_entry_time_bva(self) -> None:
        self.assertEqual(BridgeConfig._parse_entry_time_ny("09:30:00", "entry_start", "09:45:00"), time(9, 30, 0))
        self.assertEqual(BridgeConfig._parse_entry_time_ny("15:50:00", "entry_cutoff", "14:45:00"), time(15, 50, 0))
        self.assertEqual(BridgeConfig._parse_entry_time_ny("10:05", "entry_start", "09:45:00"), time(10, 5, 0))
        # Out-of-bounds / malformed / bool / empty fall back safely
        for bad in ("09:29:59", "15:50:01", "16:00:00", "25:00:00", "abc", "", "   ", True, False, None):
            self.assertEqual(
                BridgeConfig._parse_entry_time_ny(bad, "entry_start", "09:45:00"),
                time(9, 45, 0),
                f"Expected fallback for {bad!r}",
            )

    def test_dynamic_db_override_and_mode_scoring_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            self._create_screener_db(tmpdir, "10:00:00", "13:30:00")
            with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmpdir):
                self.assertEqual(BridgeConfig.get_entry_start(), time(10, 0, 0))
                self.assertEqual(BridgeConfig.get_entry_cutoff(), time(13, 30, 0))
                day_rules = BridgeConfig.get_mode_scoring_rules("DAY")
                self.assertEqual(day_rules["entry_window_ny"], "10:00 - 13:30 NY")
                swing_rules = BridgeConfig.get_mode_scoring_rules("SWING")
                self.assertEqual(swing_rules["entry_window_ny"], "09:30 - 16:00 NY")

    def test_inverted_db_window_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            self._create_screener_db(tmpdir, "14:45:00", "14:45:00")
            with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmpdir):
                self.assertEqual(BridgeConfig.get_entry_start(), time(9, 45, 0))
                self.assertEqual(BridgeConfig.get_entry_cutoff(), time(14, 45, 0))
            self._create_screener_db(tmpdir, "15:00:00", "12:00:00")
            with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmpdir):
                self.assertEqual(BridgeConfig.get_entry_start(), time(9, 45, 0))
                self.assertEqual(BridgeConfig.get_entry_cutoff(), time(14, 45, 0))

    def test_rule6_window_respects_overrides_and_clamps(self) -> None:
        d = date(2026, 12, 22)
        full = _make_full_day_schedule(d)
        half = _make_half_day_schedule(d)

        # Custom DAY window within bounds
        w = resolve_rule6_window(full, "DAY", False, d, entry_start=time(10, 15, 0), entry_cutoff=time(13, 30, 0))
        self.assertTrue(w["is_open"])
        self.assertEqual(w["start"], time(10, 15, 0))
        self.assertEqual(w["cutoff"], time(13, 30, 0))

        # Lower-bound clamp to regular_open (09:30:00)
        w_low = resolve_rule6_window(full, "DAY", False, d, entry_start=time(9, 0, 0), entry_cutoff=time(14, 0, 0))
        self.assertTrue(w_low["is_open"])
        self.assertEqual(w_low["start"], time(9, 30, 0))

        # Full-day upper-bound clamp to day_eod_cutoff - 60m (14:50:00)
        w_high = resolve_rule6_window(full, "DAY", False, d, entry_start=time(9, 45, 0), entry_cutoff=time(15, 45, 0))
        self.assertTrue(w_high["is_open"])
        self.assertEqual(w_high["cutoff"], time(14, 50, 0))

        # Half-day upper-bound clamp to 12:50 - 60m = 11:50:00
        w_half = resolve_rule6_window(half, "DAY", False, d, entry_start=time(9, 45, 0), entry_cutoff=time(14, 45, 0))
        self.assertTrue(w_half["is_open"])
        self.assertEqual(w_half["cutoff"], time(11, 50, 0))

        # Window too short after clamp -> closed
        w_short = resolve_rule6_window(half, "DAY", False, d, entry_start=time(12, 0, 0), entry_cutoff=time(14, 45, 0))
        self.assertFalse(w_short["is_open"])
        self.assertEqual(w_short["reason"], "WINDOW_TOO_SHORT")

        # SWING BUY and SELL remain unaffected
        w_swing = resolve_rule6_window(full, "SWING", False, d, entry_start=time(11, 0, 0), entry_cutoff=time(12, 0, 0))
        self.assertEqual((w_swing["start"], w_swing["cutoff"]), (time(9, 30, 0), time(16, 0, 0)))
        w_sell = resolve_rule6_window(full, "DAY", True, d, entry_start=time(11, 0, 0), entry_cutoff=time(12, 0, 0))
        self.assertEqual((w_sell["start"], w_sell["cutoff"]), (time(9, 30, 0), time(16, 0, 0)))

    def test_load_active_screener_config_and_sim_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            db_path = self._create_screener_db(tmpdir, "10:15:00", "13:45:00")
            loaded = load_active_screener_config(db_path)
            self.assertEqual(loaded["entry_start"], "10:15:00")
            self.assertEqual(loaded["entry_cutoff"], "13:45:00")

            cfg = BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", trading_mode="DAY")
            ws, wc, eod = resolve_sim_session_window(
                date(2026, 12, 22),
                "DAY",
                cfg,
                base_start=time(10, 15, 0),
                base_cutoff=time(13, 45, 0),
            )
            self.assertEqual((ws, wc, eod), (time(10, 15, 0), time(13, 45, 0), time(15, 50, 0)))

    def test_backtest_api_partial_override_preflight_422(self) -> None:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from bridge.src.routes import backtest as bt_routes
        from bridge.src.security import authenticate_request

        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)
            self._create_screener_db(tmpdir, "11:00:00", "13:00:00")
            src_db = tmpdir / "agent_activity.sqlite"
            src_db.touch()

            class _FakeStore:
                source_db_path = src_db

                def submit_run(self, **kwargs):
                    return {"run_id": "ok-run", "status": "PENDING"}

            app = FastAPI()
            app.include_router(bt_routes.router)
            app.dependency_overrides[authenticate_request] = lambda: "tester"
            client = TestClient(app)

            with patch.object(bt_routes, "_get_store_safe", return_value=_FakeStore()):
                # Partial override entry_start=13:30:00 vs stored entry_cutoff=13:00:00 -> 422
                resp_bad = client.post(
                    "/api/v1/backtest/run",
                    json={
                        "from_date": "2026-12-22",
                        "to_date": "2026-12-22",
                        "trading_mode": "DAY",
                        "engine_mode": "full_system",
                        "entry_start": "13:30:00",
                    },
                )
                self.assertEqual(resp_bad.status_code, 422, resp_bad.text)

                # Partial override entry_cutoff=10:30:00 vs stored entry_start=11:00:00 -> 422
                resp_bad2 = client.post(
                    "/api/v1/backtest/run",
                    json={
                        "from_date": "2026-12-22",
                        "to_date": "2026-12-22",
                        "trading_mode": "DAY",
                        "engine_mode": "full_system",
                        "entry_cutoff": "10:30:00",
                    },
                )
                self.assertEqual(resp_bad2.status_code, 422, resp_bad2.text)

                # Valid partial override entry_start=11:30:00 vs stored entry_cutoff=13:00:00 -> 202
                resp_ok = client.post(
                    "/api/v1/backtest/run",
                    json={
                        "from_date": "2026-12-22",
                        "to_date": "2026-12-22",
                        "trading_mode": "DAY",
                        "engine_mode": "full_system",
                        "entry_start": "11:30:00",
                    },
                )
                self.assertEqual(resp_ok.status_code, 202, resp_ok.text)

                # Non-default stored window (15:00:00 - 15:40:00): partial override entry_start=15:00:00 -> 202
                self._create_screener_db(tmpdir, "15:00:00", "15:40:00")
                resp_late_ok = client.post(
                    "/api/v1/backtest/run",
                    json={
                        "from_date": "2026-12-22",
                        "to_date": "2026-12-22",
                        "trading_mode": "DAY",
                        "engine_mode": "full_system",
                        "entry_start": "15:00:00",
                    },
                )
                self.assertEqual(resp_late_ok.status_code, 202, resp_late_ok.text)

                # SWING inverted partial override (entry_start=16:00:00, blank cutoff) -> 422
                resp_swing_bad = client.post(
                    "/api/v1/backtest/run",
                    json={
                        "from_date": "2026-12-22",
                        "to_date": "2026-12-22",
                        "trading_mode": "SWING",
                        "engine_mode": "full_system",
                        "entry_start": "16:00:00",
                    },
                )
                self.assertEqual(resp_swing_bad.status_code, 422, resp_swing_bad.text)

                # Stored DAY entry_cutoff=13:00:00 with eod_cutoff=14:00:00 and blank entry_cutoff -> 202
                self._create_screener_db(tmpdir, "09:45:00", "13:00:00")
                resp_eod_ok = client.post(
                    "/api/v1/backtest/run",
                    json={
                        "from_date": "2026-12-22",
                        "to_date": "2026-12-22",
                        "trading_mode": "DAY",
                        "engine_mode": "full_system",
                        "eod_cutoff": "14:00:00",
                    },
                )
                self.assertEqual(resp_eod_ok.status_code, 202, resp_eod_ok.text)

    def test_validate_all_forwards_entry_window_overrides(self) -> None:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from bridge.src.hard_rules import HardRuleViolation, HardRulesEngine, OrderRequest

        ny = ZoneInfo("America/New_York")
        d = date(2026, 12, 22)
        sched = _make_full_day_schedule(d)
        with tempfile.TemporaryDirectory() as tmp:
            engine = HardRulesEngine(db_path=Path(tmp) / "rules.sqlite")
            mcache = {"AAPL": {"adv_20": 5_000_000}}

            # Widened window (09:30:00 - 15:00:00): 09:35 NY BUY must PASS
            order_early = OrderRequest(
                client_order_id="ew-wide-1",
                symbol="AAPL",
                order_side="BUY",
                entry_price=100.0,
                stop_loss_price=98.0,
                quantity=10,
                trading_mode="DAY",
            )
            res = engine.validate_all(
                order=order_early,
                account_equity=100_000.0,
                trade_date=d.isoformat(),
                current_equity=100_000.0,
                check_time_ny=datetime(2026, 12, 22, 9, 35, 0, tzinfo=ny),
                market_data_cache=mcache,
                session_schedule=sched,
                entry_start=time(9, 30, 0),
                entry_cutoff=time(15, 0, 0),
            )
            self.assertTrue(res["valid"])

            # Tightened window (10:00:00 - 12:00:00): 12:05 NY BUY must FAIL RULE_6
            order_late = OrderRequest(
                client_order_id="ew-tight-1",
                symbol="AAPL",
                order_side="BUY",
                entry_price=100.0,
                stop_loss_price=98.0,
                quantity=10,
                trading_mode="DAY",
            )
            with self.assertRaises(HardRuleViolation) as ctx:
                engine.validate_all(
                    order=order_late,
                    account_equity=100_000.0,
                    trade_date=d.isoformat(),
                    current_equity=100_000.0,
                    check_time_ny=datetime(2026, 12, 22, 12, 5, 0, tzinfo=ny),
                    market_data_cache=mcache,
                    session_schedule=sched,
                    entry_start=time(10, 0, 0),
                    entry_cutoff=time(12, 0, 0),
                )
            self.assertEqual(ctx.exception.rule_code, "RULE_6")


if __name__ == "__main__":
    unittest.main()
