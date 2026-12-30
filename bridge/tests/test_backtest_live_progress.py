"""Tests for backtest live progress, streaming partial results, and cooperative cancellation."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from bridge.src.backtest_cache import BacktestKlineCache
from bridge.src.backtest_engine import BacktestConfig
from bridge.src.backtest_providers import call_paperclip_agent_llm
from bridge.src.backtest_simulator import (
    BacktestCancelledError,
    _clamp_progress_pct,
    run_full_system_backtest,
)
from bridge.src.backtest_store import BacktestRunStore


def _make_sample_intraday_bars(date_str: str = "2026-12-29", count: int = 30):
    bars = []
    hour = 9
    minute = 30
    price = 100.0
    for i in range(count):
        bars.append(
            {
                "time": f"{date_str} {hour:02d}:{minute:02d}:00",
                "open": price,
                "high": price + 0.5,
                "low": price - 0.3,
                "close": price + 0.2,
                "volume": 50_000 + i * 1000,
            }
        )
        price += 0.1
        minute += 5
        if minute >= 60:
            minute -= 60
            hour += 1
    return bars


def _init_source_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS screener_config (
                id INTEGER PRIMARY KEY,
                trading_mode TEXT,
                min_price REAL,
                min_rvol REAL,
                min_volume REAL,
                max_candidates_per_lane INTEGER,
                scan_interval_seconds INTEGER
            )
            """
        )
        conn.execute(
            "INSERT INTO screener_config VALUES (1, 'DAY', 5.0, 0.0, 100000, 5, 300)"
        )
        conn.commit()
    finally:
        conn.close()


class TestBacktestLiveProgressAndCancel(unittest.TestCase):
    def test_clamp_progress_pct_bva(self):
        self.assertEqual(_clamp_progress_pct(-5.0), 0.0)
        self.assertEqual(_clamp_progress_pct(0.0), 0.0)
        self.assertEqual(_clamp_progress_pct(42.349), 42.3)
        self.assertEqual(_clamp_progress_pct(100.0), 100.0)
        self.assertEqual(_clamp_progress_pct(150.0), 100.0)
        self.assertEqual(_clamp_progress_pct(float("nan")), 0.0)
        self.assertEqual(_clamp_progress_pct(float("inf")), 0.0)
        self.assertEqual(_clamp_progress_pct(float("-inf")), 0.0)

    def test_simulator_emits_progress_and_final_100(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            bars = _make_sample_intraday_bars("2026-12-29", count=20)
            cache = BacktestKlineCache(
                cache_db_path=cache_db,
                fetcher=lambda sym, interval, s, e: {"status": "OK", "is_complete": True, "error": None, "candles": bars},
                allow_fetch=True,
            )
            cfg = BacktestConfig(
                from_date="2026-12-29",
                to_date="2026-12-29",
                trading_mode="DAY",
                interval="5m",
                starting_equity=10000.0,
            )
            seen = []

            def on_prog(prog, snapshot, force=False):
                seen.append((prog["phase"], prog["progress_pct"], prog.get("sim_time"), snapshot is not None, force))

            result = run_full_system_backtest(
                src_db,
                cache,
                cfg,
                symbols=["US.NVDA"],
                on_progress=on_prog,
            )
            self.assertGreaterEqual(len(seen), 2)
            self.assertEqual(seen[0][0], "FETCHING_BARS")
            for _, pct, _, _, _ in seen:
                self.assertGreaterEqual(pct, 0.0)
                self.assertLessEqual(pct, 100.0)
            self.assertEqual(result["meta"]["progress"]["phase"], "COMPLETED")
            self.assertEqual(result["meta"]["progress"]["progress_pct"], 100.0)

    def test_simulator_cooperative_cancel_keeps_partial_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            bars = _make_sample_intraday_bars("2026-12-29", count=25)
            cache = BacktestKlineCache(
                cache_db_path=cache_db,
                fetcher=lambda sym, interval, s, e: {"status": "OK", "is_complete": True, "error": None, "candles": bars},
                allow_fetch=True,
            )
            cfg = BacktestConfig(
                from_date="2026-12-29",
                to_date="2026-12-29",
                trading_mode="DAY",
                interval="5m",
                starting_equity=10000.0,
            )
            cancel_ev = threading.Event()

            def on_prog(prog, snapshot, force=False):
                if prog["phase"] == "SIMULATING":
                    cancel_ev.set()

            with self.assertRaises(BacktestCancelledError) as ctx:
                run_full_system_backtest(
                    src_db,
                    cache,
                    cfg,
                    symbols=["US.NVDA"],
                    on_progress=on_prog,
                    cancel_event=cancel_ev,
                )
            partial = ctx.exception.partial_result
            self.assertIsInstance(partial, dict)
            self.assertEqual(partial["meta"]["progress"]["phase"], "CANCELLED")
            self.assertTrue(partial["meta"]["progress"]["cancel_requested"])

    def test_legacy_db_migrates_progress_json_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)

            conn = sqlite3.connect(str(runs_db))
            try:
                conn.execute(
                    """
                    CREATE TABLE backtest_runs (
                        run_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        params_json TEXT NOT NULL,
                        summary_json TEXT,
                        result_json TEXT,
                        error TEXT,
                        caller TEXT,
                        created_at TEXT NOT NULL,
                        started_at TEXT,
                        finished_at TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO backtest_runs (run_id, status, params_json, created_at)
                    VALUES ('bt-legacy1', 'COMPLETED', '{}', '2026-12-01T00:00:00+00:00')
                    """
                )
                conn.commit()
            finally:
                conn.close()

            store = BacktestRunStore(runs_db_path=runs_db, source_db_path=src_db, cache_db_path=cache_db)
            try:
                got = store.get_run("bt-legacy1")
                self.assertIsNotNone(got)
                self.assertEqual(got["status"], "COMPLETED")
                self.assertIsNone(got["progress"])
            finally:
                store.shutdown(wait=False, cancel_futures=True)

    def test_store_cancel_pending_running_replay_completed_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)

            store = BacktestRunStore(runs_db_path=runs_db, source_db_path=src_db, cache_db_path=cache_db)
            try:
                now = "2026-12-29T10:00:00+00:00"
                conn = store._connect()
                with conn:
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-pend", "PENDING", json.dumps({"engine_mode": "full_system"}), now),
                    )
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-rep", "RUNNING", json.dumps({"engine_mode": "replay"}), now),
                    )
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-done", "COMPLETED", json.dumps({"engine_mode": "full_system"}), now),
                    )
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-fs", "RUNNING", json.dumps({"engine_mode": "full_system"}), now),
                    )
                conn.close()

                self.assertEqual(store.cancel_run("bt-missing")["outcome"], "NOT_FOUND")
                self.assertEqual(store.cancel_run("bt-done")["outcome"], "NOT_ACTIVE")
                self.assertEqual(store.cancel_run("bt-rep")["outcome"], "UNSUPPORTED_RUNNING")

                pend_res = store.cancel_run("bt-pend")
                self.assertEqual(pend_res["outcome"], "CANCELLED")
                self.assertEqual(store.get_run("bt-pend")["status"], "CANCELLED")
                self.assertEqual(store.delete_run("bt-pend"), "DELETED")

                ev = threading.Event()
                with store._lifecycle_lock:
                    store._cancel_events["bt-fs"] = ev
                fs_res = store.cancel_run("bt-fs")
                self.assertEqual(fs_res["outcome"], "CANCELLING")
                self.assertTrue(ev.is_set())
                self.assertEqual(store.get_run("bt-fs")["status"], "RUNNING")
                self.assertEqual(store.get_run("bt-fs")["progress"]["phase"], "CANCELLING")
                self.assertTrue(store.get_run("bt-fs")["progress"]["cancel_requested"])
                # Active running job cannot be deleted.
                self.assertEqual(store.delete_run("bt-fs"), "ACTIVE")

                # Re-cancelling an already COMPLETED row never overwrites it.
                self.assertEqual(store.cancel_run("bt-done")["outcome"], "NOT_ACTIVE")
                self.assertEqual(store.get_run("bt-done")["status"], "COMPLETED")
            finally:
                store.shutdown(wait=False, cancel_futures=True)

    def test_paperclip_poll_aborts_on_cancel_and_cancels_issue(self):
        cancel_ev = threading.Event()
        methods_called = []

        def fake_request(method, url, headers=None, timeout=None, json=None):
            methods_called.append((method, url, json))
            resp = MagicMock()
            resp.status_code = 200
            resp.text = "{}"
            if method == "GET" and "/api/agents/" in url:
                resp.json.return_value = {"status": "idle"}
            elif method == "POST" and url.endswith("/issues"):
                resp.json.return_value = {"id": "issue-123"}
            elif method == "GET" and url.endswith("/comments"):
                cancel_ev.set()
                resp.json.return_value = []
            elif method == "GET" and "/api/issues/issue-123" in url:
                resp.json.return_value = {"status": "in_progress"}
            elif method == "PATCH" and "/api/issues/issue-123" in url:
                resp.json.return_value = {"status": "cancelled"}
            return resp

        fake_client = MagicMock()
        fake_client.request.side_effect = fake_request

        with patch(
            "bridge.src.backtest_providers._get_paperclip_config",
            return_value=("http://paperclip.local", "key", "comp-1", None, None),
        ):
            t0 = time.monotonic()
            out = call_paperclip_agent_llm(
                symbol="US.NVDA",
                ny_date="2026-12-29",
                sim_cutoff_iso="2026-12-29T10:00:00-05:00",
                indicators={"price": 100.0},
                news_items=[],
                http_client=fake_client,
                timeout_seconds=10.0,
                poll_interval_seconds=5.0,
                cancel_event=cancel_ev,
            )
            elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 1.5)
        self.assertEqual(out["action"], "SKIP")
        self.assertEqual(out["error"], "CANCELLED")
        patch_calls = [c for c in methods_called if c[0] == "PATCH" and "/api/issues/issue-123" in c[1]]
        self.assertEqual(len(patch_calls), 1)
        self.assertEqual(patch_calls[0][2], {"status": "cancelled"})

    def test_execute_job_mid_run_cancel_persists_partial_and_preserves_progress_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)

            store = BacktestRunStore(
                runs_db_path=runs_db,
                source_db_path=src_db,
                cache_db_path=cache_db,
                client_provider=lambda: MagicMock(),
            )
            try:
                cfg = BacktestConfig(
                    from_date="2026-12-29",
                    to_date="2026-12-29",
                    trading_mode="DAY",
                    interval="5m",
                    starting_equity=10000.0,
                )
                bars = _make_sample_intraday_bars("2026-12-29", count=25)

                def slow_sim(source_db, cache, config, *, on_progress=None, cancel_event=None, **kwargs):
                    # First call writes FETCHING_BARS (force=True)
                    prog0 = {
                        "progress_pct": 10.0,
                        "phase": "FETCHING_BARS",
                        "sim_time": "US.NVDA",
                        "day_index": 0,
                        "total_days": 1,
                        "llm_calls_used": 0,
                        "open_positions_count": 0,
                        "trades_count": 0,
                        "decision_log_count": 0,
                        "cancel_requested": False,
                    }
                    on_progress(prog0, {"summary": {"executed_trades": 0}, "meta": {"progress": prog0}, "trades": [], "decision_log": []}, force=True)
                    # Second call with force=False should be throttled (skipped)
                    prog1 = {**prog0, "progress_pct": 15.0, "phase": "SIMULATING"}
                    on_progress(prog1, {"summary": {"executed_trades": 0}, "meta": {"progress": prog1}, "trades": [], "decision_log": []}, force=False)
                    # Assert throttle skipped the non-forced update within 1.5s
                    mid_row = store.get_run(run_id)
                    self.assertEqual(mid_row["progress"]["progress_pct"], 10.0)
                    self.assertEqual(mid_row["progress"]["phase"], "FETCHING_BARS")
                    # Signal cancel mid-run
                    cancel_event.set()
                    partial_prog = {
                        "progress_pct": 55.0,
                        "phase": "CANCELLED",
                        "sim_time": "2026-12-29T10:30:00-05:00",
                        "day_index": 1,
                        "total_days": 1,
                        "llm_calls_used": 3,
                        "open_positions_count": 1,
                        "trades_count": 1,
                        "decision_log_count": 2,
                        "cancel_requested": True,
                    }
                    raise BacktestCancelledError(
                        partial_result={
                            "meta": {"progress": partial_prog},
                            "summary": {"executed_trades": 1},
                            "trades": [{"symbol": "US.NVDA", "net_pnl": 5.0}],
                            "decision_log": [{"symbol": "US.NVDA", "decision": "BUY"}],
                        }
                    )

                with patch("bridge.src.backtest_simulator.run_full_system_backtest", side_effect=slow_sim), \
                     patch("bridge.src.backtest_providers.build_moomoo_subscribed_fetcher", return_value=lambda *a: {"status": "OK", "is_complete": True, "candles": bars}):
                    submitted = store.submit_run(
                        config=cfg,
                        engine_mode="full_system",
                        symbols=["US.NVDA"],
                    )
                    run_id = submitted["run_id"]
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        row = store.get_run(run_id)
                        if row and row["status"] == "CANCELLED":
                            break
                        time.sleep(0.05)

                final = store.get_run(run_id)
                self.assertEqual(final["status"], "CANCELLED")
                self.assertEqual(final["progress"]["phase"], "CANCELLED")
                self.assertEqual(final["progress"]["progress_pct"], 55.0)
                self.assertEqual(final["progress"]["day_index"], 1)
                self.assertEqual(final["progress"]["total_days"], 1)
                self.assertEqual(final["progress"]["llm_calls_used"], 3)
                self.assertEqual(final["progress"]["open_positions_count"], 1)
                self.assertEqual(final["result"]["meta"]["progress"]["phase"], "CANCELLED")
                self.assertEqual(len(final["result"]["trades"]), 1)
                self.assertEqual(len(final["result"]["decision_log"]), 1)
            finally:
                store.shutdown(wait=False, cancel_futures=True)

    def test_daily_mode_open_positions_and_cancel_after_eval_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            daily_bars = [
                {"time": "2026-12-21", "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 500_000},
                {"time": "2026-12-22", "open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0, "volume": 600_000},
                {"time": "2026-12-23", "open": 102.0, "high": 105.0, "low": 101.0, "close": 104.0, "volume": 700_000},
            ]
            cache = BacktestKlineCache(
                cache_db_path=cache_db,
                fetcher=lambda sym, interval, s, e: {"status": "OK", "is_complete": True, "error": None, "candles": daily_bars},
                allow_fetch=True,
            )
            cfg = BacktestConfig(
                from_date="2026-12-22",
                to_date="2026-12-23",
                trading_mode="SWING",
                interval="day",
                starting_equity=10000.0,
            )
            cancel_ev = threading.Event()

            def fake_llm(**kwargs):
                cancel_ev.set()
                return {"action": "BUY", "confidence": 0.9, "rationale": "Strong"}

            with self.assertRaises(BacktestCancelledError) as ctx:
                run_full_system_backtest(
                    src_db,
                    cache,
                    cfg,
                    decision_engine="llm",
                    llm_caller=fake_llm,
                    symbols=["US.NVDA"],
                    cancel_event=cancel_ev,
                )
            partial = ctx.exception.partial_result
            self.assertEqual(partial["meta"]["progress"]["phase"], "CANCELLED")
            # Must NOT execute BUY after cancel_event was set inside _eval_decision
            self.assertEqual(len(partial["trades"]), 0)

    def test_empty_bars_progress_clamped_and_malformed_progress_json_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            cache = BacktestKlineCache(
                cache_db_path=cache_db,
                fetcher=lambda sym, interval, s, e: {"status": "OK", "is_complete": True, "error": None, "candles": []},
                allow_fetch=True,
            )
            cfg = BacktestConfig(
                from_date="2026-12-29",
                to_date="2026-12-29",
                trading_mode="DAY",
                interval="5m",
                starting_equity=10000.0,
            )
            res = run_full_system_backtest(src_db, cache, cfg, symbols=["US.NVDA"])
            self.assertEqual(res["meta"]["progress"]["progress_pct"], 100.0)

            store = BacktestRunStore(runs_db_path=runs_db, source_db_path=src_db, cache_db_path=cache_db)
            try:
                conn = store._connect()
                with conn:
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, progress_json, created_at) VALUES (?, ?, ?, ?, ?)",
                        ("bt-badprog", "COMPLETED", "{}", "{not-json", "2026-12-29T10:00:00+00:00"),
                    )
                conn.close()
                self.assertIsNone(store.get_run("bt-badprog")["progress"])
            finally:
                store.shutdown(wait=False, cancel_futures=True)

    def test_cancel_http_endpoint_statuses_and_auth(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from bridge.src.routes.backtest import router
        from bridge.src.security import authenticate_request

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            store = BacktestRunStore(runs_db_path=runs_db, source_db_path=src_db, cache_db_path=cache_db)
            try:
                now = "2026-12-29T10:00:00+00:00"
                conn = store._connect()
                with conn:
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-p1", "PENDING", json.dumps({"engine_mode": "full_system"}), now),
                    )
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-r1", "RUNNING", json.dumps({"engine_mode": "replay"}), now),
                    )
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-c1", "COMPLETED", json.dumps({"engine_mode": "full_system"}), now),
                    )
                conn.close()

                app = FastAPI()
                app.include_router(router)
                app.dependency_overrides[authenticate_request] = lambda: "tester"
                client = TestClient(app)

                with patch("bridge.src.routes.backtest.get_backtest_store", return_value=store):
                    self.assertEqual(client.post("/api/v1/backtest/runs/bt-missing/cancel").status_code, 404)
                    self.assertEqual(client.post("/api/v1/backtest/runs/bt-c1/cancel").status_code, 409)
                    self.assertEqual(client.post("/api/v1/backtest/runs/bt-r1/cancel").status_code, 409)
                    r_ok = client.post("/api/v1/backtest/runs/bt-p1/cancel")
                    self.assertEqual(r_ok.status_code, 200)
                    self.assertEqual(r_ok.json()["status"], "CANCELLED")
                    self.assertTrue(r_ok.json()["cancel_requested"])
                    # Cancelling again returns 409
                    self.assertEqual(client.post("/api/v1/backtest/runs/bt-p1/cancel").status_code, 409)
            finally:
                store.shutdown(wait=False, cancel_futures=True)

    def test_shutdown_wait_true_does_not_deadlock_active_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            store = BacktestRunStore(
                runs_db_path=runs_db,
                source_db_path=src_db,
                cache_db_path=cache_db,
                client_provider=lambda: MagicMock(),
            )
            started = threading.Event()

            def slow_sim(source_db, cache, config, *, on_progress=None, cancel_event=None, **kwargs):
                started.set()
                time.sleep(0.15)
                prog = {"progress_pct": 100.0, "phase": "COMPLETED", "cancel_requested": False}
                return {"meta": {"progress": prog}, "summary": {}, "trades": [], "decision_log": []}

            with patch("bridge.src.backtest_simulator.run_full_system_backtest", side_effect=slow_sim), \
                 patch("bridge.src.backtest_providers.build_moomoo_subscribed_fetcher", return_value=lambda *a: {"status": "OK", "is_complete": True, "candles": []}):
                cfg = BacktestConfig(from_date="2026-12-29", to_date="2026-12-29", trading_mode="DAY", interval="5m")
                store.submit_run(config=cfg, engine_mode="full_system", symbols=["US.NVDA"])
                self.assertTrue(started.wait(timeout=3.0))
                # Must complete cleanly without deadlocking _lifecycle_lock
                store.shutdown(wait=True, cancel_futures=False)

    def test_cancel_run_non_dict_params_json_does_not_500(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            store = BacktestRunStore(runs_db_path=runs_db, source_db_path=src_db, cache_db_path=cache_db)
            try:
                conn = store._connect()
                with conn:
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, ?, ?, ?)",
                        ("bt-nondict", "RUNNING", "[]", "2026-12-29T10:00:00+00:00"),
                    )
                conn.close()
                res = store.cancel_run("bt-nondict")
                self.assertEqual(res["outcome"], "UNSUPPORTED_RUNNING")
            finally:
                store.shutdown(wait=False, cancel_futures=True)

    def test_shutdown_marks_cancelled_worker_as_failed_not_user_cancelled(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            store = BacktestRunStore(
                runs_db_path=runs_db,
                source_db_path=src_db,
                cache_db_path=cache_db,
                client_provider=lambda: MagicMock(),
            )
            started = threading.Event()

            def cancellable_sim(source_db, cache, config, *, on_progress=None, cancel_event=None, **kwargs):
                started.set()
                cancel_event.wait(timeout=3.0)
                raise BacktestCancelledError(partial_result={"meta": {"progress": {"progress_pct": 25.0, "phase": "CANCELLED"}}, "summary": {}, "trades": [], "decision_log": []})

            with patch("bridge.src.backtest_simulator.run_full_system_backtest", side_effect=cancellable_sim), \
                 patch("bridge.src.backtest_providers.build_moomoo_subscribed_fetcher", return_value=lambda *a: {"status": "OK", "is_complete": True, "candles": []}):
                cfg = BacktestConfig(from_date="2026-12-29", to_date="2026-12-29", trading_mode="DAY", interval="5m")
                submitted = store.submit_run(config=cfg, engine_mode="full_system", symbols=["US.NVDA"])
                run_id = submitted["run_id"]
                self.assertTrue(started.wait(timeout=3.0))
                store.shutdown(wait=True, cancel_futures=False)

            final = store.get_run(run_id)
            self.assertEqual(final["status"], "FAILED")
            self.assertEqual(final["error"], "Cancelled during server shutdown")
            self.assertEqual(final["progress"]["phase"], "FAILED")

    def test_concurrent_cancel_and_completion_never_stuck_or_corrupt(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            runs_db = tmp_path / "backtest_runs.sqlite"
            src_db = tmp_path / "agent_activity.sqlite"
            cache_db = tmp_path / "backtest_cache.sqlite"
            _init_source_db(src_db)
            store = BacktestRunStore(
                runs_db_path=runs_db,
                source_db_path=src_db,
                cache_db_path=cache_db,
                client_provider=lambda: MagicMock(),
            )
            try:
                for _ in range(10):
                    gate = threading.Barrier(2)

                    def fast_sim(source_db, cache, config, *, on_progress=None, cancel_event=None, **kwargs):
                        gate.wait(timeout=3.0)
                        if cancel_event.is_set():
                            raise BacktestCancelledError(
                                partial_result={
                                    "meta": {"progress": {"progress_pct": 90.0, "phase": "CANCELLED"}},
                                    "summary": {},
                                    "trades": [],
                                    "decision_log": [],
                                }
                            )
                        return {
                            "meta": {"progress": {"progress_pct": 100.0, "phase": "COMPLETED"}},
                            "summary": {},
                            "trades": [],
                            "decision_log": [],
                        }

                    with patch("bridge.src.backtest_simulator.run_full_system_backtest", side_effect=fast_sim), \
                         patch("bridge.src.backtest_providers.build_moomoo_subscribed_fetcher", return_value=lambda *a: {"status": "OK", "is_complete": True, "candles": []}):
                        cfg = BacktestConfig(from_date="2026-12-29", to_date="2026-12-29", trading_mode="DAY", interval="5m")
                        run_id = store.submit_run(config=cfg, engine_mode="full_system", symbols=["US.NVDA"])["run_id"]
                        t = threading.Thread(target=lambda: (gate.wait(timeout=3.0), store.cancel_run(run_id)))
                        t.start()
                        t.join(timeout=5.0)
                        deadline = time.monotonic() + 5.0
                        while time.monotonic() < deadline:
                            row = store.get_run(run_id)
                            if row and row["status"] in ("COMPLETED", "CANCELLED"):
                                break
                            time.sleep(0.02)
                        final = store.get_run(run_id)
                        self.assertIn(final["status"], ("COMPLETED", "CANCELLED"))
                        self.assertEqual(final["progress"]["phase"], final["status"])
            finally:
                store.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    unittest.main()
