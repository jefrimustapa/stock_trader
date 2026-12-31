"""
Market & Candidate Data API Routes (HOM-317)
Provides candidate OHLCV K-line, support/resistance, earnings dates,
and news feeds for external L1-L2 Paperclip agents (Tariq & Nawwar).
"""

import contextlib
import json
import logging
import math
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, Query, HTTPException, status

from ..security import authenticate_request
from ..config import BridgeConfig
from ..moomoo_client import get_moomoo_client
from ..agent_pipeline import compute_intraday_indicators, get_agent_pipeline, is_kline_fresh

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/market", tags=["Candidate Market Data"])


def _normalize_us_symbol(symbol: str) -> str:
    clean_symbol = symbol.strip().upper()
    if not clean_symbol.startswith("US."):
        clean_symbol = f"US.{clean_symbol}"
    return clean_symbol


def _validate_clean_ticker(symbol: str) -> str:
    """Validate and return bare ticker symbol (e.g. 'US.NVDA' -> 'NVDA'), raising HTTP 400 if invalid."""
    raw = (symbol or "").strip().upper()
    clean = raw.replace("US.", "", 1) if raw.startswith("US.") else raw
    if not clean or len(clean) > 12 or not all(ch.isalnum() or ch in ".-" for ch in clean):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid ticker symbol.",
        )
    return clean


def _safe_finite_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _safe_positive_float(value: Any) -> Optional[float]:
    num = _safe_finite_float(value)
    return num if (num is not None and num > 0) else None


def _safe_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in ("nan", "none", "null", "n/a"):
        return None
    return s


_COMPANY_PROFILE_CACHE: Dict[str, Dict[str, Any]] = {}
_COMPANY_PROFILE_CACHE_LOCK = threading.Lock()
_COMPANY_PROFILE_TTL_SECONDS = 86400.0
_COMPANY_PROFILE_MAX_ENTRIES = 500


def _get_cached_finnhub_profile(clean_ticker: str) -> tuple[Optional[Dict[str, Any]], bool]:
    now = time.monotonic()
    with _COMPANY_PROFILE_CACHE_LOCK:
        entry = _COMPANY_PROFILE_CACHE.get(clean_ticker)
        if not entry:
            return None, False
        if (now - entry["ts"]) >= _COMPANY_PROFILE_TTL_SECONDS:
            _COMPANY_PROFILE_CACHE.pop(clean_ticker, None)
            return None, False
        return dict(entry["data"]), True


def _set_cached_finnhub_profile(clean_ticker: str, profile: Dict[str, Any]) -> None:
    now = time.monotonic()
    with _COMPANY_PROFILE_CACHE_LOCK:
        if len(_COMPANY_PROFILE_CACHE) >= _COMPANY_PROFILE_MAX_ENTRIES:
            expired = [
                k for k, v in _COMPANY_PROFILE_CACHE.items()
                if (now - v["ts"]) >= _COMPANY_PROFILE_TTL_SECONDS
            ]
            for k in expired:
                _COMPANY_PROFILE_CACHE.pop(k, None)
            if len(_COMPANY_PROFILE_CACHE) >= _COMPANY_PROFILE_MAX_ENTRIES:
                oldest_key = min(_COMPANY_PROFILE_CACHE, key=lambda k: _COMPANY_PROFILE_CACHE[k]["ts"])
                _COMPANY_PROFILE_CACHE.pop(oldest_key, None)
        _COMPANY_PROFILE_CACHE[clean_ticker] = {"ts": now, "data": dict(profile)}


def build_company_info_payload(symbol: str, caller: str = "system") -> dict:
    """
    Aggregate counter/company metadata from read-only/low-cost sources:
      1. SQLite symbol_sector_cache (sector, theme, company_name)
      2. Finnhub /api/v1/stock/profile2 (24h in-memory cache; skipped if API key unset)
      3. Moomoo OpenD get_market_snapshot (zero 30-day K-line quota)
    Never fabricates missing fields; reports honest nulls and per-source status.
    """
    clean_ticker = _validate_clean_ticker(symbol)
    norm_symbol = _normalize_us_symbol(clean_ticker)
    pipeline = get_agent_pipeline()
    moomoo_client = get_moomoo_client()

    sources = {
        "sector_cache": {"status": "EMPTY"},
        "finnhub": {"status": "SKIPPED"},
        "moomoo_snapshot": {"status": "SKIPPED"},
    }

    company_name: Optional[str] = None
    industry: Optional[str] = None
    themes: list[str] = []
    exchange: Optional[str] = None
    country: Optional[str] = None
    currency: Optional[str] = None
    ipo_date: Optional[str] = None
    weburl: Optional[str] = None
    logo: Optional[str] = None
    market_cap_usd: Optional[float] = None
    shares_outstanding: Optional[float] = None

    # 1. SQLite symbol_sector_cache (best-effort)
    try:
        if hasattr(pipeline, "_get_connection"):
            with contextlib.closing(pipeline._get_connection()) as conn:
                row = conn.execute(
                    "SELECT industry, theme, company_name, updated_at FROM symbol_sector_cache WHERE symbol = ?",
                    (clean_ticker,),
                ).fetchone()
                if row:
                    industry = _safe_str(row["industry"])
                    company_name = _safe_str(row["company_name"])
                    raw_theme = _safe_str(row["theme"]) or ""
                    themes = [t.strip() for t in raw_theme.split(",") if t.strip()]
                    sources["sector_cache"] = {
                        "status": "HIT",
                        "updated_at": _safe_str(row["updated_at"]),
                    }
    except Exception as db_err:
        logger.warning("symbol_sector_cache lookup failed for %s: %s", clean_ticker, type(db_err).__name__)
        sources["sector_cache"] = {"status": "ERROR", "reason": type(db_err).__name__}

    # 2. Finnhub stock/profile2 (24h in-memory cache)
    api_key = BridgeConfig.get_finnhub_api_key()
    profile_data, from_cache = _get_cached_finnhub_profile(clean_ticker)
    if profile_data is not None:
        sources["finnhub"] = {"status": "CACHE_HIT" if from_cache else "OK"}
    elif api_key:
        try:
            profile_url = (
                f"https://finnhub.io/api/v1/stock/profile2?"
                f"symbol={urllib.parse.quote(clean_ticker)}"
            )
            req = urllib.request.Request(
                profile_url,
                headers={
                    "User-Agent": BridgeConfig.SEC_EDGAR_USER_AGENT,
                    "X-Finnhub-Token": api_key,
                },
            )
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                raw_profile = json.loads(resp.read().decode("utf-8"))
            if isinstance(raw_profile, dict) and raw_profile:
                profile_data = raw_profile
                _set_cached_finnhub_profile(clean_ticker, raw_profile)
                sources["finnhub"] = {"status": "OK"}
            else:
                sources["finnhub"] = {"status": "EMPTY"}
        except Exception as exc:
            logger.warning("Finnhub profile2 failed for %s: %s", clean_ticker, type(exc).__name__)
            sources["finnhub"] = {"status": "ERROR", "reason": type(exc).__name__}
    else:
        sources["finnhub"] = {"status": "UNCONFIGURED"}

    if isinstance(profile_data, dict):
        company_name = _safe_str(profile_data.get("name")) or company_name
        industry = _safe_str(profile_data.get("finnhubIndustry")) or industry
        exchange = _safe_str(profile_data.get("exchange"))
        country = _safe_str(profile_data.get("country"))
        currency = _safe_str(profile_data.get("currency"))
        ipo_date = _safe_str(profile_data.get("ipo"))
        raw_web = _safe_str(profile_data.get("weburl"))
        if raw_web and (raw_web.startswith("https://") or raw_web.startswith("http://")):
            weburl = raw_web
        raw_logo = _safe_str(profile_data.get("logo"))
        if raw_logo and (raw_logo.startswith("https://") or raw_logo.startswith("http://")):
            logo = raw_logo
        # Finnhub returns marketCapitalization in millions USD & shareOutstanding in millions
        mcap_m = _safe_positive_float(profile_data.get("marketCapitalization"))
        if mcap_m is not None:
            market_cap_usd = mcap_m * 1_000_000.0
        shares_m = _safe_positive_float(profile_data.get("shareOutstanding"))
        if shares_m is not None:
            shares_outstanding = shares_m * 1_000_000.0

    # 3. Moomoo OpenD market snapshot (zero 30-day K-line quota)
    snapshot: Dict[str, Any] = {
        "last_price": None,
        "prev_close": None,
        "open": None,
        "high": None,
        "low": None,
        "change_pct": None,
        "volume": None,
        "turnover": None,
        "pe_ratio": None,
        "pb_ratio": None,
        "dividend_ttm": None,
        "lot_size": None,
        "sec_status": None,
        "stock_status": None,
        "high_52w": None,
        "low_52w": None,
    }
    if moomoo_client is not None:
        try:
            conn_status = moomoo_client.get_connection_status() if hasattr(moomoo_client, "get_connection_status") else "UNKNOWN"
            if conn_status != "CONNECTED":
                sources["moomoo_snapshot"] = {"status": "DISCONNECTED", "opend_status": conn_status}
            else:
                ctx = moomoo_client.get_quote_context() if hasattr(moomoo_client, "get_quote_context") else None
                if ctx is None or not hasattr(ctx, "get_market_snapshot"):
                    sources["moomoo_snapshot"] = {"status": "UNAVAILABLE"}
                else:
                    ret, df = ctx.get_market_snapshot([norm_symbol])
                    if ret == 0 and df is not None and hasattr(df, "empty") and not df.empty:
                        row = df.iloc[0]
                        last_p = _safe_positive_float(row.get("last_price"))
                        prev_c = _safe_positive_float(row.get("prev_close_price"))
                        chg_pct = None
                        if last_p is not None and prev_c is not None and prev_c > 0:
                            chg_pct = round(((last_p - prev_c) / prev_c) * 100.0, 2)
                        snapshot = {
                            "last_price": last_p,
                            "prev_close": prev_c,
                            "open": _safe_positive_float(row.get("open_price")),
                            "high": _safe_positive_float(row.get("high_price")),
                            "low": _safe_positive_float(row.get("low_price")),
                            "change_pct": chg_pct,
                            "volume": _safe_finite_float(row.get("volume")),
                            "turnover": _safe_finite_float(row.get("turnover")),
                            "pe_ratio": _safe_finite_float(row.get("pe_ratio")),
                            "pb_ratio": _safe_finite_float(row.get("pb_ratio")),
                            "dividend_ttm": _safe_finite_float(row.get("dividend_ttm")),
                            "lot_size": _safe_positive_float(row.get("lot_size")),
                            "sec_status": _safe_str(row.get("sec_status")),
                            "stock_status": _safe_str(row.get("stock_status")),
                            "high_52w": _safe_positive_float(row.get("highest52weeks_price")),
                            "low_52w": _safe_positive_float(row.get("lowest52weeks_price")),
                        }
                        if market_cap_usd is None:
                            market_cap_usd = _safe_positive_float(row.get("total_market_val"))
                        if company_name is None:
                            company_name = _safe_str(row.get("name"))
                        sources["moomoo_snapshot"] = {"status": "OK"}
                    else:
                        sources["moomoo_snapshot"] = {"status": "EMPTY", "ret": ret}
        except Exception as exc:
            logger.warning("get_market_snapshot failed for %s: %s", norm_symbol, type(exc).__name__)
            sources["moomoo_snapshot"] = {"status": "ERROR", "reason": type(exc).__name__}

    return {
        "symbol": norm_symbol,
        "ticker": clean_ticker,
        "profile": {
            "name": company_name,
            "industry": industry,
            "themes": themes,
            "exchange": exchange,
            "country": country,
            "currency": currency,
            "ipo_date": ipo_date,
            "weburl": weburl,
            "logo": logo,
            "market_cap_usd": market_cap_usd,
            "shares_outstanding": shares_outstanding,
        },
        "snapshot": snapshot,
        "sources": sources,
        "caller": caller,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _compute_ema(values: list[float], period: int) -> Optional[float]:
    if len(values) < period or period <= 0:
        return None
    k = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = (v * k) + (ema * (1.0 - k))
    return round(ema, 4)


def _compute_rsi_14(closes: list[float]) -> Optional[float]:
    if len(closes) < 15:
        return None
    gains = []
    losses = []
    for i in range(1, 15):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / 14.0
    avg_loss = sum(losses) / 14.0
    for i in range(15, len(closes)):
        diff = closes[i] - closes[i - 1]
        avg_gain = ((avg_gain * 13.0) + max(diff, 0.0)) / 14.0
        avg_loss = ((avg_loss * 13.0) + max(-diff, 0.0)) / 14.0
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def _compute_technical_summary(candles: list[dict], atr_14: Optional[float]) -> dict:
    """Compute compact technical indicators from OHLCV candles for LLM consumption."""
    if not candles:
        return {}
    closes = [float(c["close"]) for c in candles if "close" in c]
    volumes = [float(c.get("volume", 0) or 0) for c in candles]
    if not closes:
        return {}

    last_close = round(closes[-1], 4)
    prev_close = round(closes[-2], 4) if len(closes) >= 2 else None
    change_pct = (
        round(((last_close - prev_close) / prev_close) * 100.0, 2)
        if prev_close and prev_close > 0
        else None
    )
    avg_vol_20 = (sum(volumes[-20:]) / min(len(volumes), 20)) if volumes else 0.0
    volume_ratio = round(volumes[-1] / avg_vol_20, 2) if avg_vol_20 > 0 else None

    return {
        "last_close": last_close,
        "prev_close": prev_close,
        "change_pct": change_pct,
        "ema_20": _compute_ema(closes, 20),
        "ema_50": _compute_ema(closes, 50),
        "rsi_14": _compute_rsi_14(closes),
        "volume_ratio_20": volume_ratio,
        "atr_14": atr_14,
    }


def build_candidate_kline_payload(
    symbol: str,
    num: int = 60,
    caller: str = "system",
    include_candles: bool = True,
    trailing_bars: int = 5,
    interval: Optional[str] = None,
) -> dict:
    """Fetch K-line data and compute S/R, ATR-14, and optional compact technical summary."""
    pipeline = get_agent_pipeline()
    moomoo_client = get_moomoo_client()

    # Check pause buying status to protect 30-day OpenAPI K-line quota
    is_paused = pipeline.get_pause_buying_status()
    clean_symbol = _normalize_us_symbol(symbol)
    active_mode = BridgeConfig.get_trading_mode()
    valid_intervals = {"1m", "5m", "15m", "day"}
    if interval is not None and not isinstance(interval, str):
        logger.warning("Non-string K-line interval %r for %s; falling back to mode default.", interval, clean_symbol)
        cleaned_interval = ""
    else:
        cleaned_interval = interval.strip().lower() if isinstance(interval, str) else ""
    if cleaned_interval and cleaned_interval not in valid_intervals:
        logger.warning("Unsupported K-line interval %r for %s; falling back to mode default.", interval, clean_symbol)
        cleaned_interval = ""
    resolved_interval = cleaned_interval or ("15m" if active_mode == "DAY" else "day")

    candles = []
    data_source = "FALLBACK_CALCULATED"
    kline_fresh = True
    stale_reason = None

    if not is_paused and moomoo_client is not None:
        try:
            if not moomoo_client.is_connected():
                moomoo_client.connect()
            if moomoo_client.is_connected():
                if hasattr(moomoo_client, "get_history_kline"):
                    kl = moomoo_client.get_history_kline(clean_symbol, interval=resolved_interval, num=num)
                    if kl.get("status") in ("OK", "HEALTHY") and kl.get("candles"):
                        candles = kl["candles"]
                        data_source = "MOOMOO_KLINE_REAL"
                if not candles and hasattr(moomoo_client, "get_cur_kline_with_sub"):
                    sub_acquired = False
                    try:
                        kl = moomoo_client.get_cur_kline_with_sub(clean_symbol, interval=resolved_interval, num=num)
                        sub_acquired = bool(isinstance(kl, dict) and kl.get("sub_acquired") is True)
                        if isinstance(kl, dict) and kl.get("status") in ("OK", "HEALTHY") and kl.get("candles"):
                            candles = kl["candles"]
                            data_source = "MOOMOO_KLINE_REAL"
                    finally:
                        if sub_acquired and hasattr(moomoo_client, "release_kline_subscription"):
                            moomoo_client.release_kline_subscription(clean_symbol, interval=resolved_interval)
        except Exception as e:
            logger.warning("Failed to fetch K-line from Moomoo OpenAPI for %s: %s", clean_symbol, e)

    if candles and data_source == "MOOMOO_KLINE_REAL":
        kline_fresh, stale_reason = is_kline_fresh(candles, interval=resolved_interval)
        if not kline_fresh:
            logger.warning("Rejecting stale K-line for %s: %s", clean_symbol, stale_reason)
            candles = []
            data_source = "STALE_KLINE"

    # Support & Resistance calculation from candle highs/lows
    support_levels = []
    resistance_levels = []
    atr_14 = None

    if candles:
        lows = [c["low"] for c in candles if "low" in c]
        highs = [c["high"] for c in candles if "high" in c]
        if lows and highs:
            support_levels = [round(min(lows[-20:]), 2), round(min(lows), 2)]
            resistance_levels = [round(max(highs[-20:]), 2), round(max(highs), 2)]

        # Simple ATR-14
        if len(candles) >= 15:
            tr_list = []
            for i in range(1, len(candles)):
                h = candles[i]["high"]
                l = candles[i]["low"]
                prev_c = candles[i - 1]["close"]
                tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
                tr_list.append(tr)
            atr_14 = round(sum(tr_list[-14:]) / 14.0, 3)

    intraday_indicators = (
        compute_intraday_indicators(candles)
        if candles and resolved_interval != "day"
        else {"vwap": None, "session_high": None}
    )

    payload = {
        "symbol": clean_symbol,
        "trading_mode": active_mode,
        "kline_interval": resolved_interval,
        "data_source": data_source,
        "kline_fresh": kline_fresh,
        "stale_reason": stale_reason,
        "pause_buying_active": is_paused,
        "candles_count": len(candles),
        "support_levels": sorted(list(set(support_levels))),
        "resistance_levels": sorted(list(set(resistance_levels))),
        "atr_14": atr_14,
        "vwap": intraday_indicators.get("vwap"),
        "session_high": intraday_indicators.get("session_high"),
        "indicators": _compute_technical_summary(candles, atr_14),
        "caller": caller,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if include_candles:
        payload["candles"] = candles
    elif trailing_bars > 0:
        payload["recent_candles"] = candles[-trailing_bars:]
    else:
        payload["recent_candles"] = []
    return payload


def build_candidate_sentiment_payload(symbol: str, caller: str = "system") -> dict:
    """Fetch latest news headlines and upcoming corporate earnings date for a symbol."""
    moomoo_client = get_moomoo_client()
    clean_symbol = _normalize_us_symbol(symbol)

    news_items = []
    earnings_info = {
        "has_upcoming": False,
        "days_to_earnings": None,
        "earnings_date": None,
        "hard_gate_pass": True,
    }

    if moomoo_client is not None:
        try:
            if not moomoo_client.is_connected():
                moomoo_client.connect()
            if moomoo_client.is_connected():
                if hasattr(moomoo_client, "get_news_for_symbol"):
                    news_resp = moomoo_client.get_news_for_symbol(clean_symbol, max_count=5)
                    if news_resp.get("status") in ("OK", "HEALTHY"):
                        news_items = news_resp.get("items", [])

                if hasattr(moomoo_client, "get_earnings_calendar"):
                    earn_resp = moomoo_client.get_earnings_calendar(clean_symbol)
                    if earn_resp.get("status") in ("OK", "HEALTHY"):
                        earnings_list = earn_resp.get("earnings", [])
                        now_date = datetime.now(timezone.utc).date()
                        for item in earnings_list:
                            earn_date_str = item.get("earnings_date")
                            if earn_date_str:
                                try:
                                    ed = (
                                        datetime.fromisoformat(earn_date_str).date()
                                        if "T" in earn_date_str
                                        else datetime.strptime(earn_date_str[:10], "%Y-%m-%d").date()
                                    )
                                    days_diff = (ed - now_date).days
                                    if days_diff >= 0:
                                        earnings_info["has_upcoming"] = True
                                        earnings_info["days_to_earnings"] = days_diff
                                        earnings_info["earnings_date"] = str(ed)
                                        if days_diff < 5:
                                            earnings_info["hard_gate_pass"] = False
                                        break
                                except Exception as parse_err:
                                    logger.debug("Date parse error for %s: %s", earn_date_str, parse_err)
        except Exception as e:
            logger.warning("Failed to fetch sentiment/earnings from Moomoo for %s: %s", clean_symbol, e)

    return {
        "symbol": clean_symbol,
        "news_count": len(news_items),
        "news": news_items,
        "earnings": earnings_info,
        "hard_gate_pass": earnings_info["hard_gate_pass"],
        "caller": caller,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/candidate-kline")
def get_candidate_kline(
    symbol: str = Query(..., description="Stock symbol (e.g. US.AAPL or AAPL)"),
    num: int = Query(60, ge=10, le=250, description="Number of candlestick bars"),
    interval: Optional[str] = Query(None, description="K-line interval ('1m', '5m', '15m', 'day'); defaults to active mode"),
    caller: str = Depends(authenticate_request)
):
    """
    Returns OHLCV candlestick data, computed support/resistance zones, and ATR
    for candidate stock analysis by Tariq (L1 Technical Analyst).
    """
    try:
        return build_candidate_kline_payload(
            symbol=symbol,
            num=num,
            caller=caller,
            include_candles=True,
            interval=interval,
        )
    except Exception as e:
        logger.error("Error in get_candidate_kline for %s: %s", symbol, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal memproses data K-line calon: {str(e)}"
        )


@router.get("/candidate-sentiment")
def get_candidate_sentiment(
    symbol: str = Query(..., description="Stock symbol (e.g. US.AAPL or AAPL)"),
    caller: str = Depends(authenticate_request)
):
    """
    Returns latest news headlines and upcoming corporate earnings date
    for candidate stock analysis by Nawwar (L1 Sentiment & Macro Scout).
    """
    try:
        return build_candidate_sentiment_payload(symbol=symbol, caller=caller)
    except Exception as e:
        logger.error("Error in get_candidate_sentiment for %s: %s", symbol, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal memproses data sentimen calon: {str(e)}"
        )


@router.get("/company-info")
def get_company_info(
    symbol: str = Query(..., description="Stock symbol (e.g. US.NVDA or NVDA)"),
    caller: str = Depends(authenticate_request),
):
    """
    Returns counter/company profile and live snapshot metrics aggregated from
    SQLite sector cache, Finnhub stock/profile2 (24h cache), and Moomoo snapshot
    (zero 30-day K-line history quota).
    """
    try:
        return build_company_info_payload(symbol=symbol, caller=caller)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error in get_company_info for %s: %s", symbol, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch company info for {symbol}: {str(e)}",
        )


@router.get("/news/search")
def search_symbol_news(
    symbol: str = Query(..., description="Stock symbol (e.g. US.NVDA or NVDA)"),
    caller: str = Depends(authenticate_request),
):
    """
    Searches available news and SEC filings across all 5 sources in parallel
    (Moomoo OpenD, Yahoo RSS, SEC EDGAR, Google News RSS, Finnhub) for a ticker symbol.
    """
    clean = _validate_clean_ticker(symbol)
    norm_symbol = _normalize_us_symbol(clean)
    try:
        pipeline = get_agent_pipeline()
        payload = pipeline.fetch_all_news_sources(norm_symbol, include_moomoo=True)
        payload["caller"] = caller
        return payload
    except Exception as e:
        logger.error("Error in search_symbol_news for %s: %s", norm_symbol, e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal mencari berita untuk {norm_symbol}: {str(e)}",
        )
