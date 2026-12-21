import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple


class QuotaExceededError(Exception):
    """Raised when the 100 symbols per 30-day rolling window quota is exhausted."""
    pass


class QuotaTracker:
    """
    Manages and enforces Moomoo OpenAPI quota boundaries.
    Hard rule: Maximum 100 unique symbols for historical K-line in a 30-day rolling window.
    Realtime subscription cap: 15 concurrent symbols (30 slots out of 100 max).
    """

    def __init__(self, db_path: Path, max_30d_symbols: int = 100, max_realtime_symbols: int = 15):
        self.db_path = db_path
        self.max_30d_symbols = max_30d_symbols
        self.max_realtime_symbols = max_realtime_symbols
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS kline_quota_history (
                    symbol TEXT PRIMARY KEY,
                    first_requested_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    request_count INTEGER NOT NULL DEFAULT 1
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS realtime_subscriptions (
                    symbol TEXT PRIMARY KEY,
                    subscribed_at TEXT NOT NULL,
                    slots_used INTEGER NOT NULL DEFAULT 2
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS opend_quota_sync (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    used_quota INTEGER NOT NULL,
                    remain_quota INTEGER NOT NULL,
                    total_quota INTEGER NOT NULL,
                    synced_at TEXT NOT NULL
                )
            """)
            conn.commit()

    def clean_expired(self, current_time: Optional[datetime] = None) -> int:
        """Removes symbols whose 30-day window has expired."""
        now = current_time or datetime.now(timezone.utc)
        now_str = now.isoformat()
        with self._get_connection() as conn:
            cursor = conn.execute(
                "DELETE FROM kline_quota_history WHERE expires_at <= ?",
                (now_str,)
            )
            deleted = cursor.rowcount
            conn.commit()
            return deleted

    def get_active_symbol_count(self, current_time: Optional[datetime] = None) -> int:
        """Returns the number of unique active symbols in the rolling 30-day window."""
        self.clean_expired(current_time)
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT COUNT(*) as cnt FROM kline_quota_history")
            row = cursor.fetchone()
            return row["cnt"] if row else 0

    @staticmethod
    def _extract_opend_detail(item: Any, fallback_time: datetime) -> Optional[Tuple[str, datetime]]:
        """Extracts (symbol, request_time) from a Moomoo get_history_kl_quota detail item."""
        if isinstance(item, dict):
            symbol = item.get("code") or item.get("symbol")
            raw_time = item.get("request_time")
        elif isinstance(item, str):
            symbol = item
            raw_time = None
        else:
            symbol = getattr(item, "code", None) or getattr(item, "symbol", None)
            raw_time = getattr(item, "request_time", None)

        if not symbol or not str(symbol).strip():
            return None

        req_dt = fallback_time
        if isinstance(raw_time, datetime):
            req_dt = raw_time if raw_time.tzinfo else raw_time.replace(tzinfo=timezone.utc)
        elif isinstance(raw_time, str) and raw_time.strip():
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    req_dt = datetime.strptime(raw_time.strip(), fmt).replace(tzinfo=timezone.utc)
                    break
                except ValueError:
                    continue
            else:
                try:
                    parsed = datetime.fromisoformat(raw_time.strip())
                    req_dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
                except ValueError:
                    req_dt = fallback_time

        return str(symbol).strip(), req_dt

    def _get_synced_opend_quota(self) -> Optional[Dict[str, Any]]:
        """Returns the persisted OpenD quota snapshot if available."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT used_quota, remain_quota, total_quota, synced_at FROM opend_quota_sync WHERE id = 1"
            ).fetchone()
            if not row:
                return None
            return {
                "used_quota": int(row["used_quota"]),
                "remain_quota": int(row["remain_quota"]),
                "total_quota": int(row["total_quota"]),
                "synced_at": row["synced_at"],
            }

    def sync_from_opend(
        self,
        used_quota: int,
        remain_quota: int,
        detail_list: Optional[List[Any]] = None,
        current_time: Optional[datetime] = None,
    ) -> Dict[str, int]:
        """
        Synchronizes local SQLite quota state with authoritative Moomoo OpenD
        get_history_kl_quota(get_detail=True) output, clearing phantom entries.
        """
        now = current_time or datetime.now(timezone.utc)
        used = max(0, int(used_quota))
        remain = max(0, int(remain_quota))
        total = used + remain

        with self._get_connection() as conn:
            if detail_list is not None:
                parsed_entries: Dict[str, datetime] = {}
                for item in detail_list:
                    extracted = self._extract_opend_detail(item, now)
                    if extracted:
                        sym, req_dt = extracted
                        parsed_entries[sym] = req_dt

                if parsed_entries:
                    placeholders = ",".join("?" for _ in parsed_entries)
                    conn.execute(
                        f"DELETE FROM kline_quota_history WHERE symbol NOT IN ({placeholders})",
                        tuple(parsed_entries.keys()),
                    )
                    for sym, req_dt in parsed_entries.items():
                        expires_at = req_dt + timedelta(days=30)
                        conn.execute(
                            """
                            INSERT INTO kline_quota_history (symbol, first_requested_at, expires_at, request_count)
                            VALUES (?, ?, ?, 1)
                            ON CONFLICT(symbol) DO UPDATE SET
                                first_requested_at = excluded.first_requested_at,
                                expires_at = excluded.expires_at
                            """,
                            (sym, req_dt.isoformat(), expires_at.isoformat()),
                        )
                else:
                    conn.execute("DELETE FROM kline_quota_history")

            conn.execute(
                """
                INSERT INTO opend_quota_sync (id, used_quota, remain_quota, total_quota, synced_at)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    used_quota = excluded.used_quota,
                    remain_quota = excluded.remain_quota,
                    total_quota = excluded.total_quota,
                    synced_at = excluded.synced_at
                """,
                (used, remain, total, now.isoformat()),
            )
            conn.commit()

        return self.get_quota_summary(now)

    def is_symbol_active(self, symbol: str, current_time: Optional[datetime] = None) -> bool:
        """Returns True if symbol is already in the active 30-day K-line list."""
        self.clean_expired(current_time)
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT 1 FROM kline_quota_history WHERE symbol = ?",
                (symbol,)
            )
            return cursor.fetchone() is not None

    def get_remaining_kline_quota(self, current_time: Optional[datetime] = None) -> int:
        """Returns remaining 30-day K-line quota (synced OpenD value if present, else local fallback)."""
        synced = self._get_synced_opend_quota()
        if synced is not None:
            return max(0, int(synced["remain_quota"]))
        used = self.get_active_symbol_count(current_time)
        return max(0, self.max_30d_symbols - used)

    def can_request_symbol(self, symbol: str, current_time: Optional[datetime] = None) -> bool:
        """Checks if a symbol can be requested without exceeding the 30-day K-line quota."""
        if self.is_symbol_active(symbol, current_time):
            return True
        return self.get_remaining_kline_quota(current_time) > 0

    def record_symbol_request(self, symbol: str, current_time: Optional[datetime] = None) -> bool:
        """
        Records a historical K-line request for a symbol.
        Returns True if successful, or raises QuotaExceededError if quota is full.
        """
        now = current_time or datetime.now(timezone.utc)
        self.clean_expired(now)

        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT symbol, request_count FROM kline_quota_history WHERE symbol = ?",
                (symbol,)
            )
            row = cursor.fetchone()
            if row:
                conn.execute(
                    "UPDATE kline_quota_history SET request_count = request_count + 1 WHERE symbol = ?",
                    (symbol,)
                )
                conn.commit()
                return True

            # Check capacity before inserting new symbol
            count_cursor = conn.execute("SELECT COUNT(*) as cnt FROM kline_quota_history")
            count = count_cursor.fetchone()["cnt"]
            if count >= self.max_30d_symbols:
                raise QuotaExceededError(
                    f"Moomoo OpenAPI historical K-line quota exhausted: {count}/{self.max_30d_symbols} symbols used."
                )

            expires_at = now + timedelta(days=30)
            conn.execute(
                "INSERT INTO kline_quota_history (symbol, first_requested_at, expires_at, request_count) VALUES (?, ?, ?, 1)",
                (symbol, now.isoformat(), expires_at.isoformat())
            )
            conn.commit()
            return True

    def get_realtime_subscribed_count(self) -> int:
        """Returns the number of symbols currently subscribed to real-time streams."""
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT COUNT(*) as cnt FROM realtime_subscriptions")
            row = cursor.fetchone()
            return row["cnt"] if row else 0

    def get_quota_summary(self, current_time: Optional[datetime] = None) -> Dict[str, int]:
        """Provides a dictionary summary of quota usage."""
        synced = self._get_synced_opend_quota()
        if synced is not None:
            used_kline = int(synced["used_quota"])
            rem_kline = max(0, int(synced["remain_quota"]))
        else:
            used_kline = self.get_active_symbol_count(current_time)
            rem_kline = max(0, self.max_30d_symbols - used_kline)
        used_rt_symbols = self.get_realtime_subscribed_count()
        used_rt_slots = used_rt_symbols * 2  # Quote + 15M bar = 2 slots
        total_rt_slots = (
            int(synced["total_quota"])
            if synced is not None and int(synced.get("total_quota", 0)) > 0
            else self.max_30d_symbols
        )
        rem_rt_slots = max(0, total_rt_slots - used_rt_slots)

        return {
            "kline_30d_used": used_kline,
            "kline_30d_remaining": rem_kline,
            "realtime_subscribed": used_rt_slots,
            "realtime_remaining": rem_rt_slots
        }
