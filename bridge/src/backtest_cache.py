"""
Local SQLite K-line cache with range deduplication and quota guards for backtesting.
Never modifies live trading databases and never submits broker orders.
"""

from __future__ import annotations

import logging
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from .retrospective import validate_trade_date

logger = logging.getLogger(__name__)

NY_TZ = ZoneInfo("America/New_York")
ALLOWED_INTERVALS = ("1m", "5m", "15m", "day")


def _parse_finite_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, str) and not value.strip():
        return default
    try:
        num = float(value)
    except (ValueError, TypeError):
        return default
    return num if math.isfinite(num) else default


def _normalize_symbol(symbol: Any) -> str:
    clean = str(symbol or "").strip().upper()
    return clean


def _normalize_interval(interval: Any) -> str:
    clean = str(interval or "").strip().lower()
    if clean not in ALLOWED_INTERVALS:
        raise ValueError(f"Unsupported interval '{interval}'. Allowed: {ALLOWED_INTERVALS}")
    return clean


def _parse_bar_timestamp_ny(raw_time: Any, is_daily: bool = False) -> Optional[datetime]:
    """Parse bar timestamp (ISO string or Unix epoch seconds) into America/New_York datetime."""
    if raw_time is None or isinstance(raw_time, bool):
        return None
    if isinstance(raw_time, (int, float)):
        if not math.isfinite(raw_time) or raw_time <= 0:
            return None
        try:
            dt = datetime.fromtimestamp(float(raw_time), tz=timezone.utc).astimezone(NY_TZ)
            if is_daily:
                return datetime(dt.year, dt.month, dt.day, 16, 0, 0, tzinfo=NY_TZ)
            return dt
        except (OSError, OverflowError, ValueError):
            return None
    text = str(raw_time).strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            if not is_daily:
                return None
            dt = datetime.fromisoformat(f"{text}T16:00:00")
            return dt.replace(tzinfo=NY_TZ)
        if text.endswith(("Z", "z")):
            text = f"{text[:-1]}+00:00"
        dt = datetime.fromisoformat(text)
        if is_daily and dt.hour == 0 and dt.minute == 0 and dt.second == 0 and dt.microsecond == 0:
            # Preserve feed calendar date for midnight daily bars so UTC midnight never shifts back a day in NY.
            return datetime(dt.year, dt.month, dt.day, 16, 0, 0, tzinfo=NY_TZ)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=NY_TZ)
        return dt.astimezone(NY_TZ)
    except ValueError:
        return None


def _validate_candle(candle: Any, is_daily: bool = False) -> Optional[Dict[str, Any]]:
    """Validate and normalize a single OHLCV candle dict. Returns None if malformed."""
    if not isinstance(candle, dict):
        return None
    raw_time = candle.get("time") or candle.get("time_key")
    bar_dt = _parse_bar_timestamp_ny(raw_time, is_daily=is_daily)
    if bar_dt is None:
        return None

    o = _parse_finite_float(candle.get("open"))
    h = _parse_finite_float(candle.get("high"))
    l = _parse_finite_float(candle.get("low"))
    c = _parse_finite_float(candle.get("close"))
    raw_vol = candle.get("volume")
    if raw_vol is None:
        v: Optional[float] = 0.0
    else:
        v = _parse_finite_float(raw_vol)

    if None in (o, h, l, c, v):
        return None
    assert o is not None and h is not None and l is not None and c is not None and v is not None
    if o <= 0.0 or h <= 0.0 or l <= 0.0 or c <= 0.0 or v < 0.0:
        return None
    if h < l or h < max(o, c) or l > min(o, c):
        return None

    bar_time = bar_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "time": bar_time,
        "bar_date": bar_dt.strftime("%Y-%m-%d"),
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
    }


class BacktestKlineCache:
    """
    Stores historical OHLCV bars locally in SQLite so backtests reuse bars
    without burning Moomoo OpenD K-line quota on repeated runs.
    """

    def __init__(
        self,
        cache_db_path: Path | str,
        fetcher: Optional[Callable[[str, str, str, str], Dict[str, Any]]] = None,
        quota_fn: Optional[Callable[[], Any]] = None,
        max_new_fetches: Optional[int] = None,
        allow_fetch: bool = True,
        force_refresh: bool = False,
    ) -> None:
        if max_new_fetches is not None and (
            isinstance(max_new_fetches, bool) or not isinstance(max_new_fetches, int) or max_new_fetches < 0
        ):
            raise ValueError(f"max_new_fetches must be None or a non-negative integer, got {max_new_fetches!r}")
        if not isinstance(force_refresh, bool):
            raise ValueError(f"force_refresh must be a boolean, got {force_refresh!r}")
        self.cache_db_path = Path(cache_db_path)
        self.fetcher = fetcher
        self.quota_fn = quota_fn
        self.max_new_fetches = max_new_fetches
        self.allow_fetch = bool(allow_fetch)
        self.force_refresh = force_refresh
        self.new_fetches_used = 0
        self.cache_hits = 0
        self.cache_misses = 0
        self.dropped_malformed_bars = 0
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.cache_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.cache_db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS kline_bars (
                        symbol TEXT NOT NULL,
                        interval TEXT NOT NULL,
                        bar_time TEXT NOT NULL,
                        bar_date TEXT NOT NULL,
                        open REAL NOT NULL,
                        high REAL NOT NULL,
                        low REAL NOT NULL,
                        close REAL NOT NULL,
                        volume REAL NOT NULL,
                        PRIMARY KEY (symbol, interval, bar_time)
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_kline_bars_lookup
                    ON kline_bars (symbol, interval, bar_date, bar_time)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS fetch_log (
                        symbol TEXT NOT NULL,
                        interval TEXT NOT NULL,
                        start_date TEXT NOT NULL,
                        end_date TEXT NOT NULL,
                        bar_count INTEGER NOT NULL,
                        fetched_at TEXT NOT NULL,
                        PRIMARY KEY (symbol, interval, start_date, end_date)
                    )
                    """
                )
        finally:
            conn.close()

    def has_covering_range(self, symbol: str, interval: str, start_date: str, end_date: str) -> bool:
        norm_sym = _normalize_symbol(symbol)
        norm_int = _normalize_interval(interval)
        s_date = validate_trade_date(start_date)
        e_date = validate_trade_date(end_date)
        if not norm_sym or s_date > e_date:
            return False

        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT start_date, end_date FROM fetch_log
                WHERE symbol = ? AND interval = ?
                ORDER BY start_date ASC, end_date ASC
                """,
                (norm_sym, norm_int),
            ).fetchall()
            if not rows:
                return False
            # Merge overlapping or contiguous daily ranges (next_day == start_date)
            target_start = datetime.fromisoformat(s_date).date()
            target_end = datetime.fromisoformat(e_date).date()
            merged_start = None
            merged_end = None
            for row in rows:
                rs = datetime.fromisoformat(str(row["start_date"])).date()
                re = datetime.fromisoformat(str(row["end_date"])).date()
                if merged_start is None:
                    merged_start, merged_end = rs, re
                elif rs <= merged_end + timedelta(days=1):
                    if re > merged_end:
                        merged_end = re
                else:
                    if merged_start <= target_start and merged_end >= target_end:
                        return True
                    merged_start, merged_end = rs, re
            return merged_start is not None and merged_start <= target_start and merged_end >= target_end
        finally:
            conn.close()

    def store_bars(
        self,
        symbol: str,
        interval: str,
        candles: Sequence[Dict[str, Any]],
        start_date: str,
        end_date: str,
        is_complete: bool = True,
    ) -> int:
        norm_sym = _normalize_symbol(symbol)
        if not norm_sym:
            raise ValueError("symbol must be non-empty")
        norm_int = _normalize_interval(interval)
        s_date = validate_trade_date(start_date)
        e_date = validate_trade_date(end_date)
        if s_date > e_date:
            raise ValueError(f"start_date ({s_date}) must be <= end_date ({e_date})")

        dedup_rows: Dict[str, Tuple[str, str, str, str, float, float, float, float, float]] = {}
        dropped = 0
        is_daily = norm_int == "day"
        for raw in candles or []:
            parsed = _validate_candle(raw, is_daily=is_daily)
            if parsed is None:
                dropped += 1
                continue
            if parsed["bar_date"] < s_date or parsed["bar_date"] > e_date:
                continue
            dedup_rows[parsed["time"]] = (
                norm_sym,
                norm_int,
                parsed["time"],
                parsed["bar_date"],
                parsed["open"],
                parsed["high"],
                parsed["low"],
                parsed["close"],
                parsed["volume"],
            )
        valid_rows = list(dedup_rows.values())

        if dropped > 0:
            self.dropped_malformed_bars += dropped
            logger.warning(
                "Dropped %d malformed candle(s) for %s %s (%s..%s)",
                dropped,
                norm_sym,
                norm_int,
                s_date,
                e_date,
            )

        now_ny_date = datetime.now(NY_TZ).date().isoformat()
        # Never permanently mark a range covered when bars were dropped, incomplete, or mid-session.
        can_mark_covered = (
            bool(valid_rows)
            and dropped == 0
            and bool(is_complete)
            and (e_date < now_ny_date)
        )

        now_iso = datetime.now(timezone.utc).isoformat()
        conn = self._connect()
        try:
            with conn:
                if valid_rows:
                    conn.executemany(
                        """
                        INSERT INTO kline_bars (symbol, interval, bar_time, bar_date, open, high, low, close, volume)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(symbol, interval, bar_time) DO UPDATE SET
                            bar_date = excluded.bar_date,
                            open = excluded.open,
                            high = excluded.high,
                            low = excluded.low,
                            close = excluded.close,
                            volume = excluded.volume
                        """,
                        valid_rows,
                    )
                if can_mark_covered:
                    conn.execute(
                        """
                        INSERT INTO fetch_log (symbol, interval, start_date, end_date, bar_count, fetched_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(symbol, interval, start_date, end_date) DO UPDATE SET
                            bar_count = excluded.bar_count,
                            fetched_at = excluded.fetched_at
                        """,
                        (norm_sym, norm_int, s_date, e_date, len(valid_rows), now_iso),
                    )
                else:
                    reason = (
                        "0 valid bars returned"
                        if not valid_rows
                        else (
                            f"{dropped} malformed bar(s) dropped"
                            if dropped > 0
                            else ("partial/truncated response" if not is_complete else "end_date is current/future NY session")
                        )
                    )
                    logger.warning(
                        "Skipping fetch_log entry for %s %s (%s..%s): %s",
                        norm_sym,
                        norm_int,
                        s_date,
                        e_date,
                        reason,
                    )
        finally:
            conn.close()
        return len(valid_rows)

    def _read_bars(self, symbol: str, interval: str, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT bar_time, bar_date, open, high, low, close, volume
                FROM kline_bars
                WHERE symbol = ? AND interval = ? AND bar_date >= ? AND bar_date <= ?
                ORDER BY bar_time ASC
                """,
                (symbol, interval, start_date, end_date),
            ).fetchall()
            return [
                {
                    "time": str(r["bar_time"]),
                    "bar_date": str(r["bar_date"]),
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r["volume"]),
                }
                for r in rows
            ]
        finally:
            conn.close()

    def _check_remaining_quota(self) -> Optional[int]:
        if self.quota_fn is None:
            return None
        try:
            raw = self.quota_fn()
            if isinstance(raw, bool) or raw is None:
                return 0
            if isinstance(raw, dict):
                rem = raw.get("remaining_quota")
                if rem is None:
                    rem = raw.get("remain_quota")
                if isinstance(rem, bool) or rem is None:
                    return 0
                return int(rem)
            return int(raw)
        except Exception as exc:
            logger.warning("Failed to query K-line quota; failing closed for fetch: %s", exc)
            return 0

    def read_cached_bars(
        self,
        symbol: str,
        interval: str,
        start_date: str,
        end_date: str,
    ) -> List[Dict[str, Any]]:
        """Read cached bars strictly read-only (never calls fetcher or increments new_fetches_used)."""
        norm_sym = _normalize_symbol(symbol)
        if not norm_sym:
            return []
        norm_int = _normalize_interval(interval)
        s_date = validate_trade_date(start_date)
        e_date = validate_trade_date(end_date)
        if s_date > e_date:
            raise ValueError(f"start_date ({s_date}) must be <= end_date ({e_date})")
        return self._read_bars(norm_sym, norm_int, s_date, e_date)

    def get_bars(
        self,
        symbol: str,
        interval: str,
        start_date: str,
        end_date: str,
    ) -> List[Dict[str, Any]]:
        norm_sym = _normalize_symbol(symbol)
        if not norm_sym:
            logger.warning("Skipping K-line lookup for empty symbol")
            return []
        norm_int = _normalize_interval(interval)
        s_date = validate_trade_date(start_date)
        e_date = validate_trade_date(end_date)
        if s_date > e_date:
            raise ValueError(f"start_date ({s_date}) must be <= end_date ({e_date})")

        if not self.force_refresh and self.has_covering_range(norm_sym, norm_int, s_date, e_date):
            self.cache_hits += 1
            return self._read_bars(norm_sym, norm_int, s_date, e_date)

        # Only read pre-loaded bars if we skip fetching or the fetch fails.
        if not self.allow_fetch or self.fetcher is None:
            self.cache_misses += 1
            return self._read_bars(norm_sym, norm_int, s_date, e_date)

        if self.max_new_fetches is not None and self.new_fetches_used >= self.max_new_fetches:
            logger.warning(
                "K-line fetch budget exhausted (%d/%d); skipping fetch for %s %s (%s..%s)",
                self.new_fetches_used,
                self.max_new_fetches,
                norm_sym,
                norm_int,
                s_date,
                e_date,
            )
            self.cache_misses += 1
            return self._read_bars(norm_sym, norm_int, s_date, e_date)

        remaining_quota = self._check_remaining_quota()
        if remaining_quota is not None and remaining_quota <= 0:
            logger.warning(
                "OpenD K-line quota exhausted (remaining=%s); skipping fetch for %s %s",
                remaining_quota,
                norm_sym,
                norm_int,
            )
            self.cache_misses += 1
            return self._read_bars(norm_sym, norm_int, s_date, e_date)

        self.cache_misses += 1
        self.new_fetches_used += 1
        try:
            resp = self.fetcher(norm_sym, norm_int, s_date, e_date)
        except Exception as exc:
            logger.warning("K-line fetcher raised error for %s %s: %s", norm_sym, norm_int, exc)
            return self._read_bars(norm_sym, norm_int, s_date, e_date)

        if not isinstance(resp, dict) or resp.get("status") != "OK":
            err = resp.get("error") if isinstance(resp, dict) else resp
            logger.warning("K-line fetch failed for %s %s (%s..%s): %s", norm_sym, norm_int, s_date, e_date, err)
            return self._read_bars(norm_sym, norm_int, s_date, e_date)

        raw_candles = resp.get("candles")
        if raw_candles is None:
            candles = []
        elif isinstance(raw_candles, (list, tuple)):
            candles = raw_candles
        else:
            logger.warning(
                "K-line fetch returned non-sequence candles (%s) for %s %s",
                type(raw_candles).__name__,
                norm_sym,
                norm_int,
            )
            return self._read_bars(norm_sym, norm_int, s_date, e_date)
        is_complete = (
            resp.get("is_complete") is True
            and not bool(resp.get("is_partial") or resp.get("truncated"))
        )
        self.store_bars(norm_sym, norm_int, candles, s_date, e_date, is_complete=is_complete)
        return self._read_bars(norm_sym, norm_int, s_date, e_date)

    def stats(self) -> Dict[str, Any]:
        conn = self._connect()
        try:
            total_bars = int(conn.execute("SELECT COUNT(*) FROM kline_bars").fetchone()[0])
            total_ranges = int(conn.execute("SELECT COUNT(*) FROM fetch_log").fetchone()[0])
        finally:
            conn.close()
        return {
            "cache_db_path": str(self.cache_db_path),
            "total_bars": total_bars,
            "total_ranges": total_ranges,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "new_fetches_used": self.new_fetches_used,
            "max_new_fetches": self.max_new_fetches,
            "dropped_malformed_bars": self.dropped_malformed_bars,
        }
