"""Unit, BVA, auth, concurrency, stale recovery, and FastAPI E2E tests for Phase 2 Backtest API."""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bridge.src.backtest_store import (
    HISTORY_KLINE_PAGE_LIMIT,
    BacktestRunStore,
    build_opend_fetcher,
)
from bridge.src.routes import backtest as backtest_routes
from bridge.src.security import authenticate_request


def _create_source_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE paper_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_order_id TEXT,
                order_id TEXT,
                cycle_id TEXT,
                symbol TEXT,
                order_side TEXT,
                quantity REAL,
                entry_price REAL,
                stop_loss_price REAL,
                take_profit_price REAL,
                status TEXT,
                source TEXT,
                created_at TEXT,
                trading_mode TEXT,
                market_price REAL,
                dealt_qty REAL,
                dealt_avg_price REAL,
                borrowed_amount REAL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO paper_orders (
                client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                entry_price, stop_loss_price, take_profit_price, status, source, created_at,
                trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "c1",
                "o1",
                "CYC-1",
                "US.AAPL",
                "BUY",
                10,
                100.0,
                98.0,
                104.0,
                "FILLED",
                "AGENT",
                "2026-12-22T15:00:00+00:00",
                "DAY",
                100.0,
                10,
                100.0,
                0.0,
            ),
        )
        conn.commit()
    finally:
        conn.close()


class _FakeClient:
    def __init__(self, candles=None, status="OK", quota_err=False):
        self._candles = candles if candles is not None else []
        self._status = status
        self._quota_err = quota_err
        self.fetch_calls = []

    def get_history_kline(self, symbol, interval, num, start_date, end_date):
        self.fetch_calls.append((symbol, interval, num, start_date, end_date))
        return {
            "status": self._status,
            "candles": self._candles,
            "count": len(self._candles),
            "is_complete": self._status == "OK" and len(self._candles) < HISTORY_KLINE_PAGE_LIMIT,
            "error": None if self._status == "OK" else "boom",
        }

    def get_kline_quota(self):
        if self._quota_err:
            raise RuntimeError("opend down")
        return {"status": "HEALTHY", "connected": True, "used_quota": 5, "remain_quota": 95, "error": None}


class TestBacktestStoreAndApi(unittest.TestCase):
    def test_store_path_collision_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "agent_activity.sqlite"
            cache = Path(tmp) / "backtest_cache.sqlite"
            runs = Path(tmp) / "backtest_runs.sqlite"
            _create_source_db(src)
            with self.assertRaises(ValueError):
                BacktestRunStore(runs_db_path=src, source_db_path=src, cache_db_path=cache)
            with self.assertRaises(ValueError):
                BacktestRunStore(runs_db_path=f"{src}-wal", source_db_path=src, cache_db_path=cache)
            with self.assertRaises(ValueError):
                BacktestRunStore(runs_db_path=cache, source_db_path=src, cache_db_path=cache)

    def test_stale_pending_running_recovered_on_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "agent_activity.sqlite"
            cache = Path(tmp) / "backtest_cache.sqlite"
            runs = Path(tmp) / "backtest_runs.sqlite"
            _create_source_db(src)

            store1 = BacktestRunStore(runs, src, cache, recover_stale=False)
            store1.shutdown()
            # Simulate hard crash leaving orphaned RUNNING/PENDING rows in SQLite
            conn = sqlite3.connect(str(runs))
            conn.execute(
                "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES ('stale-1', 'RUNNING', '{}', '2026-12-22T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES ('stale-2', 'PENDING', '{}', '2026-12-22T00:01:00+00:00')"
            )
            conn.commit()
            conn.close()

            store2 = BacktestRunStore(runs, src, cache, recover_stale=True)
            try:
                r1 = store2.get_run("stale-1")
                r2 = store2.get_run("stale-2")
                self.assertEqual(r1["status"], "FAILED")
                self.assertEqual(r2["status"], "FAILED")
                self.assertIn("restart", r1["error"])
            finally:
                store2.shutdown()

    def test_opend_fetcher_is_complete_guard(self) -> None:
        few = [{"time": "2026-12-22 10:00:00", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}]
        c_ok = _FakeClient(candles=few, status="OK")
        res_ok = build_opend_fetcher(c_ok)("US.AAPL", "5m", "2026-12-22", "2026-12-22")
        self.assertEqual(res_ok["status"], "OK")
        self.assertTrue(res_ok["is_complete"])

        # Missing explicit is_complete flag MUST fail closed (prevent partial pagination poisoning)
        class _UnflaggedClient:
            def get_history_kline(self, **kwargs):
                return {"status": "OK", "candles": few, "count": 1, "error": None}

        res_unflagged = build_opend_fetcher(_UnflaggedClient())("US.AAPL", "5m", "2026-12-22", "2026-12-22")
        self.assertFalse(res_unflagged["is_complete"])

        capped = list(few) * HISTORY_KLINE_PAGE_LIMIT
        c_cap = _FakeClient(candles=capped, status="OK")
        res_cap = build_opend_fetcher(c_cap)("US.AAPL", "5m", "2026-12-22", "2026-12-22")
        self.assertFalse(res_cap["is_complete"])

        c_err = _FakeClient(candles=[], status="ERROR")
        res_err = build_opend_fetcher(c_err)("US.AAPL", "5m", "2026-12-22", "2026-12-22")
        self.assertEqual(res_err["status"], "ERROR")
        self.assertFalse(res_err["is_complete"])

    def test_real_moomoo_client_get_history_kline_completeness_flags(self) -> None:
        from bridge.src.moomoo_client import MoomooClient

        class _FakeCtx:
            def __init__(self, pages):
                self._pages = list(pages)

            def request_history_kline(self, **kwargs):
                return self._pages.pop(0)

        client = MoomooClient.__new__(MoomooClient)
        client._connected = True
        client.get_connection_status = lambda: "CONNECTED"

        # Case 1: clean single page -> is_complete=True, truncated=False
        client.get_quote_context = lambda: _FakeCtx(
            [(0, [{"time": "2026-12-22 10:00:00", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}], None)]
        )
        ok_resp = client.get_history_kline("US.AAPL", interval="5m", num=100, start_date="2026-12-22", end_date="2026-12-22")
        self.assertEqual(ok_resp["status"], "OK")
        self.assertTrue(ok_resp["is_complete"])
        self.assertFalse(ok_resp["truncated"])

        # Case 2: mid-pagination failure after page 1 -> is_complete=False, truncated=True
        client.get_quote_context = lambda: _FakeCtx(
            [
                (0, [{"time": "2026-12-22 10:00:00", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}], b"page2"),
                (-1, "timeout", None),
            ]
        )
        partial_resp = client.get_history_kline("US.AAPL", interval="5m", num=100, start_date="2026-12-22", end_date="2026-12-22")
        self.assertEqual(partial_resp["status"], "OK")
        self.assertFalse(partial_resp["is_complete"])
        self.assertTrue(partial_resp["truncated"])
        # Wired through build_opend_fetcher, partial response stays is_complete=False
        adapted = build_opend_fetcher(client)
        client.get_quote_context = lambda: _FakeCtx(
            [
                (0, [{"time": "2026-12-22 10:00:00", "open": 100, "high": 101, "low": 99, "close": 100, "volume": 10}], b"page2"),
                (-1, "timeout", None),
            ]
        )
        self.assertFalse(adapted("US.AAPL", "5m", "2026-12-22", "2026-12-22")["is_complete"])

    def test_zero_quota_subscribe_fallback_and_unix_epoch_timestamps(self) -> None:
        released = []

        class _ZeroQuotaSubClient:
            def get_cur_kline_with_sub(self, symbol, interval, num):
                return {
                    "status": "HEALTHY",
                    "candles": [
                        # 2026-12-22 10:00:00 NY & 10:05:00 NY as Unix epoch seconds
                        {"time": 1797951600, "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 500},
                        {"time": 1797951900, "open": 101.0, "high": 105.0, "low": 100.5, "close": 104.5, "volume": 600},
                    ],
                }

            def release_kline_subscription(self, symbol, interval):
                released.append((symbol, interval))

            def get_kline_quota(self):
                return {"status": "HEALTHY", "connected": True, "used_quota": 100, "remain_quota": 0}

            def get_history_kline(self, **kwargs):
                raise AssertionError("Should NOT call quota-consuming history API when subscribe succeeded")

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "agent_activity.sqlite"
            cache = Path(tmp) / "backtest_cache.sqlite"
            runs = Path(tmp) / "backtest_runs.sqlite"
            _create_source_db(src)

            store = BacktestRunStore(runs, src, cache, client_provider=lambda: _ZeroQuotaSubClient())
            try:
                from bridge.src.backtest_engine import BacktestConfig
                submitted = store.submit_run(
                    BacktestConfig(from_date="2026-12-22", to_date="2026-12-22", interval="5m"),
                    allow_fetch=True,
                    max_new_fetches=5,
                )
                deadline = time.time() + 5.0
                detail = None
                while time.time() < deadline:
                    cur = store.get_run(submitted["run_id"])
                    if cur and cur["status"] in ("COMPLETED", "FAILED"):
                        detail = cur
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(detail)
                self.assertEqual(detail["status"], "COMPLETED")
                self.assertEqual(detail["result"]["summary"]["executed_trades"], 1)
                self.assertEqual(released, [("US.AAPL", "5m")])
            finally:
                store.shutdown()

    def test_api_auth_validation_e2e_and_delete_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "agent_activity.sqlite"
            cache = Path(tmp) / "backtest_cache.sqlite"
            runs = Path(tmp) / "backtest_runs.sqlite"
            _create_source_db(src)

            fake_client = _FakeClient(
                candles=[
                    {"time": "2026-12-22 10:00:00", "open": 100.0, "high": 105.0, "low": 99.5, "close": 104.0, "volume": 500}
                ]
            )
            store = BacktestRunStore(runs, src, cache, client_provider=lambda: fake_client)

            app = FastAPI()
            app.include_router(backtest_routes.router)
            client_no_auth = TestClient(app)

            # 1. All 5 endpoints MUST reject unauthenticated requests
            with patch("bridge.src.routes.backtest.get_backtest_store", return_value=store):
                self.assertIn(client_no_auth.post("/api/v1/backtest/run", json={"from_date": "2026-12-22", "to_date": "2026-12-22"}).status_code, (401, 403))
                self.assertIn(client_no_auth.get("/api/v1/backtest/runs").status_code, (401, 403))
                self.assertIn(client_no_auth.get("/api/v1/backtest/runs/x").status_code, (401, 403))
                self.assertIn(client_no_auth.delete("/api/v1/backtest/runs/x").status_code, (401, 403))
                self.assertIn(client_no_auth.get("/api/v1/backtest/cache-status").status_code, (401, 403))

            app.dependency_overrides[authenticate_request] = lambda: "qa-tester"
            api = TestClient(app)
            try:
                with patch("bridge.src.routes.backtest.get_backtest_store", return_value=store):
                    # 2. BVA validation errors return 422
                    self.assertEqual(
                        api.post("/api/v1/backtest/run", json={"from_date": "2026-12-25", "to_date": "2026-12-20"}).status_code,
                        422,
                    )
                    self.assertEqual(
                        api.post("/api/v1/backtest/run", json={"from_date": "2026-12-22", "to_date": "2026-12-22", "trading_mode": "DAY", "interval": "day"}).status_code,
                        422,
                    )
                    self.assertEqual(api.get("/api/v1/backtest/runs?limit=101").status_code, 422)
                    self.assertEqual(api.get("/api/v1/backtest/runs?offset=-1").status_code, 422)
                    self.assertEqual(
                        api.post("/api/v1/backtest/run", json={"from_date": "2026-01-01", "to_date": "2026-12-22"}).status_code,
                        422,
                    )

                    # Read-only cache-status must NOT create backtest_cache.sqlite when absent
                    self.assertFalse(cache.exists())
                    r_pre_cache = api.get("/api/v1/backtest/cache-status")
                    self.assertEqual(r_pre_cache.status_code, 200)
                    self.assertFalse(cache.exists())

                    # 3. Unknown run -> 404
                    self.assertEqual(api.get("/api/v1/backtest/runs/missing").status_code, 404)
                    self.assertEqual(api.delete("/api/v1/backtest/runs/missing").status_code, 404)

                    # 4. Active run cannot be deleted -> 409
                    conn = sqlite3.connect(str(runs))
                    conn.execute(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES ('active-1', 'RUNNING', '{}', '2026-12-22T00:00:00+00:00')"
                    )
                    conn.commit()
                    conn.close()
                    self.assertEqual(api.delete("/api/v1/backtest/runs/active-1").status_code, 409)

                    # 5. Full E2E run (allow_fetch=True with mocked OpenD client)
                    r_post = api.post(
                        "/api/v1/backtest/run",
                        json={"from_date": "2026-12-22", "to_date": "2026-12-22", "allow_fetch": True, "max_new_fetches": 5},
                    )
                    self.assertEqual(r_post.status_code, 202)
                    run_id = r_post.json()["run_id"]

                    # Queue a second concurrent job (allow_fetch=False)
                    r_post2 = api.post(
                        "/api/v1/backtest/run",
                        json={"from_date": "2026-12-22", "to_date": "2026-12-22", "allow_fetch": False},
                    )
                    self.assertEqual(r_post2.status_code, 202)
                    run_id2 = r_post2.json()["run_id"]

                    deadline = time.time() + 5.0
                    detail = None
                    while time.time() < deadline:
                        r_det = api.get(f"/api/v1/backtest/runs/{run_id}")
                        self.assertEqual(r_det.status_code, 200)
                        if r_det.json()["status"] in ("COMPLETED", "FAILED"):
                            detail = r_det.json()
                            break
                        time.sleep(0.05)

                    self.assertIsNotNone(detail)
                    self.assertEqual(detail["status"], "COMPLETED")
                    self.assertEqual(detail["caller"], "qa-tester")
                    self.assertEqual(detail["viewer"], "qa-tester")
                    self.assertEqual(detail["result"]["summary"]["executed_trades"], 1)
                    self.assertEqual(detail["result"]["trades"][0]["exit_reason"], "TAKE_PROFIT")
                    self.assertEqual(len(fake_client.fetch_calls), 1)

                    # Viewer identity must NOT overwrite creator `caller`
                    app.dependency_overrides[authenticate_request] = lambda: "other-viewer"
                    r_cross = api.get(f"/api/v1/backtest/runs/{run_id}")
                    self.assertEqual(r_cross.status_code, 200)
                    self.assertEqual(r_cross.json()["caller"], "qa-tester")
                    self.assertEqual(r_cross.json()["viewer"], "other-viewer")
                    app.dependency_overrides[authenticate_request] = lambda: "qa-tester"

                    # Second run completes cleanly using cached bars
                    deadline = time.time() + 5.0
                    detail2 = None
                    while time.time() < deadline:
                        r_det2 = api.get(f"/api/v1/backtest/runs/{run_id2}")
                        if r_det2.json()["status"] in ("COMPLETED", "FAILED"):
                            detail2 = r_det2.json()
                            break
                        time.sleep(0.05)
                    self.assertIsNotNone(detail2)
                    self.assertEqual(detail2["status"], "COMPLETED")
                    self.assertEqual(len(fake_client.fetch_calls), 1)

                    # 6. List runs returns summaries without full result payload
                    r_list = api.get("/api/v1/backtest/runs?limit=10&offset=0")
                    self.assertEqual(r_list.status_code, 200)
                    self.assertGreaterEqual(r_list.json()["total"], 2)
                    for item in r_list.json()["runs"]:
                        self.assertNotIn("result", item)

                    # 7. Cache-status healthy & fail-closed on quota error
                    r_cache = api.get("/api/v1/backtest/cache-status")
                    self.assertEqual(r_cache.status_code, 200)
                    self.assertEqual(r_cache.json()["quota"]["remain_quota"], 95)

                    fake_client._quota_err = True
                    r_cache_err = api.get("/api/v1/backtest/cache-status")
                    self.assertEqual(r_cache_err.status_code, 200)
                    self.assertEqual(r_cache_err.json()["quota"]["status"], "UNAVAILABLE")
                    self.assertIsNone(r_cache_err.json()["quota"]["remain_quota"])
                    self.assertNotIn("opend down", r_cache_err.json()["quota"]["error"])

                    # 8. Delete completed runs
                    self.assertEqual(api.delete(f"/api/v1/backtest/runs/{run_id}").status_code, 200)
                    self.assertEqual(api.get(f"/api/v1/backtest/runs/{run_id}").status_code, 404)

                    # 9. Queue cap enforced (429 when active jobs >= MAX_ACTIVE_JOBS)
                    conn_q = sqlite3.connect(str(runs))
                    conn_q.executemany(
                        "INSERT INTO backtest_runs (run_id, status, params_json, created_at) VALUES (?, 'RUNNING', '{}', '2026-12-22T00:00:00+00:00')",
                        [("q-1",), ("q-2",), ("q-3",)],
                    )
                    conn_q.commit()
                    conn_q.close()
                    self.assertEqual(
                        api.post("/api/v1/backtest/run", json={"from_date": "2026-12-22", "to_date": "2026-12-22"}).status_code,
                        429,
                    )

                    # 10. New live settings override validation & persistence
                    conn_clear = sqlite3.connect(str(runs))
                    conn_clear.execute("DELETE FROM backtest_runs")
                    conn_clear.commit()
                    conn_clear.close()
                    self.assertEqual(
                        api.post("/api/v1/backtest/run", json={"from_date": "2026-12-22", "to_date": "2026-12-22", "max_buying_power": 10}).status_code,
                        422,
                    )
                    self.assertEqual(
                        api.post("/api/v1/backtest/run", json={"from_date": "2026-12-22", "to_date": "2026-12-22", "scan_interval_seconds": 30}).status_code,
                        422,
                    )
                    r_ovr = api.post(
                        "/api/v1/backtest/run",
                        json={
                            "from_date": "2026-12-22",
                            "to_date": "2026-12-22",
                            "mode_exit_enforcement_enabled": True,
                            "allow_scale_in": False,
                            "max_buying_power": 50000.0,
                            "scan_interval_seconds": 600,
                        },
                    )
                    self.assertEqual(r_ovr.status_code, 202)
                    ovr_params = r_ovr.json()["params"]
                    self.assertIs(ovr_params["mode_exit_enforcement_enabled"], True)
                    self.assertIs(ovr_params["allow_scale_in"], False)
                    self.assertEqual(ovr_params["max_buying_power"], 50000.0)
                    self.assertEqual(ovr_params["scan_interval_seconds"], 600)

                    # 11. Unlimited max_new_fetches=None & live screener overrides BVA
                    conn_clear = sqlite3.connect(str(runs))
                    conn_clear.execute("DELETE FROM backtest_runs")
                    conn_clear.commit()
                    conn_clear.close()
                    for bad_payload in [
                        {"max_candidates_per_lane": 0},
                        {"max_candidates_per_lane": 21},
                        {"max_candidates_per_lane": True},
                        {"max_candidates_per_lane": 5.5},
                        {"min_price": 4.99},
                        {"min_price": 10000.01},
                        {"min_volume": 49999},
                        {"min_volume": 1000000001},
                        {"max_rvol": 0.05},
                        {"max_rvol": 100.1},
                        {"max_rvol": True},
                        {"min_rvol": True},
                        {"min_price": True},
                        {"min_volume": True},
                        {"min_rvol": 5.0, "max_rvol": 4.0},
                        {"max_new_fetches": -1},
                        {"max_new_fetches": True},
                    ]:
                        body = {"from_date": "2026-12-22", "to_date": "2026-12-22", **bad_payload}
                        self.assertEqual(
                            api.post("/api/v1/backtest/run", json=body).status_code,
                            422,
                            f"Expected 422 for {bad_payload}",
                        )
                    r_scr = api.post(
                        "/api/v1/backtest/run",
                        json={
                            "from_date": "2026-12-22",
                            "to_date": "2026-12-22",
                            "max_new_fetches": None,
                            "max_candidates_per_lane": 10,
                            "min_price": 12.5,
                            "min_volume": 500000,
                            "min_rvol": 1.0,
                            "max_rvol": 15.0,
                        },
                    )
                    self.assertEqual(r_scr.status_code, 202)
                    scr_params = r_scr.json()["params"]
                    self.assertIsNone(scr_params["max_new_fetches"])
                    self.assertEqual(scr_params["max_candidates_per_lane"], 10)
                    self.assertEqual(scr_params["min_price"], 12.5)
                    self.assertEqual(scr_params["min_volume"], 500000.0)
                    self.assertEqual(scr_params["max_rvol"], 15.0)

                    # 12. Partial max_rvol override < live screener_config.min_rvol -> 422 (not 202)
                    scr_db = Path(tmp) / "screener_config.sqlite"
                    sconn = sqlite3.connect(str(scr_db))
                    sconn.execute(
                        "CREATE TABLE screener_config (id INTEGER PRIMARY KEY, trading_mode TEXT, min_price REAL, max_price REAL, min_rvol REAL, max_rvol REAL, min_volume REAL, max_candidates_per_lane INTEGER)"
                    )
                    sconn.execute("INSERT INTO screener_config VALUES (1, 'DAY', 10.0, 500.0, 1.5, 20.0, 100000.0, 5)")
                    sconn.commit()
                    sconn.close()
                    self.assertEqual(
                        api.post(
                            "/api/v1/backtest/run",
                            json={"from_date": "2026-12-22", "to_date": "2026-12-22", "engine_mode": "full_system", "max_rvol": 1.0},
                        ).status_code,
                        422,
                    )

                    # 13. Default include_news=True, explicit false preserved, and today/future NY dates return 422
                    from datetime import datetime, timedelta
                    from bridge.src.backtest_engine import NY_TZ

                    today_ny = datetime.now(NY_TZ).date()
                    yesterday_ny = (today_ny - timedelta(days=1)).isoformat()
                    tomorrow_ny = (today_ny + timedelta(days=1)).isoformat()

                    r_default_news = api.post(
                        "/api/v1/backtest/run",
                        json={"from_date": yesterday_ny, "to_date": yesterday_ny},
                    )
                    self.assertEqual(r_default_news.status_code, 202)
                    self.assertIs(r_default_news.json()["params"]["include_news"], True)

                    r_news_off = api.post(
                        "/api/v1/backtest/run",
                        json={"from_date": yesterday_ny, "to_date": yesterday_ny, "include_news": False},
                    )
                    self.assertEqual(r_news_off.status_code, 202)
                    self.assertIs(r_news_off.json()["params"]["include_news"], False)

                    for bad_dates in (
                        {"from_date": yesterday_ny, "to_date": today_ny.isoformat()},
                        {"from_date": today_ny.isoformat(), "to_date": today_ny.isoformat()},
                        {"from_date": yesterday_ny, "to_date": tomorrow_ny},
                    ):
                        self.assertEqual(
                            api.post("/api/v1/backtest/run", json=bad_dates).status_code,
                            422,
                            f"Expected 422 for future/today dates {bad_dates}",
                        )
            finally:
                store.shutdown()


if __name__ == "__main__":
    unittest.main()
