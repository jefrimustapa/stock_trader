"""External & zero-quota providers for Full System Backtest (Phase 1).

Provides:
- Yahoo Finance historical OHLCV fetcher (via httpx, zero Moomoo K-line quota)
- Moomoo subscribed-only K-line fetcher (ONLY get_cur_kline_with_sub, never get_history_kline)
- Strict point-in-time historical news fetcher (hard cutoff published_at <= sim_cutoff_utc)
- Stateless OpenAI-compatible LLM deliberation adapter (anti-lookahead prompt, fail-closed)
"""

from __future__ import annotations

import email.utils
import json
import logging
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import httpx

from .config import BridgeConfig

logger = logging.getLogger(__name__)

NY_TZ = ZoneInfo("America/New_York")
HTTP_TIMEOUT_SECONDS = 10.0
LLM_TIMEOUT_SECONDS = 20.0
PAPERCLIP_BACKTEST_TIMEOUT_SECONDS = 90.0
PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS = 15.0
MAX_PAPERCLIP_IDLE_WAIT_SECONDS = 120.0
PAPERCLIP_POLL_INTERVAL_SECONDS = 3.0
PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS = 5.0
PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS = 0.5
DEFAULT_SUB_KLINE_NUM = 1000
MAX_NEWS_ITEMS_PER_SYMBOL = 15
_ACTIVE_AGENT_STATUSES = {"running", "queued"}
_IDLE_AGENT_STATUSES = {"idle"}
_TERMINAL_ISSUE_STATUSES = {"done", "cancelled", "blocked"}
_PAPERCLIP_BACKTEST_LOCK = threading.Lock()

_YAHOO_INTERVAL_MAP = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "day": "1d",
}


def clean_us_ticker(symbol: str) -> str:
    """Normalize 'US.AAPL' or 'aapl' to 'AAPL'."""
    s = str(symbol or "").strip().upper()
    if "." in s:
        return s.split(".", 1)[1].strip()
    return s


def normalize_us_symbol(symbol: str) -> str:
    """Normalize 'AAPL' or 'us.aapl' to 'US.AAPL'."""
    ticker = clean_us_ticker(symbol)
    return f"US.{ticker}" if ticker else ""


def _parse_datetime_utc(raw: Any) -> Optional[datetime]:
    """Parse RFC 2822, ISO-8601, or Unix epoch timestamps into UTC datetime. Fail-closed."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        try:
            ts = float(raw)
            if ts > 1e12:
                ts /= 1000.0
            if ts <= 0:
                return None
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    # Try ISO-8601 first
    try:
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    # Try RFC 2822 (RSS pubDate)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass
    return None


def parse_yahoo_chart_payload(payload: Any, is_daily: bool = False) -> List[Dict[str, Any]]:
    """Parse Yahoo Finance v8 chart JSON into normalized OHLCV candle dicts."""
    if not isinstance(payload, dict):
        return []
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        return []
    results = chart.get("result")
    if not isinstance(results, list) or not results:
        return []
    first = results[0]
    if not isinstance(first, dict):
        return []

    timestamps = first.get("timestamp")
    indicators = first.get("indicators") or {}
    quotes = indicators.get("quote") if isinstance(indicators, dict) else None
    if not isinstance(timestamps, list) or not isinstance(quotes, list) or not quotes:
        return []
    q0 = quotes[0]
    if not isinstance(q0, dict):
        return []

    opens = q0.get("open") or []
    highs = q0.get("high") or []
    lows = q0.get("low") or []
    closes = q0.get("close") or []
    volumes = q0.get("volume") or []

    candles: List[Dict[str, Any]] = []
    for idx, ts in enumerate(timestamps):
        if ts is None or isinstance(ts, bool):
            continue
        try:
            o = float(opens[idx]) if idx < len(opens) and opens[idx] is not None else None
            h = float(highs[idx]) if idx < len(highs) and highs[idx] is not None else None
            l = float(lows[idx]) if idx < len(lows) and lows[idx] is not None else None
            c = float(closes[idx]) if idx < len(closes) and closes[idx] is not None else None
            v_raw = volumes[idx] if idx < len(volumes) else 0
            v = int(v_raw) if v_raw is not None and not isinstance(v_raw, bool) else 0
        except (TypeError, ValueError):
            continue
        if o is None or h is None or l is None or c is None:
            continue
        if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(l) and math.isfinite(c)):
            continue
        if o <= 0 or h <= 0 or l <= 0 or c <= 0 or v < 0:
            continue
        dt_ny = datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone(NY_TZ)
        time_key = dt_ny.strftime("%Y-%m-%d") if is_daily else dt_ny.strftime("%Y-%m-%d %H:%M:%S")
        candles.append({
            "time": time_key,
            "open": round(o, 4),
            "high": round(h, 4),
            "low": round(l, 4),
            "close": round(c, 4),
            "volume": v,
        })
    return candles


def _check_range_complete(
    candles: List[Dict[str, Any]],
    start_date: str,
    end_date: str,
    is_daily: bool,
) -> bool:
    """Return True only when parsed candle dates span [start_date, end_date]."""
    if not candles:
        return False
    from .backtest_cache import _parse_bar_timestamp_ny

    dates: List[str] = []
    for c in candles:
        if not isinstance(c, dict):
            continue
        dt = _parse_bar_timestamp_ny(c.get("time") or c.get("time_key"), is_daily=is_daily)
        if dt is not None:
            dates.append(dt.strftime("%Y-%m-%d"))
    if not dates:
        return False
    return min(dates) <= start_date and max(dates) >= end_date


def fetch_yahoo_screener_symbols(
    *,
    count_per_screener: int = 100,
    http_client: Optional[httpx.Client] = None,
) -> List[str]:
    """Fetch active US equity symbols from Yahoo predefined screeners (0 API key, 0 Moomoo quota)."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StockTraderBacktest/1.0)"}
    scr_ids = ("most_actives", "day_gainers")
    symbols: List[str] = []
    seen = set()
    capped = max(1, min(100, int(count_per_screener)))
    for scr_id in scr_ids:
        url = (
            "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved"
            f"?formatted=false&lang=en-US&region=US&scrIds={scr_id}&count={capped}"
        )
        try:
            if http_client is not None:
                resp = http_client.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
            else:
                with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
                    resp = client.get(url, headers=headers)
            if resp.status_code == 429:
                logger.warning("Yahoo screener %s rate-limited (HTTP 429); stopping", scr_id)
                break
            if resp.status_code >= 400:
                logger.warning("Yahoo screener %s HTTP %s", scr_id, resp.status_code)
                continue
            data = resp.json()
            results = ((data or {}).get("finance") or {}).get("result") or []
            if not isinstance(results, list) or not results:
                continue
            quotes = (results[0] or {}).get("quotes") or []
            for q in quotes:
                if not isinstance(q, dict):
                    continue
                raw_sym = str(q.get("symbol") or "").strip().upper()
                # Filter out non-US / dotted foreign / crypto / caret indices
                if not raw_sym or not raw_sym.isalpha() or len(raw_sym) > 5:
                    continue
                norm = normalize_us_symbol(raw_sym)
                if norm and norm not in seen:
                    seen.add(norm)
                    symbols.append(norm)
        except Exception as exc:
            logger.warning("Yahoo screener %s failed: %s", scr_id, type(exc).__name__)
        if scr_id != scr_ids[-1]:
            time.sleep(0.15)
    return symbols


def parse_yahoo_spark_payload(payload: Any) -> Dict[str, List[Dict[str, Any]]]:
    """Parse Yahoo v7 spark JSON into {US.SYM: [daily OHLCV bars]}."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    if not isinstance(payload, dict):
        return out
    results = ((payload.get("spark") or {}).get("result")) or []
    if not isinstance(results, list):
        return out
    for entry in results:
        if not isinstance(entry, dict):
            continue
        raw_sym = str(entry.get("symbol") or "").strip().upper()
        norm_sym = normalize_us_symbol(raw_sym)
        if not norm_sym:
            continue
        responses = entry.get("response") or []
        if not isinstance(responses, list) or not responses:
            continue
        first = responses[0]
        if not isinstance(first, dict):
            continue
        timestamps = first.get("timestamp") or []
        quotes = ((first.get("indicators") or {}).get("quote")) or []
        if not isinstance(timestamps, list) or not isinstance(quotes, list) or not quotes:
            continue
        q0 = quotes[0]
        if not isinstance(q0, dict):
            continue
        closes = q0.get("close") or []
        opens = q0.get("open") or []
        highs = q0.get("high") or []
        lows = q0.get("low") or []
        vols = q0.get("volume") or []
        bars: List[Dict[str, Any]] = []
        for idx, ts in enumerate(timestamps):
            if ts is None or isinstance(ts, bool):
                continue
            try:
                c = float(closes[idx]) if idx < len(closes) and closes[idx] is not None else None
                o = float(opens[idx]) if idx < len(opens) and opens[idx] is not None else c
                h = float(highs[idx]) if idx < len(highs) and highs[idx] is not None else c
                l = float(lows[idx]) if idx < len(lows) and lows[idx] is not None else c
                v_raw = vols[idx] if idx < len(vols) else 0
                v = int(v_raw) if v_raw is not None and not isinstance(v_raw, bool) else 0
                dt_ny = datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone(NY_TZ)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            if c is None or o is None or h is None or l is None:
                continue
            if not (math.isfinite(o) and math.isfinite(h) and math.isfinite(l) and math.isfinite(c)):
                continue
            if o <= 0 or h <= 0 or l <= 0 or c <= 0 or v < 0:
                continue
            bars.append({
                "date": dt_ny.strftime("%Y-%m-%d"),
                "open": round(o, 4),
                "high": round(h, 4),
                "low": round(l, 4),
                "close": round(c, 4),
                "volume": v,
            })
        if bars:
            bars.sort(key=lambda b: b["date"])
            out[norm_sym] = bars
    return out


def fetch_yahoo_spark_daily_batch(
    symbols: List[str],
    *,
    range_str: str = "1mo",
    batch_size: int = 20,
    delay_seconds: float = 0.0,
    http_client: Optional[httpx.Client] = None,
    max_workers: int = 8,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Fetch real daily OHLCV bars via Yahoo v8 chart JSON (replaces v7 spark,
    which omits open/high/low/volume and caused L0 to reject 100% of symbols).
    Preserves the exact return shape: { 'US.AAPL': [{'date','open','high','low','close','volume'}, ...] }.
    """
    del batch_size  # Kept for signature backward compatibility.
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StockTraderBacktest/1.0)"}
    tickers = [clean_us_ticker(s) for s in symbols if clean_us_ticker(s)]
    deduped = list(dict.fromkeys(tickers))
    if not deduped:
        return {}

    merged: Dict[str, List[Dict[str, Any]]] = {}
    rate_limited = threading.Event()

    def _fetch_one(ticker: str, client: httpx.Client) -> Tuple[str, List[Dict[str, Any]]]:
        if rate_limited.is_set():
            return ticker, []
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{quote_plus(ticker)}"
            f"?range={quote_plus(range_str)}&interval=1d&includePrePost=false"
        )
        try:
            resp = client.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
            if resp.status_code == 429:
                rate_limited.set()
                logger.warning("Yahoo v8 chart rate-limited (HTTP 429) on %s; stopping remaining fetches", ticker)
                return ticker, []
            if resp.status_code >= 400:
                logger.warning("Yahoo v8 chart HTTP %s for %s", resp.status_code, ticker)
                return ticker, []
            raw_candles = parse_yahoo_chart_payload(resp.json(), is_daily=True)
            daily_bars: List[Dict[str, Any]] = []
            for c in raw_candles:
                t_str = str(c.get("time") or "").strip()
                if len(t_str) >= 10:
                    daily_bars.append({
                        "date": t_str[:10],
                        "open": float(c["open"]),
                        "high": float(c["high"]),
                        "low": float(c["low"]),
                        "close": float(c["close"]),
                        "volume": int(round(float(c.get("volume") or 0.0))),
                    })
            return ticker, daily_bars
        except Exception as exc:
            logger.warning("Yahoo v8 chart fetch failed for %s: %s", ticker, type(exc).__name__)
            return ticker, []
        finally:
            if delay_seconds > 0:
                time.sleep(delay_seconds)

    def _run(client: httpx.Client) -> None:
        workers = max(1, min(int(max_workers or 8), len(deduped)))
        if workers == 1 or http_client is not None:
            for ticker in deduped:
                if rate_limited.is_set():
                    break
                tk, bars = _fetch_one(ticker, client)
                if bars:
                    merged[normalize_us_symbol(tk)] = bars
            return
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_fetch_one, tk, client) for tk in deduped]
            for fut in as_completed(futures):
                tk, bars = fut.result()
                if bars:
                    merged[normalize_us_symbol(tk)] = bars

    if http_client is not None:
        _run(http_client)
    else:
        limits = httpx.Limits(max_connections=16, max_keepalive_connections=8)
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, limits=limits) as client:
            _run(client)
    return merged


def build_yahoo_fetcher(
    http_client: Optional[httpx.Client] = None,
) -> Callable[[str, str, str, str], Dict[str, Any]]:
    """Build a BacktestKlineCache-compatible fetcher backed by Yahoo Finance chart JSON."""

    def _fetch(symbol: str, interval: str, start_date: str, end_date: str) -> Dict[str, Any]:
        ticker = clean_us_ticker(symbol)
        yahoo_interval = _YAHOO_INTERVAL_MAP.get(str(interval).strip().lower())
        if not ticker or not yahoo_interval:
            return {"status": "ERROR", "candles": [], "is_complete": False, "error": f"Unsupported symbol/interval: {symbol} {interval}"}

        try:
            start_d = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=NY_TZ)
            end_d = (datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)).replace(tzinfo=NY_TZ)
            p1 = int(start_d.timestamp())
            p2 = int(end_d.timestamp())
        except ValueError as exc:
            return {"status": "ERROR", "candles": [], "is_complete": False, "error": f"Invalid date range: {exc}"}

        age_days = (datetime.now(NY_TZ).date() - start_d.date()).days
        if yahoo_interval == "1m" and age_days > 7:
            logger.warning("Yahoo 1m range limit (~7d) exceeded for %s start=%s (age=%dd)", symbol, start_date, age_days)
        elif yahoo_interval in ("5m", "15m") and age_days > 60:
            logger.warning("Yahoo %s range limit (~60d) exceeded for %s start=%s (age=%dd)", yahoo_interval, symbol, start_date, age_days)

        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote_plus(ticker)}"
        params = {
            "period1": str(p1),
            "period2": str(p2),
            "interval": yahoo_interval,
            "includePrePost": "false",
            "events": "div,splits",
        }
        headers = {"User-Agent": "Mozilla/5.0 (compatible; StockTraderBacktest/1.0)"}
        try:
            if http_client is not None:
                resp = http_client.get(url, params=params, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
            else:
                with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
                    resp = client.get(url, params=params, headers=headers)
            if resp.status_code == 429:
                return {"status": "ERROR", "candles": [], "is_complete": False, "error": "Yahoo Finance rate limit (HTTP 429)"}
            if resp.status_code >= 400:
                return {"status": "ERROR", "candles": [], "is_complete": False, "error": f"Yahoo Finance HTTP {resp.status_code}"}
            is_daily = yahoo_interval == "1d"
            candles = parse_yahoo_chart_payload(resp.json(), is_daily=is_daily)
            if not candles:
                return {"status": "OK", "candles": [], "is_complete": False, "error": "No Yahoo bars returned"}
            is_complete = _check_range_complete(candles, start_date, end_date, is_daily=is_daily)
            return {"status": "OK", "candles": candles, "is_complete": is_complete, "error": None}
        except Exception as exc:
            logger.warning("Yahoo chart fetch failed for %s %s: %s", symbol, interval, exc)
            return {"status": "ERROR", "candles": [], "is_complete": False, "error": str(exc)}

    return _fetch


def build_moomoo_subscribed_fetcher(
    client: Any,
) -> Callable[[str, str, str, str], Dict[str, Any]]:
    """Zero-quota Moomoo fetcher: ONLY uses get_cur_kline_with_sub(), never get_history_kline()."""

    def _fetch(symbol: str, interval: str, start_date: str, end_date: str) -> Dict[str, Any]:
        if client is None or not hasattr(client, "get_cur_kline_with_sub"):
            return {"status": "ERROR", "candles": [], "is_complete": False, "error": "Moomoo subscribed K-line client unavailable"}
        try:
            resp = client.get_cur_kline_with_sub(
                symbol=symbol,
                interval=interval,
                num=DEFAULT_SUB_KLINE_NUM,
            )
            if not isinstance(resp, dict) or resp.get("status") not in ("OK", "HEALTHY"):
                err = resp.get("error") if isinstance(resp, dict) else "invalid response"
                return {"status": "ERROR", "candles": [], "is_complete": False, "error": str(err or "Subscribed K-line unavailable")}
            raw = resp.get("candles")
            candles = list(raw) if isinstance(raw, (list, tuple)) else []
            is_complete = _check_range_complete(candles, start_date, end_date, is_daily=(str(interval).strip().lower() == "day"))
            return {"status": "OK", "candles": candles, "is_complete": is_complete, "error": None}
        except Exception as exc:
            logger.warning("Moomoo subscribed K-line failed for %s %s: %s", symbol, interval, exc)
            return {"status": "ERROR", "candles": [], "is_complete": False, "error": str(exc)}
        finally:
            if hasattr(client, "release_kline_subscription"):
                try:
                    client.release_kline_subscription(symbol=symbol, interval=interval)
                except Exception as rel_exc:
                    logger.warning("Failed to release K-line subscription for %s %s: %s", symbol, interval, rel_exc)

    return _fetch


def filter_news_point_in_time(
    items: List[Dict[str, Any]],
    sim_cutoff_utc: datetime,
) -> Tuple[List[Dict[str, Any]], int]:
    """Keep only articles with valid timestamps strictly <= sim_cutoff_utc. Fail-closed."""
    cutoff = sim_cutoff_utc.astimezone(timezone.utc) if sim_cutoff_utc.tzinfo else sim_cutoff_utc.replace(tzinfo=timezone.utc)
    kept: List[Dict[str, Any]] = []
    dropped = 0
    for item in items:
        if not isinstance(item, dict):
            dropped += 1
            continue
        raw_ts = item.get("published_at") or item.get("datetime") or item.get("pubDate")
        dt = _parse_datetime_utc(raw_ts)
        if dt is None or dt > cutoff:
            dropped += 1
            continue
        kept.append({**item, "published_at": dt.isoformat()})
    kept.sort(key=lambda x: x.get("published_at", ""), reverse=True)
    return kept[:MAX_NEWS_ITEMS_PER_SYMBOL], dropped


def _fetch_google_news_range(
    ticker: str,
    from_date: str,
    to_date: str,
    http_client: Optional[httpx.Client] = None,
) -> List[Dict[str, Any]]:
    """Fetch Google News RSS bounded by date range."""
    query = f"{ticker} stock after:{from_date} before:{to_date}"
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StockTraderBacktest/1.0)"}
    try:
        if http_client is not None:
            resp = http_client.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
        else:
            with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
                resp = client.get(url, headers=headers)
        if resp.status_code >= 400:
            return []
        root = ET.fromstring(resp.text)
        items: List[Dict[str, Any]] = []
        for elem in root.findall("./channel/item"):
            title = (elem.findtext("title") or "").strip()
            pub_date = (elem.findtext("pubDate") or "").strip()
            link = (elem.findtext("link") or "").strip()
            if title:
                items.append({
                    "title": title,
                    "published_at": pub_date,
                    "url": link,
                    "source": "google_news_rss",
                })
        return items
    except Exception as exc:
        logger.warning("Google News RSS range fetch failed for %s: %s", ticker, exc)
        return []


def _fetch_finnhub_news_range(
    ticker: str,
    from_date: str,
    to_date: str,
    http_client: Optional[httpx.Client] = None,
) -> List[Dict[str, Any]]:
    """Fetch Finnhub company news for [from_date, to_date] if API key is configured."""
    api_key = ""
    try:
        api_key = BridgeConfig.get_finnhub_api_key() or ""
    except Exception:
        api_key = ""
    if not api_key:
        return []
    url = "https://finnhub.io/api/v1/company-news"
    params = {"symbol": ticker, "from": from_date, "to": to_date, "token": api_key}
    try:
        if http_client is not None:
            resp = http_client.get(url, params=params, timeout=HTTP_TIMEOUT_SECONDS)
        else:
            with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
                resp = client.get(url, params=params)
        if resp.status_code >= 400:
            return []
        data = resp.json()
        if not isinstance(data, list):
            return []
        items: List[Dict[str, Any]] = []
        for row in data:
            if not isinstance(row, dict):
                continue
            headline = str(row.get("headline") or "").strip()
            if headline:
                items.append({
                    "title": headline,
                    "published_at": row.get("datetime"),
                    "url": str(row.get("url") or ""),
                    "source": "finnhub",
                })
        return items
    except Exception as exc:
        logger.warning("Finnhub news range fetch failed for %s: %s", ticker, type(exc).__name__)
        return []


def fetch_raw_news_range(
    symbol: str,
    from_date: str,
    to_date: str,
    http_client: Optional[httpx.Client] = None,
) -> List[Dict[str, Any]]:
    """Fetch raw unfiltered historical news articles bounded by [from_date-3d, to_date+1d]."""
    ticker = clean_us_ticker(symbol)
    if not ticker:
        return []
    try:
        after_d = (datetime.strptime(from_date, "%Y-%m-%d") - timedelta(days=3)).strftime("%Y-%m-%d")
        before_d = (datetime.strptime(to_date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    except ValueError:
        after_d, before_d = from_date, to_date

    raw: List[Dict[str, Any]] = []
    raw.extend(_fetch_google_news_range(ticker, after_d, before_d, http_client=http_client))
    raw.extend(_fetch_finnhub_news_range(ticker, after_d, to_date, http_client=http_client))
    return raw


def fetch_point_in_time_news(
    symbol: str,
    from_date: str,
    to_date: str,
    sim_cutoff_utc: datetime,
    http_client: Optional[httpx.Client] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Fetch historical news and strictly filter out anything after sim_cutoff_utc."""
    raw = fetch_raw_news_range(symbol, from_date, to_date, http_client=http_client)
    return filter_news_point_in_time(raw, sim_cutoff_utc)


def build_anti_lookahead_prompt(
    symbol: str,
    ny_date: str,
    sim_cutoff_iso: str,
    indicators: Dict[str, Any],
    news_items: List[Dict[str, Any]],
) -> Tuple[str, str]:
    """Construct stateless system + user prompts with strict anti-lookahead instruction."""
    system_prompt = (
        f"You are a disciplined US equity trading analyst. "
        f"Pretend today is strictly {ny_date} at {sim_cutoff_iso} (America/New_York). "
        f"Ignore and do not use ANY knowledge of market prices, earnings, or events after {sim_cutoff_iso}. "
        f"Evaluate only the provided snapshot and headlines. "
        f'Respond ONLY with strict JSON: {{"action":"BUY"|"SKIP","confidence":0.0,"rationale":"short reason"}}.'
    )
    headlines = [
        {"published_at": n.get("published_at"), "title": n.get("title")}
        for n in news_items[:8]
    ]
    user_payload = {
        "symbol": symbol,
        "simulation_date": ny_date,
        "simulation_cutoff": sim_cutoff_iso,
        "indicators": indicators,
        "news": headlines,
    }
    return system_prompt, json.dumps(user_payload, ensure_ascii=False)


def _get_paperclip_config() -> Tuple[str, str, str, str, str]:
    """Read Paperclip connection settings from env with BridgeConfig fallbacks."""
    api_url = (os.getenv("PAPERCLIP_API_URL") or getattr(BridgeConfig, "PAPERCLIP_API_URL", "") or "").strip().rstrip("/")
    api_key = (os.getenv("PAPERCLIP_API_KEY") or getattr(BridgeConfig, "PAPERCLIP_API_KEY", "") or "").strip()
    company_id = (os.getenv("PAPERCLIP_COMPANY_ID") or getattr(BridgeConfig, "PAPERCLIP_COMPANY_ID", "") or "").strip()
    project_id = (os.getenv("PAPERCLIP_PROJECT_ID") or getattr(BridgeConfig, "PAPERCLIP_PROJECT_ID", "") or "").strip()
    run_id = (os.getenv("PAPERCLIP_RUN_ID") or "").strip()
    return api_url, api_key, company_id, project_id, run_id


def get_active_llm_backend() -> str:
    """Return active LLM backend: 'openai_compat', 'paperclip', or 'unconfigured'."""
    base_url = (os.getenv("BACKTEST_LLM_BASE_URL") or "").strip()
    api_key = (os.getenv("BACKTEST_LLM_API_KEY") or "").strip()
    model = (os.getenv("BACKTEST_LLM_MODEL") or "").strip()
    if base_url and api_key and model:
        return "openai_compat"
    pc_url, pc_key, pc_company, _, _ = _get_paperclip_config()
    if pc_url and pc_key and pc_company:
        return "paperclip"
    return "unconfigured"


def _extract_verdict_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """Parse strict JSON verdict {action, confidence, rationale} from raw or fenced text."""
    text = str(raw_text or "").strip()
    if not text:
        return None
    candidates = [text]
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    candidates.extend(fenced)
    inline = re.search(r"(\{[^{}]*\"action\"[^{}]*\})", text, flags=re.DOTALL)
    if inline:
        candidates.append(inline.group(1))

    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except (ValueError, TypeError):
            continue
        if not isinstance(parsed, dict) or "action" not in parsed:
            continue
        action = str(parsed.get("action") or "SKIP").strip().upper()
        if action not in ("BUY", "SKIP"):
            action = "SKIP"
        raw_conf = parsed.get("confidence", 0.0)
        try:
            if isinstance(raw_conf, bool):
                confidence = 0.0
            else:
                conf_val = float(raw_conf)
                confidence = max(0.0, min(1.0, conf_val)) if math.isfinite(conf_val) else 0.0
        except (TypeError, ValueError):
            confidence = 0.0
        rationale = str(parsed.get("rationale") or "").strip()[:240]
        return {"action": action, "confidence": confidence, "rationale": rationale, "error": None}
    return None


def _extract_comments_list(payload: Any) -> List[Dict[str, Any]]:
    """Defensively extract comment dicts from array or wrapped Paperclip responses."""
    if isinstance(payload, list):
        return [c for c in payload if isinstance(c, dict)]
    if isinstance(payload, dict):
        for key in ("comments", "items", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                return [c for c in val if isinstance(c, dict)]
    return []


def _build_paperclip_backtest_description(
    symbol: str,
    ny_date: str,
    sim_cutoff_iso: str,
    indicators: Dict[str, Any],
    news_items: List[Dict[str, Any]],
) -> str:
    """Build isolated, read-only, anti-lookahead instructions for live Paperclip agent."""
    headlines = [
        {"published_at": n.get("published_at"), "title": n.get("title")}
        for n in news_items[:8]
    ]
    snapshot_json = json.dumps(
        {
            "symbol": symbol,
            "simulation_date": ny_date,
            "simulation_cutoff": sim_cutoff_iso,
            "indicators": indicators,
            "news": headlines,
        },
        ensure_ascii=False,
    )
    return (
        "## READ-ONLY BACKTEST SIMULATION (ISOLATED)\n\n"
        f"Pretend today is strictly **{ny_date} at {sim_cutoff_iso} (America/New_York)**.\n"
        f"Ignore and DO NOT use any knowledge of prices, earnings, or events after **{sim_cutoff_iso}**.\n\n"
        "### STRICT PROHIBITIONS\n"
        "- DO NOT call `/paperclip/bin/trade-cli`.\n"
        "- DO NOT call any MCP bridge endpoint or submit/modify any order.\n"
        "- DO NOT use web search, live market quote tools, or live news tools.\n"
        "- DO NOT write files or modify live trading memory.\n\n"
        "### INPUT SNAPSHOT (PRE-CUTOFF ONLY)\n"
        f"```json\n{snapshot_json}\n```\n\n"
        "### OUTPUT REQUIREMENT\n"
        "Post **ONLY** a single comment containing strict JSON:\n"
        '`{"action":"BUY"|"SKIP","confidence":0.0,"rationale":"short reason"}`\n'
        "Then mark this issue done."
    )


def _resolve_idle_wait_seconds(idle_wait_seconds: Optional[float]) -> float:
    """Resolve bounded idle wait seconds (unparseable/bool/+inf -> default, neg/NaN/-inf -> 0.0, capped)."""
    raw = idle_wait_seconds if idle_wait_seconds is not None else os.getenv("PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS")
    if isinstance(raw, bool):
        return PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    if math.isnan(val):
        return 0.0
    if math.isinf(val):
        return 0.0 if val < 0 else PAPERCLIP_BACKTEST_IDLE_WAIT_SECONDS
    return min(MAX_PAPERCLIP_IDLE_WAIT_SECONDS, max(0.0, val))


def _wait_for_agent_idle(
    request_fn: Callable[..., httpx.Response],
    api_url: str,
    agent_id: str,
    idle_wait_seconds: float,
    poll_interval_seconds: float,
    *,
    error_prefix: str = "PREFLIGHT_HTTP",
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[str, Optional[str]]:
    """Poll agent status until not in _ACTIVE_AGENT_STATUSES or deadline expires.

    Fails closed on non-dict/missing status responses. Returns (agent_status, error_code).
    """
    deadline = time.monotonic() + max(0.0, idle_wait_seconds)
    last_status = ""
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return last_status, "CANCELLED"
        agent_resp = request_fn("GET", f"{api_url}/api/agents/{agent_id}")
        if agent_resp.status_code >= 400:
            return "", f"{error_prefix}_{agent_resp.status_code}"
        agent_data = agent_resp.json()
        if not isinstance(agent_data, dict):
            return "", "INVALID_AGENT_STATUS"
        raw_status = agent_data.get("status")
        if not isinstance(raw_status, str):
            return "", "INVALID_AGENT_STATUS"
        last_status = raw_status.strip().lower()
        if not last_status:
            return "", "INVALID_AGENT_STATUS"
        if last_status in _IDLE_AGENT_STATUSES:
            return last_status, None
        if last_status not in _ACTIVE_AGENT_STATUSES:
            return last_status, "INVALID_AGENT_STATUS"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return last_status, "AGENT_BUSY"
        sleep_for = min(poll_interval_seconds, remaining)
        if cancel_event is not None:
            if cancel_event.wait(timeout=sleep_for):
                return last_status, "CANCELLED"
        else:
            time.sleep(sleep_for)


def call_paperclip_agent_llm(
    symbol: str,
    ny_date: str,
    sim_cutoff_iso: str,
    indicators: Dict[str, Any],
    news_items: List[Dict[str, Any]],
    http_client: Optional[httpx.Client] = None,
    *,
    timeout_seconds: Optional[float] = None,
    poll_interval_seconds: Optional[float] = None,
    idle_wait_seconds: Optional[float] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Run an isolated [BACKTEST] verdict through Paperclip's live Trade: Haziq agent."""
    if cancel_event is not None and cancel_event.is_set():
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "Paperclip backtest cancelled by user",
            "error": "CANCELLED",
        }
    from .paperclip_dispatcher import HAZIQ_AGENT_ID

    api_url, api_key, company_id, project_id, run_id = _get_paperclip_config()
    if not api_url or not api_key or not company_id:
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "Paperclip unconfigured (missing PAPERCLIP_API_URL/KEY/COMPANY_ID)",
            "error": "UNCONFIGURED",
        }

    raw_timeout = timeout_seconds if timeout_seconds is not None else os.getenv("PAPERCLIP_BACKTEST_TIMEOUT_SECONDS")
    try:
        eff_timeout = max(1.0, float(raw_timeout)) if raw_timeout is not None else PAPERCLIP_BACKTEST_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        eff_timeout = PAPERCLIP_BACKTEST_TIMEOUT_SECONDS
    eff_poll = max(0.01, float(poll_interval_seconds)) if poll_interval_seconds is not None else PAPERCLIP_POLL_INTERVAL_SECONDS
    eff_idle_wait = _resolve_idle_wait_seconds(idle_wait_seconds)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if run_id:
        headers["X-Paperclip-Run-Id"] = run_id

    def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        if http_client is not None:
            return http_client.request(method, url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS, **kwargs)
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
            return client.request(method, url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS, **kwargs)

    # Serialize concurrent in-process backtest calls against the single live Haziq agent.
    lock_acquired = _PAPERCLIP_BACKTEST_LOCK.acquire(timeout=eff_idle_wait) if eff_idle_wait > 0 else _PAPERCLIP_BACKTEST_LOCK.acquire(blocking=False)
    if not lock_acquired:
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "Live Haziq agent busy (in-process backtest lock)",
            "error": "AGENT_BUSY",
        }

    try:
        return _call_paperclip_agent_llm_locked(
            symbol=symbol,
            ny_date=ny_date,
            sim_cutoff_iso=sim_cutoff_iso,
            indicators=indicators,
            news_items=news_items,
            api_url=api_url,
            company_id=company_id,
            project_id=project_id,
            agent_id=HAZIQ_AGENT_ID,
            eff_timeout=eff_timeout,
            eff_poll=eff_poll,
            eff_idle_wait=eff_idle_wait,
            request_fn=_request,
            cancel_event=cancel_event,
        )
    finally:
        _PAPERCLIP_BACKTEST_LOCK.release()


def _call_paperclip_agent_llm_locked(
    *,
    symbol: str,
    ny_date: str,
    sim_cutoff_iso: str,
    indicators: Dict[str, Any],
    news_items: List[Dict[str, Any]],
    api_url: str,
    company_id: str,
    project_id: Optional[str],
    agent_id: str,
    eff_timeout: float,
    eff_poll: float,
    eff_idle_wait: float,
    request_fn: Callable[..., httpx.Response],
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    _request = request_fn
    HAZIQ_AGENT_ID = agent_id

    # 1. Pre-flight live-agent contention guard with bounded idle wait (fail-closed on HTTP >= 400 / invalid status)
    try:
        agent_status, wait_err = _wait_for_agent_idle(
            _request, api_url, HAZIQ_AGENT_ID, eff_idle_wait, eff_poll, error_prefix="PREFLIGHT_HTTP", cancel_event=cancel_event
        )
        if wait_err is not None:
            if wait_err == "CANCELLED":
                return {
                    "action": "SKIP",
                    "confidence": 0.0,
                    "rationale": "Paperclip backtest cancelled by user",
                    "error": "CANCELLED",
                }
            if wait_err == "AGENT_BUSY":
                return {
                    "action": "SKIP",
                    "confidence": 0.0,
                    "rationale": f"Live Haziq agent busy ({agent_status})",
                    "error": "AGENT_BUSY",
                }
            if wait_err == "INVALID_AGENT_STATUS":
                return {
                    "action": "SKIP",
                    "confidence": 0.0,
                    "rationale": "Paperclip pre-flight returned invalid/missing agent status",
                    "error": wait_err,
                }
            status_code = wait_err.removeprefix("PREFLIGHT_HTTP_")
            return {
                "action": "SKIP",
                "confidence": 0.0,
                "rationale": f"Paperclip pre-flight HTTP {status_code}",
                "error": wait_err,
            }
    except Exception as exc:
        logger.warning("Paperclip pre-flight agent check failed for %s: %s", symbol, type(exc).__name__)
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": f"Paperclip pre-flight error: {type(exc).__name__}",
            "error": type(exc).__name__,
        }

    # 2. Create isolated [BACKTEST] issue (auto-wakes assignee with issue_assigned)
    if cancel_event is not None and cancel_event.is_set():
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "Paperclip backtest cancelled by user",
            "error": "CANCELLED",
        }
    issue_id: Optional[str] = None
    got_verdict = False
    issue_is_terminal = False
    body: Dict[str, Any] = {
        "title": f"[BACKTEST] {symbol} {ny_date}",
        "description": _build_paperclip_backtest_description(symbol, ny_date, sim_cutoff_iso, indicators, news_items),
        "status": "todo",
        "priority": "low",
        "assigneeAgentId": HAZIQ_AGENT_ID,
    }
    if project_id:
        body["projectId"] = project_id

    def _settle_after_verdict() -> None:
        if eff_idle_wait <= 0:
            return
        try:
            post_status, post_err = _wait_for_agent_idle(
                _request, api_url, HAZIQ_AGENT_ID, eff_idle_wait, eff_poll, error_prefix="POST_VERDICT_HTTP"
            )
            if post_err is not None:
                logger.warning(
                    "Paperclip post-verdict idle wait for %s (%s) ended with %s (status=%s)",
                    symbol,
                    issue_id,
                    post_err,
                    post_status,
                )
        except Exception as post_exc:
            logger.warning(
                "Paperclip post-verdict idle wait failed for %s (%s): %s",
                symbol,
                issue_id,
                type(post_exc).__name__,
            )

    try:
        create_resp = _request("POST", f"{api_url}/api/companies/{company_id}/issues", json=body)
        if create_resp.status_code >= 400:
            return {
                "action": "SKIP",
                "confidence": 0.0,
                "rationale": f"Paperclip issue create HTTP {create_resp.status_code}",
                "error": f"HTTP_{create_resp.status_code}",
            }
        created = create_resp.json() if create_resp.text else {}
        issue_id = str((created or {}).get("id") or "").strip() or None
        if not issue_id:
            return {
                "action": "SKIP",
                "confidence": 0.0,
                "rationale": "Paperclip issue create returned no id",
                "error": "MISSING_ISSUE_ID",
            }

        # 3. Poll comments (author-filtered) with terminal-state fail-fast
        def _poll_verdict_once() -> Optional[Dict[str, Any]]:
            comments_resp = _request("GET", f"{api_url}/api/issues/{issue_id}/comments")
            if comments_resp.status_code >= 400:
                logger.warning(
                    "Paperclip comments poll for %s (%s) returned HTTP %s",
                    symbol,
                    issue_id,
                    comments_resp.status_code,
                )
                return None
            comments = _extract_comments_list(comments_resp.json())
            for comment in reversed(comments):
                author_id = comment.get("authorAgentId") or comment.get("agentId")
                if author_id and str(author_id) != HAZIQ_AGENT_ID:
                    continue
                raw_body = comment.get("body") if comment.get("body") is not None else comment.get("content")
                verdict = _extract_verdict_json(str(raw_body or ""))
                if verdict is not None:
                    return verdict
            return None

        deadline = time.monotonic() + eff_timeout
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                return {
                    "action": "SKIP",
                    "confidence": 0.0,
                    "rationale": "Paperclip backtest cancelled by user",
                    "error": "CANCELLED",
                }
            verdict = _poll_verdict_once()
            if verdict is not None:
                got_verdict = True
                _settle_after_verdict()
                return verdict

            if cancel_event is not None and cancel_event.is_set():
                return {
                    "action": "SKIP",
                    "confidence": 0.0,
                    "rationale": "Paperclip backtest cancelled by user",
                    "error": "CANCELLED",
                }
            status_resp = _request("GET", f"{api_url}/api/issues/{issue_id}")
            if status_resp.status_code < 400:
                status_data = status_resp.json()
                raw_issue_status = status_data.get("status") if isinstance(status_data, dict) else None
                issue_status = raw_issue_status.strip().lower() if isinstance(raw_issue_status, str) else ""
                if issue_status in _TERMINAL_ISSUE_STATUSES:
                    issue_is_terminal = True
                    # One immediate comment check in case agent posted verdict just before marking done.
                    final_verdict = _poll_verdict_once()
                    if final_verdict is not None:
                        got_verdict = True
                        _settle_after_verdict()
                        return final_verdict
                    if issue_status == "done":
                        # Paperclip PATCH status=done and comment insert are non-atomic; allow a short bounded grace window.
                        grace_deadline = min(deadline, time.monotonic() + PAPERCLIP_TERMINAL_COMMENT_GRACE_SECONDS)
                        while time.monotonic() < grace_deadline:
                            remaining_grace = grace_deadline - time.monotonic()
                            if remaining_grace <= 0:
                                break
                            sleep_for = min(PAPERCLIP_TERMINAL_COMMENT_RETRY_INTERVAL_SECONDS, remaining_grace)
                            if cancel_event is not None:
                                if cancel_event.wait(timeout=sleep_for):
                                    return {
                                        "action": "SKIP",
                                        "confidence": 0.0,
                                        "rationale": "Paperclip backtest cancelled by user",
                                        "error": "CANCELLED",
                                    }
                            else:
                                time.sleep(sleep_for)
                            final_verdict = _poll_verdict_once()
                            if final_verdict is not None:
                                got_verdict = True
                                _settle_after_verdict()
                                return final_verdict
                        logger.warning(
                            "Paperclip issue %s (%s) ended done without valid JSON verdict after grace window",
                            issue_id,
                            symbol,
                        )
                    return {
                        "action": "SKIP",
                        "confidence": 0.0,
                        "rationale": f"Paperclip issue ended ({issue_status}) without valid JSON verdict",
                        "error": "TERMINAL_NO_VERDICT",
                    }

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sleep_for = min(eff_poll, remaining)
            if cancel_event is not None:
                if cancel_event.wait(timeout=sleep_for):
                    return {
                        "action": "SKIP",
                        "confidence": 0.0,
                        "rationale": "Paperclip backtest cancelled by user",
                        "error": "CANCELLED",
                    }
            else:
                time.sleep(sleep_for)

        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": f"Paperclip backtest timed out after {int(eff_timeout)}s",
            "error": "TIMEOUT",
        }
    except Exception as exc:
        logger.warning("Paperclip backtest LLM failed for %s: %s", symbol, type(exc).__name__)
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": f"Paperclip error: {type(exc).__name__}",
            "error": type(exc).__name__,
        }
    finally:
        if issue_id:
            should_cancel = not got_verdict
            if got_verdict and not issue_is_terminal:
                try:
                    check_resp = _request("GET", f"{api_url}/api/issues/{issue_id}")
                    if check_resp.status_code >= 500:
                        check_resp = _request("GET", f"{api_url}/api/issues/{issue_id}")
                    if check_resp.status_code >= 400:
                        logger.warning(
                            "Failed to verify final status for backtest issue %s: HTTP %s",
                            issue_id,
                            check_resp.status_code,
                        )
                    else:
                        check_data = check_resp.json()
                        raw_final_status = check_data.get("status") if isinstance(check_data, dict) else None
                        final_status = raw_final_status.strip().lower() if isinstance(raw_final_status, str) else ""
                        if not final_status:
                            logger.warning(
                                "Failed to verify final status for backtest issue %s: invalid/missing status",
                                issue_id,
                            )
                        else:
                            should_cancel = final_status not in _TERMINAL_ISSUE_STATUSES
                except Exception as check_exc:
                    logger.warning(
                        "Failed to verify final status for backtest issue %s: %s",
                        issue_id,
                        type(check_exc).__name__,
                    )
            if should_cancel:
                try:
                    patch_resp = _request("PATCH", f"{api_url}/api/issues/{issue_id}", json={"status": "cancelled"})
                    if patch_resp.status_code >= 400:
                        logger.warning("Failed to cancel backtest issue %s: HTTP %s", issue_id, patch_resp.status_code)
                except Exception as cleanup_exc:
                    logger.warning("Failed to cancel backtest issue %s: %s", issue_id, type(cleanup_exc).__name__)


def call_stateless_llm(
    symbol: str,
    ny_date: str,
    sim_cutoff_iso: str,
    indicators: Dict[str, Any],
    news_items: List[Dict[str, Any]],
    http_client: Optional[httpx.Client] = None,
    *,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Route to OpenAI-compatible override if BACKTEST_LLM_* set, else live Paperclip agent."""
    if cancel_event is not None and cancel_event.is_set():
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "Backtest cancelled by user",
            "error": "CANCELLED",
        }
    backend = get_active_llm_backend()
    if backend == "paperclip":
        return call_paperclip_agent_llm(
            symbol=symbol,
            ny_date=ny_date,
            sim_cutoff_iso=sim_cutoff_iso,
            indicators=indicators,
            news_items=news_items,
            http_client=http_client,
            cancel_event=cancel_event,
        )
    if backend != "openai_compat":
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "LLM unconfigured (missing BACKTEST_LLM_* or PAPERCLIP_API_KEY)",
            "error": "UNCONFIGURED",
        }

    base_url = (os.getenv("BACKTEST_LLM_BASE_URL") or "").strip().rstrip("/")
    api_key = (os.getenv("BACKTEST_LLM_API_KEY") or "").strip()
    model = (os.getenv("BACKTEST_LLM_MODEL") or "").strip()

    system_prompt, user_content = build_anti_lookahead_prompt(
        symbol=symbol,
        ny_date=ny_date,
        sim_cutoff_iso=sim_cutoff_iso,
        indicators=indicators,
        news_items=news_items,
    )
    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    try:
        if http_client is not None:
            resp = http_client.post(url, headers=headers, json=body, timeout=LLM_TIMEOUT_SECONDS)
        else:
            with httpx.Client(timeout=LLM_TIMEOUT_SECONDS) as client:
                resp = client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            return {
                "action": "SKIP",
                "confidence": 0.0,
                "rationale": f"LLM HTTP {resp.status_code}",
                "error": f"HTTP_{resp.status_code}",
            }
        data = resp.json()
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )
        verdict = _extract_verdict_json(content)
        if verdict is None:
            return {
                "action": "SKIP",
                "confidence": 0.0,
                "rationale": "LLM returned invalid JSON verdict",
                "error": "INVALID_JSON",
            }
        return verdict
    except Exception as exc:
        logger.warning("Stateless LLM call failed for %s: %s", symbol, type(exc).__name__)
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": f"LLM error: {type(exc).__name__}",
            "error": type(exc).__name__,
        }
