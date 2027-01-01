"""Unit and BVA tests for bridge.src.telegram_notifier and BridgeConfig.get_telegram_settings."""

from __future__ import annotations

import logging
import math
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

from bridge.src.config import BridgeConfig
from bridge.src.telegram_notifier import (
    _post_telegram_message,
    classify_trade_event,
    format_exit_reason,
    format_trade_message,
    notify_trade_order,
)


class TestClassifyTradeEvent(unittest.TestCase):
    def test_entry_orders(self) -> None:
        self.assertEqual(
            classify_trade_event(order_side="BUY", source="AGENT_PIPELINE", is_exit=False),
            "entry",
        )
        self.assertEqual(
            classify_trade_event(order_side="BUY", source="MANUAL_API", is_exit=False),
            "entry",
        )

    def test_exit_orders_and_sentinels(self) -> None:
        exit_reasons = [
            "EXIT_SENTINEL_STOP_LOSS",
            "EXIT_SENTINEL_CHANDELIER_TRAILING",
            "EXIT_SENTINEL_TP1",
            "EXIT_SENTINEL_FULL_TARGET",
            "EXIT_SENTINEL_DAY_TIME_EXIT",
            "EXIT_SENTINEL_SWING_VOLATILITY_SURGE",
            "AGENT_EARLY_EXIT",
            "MANUAL_LIQUIDATION",
            "STOP_LOSS",
            "TAKE_PROFIT",
            "Custom discretionary exit",
        ]
        for rsn in exit_reasons:
            with self.subTest(reason=rsn):
                self.assertEqual(
                    classify_trade_event(order_side="SELL", source=rsn, reason=rsn, is_exit=True),
                    "exit",
                )

    def test_short_cover_buy_classifies_as_exit(self) -> None:
        self.assertEqual(
            classify_trade_event(
                order_side="BUY",
                source="EXIT_SENTINEL_STOP_LOSS",
                reason="EXIT_SENTINEL_STOP_LOSS",
                is_exit=True,
            ),
            "exit",
        )
        self.assertEqual(
            classify_trade_event(
                order_side="BUY",
                source="MANUAL_LIQUIDATION",
                reason="MANUAL_LIQUIDATION",
                is_exit=False,
            ),
            "exit",
        )

    def test_broker_import_excluded(self) -> None:
        self.assertIsNone(
            classify_trade_event(order_side="BUY", source="BROKER_IMPORT", is_exit=False)
        )
        self.assertIsNone(
            classify_trade_event(order_side="SELL", source="broker_import", is_exit=True)
        )
        self.assertIsNone(
            classify_trade_event(order_side="SELL", reason="BROKER_IMPORT", is_exit=True)
        )


class TestFormatTradeMessage(unittest.TestCase):
    def test_entry_message_includes_all_details(self) -> None:
        ts = datetime(2026, 12, 31, 14, 30, 0, tzinfo=timezone.utc)
        msg = format_trade_message(
            event_type="entry",
            symbol="US.NVDA",
            order_side="BUY",
            quantity=10,
            price=135.5,
            stop_loss_price=131.0,
            take_profit_price=144.5,
            source="AGENT_PIPELINE",
            trading_mode="DAY",
            status="SUBMITTED",
            order_id="ORD-12345",
            timestamp=ts,
        )
        self.assertIn("[ENTRY] US.NVDA", msg)
        self.assertIn("Side: BUY", msg)
        self.assertIn("Qty: 10", msg)
        self.assertIn("Entry Price: $135.50", msg)
        self.assertIn("Stop Loss: $131.00", msg)
        self.assertIn("Take Profit: $144.50", msg)
        self.assertIn("Source: Agent Pipeline", msg)
        self.assertIn("Mode: DAY", msg)
        self.assertIn("Status: SUBMITTED", msg)
        self.assertIn("Order ID: ORD-12345", msg)
        self.assertIn("2026-12-31 22:30:00 MYT | 2026-12-31 09:30:00 NY", msg)

    def test_exit_message_includes_readable_reason(self) -> None:
        ts = datetime(2026, 12, 31, 15, 0, 0, tzinfo=timezone.utc)
        msg = format_trade_message(
            event_type="exit",
            symbol="US.AAPL",
            order_side="SELL",
            quantity=5,
            price=220.25,
            source="EXIT_SENTINEL_TP1",
            reason="EXIT_SENTINEL_TP1",
            trading_mode="SWING",
            status="FILLED",
            order_id="ORD-999",
            timestamp=ts,
        )
        self.assertIn("[EXIT] US.AAPL", msg)
        self.assertIn("Exit Price: $220.25", msg)
        self.assertIn("Reason: Take Profit (TP1)", msg)
        self.assertIn("Order ID: ORD-999", msg)

    def test_bva_invalid_numbers_and_bools(self) -> None:
        msg = format_trade_message(
            event_type="entry",
            symbol="US.MSFT",
            order_side="BUY",
            quantity=True,
            price=math.nan,
            stop_loss_price=-5.0,
            take_profit_price=math.inf,
            source="",
            trading_mode="",
            status="",
            order_id="",
        )
        self.assertIn("Qty: N/A", msg)
        self.assertIn("Entry Price: N/A", msg)
        self.assertNotIn("Stop Loss:", msg)
        self.assertNotIn("Take Profit:", msg)
        self.assertEqual(format_exit_reason(""), "Exit Order")
        self.assertEqual(format_exit_reason("EXIT_SENTINEL_CHANDELIER_TRAILING"), "Chandelier Trailing Stop")


class TestTelegramSettingsAndDispatch(unittest.TestCase):
    def test_db_override_and_env_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "screener_config.sqlite"
            with (
                patch.object(BridgeConfig, "SHARED_DATA_DIR", Path(tmp)),
                patch.object(BridgeConfig, "TELEGRAM_BOT_TOKEN", "env-token-123"),
                patch.object(BridgeConfig, "TELEGRAM_CHAT_ID", "99999"),
                patch.object(BridgeConfig, "TELEGRAM_ENABLED", True),
                patch.object(BridgeConfig, "TELEGRAM_NOTIFY_ENTRY", True),
                patch.object(BridgeConfig, "TELEGRAM_NOTIFY_EXIT", False),
            ):
                # DB missing -> env fallback
                env_cfg = BridgeConfig.get_telegram_settings()
                self.assertEqual(env_cfg["bot_token"], "env-token-123")
                self.assertEqual(env_cfg["chat_id"], "99999")
                self.assertTrue(env_cfg["enabled"])
                self.assertTrue(env_cfg["notify_entry"])
                self.assertFalse(env_cfg["notify_exit"])

                # DB override wins
                conn = sqlite3.connect(str(db_path))
                conn.execute(
                    """CREATE TABLE screener_config (
                        id INTEGER PRIMARY KEY,
                        telegram_bot_token TEXT,
                        telegram_chat_id TEXT,
                        telegram_enabled INTEGER,
                        telegram_notify_entry INTEGER,
                        telegram_notify_exit INTEGER
                    )"""
                )
                conn.execute(
                    "INSERT INTO screener_config VALUES (1, 'db-token-999', '-100555', 0, 0, 1)"
                )
                conn.commit()
                conn.close()

                db_cfg = BridgeConfig.get_telegram_settings()
                self.assertEqual(db_cfg["bot_token"], "db-token-999")
                self.assertEqual(db_cfg["chat_id"], "-100555")
                self.assertFalse(db_cfg["enabled"])
                self.assertFalse(db_cfg["notify_entry"])
                self.assertTrue(db_cfg["notify_exit"])

    def test_toggles_and_missing_creds(self) -> None:
        base_cfg = {
            "bot_token": "123:SECRET_TOKEN",
            "chat_id": "123456",
            "enabled": True,
            "notify_entry": True,
            "notify_exit": False,
        }
        with (
            patch.object(BridgeConfig, "get_telegram_settings", return_value=base_cfg),
            patch("bridge.src.telegram_notifier._post_telegram_message", return_value=True) as mock_post,
        ):
            self.assertTrue(
                notify_trade_order(
                    symbol="US.NVDA", order_side="BUY", quantity=2, price=100.0, async_send=False
                )
            )
            self.assertEqual(mock_post.call_count, 1)

            # Exit disabled -> skipped
            self.assertFalse(
                notify_trade_order(
                    symbol="US.NVDA", order_side="SELL", quantity=2, price=105.0, is_exit=True, async_send=False
                )
            )
            self.assertEqual(mock_post.call_count, 1)

            # BROKER_IMPORT -> skipped even when entry enabled
            self.assertFalse(
                notify_trade_order(
                    symbol="US.NVDA", order_side="BUY", quantity=2, price=100.0, source="BROKER_IMPORT", async_send=False
                )
            )
            self.assertEqual(mock_post.call_count, 1)

        # Master disabled -> skipped
        with (
            patch.object(BridgeConfig, "get_telegram_settings", return_value={**base_cfg, "enabled": False}),
            patch("bridge.src.telegram_notifier._post_telegram_message", return_value=True) as mock_post,
        ):
            self.assertFalse(
                notify_trade_order(
                    symbol="US.NVDA", order_side="BUY", quantity=1, price=10.0, async_send=False
                )
            )
            mock_post.assert_not_called()

        # Empty/whitespace token -> skipped
        with (
            patch.object(BridgeConfig, "get_telegram_settings", return_value={**base_cfg, "bot_token": "   "}),
            patch("bridge.src.telegram_notifier._post_telegram_message", return_value=True) as mock_post,
        ):
            self.assertFalse(
                notify_trade_order(
                    symbol="US.NVDA", order_side="BUY", quantity=1, price=10.0, async_send=False
                )
            )
            mock_post.assert_not_called()

    def test_error_logging_never_leaks_token(self) -> None:
        secret_token = "987654321:SUPER_SECRET_BOT_TOKEN_XYZ"
        mock_client_instance = MagicMock()
        mock_resp = MagicMock(status_code=401, content=b'{"ok":false,"description":"Unauthorized"}')
        mock_client_instance.post.return_value = mock_resp
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_client_instance
        mock_cm.__exit__.return_value = False

        with (
            patch("bridge.src.telegram_notifier.httpx.Client", return_value=mock_cm),
            self.assertLogs("bridge.src.telegram_notifier", level=logging.WARNING) as cm,
        ):
            ok = _post_telegram_message(secret_token, "12345", "hello")
            self.assertFalse(ok)
            joined = "\n".join(cm.output)
            self.assertNotIn(secret_token, joined)
            self.assertIn("HTTP 401", joined)

        # Timeout exception never leaks token
        mock_client_instance.post.side_effect = httpx.ReadTimeout(
            f"timed out calling https://api.telegram.org/bot{secret_token}/sendMessage"
        )
        with (
            patch("bridge.src.telegram_notifier.httpx.Client", return_value=mock_cm),
            self.assertLogs("bridge.src.telegram_notifier", level=logging.WARNING) as cm,
        ):
            ok = _post_telegram_message(secret_token, "12345", "hello")
            self.assertFalse(ok)
            joined = "\n".join(cm.output)
            self.assertNotIn(secret_token, joined)
            self.assertIn("timed out", joined)

    def test_real_httpx_transport_info_logs_never_leak_token(self) -> None:
        from bridge.src.persistent_logs import sanitize_log_text

        secret_token = "111222333:REAL_HTTPX_INFO_LOG_SECRET"
        captured_records: list[logging.LogRecord] = []

        class CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured_records.append(record)

        handler = CaptureHandler(level=logging.INFO)
        root_logger = logging.getLogger()
        prev_level = root_logger.level
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.INFO)
        try:
            def mock_handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

            real_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
            with patch("bridge.src.telegram_notifier.httpx.Client", return_value=real_client):
                ok = _post_telegram_message(secret_token, "12345", "real transport test")
            self.assertTrue(ok)
        finally:
            root_logger.removeHandler(handler)
            root_logger.setLevel(prev_level)

        combined = "\n".join(r.getMessage() for r in captured_records)
        self.assertNotIn(secret_token, combined)

        # Also verify persistent_logs.sanitize_log_text redacts /bot<TOKEN>/ URLs
        raw_line = f'HTTP Request: POST https://api.telegram.org/bot{secret_token}/sendMessage "HTTP/1.1 200 OK"'
        sanitized = sanitize_log_text(raw_line)
        self.assertNotIn(secret_token, sanitized)
        self.assertIn("/bot[REDACTED]/sendMessage", sanitized)


if __name__ == "__main__":
    unittest.main()
