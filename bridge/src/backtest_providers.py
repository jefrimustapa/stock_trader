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
DEFAULT_SUB_KLINE_NUM = 1000
MAX_NEWS_ITEMS_PER_SYMBOL = 15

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


def fetch_point_in_time_news(
    symbol: str,
    from_date: str,
    to_date: str,
    sim_cutoff_utc: datetime,
    http_client: Optional[httpx.Client] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Fetch historical news and strictly filter out anything after sim_cutoff_utc."""
    ticker = clean_us_ticker(symbol)
    if not ticker:
        return [], 0
    try:
        after_d = (datetime.strptime(from_date, "%Y-%m-%d") - timedelta(days=3)).strftime("%Y-%m-%d")
        before_d = (datetime.strptime(to_date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    except ValueError:
        after_d, before_d = from_date, to_date

    raw: List[Dict[str, Any]] = []
    raw.extend(_fetch_google_news_range(ticker, after_d, before_d, http_client=http_client))
    raw.extend(_fetch_finnhub_news_range(ticker, after_d, to_date, http_client=http_client))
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


def call_stateless_llm(
    symbol: str,
    ny_date: str,
    sim_cutoff_iso: str,
    indicators: Dict[str, Any],
    news_items: List[Dict[str, Any]],
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """Call stateless OpenAI-compatible chat completions endpoint. Fails closed if unconfigured."""
    base_url = (os.getenv("BACKTEST_LLM_BASE_URL") or "").strip().rstrip("/")
    api_key = (os.getenv("BACKTEST_LLM_API_KEY") or "").strip()
    model = (os.getenv("BACKTEST_LLM_MODEL") or "").strip()

    if not base_url or not api_key or not model:
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": "LLM unconfigured (missing BACKTEST_LLM_BASE_URL/API_KEY/MODEL)",
            "error": "UNCONFIGURED",
        }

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
        # Strip optional markdown code fences
        if content.startswith("```"):
            content = content.strip("`").strip()
            if content.lower().startswith("json"):
                content = content[4:].strip()
        parsed = json.loads(content)
        action = str(parsed.get("action") or "SKIP").strip().upper()
        if action not in ("BUY", "SKIP"):
            action = "SKIP"
        conf_raw = parsed.get("confidence", 0.0)
        try:
            confidence = max(0.0, min(1.0, float(conf_raw)))
        except (TypeError, ValueError):
            confidence = 0.0
        rationale = str(parsed.get("rationale") or "").strip()[:240]
        return {"action": action, "confidence": confidence, "rationale": rationale, "error": None}
    except Exception as exc:
        logger.warning("Stateless LLM call failed for %s: %s", symbol, exc)
        return {
            "action": "SKIP",
            "confidence": 0.0,
            "rationale": f"LLM error: {type(exc).__name__}",
            "error": type(exc).__name__,
        }
