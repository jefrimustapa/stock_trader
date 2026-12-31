"""
Persistent Rotating Log Storage for Bridge L4 (`stock_mcp_bridge`).
Writes secret-sanitized UTC RFC3339 log lines to `shared_data/logs/bridge.log`
so "All Time" logs survive Docker container recreations.
"""

import logging
import os
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import BridgeConfig

logger = logging.getLogger(__name__)

_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_LEADING_RFC3339_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s+")
_STDERR_LEVEL_PREFIX_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}T\S+Z\s+)?\[(?:WARNING|WARN|ERROR|CRITICAL)\]",
    re.IGNORECASE,
)


def sanitize_log_text(text: str) -> str:
    """
    Sanitizes sensitive tokens, passwords, and keys from raw log text.
    Replaces credentials with [REDACTED] markers.
    """
    if not text:
        return ""

    # 1. Direct environment secrets replacement
    env_secrets = [
        BridgeConfig.BRIDGE_SERVICE_TOKEN,
        BridgeConfig.PAPERCLIP_BRIDGE_SECRET,
        BridgeConfig.PAPERCLIP_API_KEY,
        BridgeConfig.TELEGRAM_BOT_TOKEN,
        os.getenv("PERSONAL_GITHUB_PAT", ""),
        os.getenv("FORWARD_AUTH_SECRET", ""),
        os.getenv("MOOMOO_LOGIN_PWD_MD5", ""),
        os.getenv("MOOMOO_LOGIN_ACCOUNT", ""),
    ]
    for s in env_secrets:
        if s and len(s) >= 4:
            text = text.replace(s, "[REDACTED_SECRET]")

    # 2. Bearer tokens
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9_\-\.]{8,}", r"\1[REDACTED_TOKEN]", text)

    # 3. JWT string patterns (eyJ...)
    text = re.sub(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]*", "[REDACTED_JWT]", text)

    # 4. JSON password / secret fields
    text = re.sub(
        r'(?i)("?(?:password|pwd|secret|api_key|token|pat|auth_token)"?\s*[:=]\s*["\'])(?:(?!\1).)+?(["\'])',
        r"\1[REDACTED]\2",
        text,
    )

    # 5. Key-value credentials (e.g. password=XYZ)
    text = re.sub(r"(?i)(password|pwd|token|secret|pat)=[^&\s]+", r"\1=[REDACTED]", text)

    # 6. Telegram Bot API URL tokens (e.g. /bot123456:SECRET/sendMessage)
    text = re.sub(r"(/bot)[^/\s?]+", r"\1[REDACTED]", text)

    # Strip ANSI escape codes
    text = _ANSI_ESCAPE_RE.sub("", text)

    return text


class UTCRFC3339Formatter(logging.Formatter):
    """Formats log records with leading UTC RFC3339 timestamps for compatibility with logs API."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s [%(levelname)s] [BridgeL4] %(message)s")

    def formatTime(self, record: logging.LogRecord, datefmt: Optional[str] = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class SanitizingRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that redacts secrets before persisting each log record to disk."""

    def format(self, record: logging.LogRecord) -> str:
        return sanitize_log_text(super().format(record))


def detect_stream_from_line(line: str) -> str:
    """Derives stdout/stderr stream label from the leading log level tag."""
    if _STDERR_LEVEL_PREFIX_RE.match(line):
        return "stderr"
    return "stdout"


def read_persistent_log_records(
    log_file: Optional[Path] = None,
    backup_count: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Reads rotated persistent log files from oldest backup to active file.
    Folds non-timestamped continuation lines (e.g., tracebacks) into the preceding record.
    Handles concurrent rollover safely by skipping missing backup files.
    """
    target_file = Path(log_file) if log_file is not None else BridgeConfig.BRIDGE_LOG_FILE
    if backup_count is not None and not isinstance(backup_count, bool):
        max_backups = int(backup_count)
    else:
        max_backups = BridgeConfig.BRIDGE_LOG_BACKUP_COUNT

    candidates: List[Path] = [
        target_file.parent / f"{target_file.name}.{idx}"
        for idx in range(max(0, max_backups), 0, -1)
    ]
    candidates.append(target_file)

    records: List[Dict[str, Any]] = []
    for path in candidates:
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    line = raw_line.rstrip("\r\n")
                    if not line:
                        continue
                    if _LEADING_RFC3339_RE.match(line):
                        records.append({
                            "stream": detect_stream_from_line(line),
                            "raw": line,
                        })
                    elif records:
                        # Fold multiline traceback / continuation line into preceding record
                        records[-1]["raw"] = f"{records[-1]['raw']}\n{line}"
                    else:
                        records.append({
                            "stream": detect_stream_from_line(line),
                            "raw": line,
                        })
        except FileNotFoundError:
            # Backup rotated away mid-read; skip cleanly.
            continue
    return records
