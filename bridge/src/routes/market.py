"""
Market & Candidate Data API Routes (HOM-317)
Provides candidate OHLCV K-line, support/resistance, earnings dates,
and news feeds for external L1-L2 Paperclip agents (Tariq & Nawwar).
"""

import logging
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, HTTPException, status

from ..security import authenticate_request
from ..config import BridgeConfig
from ..moomoo_client import get_moomoo_client
from ..agent_pipeline import get_agent_pipeline, is_kline_fresh

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/market", tags=["Candidate Market Data"])


def _normalize_us_symbol(symbol: str) -> str:
    clean_symbol = symbol.strip().upper()
    if not clean_symbol.startswith("US."):
        clean_symbol = f"US.{clean_symbol}"
    return clean_symbol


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


@router.get("/news/search")
def search_symbol_news(
    symbol: str = Query(..., description="Stock symbol (e.g. US.NVDA or NVDA)"),
    caller: str = Depends(authenticate_request),
):
    """
    Searches available news and SEC filings across all 5 sources in parallel
    (Moomoo OpenD, Yahoo RSS, SEC EDGAR, Google News RSS, Finnhub) for a ticker symbol.
    """
    raw = (symbol or "").strip().upper()
    clean = raw.replace("US.", "", 1) if raw.startswith("US.") else raw
    if not clean or not all(ch.isalnum() or ch in ".-" for ch in clean):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Simbol kaunter tidak sah.",
        )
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
