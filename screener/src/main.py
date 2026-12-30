import concurrent.futures
import json
import logging
import math
import os
import signal
import socket
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional
from zoneinfo import ZoneInfo

from .config import ScreenerConfig
from .quota_tracker import QuotaTracker
from .cloud_screener import CloudScreener

try:
    # Protobuf 4+/5+/7+ UPB compatibility patch for moomoo-api
    try:
        import google._upb._message as upb
        if hasattr(upb, "FieldDescriptor") and not hasattr(upb.FieldDescriptor, "label"):
            upb.FieldDescriptor.label = property(
                lambda self: upb.FieldDescriptor.LABEL_REPEATED if getattr(self, "is_repeated", False) else upb.FieldDescriptor.LABEL_OPTIONAL
            )
    except (ImportError, AttributeError):
        pass

    from moomoo import (
        OpenQuoteContext,
        StockScreenRequest,
        SimpleProperty,
        BasicProperty,
        CumulativeProperty,
        SimpleField,
        ScrMarket,
        ScrSortDir,
        Market,
        SecurityType,
        SysConfig,
        RET_OK
    )
    from moomoo.common.open_context_base import OpenContextBase, ContextStatus, ReqInfo, PacketErr
    # Patch OpenContextBase._init_connect_sync to avoid infinite while loop on auth failure
    _orig_quote_init_connect_sync = OpenContextBase._init_connect_sync
    def _safe_quote_init_connect_sync(self):
        self._auto_reconnect = False
        return _orig_quote_init_connect_sync(self)
    OpenContextBase._init_connect_sync = _safe_quote_init_connect_sync

    def _fast_quote_req_wait(self):
        if self.is_sync:
            ret = self.event.wait(timeout=2.0)
            if not ret:
                self.err = PacketErr.Timeout
                self.msg = 'Abnormal event timeout'
    ReqInfo.wait = _fast_quote_req_wait
except ImportError:
    OpenQuoteContext = None
    StockScreenRequest = None
    SimpleProperty = None
    BasicProperty = None
    CumulativeProperty = None
    SimpleField = None
    ScrMarket = None
    ScrSortDir = None
    Market = None
    SecurityType = None
    SysConfig = None
    RET_OK = 0
    ContextStatus = None

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [ScreenerDaemon] %(message)s"
)
logger = logging.getLogger(__name__)

running = True


def signal_handler(signum, frame):
    global running
    logger.info("Received termination signal %s. Shutting down daemon gracefully...", signum)
    running = False


def _observed_date(d: date) -> date:
    """Shift Saturday->Friday and Sunday->Monday for NYSE observed fixed holidays."""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th (1-indexed) occurrence of weekday (0=Mon..6=Sun) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """Return the last occurrence of weekday (0=Mon..6=Sun) in month."""
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = next_month - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


def _good_friday(year: int) -> date:
    """Compute Good Friday (Easter Sunday - 2 days) via Gregorian Easter algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1) - timedelta(days=2)


def is_nyse_holiday(d: date) -> bool:
    """Return True if date d is an observed NYSE market holiday."""
    y = d.year
    holidays = {
        _observed_date(date(y, 1, 1)),       # New Year's Day
        _nth_weekday(y, 1, 0, 3),            # MLK Jr. Day
        _nth_weekday(y, 2, 0, 3),            # Presidents' Day
        _good_friday(y),                     # Good Friday
        _last_weekday(y, 5, 0),              # Memorial Day
        _observed_date(date(y, 7, 4)),       # Independence Day
        _nth_weekday(y, 9, 0, 1),            # Labor Day
        _nth_weekday(y, 11, 3, 4),           # Thanksgiving Day
        _observed_date(date(y, 12, 25)),     # Christmas Day
    }
    if y >= 2021:
        holidays.add(_observed_date(date(y, 6, 19)))  # Juneteenth
    # Dec 31 can be observed New Year's Day for y+1 when Jan 1 falls on Saturday
    if _observed_date(date(y + 1, 1, 1)) == d:
        holidays.add(d)
    return d in holidays


def is_premarket_window(dt: Optional[datetime] = None) -> bool:
    """Return True during NYSE pre-market hours (04:00-09:29:59 ET) on trading days."""
    try:
        ny_tz = ZoneInfo("America/New_York")
    except Exception:
        ny_tz = timezone.utc
    now_ny = dt.astimezone(ny_tz) if dt else datetime.now(ny_tz)
    if now_ny.weekday() in (5, 6) or is_nyse_holiday(now_ny.date()):
        return False
    pre_open = now_ny.replace(hour=4, minute=0, second=0, microsecond=0)
    market_open = now_ny.replace(hour=9, minute=30, second=0, microsecond=0)
    return pre_open <= now_ny < market_open


def determine_market_status(dt: Optional[datetime] = None) -> Tuple[str, bool]:
    """
    Determines market status based on America/New_York regular trading hours.
    Returns (market_status, is_live):
      - 'OPEN', True: Monday-Friday 09:30:00 to 15:59:59 NY
      - 'PRE_POST', False: Monday-Friday outside 09:30-16:00
      - 'CLOSED', False: Saturday, Sunday, or NYSE Holiday
    """
    try:
        ny_tz = ZoneInfo("America/New_York")
    except Exception:
        # Fallback to timezone.utc if tzdata missing
        ny_tz = timezone.utc

    now_ny = dt.astimezone(ny_tz) if dt else datetime.now(ny_tz)

    # Weekends (5 = Saturday, 6 = Sunday) or NYSE Holidays
    if now_ny.weekday() in (5, 6) or is_nyse_holiday(now_ny.date()):
        return "CLOSED", False

    market_open = now_ny.replace(hour=9, minute=30, second=0, microsecond=0)
    market_close = now_ny.replace(hour=16, minute=0, second=0, microsecond=0)

    if market_open <= now_ny < market_close:
        return "OPEN", True

    return "PRE_POST", False


def compute_next_scan_sleep_seconds(
    now_ny: datetime,
    interval_seconds: int,
    trading_mode: str = "DAY",
) -> int:
    """
    Cap screener sleep duration during pre-entry DAY hours [09:30, 09:45) NY so
    the daemon wakes right at 09:45:00 NY instead of overshooting the entry window.
    """
    safe_interval = max(1, int(interval_seconds))
    mode = str(trading_mode or "DAY").strip().upper()
    if mode != "DAY":
        return safe_interval

    ny_tz = ZoneInfo("America/New_York")
    dt_ny = now_ny.replace(tzinfo=ny_tz) if now_ny.tzinfo is None else now_ny.astimezone(ny_tz)
    if dt_ny.weekday() >= 5 or is_nyse_holiday(dt_ny.date()):
        return safe_interval

    market_open = dt_ny.replace(hour=9, minute=30, second=0, microsecond=0)
    entry_open = dt_ny.replace(hour=9, minute=45, second=0, microsecond=0)
    if not (market_open <= dt_ny < entry_open):
        return safe_interval

    remaining = (entry_open - dt_ny).total_seconds()
    return min(safe_interval, max(1, math.ceil(remaining)))


_OPEND_US_MARKET_STATE_MAP: Dict[str, Tuple[str, bool]] = {
    "MORNING": ("OPEN", True),
    "AFTERNOON": ("OPEN", True),
    "PRE_MARKET_BEGIN": ("PRE_POST", False),
    "PRE_MARKET_END": ("PRE_POST", False),
    "AFTER_HOURS_BEGIN": ("PRE_POST", False),
    "AFTER_HOURS_END": ("PRE_POST", False),
    "OVERNIGHT": ("PRE_POST", False),
    "NIGHT": ("PRE_POST", False),
    "NIGHT_OPEN": ("PRE_POST", False),
    "WAITING_OPEN": ("PRE_POST", False),
    "AUCTION": ("PRE_POST", False),
    "CLOSED": ("CLOSED", False),
    "REST": ("CLOSED", False),
    "NONE": ("CLOSED", False),
    "NIGHT_END": ("CLOSED", False),
}


def map_opend_market_state(raw_state: Any) -> Optional[Tuple[str, bool]]:
    """Map Moomoo OpenD MarketState to screener (market_status, is_live) or None for fallback."""
    if raw_state is None:
        return None
    normalized = str(raw_state).strip().upper()
    if normalized.startswith("MARKETSTATE."):
        normalized = normalized.split(".", 1)[1]
    if not normalized or normalized == "UNAVAILABLE":
        return None
    return _OPEND_US_MARKET_STATE_MAP.get(normalized)


class FetchMarketUniverseResult(tuple):
    """
    5-tuple result for backward compatibility with unpack syntax:
    stocks, spy_change_pct, source, warning, skipped_count = fetch_market_universe(...)
    Also provides attributes, including otc_filtered_count, kline_quota, and market_status.
    """
    def __new__(
        cls,
        stocks,
        spy_change_pct,
        source,
        warning,
        skipped_count,
        otc_filtered_count=0,
        kline_quota=None,
        market_status=None,
    ):
        instance = super().__new__(cls, (stocks, spy_change_pct, source, warning, skipped_count))
        instance.stocks = stocks
        instance.spy_change_pct = spy_change_pct
        instance.source = source
        instance.warning = warning
        instance.skipped_count = skipped_count
        instance.otc_filtered_count = otc_filtered_count
        instance.kline_quota = kline_quota
        instance.market_status = market_status
        return instance


_EXCHANGE_CACHE: Dict[str, str] = {}
_EXCHANGE_CACHE_TIME: float = 0.0


def clear_exchange_cache() -> None:
    """Clears the in-memory US exchange mapping cache and disk fallback."""
    global _EXCHANGE_CACHE, _EXCHANGE_CACHE_TIME
    _EXCHANGE_CACHE = {}
    _EXCHANGE_CACHE_TIME = 0.0
    try:
        cache_path = getattr(ScreenerConfig, "EXCHANGE_CACHE_PATH", None)
        if cache_path and cache_path.exists():
            cache_path.unlink()
    except Exception:
        pass


def get_us_exchange_mapping(quote_ctx: Any, force_refresh: bool = False) -> Dict[str, str]:
    """
    Fetches and caches the exchange mapping for US stocks via quote_ctx.get_stock_basicinfo(Market.US, SecurityType.STOCK).
    Returns a dict mapping symbol (e.g. 'US.AAPL' and 'AAPL') to its exchange_type (e.g. 'US_NASDAQ', 'US_NYSE', 'US_AMEX', 'US_PINK').
    Uses in-memory cache with TTL (default ScreenerConfig.EXCHANGE_CACHE_TTL_SECONDS).
    Fail-closed: if API fails and cache is empty, returns empty dict.
    """
    global _EXCHANGE_CACHE, _EXCHANGE_CACHE_TIME
    now = time.time()
    if not force_refresh and _EXCHANGE_CACHE and (now - _EXCHANGE_CACHE_TIME < ScreenerConfig.EXCHANGE_CACHE_TTL_SECONDS):
        return _EXCHANGE_CACHE

    if quote_ctx is None or Market is None or SecurityType is None or RET_OK is None:
        return _EXCHANGE_CACHE

    for attempt in range(2):
        try:
            ret, data = quote_ctx.get_stock_basicinfo(Market.US, SecurityType.STOCK)
            if ret == RET_OK and data is not None:
                mapping: Dict[str, str] = {}
                if hasattr(data, "iterrows"):
                    for _, row in data.iterrows():
                        code = row.get("code")
                        exch = row.get("exchange_type")
                        if code and exch:
                            code_str = str(code).strip()
                            exch_str = str(exch).strip()
                            mapping[code_str] = exch_str
                            if not code_str.startswith("US."):
                                mapping[f"US.{code_str}"] = exch_str
                            else:
                                mapping[code_str.replace("US.", "")] = exch_str
                _EXCHANGE_CACHE = mapping
                _EXCHANGE_CACHE_TIME = now
                try:
                    cache_path = getattr(ScreenerConfig, "EXCHANGE_CACHE_PATH", None)
                    if cache_path and mapping:
                        cache_path.parent.mkdir(parents=True, exist_ok=True)
                        tmp_cache = cache_path.with_suffix(".tmp")
                        tmp_cache.write_text(json.dumps(mapping), encoding="utf-8")
                        tmp_cache.replace(cache_path)
                except Exception as cache_err:
                    logger.debug("Could not persist exchange cache: %s", cache_err)
                logger.info("Successfully refreshed US exchange mapping (%d symbols indexed)", len(_EXCHANGE_CACHE))
                return _EXCHANGE_CACHE
            else:
                logger.warning("Failed to fetch US stock basic info (attempt %d/2): ret=%s data=%s", attempt + 1, ret, data)
        except Exception as e:
            logger.warning("Exception fetching US stock basic info (attempt %d/2): %s", attempt + 1, e)

    if not _EXCHANGE_CACHE:
        try:
            cache_path = getattr(ScreenerConfig, "EXCHANGE_CACHE_PATH", None)
            if cache_path and cache_path.exists():
                disk_map = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(disk_map, dict) and disk_map:
                    _EXCHANGE_CACHE = disk_map
                    _EXCHANGE_CACHE_TIME = now
                    logger.warning("Loaded US exchange mapping fallback from disk (%d symbols)", len(_EXCHANGE_CACHE))
        except Exception as disk_err:
            logger.warning("Failed loading disk exchange cache fallback: %s", disk_err)
    return _EXCHANGE_CACHE


def build_market_cap_buckets(
    min_market_cap: float,
    split_points: Tuple[float, ...] | List[float],
) -> List[Tuple[float, Optional[float]]]:
    """Build non-overlapping [lower, upper) market-cap buckets anchored at min_market_cap."""
    cuts = sorted({float(p) for p in split_points if float(p) > float(min_market_cap)})
    if not cuts:
        return [(float(min_market_cap), None)]
    buckets: List[Tuple[float, Optional[float]]] = []
    lower = float(min_market_cap)
    for upper in cuts:
        buckets.append((lower, upper))
        lower = upper
    buckets.append((lower, None))
    return buckets


def _build_screen_request(lower_mcap: float, upper_mcap: Optional[float] = None) -> Any:
    """Construct a coarse OpenD StockScreenRequest for a single market-cap bucket."""
    req = StockScreenRequest()
    if SimpleField is not None and ScrMarket is not None:
        req.add_simple_field(SimpleField.MARKET, [ScrMarket.US])

    if BasicProperty is not None:
        req.add_retrieve_basic(BasicProperty.CODE)
        req.add_retrieve_basic(BasicProperty.NAME)
    if SimpleProperty is not None:
        req.add_retrieve_simple(SimpleProperty.PRICE)
        req.add_retrieve_simple(SimpleProperty.MARKET_CAP)
        req.add_retrieve_simple(SimpleProperty.PRICE_CHANGE_RATE)
        req.add_retrieve_simple(SimpleProperty.VOLUME_RATIO)
        if hasattr(SimpleProperty, "PRICE_TO_52W_HIGH"):
            req.add_retrieve_simple(SimpleProperty.PRICE_TO_52W_HIGH)
        for opt_prop in ("HIGH", "LOW", "OPEN_PRICE", "LAST_CLOSE", "CHANGE_5MIN", "BEFORE_PRICE", "BEFORE_CHANGE_PCT"):
            if hasattr(SimpleProperty, opt_prop):
                req.add_retrieve_simple(getattr(SimpleProperty, opt_prop))
    if CumulativeProperty is not None:
        req.add_retrieve_cumulative(CumulativeProperty.AVG_VOLUME, days=20)
        if hasattr(CumulativeProperty, "PRICE_CHANGE_PCT"):
            req.add_retrieve_cumulative(CumulativeProperty.PRICE_CHANGE_PCT, days=1)

    mode_preset = ScreenerConfig.get_mode_preset(ScreenerConfig.TRADING_MODE)
    raw_min_52w = mode_preset.get("cloud_min_price_to_52w_high")
    req.add_simple_property(name=SimpleProperty.PRICE, lower=ScreenerConfig.CLOUD_MIN_PRICE)
    if upper_mcap is not None:
        try:
            req.add_simple_property(
                name=SimpleProperty.MARKET_CAP,
                lower=lower_mcap,
                upper=upper_mcap,
                lower_included=True,
                upper_included=False,
            )
        except TypeError:
            req.add_simple_property(name=SimpleProperty.MARKET_CAP, lower=lower_mcap)
    else:
        req.add_simple_property(name=SimpleProperty.MARKET_CAP, lower=lower_mcap)
    if CumulativeProperty is not None and hasattr(CumulativeProperty, "AVG_VOLUME"):
        req.add_cumulative_property(name=CumulativeProperty.AVG_VOLUME, days=20, lower=ScreenerConfig.CLOUD_MIN_ADV20)
    if raw_min_52w is not None and hasattr(SimpleProperty, "PRICE_TO_52W_HIGH"):
        req.add_simple_property(name=SimpleProperty.PRICE_TO_52W_HIGH, lower=float(raw_min_52w))

    if ScrSortDir is not None and CumulativeProperty is not None and hasattr(req, "set_sort"):
        req.set_sort(
            direction=ScrSortDir.DESC,
            property_type="cumulative",
            property_params={"name": int(CumulativeProperty.AVG_VOLUME), "days": 20},
        )
    return req


def fetch_market_universe(host: str, port: int) -> Tuple[List[Dict[str, Any]], float, str, Optional[str], int]:
    """
    Connects to OpenD OpenQuoteContext on port 11111.
    1. Fetches real-time SPY quote for benchmark relative strength.
    2. Executes server-side Cloud Screening V2 (Approach C coarse filter, 0 K-line quota).
       PRICE_CHANGE_RATE is 100% removed from cloud screening to prevent chasing bias.
    Returns (stocks, spy_change_pct, source, warning, skipped_count).
    Strict fail-closed: If OpenD is offline, unauthenticated, or fails, returns empty list with OPEND_UNAVAILABLE.
    Never uses silent mock fallbacks.
    """
    if OpenQuoteContext is None or StockScreenRequest is None or SimpleProperty is None:
        logger.warning("Moomoo OpenAPI SDK not imported; OpenD unavailable.")
        return FetchMarketUniverseResult([], 0.0, "OPEND_UNAVAILABLE", "Moomoo OpenAPI SDK tidak dipasang.", 0, 0)

    quote_ctx = None
    try:
        rsa_key_path = str(ScreenerConfig.RSA_KEY_PATH)
        is_encrypt = False
        if os.path.exists(rsa_key_path) and SysConfig is not None:
            try:
                SysConfig.enable_proto_encrypt(True)
                SysConfig.set_init_rsa_file(rsa_key_path)
                is_encrypt = True
                logger.info("Configured RSA protocol encryption for OpenQuoteContext from %s", rsa_key_path)
            except Exception as rsa_err:
                logger.warning("Could not set RSA key for OpenQuoteContext: %s", rsa_err)

        try:
            quote_ctx = OpenQuoteContext(host=host, port=port, is_encrypt=is_encrypt)
        except Exception as conn_err:
            logger.info("OpenQuoteContext connection failed (%s); marking OPEND_UNAVAILABLE.", conn_err)
            return FetchMarketUniverseResult([], 0.0, "OPEND_UNAVAILABLE", f"Sambungan OpenQuoteContext gagal ({conn_err}).", 0, 0)

        is_ready = False
        if quote_ctx is not None and hasattr(quote_ctx, "_status") and ContextStatus is not None:
            is_ready = (quote_ctx._status == ContextStatus.READY)

        if not is_ready:
            logger.info("OpenQuoteContext not authenticated (OpenD login pending); marking OPEND_UNAVAILABLE.")
            return FetchMarketUniverseResult([], 0.0, "OPEND_UNAVAILABLE", "OpenD gateway belum log masuk (menunggu kredensial broker).", 0, 0)

        # 1a. Query / Cache US Exchange Mapping for OTC filtering
        exchange_mapping = get_us_exchange_mapping(quote_ctx)
        if not exchange_mapping:
            logger.warning("US exchange mapping is empty; OTC filter will operate in fail-closed mode.")

        # 1a-bis. Query authoritative OpenD US market session state
        opend_market_status: Optional[Tuple[str, bool]] = None
        if hasattr(quote_ctx, "get_global_state"):
            try:
                ret_state, state_data = quote_ctx.get_global_state()
                if ret_state == RET_OK and isinstance(state_data, dict):
                    qot_val = state_data.get("qot_logined")
                    if qot_val in ("0", 0, False) or str(qot_val).strip().lower() == "false":
                        logger.warning("OpenD quote server not logged in (qot_logined=%r); market status unavailable.", qot_val)
                    else:
                        opend_market_status = map_opend_market_state(state_data.get("market_us"))
                        if opend_market_status is None:
                            logger.warning("Unrecognized OpenD market_us state %r; will fall back to local clock.", state_data.get("market_us"))
                else:
                    logger.warning("OpenD get_global_state failed (ret=%s): %s", ret_state, state_data)
            except Exception as state_err:
                logger.warning("Could not fetch OpenD global market state: %s", state_err)

        # 1b. Query authoritative OpenD 30-day K-line quota snapshot
        kline_quota: Optional[Dict[str, Any]] = None
        try:
            ret_quota, quota_data = quote_ctx.get_history_kl_quota(get_detail=True)
            if ret_quota == RET_OK and quota_data is not None:
                used_quota = int(quota_data[0]) if len(quota_data) > 0 else 0
                remain_quota = int(quota_data[1]) if len(quota_data) > 1 else 0
                detail_list = list(quota_data[2]) if len(quota_data) > 2 and quota_data[2] is not None else []
                kline_quota = {
                    "used_quota": used_quota,
                    "remain_quota": remain_quota,
                    "detail_list": detail_list,
                }
                logger.info(
                    "OpenD K-line quota snapshot: used=%d, remain=%d, details=%d",
                    used_quota, remain_quota, len(detail_list)
                )
            else:
                logger.warning("OpenD get_history_kl_quota returned ret=%s data=%s", ret_quota, quota_data)
        except Exception as quota_err:
            logger.warning("Could not fetch OpenD K-line quota: %s", quota_err)

        # 1. Query benchmark SPY snapshot for Relative Strength
        spy_change_pct = 0.0
        try:
            ret_spy, df_spy = quote_ctx.get_market_snapshot(["US.SPY"])
            if ret_spy == RET_OK and df_spy is not None and hasattr(df_spy, "empty") and not df_spy.empty:
                if "change_rate" in df_spy.columns:
                    spy_change_pct = float(df_spy["change_rate"].iloc[0])
                elif "last_price" in df_spy.columns and "prev_close_price" in df_spy.columns:
                    lp = float(df_spy["last_price"].iloc[0])
                    pc = float(df_spy["prev_close_price"].iloc[0])
                    if pc > 0:
                        spy_change_pct = round(((lp - pc) / pc) * 100.0, 2)
                logger.info("Real SPY benchmark change fetched: %+.2f%%", spy_change_pct)
        except Exception as spy_err:
            logger.warning("Could not fetch real SPY benchmark quote: %s. Using 0.0%%.", spy_err)

        # 2. Cloud Screening V2 via get_stock_screen (partitioned by market cap when > per-query cap)
        max_results = max(1, int(ScreenerConfig.MAX_CLOUD_RESULTS))
        per_query_cap = max(1, int(getattr(ScreenerConfig, "CLOUD_MAX_RESULTS_PER_QUERY", 2000)))
        configured_page_size = max(1, int(ScreenerConfig.CLOUD_PAGE_SIZE))
        page_delay = max(0.0, float(ScreenerConfig.CLOUD_PAGE_DELAY_SECONDS))

        min_mcap = float(ScreenerConfig.CLOUD_MIN_MARKET_CAP)
        if max_results > per_query_cap:
            bucket_queue: List[Tuple[float, Optional[float], int]] = [
                (lo, hi, 0)
                for lo, hi in build_market_cap_buckets(
                    min_mcap, getattr(ScreenerConfig, "CLOUD_MARKET_CAP_BUCKETS", ())
                )
            ]
        else:
            bucket_queue = [(min_mcap, None, 0)]

        stocks: List[Dict[str, Any]] = []
        skipped_count = 0
        otc_filtered_count = 0
        missing_breakdown: Dict[str, int] = {}
        seen_symbols: set = set()
        raw_count = 0
        total_pages = 0
        first_page_ok = False
        last_page_error: Optional[str] = None
        rate_limit_calls = max(0, int(getattr(ScreenerConfig, "CLOUD_RATE_LIMIT_CALLS", 10)))
        rate_limit_window = max(0.0, float(getattr(ScreenerConfig, "CLOUD_RATE_LIMIT_WINDOW_SECONDS", 31.0)))
        call_timestamps: List[float] = []
        use_premarket_quotes = (
            str(getattr(ScreenerConfig, "TRADING_MODE", "DAY")).upper() == "DAY"
            and is_premarket_window()
        )

        while bucket_queue and len(seen_symbols) < max_results:
            lower_mcap, upper_mcap, split_depth = bucket_queue.pop(0)
            req = _build_screen_request(lower_mcap, upper_mcap)
            bucket_cap = min(per_query_cap, max_results - len(seen_symbols))
            page_from = 0
            bucket_raw_count = 0
            bucket_truncated = False

            while bucket_raw_count < bucket_cap and len(seen_symbols) < max_results:
                remaining_global = max_results - len(seen_symbols)
                remaining_bucket = bucket_cap - bucket_raw_count
                page_size = min(configured_page_size, remaining_global, remaining_bucket)
                if page_size <= 0:
                    break
                req.page_from = page_from
                req.page_count = page_size

                if total_pages > 0 and page_delay > 0:
                    time.sleep(page_delay)

                if rate_limit_calls > 0 and rate_limit_window > 0:
                    now_ts = time.monotonic()
                    call_timestamps = [t for t in call_timestamps if (now_ts - t) < rate_limit_window]
                    if len(call_timestamps) >= rate_limit_calls:
                        wait_sec = rate_limit_window - (now_ts - call_timestamps[0])
                        if wait_sec > 0:
                            logger.info(
                                "OpenD cloud screening rate-limit window reached (%d calls/%ss); sleeping %.1fs.",
                                rate_limit_calls, rate_limit_window, wait_sec
                            )
                            time.sleep(wait_sec)
                            now_ts = time.monotonic()
                            call_timestamps = [t for t in call_timestamps if (now_ts - t) < rate_limit_window]
                    call_timestamps.append(now_ts)

                ret_screen, screen_data = quote_ctx.get_stock_screen(req)
                if ret_screen != RET_OK or screen_data is None:
                    if not first_page_ok:
                        last_page_error = f"OpenD Cloud Screening memulangkan ralat ({ret_screen}: {screen_data})."
                        logger.warning("Moomoo OpenD cloud screening returned ret_code=%s; marking OPEND_UNAVAILABLE.", ret_screen)
                        return FetchMarketUniverseResult([], spy_change_pct, "OPEND_UNAVAILABLE", last_page_error, 0, 0)
                    logger.warning(
                        "OpenD cloud screening page %d (page_from=%d, mcap=[%.0f, %s)) failed with ret_code=%s; keeping %d partial results.",
                        total_pages + 1, page_from, lower_mcap,
                        f"{upper_mcap:.0f}" if upper_mcap is not None else "inf",
                        ret_screen, len(seen_symbols)
                    )
                    break

                first_page_ok = True
                page_raw_count = 0
                last_page = True
                all_count: Optional[int] = None

                if hasattr(screen_data, "iterrows"):
                    page_raw_count = len(screen_data)
                    raw_count += page_raw_count
                    bucket_raw_count += page_raw_count
                    last_page = page_raw_count < page_size
                    for _, row in screen_data.iterrows():
                        code = row.get("code")
                        if not code:
                            skipped_count += 1
                            missing_breakdown["code"] = missing_breakdown.get("code", 0) + 1
                            continue
                        symbol = str(code).strip()
                        if not symbol.startswith("US."):
                            symbol = f"US.{symbol}"

                        if symbol in seen_symbols:
                            continue
                        if len(seen_symbols) >= max_results:
                            break
                        seen_symbols.add(symbol)

                        # OTC Filter: ensure symbol belongs to allowed exchanges (NYSE, NASDAQ, AMEX)
                        exchange = exchange_mapping.get(symbol) or exchange_mapping.get(code)
                        if exchange not in ScreenerConfig.ALLOWED_EXCHANGES:
                            otc_filtered_count += 1
                            logger.debug("Filtered OTC/unapproved stock %s (exchange=%s)", symbol, exchange)
                            continue

                        cur_price = row.get("cur_price") if "cur_price" in row else row.get("price")
                        market_val = row.get("market_val") if "market_val" in row else row.get("market_cap")
                        adv_val = row.get("volume") if "volume" in row else row.get("adv_20")
                        last_close_val = row.get("last_close") if "last_close" in row else row.get("prev_close_price")
                        cum_chg_val = row.get("price_change_pct")
                        before_price_val = row.get("before_price")
                        before_chg_val = row.get("before_change_pct")
                        chg_val = row.get("change_rate") if "change_rate" in row else row.get("change_pct")
                        if use_premarket_quotes and before_price_val is not None and before_chg_val is not None:
                            try:
                                if float(before_price_val) > 0:
                                    cur_price = before_price_val
                                    chg_val = float(before_chg_val) * 100.0
                            except (ValueError, TypeError):
                                pass
                        elif cum_chg_val is not None:
                            chg_val = float(cum_chg_val) * 100.0
                        elif cur_price is not None and last_close_val is not None and float(last_close_val) > 0:
                            chg_val = ((float(cur_price) - float(last_close_val)) / float(last_close_val)) * 100.0
                        rvol_val = row.get("volume_ratio") if "volume_ratio" in row else row.get("rvol_15m")
                        dist_52w = row.get("price_to_52w_high")
                        high_val = row.get("high") if "high" in row else row.get("high_price")
                        low_val = row.get("low") if "low" in row else row.get("low_price")
                        open_val = row.get("open_price") if "open_price" in row else row.get("open")
                        chg5m_val = row.get("change_5min")

                        missing = []
                        if cur_price is None: missing.append("price")
                        if market_val is None: missing.append("market_cap")
                        if adv_val is None: missing.append("adv_20")
                        if chg_val is None: missing.append("change_pct")
                        if rvol_val is None: missing.append("rvol_15m")

                        if missing:
                            skipped_count += 1
                            for m in missing:
                                missing_breakdown[m] = missing_breakdown.get(m, 0) + 1
                            continue

                        try:
                            price_f = float(cur_price)
                            market_cap_f = float(market_val)
                            adv_f = float(adv_val)
                            chg_f = float(chg_val)
                            rvol_f = float(rvol_val)
                            dist_52w_f = float(dist_52w) if dist_52w is not None else None
                            prev_close_f = float(last_close_val) if last_close_val is not None else None
                        except (ValueError, TypeError):
                            skipped_count += 1
                            missing_breakdown["parse_error"] = missing_breakdown.get("parse_error", 0) + 1
                            continue

                        stocks.append({
                            "symbol": symbol,
                            "name": str(row.get("name", symbol)),
                            "price": price_f,
                            "prev_close": prev_close_f,
                            "market_cap": market_cap_f,
                            "adv_20": adv_f,
                            "change_pct": round(chg_f, 2),
                            "rvol_15m": round(rvol_f, 2),
                            "price_to_52w_high": dist_52w_f,
                            "dist_52w": dist_52w_f,
                            "high": float(high_val) if high_val is not None else None,
                            "low": float(low_val) if low_val is not None else None,
                            "open_price": float(open_val) if open_val is not None else None,
                            "change_5min": float(chg5m_val) if chg5m_val is not None else None,
                            "exchange": exchange
                        })
                elif isinstance(screen_data, (tuple, list)) and len(screen_data) >= 3:
                    last_page = bool(screen_data[0])
                    try:
                        all_count = int(screen_data[1]) if screen_data[1] is not None else None
                    except (ValueError, TypeError):
                        all_count = None
                    data_list = screen_data[2] or []
                    page_raw_count = len(data_list)
                    raw_count += page_raw_count
                    bucket_raw_count += page_raw_count
                    for item in data_list:
                        code = item.get("code")
                        name = item.get("name")
                        cur_price = item.get("cur_price") or item.get("price")
                        market_val = item.get("market_val") or item.get("market_cap")
                        adv_val = item.get("volume") or item.get("adv_20")
                        last_close_val = item.get("last_close") or item.get("prev_close_price")
                        cum_chg_val = None
                        before_price_val = item.get("before_price")
                        before_chg_val = item.get("before_change_pct")
                        chg_val = item.get("change_rate") or item.get("change_pct")
                        rvol_val = item.get("volume_ratio") or item.get("rvol_15m")
                        dist_52w = None
                        high_val = item.get("high") or item.get("high_price")
                        low_val = item.get("low") or item.get("low_price")
                        open_val = item.get("open_price") or item.get("open")
                        chg5m_val = item.get("change_5min")

                        for res in item.get("results", []):
                            prop = res.get("property", {})
                            p_name = prop.get("name")
                            val = res.get("dval") if res.get("dval") is not None else (
                                res.get("ival") if res.get("ival") is not None else res.get("sval")
                            )
                            if p_name == 1101:  # BasicProperty.CODE
                                code = val
                            elif p_name == 1102:  # BasicProperty.NAME
                                name = val
                            elif p_name == 2201:  # SimpleProperty.PRICE
                                cur_price = val
                            elif p_name == 2202:  # SimpleProperty.OPEN_PRICE
                                open_val = val
                            elif p_name == 2203:  # SimpleProperty.LAST_CLOSE
                                last_close_val = val
                            elif p_name == 2204:  # SimpleProperty.HIGH
                                high_val = val
                            elif p_name == 2205:  # SimpleProperty.LOW
                                low_val = val
                            elif p_name == 2301:  # SimpleProperty.MARKET_CAP
                                market_val = val
                            elif p_name == 2206:  # SimpleProperty.PRICE_CHANGE_RATE (tick/short-term fallback)
                                chg_val = float(val) * 100.0 if val is not None else None
                            elif p_name == 2209:  # SimpleProperty.PRICE_TO_52W_HIGH
                                dist_52w = float(val) if val is not None else None
                            elif p_name == 2213:  # SimpleProperty.CHANGE_5MIN
                                chg5m_val = float(val) * 100.0 if val is not None else None
                            elif p_name == 2217:  # SimpleProperty.VOLUME_RATIO
                                rvol_val = val
                            elif p_name == 2401:  # SimpleProperty.BEFORE_PRICE
                                before_price_val = val
                            elif p_name == 2403:  # SimpleProperty.BEFORE_CHANGE_PCT (decimal ratio -> %)
                                before_chg_val = float(val) * 100.0 if val is not None else None
                            elif p_name == 3102:  # CumulativeProperty.PRICE_CHANGE_PCT (true daily % change)
                                cum_chg_val = float(val) * 100.0 if val is not None else None
                            elif p_name == 3104:  # CumulativeProperty.AVG_VOLUME
                                adv_val = val

                        if use_premarket_quotes and before_price_val is not None and before_chg_val is not None:
                            try:
                                if float(before_price_val) > 0:
                                    cur_price = before_price_val
                                    chg_val = before_chg_val
                            except (ValueError, TypeError):
                                pass
                        elif cum_chg_val is not None:
                            chg_val = cum_chg_val
                        elif cur_price is not None and last_close_val is not None:
                            try:
                                if float(last_close_val) > 0:
                                    chg_val = ((float(cur_price) - float(last_close_val)) / float(last_close_val)) * 100.0
                            except (ValueError, TypeError):
                                pass

                        if not code:
                            skipped_count += 1
                            missing_breakdown["code"] = missing_breakdown.get("code", 0) + 1
                            continue

                        symbol = str(code).strip()
                        if not symbol.startswith("US."):
                            symbol = f"US.{symbol}"

                        if symbol in seen_symbols:
                            continue
                        if len(seen_symbols) >= max_results:
                            break
                        seen_symbols.add(symbol)

                        missing = []
                        if cur_price is None: missing.append("price")
                        if market_val is None: missing.append("market_cap")
                        if adv_val is None: missing.append("adv_20")
                        if chg_val is None: missing.append("change_pct")
                        if rvol_val is None: missing.append("rvol_15m")

                        if missing:
                            skipped_count += 1
                            for m in missing:
                                missing_breakdown[m] = missing_breakdown.get(m, 0) + 1
                            continue

                        try:
                            price_f = float(cur_price)
                            market_cap_f = float(market_val)
                            adv_f = float(adv_val)
                            chg_f = float(chg_val)
                            rvol_f = float(rvol_val)
                            dist_52w_f = float(dist_52w) if dist_52w is not None else None
                            prev_close_f = float(last_close_val) if last_close_val is not None else None
                        except (ValueError, TypeError):
                            skipped_count += 1
                            missing_breakdown["parse_error"] = missing_breakdown.get("parse_error", 0) + 1
                            continue

                        # OTC Filter: ensure symbol belongs to allowed exchanges (NYSE, NASDAQ, AMEX)
                        exchange = exchange_mapping.get(symbol) or exchange_mapping.get(code)
                        if exchange not in ScreenerConfig.ALLOWED_EXCHANGES:
                            otc_filtered_count += 1
                            logger.debug("Filtered OTC/unapproved stock %s (exchange=%s)", symbol, exchange)
                            continue

                        stocks.append({
                            "symbol": symbol,
                            "name": str(name or symbol),
                            "price": price_f,
                            "prev_close": prev_close_f,
                            "market_cap": market_cap_f,
                            "adv_20": adv_f,
                            "change_pct": round(chg_f, 2),
                            "rvol_15m": round(rvol_f, 2),
                            "price_to_52w_high": dist_52w_f,
                            "dist_52w": dist_52w_f,
                            "high": float(high_val) if high_val is not None else None,
                            "low": float(low_val) if low_val is not None else None,
                            "open_price": float(open_val) if open_val is not None else None,
                            "change_5min": float(chg5m_val) if chg5m_val is not None else None,
                            "exchange": exchange
                        })
                else:
                    break

                page_from += page_size
                total_pages += 1

                if last_page or page_raw_count == 0:
                    break
                if all_count is not None and page_from >= all_count:
                    break
                if bucket_raw_count >= per_query_cap:
                    bucket_truncated = True
                    break

            if (
                bucket_truncated
                and max_results > per_query_cap
                and len(seen_symbols) < max_results
                and upper_mcap is not None
                and (upper_mcap - lower_mcap) >= 100_000_000.0
                and split_depth < 2
            ):
                mid_mcap = (lower_mcap + upper_mcap) / 2.0
                logger.info(
                    "Market-cap bucket [%.0f, %.0f) hit per-query cap (%d); bisecting at %.0f.",
                    lower_mcap, upper_mcap, per_query_cap, mid_mcap
                )
                bucket_queue.insert(0, (mid_mcap, upper_mcap, split_depth + 1))
                bucket_queue.insert(0, (lower_mcap, mid_mcap, split_depth + 1))

        logger.info(
            "Cloud Screening raw: %d returned (%d unique, %d pages, cap=%d). Valid (Main Exchanges): %d. OTC filtered: %d. Skipped incomplete: %d (reasons: %s)",
            raw_count, len(seen_symbols), total_pages, max_results, len(stocks), otc_filtered_count, skipped_count, missing_breakdown
        )
        return FetchMarketUniverseResult(
            stocks,
            spy_change_pct,
            "REAL",
            None,
            skipped_count,
            otc_filtered_count,
            kline_quota=kline_quota,
            market_status=opend_market_status,
        )
    except Exception as e:
        logger.warning("Error fetching market universe from OpenD at %s:%d: %s.", host, port, e)
        return FetchMarketUniverseResult([], 0.0, "OPEND_UNAVAILABLE", f"Ralat komunikasi OpenD: {e}", 0, 0)
    finally:
        if quote_ctx is not None:
            try:
                quote_ctx.close()
            except Exception:
                pass


def main():
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    logger.info("Initializing L0 Screener Daemon with Approach C Hybrid Screening...")
    ScreenerConfig.ensure_data_dir()

    tracker = QuotaTracker(
        db_path=ScreenerConfig.QUOTA_DB_PATH,
        max_30d_symbols=ScreenerConfig.MAX_KLINE_30D_SYMBOLS,
        max_realtime_symbols=ScreenerConfig.MAX_REALTIME_SUBSCRIPTIONS
    )

    screener = CloudScreener(
        quota_tracker=tracker,
        output_file=ScreenerConfig.WATCHLIST_PATH,
        trading_mode=ScreenerConfig.TRADING_MODE
    )

    interval = ScreenerConfig.SCAN_INTERVAL_SECONDS
    logger.info("Daemon started in [%s] mode. Running scan cycle every %d seconds.", ScreenerConfig.TRADING_MODE, interval)

    while running:
        try:
            # Hot-read active configuration from SQLite database before screening
            active_cfg = ScreenerConfig.load_active_config()
            interval = max(60, int(active_cfg.get("scan_interval_seconds", ScreenerConfig.SCAN_INTERVAL_SECONDS)))
            active_mode = str(active_cfg.get("trading_mode") or ScreenerConfig.TRADING_MODE or "DAY").upper()
            screener.trading_mode = active_mode if active_mode in ("DAY", "SWING") else "DAY"
            mode_preset = ScreenerConfig.get_mode_preset(screener.trading_mode)
            if not active_cfg.get("trading_enabled", True):
                logger.info("Trading is disabled (trading_enabled=False). Skipping L0 market universe scan cycle.")
                for _ in range(interval):
                    if not running:
                        break
                    time.sleep(1)
                continue
            if active_cfg.get("pause_buying", False):
                logger.info("Pause Buying is active (pause_buying=True). Skipping L0 market universe scan cycle and watchlist generation.")
                for _ in range(interval):
                    if not running:
                        break
                    time.sleep(1)
                continue

            logger.info("Starting market universe scan cycle...")
            raw_min_52w = mode_preset.get("cloud_min_price_to_52w_high")
            min_52w_label = f"{float(raw_min_52w):.2f}" if raw_min_52w is not None else "DISABLED"
            logger.info(
                "Active Screener Parameters [%s]: min_price=$%.2f, min_market_cap=$%.0f, min_adv20=%.0f, min_52w=%s, min_rvol=%.2f, max_rvol=%.2f, max_candidates_per_lane=%d, max_cloud_results=%d",
                screener.trading_mode,
                ScreenerConfig.CLOUD_MIN_PRICE,
                ScreenerConfig.CLOUD_MIN_MARKET_CAP,
                ScreenerConfig.CLOUD_MIN_ADV20,
                min_52w_label,
                ScreenerConfig.get_effective_mom_min_rvol(screener.trading_mode),
                ScreenerConfig.MOM_MAX_RVOL,
                ScreenerConfig.MAX_CANDIDATES_PER_LANE,
                ScreenerConfig.MAX_CLOUD_RESULTS
            )
            fetch_res = fetch_market_universe(
                host=ScreenerConfig.OPEND_HOST,
                port=ScreenerConfig.OPEND_PORT
            )
            stocks, spy_change_pct, source, warning, skipped_count = fetch_res
            opend_market_status = getattr(fetch_res, "market_status", None)
            if isinstance(opend_market_status, tuple) and len(opend_market_status) == 2:
                market_status, is_live = opend_market_status
                logger.info("Current market session (OpenD): %s (is_live=%s)", market_status, is_live)
            else:
                market_status, is_live = determine_market_status()
                logger.warning("OpenD market session unavailable; fallback local clock: %s (is_live=%s)", market_status, is_live)
            otc_filtered_count = getattr(fetch_res, "otc_filtered_count", 0)
            kline_quota = getattr(fetch_res, "kline_quota", None)
            if kline_quota is not None:
                try:
                    tracker.sync_from_opend(
                        used_quota=kline_quota["used_quota"],
                        remain_quota=kline_quota["remain_quota"],
                        detail_list=kline_quota.get("detail_list"),
                    )
                except Exception as sync_err:
                    logger.warning("Failed to sync OpenD K-line quota into QuotaTracker: %s", sync_err)

            output = screener.process_and_save(
                raw_stocks=stocks,
                spy_change_pct=spy_change_pct,
                market_status=market_status,
                is_live=is_live,
                source=source,
                warning=warning,
                cloud_skipped_count=skipped_count,
                otc_filtered_count=otc_filtered_count
            )
            logger.info(
                "Scan cycle complete. Source=%s, MarketStatus=%s, RawCloud=%d, OTCFiltered=%d, Stage0=%d, MomCandidates=%d, SetupCandidates=%d, FinalWatchlist=%d",
                output.source,
                output.market_status,
                output.funnel.cloud_raw_returned,
                output.funnel.otc_filtered_count,
                output.funnel.stage0_quality_passed,
                output.funnel.lane_momentum_candidates,
                output.funnel.lane_setup_candidates,
                len(output.watchlist)
            )
        except Exception as e:
            logger.error("Error during screener execution: %s", e, exc_info=True)

        sleep_seconds = compute_next_scan_sleep_seconds(
            now_ny=datetime.now(ZoneInfo("America/New_York")),
            interval_seconds=interval,
            trading_mode=screener.trading_mode,
        )
        if sleep_seconds < interval:
            logger.info(
                "Aligning next DAY screener scan with 09:45 NY entry window: sleeping %ds (normal interval %ds).",
                sleep_seconds,
                interval,
            )
        for _ in range(sleep_seconds):
            if not running:
                break
            time.sleep(1)

    logger.info("L0 Screener Daemon stopped cleanly.")


if __name__ == "__main__":
    main()
