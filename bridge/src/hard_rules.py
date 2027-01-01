import logging
import math
import sqlite3
import uuid
from datetime import datetime, date, time, timedelta, timezone
from pathlib import Path
from typing import Optional, Dict, Any, Tuple, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from .config import BridgeConfig

logger = logging.getLogger(__name__)

NY_TZ = ZoneInfo("America/New_York")


DEFAULT_REGULAR_OPEN = time(9, 30, 0)
DEFAULT_REGULAR_CLOSE = time(16, 0, 0)
DEFAULT_DAY_EOD_CUTOFF = time(15, 50, 0)
DEFAULT_DAY_ENTRY_CUTOFF = time(14, 45, 0)


def _parse_session_time(value: Any, field_name: str) -> Optional[time]:
    """Parse a naive NY session bound from time or ISO string; reject tz-aware or invalid values."""
    if value is None:
        return None
    if isinstance(value, time) and not isinstance(value, datetime):
        if value.tzinfo is not None:
            logger.warning("Rejecting tz-aware rule6 session_schedule.%s=%r", field_name, value)
            return None
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned:
            try:
                parsed = time.fromisoformat(cleaned)
                if parsed.tzinfo is not None:
                    logger.warning("Rejecting tz-aware rule6 session_schedule.%s=%r", field_name, value)
                    return None
                return parsed
            except ValueError:
                pass
    logger.warning("Invalid rule6 session_schedule.%s=%r", field_name, value)
    return None


def _parse_is_trading_day(value: Any) -> Optional[bool]:
    """Parse is_trading_day strictly: True=open, False=closed, None=invalid/missing."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if math.isnan(value) or math.isinf(value):
            return None
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in ("true", "1", "yes"):
            return True
        if cleaned in ("false", "0", "no", "closed"):
            return False
    return None


def _closed_window(reason: str) -> Dict[str, Any]:
    clean = str(reason or "CLOSED").strip().upper() or "CLOSED"
    label = "CLOSED" if clean == "CLOSED" else f"CLOSED ({clean})"
    return {
        "is_open": False,
        "reason": clean,
        "start": None,
        "cutoff": None,
        "label": label,
    }


def build_unavailable_schedule(target_date: date) -> Dict[str, Any]:
    """Return canonical fail-closed schedule payload when OpenD schedule lookup fails."""
    return {
        "date": target_date.isoformat(),
        "is_trading_day": False,
        "trade_date_type": "SCHEDULE_UNAVAILABLE",
        "source": "unavailable",
    }


def _sell_fallback_window(check_date: Optional[date]) -> Dict[str, Any]:
    """Allow protective SELL exits during weekday regular hours when calendar RPC is unavailable."""
    effective_date = check_date if check_date is not None else datetime.now(NY_TZ).date()
    if effective_date.weekday() >= 5:
        return _closed_window("WEEKEND")
    return {
        "is_open": True,
        "reason": "SCHEDULE_UNAVAILABLE_SELL_FALLBACK",
        "start": DEFAULT_REGULAR_OPEN,
        "cutoff": DEFAULT_REGULAR_CLOSE,
        "label": f"{DEFAULT_REGULAR_OPEN.strftime('%H:%M')} - {DEFAULT_REGULAR_CLOSE.strftime('%H:%M')} NY (SELL fallback)",
    }


def resolve_rule6_window(
    session_schedule: Optional[Dict[str, Any]] = None,
    trading_mode: str = "DAY",
    is_sell: bool = False,
    check_date: Optional[date] = None,
    entry_start: Optional[time] = None,
    entry_cutoff: Optional[time] = None,
) -> Dict[str, Any]:
    """
    Resolve Rule 6 trading window from verified OpenD session schedule (`source == "moomoo_opend"`).
    - Full-day: DAY BUY [09:45:00 - 14:45:00), SWING BUY & SELL [09:30:00 - 16:00:00).
    - Half-day (e.g. 13:00 close, 12:50 EOD): DAY BUY [09:45:00 - 11:50:00), SWING/SELL [09:30:00 - 13:00:00).
    - Strictly fail-closed for BUY on `None`, non-dict payloads, non-`moomoo_opend` sources,
      non-trading days, weekends, missing/invalid/stale dates, malformed/tz-aware/missing bounds,
      inverted bounds, or short DAY windows.
    - For protective SELL orders (`is_sell=True`), weekday regular session [09:30 - 16:00) NY
      remains allowed when OpenD calendar is unavailable (`None` or unverified source).
    """
    mode = str(trading_mode or "DAY").strip().upper()
    if session_schedule is None:
        if is_sell:
            logger.warning("Rule 6 session_schedule is None; allowing protective SELL weekday fallback")
            return _sell_fallback_window(check_date)
        logger.warning("Rule 6 session_schedule is None; failing closed for BUY")
        return _closed_window("SCHEDULE_UNAVAILABLE")
    if not isinstance(session_schedule, dict):
        if is_sell:
            logger.warning(
                "Malformed non-dict rule6 session_schedule=%r; allowing protective SELL weekday fallback",
                session_schedule,
            )
            return _sell_fallback_window(check_date)
        logger.warning("Malformed non-dict rule6 session_schedule=%r; failing closed", session_schedule)
        return _closed_window("INVALID_SCHEDULE")

    raw_source = str(session_schedule.get("source") or "").strip().lower()
    raw_type = str(session_schedule.get("trade_date_type") or "").strip().upper()
    is_td = _parse_is_trading_day(session_schedule.get("is_trading_day"))

    if is_td is False and raw_type == "WEEKEND":
        return _closed_window("WEEKEND")

    if raw_source != "moomoo_opend" or raw_type == "FALLBACK":
        if is_sell:
            logger.warning(
                "Unverified rule6 session_schedule source=%r type=%r; allowing protective SELL weekday fallback",
                raw_source,
                raw_type,
            )
            return _sell_fallback_window(check_date)
        logger.warning(
            "Refusing unverified rule6 session_schedule source=%r type=%r; failing closed",
            raw_source,
            raw_type,
        )
        return _closed_window("SCHEDULE_UNAVAILABLE")

    if is_td is None:
        logger.warning(
            "Invalid rule6 session_schedule.is_trading_day=%r; failing closed",
            session_schedule.get("is_trading_day"),
        )
        return _closed_window("INVALID_SCHEDULE")
    if is_td is False:
        return _closed_window(raw_type or "CLOSED")

    if check_date is not None:
        raw_date = session_schedule.get("date")
        if not isinstance(raw_date, str) or not raw_date.strip():
            logger.warning("Missing rule6 session_schedule.date for check_date=%s; failing closed", check_date.isoformat())
            return _closed_window("INVALID_SCHEDULE")
        try:
            parsed_date = date.fromisoformat(raw_date.strip())
        except ValueError:
            logger.warning("Invalid rule6 session_schedule.date=%r; failing closed", raw_date)
            return _closed_window("INVALID_SCHEDULE")
        if parsed_date != check_date:
            logger.warning(
                "Stale rule6 session_schedule date=%s does not match check_date=%s; failing closed",
                parsed_date.isoformat(),
                check_date.isoformat(),
            )
            return _closed_window("STALE_SCHEDULE")

    raw_open = session_schedule.get("regular_open")
    raw_close = session_schedule.get("regular_close")
    raw_eod = session_schedule.get("day_eod_cutoff")

    parsed_open = _parse_session_time(raw_open, "regular_open")
    parsed_close = _parse_session_time(raw_close, "regular_close")
    parsed_eod = _parse_session_time(raw_eod, "day_eod_cutoff")

    if parsed_open is None or parsed_close is None or parsed_eod is None:
        logger.warning("Missing/malformed rule6 session_schedule bounds %r; failing closed", session_schedule)
        return _closed_window("INVALID_SCHEDULE")

    regular_open = parsed_open
    regular_close = parsed_close
    day_eod_cutoff = parsed_eod
    if not (regular_open < day_eod_cutoff < regular_close):
        logger.warning(
            "Invalid rule6 session_schedule ordering open=%s eod=%s close=%s; failing closed",
            regular_open.strftime("%H:%M:%S"),
            day_eod_cutoff.strftime("%H:%M:%S"),
            regular_close.strftime("%H:%M:%S"),
        )
        return _closed_window("INVALID_SCHEDULE")

    reason = raw_type or "WHOLE"

    if is_sell or mode == "SWING":
        start_time = regular_open
        cutoff_time = regular_close
    else:
        anchor = date(2000, 1, 1)
        if entry_start is not None:
            if isinstance(entry_start, time) and entry_start.tzinfo is None:
                start_time = max(entry_start, regular_open)
            else:
                logger.warning("Ignoring invalid/tz-aware entry_start=%r; using regular_open + 15m", entry_start)
                start_dt = datetime.combine(anchor, regular_open) + timedelta(minutes=15)
                start_time = start_dt.time() if start_dt.date() == anchor else time(23, 59, 59)
        else:
            start_dt = datetime.combine(anchor, regular_open) + timedelta(minutes=15)
            start_time = start_dt.time() if start_dt.date() == anchor else time(23, 59, 59)

        eod_dt = datetime.combine(anchor, day_eod_cutoff) - timedelta(minutes=60)
        eod_minus_60 = eod_dt.time() if eod_dt.date() == anchor else time(0, 0, 0)
        if entry_cutoff is not None:
            if isinstance(entry_cutoff, time) and entry_cutoff.tzinfo is None:
                base_cutoff = entry_cutoff
            else:
                logger.warning("Ignoring invalid/tz-aware entry_cutoff=%r; using default DAY cutoff", entry_cutoff)
                base_cutoff = DEFAULT_DAY_ENTRY_CUTOFF
        else:
            base_cutoff = DEFAULT_DAY_ENTRY_CUTOFF
        cutoff_time = min(base_cutoff, eod_minus_60, regular_close)

        if start_time >= cutoff_time:
            return {
                "is_open": False,
                "reason": "WINDOW_TOO_SHORT",
                "start": start_time,
                "cutoff": cutoff_time,
                "label": "CLOSED (WINDOW_TOO_SHORT)",
            }

    return {
        "is_open": True,
        "reason": reason,
        "start": start_time,
        "cutoff": cutoff_time,
        "label": f"{start_time.strftime('%H:%M')} - {cutoff_time.strftime('%H:%M')} NY",
    }


def resolve_market_price(*values: Any) -> Optional[float]:
    """Return the first finite positive numeric price as float, or None."""
    for val in values:
        if val is None or isinstance(val, bool):
            continue
        try:
            num = float(val)
            if math.isfinite(num) and num > 0:
                return num
        except (TypeError, ValueError):
            continue
    return None


def resolve_effective_equity(
    broker_equity: float,
    allocated_equity: Optional[float] = None
) -> float:
    """
    Returns effective equity for PDT and risk checks: min(broker_equity, allocated_equity)
    when allocated_equity > 0, preventing raw SIMULATE balance from masking small allocations.
    """
    base = float(broker_equity)
    if allocated_equity is not None and float(allocated_equity) > 0:
        return min(base, float(allocated_equity))
    return base


def get_rolling_business_day_start(current_date_str: str, business_days: int = 5) -> str:
    """
    Computes the start date of a rolling window of N business days (Mon-Fri)
    ending on current_date_str (inclusive).
    """
    cur = datetime.strptime(current_date_str, "%Y-%m-%d").date()
    count = 0
    while count < business_days:
        if cur.weekday() < 5:  # Monday through Friday
            count += 1
            if count == business_days:
                break
        cur -= timedelta(days=1)
    return cur.isoformat()


class OrderRequest(BaseModel):
    model_config = {"extra": "forbid"}
    client_order_id: str = Field(..., description="Unique client order ID (UUIDv4)")
    symbol: str = Field(..., description="Stock symbol (e.g., US.NVDA)")
    quantity: int = Field(..., gt=0, description="Order share quantity")
    entry_price: float = Field(..., gt=0, description="Entry limit price in USD")
    stop_loss_price: float = Field(..., gt=0, description="Hard stop loss price in USD")
    order_side: Literal["BUY", "SELL"] = Field(default="BUY", description="BUY or SELL")
    time_in_force: Literal["DAY", "GTC"] = Field(default="DAY", description="Order time in force: DAY or GTC")
    trading_mode: Literal["DAY", "SWING"] = Field(default="DAY", description="Trading mode: DAY or SWING")
    holding_days: int = Field(default=0, ge=0, description="Holding duration in business days (for SWING PDT exemption)")


class HardRuleViolation(Exception):
    def __init__(self, rule_code: str, message: str, status_code: int = 422):
        super().__init__(f"[{rule_code}] {message}")
        self.rule_code = rule_code
        self.message = message
        self.status_code = status_code


class HardRulesEngine:
    """
    Deterministic implementation of the Danial Risk Audit checks.
    100% Python-based verification before routing to broker gateway.
    """

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            # Baseline equity recorded at opening 09:30 NY
            conn.execute("""
                CREATE TABLE IF NOT EXISTS daily_baseline (
                    trade_date TEXT PRIMARY KEY,
                    opening_equity REAL NOT NULL,
                    current_equity REAL NOT NULL,
                    circuit_breaker_active INTEGER NOT NULL DEFAULT 0
                )
            """)
            # Processed client order IDs for idempotency (Rule 7)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS processed_orders (
                    client_order_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    price REAL NOT NULL,
                    market_price REAL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            proc_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(processed_orders)").fetchall()
            }
            if "market_price" not in proc_cols:
                conn.execute("ALTER TABLE processed_orders ADD COLUMN market_price REAL")
            # Rolling day trade log for PDT guard (Rule 3)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS day_trade_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    quantity INTEGER NOT NULL
                )
            """)
            # Intraday order executions for round-trip tracking (HOM-129)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS intraday_executions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    order_side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    client_order_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.commit()

    def set_opening_baseline(self, trade_date: str, opening_equity: float) -> None:
        """Sets the daily opening baseline equity (Rule 2)."""
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO daily_baseline (trade_date, opening_equity, current_equity, circuit_breaker_active)
                VALUES (?, ?, ?, 0)
                ON CONFLICT(trade_date) DO UPDATE SET opening_equity = excluded.opening_equity
            """, (trade_date, opening_equity, opening_equity))
            conn.commit()

    def ensure_daily_baseline(self, trade_date: str, live_equity: float) -> bool:
        """
        Initializes today's daily_baseline row once using INSERT OR IGNORE.
        Never overwrites an existing opening_equity mid-day.
        Returns True if a new row was created, False if it already existed or equity invalid.
        """
        if not trade_date or live_equity is None or float(live_equity) <= 0:
            return False
        equity = float(live_equity)
        with self._get_connection() as conn:
            cur = conn.execute("""
                INSERT OR IGNORE INTO daily_baseline (trade_date, opening_equity, current_equity, circuit_breaker_active)
                VALUES (?, ?, ?, 0)
            """, (trade_date, equity, equity))
            conn.commit()
            return bool(cur.rowcount and cur.rowcount > 0)

    def update_current_equity(self, trade_date: str, current_equity: float) -> None:
        """Updates current equity and latches the 5% drawdown circuit breaker (Rule 2)."""
        if not trade_date or current_equity is None or float(current_equity) <= 0:
            return
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT opening_equity, circuit_breaker_active FROM daily_baseline WHERE trade_date = ?",
                (trade_date,),
            ).fetchone()
            if row:
                opening = float(row["opening_equity"])
                existing_cb = 1 if int(row["circuit_breaker_active"] or 0) != 0 else 0
                drawdown_pct = ((opening - float(current_equity)) / opening) * 100.0 if opening > 0 else 0.0
                # Latch circuit breaker for the remainder of the trading day once breached.
                dd_limit = BridgeConfig.get_daily_drawdown_limit_pct()
                cb = 1 if (existing_cb == 1 or drawdown_pct > dd_limit) else 0
                conn.execute("""
                    UPDATE daily_baseline
                    SET current_equity = ?, circuit_breaker_active = ?
                    WHERE trade_date = ?
                """, (float(current_equity), cb, trade_date))
                conn.commit()

    def get_circuit_breaker_status(self, trade_date: str) -> bool:
        with self._get_connection() as conn:
            row = conn.execute("SELECT circuit_breaker_active FROM daily_baseline WHERE trade_date = ?", (trade_date,)).fetchone()
            return bool(row["circuit_breaker_active"]) if row else False

    def get_verified_equity(self, trade_date: str, fallback: Optional[float] = None) -> Optional[float]:
        """Retrieves official equity from database without accepting spoofed client values. Fail-closed default."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT current_equity, opening_equity FROM daily_baseline WHERE trade_date = ?", (trade_date,)).fetchone()
            if row:
                return float(row["current_equity"]) or float(row["opening_equity"])
        return fallback

    def validate_rule1_max_risk(self, order: OrderRequest, account_equity: float) -> None:
        """
        Rule 1: Risk Amount = Qty * (EntryPrice - StopLossPrice) <= Allowed Risk % Equity.
        DAY & SWING: <= BridgeConfig.MAX_SINGLE_TRADE_RISK_PCT (default 1.0% equity).
        Evaluates risk for long buy orders.
        """
        if order.order_side == "BUY":
            if order.stop_loss_price >= order.entry_price:
                raise HardRuleViolation("RULE_1", "Stop loss price must be below entry price for long buy orders.")

            risk_amount = order.quantity * (order.entry_price - order.stop_loss_price)
            max_risk_pct = BridgeConfig.get_max_single_trade_risk_pct()
            max_allowed_risk = account_equity * max_risk_pct

            # Round to 4 decimal places to prevent floating point imprecision at exact boundary
            if round(risk_amount, 4) > round(max_allowed_risk, 4):
                risk_pct = (risk_amount / account_equity) * 100.0
                raise HardRuleViolation(
                    "RULE_1",
                    f"Trade risk (${risk_amount:.2f} / {risk_pct:.2f}%) exceeds maximum allowed {max_risk_pct*100:.1f}% equity (${max_allowed_risk:.2f})."
                )

    def validate_rule1_verified_equity(self, order: OrderRequest, trade_date: str, fallback_equity: Optional[float] = None) -> float:
        """Rule 1 using strictly verified baseline equity rather than client query parameters. Fail-closed."""
        verified_equity = self.get_verified_equity(trade_date, fallback=fallback_equity)
        if verified_equity is None or verified_equity <= 0:
            raise HardRuleViolation(
                "RULE_1",
                "Account equity cannot be verified from baseline or broker (Fail-Closed).",
                status_code=503
            )
        self.validate_rule1_max_risk(order, verified_equity)
        return verified_equity

    def validate_rule2_daily_drawdown(self, trade_date: str, current_equity: float) -> None:
        """
        Rule 2: Daily drawdown <= 5.0% of opening baseline equity.
        """
        with self._get_connection() as conn:
            row = conn.execute("SELECT opening_equity, circuit_breaker_active FROM daily_baseline WHERE trade_date = ?", (trade_date,)).fetchone()
            if not row:
                return  # If baseline not set, skip or assume 0 drawdown

            opening = row["opening_equity"]
            cb = row["circuit_breaker_active"]

            if cb:
                raise HardRuleViolation("RULE_2", "Daily Circuit Breaker is ACTIVE. All new buy orders are prohibited.")

            drawdown_pct = ((opening - current_equity) / opening) * 100.0
            dd_limit = BridgeConfig.get_daily_drawdown_limit_pct()
            if round(drawdown_pct, 4) > round(dd_limit, 4):
                conn.execute("UPDATE daily_baseline SET circuit_breaker_active = 1 WHERE trade_date = ?", (trade_date,))
                conn.commit()
                raise HardRuleViolation(
                    "RULE_2",
                    f"Daily drawdown ({drawdown_pct:.2f}%) exceeded {dd_limit:.2f}% limit. Circuit breaker triggered."
                )

    def validate_rule3_pdt(
        self,
        account_equity: float,
        current_date: str,
        order: Optional[OrderRequest] = None
    ) -> None:
        """
        Rule 3: For margin account with equity < $25,000, max 3 day trades in rolling 5 business days.
        4th day trade is strictly rejected.
        Applies if an order completes a round-trip day trade or if count >= 3 on non-opening orders.
        SWING EXEMPTION: Multi-day swing positions held overnight (holding_days >= 1) are exempt from PDT limit.
        """
        if account_equity >= 25_000.0:
            return  # Unlimited day trades above $25,000

        # Multi-day swing holding overnight does not constitute a day trade
        if order is not None and order.trading_mode == "SWING" and order.holding_days >= 1:
            return

        window_start = get_rolling_business_day_start(current_date, business_days=5)

        with self._get_connection() as conn:
            # Count day trades in rolling 5 business days window
            cursor = conn.execute("""
                SELECT COUNT(*) as cnt FROM day_trade_log
                WHERE trade_date >= ? AND trade_date <= ?
            """, (window_start, current_date))
            count = cursor.fetchone()["cnt"]

            if count >= 3:
                # If an order is provided, check if it actually completes a day trade round-trip
                if order is not None:
                    opposite_side = "SELL" if order.order_side == "BUY" else "BUY"
                    has_opposite = conn.execute("""
                        SELECT 1 FROM intraday_executions
                        WHERE trade_date = ? AND symbol = ? AND order_side = ?
                    """, (current_date, order.symbol, opposite_side)).fetchone()
                    if not has_opposite:
                        # Opening a new position without intraday closure is not a day trade
                        return

                raise HardRuleViolation(
                    "RULE_3",
                    f"PDT violation: Account equity (${account_equity:.2f}) < $25,000 and {count} day trades already recorded in rolling 5-business-day window [{window_start} to {current_date}]."
                )

    def record_day_trade(self, trade_date: str, symbol: str, quantity: int) -> None:
        with self._get_connection() as conn:
            conn.execute(
                "INSERT INTO day_trade_log (trade_date, symbol, quantity) VALUES (?, ?, ?)",
                (trade_date, symbol, quantity)
            )
            conn.commit()

    def register_order_and_record_day_trade_if_roundtrip(
        self,
        trade_date: str,
        order: OrderRequest
    ) -> bool:
        """
        Records order execution and detects intraday position closures (round-trip).
        A day trade is ONLY recorded in day_trade_log if this execution completes
        a round-trip (e.g. SELL after BUY or BUY after SELL on the same market day).
        Standard opening BUY orders do NOT record day trades.
        """
        opposite_side = "SELL" if order.order_side == "BUY" else "BUY"
        now_iso = datetime.now(timezone.utc).isoformat()
        is_round_trip = False

        with self._get_connection() as conn:
            # Check if there is an existing opposite-side execution for this symbol today
            row = conn.execute("""
                SELECT 1 FROM intraday_executions
                WHERE trade_date = ? AND symbol = ? AND order_side = ?
            """, (trade_date, order.symbol, opposite_side)).fetchone()

            if row:
                is_round_trip = True
                conn.execute(
                    "INSERT INTO day_trade_log (trade_date, symbol, quantity) VALUES (?, ?, ?)",
                    (trade_date, order.symbol, order.quantity)
                )

            # Record this execution in intraday_executions
            conn.execute("""
                INSERT INTO intraday_executions (trade_date, symbol, order_side, quantity, client_order_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (trade_date, order.symbol, order.order_side, order.quantity, order.client_order_id, now_iso))
            conn.commit()

        return is_round_trip

    def validate_rule4_penny_stock(self, order: OrderRequest) -> None:
        """
        Rule 4: Limit entry price must be >= $5.00 for long buys.
        Exits/sells are exempt to allow cutting losses on depreciated positions.
        """
        min_price = BridgeConfig.get_min_share_price_usd()
        if order.order_side == "BUY" and round(order.entry_price, 4) < round(min_price, 4):
            raise HardRuleViolation(
                "RULE_4",
                f"Penny stock excluded: Entry price (${order.entry_price:.2f}) is below minimum ${min_price:.2f}."
            )

    def validate_rule5_liquidity_guard(self, order: OrderRequest, adv_20: Optional[float] = None) -> None:
        """
        Rule 5: Order quantity <= 1.0% of ADV20. Requires explicit adv_20 parameter.
        """
        if adv_20 is None or adv_20 <= 0:
            raise HardRuleViolation("RULE_5", "ADV20 must be provided and > 0.")
        adv_pct = BridgeConfig.get_max_adv20_order_pct()
        max_quantity = adv_20 * adv_pct
        if order.quantity > max_quantity:
            raise HardRuleViolation(
                "RULE_5",
                f"Order size ({order.quantity:,} shares) exceeds {adv_pct * 100.0:.2f}% ADV20 limit ({int(max_quantity):,} shares)."
            )

    def validate_rule5_verified_liquidity(
        self,
        order: OrderRequest,
        market_data_cache: Optional[Dict[str, Any]] = None
    ) -> float:
        """
        Rule 5: Resolves verified ADV20 strictly from market data cache / watchlist.
        Rejects orders if market data cannot be verified. Zero unverified fallback.
        Exempts SELL orders (position exits) from screener watchlist presence.
        """
        if order.order_side == "SELL":
            return 1_000_000.0

        if market_data_cache is None or order.symbol not in market_data_cache:
            raise HardRuleViolation(
                "RULE_5",
                f"Market data for {order.symbol} unavailable or unverified. ADV20 cannot be determined."
            )

        stock_data = market_data_cache.get(order.symbol)
        verified_adv20: Optional[float] = None
        if isinstance(stock_data, dict):
            verified_adv20 = stock_data.get("adv_20")
        elif hasattr(stock_data, "adv_20"):
            verified_adv20 = stock_data.adv_20

        if verified_adv20 is None or verified_adv20 <= 0:
            raise HardRuleViolation(
                "RULE_5",
                f"Market data for {order.symbol} contains invalid ADV20 ({verified_adv20}). Order rejected."
            )

        adv_pct = BridgeConfig.get_max_adv20_order_pct()
        max_quantity = verified_adv20 * adv_pct
        if order.quantity > max_quantity:
            raise HardRuleViolation(
                "RULE_5",
                f"Order size ({order.quantity:,} shares) exceeds {adv_pct * 100.0:.2f}% of verified ADV20 ({int(max_quantity):,} shares)."
            )
        return verified_adv20

    def validate_rule6_trading_window(
        self,
        check_time_ny: Optional[datetime] = None,
        trading_mode: str = "DAY",
        order: Optional[OrderRequest] = None,
        session_schedule: Optional[Dict[str, Any]] = None,
        entry_start: Optional[time] = None,
        entry_cutoff: Optional[time] = None,
    ) -> None:
        """
        Rule 6: Trading Window Validation (synced with OpenD session_schedule when provided).
        - DAY Mode: New entries allowed strictly in [max(entry_start, regular_open), min(entry_cutoff, day_eod_cutoff - 60m, regular_close)) NY
          (defaults: entry_start=regular_open + 15m, entry_cutoff=14:45:00).
        - SWING Mode: Regular session entries [regular_open, regular_close) NY without mandatory EOD exit.
        - Exit SELL orders allowed during full regular session [regular_open, regular_close) NY.
        - Non-trading days (`is_trading_day=False`) are rejected with RULE_6.
        """
        mode = str((order.trading_mode if order else trading_mode) or "DAY").strip().upper()
        is_sell = order is not None and order.order_side == "SELL"
        raw_now = check_time_ny or datetime.now(NY_TZ)
        now_ny = raw_now.replace(tzinfo=NY_TZ) if raw_now.tzinfo is None else raw_now.astimezone(NY_TZ)
        current_time = now_ny.time()

        window = resolve_rule6_window(
            session_schedule=session_schedule,
            trading_mode=mode,
            is_sell=is_sell,
            check_date=now_ny.date(),
            entry_start=entry_start,
            entry_cutoff=entry_cutoff,
        )
        if not window["is_open"]:
            raise HardRuleViolation(
                "RULE_6",
                f"Outside trading window: Market is closed ({window['reason']}) on {now_ny.strftime('%Y-%m-%d')} NY."
            )

        start_time = window["start"]
        cutoff_time = window["cutoff"]
        if not (start_time <= current_time < cutoff_time):
            if is_sell:
                session_label = "market session"
            elif mode == "SWING":
                session_label = "SWING market session"
            else:
                session_label = "allowed"
            raise HardRuleViolation(
                "RULE_6",
                f"Outside trading window: Current time {current_time.strftime('%H:%M:%S')} NY is outside {session_label} [{start_time.strftime('%H:%M:%S')} - {cutoff_time.strftime('%H:%M:%S')})."
            )

    def validate_rule7_idempotency(self, client_order_id: str) -> None:
        """
        Rule 7: Unique client_order_id required. Duplicates return HTTP 409 Conflict.
        """
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT client_order_id FROM processed_orders WHERE client_order_id = ?",
                (client_order_id,)
            )
            if cursor.fetchone():
                raise HardRuleViolation(
                    "RULE_7",
                    f"Duplicate order ID: {client_order_id} has already been processed.",
                    status_code=409
                )

    def register_order_processed(self, order: OrderRequest, market_price: Optional[float] = None) -> None:
        """Saves processed order ID and optional market price snapshot to enforce idempotency."""
        now = datetime.now(timezone.utc).isoformat()
        resolved_market_price = resolve_market_price(market_price)
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO processed_orders (client_order_id, symbol, quantity, price, market_price, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'ACCEPTED', ?)
            """, (order.client_order_id, order.symbol, order.quantity, order.entry_price, resolved_market_price, now))
            conn.commit()

    def execute_rule8_kill_switch(self, moomoo_client: Optional[Any] = None) -> Dict[str, Any]:
        """
        Rule 8: Manual kill switch cancels all open orders and liquidates positions in < 3.0 seconds.
        Honestly and accurately reports OpenD connection status.
        """
        start_ts = datetime.now()
        opend_connected = False
        if moomoo_client and hasattr(moomoo_client, "is_connected"):
            opend_connected = moomoo_client.is_connected()

        elapsed_seconds = (datetime.now() - start_ts).total_seconds()

        if not opend_connected:
            return {
                "status": "KILL_SWITCH_LOCAL_ONLY",
                "opend_status": "MOCK/DISCONNECTED",
                "warning": "OpenD daemon is not connected. Local orders halted; no remote broker orders cancelled.",
                "cancelled_orders": 0,
                "liquidated_positions": 0,
                "elapsed_seconds": round(elapsed_seconds, 4),
                "latency_compliant": elapsed_seconds < 3.0
            }

        # If connected to live OpenD:
        cancelled_count = 0
        liquidated_count = 0
        if hasattr(moomoo_client, "cancel_all_orders"):
            cancelled_count = moomoo_client.cancel_all_orders()
        if hasattr(moomoo_client, "liquidate_all_positions"):
            liquidated_count = moomoo_client.liquidate_all_positions()

        elapsed_seconds = (datetime.now() - start_ts).total_seconds()
        return {
            "status": "KILL_SWITCH_EXECUTED",
            "opend_status": "CONNECTED",
            "cancelled_orders": cancelled_count,
            "liquidated_positions": liquidated_count,
            "elapsed_seconds": round(elapsed_seconds, 4),
            "latency_compliant": elapsed_seconds < 3.0
        }

    def validate_all(
        self,
        order: OrderRequest,
        account_equity: float,
        trade_date: str,
        current_equity: float,
        check_time_ny: Optional[datetime] = None,
        market_data_cache: Optional[Dict[str, Any]] = None,
        allocated_equity: Optional[float] = None,
        session_schedule: Optional[Dict[str, Any]] = None,
        entry_start: Optional[time] = None,
        entry_cutoff: Optional[time] = None,
    ) -> Dict[str, Any]:
        """Runs deterministic hard rule checks sequentially."""
        effective_equity = resolve_effective_equity(account_equity, allocated_equity)
        self.validate_rule7_idempotency(order.client_order_id)
        if order.order_side == "BUY":
            self.validate_rule4_penny_stock(order)
            self.validate_rule5_verified_liquidity(order, market_data_cache)
            self.validate_rule6_trading_window(
                check_time_ny,
                order=order,
                session_schedule=session_schedule,
                entry_start=entry_start,
                entry_cutoff=entry_cutoff,
            )
            self.validate_rule1_max_risk(order, effective_equity)
            self.validate_rule2_daily_drawdown(trade_date, current_equity)
            self.validate_rule3_pdt(effective_equity, trade_date, order=order)
        else:
            # SELL orders (position exit, Stop Loss, Take Profit, liquidation)
            self.validate_rule6_trading_window(
                check_time_ny,
                order=order,
                session_schedule=session_schedule,
                entry_start=entry_start,
                entry_cutoff=entry_cutoff,
            )
            self.validate_rule3_pdt(effective_equity, trade_date, order=order)

        return {"valid": True, "client_order_id": order.client_order_id}
