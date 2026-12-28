"""SQLite persistence for daily live L0 Stage 0-2 snapshots."""

from __future__ import annotations

import logging
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

try:
    _ET_TZ = ZoneInfo("America/New_York")
except Exception as _tz_exc:
    logger.warning("ZoneInfo('America/New_York') unavailable (%s); falling back to UTC", _tz_exc)
    _ET_TZ = timezone.utc
DEFAULT_SNAPSHOT_DB_NAME = "l0_snapshots.sqlite"


def _safe_float(val: Any, default: Optional[float] = None, *, non_negative: bool = False) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(f):
        return default
    if non_negative and f < 0.0:
        return default
    return f


def _normalize_us_symbol(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    if not s:
        return ""
    if s.startswith("US."):
        return s
    return f"US.{s}"


def derive_et_trade_date(data_as_of: Optional[str], fallback_ts: Optional[datetime] = None) -> str:
    """Convert an ISO timestamp to an America/New_York YYYY-MM-DD trade date."""
    dt: Optional[datetime] = None
    if data_as_of:
        raw = str(data_as_of).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            logger.warning("Could not parse data_as_of=%r for L0 snapshot trade_date; using fallback_ts", data_as_of)
    if dt is None:
        dt = fallback_ts or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return dt.astimezone(_ET_TZ).strftime("%Y-%m-%d")
    except Exception as exc:
        logger.warning("ET timezone conversion failed (%s); falling back to UTC date", exc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS l0_snapshot_runs (
            trade_date TEXT NOT NULL,
            trading_mode TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            spy_change_pct REAL,
            stage0_count INTEGER NOT NULL DEFAULT 0,
            momentum_count INTEGER NOT NULL DEFAULT 0,
            setup_count INTEGER NOT NULL DEFAULT 0,
            watchlist_count INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL,
            is_live INTEGER NOT NULL,
            market_status TEXT NOT NULL,
            PRIMARY KEY (trade_date, trading_mode)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS l0_daily_snapshots (
            trade_date TEXT NOT NULL,
            trading_mode TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            spy_change_pct REAL,
            symbol TEXT NOT NULL,
            name TEXT,
            price REAL,
            change_pct REAL,
            adv_20 REAL,
            market_cap REAL,
            rvol_15m REAL,
            rs_spy REAL,
            open_price REAL,
            high REAL,
            low REAL,
            prev_close REAL,
            intraday_range_pct REAL,
            gap_pct REAL,
            dist_52w REAL,
            exchange TEXT,
            lane TEXT NOT NULL DEFAULT '',
            lane_score REAL NOT NULL DEFAULT 0.0,
            in_watchlist INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (trade_date, trading_mode, symbol)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_l0_daily_snapshots_date_mode "
        "ON l0_daily_snapshots (trade_date, trading_mode)"
    )


def save_l0_snapshot(
    db_path: Path,
    *,
    enriched_stocks: List[Dict[str, Any]],
    momentum_candidates: List[Dict[str, Any]],
    setup_candidates: List[Dict[str, Any]],
    watchlist_symbols: List[str],
    trading_mode: str,
    spy_change_pct: float,
    generated_at: str,
    data_as_of: Optional[str] = None,
    fallback_ts: Optional[datetime] = None,
    source: str = "REAL",
    is_live: bool = True,
    market_status: str = "OPEN",
) -> bool:
    """
    Persist Stage 0-2 enriched metrics, lane tags, and Stage 3 watchlist flags atomically
    for a real live scan. Returns True when rows were saved, False when skipped.
    """
    if str(source or "").strip().upper() != "REAL" or is_live is not True:
        return False

    mode_upper = str(trading_mode or "DAY").strip().upper()
    if mode_upper not in ("DAY", "SWING"):
        mode_upper = "DAY"
    trade_date = derive_et_trade_date(data_as_of or generated_at, fallback_ts=fallback_ts)
    spy_chg = _safe_float(spy_change_pct, 0.0)

    ordered_lanes = (
        (("MOMENTUM", momentum_candidates), ("SETUP", setup_candidates))
        if mode_upper == "SWING"
        else (("SETUP", setup_candidates), ("MOMENTUM", momentum_candidates))
    )
    lane_by_sym: Dict[str, Dict[str, Any]] = {}
    for default_lane, cands in ordered_lanes:
        for cand in cands:
            sym = _normalize_us_symbol(cand.get("symbol"))
            if not sym:
                continue
            cand_lane = str(cand.get("lane") or default_lane).upper()
            cand_score = _safe_float(cand.get("lane_score"), 0.0) or 0.0
            prev = lane_by_sym.get(sym)
            # Keep higher score for duplicates in the same lane; higher-priority lane always wins.
            if prev is not None and prev["lane"] == cand_lane and prev["lane_score"] > cand_score:
                continue
            lane_by_sym[sym] = {"lane": cand_lane, "lane_score": cand_score}
    watchlist_set = {_normalize_us_symbol(s) for s in watchlist_symbols if _normalize_us_symbol(s)}

    rows_to_write = []
    seen_syms = set()
    for s in enriched_stocks:
        sym = _normalize_us_symbol(s.get("symbol"))
        if not sym or sym in seen_syms:
            continue
        seen_syms.add(sym)
        lane_meta = lane_by_sym.get(sym, {})
        rows_to_write.append(
            (
                trade_date,
                mode_upper,
                str(generated_at),
                spy_chg,
                sym,
                str(s.get("name") or sym),
                _safe_float(s.get("price"), None, non_negative=True),
                _safe_float(s.get("change_pct"), None),
                _safe_float(s.get("adv_20"), None, non_negative=True),
                _safe_float(s.get("market_cap"), None, non_negative=True),
                _safe_float(s.get("rvol_15m"), None, non_negative=True),
                _safe_float(s.get("rs_spy"), None),
                _safe_float(s.get("open_price"), None, non_negative=True),
                _safe_float(s.get("high"), None, non_negative=True),
                _safe_float(s.get("low"), None, non_negative=True),
                _safe_float(s.get("prev_close"), None, non_negative=True),
                _safe_float(s.get("intraday_range_pct"), None, non_negative=True),
                _safe_float(s.get("gap_pct"), None),
                _safe_float(s.get("dist_52w"), None),
                str(s.get("exchange")) if s.get("exchange") is not None else None,
                str(lane_meta.get("lane") or ""),
                float(lane_meta.get("lane_score") or 0.0),
                1 if sym in watchlist_set else 0,
            )
        )

    # Never destructively overwrite a prior snapshot with an empty transient scan.
    if not rows_to_write:
        logger.warning(
            "Skipping empty L0 snapshot for %s (%s): 0 enriched rows",
            trade_date,
            mode_upper,
        )
        return False

    actual_mom_count = sum(1 for r in rows_to_write if r[20] == "MOMENTUM")
    actual_setup_count = sum(1 for r in rows_to_write if r[20] == "SETUP")
    actual_wl_count = sum(1 for r in rows_to_write if r[22] == 1)

    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Use autocommit + explicit BEGIN IMMEDIATE to prevent DEFERRED check-then-act deadlocks.
    conn = sqlite3.connect(str(target), timeout=5.0, isolation_level=None)
    try:
        _init_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur_status = str(market_status or "").strip().upper()
            cur_has_candidates = (actual_mom_count + actual_setup_count + actual_wl_count) > 0
            # Preserve the first live OPEN snapshot with candidates per (trade_date, trading_mode)
            # to prevent end-of-day intraday lookahead during backtest replays.
            existing = conn.execute(
                """
                SELECT market_status, momentum_count, setup_count, watchlist_count
                FROM l0_snapshot_runs
                WHERE trade_date = ? AND trading_mode = ?
                """,
                (trade_date, mode_upper),
            ).fetchone()
            if existing is not None:
                prev_status = str(existing[0] or "").strip().upper()
                prev_has_candidates = (
                    int(existing[1] or 0) + int(existing[2] or 0) + int(existing[3] or 0)
                ) > 0
                if prev_status == "OPEN":
                    # Only allow replacing a 0-candidate OPEN snapshot when the new OPEN scan has candidates.
                    if prev_has_candidates or cur_status != "OPEN" or not cur_has_candidates:
                        conn.execute("ROLLBACK")
                        return False
                elif cur_status != "OPEN":
                    conn.execute("ROLLBACK")
                    return False

            conn.execute(
                """
                INSERT INTO l0_snapshot_runs (
                    trade_date, trading_mode, generated_at, spy_change_pct,
                    stage0_count, momentum_count, setup_count, watchlist_count,
                    source, is_live, market_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trade_date, trading_mode) DO UPDATE SET
                    generated_at=excluded.generated_at,
                    spy_change_pct=excluded.spy_change_pct,
                    stage0_count=excluded.stage0_count,
                    momentum_count=excluded.momentum_count,
                    setup_count=excluded.setup_count,
                    watchlist_count=excluded.watchlist_count,
                    source=excluded.source,
                    is_live=excluded.is_live,
                    market_status=excluded.market_status
                """,
                (
                    trade_date,
                    mode_upper,
                    str(generated_at),
                    spy_chg,
                    len(rows_to_write),
                    actual_mom_count,
                    actual_setup_count,
                    actual_wl_count,
                    str(source).upper(),
                    1 if is_live else 0,
                    cur_status,
                ),
            )
            # Replace any prior non-OPEN rows for (trade_date, trading_mode) atomically.
            conn.execute(
                "DELETE FROM l0_daily_snapshots WHERE trade_date = ? AND trading_mode = ?",
                (trade_date, mode_upper),
            )
            conn.executemany(
                """
                INSERT INTO l0_daily_snapshots (
                    trade_date, trading_mode, generated_at, spy_change_pct,
                    symbol, name, price, change_pct, adv_20, market_cap,
                    rvol_15m, rs_spy, open_price, high, low, prev_close,
                    intraday_range_pct, gap_pct, dist_52w, exchange,
                    lane, lane_score, in_watchlist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_write,
            )
            conn.execute("COMMIT")
            return True
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
    finally:
        conn.close()
