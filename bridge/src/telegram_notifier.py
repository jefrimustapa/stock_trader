"""Non-blocking Telegram trade order notifier for Bridge L4.

Sends plain-text Entry and Exit notifications on a daemon thread so broker
order execution is never delayed or failed by Telegram outages. Bot tokens are
never logged or included in error messages.
"""

from __future__ import annotations

import logging
import math
import threading
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx

from .config import BridgeConfig

logger = logging.getLogger(__name__)
# Prevent httpx/httpcore INFO logs from recording request URLs containing the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

MYT_TZ = ZoneInfo("Asia/Kuala_Lumpur")
NY_TZ = ZoneInfo("America/New_York")
TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_TIMEOUT_SECONDS = 5.0

_EXIT_REASON_LABELS = {
    "EXIT_SENTINEL_STOP_LOSS": "Stop Loss",
    "EXIT_SENTINEL_CHANDELIER_TRAILING": "Chandelier Trailing Stop",
    "EXIT_SENTINEL_TP1": "Take Profit (TP1)",
    "EXIT_SENTINEL_FULL_TARGET": "Full Target",
    "EXIT_SENTINEL_DAY_TIME_EXIT": "Day Time Exit (EOD)",
    "EXIT_SENTINEL_SWING_VOLATILITY_SURGE": "Volatility Surge Stop",
    "AGENT_EARLY_EXIT": "Agent Early Exit",
    "MANUAL_LIQUIDATION": "Manual Liquidation",
    "STOP_LOSS": "Stop Loss",
    "TAKE_PROFIT": "Take Profit",
}

_SOURCE_LABELS = {
    "AGENT_PIPELINE": "Agent Pipeline",
    "EXIT_SENTINEL": "Exit Sentinel",
    "MANUAL_API": "Manual API",
    "TRADE_API": "Manual API",
}

_EXIT_SOURCE_CODES = frozenset({
    "AGENT_EARLY_EXIT",
    "MANUAL_LIQUIDATION",
    "STOP_LOSS",
    "TAKE_PROFIT",
})


def _safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _safe_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        if isinstance(val, float) and (not math.isfinite(val) or not val.is_integer()):
            return None
        return int(val)
    except (TypeError, ValueError):
        return None


def _format_price(val: Any) -> Optional[str]:
    num = _safe_float(val)
    if num is None or num <= 0.0:
        return None
    return f"${num:,.2f}"


def _format_timestamp(ts: Optional[datetime] = None) -> str:
    dt = ts if isinstance(ts, datetime) else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    myt_str = dt.astimezone(MYT_TZ).strftime("%Y-%m-%d %H:%M:%S MYT")
    ny_str = dt.astimezone(NY_TZ).strftime("%Y-%m-%d %H:%M:%S NY")
    return f"{myt_str} | {ny_str}"


def classify_trade_event(
    *,
    order_side: str,
    source: Optional[str] = None,
    reason: Optional[str] = None,
    is_exit: bool = False,
) -> Optional[str]:
    """Classify a trade order into 'entry', 'exit', or None (skip).

    Returns None for BROKER_IMPORT historical imports so they never alert.
    """
    src = str(source or "").strip().upper()
    rsn = str(reason or "").strip().upper()
    side = str(order_side or "").strip().upper()

    if src == "BROKER_IMPORT" or rsn == "BROKER_IMPORT":
        return None

    if is_exit:
        return "exit"

    if (
        src.startswith("EXIT_SENTINEL")
        or src in _EXIT_SOURCE_CODES
        or rsn.startswith("EXIT_SENTINEL")
        or rsn in _EXIT_SOURCE_CODES
    ):
        return "exit"

    if side == "SELL":
        return "exit"

    return "entry"


def format_exit_reason(reason: Optional[str]) -> str:
    """Convert internal exit source/reason codes into readable labels."""
    raw = str(reason or "").strip()
    if not raw:
        return "Exit Order"
    upper = raw.upper()
    if upper in _EXIT_REASON_LABELS:
        return _EXIT_REASON_LABELS[upper]
    cleaned = raw.replace("_", " ").strip()
    return cleaned[:120] if len(cleaned) > 120 else cleaned


def format_source_label(source: Optional[str]) -> str:
    """Convert internal source codes into readable labels."""
    raw = str(source or "").strip()
    if not raw:
        return "Unknown"
    upper = raw.upper()
    if upper in _SOURCE_LABELS:
        return _SOURCE_LABELS[upper]
    if upper in _EXIT_REASON_LABELS:
        return _EXIT_REASON_LABELS[upper]
    cleaned = raw.replace("_", " ").strip()
    return cleaned[:80] if len(cleaned) > 80 else cleaned


def format_trade_message(
    *,
    event_type: str,
    symbol: str,
    order_side: str,
    quantity: Any,
    price: Any,
    stop_loss_price: Any = None,
    take_profit_price: Any = None,
    source: Optional[str] = None,
    reason: Optional[str] = None,
    trading_mode: Optional[str] = None,
    status: Optional[str] = None,
    order_id: Optional[str] = None,
    timestamp: Optional[datetime] = None,
) -> str:
    """Build a plain-text Telegram message containing full order details."""
    sym = str(symbol or "UNKNOWN").strip().upper()[:24]
    side = str(order_side or "").strip().upper()[:16] or "N/A"
    qty = _safe_int(quantity)
    qty_text = f"{qty:,}" if qty is not None and qty > 0 else "N/A"
    price_text = _format_price(price) or "N/A"
    mode_text = str(trading_mode or "N/A").strip().upper()[:16] or "N/A"
    status_text = str(status or "SUBMITTED").strip().upper()[:32] or "SUBMITTED"
    oid_text = str(order_id or "N/A").strip()[:64] or "N/A"
    time_text = _format_timestamp(timestamp)

    if event_type == "exit":
        reason_text = format_exit_reason(reason or source)
        lines = [
            f"[EXIT] {sym}",
            f"Side: {side}",
            f"Qty: {qty_text}",
            f"Exit Price: {price_text}",
            f"Reason: {reason_text}",
            f"Source: {format_source_label(source or reason)}",
            f"Mode: {mode_text}",
            f"Status: {status_text}",
            f"Order ID: {oid_text}",
            f"Time: {time_text}",
        ]
        return "\n".join(lines)

    sl_text = _format_price(stop_loss_price)
    tp_text = _format_price(take_profit_price)
    lines = [
        f"[ENTRY] {sym}",
        f"Side: {side}",
        f"Qty: {qty_text}",
        f"Entry Price: {price_text}",
    ]
    if sl_text:
        lines.append(f"Stop Loss: {sl_text}")
    if tp_text:
        lines.append(f"Take Profit: {tp_text}")
    lines.extend([
        f"Source: {format_source_label(source)}",
        f"Mode: {mode_text}",
        f"Status: {status_text}",
        f"Order ID: {oid_text}",
        f"Time: {time_text}",
    ])
    return "\n".join(lines)


def _post_telegram_message(token: str, chat_id: str, text: str) -> bool:
    """Send a Telegram message synchronously. Never logs token or raw URL."""
    url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    try:
        with httpx.Client(timeout=TELEGRAM_TIMEOUT_SECONDS) as client:
            resp = client.post(url, json=payload)
        if resp.status_code != 200:
            logger.warning(
                "Telegram alert failed with HTTP %d (token redacted).",
                resp.status_code,
            )
            return False
        data = resp.json() if resp.content else {}
        if not isinstance(data, dict) or not data.get("ok"):
            err_code = data.get("error_code") if isinstance(data, dict) else None
            logger.warning(
                "Telegram API returned ok=false (error_code=%s, token redacted).",
                err_code,
            )
            return False
        return True
    except httpx.TimeoutException:
        logger.warning("Telegram alert timed out after %.1fs (token redacted).", TELEGRAM_TIMEOUT_SECONDS)
        return False
    except httpx.HTTPError as exc:
        logger.warning(
            "Telegram alert HTTP transport error: %s (token redacted).",
            type(exc).__name__,
        )
        return False
    except Exception as exc:
        logger.warning(
            "Telegram alert unexpected error: %s (token redacted).",
            type(exc).__name__,
        )
        return False


def notify_trade_order(
    *,
    symbol: str,
    order_side: str,
    quantity: Any,
    price: Any,
    stop_loss_price: Any = None,
    take_profit_price: Any = None,
    source: Optional[str] = None,
    reason: Optional[str] = None,
    trading_mode: Optional[str] = None,
    status: Optional[str] = None,
    order_id: Optional[str] = None,
    is_exit: bool = False,
    timestamp: Optional[datetime] = None,
    async_send: bool = True,
) -> bool:
    """Dispatch a Telegram alert for an accepted Entry or Exit order.

    Returns True when a notification was sent (sync) or scheduled (async),
    False when skipped due to config, toggle, or missing credentials.
    Never raises exceptions into trading execution paths.
    """
    try:
        event_type = classify_trade_event(
            order_side=order_side,
            source=source,
            reason=reason,
            is_exit=is_exit,
        )
        if event_type is None:
            return False

        settings = BridgeConfig.get_telegram_settings()
        if not settings.get("enabled"):
            return False

        if event_type == "entry" and not settings.get("notify_entry", True):
            return False
        if event_type == "exit" and not settings.get("notify_exit", True):
            return False

        token = str(settings.get("bot_token") or "").strip()
        chat_id = str(settings.get("chat_id") or "").strip()
        if not token or not chat_id:
            logger.warning(
                "Telegram alerts enabled but bot_token or chat_id is missing; skipping %s alert for %s.",
                event_type,
                symbol,
            )
            return False

        text = format_trade_message(
            event_type=event_type,
            symbol=symbol,
            order_side=order_side,
            quantity=quantity,
            price=price,
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
            source=source,
            reason=reason,
            trading_mode=trading_mode,
            status=status,
            order_id=order_id,
            timestamp=timestamp,
        )

        if not async_send:
            return _post_telegram_message(token, chat_id, text)

        thread = threading.Thread(
            target=_post_telegram_message,
            args=(token, chat_id, text),
            name="telegram-notifier",
            daemon=True,
        )
        thread.start()
        return True
    except Exception as exc:
        logger.warning(
            "Failed to dispatch Telegram alert for %s: %s (token redacted).",
            symbol,
            type(exc).__name__,
        )
        return False
