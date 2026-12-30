"""
Dedicated SQLite run store, serialized background job runner, and OpenD
K-line fetcher adapter for Backtest API (Phase 2).

Never writes to live trading databases (`agent_activity.sqlite`) and never
submits broker orders.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .backtest_cache import BacktestKlineCache
from .backtest_engine import BacktestConfig, _is_same_or_sidecar, run_backtest
from .backtest_simulator import _clamp_progress_pct
from .config import BridgeConfig
from .moomoo_client import get_moomoo_client

logger = logging.getLogger(__name__)

HISTORY_KLINE_PAGE_LIMIT = 1000
MAX_ACTIVE_JOBS = 3
MAX_DATE_RANGE_DAYS = 90
ACTIVE_STATUSES = ("PENDING", "RUNNING")
LIVE_PROGRESS_MIN_INTERVAL_SECONDS = 1.5


class BacktestQueueFullError(RuntimeError):
    """Raised when active (PENDING/RUNNING) backtest jobs hit MAX_ACTIVE_JOBS."""


class BacktestStorageConfigError(ValueError):
    """Raised when storage DB paths collide with source DB or sidecars."""


def _assert_store_paths_distinct(
    source_db_path: Path,
    cache_db_path: Path,
    runs_db_path: Path,
) -> None:
    """Ensure runs DB, cache DB, and read-only source DB (plus sidecars) are pairwise distinct."""
    src = source_db_path.resolve()
    cache = cache_db_path.resolve()
    runs = runs_db_path.resolve()
    if _is_same_or_sidecar(runs, src):
        raise BacktestStorageConfigError(
            f"runs_db ({runs}) must be distinct from read-only source db ({src}) and its sidecars"
        )
    if _is_same_or_sidecar(cache, src):
        raise BacktestStorageConfigError(
            f"cache_db ({cache}) must be distinct from read-only source db ({src}) and its sidecars"
        )
    if _is_same_or_sidecar(runs, cache):
        raise BacktestStorageConfigError(
            f"runs_db ({runs}) must be distinct from cache_db ({cache}) and its sidecars"
        )


def _serialize_config(
    cfg: BacktestConfig,
    allow_fetch: bool,
    max_new_fetches: Optional[int],
    *,
    engine_mode: str = "replay",
    data_provider: str = "moomoo_subscribed",
    decision_engine: str = "rule_based",
    include_news: bool = False,
    symbols: Optional[List[str]] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    return {
        "engine_mode": engine_mode,
        "data_provider": data_provider,
        "decision_engine": decision_engine,
        "include_news": bool(include_news),
        "symbols": list(symbols) if symbols else None,
        "from_date": cfg.from_date,
        "to_date": cfg.to_date,
        "source": cfg.source,
        "trading_mode": cfg.trading_mode,
        "interval": cfg.interval,
        "entry_start": cfg.entry_start.strftime("%H:%M:%S") if cfg.entry_start else None,
        "entry_cutoff": cfg.entry_cutoff.strftime("%H:%M:%S") if cfg.entry_cutoff else None,
        "eod_cutoff": cfg.eod_cutoff.strftime("%H:%M:%S"),
        "min_rvol": cfg.min_rvol,
        "max_rvol": cfg.max_rvol,
        "min_price": cfg.min_price,
        "min_volume": cfg.min_volume,
        "max_candidates_per_lane": cfg.max_candidates_per_lane,
        "sl_pct": cfg.sl_pct,
        "tp_pct": cfg.tp_pct,
        "slippage_bps": cfg.slippage_bps,
        "starting_equity": cfg.starting_equity,
        "mode_exit_enforcement_enabled": cfg.mode_exit_enforcement_enabled,
        "allow_scale_in": cfg.allow_scale_in,
        "max_buying_power": cfg.max_buying_power,
        "scan_interval_seconds": cfg.scan_interval_seconds,
        "allow_fetch": bool(allow_fetch),
        "force_refresh": bool(force_refresh),
        "max_new_fetches": None if max_new_fetches is None else int(max_new_fetches),
    }


def _extract_bar_date_ny(raw_time: Any) -> Optional[str]:
    from .backtest_cache import _parse_bar_timestamp_ny
    dt = _parse_bar_timestamp_ny(raw_time)
    return dt.strftime("%Y-%m-%d") if dt is not None else None


def build_opend_fetcher(client: Any) -> Callable[[str, str, str, str], Dict[str, Any]]:
    """
    Adapt MoomooClient to BacktestKlineCache's fetcher contract (cache-first, quota-safe).

    1. Tries `get_cur_kline_with_sub()` first (0 history quota used; releases subscription immediately).
       Accepts `status in ("OK", "HEALTHY")` and Unix epoch integer `time` fields.
    2. Falls back to `get_history_kline()` only if subscription fetch fails or does not reach `start_date`
       AND live `get_kline_quota()` confirms `remain_quota > 0`.
    """

    def _fetch(symbol: str, interval: str, start_date: str, end_date: str) -> Dict[str, Any]:
        sub_candles: List[Dict[str, Any]] = []
        sub_covers_start = False

        if hasattr(client, "get_cur_kline_with_sub"):
            try:
                sub_resp = client.get_cur_kline_with_sub(
                    symbol=symbol,
                    interval=interval,
                    num=HISTORY_KLINE_PAGE_LIMIT,
                )
                if isinstance(sub_resp, dict) and sub_resp.get("status") in ("OK", "HEALTHY"):
                    raw_sub = sub_resp.get("candles")
                    if isinstance(raw_sub, (list, tuple)) and len(raw_sub) > 0:
                        sub_candles = list(raw_sub)
                        first_date = _extract_bar_date_ny(sub_candles[0].get("time") or sub_candles[0].get("time_key"))
                        if first_date is not None and first_date <= start_date:
                            sub_covers_start = True
                        elif len(sub_candles) < HISTORY_KLINE_PAGE_LIMIT:
                            sub_covers_start = True
            except Exception as exc:
                logger.warning("0-quota get_cur_kline_with_sub failed for %s %s: %s", symbol, interval, exc)
            finally:
                if hasattr(client, "release_kline_subscription"):
                    try:
                        client.release_kline_subscription(symbol=symbol, interval=interval)
                    except Exception as rel_exc:
                        logger.warning("Failed to release K-line subscription for %s %s: %s", symbol, interval, rel_exc)

        if sub_candles and sub_covers_start:
            return {
                "status": "OK",
                "candles": sub_candles,
                "is_complete": True,
                "error": None,
            }

        # Fallback to history K-line API only if 30-day quota remains.
        has_history_quota = False
        try:
            q = client.get_kline_quota() if hasattr(client, "get_kline_quota") else None
            if isinstance(q, dict):
                rem = q.get("remain_quota")
                if rem is None:
                    rem = q.get("remaining_quota")
                has_history_quota = (not isinstance(rem, bool)) and rem is not None and int(rem) > 0
        except Exception as exc:
            logger.warning("Failed to check history K-line quota for %s: %s", symbol, exc)

        if not has_history_quota:
            if sub_candles:
                return {
                    "status": "OK",
                    "candles": sub_candles,
                    "is_complete": False,
                    "error": None,
                }
            return {
                "status": "ERROR",
                "candles": [],
                "is_complete": False,
                "error": "OpenD history K-line quota exhausted (0 remaining) and subscription fetch returned no bars",
            }

        resp = client.get_history_kline(
            symbol=symbol,
            interval=interval,
            num=HISTORY_KLINE_PAGE_LIMIT,
            start_date=start_date,
            end_date=end_date,
        )
        if not isinstance(resp, dict) or resp.get("status") != "OK":
            if sub_candles:
                return {"status": "OK", "candles": sub_candles, "is_complete": False, "error": None}
            err = resp.get("error") if isinstance(resp, dict) else resp
            return {"status": "ERROR", "candles": [], "is_complete": False, "error": str(err)}
        candles = resp.get("candles")
        if not isinstance(candles, (list, tuple)):
            if sub_candles:
                return {"status": "OK", "candles": sub_candles, "is_complete": False, "error": None}
            return {
                "status": "ERROR",
                "candles": [],
                "is_complete": False,
                "error": f"Non-sequence candles returned: {type(candles).__name__}",
            }
        is_complete = (
            resp.get("is_complete") is True
            and len(candles) < HISTORY_KLINE_PAGE_LIMIT
            and not bool(resp.get("truncated"))
        )
        return {
            "status": "OK",
            "candles": list(candles),
            "is_complete": is_complete,
            "error": None,
        }

    return _fetch


def _safe_json_loads(raw: Any) -> Any:
    if raw is None:
        return None
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


class BacktestRunStore:
    """
    Manages backtest run persistence in `backtest_runs.sqlite` and executes
    queued runs sequentially via a single-worker ThreadPoolExecutor.
    """

    def __init__(
        self,
        runs_db_path: Path | str,
        source_db_path: Path | str,
        cache_db_path: Path | str,
        client_provider: Optional[Callable[[], Any]] = None,
        recover_stale: bool = True,
    ) -> None:
        self.runs_db_path = Path(runs_db_path)
        self.source_db_path = Path(source_db_path)
        self.cache_db_path = Path(cache_db_path)
        _assert_store_paths_distinct(self.source_db_path, self.cache_db_path, self.runs_db_path)
        self._client_provider = client_provider or get_moomoo_client
        self._lifecycle_lock = threading.Lock()
        self._shutting_down = False
        self._cancel_events: Dict[str, threading.Event] = {}
        self._init_db(recover_stale=recover_stale)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backtest-job")

    def _connect(self) -> sqlite3.Connection:
        self.runs_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.runs_db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self, recover_stale: bool = True) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS backtest_runs (
                        run_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        params_json TEXT NOT NULL,
                        summary_json TEXT,
                        result_json TEXT,
                        progress_json TEXT,
                        error TEXT,
                        caller TEXT,
                        created_at TEXT NOT NULL,
                        started_at TEXT,
                        finished_at TEXT
                    )
                    """
                )
                cols = {r[1] for r in conn.execute("PRAGMA table_info(backtest_runs)").fetchall()}
                if "progress_json" not in cols:
                    conn.execute("ALTER TABLE backtest_runs ADD COLUMN progress_json TEXT")
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_backtest_runs_created_at
                    ON backtest_runs (created_at DESC)
                    """
                )
                if recover_stale:
                    now_iso = datetime.now(timezone.utc).isoformat()
                    conn.execute(
                        """
                        UPDATE backtest_runs
                        SET status = 'FAILED',
                            error = 'Interrupted by server restart',
                            finished_at = ?
                        WHERE status IN ('PENDING', 'RUNNING')
                        """,
                        (now_iso,),
                    )
        finally:
            conn.close()

    def submit_run(
        self,
        config: BacktestConfig,
        allow_fetch: bool = False,
        max_new_fetches: Optional[int] = None,
        caller: str = "",
        *,
        engine_mode: str = "replay",
        data_provider: str = "moomoo_subscribed",
        decision_engine: str = "rule_based",
        include_news: bool = False,
        symbols: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if engine_mode not in ("replay", "full_system"):
            raise ValueError(f"engine_mode must be 'replay' or 'full_system', got {engine_mode!r}")
        if data_provider != "moomoo_subscribed":
            raise ValueError(f"data_provider must be 'moomoo_subscribed' (Yahoo removed), got {data_provider!r}")
        if decision_engine not in ("rule_based", "llm"):
            raise ValueError(f"decision_engine must be 'rule_based' or 'llm', got {decision_engine!r}")
        if isinstance(allow_fetch, bool) is False:
            raise ValueError(f"allow_fetch must be a boolean, got {allow_fetch!r}")
        if max_new_fetches is not None and (
            isinstance(max_new_fetches, bool)
            or not isinstance(max_new_fetches, int)
            or max_new_fetches < 0
        ):
            raise ValueError(f"max_new_fetches must be None or a non-negative integer, got {max_new_fetches!r}")
        span_days = (
            datetime.fromisoformat(config.to_date).date() - datetime.fromisoformat(config.from_date).date()
        ).days
        if span_days < 0 or span_days > MAX_DATE_RANGE_DAYS:
            raise ValueError(f"Date range ({span_days} days) must be in [0, {MAX_DATE_RANGE_DAYS}] days")
        _assert_store_paths_distinct(self.source_db_path, self.cache_db_path, self.runs_db_path)

        eff_allow_fetch = bool(allow_fetch)
        eff_force_refresh = False

        run_id = f"bt-{uuid.uuid4().hex[:12]}"
        created_at = datetime.now(timezone.utc).isoformat()
        params = _serialize_config(
            config,
            allow_fetch=eff_allow_fetch,
            max_new_fetches=max_new_fetches,
            engine_mode=engine_mode,
            data_provider=data_provider,
            decision_engine=decision_engine,
            include_news=include_news,
            symbols=symbols,
            force_refresh=eff_force_refresh,
        )
        params_json = json.dumps(params, allow_nan=False)

        with self._lifecycle_lock:
            if self._shutting_down:
                raise RuntimeError("Backtest executor unavailable")

            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                active_count = int(
                    conn.execute("SELECT COUNT(*) FROM backtest_runs WHERE status IN ('PENDING', 'RUNNING')").fetchone()[0]
                )
                if active_count >= MAX_ACTIVE_JOBS:
                    raise BacktestQueueFullError(
                        f"Backtest queue full ({active_count}/{MAX_ACTIVE_JOBS} active jobs)"
                    )
                conn.execute(
                    """
                    INSERT INTO backtest_runs (run_id, status, params_json, caller, created_at)
                    VALUES (?, 'PENDING', ?, ?, ?)
                    """,
                    (run_id, params_json, str(caller or ""), created_at),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

            try:
                self._executor.submit(
                    self._execute_job,
                    run_id,
                    config,
                    eff_allow_fetch,
                    max_new_fetches,
                    engine_mode,
                    data_provider,
                    decision_engine,
                    include_news,
                    symbols,
                )
            except Exception as exc:
                logger.error("Failed to enqueue backtest run %s: %s", run_id, exc)
                failed_at = datetime.now(timezone.utc).isoformat()
                try:
                    conn = self._connect()
                    try:
                        with conn:
                            conn.execute(
                                """
                                UPDATE backtest_runs
                                SET status = 'FAILED', error = 'Failed to enqueue job', finished_at = ?
                                WHERE run_id = ? AND status = 'PENDING'
                                """,
                                (failed_at, run_id),
                            )
                    finally:
                        conn.close()
                except Exception as db_exc:
                    logger.warning("Failed to mark run %s FAILED after enqueue error: %s", run_id, db_exc)
                raise RuntimeError("Backtest executor unavailable") from exc
        return {
            "run_id": run_id,
            "status": "PENDING",
            "params": params,
            "caller": str(caller or ""),
            "created_at": created_at,
        }

    def _execute_job(
        self,
        run_id: str,
        config: BacktestConfig,
        allow_fetch: bool,
        max_new_fetches: Optional[int],
        engine_mode: str = "replay",
        data_provider: str = "moomoo_subscribed",
        decision_engine: str = "rule_based",
        include_news: bool = False,
        symbols: Optional[List[str]] = None,
    ) -> None:
        started_at = datetime.now(timezone.utc).isoformat()
        cancel_event = threading.Event()
        with self._lifecycle_lock:
            if self._shutting_down:
                return
            self._cancel_events[run_id] = cancel_event

        try:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "UPDATE backtest_runs SET status = 'RUNNING', started_at = ? WHERE run_id = ? AND status = 'PENDING'",
                        (started_at, run_id),
                    )
                    if cur.rowcount == 0:
                        logger.info("Skipping backtest run %s: no longer PENDING", run_id)
                        return
            finally:
                conn.close()

            last_write_mono = 0.0

            def _persist_progress(
                progress_info: Dict[str, Any],
                snapshot: Optional[Dict[str, Any]] = None,
                *,
                force: bool = False,
            ) -> None:
                nonlocal last_write_mono
                if cancel_event.is_set() or self._shutting_down:
                    return
                now_mono = time.monotonic()
                if not force and (now_mono - last_write_mono) < LIVE_PROGRESS_MIN_INTERVAL_SECONDS:
                    return
                try:
                    eff_progress = dict(progress_info)
                    progress_json = json.dumps(eff_progress, allow_nan=False)
                    snap_summary_json = (
                        json.dumps(snapshot.get("summary", {}), allow_nan=False)
                        if snapshot is not None
                        else None
                    )
                    snap_result_json = (
                        json.dumps(snapshot, allow_nan=False)
                        if snapshot is not None
                        else None
                    )
                    pconn = self._connect()
                    try:
                        pconn.execute("BEGIN IMMEDIATE")
                        prow = pconn.execute(
                            "SELECT status, progress_json FROM backtest_runs WHERE run_id = ?",
                            (run_id,),
                        ).fetchone()
                        if prow is None or str(prow["status"] or "").upper() != "RUNNING":
                            pconn.rollback()
                            return
                        cur_prog = _safe_json_loads(prow["progress_json"])
                        if isinstance(cur_prog, dict) and cur_prog.get("cancel_requested"):
                            pconn.rollback()
                            return
                        if snap_result_json is not None:
                            pconn.execute(
                                """
                                UPDATE backtest_runs
                                SET progress_json = ?,
                                    summary_json = ?,
                                    result_json = ?
                                WHERE run_id = ? AND status = 'RUNNING'
                                """,
                                (progress_json, snap_summary_json, snap_result_json, run_id),
                            )
                        else:
                            pconn.execute(
                                """
                                UPDATE backtest_runs
                                SET progress_json = ?
                                WHERE run_id = ? AND status = 'RUNNING'
                                """,
                                (progress_json, run_id),
                            )
                        pconn.commit()
                        last_write_mono = now_mono
                    except Exception:
                        pconn.rollback()
                        raise
                    finally:
                        pconn.close()
                except Exception as pexc:
                    logger.warning("Failed to persist live progress for %s: %s", run_id, pexc)

            def _finalize_cancelled(partial: Optional[Dict[str, Any]]) -> None:
                finished_at = datetime.now(timezone.utc).isoformat()

                existing_prog = (
                    dict(partial.get("meta", {}).get("progress"))
                    if isinstance(partial, dict) and isinstance(partial.get("meta", {}).get("progress"), dict)
                    else {}
                )
                raw_pct = existing_prog.get("progress_pct", 0.0)
                if isinstance(raw_pct, bool):
                    safe_pct = 0.0
                else:
                    try:
                        safe_pct = _clamp_progress_pct(float(raw_pct))
                    except (TypeError, ValueError):
                        safe_pct = 0.0
                cancel_progress = {
                    **existing_prog,
                    "progress_pct": safe_pct,
                    "phase": "CANCELLED",
                    "cancel_requested": True,
                    "updated_at": finished_at,
                }
                partial_summary_json = None
                partial_result_json = None
                if isinstance(partial, dict):
                    partial_meta = partial.get("meta")
                    if isinstance(partial_meta, dict):
                        partial_meta["progress"] = dict(cancel_progress)
                    try:
                        partial_summary_json = json.dumps(partial.get("summary", {}), allow_nan=False)
                        partial_result_json = json.dumps(partial, allow_nan=False)
                    except (TypeError, ValueError) as ser_exc:
                        logger.warning("Failed to serialize partial result for cancelled run %s: %s", run_id, ser_exc)
                        partial_summary_json = None
                        partial_result_json = None
                try:
                    progress_json = json.dumps(cancel_progress, allow_nan=False)
                except (TypeError, ValueError) as prog_exc:
                    logger.warning("Failed to serialize cancel_progress for %s: %s", run_id, prog_exc)
                    progress_json = json.dumps(
                        {
                            "progress_pct": safe_pct,
                            "phase": "CANCELLED",
                            "cancel_requested": True,
                            "updated_at": finished_at,
                        },
                        allow_nan=False,
                    )
                cconn = self._connect()
                try:
                    with cconn:
                        if partial_result_json is not None:
                            cconn.execute(
                                """
                                UPDATE backtest_runs
                                SET status = 'CANCELLED',
                                    summary_json = ?,
                                    result_json = ?,
                                    progress_json = ?,
                                    error = 'Cancelled by user',
                                    finished_at = ?
                                WHERE run_id = ? AND status = 'RUNNING'
                                """,
                                (partial_summary_json, partial_result_json, progress_json, finished_at, run_id),
                            )
                        else:
                            cconn.execute(
                                """
                                UPDATE backtest_runs
                                SET status = 'CANCELLED',
                                    progress_json = ?,
                                    error = 'Cancelled by user',
                                    finished_at = ?
                                WHERE run_id = ? AND status = 'RUNNING'
                                """,
                                (progress_json, finished_at, run_id),
                            )
                finally:
                    cconn.close()

            if engine_mode == "full_system":
                from .backtest_providers import build_moomoo_subscribed_fetcher
                from .backtest_simulator import BacktestCancelledError, run_full_system_backtest

                client = self._client_provider()
                if client is None:
                    raise RuntimeError("Moomoo OpenD client unavailable for K-line fetch")
                sim_cache_path = self.cache_db_path
                if allow_fetch:
                    # ON: try subscribed K-line first, then fall back to get_history_kline() if uncovered.
                    sim_fetcher = build_opend_fetcher(client)
                else:
                    # OFF: subscribed-only (0 history quota); cache allow_fetch=True lets the 0-quota fetcher run.
                    sim_fetcher = build_moomoo_subscribed_fetcher(client)
                sim_force_refresh = False

                sim_cache = BacktestKlineCache(
                    cache_db_path=sim_cache_path,
                    fetcher=sim_fetcher,
                    quota_fn=None,
                    max_new_fetches=max_new_fetches,
                    allow_fetch=True,
                    force_refresh=sim_force_refresh,
                )
                sibling_screener = self.source_db_path.parent / "screener_config.sqlite"
                screener_db_path = (
                    sibling_screener
                    if sibling_screener.exists()
                    else (BridgeConfig.SHARED_DATA_DIR / "screener_config.sqlite")
                )
                try:
                    result = run_full_system_backtest(
                        self.source_db_path,
                        sim_cache,
                        config,
                        screener_db_path=screener_db_path,
                        data_provider=data_provider,
                        decision_engine=decision_engine,
                        include_news=include_news,
                        symbols=symbols,
                        on_progress=_persist_progress,
                        cancel_event=cancel_event,
                    )
                except BacktestCancelledError as cancel_exc:
                    if self._shutting_down:
                        return
                    _finalize_cancelled(cancel_exc.partial_result)
                    return
            else:
                fetcher: Optional[Callable[[str, str, str, str], Dict[str, Any]]] = None
                quota_fn: Optional[Callable[[], Any]] = None
                if allow_fetch:
                    client = self._client_provider()
                    if client is None:
                        raise RuntimeError("Moomoo OpenD client unavailable for live K-line fetch")
                    fetcher = build_opend_fetcher(client)
                    # Quota check is enforced inside build_opend_fetcher() so 0-quota
                    # get_cur_kline_with_sub() still runs when 30-day history quota is 0.
                    quota_fn = None

                cache = BacktestKlineCache(
                    cache_db_path=self.cache_db_path,
                    fetcher=fetcher,
                    quota_fn=quota_fn,
                    max_new_fetches=max_new_fetches,
                    allow_fetch=allow_fetch,
                )
                result = run_backtest(self.source_db_path, cache, config)

            if self._shutting_down:
                return
            if cancel_event.is_set():
                _finalize_cancelled(result)
                return

            summary_json = json.dumps(result.get("summary", {}), allow_nan=False)
            result_json = json.dumps(result, allow_nan=False)
            finished_at = datetime.now(timezone.utc).isoformat()
            final_progress = (
                result.get("meta", {}).get("progress")
                if isinstance(result, dict)
                else None
            ) or {
                "progress_pct": 100.0,
                "phase": "COMPLETED",
                "cancel_requested": False,
                "updated_at": finished_at,
            }
            final_progress_json = json.dumps(final_progress, allow_nan=False)

            should_finalize_cancelled = False
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                crow = conn.execute(
                    "SELECT status, progress_json FROM backtest_runs WHERE run_id = ?",
                    (run_id,),
                ).fetchone()
                if crow is not None and str(crow["status"] or "").upper() == "RUNNING":
                    cur_prog = _safe_json_loads(crow["progress_json"])
                    if isinstance(cur_prog, dict) and cur_prog.get("cancel_requested"):
                        conn.rollback()
                        should_finalize_cancelled = True
                    else:
                        conn.execute(
                            """
                            UPDATE backtest_runs
                            SET status = 'COMPLETED',
                                summary_json = ?,
                                result_json = ?,
                                progress_json = ?,
                                error = NULL,
                                finished_at = ?
                            WHERE run_id = ? AND status = 'RUNNING'
                            """,
                            (summary_json, result_json, final_progress_json, finished_at, run_id),
                        )
                        conn.commit()
                else:
                    conn.rollback()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            if should_finalize_cancelled and not self._shutting_down:
                _finalize_cancelled(result)
        except Exception as exc:
            logger.exception("Backtest run %s failed: %s", run_id, exc)
            finished_at = datetime.now(timezone.utc).isoformat()
            safe_error = f"Backtest execution failed ({type(exc).__name__})"
            failed_progress_json = json.dumps(
                {
                    "phase": "FAILED",
                    "cancel_requested": False,
                    "updated_at": finished_at,
                },
                allow_nan=False,
            )
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE backtest_runs
                        SET status = 'FAILED',
                            progress_json = ?,
                            error = ?,
                            finished_at = ?
                        WHERE run_id = ? AND status IN ('PENDING', 'RUNNING')
                        """,
                        (failed_progress_json, safe_error, finished_at, run_id),
                    )
            finally:
                conn.close()
        finally:
            with self._lifecycle_lock:
                self._cancel_events.pop(run_id, None)

    def list_runs(self, limit: int = 20, offset: int = 0) -> Dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 100:
            raise ValueError(f"limit must be an integer in [1, 100], got {limit!r}")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError(f"offset must be a non-negative integer, got {offset!r}")

        conn = self._connect()
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM backtest_runs").fetchone()[0])
            rows = conn.execute(
                """
                SELECT run_id, status, params_json, summary_json, progress_json, error, caller,
                       created_at, started_at, finished_at
                FROM backtest_runs
                ORDER BY created_at DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        finally:
            conn.close()

        items: List[Dict[str, Any]] = []
        for r in rows:
            items.append(
                {
                    "run_id": r["run_id"],
                    "status": r["status"],
                    "params": _safe_json_loads(r["params_json"]),
                    "summary": _safe_json_loads(r["summary_json"]),
                    "progress": _safe_json_loads(r["progress_json"]),
                    "error": r["error"],
                    "caller": r["caller"],
                    "created_at": r["created_at"],
                    "started_at": r["started_at"],
                    "finished_at": r["finished_at"],
                }
            )
        return {"total": total, "limit": limit, "offset": offset, "runs": items}

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        clean_id = str(run_id or "").strip()
        if not clean_id:
            return None
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT run_id, status, params_json, summary_json, result_json, progress_json,
                       error, caller, created_at, started_at, finished_at
                FROM backtest_runs
                WHERE run_id = ?
                """,
                (clean_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "status": row["status"],
            "params": _safe_json_loads(row["params_json"]),
            "summary": _safe_json_loads(row["summary_json"]),
            "result": _safe_json_loads(row["result_json"]),
            "progress": _safe_json_loads(row["progress_json"]),
            "error": row["error"],
            "caller": row["caller"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    def cancel_run(self, run_id: str) -> Dict[str, Any]:
        """Request cancellation for a PENDING or RUNNING full_system backtest run."""
        clean_id = str(run_id or "").strip()
        if not clean_id:
            return {"outcome": "NOT_FOUND"}
        now_iso = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, params_json, progress_json FROM backtest_runs WHERE run_id = ?",
                (clean_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                return {"outcome": "NOT_FOUND"}
            cur_status = str(row["status"] or "").upper()
            if cur_status == "PENDING":
                cancel_progress = {
                    "progress_pct": 0.0,
                    "phase": "CANCELLED",
                    "cancel_requested": True,
                    "updated_at": now_iso,
                }
                conn.execute(
                    """
                    UPDATE backtest_runs
                    SET status = 'CANCELLED',
                        progress_json = ?,
                        error = 'Cancelled by user',
                        finished_at = ?
                    WHERE run_id = ? AND status = 'PENDING'
                    """,
                    (json.dumps(cancel_progress, allow_nan=False), now_iso, clean_id),
                )
                conn.commit()
                with self._lifecycle_lock:
                    cancel_event = self._cancel_events.get(clean_id)
                if cancel_event is not None:
                    cancel_event.set()
                return {"outcome": "CANCELLED", "status": "CANCELLED", "cancel_requested": True}
            if cur_status == "RUNNING":
                params = _safe_json_loads(row["params_json"])
                if not isinstance(params, dict):
                    params = {}
                engine_mode = str(params.get("engine_mode") or "replay").strip().lower()
                if engine_mode != "full_system":
                    conn.rollback()
                    return {"outcome": "UNSUPPORTED_RUNNING", "status": "RUNNING", "cancel_requested": False}
                existing_progress = _safe_json_loads(row["progress_json"])
                if not isinstance(existing_progress, dict):
                    existing_progress = {}
                existing_progress["phase"] = "CANCELLING"
                existing_progress["cancel_requested"] = True
                existing_progress["updated_at"] = now_iso
                try:
                    prog_json = json.dumps(existing_progress, allow_nan=False)
                except (TypeError, ValueError):
                    prog_json = json.dumps(
                        {
                            "phase": "CANCELLING",
                            "cancel_requested": True,
                            "updated_at": now_iso,
                        },
                        allow_nan=False,
                    )
                conn.execute(
                    """
                    UPDATE backtest_runs
                    SET progress_json = ?
                    WHERE run_id = ? AND status = 'RUNNING'
                    """,
                    (prog_json, clean_id),
                )
                conn.commit()
                with self._lifecycle_lock:
                    cancel_event = self._cancel_events.get(clean_id)
                if cancel_event is not None:
                    cancel_event.set()
                return {"outcome": "CANCELLING", "status": "RUNNING", "cancel_requested": True}
            conn.rollback()
            return {"outcome": "NOT_ACTIVE", "status": cur_status, "cancel_requested": False}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def delete_run(self, run_id: str) -> str:
        clean_id = str(run_id or "").strip()
        if not clean_id:
            return "NOT_FOUND"
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status FROM backtest_runs WHERE run_id = ?",
                (clean_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                return "NOT_FOUND"
            if str(row["status"]) in ACTIVE_STATUSES:
                conn.rollback()
                return "ACTIVE"
            conn.execute("DELETE FROM backtest_runs WHERE run_id = ?", (clean_id,))
            conn.commit()
            return "DELETED"
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def cache_status(self) -> Dict[str, Any]:
        # Strictly read-only: never create or run DDL on backtest_cache.sqlite during a GET.
        total_bars = 0
        total_ranges = 0
        if self.cache_db_path.is_file():
            uri = f"{self.cache_db_path.resolve().as_uri()}?mode=ro"
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = sqlite3.connect(uri, uri=True, timeout=5.0)
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "kline_bars" in tables:
                    total_bars = int(conn.execute("SELECT COUNT(*) FROM kline_bars").fetchone()[0])
                if "fetch_log" in tables:
                    total_ranges = int(conn.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0])
            except Exception as exc:
                logger.warning("Failed to read backtest cache stats: %s", exc)
            finally:
                if conn is not None:
                    conn.close()

        cache_stats = {
            "cache_db_path": self.cache_db_path.name,
            "total_bars": total_bars,
            "total_ranges": total_ranges,
        }
        quota: Dict[str, Any]
        try:
            client = self._client_provider()
            raw_quota = client.get_kline_quota() if client is not None else None
            if isinstance(raw_quota, dict):
                quota = {
                    "status": raw_quota.get("status", "UNAVAILABLE"),
                    "connected": bool(raw_quota.get("connected", False)),
                    "used_quota": raw_quota.get("used_quota"),
                    "remain_quota": raw_quota.get("remain_quota"),
                    "error": "OpenD quota unavailable" if raw_quota.get("error") else None,
                }
            else:
                quota = {
                    "status": "UNAVAILABLE",
                    "connected": False,
                    "used_quota": None,
                    "remain_quota": None,
                    "error": "OpenD quota unavailable",
                }
        except Exception as exc:
            logger.warning("Failed to read OpenD K-line quota for cache-status: %s", exc)
            quota = {
                "status": "UNAVAILABLE",
                "connected": False,
                "used_quota": None,
                "remain_quota": None,
                "error": "OpenD quota unavailable",
            }
        return {"cache": cache_stats, "quota": quota}

    def shutdown(self, wait: bool = False, cancel_futures: bool = True) -> None:
        with self._lifecycle_lock:
            self._shutting_down = True
            events = list(self._cancel_events.values())
            executor = self._executor
        # Signal active workers to unwind promptly (self._shutting_down ensures FAILED attribution).
        for ev in events:
            ev.set()
        # Release _lifecycle_lock before blocking on worker completion to prevent deadlock.
        executor.shutdown(wait=wait, cancel_futures=cancel_futures)
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            failed_prog = json.dumps(
                {"phase": "FAILED", "cancel_requested": False, "updated_at": now_iso},
                allow_nan=False,
            )
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        UPDATE backtest_runs
                        SET status = 'FAILED',
                            progress_json = ?,
                            error = 'Cancelled during server shutdown',
                            finished_at = ?
                        WHERE status IN ('PENDING', 'RUNNING')
                        """,
                        (failed_prog, now_iso),
                    )
            finally:
                conn.close()
        except Exception as exc:
            logger.warning("Failed to mark cancelled jobs during shutdown: %s", exc)


_store_lock = threading.Lock()
_store_instance: Optional[BacktestRunStore] = None


def get_backtest_store() -> BacktestRunStore:
    global _store_instance
    if _store_instance is not None:
        return _store_instance
    with _store_lock:
        if _store_instance is None:
            shared = BridgeConfig.SHARED_DATA_DIR
            _store_instance = BacktestRunStore(
                runs_db_path=shared / "backtest_runs.sqlite",
                source_db_path=BridgeConfig.AGENT_ACTIVITY_DB,
                cache_db_path=shared / "backtest_cache.sqlite",
            )
    return _store_instance


def shutdown_backtest_store() -> None:
    global _store_instance
    with _store_lock:
        if _store_instance is not None:
            _store_instance.shutdown(wait=False, cancel_futures=True)
            _store_instance = None
