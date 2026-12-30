import concurrent.futures
import logging
import math
import os
import random
import socket
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

try:
    from moomoo import (
        OpenSecTradeContext, TrdEnv, TrdMarket, RET_OK, SysConfig,
        OpenQuoteContext, SubType, KLType, Market, TradeDateMarket,
        OrderType, TrdSide, ModifyOrderOp, OrderStatus, TimeInForce
    )
    from moomoo.common.open_context_base import OpenContextBase, ContextStatus, ReqInfo, PacketErr
    # Patch OpenContextBase._init_connect_sync to avoid infinite while loop on auth failure
    _orig_init_connect_sync = OpenContextBase._init_connect_sync
    def _safe_init_connect_sync(self):
        self._auto_reconnect = False
        return _orig_init_connect_sync(self)
    OpenContextBase._init_connect_sync = _safe_init_connect_sync

    def _fast_req_info_wait(self):
        if self.is_sync:
            ret = self.event.wait(timeout=2.0)
            if not ret:
                self.err = PacketErr.Timeout
                self.msg = 'Abnormal event timeout'
    ReqInfo.wait = _fast_req_info_wait
except ImportError:
    OpenSecTradeContext = None
    OpenQuoteContext = None
    SubType = None
    KLType = None
    Market = None
    TradeDateMarket = None
    TrdEnv = None
    TrdMarket = None
    RET_OK = 0
    ContextStatus = None
    SysConfig = None
    OrderType = None
    TrdSide = None
    ModifyOrderOp = None
    OrderStatus = None
    TimeInForce = None


class SimulateOnlySecurityError(RuntimeError):
    """Raised whenever an operation attempts to use a non-SIMULATE trading environment."""
    pass


class SubscriptionManager:
    """
    Manages active Moomoo OpenAPI K-line subscriptions.
    - Max 100 concurrent subscription slots.
    - 60-second minimum subscription hold time (enforced by Moomoo OpenD).
    - Ref counting when multiple requests view the same symbol+interval.
    - Delayed unsubscribe cleanup worker (cooldown 65s).
    - LRU eviction of pending unsubscriptions when approaching limit (>= 80 slots).
    """

    INTERVAL_MAP = {
        "day": ("day", "K_DAY"),
        "1d": ("day", "K_DAY"),
        "15m": ("15m", "K_15M"),
        "5m": ("5m", "K_5M"),
        "1m": ("1m", "K_1M"),
    }

    def __init__(self, client: "MoomooClient"):
        self.client = client
        self.subscriptions: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.RLock()
        try:
            env_slots = int(os.getenv("MAX_SUBSCRIPTION_SLOTS", os.getenv("MAX_KLINE_30D_SYMBOLS", "100")))
        except (ValueError, TypeError):
            env_slots = 100
        self.max_slots = max(1, env_slots)
        self._slots_synced = False

    def _refresh_max_slots(self, ctx: Any) -> None:
        """Query OpenD for actual subscription quota when connected."""
        if self._slots_synced or ctx is None:
            return
        try:
            query_fn = getattr(ctx, "query_subscription", None)
            if callable(query_fn):
                ret, data = query_fn(is_all_conn=True)
                if ret == RET_OK and isinstance(data, dict):
                    used = int(data.get("total_used", 0) or 0)
                    remain = int(data.get("remain", 0) or 0)
                    total = used + remain
                    if total > 0:
                        self.max_slots = total
                        self._slots_synced = True
        except Exception as e:
            logger.warning("Failed to query OpenD subscription limit, using %d: %s", self.max_slots, e)

    @staticmethod
    def normalize_symbol(symbol: Optional[str]) -> str:
        if not symbol or not isinstance(symbol, str):
            return ""
        s = symbol.strip().upper()
        if not s:
            return ""
        if "." not in s:
            s = f"US.{s}"
        return s

    @classmethod
    def normalize_interval(cls, interval: Optional[str]) -> Tuple[str, Any, Any]:
        """
        Returns (normalized_interval_str, SubType_val, KLType_val).
        Defaults to 'day' if unrecognized.
        """
        raw = str(interval or "day").strip().lower()
        norm_key, sdk_key = cls.INTERVAL_MAP.get(raw, ("day", "K_DAY"))
        sub_type_val = getattr(SubType, sdk_key, sdk_key) if SubType else sdk_key
        kl_type_val = getattr(KLType, sdk_key, sdk_key) if KLType else sdk_key
        return norm_key, sub_type_val, kl_type_val

    def get_subscriptions(self) -> List[Dict[str, Any]]:
        with self.lock:
            now = time.time()
            res = []
            for k, v in self.subscriptions.items():
                res.append({
                    "key": k,
                    "symbol": v["symbol"],
                    "interval": v["interval"],
                    "ref_count": v["ref_count"],
                    "pending_unsub": v["pending_unsub"],
                    "hold_duration_sec": round(now - v["subscribed_at"], 1),
                    "can_unsubscribe": (now - v["subscribed_at"]) >= 60.0
                })
            return res

    def _evict_expired_unsub(self) -> int:
        """
        LRU eviction for slots marked pending_unsub that have passed the 60s minimum hold.
        Must be called under self.lock.
        """
        now = time.time()
        evicted = 0
        to_remove = []
        for key, entry in self.subscriptions.items():
            if entry["pending_unsub"] and (now - entry["subscribed_at"]) >= 60.0:
                to_remove.append((key, entry))

        if to_remove:
            ctx = self.client.get_quote_context()
            for key, entry in to_remove:
                if ctx is not None:
                    try:
                        ctx.unsubscribe([entry["symbol"]], [entry["subtype"]])
                    except Exception as e:
                        logger.warning("Error unsubscribing %s during LRU eviction: %s", key, e)
                del self.subscriptions[key]
                evicted += 1
                logger.info("Evicted expired K-line subscription slot for %s", key)
        return evicted

    def cleanup_expired_subscriptions(self) -> int:
        """
        Called by periodic background worker to clean up pending unsubscriptions.
        Only unbinds if hold duration >= 65s (grace period over 60s OpenD minimum).
        Also reaps orphaned subscriptions where ref_count > 0 but last_accessed >= 300s (5 minutes).
        """
        with self.lock:
            now = time.time()
            to_remove = []
            for key, entry in self.subscriptions.items():
                # Server-side orphan reaper: mark abandoned subscriptions as pending_unsub
                if not entry["pending_unsub"] and (now - entry.get("last_accessed", entry["subscribed_at"])) >= 300.0:
                    logger.warning(
                        "Reaping orphaned subscription %s (idle for %.1fs with ref_count %d)",
                        key, now - entry.get("last_accessed", entry["subscribed_at"]), entry["ref_count"]
                    )
                    entry["ref_count"] = 0
                    entry["pending_unsub"] = True
                    entry["release_time"] = now

                if entry["pending_unsub"] and (now - entry["subscribed_at"]) >= 65.0:
                    to_remove.append((key, entry))

            if not to_remove:
                return 0

            ctx = self.client.get_quote_context()
            evicted = 0
            for key, entry in to_remove:
                if ctx is not None:
                    try:
                        ctx.unsubscribe([entry["symbol"]], [entry["subtype"]])
                    except Exception as e:
                        logger.warning("Background cleanup unsubscribe error for %s: %s", key, e)
                del self.subscriptions[key]
                evicted += 1
                logger.info("Cleaned up expired subscription slot for %s (held %.1fs)", key, now - entry["subscribed_at"])
            return evicted

    def release_subscription(self, symbol: str, interval: str = "day") -> Dict[str, Any]:
        norm_sym = self.normalize_symbol(symbol)
        norm_int, subtype, _ = self.normalize_interval(interval)
        if not norm_sym:
            return {"status": "ERROR", "error": "Symbol is required"}

        key = f"{norm_sym}:{norm_int}"
        with self.lock:
            if key not in self.subscriptions:
                return {"status": "OK", "released": norm_sym, "interval": norm_int, "active": False}

            sub = self.subscriptions[key]
            sub["ref_count"] = max(0, sub["ref_count"] - 1)
            now = time.time()
            if sub["ref_count"] == 0:
                sub["pending_unsub"] = True
                sub["release_time"] = now
                if (now - sub["subscribed_at"]) >= 65.0:
                    ctx = self.client.get_quote_context()
                    if ctx is not None:
                        try:
                            ctx.unsubscribe([sub["symbol"]], [sub["subtype"]])
                        except Exception as e:
                            logger.warning("Immediate unsubscribe error for %s: %s", key, e)
                    del self.subscriptions[key]
                    logger.info("Immediately unsubscribed %s after release (held %.1fs)", key, now - sub["subscribed_at"])
                    return {"status": "OK", "released": norm_sym, "interval": norm_int, "active": False}
                else:
                    logger.info("Marked %s pending_unsub (held %.1fs, waiting for 65s cooldown)", key, now - sub["subscribed_at"])
            return {"status": "OK", "released": norm_sym, "interval": norm_int, "active": sub["ref_count"] > 0}

    def get_kline(self, symbol: str, interval: str = "day", num: int = 100, acquire_sub: bool = True) -> Dict[str, Any]:
        norm_sym = self.normalize_symbol(symbol)
        if not norm_sym:
            return {
                "status": "ERROR",
                "connected": False,
                "symbol": symbol,
                "interval": interval,
                "candles": [],
                "error": "Symbol is required"
            }

        norm_int, subtype, kltype = self.normalize_interval(interval)
        try:
            num = int(num)
        except (ValueError, TypeError):
            num = 100
        num = max(10, min(1000, num))

        # Check OpenD connectivity
        conn_status = self.client.get_connection_status()
        if conn_status not in ("CONNECTED", "IDLE"):
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "interval": norm_int,
                "candles": [],
                "sub_acquired": False,
                "error": f"OpenD gateway is not authenticated (status: {conn_status})"
            }

        key = f"{norm_sym}:{norm_int}"
        with self.lock:
            # Manage subscription slot
            if key in self.subscriptions:
                sub = self.subscriptions[key]
                sub["last_accessed"] = time.time()
                if acquire_sub:
                    sub["pending_unsub"] = False
                    sub["ref_count"] = max(1, sub["ref_count"] + 1)
            else:
                ctx = self.client.get_quote_context()
                if ctx is None:
                    return {
                        "status": "UNAVAILABLE",
                        "connected": False,
                        "opend_status": conn_status,
                        "symbol": norm_sym,
                        "interval": norm_int,
                        "candles": [],
                        "sub_acquired": False,
                        "error": "OpenQuoteContext tidak dapat diinisialisasi"
                    }

                self._refresh_max_slots(ctx)
                evict_threshold = max(1, int(self.max_slots * 0.8))
                if len(self.subscriptions) >= evict_threshold:
                    self._evict_expired_unsub()

                if len(self.subscriptions) >= self.max_slots:
                    return {
                        "status": "ERROR",
                        "connected": True,
                        "symbol": norm_sym,
                        "interval": norm_int,
                        "candles": [],
                        "sub_acquired": False,
                        "error": f"Had kuota langganan OpenD penuh ({self.max_slots} slot serentak)"
                    }

                if norm_int != "day":
                    ret, sub_data = ctx.subscribe([norm_sym], [subtype], extended_time=True)
                else:
                    ret, sub_data = ctx.subscribe([norm_sym], [subtype])
                if ret != RET_OK:
                    err_str = str(sub_data or "")
                    is_otc = "OTC" in err_str.upper()
                    is_not_avail = "NOT AVAILABLE" in err_str.upper()
                    if is_otc:
                        return {
                            "status": "UNSUPPORTED",
                            "error_type": "OTC_MARKET",
                            "connected": True,
                            "opend_status": conn_status,
                            "symbol": norm_sym,
                            "interval": norm_int,
                            "candles": [],
                            "sub_acquired": False,
                            "error": f"OTC market symbol ({norm_sym}) is not supported for K-line data by Moomoo OpenAPI"
                        }
                    elif is_not_avail:
                        return {
                            "status": "UNSUPPORTED",
                            "error_type": "QUOTE_NOT_AVAILABLE",
                            "connected": True,
                            "opend_status": conn_status,
                            "symbol": norm_sym,
                            "interval": norm_int,
                            "candles": [],
                            "sub_acquired": False,
                            "error": f"K-line quote unavailable for {norm_sym}: {err_str}"
                        }
                    return {
                        "status": "ERROR",
                        "error_type": "SUBSCRIPTION_FAILED",
                        "connected": True,
                        "opend_status": conn_status,
                        "symbol": norm_sym,
                        "interval": norm_int,
                        "candles": [],
                        "sub_acquired": False,
                        "error": f"Gagal melanggan data K-line untuk {norm_sym}: {sub_data}"
                    }

                now_ts = time.time()
                self.subscriptions[key] = {
                    "symbol": norm_sym,
                    "interval": norm_int,
                    "subtype": subtype,
                    "kltype": kltype,
                    "subscribed_at": now_ts,
                    "last_accessed": now_ts,
                    "ref_count": 1 if acquire_sub else 0,
                    "pending_unsub": False if acquire_sub else True,
                    "release_time": None if acquire_sub else now_ts,
                }
                logger.info("Subscribed to %s (%s, acquire_sub=%s). Active slots: %d", norm_sym, norm_int, acquire_sub, len(self.subscriptions))

        # Query candle data
        ctx = self.client.get_quote_context()
        if ctx is None:
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "interval": norm_int,
                "candles": [],
                "sub_acquired": bool(acquire_sub),
                "error": "OpenQuoteContext tidak tersedia"
            }

        try:
            ret, kl_data = ctx.get_cur_kline(norm_sym, num=num, ktype=kltype)
            if ret != RET_OK:
                return {
                    "status": "ERROR",
                    "connected": True,
                    "opend_status": "CONNECTED",
                    "symbol": norm_sym,
                    "interval": norm_int,
                    "candles": [],
                    "sub_acquired": bool(acquire_sub),
                    "error": f"get_cur_kline returned {ret}: {kl_data}"
                }

            candles = []
            if kl_data is not None and hasattr(kl_data, "iterrows"):
                for _, row in kl_data.iterrows():
                    time_raw = str(row.get("time_key", ""))
                    t_val = time_raw
                    try:
                        if len(time_raw) == 10:
                            dt = datetime.strptime(time_raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                            t_unix = int(dt.timestamp())
                        else:
                            from zoneinfo import ZoneInfo
                            dt = datetime.strptime(time_raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("America/New_York"))
                            t_unix = int(dt.timestamp())
                    except Exception:
                        t_unix = None

                    candle_obj = {
                        "time": t_unix if norm_int != "day" else time_raw.split(" ")[0],
                        "timestamp": t_unix,
                        "time_str": time_raw,
                        "open": float(row.get("open", 0.0)),
                        "high": float(row.get("high", 0.0)),
                        "low": float(row.get("low", 0.0)),
                        "close": float(row.get("close", 0.0)),
                        "volume": float(row.get("volume", 0.0))
                    }
                    candles.append(candle_obj)

            return {
                "status": "HEALTHY",
                "connected": True,
                "opend_status": "CONNECTED",
                "symbol": norm_sym,
                "interval": norm_int,
                "count": len(candles),
                "candles": candles,
                "sub_acquired": bool(acquire_sub),
                "error": None
            }
        except Exception as e:
            logger.error("Error fetching K-line data for %s: %s", norm_sym, e)
            return {
                "status": "ERROR",
                "connected": True,
                "sub_acquired": bool(acquire_sub),
                "symbol": norm_sym,
                "interval": norm_int,
                "candles": [],
                "error": str(e)
            }


def _is_truthy_flag(val: Any) -> bool:
    """Safely interpret boolean/numeric/string flags without treating NaN as True."""
    if val is None:
        return False
    if isinstance(val, float) and math.isnan(val):
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    s = str(val).strip().lower()
    if s in ("", "none", "nan", "na", "<na>", "null", "false", "0", "no"):
        return False
    return s in ("true", "1", "yes")


def _clean_status_str(val: Any) -> str:
    """Normalize status/name string while filtering NaN/None representations."""
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "<na>", "null") else s


def _evaluate_security_tradability(
    sec_status: Any = None,
    stock_status: Any = None,
    suspension: Any = None,
    delisting: Any = None,
    stock_name: Any = None,
) -> Dict[str, Any]:
    """Evaluate delisted, suspended, and tradable state from broker metadata."""
    norm_sec = _clean_status_str(sec_status).upper()
    norm_stock = _clean_status_str(stock_status).upper()
    name_upper = _clean_status_str(stock_name).upper()

    is_delisted = (
        "(DELISTED)" in name_upper
        or _is_truthy_flag(delisting)
        or any(tok in val for val in (norm_sec, norm_stock) for tok in ("DELIST", "EXPIRED", "WITHDRAWN"))
    )
    is_suspended = (
        _is_truthy_flag(suspension)
        or any(tok in val for val in (norm_sec, norm_stock) for tok in ("SUSPEND", "HALT"))
    )
    non_tradable_status = any(
        tok in val for val in (norm_sec, norm_stock) for tok in ("NON_TRADABLE", "UNTRADABLE", "DISABLED", "CLOSED")
    )
    is_tradable = not (is_delisted or is_suspended or non_tradable_status)
    effective_status = norm_sec or norm_stock or (
        "DELISTED" if is_delisted else ("SUSPENDED" if is_suspended else "NORMAL")
    )
    return {
        "is_delisted": is_delisted,
        "is_suspended": is_suspended,
        "is_tradable": is_tradable,
        "sec_status": effective_status,
    }


class MoomooClient:
    """
    Gateway client wrapping Moomoo OpenAPI SDK / OpenD daemon.
    Strictly enforces fail-closed semantics:
    - Status is CONNECTED ONLY when OpenD is reachable AND trade context is authenticated
      AND get_acc_list and accinfo_query return RET_OK with real account data.
    - Otherwise status is WAIT_LOGIN (if socket reachable but unauthenticated) or DISCONNECTED.
    - Never uses silent simulated/fallback balances or mock accounts.
    """

    def __init__(self, host: str, port: int, trd_env: str = "SIMULATE", is_encrypt: Optional[bool] = None):
        self.host = host
        self.port = port
        requested_env = str(trd_env or "SIMULATE").strip().upper()
        if requested_env != "SIMULATE":
            raise SimulateOnlySecurityError(
                f"FATAL SECURITY VIOLATION: MoomooClient is strictly locked to SIMULATE (Paper Trading). "
                f"Requested environment '{requested_env}' is prohibited."
            )
        self.trd_env = "SIMULATE"
        if is_encrypt is not None:
            self.is_encrypt = is_encrypt
        else:
            try:
                from .config import BridgeConfig
                self.is_encrypt = BridgeConfig.ENABLE_PROTO_ENCRYPT
            except Exception:
                self.is_encrypt = True
        self._connected: bool = False
        self._account_id: Optional[str] = None
        self._cash_balance: Optional[float] = None
        self._total_equity: Optional[float] = None
        self._buying_power: Optional[float] = None
        self._last_status: str = "DISCONNECTED"
        self._last_error: Optional[str] = None
        self._available_accounts: List[Dict[str, Any]] = []
        self.lock = threading.RLock()
        self._last_positions: List[Dict[str, Any]] = []
        self._last_positions_ts: float = 0.0
        self._last_connect_ts: float = 0.0
        self._last_connect_attempt_ts: float = 0.0
        self._connect_ttl: float = 15.0
        self._positions_stale: bool = False
        self._positions_stale_reason: Optional[str] = None
        self._positions_cached_at: Optional[str] = None
        self._positions_last_good_at: Optional[str] = None
        self._positions_cache_ts: float = 0.0
        self._positions_cache_epoch: int = 0
        self._positions_cache_ttl: float = 2.0
        self._query_lock = threading.Lock()
        self._positions_inflight: bool = False
        self._positions_inflight_epoch: int = 0
        self._positions_cond = threading.Condition(self._query_lock)
        self._positions_flight_seq: int = 0
        self._consecutive_position_failures: int = 0
        self._last_reconnect_ts: float = 0.0
        self._reconnect_cooldown_sec: float = 5.0
        self._retry_max_attempts: int = 3
        self._retry_base_delay_sec: float = 0.25
        self._retry_jitter_sec: float = 0.1
        self._opend_manager: Any = None
        self._quote_ctx: Any = None
        self._trade_ctx: Any = None
        self._market_status_cache: Optional[Dict[str, Any]] = None
        self._market_status_cache_ts: float = 0.0
        self._market_status_cache_ttl: float = 10.0
        self._trading_days_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._trading_days_cache_ttl: float = 300.0
        self._trading_days_neg_cache_ttl: float = 60.0
        self._trading_days_cache_max_entries: int = 32
        self.subscription_manager = SubscriptionManager(self)

    def _clear_account_state(self, status: str, error: Optional[str] = None) -> None:
        """Reset connection and cached account balance state."""
        self._connected = False
        self._last_connect_ts = 0.0
        self._last_status = status
        self._last_error = error
        self._account_id = None
        self._cash_balance = None
        self._total_equity = None
        self._buying_power = None

    @staticmethod
    def _parse_finite_float(series_or_val: Any) -> Optional[float]:
        """Extract a finite float from a pandas Series or scalar; return None if missing/non-finite."""
        if series_or_val is None:
            return None
        if hasattr(series_or_val, "iloc"):
            if len(series_or_val) == 0:
                return None
            raw = series_or_val.iloc[0]
        else:
            raw = series_or_val
        if raw is None:
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        return val if math.isfinite(val) else None

    @classmethod
    def _extract_account_balances(cls, df_info: Any) -> Optional[Tuple[float, float, Optional[float]]]:
        """Extract (cash_balance, total_equity, buying_power) from accinfo_query DataFrame."""
        if df_info is None or getattr(df_info, "empty", True):
            return None
        cash = cls._parse_finite_float(df_info.get("cash", None))
        total_equity = cls._parse_finite_float(df_info.get("total_assets", None))
        if cash is None or total_equity is None:
            return None
        buying_power = cls._parse_finite_float(df_info.get("power", None))
        return cash, total_equity, buying_power

    def _reset_trade_context(self) -> None:
        """Safely closes and clears the cached OpenSecTradeContext so next call recreates it."""
        ctx = self._trade_ctx
        self._trade_ctx = None
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass

    def _compute_backoff_delay(self, attempt: int) -> float:
        """Compute exponential backoff delay with jitter for 1-based attempt index."""
        base = max(0.0, float(getattr(self, "_retry_base_delay_sec", 0.25)))
        jitter_max = max(0.0, float(getattr(self, "_retry_jitter_sec", 0.1)))
        delay = base * (2 ** max(0, attempt - 1))
        if jitter_max > 0:
            delay += random.uniform(0.0, jitter_max)
        return delay

    def _retry_opend_call(
        self,
        fn: Any,
        operation_name: str,
        max_attempts: Optional[int] = None,
    ) -> Tuple[Any, Any, Optional[str]]:
        """Execute an OpenD SDK call with bounded exponential backoff + jitter on transient errors."""
        attempts = max(1, int(max_attempts or getattr(self, "_retry_max_attempts", 3)))
        last_ret = -1
        last_data: Any = None
        last_err: Optional[str] = None
        for attempt in range(1, attempts + 1):
            try:
                ret_code, data = fn()
                if ret_code == RET_OK:
                    return ret_code, data, None
                last_ret = ret_code
                last_data = data
                last_err = f"{operation_name} returned ret_code={ret_code}: {data}"
                logger.warning(
                    "OpenD %s failed (attempt %d/%d, ret=%s): %s",
                    operation_name, attempt, attempts, ret_code, data
                )
            except Exception as exc:
                last_ret = -1
                last_data = None
                last_err = f"{operation_name} exception: {exc}"
                logger.warning(
                    "OpenD %s raised exception (attempt %d/%d): %s",
                    operation_name, attempt, attempts, exc
                )
            if attempt < attempts:
                delay = self._compute_backoff_delay(attempt)
                if delay > 0:
                    time.sleep(delay)
        return last_ret, last_data, last_err

    def _attempt_auto_recovery(self, reason: str) -> bool:
        """Reset broken trade context and attempt reconnect, rate-limited by cooldown."""
        now = time.monotonic()
        cooldown = max(0.0, float(getattr(self, "_reconnect_cooldown_sec", 5.0)))
        last_ts = float(getattr(self, "_last_reconnect_ts", 0.0))
        if last_ts > 0 and (now - last_ts) < cooldown:
            logger.debug("Skipping OpenD auto-reconnect (cooldown active, reason=%s)", reason)
            return False
        self._last_reconnect_ts = now
        logger.warning("Triggering OpenD auto-recovery reconnect (reason: %s)", reason)
        self._reset_trade_context()
        try:
            return bool(self.connect())
        except Exception as exc:
            logger.error("OpenD auto-recovery reconnect failed: %s", exc)
            return False

    def get_positions_meta(self) -> Dict[str, Any]:
        """Returns explicit stale/fresh metadata for the latest position query result."""
        return {
            "stale": bool(getattr(self, "_positions_stale", False)),
            "is_stale": bool(getattr(self, "_positions_stale", False)),
            "stale_reason": getattr(self, "_positions_stale_reason", None),
            "cached_at": getattr(self, "_positions_cached_at", None),
            "last_good_at": getattr(self, "_positions_last_good_at", None),
            "consecutive_failures": int(getattr(self, "_consecutive_position_failures", 0)),
        }

    def get_trade_context(self) -> Any:
        """Returns or creates a shared OpenSecTradeContext for paper trading execution."""
        if OpenSecTradeContext is None:
            return None
        if self._trade_ctx is None:
            try:
                if self.is_encrypt and SysConfig is not None:
                    try:
                        from .config import BridgeConfig
                        rsa_path = str(BridgeConfig.ensure_rsa_key())
                        SysConfig.enable_proto_encrypt(True)
                        SysConfig.set_init_rsa_file(rsa_path)
                    except Exception as rsa_err:
                        logger.warning("RSA key warning in trade context: %s", rsa_err)
                self._trade_ctx = OpenSecTradeContext(
                    filter_trdmarket=TrdMarket.US if TrdMarket else None,
                    host=self.host,
                    port=self.port,
                    is_encrypt=self.is_encrypt
                )
            except Exception as e:
                logger.error("Failed to create OpenSecTradeContext: %s", e)
                self._trade_ctx = None
        return self._trade_ctx

    def get_quote_context(self) -> Any:
        """Returns or creates a shared OpenQuoteContext for live subscriptions."""
        if OpenQuoteContext is None:
            return None
        if self._quote_ctx is None:
            try:
                if self.is_encrypt and SysConfig is not None:
                    try:
                        from .config import BridgeConfig
                        rsa_path = str(BridgeConfig.ensure_rsa_key())
                        SysConfig.enable_proto_encrypt(True)
                        SysConfig.set_init_rsa_file(rsa_path)
                    except Exception as rsa_err:
                        logger.warning("RSA key warning: %s", rsa_err)
                self._quote_ctx = OpenQuoteContext(
                    host=self.host,
                    port=self.port,
                    is_encrypt=self.is_encrypt
                )
            except Exception as e:
                logger.error("Failed to create OpenQuoteContext: %s", e)
                self._quote_ctx = None
        return self._quote_ctx

    def get_cur_kline_with_sub(self, symbol: str, interval: str = "day", num: int = 100, acquire_sub: bool = True) -> Dict[str, Any]:
        """Fetches current K-line candles using live subscription without burning 30-day quota."""
        return self.subscription_manager.get_kline(symbol=symbol, interval=interval, num=num, acquire_sub=acquire_sub)

    def release_kline_subscription(self, symbol: str, interval: str = "day") -> Dict[str, Any]:
        """Decrements ref count and triggers delayed unsubscribe cooldown."""
        return self.subscription_manager.release_subscription(symbol=symbol, interval=interval)

    _US_MARKET_STATE_MAP: Dict[str, Tuple[str, str, bool]] = {
        "MORNING": ("Regular", "regular", True),
        "AFTERNOON": ("Regular", "regular", True),
        "PRE_MARKET_BEGIN": ("Pre-Market", "extended", True),
        "PRE_MARKET_END": ("Pre-Market", "extended", True),
        "AFTER_HOURS_BEGIN": ("After-Hours", "extended", True),
        "AFTER_HOURS_END": ("After-Hours", "extended", True),
        "OVERNIGHT": ("Overnight", "extended", True),
        "NIGHT": ("Overnight", "extended", True),
        "NIGHT_OPEN": ("Overnight", "extended", True),
        "WAITING_OPEN": ("Waiting Open", "waiting", False),
        "AUCTION": ("Waiting Open", "waiting", False),
        "CLOSED": ("Closed", "closed", False),
        "REST": ("Closed", "closed", False),
        "NONE": ("Closed", "closed", False),
        "NIGHT_END": ("Closed", "closed", False),
    }

    @classmethod
    def map_us_market_state(
        cls,
        raw_state: Any,
        source: str = "moomoo_opend",
        updated_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Map a Moomoo MarketState value to a normalized US market status payload."""
        ts = updated_at or datetime.now(timezone.utc).isoformat()
        if raw_state is None:
            normalized = ""
        else:
            normalized = str(raw_state).strip().upper()
            if normalized.startswith("MARKETSTATE."):
                normalized = normalized.split(".", 1)[1]

        if not normalized or normalized == "UNAVAILABLE":
            return {
                "raw_state": "UNAVAILABLE",
                "label": "Unavailable",
                "category": "unavailable",
                "is_open": False,
                "source": "unavailable",
                "updated_at": ts,
            }

        mapped = cls._US_MARKET_STATE_MAP.get(normalized)
        if mapped is None:
            return {
                "raw_state": normalized,
                "label": "Unavailable",
                "category": "unavailable",
                "is_open": False,
                "source": "unavailable",
                "updated_at": ts,
            }

        label, category, is_open = mapped
        return {
            "raw_state": normalized,
            "label": label,
            "category": category,
            "is_open": is_open,
            "source": source,
            "updated_at": ts,
        }

    def get_us_market_status(self, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetch and cache the current US market session state from Moomoo OpenD."""
        now = time.monotonic()
        if (
            not force_refresh
            and self._market_status_cache is not None
            and self._market_status_cache_ts > 0
            and (now - self._market_status_cache_ts) < self._market_status_cache_ttl
        ):
            return dict(self._market_status_cache)

        try:
            ctx = self.get_quote_context()
            if ctx is None:
                return self.map_us_market_state("UNAVAILABLE", source="unavailable")

            ret, data = ctx.get_global_state()
            if ret != RET_OK or not isinstance(data, dict):
                logger.warning("get_global_state failed (ret=%s): %s", ret, data)
                return self.map_us_market_state("UNAVAILABLE", source="unavailable")

            qot_val = data.get("qot_logined")
            if qot_val in ("0", 0, False) or str(qot_val).strip().lower() == "false":
                logger.warning("Moomoo quote server not logged in (qot_logined=%r)", qot_val)
                return self.map_us_market_state("UNAVAILABLE", source="unavailable")

            result = self.map_us_market_state(data.get("market_us"), source="moomoo_opend")
            if result.get("category") != "unavailable":
                self._market_status_cache = dict(result)
                self._market_status_cache_ts = time.monotonic()
            return result
        except Exception as exc:
            logger.warning("Failed to fetch US market status from Moomoo OpenD: %s", exc)
            return self.map_us_market_state("UNAVAILABLE", source="unavailable")

    @staticmethod
    def _unavailable_trading_day(date_str: str) -> Dict[str, Any]:
        """Build an unavailable trading-day payload when OpenD cannot be queried."""
        return {
            "date": date_str,
            "is_trading_day": None,
            "trade_date_type": "UNAVAILABLE",
            "is_early_close": False,
            "regular_open": None,
            "regular_close": None,
            "day_eod_cutoff": None,
            "source": "unavailable",
        }

    def get_us_trading_day_info(
        self,
        target_date: Optional[date] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """Fetch and cache US trading day type and session bounds from Moomoo OpenD."""
        ny_tz = ZoneInfo("America/New_York")
        resolved_date = target_date if target_date is not None else datetime.now(ny_tz).date()
        if isinstance(resolved_date, datetime):
            resolved_date = resolved_date.astimezone(ny_tz).date() if resolved_date.tzinfo else resolved_date.date()
        date_str = resolved_date.isoformat()

        now = time.monotonic()
        if not force_refresh:
            with self._query_lock:
                cached = self._trading_days_cache.get(date_str)
                if cached is not None:
                    cached_ts, cached_val = cached
                    ttl = (
                        self._trading_days_neg_cache_ttl
                        if cached_val.get("trade_date_type") == "CLOSED"
                        else self._trading_days_cache_ttl
                    )
                    if (now - cached_ts) < ttl:
                        return dict(cached_val)

        try:
            ctx = self.get_quote_context()
            if ctx is None or not hasattr(ctx, "request_trading_days"):
                logger.warning("request_trading_days unavailable (ctx=%s)", ctx is not None)
                return self._unavailable_trading_day(date_str)

            market_arg = getattr(TradeDateMarket, "US", "US")
            ret, data = ctx.request_trading_days(
                market=market_arg,
                start=date_str,
                end=date_str,
            )
            if ret != RET_OK or not isinstance(data, list):
                logger.warning("request_trading_days failed for %s (ret=%s): %s", date_str, ret, data)
                return self._unavailable_trading_day(date_str)

            matched = None
            for entry in data:
                if isinstance(entry, dict) and str(entry.get("time") or "").strip()[:10] == date_str:
                    matched = entry
                    break

            if matched is None:
                result = {
                    "date": date_str,
                    "is_trading_day": False,
                    "trade_date_type": "CLOSED",
                    "is_early_close": False,
                    "regular_open": None,
                    "regular_close": None,
                    "day_eod_cutoff": None,
                    "source": "moomoo_opend",
                }
            else:
                raw_type = str(matched.get("trade_date_type") or "").strip().upper()
                if raw_type == "MORNING":
                    result = {
                        "date": date_str,
                        "is_trading_day": True,
                        "trade_date_type": "MORNING",
                        "is_early_close": True,
                        "regular_open": "09:30:00",
                        "regular_close": "13:00:00",
                        "day_eod_cutoff": "12:50:00",
                        "source": "moomoo_opend",
                    }
                elif raw_type == "AFTERNOON":
                    result = {
                        "date": date_str,
                        "is_trading_day": True,
                        "trade_date_type": "AFTERNOON",
                        "is_early_close": False,
                        "regular_open": "13:00:00",
                        "regular_close": "16:00:00",
                        "day_eod_cutoff": "15:50:00",
                        "source": "moomoo_opend",
                    }
                elif raw_type == "WHOLE":
                    result = {
                        "date": date_str,
                        "is_trading_day": True,
                        "trade_date_type": "WHOLE",
                        "is_early_close": False,
                        "regular_open": "09:30:00",
                        "regular_close": "16:00:00",
                        "day_eod_cutoff": "15:50:00",
                        "source": "moomoo_opend",
                    }
                else:
                    logger.warning("Unknown trade_date_type %r from OpenD for %s", raw_type, date_str)
                    return self._unavailable_trading_day(date_str)

            with self._query_lock:
                if (
                    date_str not in self._trading_days_cache
                    and len(self._trading_days_cache) >= self._trading_days_cache_max_entries
                ):
                    oldest_key = min(self._trading_days_cache, key=lambda k: self._trading_days_cache[k][0])
                    self._trading_days_cache.pop(oldest_key, None)
                self._trading_days_cache[date_str] = (time.monotonic(), dict(result))
            return result
        except Exception as exc:
            logger.warning("Failed to fetch US trading day info for %s from Moomoo OpenD: %s", date_str, exc)
            return self._unavailable_trading_day(date_str)

    def get_security_tradability(self, symbol: str) -> Dict[str, Any]:
        """
        Queries OpenD quote context (snapshot / basicinfo) to determine if a security
        is tradable, delisted, or suspended. Falls back to stock_name '(Delisted)' check.
        """
        norm_sym = symbol.strip().upper()
        if "." not in norm_sym:
            norm_sym = f"US.{norm_sym}"

        ctx = self.get_quote_context()
        if ctx is not None and hasattr(ctx, "get_market_snapshot"):
            try:
                ret, data = ctx.get_market_snapshot([norm_sym])
                if ret == RET_OK and data is not None and hasattr(data, "empty") and not data.empty:
                    row = data.iloc[0]
                    tradability = _evaluate_security_tradability(
                        sec_status=row.get("sec_status"),
                        stock_status=row.get("stock_status"),
                        suspension=row.get("suspension"),
                        delisting=row.get("delisting"),
                        stock_name=row.get("stock_name") or row.get("name"),
                    )
                    return {"symbol": norm_sym, **tradability}
            except Exception as e:
                logger.warning("get_security_tradability snapshot failed for %s: %s", norm_sym, e)

        if ctx is not None and hasattr(ctx, "get_stock_basicinfo") and Market is not None:
            try:
                ret, data = ctx.get_stock_basicinfo(Market.US, SecurityType.STOCK, [norm_sym]) if "SecurityType" in globals() else (None, None)
                if ret == RET_OK and data is not None and hasattr(data, "empty") and not data.empty:
                    row = data.iloc[0]
                    tradability = _evaluate_security_tradability(
                        sec_status=row.get("sec_status"),
                        stock_status=row.get("stock_status"),
                        suspension=row.get("suspension"),
                        delisting=row.get("delisting"),
                        stock_name=row.get("stock_name") or row.get("name"),
                    )
                    return {"symbol": norm_sym, **tradability}
            except Exception as e:
                logger.warning("get_security_tradability basicinfo failed for %s: %s", norm_sym, e)

        return {
            "symbol": norm_sym,
            "is_delisted": False,
            "is_suspended": False,
            "is_tradable": True,
            "sec_status": "UNKNOWN",
        }

    def get_stock_quote(self, symbol: str) -> Dict[str, Any]:
        """
        Fetches latest stock quote price via OpenQuoteContext snapshot,
        falling back to latest daily K-line close when snapshot is unavailable.
        """
        norm_sym = symbol.strip().upper()
        if "." not in norm_sym:
            norm_sym = f"US.{norm_sym}"

        ctx = self.get_quote_context()
        if ctx is not None and hasattr(ctx, "get_market_snapshot"):
            try:
                ret, data = ctx.get_market_snapshot([norm_sym])
                if ret == RET_OK and data is not None and not data.empty:
                    row = data.iloc[0]
                    tradability = _evaluate_security_tradability(
                        sec_status=row.get("sec_status"),
                        stock_status=row.get("stock_status"),
                        suspension=row.get("suspension"),
                        delisting=row.get("delisting"),
                        stock_name=row.get("stock_name") or row.get("name"),
                    )
                    price = float(row.get("last_price") or row.get("cur_price") or row.get("nominal_price") or 0.0)
                    if price > 0:
                        return {"symbol": norm_sym, "cur_price": price, "price": price, **tradability}
                    if not tradability["is_tradable"]:
                        return {"symbol": norm_sym, "cur_price": 0.0, "price": 0.0, **tradability}
            except Exception as e:
                logger.warning("get_market_snapshot failed for %s: %s", norm_sym, e)

        try:
            kl = self.get_cur_kline_with_sub(symbol=norm_sym, interval="day", num=1)
            candles = kl.get("candles") or []
            if candles:
                price = float(candles[-1].get("close") or 0.0)
                if price > 0:
                    return {"symbol": norm_sym, "cur_price": price, "price": price}
        except Exception as e:
            logger.warning("get_cur_kline_with_sub quote fallback failed for %s: %s", norm_sym, e)

        return {}

    def get_earnings_calendar(
        self,
        market: str = "US",
        begin_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Fetches corporate earnings calendar from Moomoo OpenAPI (Qot_GetEarningsCalendar).
        Returns dict with status, items: list of {symbol, name, earnings_date, pub_type, etc.}
        """
        if not self._connected:
            self.connect()

        conn_status = self.get_connection_status()
        if conn_status not in ("CONNECTED", "IDLE"):
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "market": market,
                "items": [],
                "error": f"OpenD gateway is not authenticated (status: {conn_status})"
            }

        ctx = self.get_quote_context()
        if ctx is None:
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "market": market,
                "items": [],
                "error": "OpenQuoteContext tidak tersedia"
            }

        try:
            import datetime
            today_date = datetime.date.today()
            if not begin_date:
                begin_date = today_date.strftime("%Y-%m-%d")
            if not end_date:
                # Moomoo requires date range <= 7 days
                end_date = (today_date + datetime.timedelta(days=6)).strftime("%Y-%m-%d")

            mkt_val = Market.US if (Market is not None and hasattr(Market, market.upper())) else market
            ret, data = ctx.get_earnings_calendar(
                market=mkt_val,
                begin_date=begin_date,
                end_date=end_date
            )
            if ret != RET_OK:
                return {
                    "status": "ERROR",
                    "connected": True,
                    "opend_status": conn_status,
                    "market": market,
                    "items": [],
                    "error": f"get_earnings_calendar returned {ret}: {data}"
                }

            items = []
            if data is not None and hasattr(data, "iterrows"):
                for _, row in data.iterrows():
                    sec = str(row.get("security", "") or "")
                    norm_sym = SubscriptionManager.normalize_symbol(sec) if sec else ""
                    items.append({
                        "security": sec,
                        "symbol": norm_sym or sec,
                        "name": str(row.get("name", "") or ""),
                        "earnings_date": str(row.get("earnings_date", "") or ""),
                        "earnings_timestamp": row.get("earnings_timestamp"),
                        "pub_type": str(row.get("pub_type", "") or ""),
                        "period_text": str(row.get("period_text", "") or ""),
                        "eps_actual": row.get("eps_actual"),
                        "eps_predict": row.get("eps_predict"),
                        "revenue_actual": row.get("revenue_actual"),
                        "revenue_predict": row.get("revenue_predict"),
                        "price": row.get("price")
                    })

            return {
                "status": "OK",
                "connected": True,
                "opend_status": "CONNECTED",
                "market": market,
                "items": items,
                "count": len(items)
            }
        except Exception as e:
            logger.error("get_earnings_calendar exception: %s", e)
            return {
                "status": "ERROR",
                "connected": True,
                "opend_status": conn_status,
                "market": market,
                "items": [],
                "error": str(e)
            }

    def get_news_for_symbol(
        self,
        symbol: str,
        max_count: int = 10
    ) -> Dict[str, Any]:
        """
        Fetches latest news headlines for a ticker from Moomoo OpenAPI (Qot_GetSearchNews).
        Returns dict with status, items: list of {title, news_sub_type, source, publish_time, url, ...}
        """
        norm_sym = SubscriptionManager.normalize_symbol(symbol)
        clean_ticker = norm_sym.split(".")[-1] if "." in norm_sym else norm_sym

        if not self._connected:
            self.connect()

        conn_status = self.get_connection_status()
        if conn_status not in ("CONNECTED", "IDLE"):
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "items": [],
                "error": f"OpenD gateway is not authenticated (status: {conn_status})"
            }

        ctx = self.get_quote_context()
        if ctx is None:
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "items": [],
                "error": "OpenQuoteContext tidak tersedia"
            }

        try:
            ret, data = ctx.get_search_news(keyword=clean_ticker, max_count=max_count)
            if ret != RET_OK:
                return {
                    "status": "ERROR",
                    "connected": True,
                    "opend_status": conn_status,
                    "symbol": norm_sym,
                    "items": [],
                    "error": f"get_search_news returned {ret}: {data}"
                }

            items = []
            if data is not None and hasattr(data, "iterrows"):
                for _, row in data.iterrows():
                    items.append({
                        "title": str(row.get("title", "") or ""),
                        "news_sub_type": str(row.get("news_sub_type", "") or ""),
                        "source": str(row.get("source", "") or ""),
                        "publish_time": str(row.get("publish_time", "") or ""),
                        "view_count": int(row.get("view_count", 0) or 0) if row.get("view_count") is not None else 0,
                        "url": str(row.get("url", "") or "")
                    })

            return {
                "status": "OK",
                "connected": True,
                "opend_status": "CONNECTED",
                "symbol": norm_sym,
                "items": items,
                "count": len(items)
            }
        except Exception as e:
            logger.error("get_news_for_symbol exception: %s", e)
            return {
                "status": "ERROR",
                "connected": True,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "items": [],
                "error": str(e)
            }

    def get_history_kline(
        self,
        symbol: str,
        interval: str = "day",
        num: int = 60,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Retrieves real candlestick history from Moomoo OpenAPI (request_history_kline).
        Consumes 30-day K-line quota as expected by Moomoo OpenAPI.
        Returns dict with status, candles: list of {time, open, high, low, close, volume}.
        """
        norm_sym = SubscriptionManager.normalize_symbol(symbol) if hasattr(SubscriptionManager, "normalize_symbol") else symbol
        if not norm_sym:
            return {
                "status": "ERROR",
                "connected": False,
                "symbol": symbol,
                "candles": [],
                "is_complete": False,
                "truncated": False,
                "error": "Symbol must be a non-empty string"
            }

        if not self._connected:
            self.connect()

        conn_status = self.get_connection_status()
        if conn_status not in ("CONNECTED", "IDLE"):
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "candles": [],
                "is_complete": False,
                "truncated": False,
                "error": f"OpenD gateway is not authenticated (status: {conn_status})"
            }

        ctx = self.get_quote_context()
        if ctx is None:
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "candles": [],
                "is_complete": False,
                "truncated": False,
                "error": "OpenQuoteContext tidak tersedia"
            }

        try:
            from moomoo import KLType, RET_OK
            kl_type_map = {
                "day": KLType.K_DAY,
                "15m": KLType.K_15M,
                "5m": KLType.K_5M,
                "1m": KLType.K_1M
            }
            ktype = kl_type_map.get(str(interval).lower(), KLType.K_DAY)

            import datetime
            today_date = datetime.date.today()
            if not end_date:
                end_date = today_date.strftime("%Y-%m-%d")
            if not start_date:
                interval_clean = str(interval).lower()
                if interval_clean == "15m":
                    lookback_days = max(7, (num // 18) + 5)
                elif interval_clean in ("1m", "5m"):
                    lookback_days = max(10, (num // 10) + 5)
                else:
                    lookback_days = max(90, num * 2)
                start_date = (today_date - datetime.timedelta(days=lookback_days)).strftime("%Y-%m-%d")

            all_candles = []
            page_req_key = None
            max_pages = 50
            truncated = False
            for page_idx in range(max_pages):
                req_kwargs = {
                    "code": norm_sym,
                    "start": start_date,
                    "end": end_date,
                    "ktype": ktype,
                    "max_count": num,
                }
                if page_req_key is not None:
                    req_kwargs["page_req_key"] = page_req_key

                res = ctx.request_history_kline(**req_kwargs)
                ret_code = res[0]
                data = res[1]
                next_page_key = res[2] if len(res) > 2 else None

                if ret_code != RET_OK:
                    logger.warning("request_history_kline failed for %s: ret=%s, data=%s", norm_sym, ret_code, data)
                    if not all_candles:
                        return {
                            "status": "ERROR",
                            "connected": True,
                            "opend_status": conn_status,
                            "symbol": norm_sym,
                            "candles": [],
                            "is_complete": False,
                            "truncated": False,
                            "error": str(data)
                        }
                    truncated = True
                    break

                if hasattr(data, "iterrows"):
                    for _, row in data.iterrows():
                        all_candles.append({
                            "time": str(row.get("time_key", "")),
                            "open": float(row.get("open", 0.0)),
                            "high": float(row.get("high", 0.0)),
                            "low": float(row.get("low", 0.0)),
                            "close": float(row.get("close", 0.0)),
                            "volume": float(row.get("volume", 0.0))
                        })
                elif isinstance(data, list):
                    for item in data:
                        all_candles.append(item)

                if not next_page_key:
                    break
                if page_idx == max_pages - 1:
                    truncated = True
                page_req_key = next_page_key

            if num > 0 and len(all_candles) > num:
                truncated = True
                candles = all_candles[-num:]
            else:
                candles = all_candles

            return {
                "status": "OK",
                "connected": True,
                "opend_status": "CONNECTED",
                "symbol": norm_sym,
                "interval": interval,
                "candles": candles,
                "count": len(candles),
                "is_complete": not truncated,
                "truncated": truncated,
                "error": None
            }
        except Exception as e:
            logger.error("Exception in get_history_kline for %s: %s", norm_sym, e)
            return {
                "status": "ERROR",
                "connected": True,
                "opend_status": conn_status,
                "symbol": norm_sym,
                "candles": [],
                "is_complete": False,
                "truncated": False,
                "error": str(e)
            }

    def set_opend_manager(self, manager: Any) -> None:
        self._opend_manager = manager

    @staticmethod
    def _is_auth_pending_error(err_msg: str) -> bool:
        """Return True when an OpenD SDK error indicates broker login is pending."""
        msg = str(err_msg or "").lower()
        return any(
            token in msg
            for token in (
                "not logged in",
                "not login",
                "wait_login",
                "wait login",
                "need login",
                "unauthenticated",
                "login pending",
            )
        )

    def _wait_for_context_ready(self, ctx: Any, timeout_sec: float = 2.0, poll_interval_sec: float = 0.1) -> bool:
        """Wait briefly for OpenSecTradeContext._status to settle to READY."""
        if ctx is None or not hasattr(ctx, "_status") or ContextStatus is None:
            return False
        deadline = time.monotonic() + max(0.0, timeout_sec)
        closed_status = getattr(ContextStatus, "CLOSED", None)
        while True:
            status = getattr(ctx, "_status", None)
            if status == ContextStatus.READY:
                return True
            if closed_status is not None and status == closed_status:
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll_interval_sec)

    def _get_opend_manager(self) -> Any:
        if self._opend_manager is None:
            try:
                from .opend_manager import OpenDManager
                self._opend_manager = OpenDManager()
            except Exception:
                pass
        return self._opend_manager

    def connect(self, force: bool = False) -> bool:
        """
        Attempts honest socket probe and OpenAPI session verification to OpenD daemon.
        Uses self.lock and a 15s TTL cache when already connected to avoid tripping
        OpenD's accinfo_query rate limit (max 10 calls per 30s).
        Fail-closed: Returns False on any auth or communication issue.
        """
        with self.lock:
            now = time.time()
            last_ts = getattr(self, "_last_connect_ts", 0.0)
            ttl = getattr(self, "_connect_ttl", 15.0)
            if not force and self._connected and (now - last_ts) < ttl:
                return True
            self._last_connect_attempt_ts = now
            return self._connect_unlocked()

    def _connect_unlocked(self) -> bool:
        """Internal connect implementation; caller must hold self.lock."""
        try:
            with socket.create_connection((self.host, self.port), timeout=1.0):
                pass
        except (socket.timeout, ConnectionRefusedError, OSError) as e:
            self._clear_account_state("DISCONNECTED")
            logger.info("OpenD daemon not reachable at %s:%d (%s). OpenD status: DISCONNECTED.", self.host, self.port, e)
            return False

        # Socket is reachable. Now verify OpenAPI trade session if SDK is available
        if OpenSecTradeContext is not None and TrdEnv is not None and TrdMarket is not None:
            ctx = None
            try:
                # Configure protocol encryption if enabled and SysConfig is available
                if self.is_encrypt and SysConfig is not None:
                    try:
                        from .config import BridgeConfig
                        rsa_path = str(BridgeConfig.ensure_rsa_key())
                        SysConfig.enable_proto_encrypt(True)
                        SysConfig.set_init_rsa_file(rsa_path)
                    except Exception as rsa_err:
                        logger.warning("Could not initialize RSA private key for protocol encryption: %s", rsa_err)

                env_val = TrdEnv.SIMULATE if self.trd_env == "SIMULATE" else TrdEnv.REAL
                try:
                    ctx = OpenSecTradeContext(
                        filter_trdmarket=TrdMarket.US,
                        host=self.host,
                        port=self.port,
                        is_encrypt=self.is_encrypt
                    )
                except Exception as conn_err:
                    logger.info("OpenSecTradeContext initialization error: %s", conn_err)
                    ctx = None
                    self._clear_account_state("CONNECT_ERROR", str(conn_err))
                    return False

                is_ready = self._wait_for_context_ready(ctx)

                # Probe get_acc_list() even if _status did not report READY yet, unless ctx is explicitly closed
                ctx_closed = (
                    ctx is not None
                    and ContextStatus is not None
                    and hasattr(ctx, "_status")
                    and getattr(ContextStatus, "CLOSED", None) is not None
                    and ctx._status == ContextStatus.CLOSED
                )
                if ctx is not None and not ctx_closed:
                    ret_code, df_acc = ctx.get_acc_list()
                    if ret_code == RET_OK and df_acc is not None and not df_acc.empty:
                        # Extract and cache available accounts
                        self._available_accounts = []
                        for _, row in df_acc.iterrows():
                            self._available_accounts.append({
                                "account_id": str(row.get("acc_id", "")).strip(),
                                "trd_env": str(row.get("trd_env", "")).strip(),
                                "sim_acc_type": str(row.get("sim_acc_type", "")).strip(),
                                "card_num": str(row.get("card_num", "")).strip()
                            })

                        # Match target trading environment
                        target_row = None
                        if self._account_id:
                            acc_match = df_acc[df_acc["acc_id"].astype(str) == str(self._account_id)] if not df_acc.empty else None
                            if acc_match is not None and not acc_match.empty:
                                target_row = acc_match.iloc[0]

                        if target_row is None:
                            matched = df_acc[df_acc["trd_env"] == self.trd_env] if "trd_env" in df_acc.columns else df_acc
                            target_row = matched.iloc[0] if not matched.empty else df_acc.iloc[0]

                        acc_id_val = target_row.get("acc_id", None)
                        if acc_id_val is not None and str(acc_id_val).strip():
                            real_acc_id = str(acc_id_val).strip()
                            account_env = str(target_row.get("trd_env", self.trd_env)).strip()
                            env_val = TrdEnv.REAL if account_env == "REAL" else TrdEnv.SIMULATE

                            # Query account financial details with bounded retry/backoff for transient errors
                            acc_num = int(real_acc_id) if real_acc_id.isdigit() else 0
                            ret_info, df_info, _ = self._retry_opend_call(
                                lambda: ctx.accinfo_query(
                                    trd_env=env_val,
                                    acc_id=acc_num,
                                    currency="USD",
                                    refresh_cache=True
                                ),
                                "accinfo_query"
                            )
                            balances = self._extract_account_balances(df_info) if ret_info == RET_OK else None
                            if balances is not None:
                                self._cash_balance, self._total_equity, self._buying_power = balances
                                self._account_id = real_acc_id
                                self.trd_env = account_env
                                self._connected = True
                                self._last_connect_ts = time.time()
                                self._last_status = "CONNECTED"
                                self._last_error = None
                                logger.info(
                                    "MoomooClient connected to OpenD at %s:%d (Env: %s, Acc: %s, Equity: $%.2f)",
                                    self.host, self.port, self.trd_env, self._account_id, self._total_equity
                                )
                                return True
                            else:
                                err_msg = str(df_info) if ret_info != RET_OK else "Failed to retrieve account financial details"
                                is_rate_limit = ("high frequency" in err_msg.lower() or "10 times" in err_msg.lower())
                                if is_rate_limit and self._connected and self._account_id:
                                    self._last_connect_ts = time.time()
                                    logger.warning("OpenD accinfo_query rate-limited; keeping cached connected state: %s", err_msg)
                                    return True
                                self._clear_account_state("CONNECT_ERROR", err_msg)
                                logger.error("OpenD accinfo_query failed (ret=%s): %s", ret_info, self._last_error)
                                return False
                    else:
                        err_msg = str(df_acc) if ret_code != RET_OK else "No trading accounts returned from get_acc_list"
                        if self._is_auth_pending_error(err_msg):
                            self._clear_account_state("WAIT_LOGIN", err_msg)
                            logger.warning("OpenD reachable at %s:%d but broker authentication is pending (status: WAIT_LOGIN): %s", self.host, self.port, err_msg)
                        else:
                            self._clear_account_state("CONNECT_ERROR", err_msg)
                            logger.error("OpenD get_acc_list failed (ret=%s): %s", ret_code, self._last_error)
                        return False

                # Trade context was closed or unavailable after InitConnect
                ctx_state = getattr(ctx, "_status", None) if ctx is not None else None
                err_msg = f"OpenD trade context not ready (status={ctx_state}, is_ready={is_ready})"
                self._clear_account_state("CONNECT_ERROR", err_msg)
                logger.error("OpenD reachable at %s:%d but trade context failed InitConnect: %s", self.host, self.port, err_msg)
                return False
            except Exception as e:
                logger.warning("OpenD trade context connection error at %s:%d: %s", self.host, self.port, e)
                self._clear_account_state("CONNECT_ERROR", str(e))
                return False
            finally:
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
        else:
            # SDK is not available
            self._clear_account_state("DISCONNECTED")
            return False

    def is_connected(self) -> bool:
        if not self._connected:
            self.connect()
        return self._connected

    def get_connection_status(self, probe: bool = True) -> str:
        if self._connected:
            return "CONNECTED"

        manager = self._get_opend_manager()
        if manager is not None and hasattr(manager, "is_idle_mode") and manager.is_idle_mode():
            return "IDLE"

        # Always verify TCP socket reachability so stale WAIT_LOGIN/CONNECT_ERROR never masks a down daemon
        try:
            with socket.create_connection((self.host, self.port), timeout=0.5):
                socket_reachable = True
        except Exception:
            socket_reachable = False

        if not socket_reachable:
            self._clear_account_state("DISCONNECTED")
            return "DISCONNECTED"

        if probe:
            within_error_cooldown = (
                self._last_status == "CONNECT_ERROR"
                and (time.time() - getattr(self, "_last_connect_attempt_ts", 0.0)) < 5.0
            )
            if not within_error_cooldown and self.connect():
                return "CONNECTED"

        if self._last_status == "CONNECT_ERROR":
            return "CONNECT_ERROR"

        if manager is not None and hasattr(manager, "is_waiting_otp") and manager.is_waiting_otp():
            return "WAIT_OTP"

        return "WAIT_LOGIN"

    def get_accounts(self) -> List[Dict[str, Any]]:
        """Returns list of available trading accounts retrieved via OpenAPI SDK."""
        return self._available_accounts

    def switch_account(self, new_account_id: str) -> Tuple[bool, str]:
        """
        Dynamically switches active acc_id (e.g. Paper Trading 1 vs 2) via SDK without restarting container.
        Deterministic BVA validation:
        - Must not be empty or whitespace.
        - Updates active account and re-queries account balance/equity.
        """
        if not new_account_id or not new_account_id.strip():
            return False, "Account ID cannot be empty"

        clean_id = new_account_id.strip()

        matched = [a for a in self._available_accounts if a.get("account_id") == clean_id]
        target_env = matched[0].get("trd_env", self.trd_env) if matched else self.trd_env
        if str(target_env).upper() != "SIMULATE":
            return False, "Security restriction: Switching to REAL trading account is strictly prohibited."

        # Fail-closed: Cannot switch account if OpenD is not connected or authenticated
        if not self._connected:
            return False, f"OpenD is not connected or authenticated ({self.get_connection_status()})"

        if OpenSecTradeContext is None or TrdEnv is None or TrdMarket is None:
            return False, "Moomoo OpenAPI SDK is not available or initialized"

        env_val = TrdEnv.SIMULATE if TrdEnv else "SIMULATE"

        # Active connection via OpenAPI SDK
        ctx = None
        try:
            if self.is_encrypt and SysConfig is not None:
                try:
                    from .config import BridgeConfig
                    rsa_path = str(BridgeConfig.ensure_rsa_key())
                    SysConfig.enable_proto_encrypt(True)
                    SysConfig.set_init_rsa_file(rsa_path)
                except Exception:
                    pass

            ctx = OpenSecTradeContext(
                filter_trdmarket=TrdMarket.US,
                host=self.host,
                port=self.port,
                is_encrypt=self.is_encrypt
            )
            acc_num = int(clean_id) if clean_id.isdigit() else 0
            ret_info, df_info, _ = self._retry_opend_call(
                lambda: ctx.accinfo_query(
                    trd_env=env_val,
                    acc_id=acc_num,
                    currency="USD",
                    refresh_cache=True
                ),
                "accinfo_query"
            )
            balances = self._extract_account_balances(df_info) if ret_info == RET_OK else None
            if balances is not None:
                self._cash_balance, self._total_equity, self._buying_power = balances
                self._account_id = clean_id
                self.trd_env = target_env
                logger.info("MoomooClient dynamically switched to account %s (Env: %s, Equity: $%.2f)", clean_id, self.trd_env, self._total_equity)
                return True, f"Successfully switched to account {clean_id} ({self.trd_env})"

            error_detail = str(df_info) if ret_info != RET_OK else "Empty or invalid account financial info"
            return False, f"Failed querying account financial info for {clean_id}: {error_detail}"
        except Exception as e:
            logger.error("Error switching to account %s: %s", clean_id, e)
            return False, f"Error switching account: {str(e)}"
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass

        return False, f"Failed switching to account {clean_id}"

    def get_account_info(self, probe: bool = True) -> Dict[str, Any]:
        """Returns structured account data for Bridge status and Dashboard display."""
        info = {
            "status": self.get_connection_status(probe=probe),
            "env": self.trd_env,
            "account_id": self._account_id if self._connected and self._account_id else "N/A",
            "cash_balance": round(self._cash_balance, 2) if self._connected and self._cash_balance is not None else None,
            "total_equity": round(self._total_equity, 2) if self._connected and self._total_equity is not None else None,
            "buying_power": round(self._buying_power, 2) if self._connected and self._buying_power is not None else None,
            "available_accounts": self.get_accounts()
        }
        if self._last_error and not self._connected:
            info["error_message"] = self._last_error
        return info

    def get_account_equity(self) -> Optional[float]:
        """Queries verified account equity from OpenD. Returns None if disconnected or unverified."""
        if not self._connected or self._total_equity is None:
            return None
        return self._total_equity

    def _parse_positions_df(self, df_pos: Any) -> List[Dict[str, Any]]:
        """Convert OpenD position_list_query DataFrame into normalized position dicts."""
        positions: List[Dict[str, Any]] = []
        if df_pos is not None and not df_pos.empty:
            for _, row in df_pos.iterrows():
                stock_name = str(row.get("stock_name", ""))
                tradability = _evaluate_security_tradability(
                    sec_status=row.get("sec_status"),
                    stock_status=row.get("stock_status"),
                    suspension=row.get("suspension"),
                    delisting=row.get("delisting"),
                    stock_name=stock_name,
                )
                raw_can_sell = row.get("can_sell_qty", 0)
                if raw_can_sell is None or (isinstance(raw_can_sell, float) and math.isnan(raw_can_sell)):
                    can_sell_qty = 0
                else:
                    can_sell_qty = int(raw_can_sell)
                positions.append({
                    "position_id": str(row.get("position_id", "")),
                    "code": str(row.get("code", "")),
                    "stock_name": stock_name,
                    "qty": int(row.get("qty", 0)),
                    "can_sell_qty": can_sell_qty,
                    "cost_price": float(row.get("cost_price", 0.0)),
                    "nominal_price": float(row.get("nominal_price", 0.0)),
                    "pl_val": float(row.get("pl_val", 0.0) or 0.0),
                    "pl_ratio": float(row.get("pl_ratio", 0.0) or 0.0),
                    "today_pl_val": float(row.get("today_pl_val", 0.0) or 0.0),
                    **tradability,
                })
        return positions

    def _enrich_positions_tradability(self, positions: List[Dict[str, Any]]) -> None:
        """Best-effort enrichment of position tradability from market snapshot."""
        if not positions:
            return
        ctx = self.get_quote_context()
        if ctx is None or not hasattr(ctx, "get_market_snapshot"):
            return
        codes = [str(p.get("code", "")).strip() for p in positions if p.get("code")]
        if not codes:
            return
        try:
            ret, snap_df = ctx.get_market_snapshot(codes)
            if ret != RET_OK or snap_df is None or not hasattr(snap_df, "iterrows") or snap_df.empty:
                return
            snap_by_code = {}
            for _, srow in snap_df.iterrows():
                scode = str(srow.get("code", "")).strip().upper()
                if scode:
                    snap_by_code[scode] = _evaluate_security_tradability(
                        sec_status=srow.get("sec_status"),
                        stock_status=srow.get("stock_status"),
                        suspension=srow.get("suspension"),
                        delisting=srow.get("delisting"),
                        stock_name=srow.get("stock_name") or srow.get("name"),
                    )
            for pos in positions:
                pcode = str(pos.get("code", "")).strip().upper()
                snap_info = snap_by_code.get(pcode)
                if snap_info:
                    pos["is_delisted"] = bool(pos.get("is_delisted")) or snap_info["is_delisted"]
                    pos["is_suspended"] = bool(pos.get("is_suspended")) or snap_info["is_suspended"]
                    pos["is_tradable"] = bool(pos.get("is_tradable", True)) and snap_info["is_tradable"]
                    if snap_info["sec_status"] != "NORMAL" or pos.get("sec_status") == "NORMAL":
                        pos["sec_status"] = snap_info["sec_status"]
        except Exception as e:
            logger.debug("Snapshot tradability enrichment skipped: %s", e)

    def _mark_positions_stale(self, reason: str) -> List[Dict[str, Any]]:
        """Record stale fallback metadata and return cached positions."""
        logger.warning("OpenD position_list_query falling back to last known positions: %s", reason)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._positions_cond:
            self._positions_stale = True
            self._positions_stale_reason = reason
            self._positions_cached_at = now_iso
            return list(getattr(self, "_last_positions", []))

    def _record_positions_success(self, df_pos: Any) -> List[Dict[str, Any]]:
        """Update live position cache and clear stale flags after a successful query."""
        positions = self._parse_positions_df(df_pos)
        self._enrich_positions_tradability(positions)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._positions_cond:
            epoch_valid = getattr(self, "_positions_cache_epoch", 0) == getattr(self, "_positions_inflight_epoch", 0)
            if epoch_valid:
                self._last_positions = positions
                self._consecutive_position_failures = 0
                self._positions_stale = False
                self._positions_stale_reason = None
                self._positions_last_good_at = now_iso
                self._positions_cached_at = now_iso
                self._positions_cache_ts = time.monotonic()
            else:
                self._positions_cache_ts = 0.0
                self._positions_stale = True
                self._positions_stale_reason = "Invalidated while query in flight"
            self._last_positions_ts = self._positions_cache_ts
        return list(positions)

    def _execute_positions_query(self) -> List[Dict[str, Any]]:
        """Execute position_list_query with auto-recovery, context reset, and retry/backoff."""
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading position queries prohibited.")

        if not self._connected:
            recovered = self._attempt_auto_recovery("OpenD disconnected")
            if not recovered or not self._connected:
                reason = self._last_error or f"OpenD disconnected ({self._last_status})"
                return self._mark_positions_stale(reason)

        ctx = self.get_trade_context()
        if ctx is None:
            recovered = self._attempt_auto_recovery("OpenSecTradeContext unavailable")
            ctx = self.get_trade_context() if recovered else None
            if ctx is None:
                return self._mark_positions_stale(self._last_error or "OpenSecTradeContext unavailable")

        acc_num = int(self._account_id) if self._account_id and str(self._account_id).isdigit() else 0
        env_val = TrdEnv.SIMULATE if TrdEnv else "SIMULATE"

        def _do_query():
            active_ctx = self.get_trade_context()
            if active_ctx is None:
                raise RuntimeError("OpenSecTradeContext unavailable")
            return active_ctx.position_list_query(
                trd_env=env_val,
                acc_id=acc_num,
                refresh_cache=True
            )

        ret_code, df_pos, err_msg = self._retry_opend_call(_do_query, "position_list_query")
        if ret_code == RET_OK:
            return self._record_positions_success(df_pos)

        # Transient retries exhausted: reset broken context and attempt auto-recovery
        self._consecutive_position_failures += 1
        reason = err_msg or f"OpenD position_list_query failed (ret_code={ret_code})"
        logger.warning(
            "OpenD position_list_query failed after retries (consecutive=%d): %s",
            self._consecutive_position_failures, reason
        )
        self._reset_trade_context()

        if self._attempt_auto_recovery(reason):
            ret_rec, df_rec, err_rec = self._retry_opend_call(_do_query, "position_list_query_post_recovery", max_attempts=2)
            if ret_rec == RET_OK:
                return self._record_positions_success(df_rec)
            reason = err_rec or reason

        return self._mark_positions_stale(reason)

    def invalidate_positions_cache(self) -> None:
        """Clears the positions TTL cache timestamp and bumps epoch so in-flight queries cannot re-cache stale data."""
        with self._positions_cond:
            self._positions_cache_ts = 0.0
            self._positions_cache_epoch = getattr(self, "_positions_cache_epoch", 0) + 1

    def query_positions(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Queries active stock positions with single-flight coalescing, short TTL, auto-recovery, and stale marking."""
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading position queries prohibited.")

        deadline = time.monotonic() + 15.0
        with self._positions_cond:
            ttl = max(0.0, float(getattr(self, "_positions_cache_ttl", 2.0)))
            if (
                not force_refresh
                and not self._positions_stale
                and self._positions_cache_ts > 0
                and (time.monotonic() - self._positions_cache_ts) < ttl
            ):
                return list(self._last_positions)

            while self._positions_inflight:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return list(self._last_positions)
                entry_seq = self._positions_flight_seq
                flight_epoch = getattr(self, "_positions_inflight_epoch", getattr(self, "_positions_cache_epoch", 0))
                woke = self._positions_cond.wait_for(
                    lambda: (not self._positions_inflight) or (self._positions_flight_seq != entry_seq),
                    timeout=remaining,
                )
                if not woke:
                    logger.warning("Timed out waiting for in-flight positions query; returning last snapshot.")
                    self._positions_stale = True
                    self._positions_stale_reason = "Timeout waiting for in-flight positions query"
                    return list(self._last_positions)
                epoch_changed = getattr(self, "_positions_cache_epoch", 0) != flight_epoch
                cache_fresh = (
                    not force_refresh
                    and not self._positions_stale
                    and self._positions_cache_ts > 0
                    and (time.monotonic() - self._positions_cache_ts) < ttl
                )
                if cache_fresh or (not epoch_changed and not (force_refresh and self._positions_cache_ts == 0.0)):
                    return list(self._last_positions)

            self._positions_inflight = True
            start_epoch = getattr(self, "_positions_cache_epoch", 0)
            self._positions_inflight_epoch = start_epoch

        try:
            return self._execute_positions_query()
        finally:
            with self._positions_cond:
                if getattr(self, "_positions_cache_epoch", 0) != start_epoch:
                    self._positions_cache_ts = 0.0
                self._positions_flight_seq += 1
                self._positions_inflight = False
                self._positions_cond.notify_all()

    def get_simulate_account_ids(self) -> List[int]:
        """Returns all unique SIMULATE account IDs discovered from get_acc_list() (never REAL)."""
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading account enumeration prohibited.")
        acc_ids: List[int] = []
        seen = set()
        for acc in getattr(self, "_available_accounts", []) or []:
            env = str(acc.get("trd_env", "")).strip().upper()
            if env != "SIMULATE":
                continue
            acc_str = str(acc.get("account_id", "")).strip()
            if acc_str.isdigit():
                acc_num = int(acc_str)
                if acc_num not in seen:
                    seen.add(acc_num)
                    acc_ids.append(acc_num)
        if not acc_ids:
            fallback = int(self._account_id) if self._account_id and str(self._account_id).isdigit() else 0
            acc_ids.append(fallback)
        return acc_ids

    @staticmethod
    def _safe_int(val: Any, default: int = 0) -> int:
        try:
            if val is None or (isinstance(val, float) and math.isnan(val)):
                return default
            return int(float(val))
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _safe_float(val: Any, default: float = 0.0) -> float:
        try:
            if val is None:
                return default
            f = float(val)
            return default if math.isnan(f) else f
        except (ValueError, TypeError):
            return default

    def _parse_order_dataframe(self, df_orders: Any, acc_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Normalizes OpenD order DataFrame rows into uniform order dicts."""
        orders: List[Dict[str, Any]] = []
        if df_orders is None or getattr(df_orders, "empty", True):
            return orders
        for _, row in df_orders.iterrows():
            order_id = str(row.get("order_id", "") or "").strip()
            if not order_id:
                continue
            row_acc = str(acc_id or row.get("acc_id", "") or self._account_id or "").strip()
            orders.append({
                "order_id": order_id,
                "acc_id": row_acc,
                "code": str(row.get("code", "") or "").strip(),
                "stock_name": str(row.get("stock_name", "") or "").strip(),
                "trd_side": str(row.get("trd_side", "") or "").strip(),
                "order_type": str(row.get("order_type", "") or "").strip(),
                "order_status": str(row.get("order_status", "") or "").strip(),
                "qty": self._safe_int(row.get("qty", 0)),
                "price": self._safe_float(row.get("price", 0.0)),
                "dealt_qty": self._safe_int(row.get("dealt_qty", 0)),
                "dealt_avg_price": self._safe_float(row.get("dealt_avg_price", 0.0)),
                "create_time": str(row.get("create_time", "") or "").strip(),
                "updated_time": str(row.get("updated_time", "") or "").strip(),
            })
        return orders

    def _enrich_orders_from_deals(
        self,
        ctx: Any,
        orders: List[Dict[str, Any]],
        acc_num: int,
        start_str: str,
        end_str: str,
    ) -> None:
        """Backfills dealt_qty and dealt_avg_price from history_deal_list_query when order rows lack fill metrics."""
        needs_fill = [
            o for o in orders
            if "FILLED" in str(o.get("order_status", "")).upper()
            and (int(o.get("dealt_qty", 0)) <= 0 or float(o.get("dealt_avg_price", 0.0)) <= 0.0)
        ]
        if not needs_fill or not hasattr(ctx, "history_deal_list_query"):
            return
        try:
            ret_deal, df_deals = ctx.history_deal_list_query(
                start=start_str,
                end=end_str,
                trd_env=TrdEnv.SIMULATE if TrdEnv else "SIMULATE",
                acc_id=acc_num,
            )
            if ret_deal != RET_OK or df_deals is None or getattr(df_deals, "empty", True):
                return
            deals_by_order: Dict[str, Tuple[int, float]] = {}
            for _, d_row in df_deals.iterrows():
                oid = str(d_row.get("order_id", "") or "").strip()
                if not oid:
                    continue
                d_qty = self._safe_int(d_row.get("qty", 0))
                d_price = self._safe_float(d_row.get("price", 0.0))
                if d_qty > 0 and d_price > 0:
                    prev_qty, prev_val = deals_by_order.get(oid, (0, 0.0))
                    deals_by_order[oid] = (prev_qty + d_qty, prev_val + (d_qty * d_price))
            for o in needs_fill:
                agg = deals_by_order.get(o["order_id"])
                if agg and agg[0] > 0:
                    o["dealt_qty"] = agg[0]
                    o["dealt_avg_price"] = round(agg[1] / agg[0], 6)
        except Exception as deal_err:
            logger.warning("Error enriching orders via history_deal_list_query (acc=%s): %s", acc_num, deal_err)

    def query_orders(self, raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """Queries pending and active orders across all SIMULATE sub-accounts from Moomoo OpenD Paper Trading."""
        if not self._connected:
            if raise_on_error:
                raise RuntimeError("OpenD disconnected: cannot query live orders")
            return []
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading query prohibited.")
        ctx = self.get_trade_context()
        if ctx is None:
            if raise_on_error:
                raise RuntimeError("OpenD trade context unavailable: cannot query live orders")
            return []
        try:
            orders_by_id: Dict[tuple, Dict[str, Any]] = {}
            for acc_num in self.get_simulate_account_ids():
                ret_code, df_orders = ctx.order_list_query(
                    trd_env=TrdEnv.SIMULATE if TrdEnv else "SIMULATE",
                    acc_id=acc_num,
                    refresh_cache=True
                )
                if ret_code != RET_OK:
                    err_msg = f"OpenD order_list_query failed (acc={acc_num}, ret={ret_code}): {df_orders}"
                    if raise_on_error:
                        raise RuntimeError(err_msg)
                    logger.warning("%s", err_msg)
                    continue
                if df_orders is not None and not df_orders.empty:
                    for parsed in self._parse_order_dataframe(df_orders, acc_id=str(acc_num)):
                        orders_by_id[(str(acc_num), parsed["order_id"])] = parsed
            return list(orders_by_id.values())
        except SimulateOnlySecurityError:
            raise
        except Exception as e:
            if raise_on_error:
                raise RuntimeError(f"Error querying orders from OpenD: {e}") from e
            logger.error("Error querying orders from OpenD: %s", e)
            return []

    def query_history_orders(self, days_back: int = 7) -> List[Dict[str, Any]]:
        """Queries historical orders across all SIMULATE sub-accounts within a bounded lookback window."""
        if not self._connected:
            return []
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading query prohibited.")
        ctx = self.get_trade_context()
        if ctx is None or not hasattr(ctx, "history_order_list_query"):
            return []
        try:
            bounded_days = max(1, min(int(days_back), 90))
            now_ny = datetime.now(ZoneInfo("America/New_York"))
            start_str = (now_ny - timedelta(days=bounded_days)).strftime("%Y-%m-%d 00:00:00")
            end_str = now_ny.strftime("%Y-%m-%d %H:%M:%S")
            orders_by_id: Dict[str, Dict[str, Any]] = {}
            for acc_num in self.get_simulate_account_ids():
                ret_code, df_hist = ctx.history_order_list_query(
                    start=start_str,
                    end=end_str,
                    trd_env=TrdEnv.SIMULATE if TrdEnv else "SIMULATE",
                    acc_id=acc_num,
                )
                if ret_code == RET_OK and df_hist is not None and not df_hist.empty:
                    parsed_orders = self._parse_order_dataframe(df_hist, acc_id=str(acc_num))
                    self._enrich_orders_from_deals(ctx, parsed_orders, acc_num, start_str, end_str)
                    for parsed in parsed_orders:
                        orders_by_id[parsed["order_id"]] = parsed
            return list(orders_by_id.values())
        except Exception as e:
            logger.error("Error querying historical orders from OpenD: %s", e)
            return []

    def submit_order(self, order_dict: Dict[str, Any]) -> Dict[str, Any]:
        """
        Submits vetted order to Moomoo OpenD Paper Trading (TrdEnv.SIMULATE).
        Deterministic fail-closed behavior:
        - BVA validation on quantity (> 0), price (> 0), symbol, client_order_id.
        - Hard Rule: Only TrdEnv.SIMULATE is allowed.
        - Fails closed if OpenD is not connected or returns RET_ERROR.
        """
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading execution prohibited.")

        client_order_id = str(order_dict.get("client_order_id", "")).strip()
        if not client_order_id:
            return {
                "order_id": None,
                "status": "REJECTED",
                "opend_status": self.get_connection_status(),
                "env": self.trd_env,
                "error": "BVA Validation Error: client_order_id cannot be empty."
            }

        raw_symbol = str(order_dict.get("symbol", "")).strip().upper()
        if not raw_symbol:
            return {
                "order_id": None,
                "status": "REJECTED",
                "opend_status": self.get_connection_status(),
                "env": self.trd_env,
                "error": "BVA Validation Error: symbol cannot be empty."
            }
        norm_sym = raw_symbol if "." in raw_symbol else f"US.{raw_symbol}"

        try:
            quantity = int(order_dict.get("quantity", 0))
            if quantity <= 0:
                return {
                    "order_id": None,
                    "status": "REJECTED",
                    "opend_status": self.get_connection_status(),
                    "env": self.trd_env,
                    "error": f"BVA Validation Error: quantity must be positive integer (got {quantity})."
                }
        except (ValueError, TypeError):
            return {
                "order_id": None,
                "status": "REJECTED",
                "opend_status": self.get_connection_status(),
                "env": self.trd_env,
                "error": "BVA Validation Error: invalid quantity format."
            }

        try:
            raw_price_val = order_dict.get("entry_price")
            if raw_price_val is None:
                raw_price_val = order_dict.get("price", 0.0)
            if isinstance(raw_price_val, bool):
                raise ValueError("bool price is invalid")
            raw_p = float(raw_price_val)
            if not math.isfinite(raw_p) or raw_p <= 0:
                return {
                    "order_id": None,
                    "status": "REJECTED",
                    "opend_status": self.get_connection_status(),
                    "env": self.trd_env,
                    "error": f"BVA Validation Error: price must be finite and positive (got {raw_p})."
                }
            price = round(raw_p, 2) if raw_p >= 1.0 else round(raw_p, 4)
            if price <= 0:
                return {
                    "order_id": None,
                    "status": "REJECTED",
                    "opend_status": self.get_connection_status(),
                    "env": self.trd_env,
                    "error": f"BVA Validation Error: price must be positive (got {price})."
                }
        except (ValueError, TypeError):
            return {
                "order_id": None,
                "status": "REJECTED",
                "opend_status": self.get_connection_status(),
                "env": self.trd_env,
                "error": "BVA Validation Error: invalid price format."
            }

        if not self._connected:
            return {
                "order_id": None,
                "status": "REJECTED",
                "opend_status": self.get_connection_status(),
                "env": self.trd_env,
                "error": f"OpenD gateway is not connected or authenticated ({self.get_connection_status()}). Cannot submit order."
            }

        ctx = self.get_trade_context()
        if ctx is None:
            return {
                "order_id": None,
                "status": "REJECTED",
                "opend_status": self.get_connection_status(),
                "env": self.trd_env,
                "error": "OpenSecTradeContext is not available."
            }

        side_raw = str(order_dict.get("order_side", "BUY")).strip().upper()
        trd_side = TrdSide.SELL if side_raw == "SELL" else (TrdSide.BUY if TrdSide else "BUY")
        order_type_raw = str(order_dict.get("order_type") or "NORMAL").strip().upper()
        if order_type_raw == "MARKET":
            order_type = OrderType.MARKET if OrderType else "MARKET"
        else:
            order_type = OrderType.NORMAL if OrderType else "NORMAL"
        tif_raw = str(order_dict.get("time_in_force") or "DAY").strip().upper()
        tif_norm = "GTC" if tif_raw == "GTC" else "DAY"
        if TimeInForce is not None:
            time_in_force_val = TimeInForce.GTC if tif_norm == "GTC" else TimeInForce.DAY
        else:
            time_in_force_val = tif_norm
        acc_num = int(self._account_id) if self._account_id and str(self._account_id).isdigit() else 0

        try:
            ret_code, df_res = ctx.place_order(
                price=price,
                qty=quantity,
                code=norm_sym,
                trd_side=trd_side,
                order_type=order_type,
                trd_env=TrdEnv.SIMULATE if TrdEnv else "SIMULATE",
                acc_id=acc_num,
                time_in_force=time_in_force_val,
            )
            if ret_code == RET_OK and df_res is not None and not df_res.empty:
                broker_order_id = str(df_res["order_id"].iloc[0])
                self.invalidate_positions_cache()
                logger.info(
                    "Order placed successfully at Moomoo OpenD Paper Trading: ID %s (Symbol: %s, Qty: %d, Price: $%.2f, TIF: %s)",
                    broker_order_id, norm_sym, quantity, price, tif_norm
                )
                return {
                    "order_id": broker_order_id,
                    "client_order_id": client_order_id,
                    "status": "SUBMITTED",
                    "opend_status": "CONNECTED",
                    "env": self.trd_env,
                    "symbol": norm_sym,
                    "quantity": quantity,
                    "price": price,
                    "time_in_force": tif_norm,
                    "error": None
                }
            else:
                err_msg = str(df_res) if ret_code != RET_OK else "Empty response from place_order"
                logger.error("OpenD place_order failed (ret=%s): %s", ret_code, err_msg)
                return {
                    "order_id": None,
                    "client_order_id": client_order_id,
                    "status": "REJECTED",
                    "opend_status": "CONNECTED",
                    "env": self.trd_env,
                    "error": f"OpenD place_order returned error ({ret_code}): {err_msg}"
                }
        except Exception as e:
            logger.error("Exception during OpenD place_order: %s", e)
            return {
                "order_id": None,
                "client_order_id": client_order_id,
                "status": "REJECTED",
                "opend_status": "CONNECTED",
                "env": self.trd_env,
                "error": f"Exception submitting order to OpenD: {str(e)}"
            }

    def cancel_order(self, order_id: str) -> Dict[str, Any]:
        """
        Cancels an active order on Moomoo OpenD Paper Trading broker.
        """
        if self.trd_env != "SIMULATE":
            raise SimulateOnlySecurityError("FATAL: Live trading cancellation prohibited.")

        clean_id = str(order_id or "").strip()
        if not clean_id:
            return {
                "success": False,
                "order_id": None,
                "error": "BVA Validation Error: order_id cannot be empty."
            }

        if not self._connected:
            return {
                "success": False,
                "order_id": clean_id,
                "error": f"OpenD is not connected ({self.get_connection_status()})."
            }

        ctx = self.get_trade_context()
        if ctx is None:
            return {
                "success": False,
                "order_id": clean_id,
                "error": "OpenSecTradeContext is not available."
            }

        acc_num = int(self._account_id) if self._account_id and str(self._account_id).isdigit() else 0
        modify_op = ModifyOrderOp.CANCEL if ModifyOrderOp else "CANCEL"

        try:
            ret_code, df_res = ctx.modify_order(
                modify_order_op=modify_op,
                order_id=clean_id,
                qty=0,
                price=0.0,
                trd_env=TrdEnv.SIMULATE if TrdEnv else "SIMULATE",
                acc_id=acc_num
            )
            if ret_code == RET_OK:
                self.invalidate_positions_cache()
                logger.info("Order %s cancelled successfully at Moomoo OpenD", clean_id)
                return {
                    "success": True,
                    "order_id": clean_id,
                    "status": "CANCELLED",
                    "message": f"Order {clean_id} successfully cancelled at broker OpenD."
                }
            else:
                err_msg = str(df_res)
                logger.error("OpenD modify_order (CANCEL) failed for %s (ret=%s): %s", clean_id, ret_code, err_msg)
                return {
                    "success": False,
                    "order_id": clean_id,
                    "error": f"OpenD modify_order failed ({ret_code}): {err_msg}"
                }
        except Exception as e:
            logger.error("Exception during OpenD cancel_order for %s: %s", clean_id, e)
            return {
                "success": False,
                "order_id": clean_id,
                "error": f"Exception cancelling order at OpenD: {str(e)}"
            }

    def cancel_all_orders(self) -> int:
        if not self._connected:
            return 0
        orders = self.query_orders()
        cancelled_count = 0
        for ord_item in orders:
            o_id = ord_item.get("order_id")
            if o_id:
                res = self.cancel_order(o_id)
                if res.get("success"):
                    cancelled_count += 1
        return cancelled_count

    def liquidate_all_positions(self) -> int:
        if not self._connected:
            return 0
        return 0

    def get_kline_quota(self) -> Dict[str, Any]:
        """
        Retrieves real Moomoo OpenAPI K-line quota using OpenQuoteContext.get_history_kl_quota(get_detail=True).
        Strict fail-closed semantics:
        - If OpenD is disconnected or unauthenticated, returns status UNAVAILABLE and null quotas.
        - Never returns a fake 100 remaining.
        - If call succeeds, returns status HEALTHY, connected True, used_quota, remain_quota, detail_list.
        """
        try:
            with socket.create_connection((self.host, self.port), timeout=1.0):
                pass
        except Exception as e:
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": "DISCONNECTED",
                "used_quota": None,
                "remain_quota": None,
                "total_quota": None,
                "detail_list": [],
                "error": f"OpenD daemon not reachable: {e}"
            }

        conn_status = self.get_connection_status()
        if conn_status not in ("CONNECTED", "IDLE"):
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "used_quota": None,
                "remain_quota": None,
                "total_quota": None,
                "detail_list": [],
                "error": f"OpenD gateway is not authenticated (status: {conn_status})"
            }

        ctx = None
        try:
            from moomoo import OpenQuoteContext, SysConfig, RET_OK
            if self.is_encrypt and SysConfig is not None:
                try:
                    from .config import BridgeConfig
                    rsa_path = str(BridgeConfig.ensure_rsa_key())
                    SysConfig.enable_proto_encrypt(True)
                    SysConfig.set_init_rsa_file(rsa_path)
                except Exception as rsa_err:
                    logger.warning("RSA key initialization warning: %s", rsa_err)

            ctx = OpenQuoteContext(
                host=self.host,
                port=self.port,
                is_encrypt=self.is_encrypt
            )
            ret_code, quota_data = ctx.get_history_kl_quota(get_detail=True)
            if ret_code == RET_OK and quota_data is not None:
                used = int(quota_data[0]) if len(quota_data) > 0 else 0
                remain = int(quota_data[1]) if len(quota_data) > 1 else 0
                details = quota_data[2] if len(quota_data) > 2 else []
                formatted_details = []
                for item in details:
                    if isinstance(item, dict):
                        d = dict(item)
                        if "code" in d and "symbol" not in d:
                            d["symbol"] = d["code"]
                        formatted_details.append(d)
                    elif hasattr(item, '__dict__'):
                        d = dict(item.__dict__)
                        if "code" in d and "symbol" not in d:
                            d["symbol"] = d["code"]
                        formatted_details.append(d)
                    else:
                        formatted_details.append({"code": str(item), "symbol": str(item), "name": "N/A", "request_time": None})

                return {
                    "status": "HEALTHY",
                    "connected": True,
                    "opend_status": "CONNECTED",
                    "used_quota": used,
                    "remain_quota": remain,
                    "total_quota": used + remain,
                    "detail_list": formatted_details,
                    "error": None
                }
            else:
                return {
                    "status": "UNAVAILABLE",
                    "connected": False,
                    "opend_status": conn_status,
                    "used_quota": None,
                    "remain_quota": None,
                    "total_quota": None,
                    "detail_list": [],
                    "error": f"OpenQuoteContext get_history_kl_quota returned {ret_code}: {quota_data}"
                }
        except Exception as e:
            logger.error("Failed to fetch Moomoo K-line quota: %s", e)
            return {
                "status": "UNAVAILABLE",
                "connected": False,
                "opend_status": conn_status,
                "used_quota": None,
                "remain_quota": None,
                "total_quota": None,
                "detail_list": [],
                "error": str(e)
            }
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass

    def close(self) -> None:
        self._clear_account_state("DISCONNECTED")
        self._available_accounts = []
        if self._quote_ctx is not None:
            try:
                self._quote_ctx.close()
            except Exception:
                pass
            self._quote_ctx = None
        if self._trade_ctx is not None:
            try:
                self._trade_ctx.close()
            except Exception:
                pass
            self._trade_ctx = None
        if hasattr(self, "subscription_manager"):
            with self.subscription_manager.lock:
                self.subscription_manager.subscriptions.clear()


_shared_client: Optional[MoomooClient] = None


def get_moomoo_client() -> MoomooClient:
    """Returns singleton MoomooClient shared across Bridge endpoints."""
    global _shared_client
    if _shared_client is None:
        from .config import BridgeConfig
        _shared_client = MoomooClient(
            host=BridgeConfig.OPEND_HOST,
            port=BridgeConfig.OPEND_PORT,
            trd_env=BridgeConfig.MOOMOO_TRD_ENV
        )
    return _shared_client

