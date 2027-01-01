import logging
import math
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def _parse_positive_env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(raw)
        if math.isfinite(val) and val > 0.0:
            return val
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid %s=%r; falling back to default %s", name, raw, default)
    return default


def _parse_positive_env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid %s=%r; falling back to default %s", name, raw, default)
    return default


def _parse_non_negative_env_float(name: str, default: float, max_val: float | None = None) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
        if math.isfinite(val) and val >= 0.0 and (max_val is None or val <= max_val):
            return val
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid %s=%r; falling back to default %s", name, raw, default)
    return default


def _parse_non_negative_env_int(name: str, default: int, max_val: int | None = None) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
        if val >= 0 and (max_val is None or val <= max_val):
            return val
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid %s=%r; falling back to default %s", name, raw, default)
    return default


def resolve_position_limits(ceiling: float | None) -> dict[str, float | int]:
    """Auto-adjust max concurrent positions and single-position equity % from buying ceiling."""
    try:
        val = float(ceiling) if ceiling is not None and not isinstance(ceiling, bool) else 0.0
    except (TypeError, ValueError):
        val = 0.0
    if not math.isfinite(val) or val <= 0.0:
        return {"max_concurrent_positions": 5, "max_position_equity_pct": 0.20}
    if val < 600.0:
        return {"max_concurrent_positions": 2, "max_position_equity_pct": 0.50}
    if val < 1500.0:
        return {"max_concurrent_positions": 3, "max_position_equity_pct": round(1.0 / 3.0, 4)}
    if val < 2500.0:
        return {"max_concurrent_positions": 4, "max_position_equity_pct": 0.25}
    return {"max_concurrent_positions": 5, "max_position_equity_pct": 0.20}


class BridgeConfig:
    """Configuration settings for Bridge L4 service."""
    OPEND_HOST: str = os.getenv("MOOMOO_OPEND_HOST", "moomoo-opend")
    OPEND_PORT: int = int(os.getenv("MOOMOO_OPEND_PORT", "11111"))
    TELNET_PORT: int = int(os.getenv("MOOMOO_TELNET_PORT", "22222"))
    MOOMOO_TRD_ENV: str = os.getenv("MOOMOO_TRD_ENV", "SIMULATE")

    # Trading Mode Configuration (HOM-328 / Issue #14 / Blueprint Sec 7)
    TRADING_MODE: str = os.getenv("TRADING_MODE", "DAY").upper().strip()
    if TRADING_MODE not in ("DAY", "SWING"):
        TRADING_MODE = "DAY"

    # Security Tokens (Zero Default Secrets: must be explicitly provided in environment)
    PAPERCLIP_BRIDGE_SECRET: str = os.getenv("PAPERCLIP_BRIDGE_SECRET", "")
    BRIDGE_SERVICE_TOKEN: str = os.getenv("BRIDGE_SERVICE_TOKEN", "")

    # Paperclip Agent Integration (HOM-386 / HOM-384 / Issue #30 / HOM-555)
    PAPERCLIP_API_URL: str = os.getenv("PAPERCLIP_API_URL", "https://crew.julietmike.net").rstrip("/")
    PAPERCLIP_API_KEY: str = os.getenv("PAPERCLIP_API_KEY", "")
    PAPERCLIP_COMPANY_ID: str = os.getenv("PAPERCLIP_COMPANY_ID", "737f3f15-a06b-4506-95a8-06436dc0feae")
    PAPERCLIP_PROJECT_ID: str = os.getenv("PAPERCLIP_PROJECT_ID", "8af41923-d30b-4697-b41b-d0e0f2240062")
    BRIDGE_PUBLIC_URL: str = os.getenv(
        "BRIDGE_PUBLIC_URL",
        f"http://127.0.0.1:{os.getenv('BRIDGE_HOST_PORT', '8005')}",
    ).rstrip("/")
    AGENT_DISPATCH_INTERVAL_SECONDS: int = max(10, min(3600, int(os.getenv("AGENT_DISPATCH_INTERVAL_SECONDS", "60"))))
    AGENT_DISPATCH_INTERVAL_MIN: int = 10
    AGENT_DISPATCH_INTERVAL_MAX: int = 3600
    AGENT_CYCLE_STALE_TIMEOUT_SECONDS: int = max(60, min(86400, int(os.getenv("AGENT_CYCLE_STALE_TIMEOUT_SECONDS", "1800"))))
    WATCHLIST_COOLDOWN_MINUTES: int = max(0, int(os.getenv("WATCHLIST_COOLDOWN_MINUTES", "30")))
    WATCHLIST_PRICE_DELTA_PCT: float = max(0.0, float(os.getenv("WATCHLIST_PRICE_DELTA_PCT", "1.5")))
    WATCHLIST_RVOL_DELTA_PCT: float = max(0.0, float(os.getenv("WATCHLIST_RVOL_DELTA_PCT", "25.0")))

    # Retrospective 2026-12-22 Guardrails & Single-Source-of-Truth Risk Cap
    MAX_SINGLE_TRADE_RISK_PCT: float = _parse_positive_env_float("MAX_SINGLE_TRADE_RISK_PCT", 0.01)
    if MAX_SINGLE_TRADE_RISK_PCT > 0.05:
        logger.warning(
            "MAX_SINGLE_TRADE_RISK_PCT=%r exceeds safe 5%% cap; falling back to default 0.01",
            MAX_SINGLE_TRADE_RISK_PCT,
        )
        MAX_SINGLE_TRADE_RISK_PCT = 0.01
    FEE_GATE_MIN_NOTIONAL: float = _parse_positive_env_float("FEE_GATE_MIN_NOTIONAL", 100.0)
    FEE_GATE_MAX_FEE_DRAG_PCT: float = _parse_positive_env_float("FEE_GATE_MAX_FEE_DRAG_PCT", 1.0)
    if FEE_GATE_MAX_FEE_DRAG_PCT > 10.0:
        logger.warning(
            "FEE_GATE_MAX_FEE_DRAG_PCT=%r exceeds safe 10%% cap; falling back to default 1.0",
            FEE_GATE_MAX_FEE_DRAG_PCT,
        )
        FEE_GATE_MAX_FEE_DRAG_PCT = 1.0
    DAY_MODE_MAX_SL_PCT: float = _parse_positive_env_float("DAY_MODE_MAX_SL_PCT", 0.04)
    if DAY_MODE_MAX_SL_PCT > 0.20:
        logger.warning(
            "DAY_MODE_MAX_SL_PCT=%r exceeds safe 20%% cap; falling back to default 0.04",
            DAY_MODE_MAX_SL_PCT,
        )
        DAY_MODE_MAX_SL_PCT = 0.04
    MAX_SIGNAL_AGE_SECONDS: int = _parse_positive_env_int("MAX_SIGNAL_AGE_SECONDS", 180)
    MIN_VOLUME_RATIO_20: float = _parse_positive_env_float("MIN_VOLUME_RATIO_20", 0.8)
    DAY_MAX_RSI_14: float = _parse_positive_env_float("DAY_MAX_RSI_14", 70.0)
    if DAY_MAX_RSI_14 <= 50.0 or DAY_MAX_RSI_14 > 100.0:
        logger.warning(
            "DAY_MAX_RSI_14=%r out of safe range (50.0, 100.0]; falling back to default 70.0",
            DAY_MAX_RSI_14,
        )
        DAY_MAX_RSI_14 = 70.0
    DAY_MIN_RESISTANCE_HEADROOM_PCT: float = _parse_positive_env_float("DAY_MIN_RESISTANCE_HEADROOM_PCT", 2.5)
    DAY_MIN_ATR_PCT: float = _parse_positive_env_float("DAY_MIN_ATR_PCT", 0.8)
    DAY_MAX_PULLBACK_FROM_HIGH_PCT: float = _parse_positive_env_float("DAY_MAX_PULLBACK_FROM_HIGH_PCT", 3.5)
    DAY_MAX_POSITIONS_PER_CLUSTER: int = _parse_non_negative_env_int("DAY_MAX_POSITIONS_PER_CLUSTER", 1, max_val=10)
    DAY_SECTOR_SL_COOLDOWN_SECONDS: int = _parse_non_negative_env_int("DAY_SECTOR_SL_COOLDOWN_SECONDS", 2700, max_val=86400)
    DAY_MAX_DAILY_NET_LOSS_PCT: float = _parse_non_negative_env_float("DAY_MAX_DAILY_NET_LOSS_PCT", 2.5, max_val=50.0)
    DAY_MAX_CONSECUTIVE_SL: int = _parse_non_negative_env_int("DAY_MAX_CONSECUTIVE_SL", 2, max_val=20)
    SYMBOL_EXIT_COOLDOWN_SECONDS: int = _parse_non_negative_env_int("SYMBOL_EXIT_COOLDOWN_SECONDS", 3600, max_val=86400)
    _raw_reject_wide_atr = os.getenv("DAY_REJECT_WIDE_ATR_SL", "true").strip().lower()
    if _raw_reject_wide_atr in ("true", "1", "yes"):
        DAY_REJECT_WIDE_ATR_SL: bool = True
    elif _raw_reject_wide_atr in ("false", "0", "no"):
        DAY_REJECT_WIDE_ATR_SL = False
    else:
        logger.warning("Invalid DAY_REJECT_WIDE_ATR_SL=%r; falling back to default True", _raw_reject_wide_atr)
        DAY_REJECT_WIDE_ATR_SL = True
    _raw_rule1_fees = os.getenv("RULE1_INCLUDE_FEES", "true").strip().lower()
    if _raw_rule1_fees in ("true", "1", "yes"):
        RULE1_INCLUDE_FEES: bool = True
    elif _raw_rule1_fees in ("false", "0", "no"):
        RULE1_INCLUDE_FEES = False
    else:
        logger.warning("Invalid RULE1_INCLUDE_FEES=%r; falling back to default True", _raw_rule1_fees)
        RULE1_INCLUDE_FEES = True
    POST_TP1_TIGHT_ATR_MULTIPLIER: float = _parse_positive_env_float("POST_TP1_TIGHT_ATR_MULTIPLIER", 1.25)
    POST_TP1_TIGHT_GAIN_PCT: float = _parse_positive_env_float("POST_TP1_TIGHT_GAIN_PCT", 8.0)
    POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS: int = _parse_non_negative_env_int("POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS", 600, max_val=86400)
    _raw_peg_enabled = os.getenv("PENDING_ENTRY_GUARD_ENABLED", "true").strip().lower()
    if _raw_peg_enabled in ("true", "1", "yes"):
        PENDING_ENTRY_GUARD_ENABLED: bool = True
    elif _raw_peg_enabled in ("false", "0", "no"):
        PENDING_ENTRY_GUARD_ENABLED = False
    else:
        logger.warning(
            "Invalid PENDING_ENTRY_GUARD_ENABLED=%r; falling back to default True",
            _raw_peg_enabled,
        )
        PENDING_ENTRY_GUARD_ENABLED = True
    PENDING_BUY_TTL_MINUTES: int = _parse_non_negative_env_int("PENDING_BUY_TTL_MINUTES", 20, max_val=1440)
    PENDING_BUY_RUNAWAY_PCT: float = _parse_positive_env_float("PENDING_BUY_RUNAWAY_PCT", 0.02)
    if PENDING_BUY_RUNAWAY_PCT > 0.25:
        logger.warning(
            "PENDING_BUY_RUNAWAY_PCT=%r exceeds safe 25%% cap; falling back to default 0.02",
            PENDING_BUY_RUNAWAY_PCT,
        )
        PENDING_BUY_RUNAWAY_PCT = 0.02
    PENDING_BUY_BEARISH_DROP_PCT: float = _parse_positive_env_float("PENDING_BUY_BEARISH_DROP_PCT", 0.015)
    if PENDING_BUY_BEARISH_DROP_PCT > 0.25:
        logger.warning(
            "PENDING_BUY_BEARISH_DROP_PCT=%r exceeds safe 25%% cap; falling back to default 0.015",
            PENDING_BUY_BEARISH_DROP_PCT,
        )
        PENDING_BUY_BEARISH_DROP_PCT = 0.015
    SAME_DAY_EARNINGS_COOLDOWN_ENABLED: bool = os.getenv("SAME_DAY_EARNINGS_COOLDOWN_ENABLED", "true").lower() in ("true", "1", "yes")

    # Canonical Trading Rule Constants (Single Source of Truth)
    MIN_S_TOTAL: float = 65.0
    MIN_S_TECH: float = 60.0
    SL_ATR_MULTIPLIER: float = 1.5
    TRAILING_ATR_MULTIPLIER: float = 2.0
    SWING_VOL_SURGE_ATR_MULTIPLIER: float = 2.5
    DAILY_DRAWDOWN_LIMIT_PCT: float = 5.0
    MAX_ADV20_ORDER_PCT: float = 0.01
    MIN_SHARE_PRICE_USD: float = 5.0
    DAY_EOD_CUTOFF_NY: str = "15:50"

    @classmethod
    def _validated_positive_float(cls, attr_name: str, default: float, max_val: float) -> float:
        raw = getattr(cls, attr_name, default)
        if isinstance(raw, bool):
            logger.warning("Invalid %s=%r; falling back to default %s", attr_name, raw, default)
            return default
        try:
            val = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid %s=%r; falling back to default %s", attr_name, raw, default)
            return default
        if not math.isfinite(val) or val <= 0.0 or val > max_val:
            logger.warning("%s=%r out of safe range (0, %s]; falling back to default %s", attr_name, val, max_val, default)
            return default
        return val

    @classmethod
    def get_min_s_total(cls) -> float:
        return cls._validated_positive_float("MIN_S_TOTAL", 65.0, 100.0)

    @classmethod
    def get_min_s_tech(cls) -> float:
        return cls._validated_positive_float("MIN_S_TECH", 60.0, 100.0)

    @classmethod
    def get_daily_drawdown_limit_pct(cls) -> float:
        return cls._validated_positive_float("DAILY_DRAWDOWN_LIMIT_PCT", 5.0, 50.0)

    @classmethod
    def get_max_adv20_order_pct(cls) -> float:
        return cls._validated_positive_float("MAX_ADV20_ORDER_PCT", 0.01, 0.25)

    @classmethod
    def get_min_share_price_usd(cls) -> float:
        return cls._validated_positive_float("MIN_SHARE_PRICE_USD", 5.0, 1000.0)

    @classmethod
    def get_day_max_rsi_14(cls) -> float:
        """Return configured max RSI_14 for DAY mode BUY entries (validated to (50.0, 100.0])."""
        raw = getattr(cls, "DAY_MAX_RSI_14", 70.0)
        if isinstance(raw, bool):
            logger.warning("Invalid DAY_MAX_RSI_14=%r; falling back to default 70.0", raw)
            return 70.0
        try:
            val = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid DAY_MAX_RSI_14=%r; falling back to default 70.0", raw)
            return 70.0
        if not math.isfinite(val) or val <= 50.0 or val > 100.0:
            logger.warning("DAY_MAX_RSI_14=%r out of safe range (50.0, 100.0]; falling back to default 70.0", val)
            return 70.0
        return val

    @classmethod
    def get_min_volume_ratio_20(cls) -> float:
        """Return validated minimum 20-bar volume ratio for DAY BUY entries."""
        return cls._validated_positive_float("MIN_VOLUME_RATIO_20", 0.8, 10.0)

    @classmethod
    def get_day_min_resistance_headroom_pct(cls) -> float:
        """Return validated minimum % headroom to resistance for DAY BUY entries."""
        return cls._validated_positive_float("DAY_MIN_RESISTANCE_HEADROOM_PCT", 2.5, 50.0)

    @classmethod
    def get_day_min_atr_pct(cls) -> float:
        """Return validated minimum ATR% of entry price for DAY BUY entries."""
        return cls._validated_positive_float("DAY_MIN_ATR_PCT", 0.8, 25.0)

    @classmethod
    def get_day_max_pullback_from_high_pct(cls) -> float:
        """Return validated max % pullback from session_high when below VWAP for DAY BUY entries."""
        return cls._validated_positive_float("DAY_MAX_PULLBACK_FROM_HIGH_PCT", 3.5, 50.0)

    @classmethod
    def get_day_max_positions_per_cluster(cls) -> int:
        """Return validated max concurrent open positions per sector/theme cluster (0 disables)."""
        raw = getattr(cls, "DAY_MAX_POSITIONS_PER_CLUSTER", 1)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid DAY_MAX_POSITIONS_PER_CLUSTER=%r; falling back to 1", raw)
            return 1
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid DAY_MAX_POSITIONS_PER_CLUSTER=%r; falling back to 1", raw)
            return 1
        if val < 0 or val > 10:
            logger.warning("DAY_MAX_POSITIONS_PER_CLUSTER=%r out of [0, 10]; falling back to 1", val)
            return 1
        return val

    @classmethod
    def get_day_max_daily_net_loss_pct(cls) -> float:
        """Return validated DAY net daily loss cap % of effective equity including fees (0 disables)."""
        raw = getattr(cls, "DAY_MAX_DAILY_NET_LOSS_PCT", 2.5)
        if isinstance(raw, bool):
            logger.warning("Invalid DAY_MAX_DAILY_NET_LOSS_PCT=%r; falling back to 2.5", raw)
            return 2.5
        try:
            val = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid DAY_MAX_DAILY_NET_LOSS_PCT=%r; falling back to 2.5", raw)
            return 2.5
        if not math.isfinite(val) or val < 0.0 or val > 50.0:
            logger.warning("DAY_MAX_DAILY_NET_LOSS_PCT=%r out of [0.0, 50.0]; falling back to 2.5", val)
            return 2.5
        return val

    @classmethod
    def get_day_max_consecutive_sl(cls) -> int:
        """Return validated max consecutive DAY EXIT_SENTINEL_STOP_LOSS exits before circuit breaker (0 disables)."""
        raw = getattr(cls, "DAY_MAX_CONSECUTIVE_SL", 2)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid DAY_MAX_CONSECUTIVE_SL=%r; falling back to 2", raw)
            return 2
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid DAY_MAX_CONSECUTIVE_SL=%r; falling back to 2", raw)
            return 2
        if val < 0 or val > 20:
            logger.warning("DAY_MAX_CONSECUTIVE_SL=%r out of [0, 20]; falling back to 2", val)
            return 2
        return val

    @classmethod
    def get_symbol_exit_cooldown_seconds(cls) -> int:
        """Return validated same-symbol DAY re-entry cooldown seconds after SL/Chandelier exit (0 disables)."""
        raw = getattr(cls, "SYMBOL_EXIT_COOLDOWN_SECONDS", 3600)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid SYMBOL_EXIT_COOLDOWN_SECONDS=%r; falling back to 3600", raw)
            return 3600
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid SYMBOL_EXIT_COOLDOWN_SECONDS=%r; falling back to 3600", raw)
            return 3600
        if val < 0 or val > 86400:
            logger.warning("SYMBOL_EXIT_COOLDOWN_SECONDS=%r out of [0, 86400]; falling back to 3600", val)
            return 3600
        return val

    @classmethod
    def get_day_reject_wide_atr_sl(cls) -> bool:
        """Return whether DAY BUY orders reject when natural 1.5*ATR exceeds DAY_MODE_MAX_SL_PCT."""
        raw = getattr(cls, "DAY_REJECT_WIDE_ATR_SL", True)
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            norm = raw.strip().lower()
            if norm in ("true", "1", "yes"):
                return True
            if norm in ("false", "0", "no"):
                return False
        logger.warning("Invalid DAY_REJECT_WIDE_ATR_SL=%r; falling back to True", raw)
        return True

    @classmethod
    def get_rule1_include_fees(cls) -> bool:
        """Return whether COMBINED_RISK_CAP adds estimated round-trip fee to new DAY BUY risk."""
        raw = getattr(cls, "RULE1_INCLUDE_FEES", True)
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            norm = raw.strip().lower()
            if norm in ("true", "1", "yes"):
                return True
            if norm in ("false", "0", "no"):
                return False
        logger.warning("Invalid RULE1_INCLUDE_FEES=%r; falling back to True", raw)
        return True

    @classmethod
    def get_day_sector_sl_cooldown_seconds(cls) -> int:
        """Return validated per-sector SL cooldown seconds for DAY BUY entries (0 disables)."""
        raw = getattr(cls, "DAY_SECTOR_SL_COOLDOWN_SECONDS", 2700)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid DAY_SECTOR_SL_COOLDOWN_SECONDS=%r; falling back to 2700", raw)
            return 2700
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid DAY_SECTOR_SL_COOLDOWN_SECONDS=%r; falling back to 2700", raw)
            return 2700
        if val < 0 or val > 86400:
            logger.warning("DAY_SECTOR_SL_COOLDOWN_SECONDS=%r out of [0, 86400]; falling back to 2700", val)
            return 2700
        return val

    @classmethod
    def get_trailing_atr_multiplier(cls) -> float:
        """Return validated base Chandelier trailing ATR multiplier."""
        return cls._validated_positive_float("TRAILING_ATR_MULTIPLIER", 2.0, 10.0)

    @classmethod
    def get_post_tp1_tight_atr_multiplier(cls) -> float:
        """Return validated tighter trailing ATR multiplier for strong/late DAY runners."""
        return cls._validated_positive_float("POST_TP1_TIGHT_ATR_MULTIPLIER", 1.25, 10.0)

    @classmethod
    def get_post_tp1_tight_gain_pct(cls) -> float:
        """Return validated gain % from wm_entry_price (cost_price fallback) to tighten DAY POST_TP1 trail."""
        return cls._validated_positive_float("POST_TP1_TIGHT_GAIN_PCT", 8.0, 100.0)

    @classmethod
    def get_post_tp1_early_exit_cooldown_seconds(cls) -> int:
        """Return validated cooldown seconds after EXIT_SENTINEL_TP1 before L2_EARLY_EXIT (0 disables)."""
        raw = getattr(cls, "POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS", 600)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS=%r; falling back to 600", raw)
            return 600
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS=%r; falling back to 600", raw)
            return 600
        if val < 0 or val > 86400:
            logger.warning("POST_TP1_EARLY_EXIT_COOLDOWN_SECONDS=%r out of [0, 86400]; falling back to 600", val)
            return 600
        return val

    @classmethod
    def get_pending_entry_guard_enabled(cls) -> bool:
        """Return whether Pending Entry Guard is enabled for unfilled DAY BUY orders."""
        raw = getattr(cls, "PENDING_ENTRY_GUARD_ENABLED", True)
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            norm = raw.strip().lower()
            if norm in ("true", "1", "yes"):
                return True
            if norm in ("false", "0", "no"):
                return False
        logger.warning("Invalid PENDING_ENTRY_GUARD_ENABLED=%r; falling back to True", raw)
        return True

    @classmethod
    def get_pending_buy_ttl_minutes(cls) -> int:
        """Return validated TTL in minutes for unfilled DAY BUY orders (0 disables TTL)."""
        raw = getattr(cls, "PENDING_BUY_TTL_MINUTES", 20)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid PENDING_BUY_TTL_MINUTES=%r; falling back to 20", raw)
            return 20
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid PENDING_BUY_TTL_MINUTES=%r; falling back to 20", raw)
            return 20
        if val < 0 or val > 1440:
            logger.warning("PENDING_BUY_TTL_MINUTES=%r out of [0, 1440]; falling back to 20", val)
            return 20
        return val

    @classmethod
    def get_pending_buy_runaway_pct(cls) -> float:
        """Return validated runaway price % above limit to auto-cancel unfilled DAY BUY orders."""
        return cls._validated_positive_float("PENDING_BUY_RUNAWAY_PCT", 0.02, 0.25)

    @classmethod
    def get_pending_buy_bearish_drop_pct(cls) -> float:
        """Return validated bearish drop % below limit to auto-cancel unfilled DAY BUY orders."""
        return cls._validated_positive_float("PENDING_BUY_BEARISH_DROP_PCT", 0.015, 0.25)

    @classmethod
    def get_mode_scoring_rules(cls, trading_mode: str | None = None) -> dict:
        """Return authoritative scoring weights, entry gates, and mode rules (SSOT)."""
        if trading_mode is None or isinstance(trading_mode, bool) or not str(trading_mode).strip():
            mode = cls.get_trading_mode()
        else:
            candidate = str(trading_mode).strip().upper()
            if candidate == "DAY":
                mode = "DAY"
            else:
                if candidate != "SWING":
                    logger.warning(
                        "Unknown trading_mode=%r passed to get_mode_scoring_rules; failing closed to SWING gates.",
                        trading_mode,
                    )
                mode = "SWING"

        if mode == "SWING":
            w_tech, w_sent = 0.65, 0.35
            min_s_sent_norm = 80.0
            tp1_rr_ratio = 3.0
            kline_interval = "day"
            earnings_gate_days = 14
            entry_window_ny = "09:30 - 16:00 NY"
            min_vr20 = None
        else:
            w_tech, w_sent = 0.80, 0.20
            min_s_sent_norm = 50.0
            tp1_rr_ratio = 2.0
            kline_interval = "15m"
            earnings_gate_days = 5
            day_start, day_cutoff = cls.get_entry_window()
            entry_window_ny = f"{day_start.strftime('%H:%M')} - {day_cutoff.strftime('%H:%M')} NY"
            min_vr20 = cls.get_min_volume_ratio_20()
        min_s_sent_raw = (min_s_sent_norm * 2.0) - 100.0

        return {
            "trading_mode": mode,
            "kline_interval": kline_interval,
            "w_tech": w_tech,
            "w_sent": w_sent,
            "formula_label": f"{w_tech:.2f} * S_tech + {w_sent:.2f} * S_sent_norm",
            "min_s_total": cls.get_min_s_total(),
            "min_s_tech": cls.get_min_s_tech(),
            "min_s_sent_norm": min_s_sent_norm,
            "min_s_sent_raw": min_s_sent_raw,
            "tp1_rr_ratio": tp1_rr_ratio,
            "sl_atr_multiplier": cls._validated_positive_float("SL_ATR_MULTIPLIER", 1.5, 10.0),
            "trailing_atr_multiplier": cls._validated_positive_float("TRAILING_ATR_MULTIPLIER", 2.0, 10.0),
            "swing_vol_surge_atr_multiplier": cls._validated_positive_float("SWING_VOL_SURGE_ATR_MULTIPLIER", 2.5, 10.0),
            "earnings_gate_days": earnings_gate_days,
            "entry_window_ny": entry_window_ny,
            "day_eod_cutoff_ny": cls.DAY_EOD_CUTOFF_NY if mode == "DAY" else None,
            "min_volume_ratio_20": min_vr20,
            "day_max_rsi_14": cls.get_day_max_rsi_14() if mode == "DAY" else None,
            "max_single_trade_risk_pct": round(cls.get_max_single_trade_risk_pct() * 100.0, 2),
            "day_mode_max_sl_pct": round(cls.get_day_mode_max_sl_pct() * 100.0, 2),
            "daily_drawdown_limit_pct": cls.get_daily_drawdown_limit_pct(),
            "max_adv20_order_pct": cls.get_max_adv20_order_pct() * 100.0,
            "min_share_price_usd": cls.get_min_share_price_usd(),
        }

    @classmethod
    def get_max_single_trade_risk_pct(cls) -> float:
        """Return configured Rule 1 single-trade risk fraction (clamped/validated to (0, 0.05])."""
        try:
            val = float(cls.MAX_SINGLE_TRADE_RISK_PCT)
        except (TypeError, ValueError):
            logger.warning("Invalid MAX_SINGLE_TRADE_RISK_PCT=%r; falling back to default 0.01", cls.MAX_SINGLE_TRADE_RISK_PCT)
            return 0.01
        if not math.isfinite(val) or val <= 0.0 or val > 0.05:
            logger.warning("MAX_SINGLE_TRADE_RISK_PCT=%r out of safe range (0, 0.05]; falling back to default 0.01", val)
            return 0.01
        return val

    @classmethod
    def get_fee_gate_min_notional(cls) -> float:
        """Return configured minimum order notional (USD) for the fee-drag gate."""
        raw = cls.FEE_GATE_MIN_NOTIONAL
        if isinstance(raw, bool):
            logger.warning("Invalid FEE_GATE_MIN_NOTIONAL=%r; falling back to default 100.0", raw)
            return 100.0
        try:
            val = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid FEE_GATE_MIN_NOTIONAL=%r; falling back to default 100.0", raw)
            return 100.0
        if not math.isfinite(val) or val <= 0.0:
            logger.warning("FEE_GATE_MIN_NOTIONAL=%r out of safe range (> 0); falling back to default 100.0", val)
            return 100.0
        return val

    @classmethod
    def get_fee_gate_max_fee_drag_pct(cls) -> float:
        """Return configured maximum round-trip fee drag % of notional (validated to (0, 10.0])."""
        raw = cls.FEE_GATE_MAX_FEE_DRAG_PCT
        if isinstance(raw, bool):
            logger.warning("Invalid FEE_GATE_MAX_FEE_DRAG_PCT=%r; falling back to default 1.0", raw)
            return 1.0
        try:
            val = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid FEE_GATE_MAX_FEE_DRAG_PCT=%r; falling back to default 1.0", raw)
            return 1.0
        if not math.isfinite(val) or val <= 0.0 or val > 10.0:
            logger.warning("FEE_GATE_MAX_FEE_DRAG_PCT=%r out of safe range (0, 10.0]; falling back to default 1.0", val)
            return 1.0
        return val

    @classmethod
    def get_day_mode_max_sl_pct(cls) -> float:
        """Return configured DAY-mode max stop-loss fraction (validated to (0, 0.20])."""
        raw = cls.DAY_MODE_MAX_SL_PCT
        if isinstance(raw, bool):
            logger.warning("Invalid DAY_MODE_MAX_SL_PCT=%r; falling back to default 0.04", raw)
            return 0.04
        try:
            val = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid DAY_MODE_MAX_SL_PCT=%r; falling back to default 0.04", raw)
            return 0.04
        if not math.isfinite(val) or val <= 0.0 or val > 0.20:
            logger.warning("DAY_MODE_MAX_SL_PCT=%r out of safe range (0, 0.20]; falling back to default 0.04", val)
            return 0.04
        return val

    @classmethod
    def format_rule1_name(cls, risk_pct: float = None) -> str:
        """Build canonical Rule 1 identifier from the active risk percentage."""
        pct_val = (cls.get_max_single_trade_risk_pct() if risk_pct is None else float(risk_pct)) * 100.0
        pct_str = f"{pct_val:.2f}".rstrip("0").rstrip(".").replace(".", "_")
        return f"1_single_trade_risk_le_{pct_str}pct_equity"

    # Cloudflare Access Origin JWT settings
    CF_ACCESS_AUD: str = os.getenv("CF_ACCESS_AUD", "")
    CF_ACCESS_CERTS_URL: str = os.getenv(
        "CF_ACCESS_CERTS_URL",
        "https://julietmike.cloudflareaccess.com/cdn-cgi/access/certs"
    )

    # Persistence Paths
    SHARED_DATA_DIR: Path = Path(os.getenv("SHARED_DATA_DIR", "/app/shared_data"))
    BRIDGE_LOG_DIR: Path = SHARED_DATA_DIR / "logs"
    BRIDGE_LOG_FILE: Path = BRIDGE_LOG_DIR / "bridge.log"
    BRIDGE_LOG_MAX_BYTES: int = _parse_positive_env_int("BRIDGE_LOG_MAX_BYTES", 10 * 1024 * 1024)
    BRIDGE_LOG_BACKUP_COUNT: int = _parse_positive_env_int("BRIDGE_LOG_BACKUP_COUNT", 10)
    EQUITY_BASELINE_DB: Path = SHARED_DATA_DIR / "equity_baseline.sqlite"
    WATCHLIST_PATH: Path = SHARED_DATA_DIR / "watchlist.json"
    SENTINEL_STATUS_PATH: Path = SHARED_DATA_DIR / "sentinel_status.json"
    AGENT_ACTIVITY_DB: Path = SHARED_DATA_DIR / "agent_activity.sqlite"

    # OpenD Session Data & Container Management
    OPEND_SESSION_DATA_DIR: Path = Path(os.getenv("OPEND_SESSION_DATA_DIR", "/opend_session_data"))
    OPEND_CONTAINER_NAME: str = os.getenv("OPEND_CONTAINER_NAME", "stock_moomoo_opend")
    DOCKER_SOCKET_PATH: str = os.getenv("DOCKER_SOCKET_PATH", "/var/run/docker.sock")

    # API Protocol Encryption
    RSA_KEY_PATH: Path = OPEND_SESSION_DATA_DIR / "rsa_key.pem"
    ENABLE_PROTO_ENCRYPT: bool = os.getenv("ENABLE_PROTO_ENCRYPT", "true").lower() in ("true", "1", "yes")

    # Moomoo US Equities Fee Model Configuration (HOM-374 / Issue #12)
    MOOMOO_PLATFORM_FEE: float = float(os.getenv("MOOMOO_PLATFORM_FEE", "0.99"))
    MOOMOO_COMMISSION_RATE: float = float(os.getenv("MOOMOO_COMMISSION_RATE", "0.0003"))  # 0.03%
    MOOMOO_COMMISSION_MIN: float = float(os.getenv("MOOMOO_COMMISSION_MIN", "0.01"))
    MOOMOO_SETTLEMENT_FEE_PER_SHARE: float = float(os.getenv("MOOMOO_SETTLEMENT_FEE_PER_SHARE", "0.003"))
    MOOMOO_SETTLEMENT_FEE_MAX_PCT: float = float(os.getenv("MOOMOO_SETTLEMENT_FEE_MAX_PCT", "0.01"))  # 1%
    MOOMOO_SEC_FEE_RATE: float = float(os.getenv("MOOMOO_SEC_FEE_RATE", "0.0000206"))
    MOOMOO_SEC_FEE_MIN: float = float(os.getenv("MOOMOO_SEC_FEE_MIN", "0.01"))
    MOOMOO_FINRA_TAF_PER_SHARE: float = float(os.getenv("MOOMOO_FINRA_TAF_PER_SHARE", "0.000166"))
    MOOMOO_FINRA_TAF_MIN: float = float(os.getenv("MOOMOO_FINRA_TAF_MIN", "0.01"))
    MOOMOO_FINRA_TAF_MAX: float = float(os.getenv("MOOMOO_FINRA_TAF_MAX", "8.30"))
    MOOMOO_INCLUDE_STAMP_DUTY: bool = os.getenv("MOOMOO_INCLUDE_STAMP_DUTY", "false").lower() in ("true", "1", "yes")
    MOOMOO_USD_MYR_RATE: float = float(os.getenv("MOOMOO_USD_MYR_RATE", "4.45"))

    # Moomoo Paper Trading Rule #16 Margin & Short Selling Interest Rates (topic9_200)
    MOOMOO_MARGIN_INTEREST_RATE: float = _parse_positive_env_float("MOOMOO_MARGIN_INTEREST_RATE", 0.048)  # 4.8% annualized
    MOOMOO_SHORT_INTEREST_RATE: float = _parse_positive_env_float("MOOMOO_SHORT_INTEREST_RATE", 0.06)  # 6.0% annualized
    MOOMOO_INTEREST_DAY_COUNT: int = _parse_positive_env_int("MOOMOO_INTEREST_DAY_COUNT", 360)

    # External News & Corporate Buyout Screening (Issue #41 / HOM-428 / HOM-429)
    FINNHUB_API_KEY: str = os.getenv("FINNHUB_API_KEY", "")
    # Telegram Trade Order Alerts (optional env fallbacks; Settings page DB overrides)
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    TELEGRAM_ENABLED: bool = os.getenv("TELEGRAM_ENABLED", "false").strip().lower() in ("true", "1", "yes")
    TELEGRAM_NOTIFY_ENTRY: bool = os.getenv("TELEGRAM_NOTIFY_ENTRY", "true").strip().lower() in ("true", "1", "yes")
    TELEGRAM_NOTIFY_EXIT: bool = os.getenv("TELEGRAM_NOTIFY_EXIT", "true").strip().lower() in ("true", "1", "yes")
    SEC_EDGAR_USER_AGENT: str = os.getenv(
        "SEC_EDGAR_USER_AGENT",
        "StockTrader/1.0 (contact@julietmike.net)"
    )
    BUYOUT_KEYWORDS: list = [
        "go private",
        "going private",
        "buyout",
        "cash tender",
        "tender offer",
        "acquisition agreement",
        "merger agreement",
        "cash offer of",
        "to be acquired for",
        "definitive agreement to be acquired",
        "all-cash transaction",
        "take private",
        "acquired by",
        "agrees to acquire",
        "agree to acquire",
        "agreement to acquire",
    ]
    BUYOUT_PRICE_CEILING_MARGIN_PCT: float = float(
        os.getenv("BUYOUT_PRICE_CEILING_MARGIN_PCT", "0.02")
    )

    @classmethod
    def get_trading_mode(cls) -> str:
        """
        Dynamically reads active TRADING_MODE from screener_config.sqlite with fallback to env.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            conn = None
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                cursor = conn.cursor()
                cursor.execute("SELECT trading_mode FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                if row and row[0]:
                    mode = str(row[0]).strip().upper()
                    if mode in ("DAY", "SWING"):
                        return mode
                logger.warning("Invalid or empty trading_mode=%r in %s; failing closed to DAY", row[0] if row else None, config_db)
                return "DAY"
            except Exception as exc:
                logger.warning("Failed to read trading_mode from %s; failing closed to DAY: %s", config_db, exc)
                return "DAY"
            finally:
                if conn is not None:
                    conn.close()
        env_mode = str(cls.TRADING_MODE or "DAY").strip().upper()
        return env_mode if env_mode in ("DAY", "SWING") else "DAY"

    @classmethod
    def get_trading_enabled(cls) -> bool:
        """
        Dynamically reads active trading_enabled boolean from screener_config.sqlite.
        Defaults to True if database or column does not exist yet.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT trading_enabled FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                conn.close()
                if row and "trading_enabled" in row.keys() and row["trading_enabled"] is not None:
                    return int(row["trading_enabled"]) != 0
            except Exception:
                pass
        return True

    @classmethod
    def get_mode_exit_enforcement_enabled(cls) -> bool:
        """
        Dynamically reads mode_exit_enforcement_enabled boolean from screener_config.sqlite.
        Defaults to False (preserving mode-agnostic Exit Sentinel behavior) if missing.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT mode_exit_enforcement_enabled FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                conn.close()
                if row and "mode_exit_enforcement_enabled" in row.keys() and row["mode_exit_enforcement_enabled"] is not None:
                    return int(row["mode_exit_enforcement_enabled"]) != 0
            except Exception:
                pass
        return os.getenv("MODE_EXIT_ENFORCEMENT_ENABLED", "false").lower() in ("true", "1", "yes")

    @staticmethod
    def _parse_entry_time_ny(raw: object, name: str, default_str: str):
        """Parse strict HH:MM or HH:MM:SS NY time in [09:30:00, 15:50:00] with safe fallback."""
        from datetime import time as dt_time
        import re

        def _parse_strict(val: object):
            if val is None or isinstance(val, bool):
                return None
            if isinstance(val, dt_time):
                return val if val.tzinfo is None else None
            text = str(val).strip()
            if not text:
                return None
            m = re.fullmatch(r"(\d{2}):(\d{2})(?::(\d{2}))?", text)
            if not m:
                return None
            hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or "0")
            if hh > 23 or mm > 59 or ss > 59:
                return None
            t = dt_time(hh, mm, ss)
            if t < dt_time(9, 30, 0) or t > dt_time(15, 50, 0):
                return None
            return t

        parsed = _parse_strict(raw)
        if parsed is not None:
            return parsed
        if raw is not None and str(raw).strip() != "":
            logger.warning("Invalid %s=%r; falling back to default %s", name, raw, default_str)
        return _parse_strict(default_str)

    @classmethod
    def _read_entry_window_pair(cls):
        """Read and cross-validate (entry_start, entry_cutoff) atomically from screener_config.sqlite (read-only)."""
        from datetime import time as dt_time
        default_start = dt_time(9, 45, 0)
        default_cutoff = dt_time(14, 45, 0)
        raw_start = os.getenv("ENTRY_START", "09:45:00")
        raw_cutoff = os.getenv("ENTRY_CUTOFF", "14:45:00")
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(f"file:{config_db}?mode=ro", uri=True, timeout=2.0)
                try:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute("SELECT entry_start, entry_cutoff FROM screener_config WHERE id = 1")
                    row = cursor.fetchone()
                    if row:
                        keys = row.keys()
                        if "entry_start" in keys and row["entry_start"] is not None:
                            raw_start = row["entry_start"]
                        if "entry_cutoff" in keys and row["entry_cutoff"] is not None:
                            raw_cutoff = row["entry_cutoff"]
                finally:
                    conn.close()
            except Exception as e:
                logger.warning("Failed to read entry_start/entry_cutoff from screener_config.sqlite: %s", e)
        start_t = cls._parse_entry_time_ny(raw_start, "entry_start", "09:45:00")
        cutoff_t = cls._parse_entry_time_ny(raw_cutoff, "entry_cutoff", "14:45:00")
        if start_t >= cutoff_t:
            logger.warning(
                "Invalid entry window (%s >= %s); falling back to default 09:45:00 - 14:45:00 NY",
                start_t.strftime("%H:%M:%S"),
                cutoff_t.strftime("%H:%M:%S"),
            )
            return default_start, default_cutoff
        return start_t, cutoff_t

    @classmethod
    def get_entry_window(cls):
        """Return validated atomic (entry_start, entry_cutoff) pair (NY time) from screener_config.sqlite."""
        return cls._read_entry_window_pair()

    @classmethod
    def get_entry_start(cls):
        """Return validated DAY entry_start (NY time) from screener_config.sqlite."""
        return cls.get_entry_window()[0]

    @classmethod
    def get_entry_cutoff(cls):
        """Return validated DAY entry_cutoff (NY time) from screener_config.sqlite."""
        return cls.get_entry_window()[1]

    @classmethod
    def get_allow_scale_in(cls) -> bool:
        """
        Dynamically reads allow_scale_in boolean from screener_config.sqlite.
        Defaults to True (preserving legacy behavior) if column or DB is missing.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                try:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute("SELECT allow_scale_in FROM screener_config WHERE id = 1")
                    row = cursor.fetchone()
                    if row and "allow_scale_in" in row.keys() and row["allow_scale_in"] is not None:
                        return int(row["allow_scale_in"]) != 0
                finally:
                    conn.close()
            except Exception as e:
                logging.getLogger(__name__).warning("Failed to read allow_scale_in from screener_config.sqlite: %s", e)
        return os.getenv("ALLOW_SCALE_IN", "true").lower() in ("true", "1", "yes")

    @classmethod
    def get_min_rvol(cls) -> float:
        """
        Dynamically reads min_rvol from screener_config.sqlite.
        Defaults to 0.5 if column or DB is missing.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                try:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute("SELECT min_rvol FROM screener_config WHERE id = 1")
                    row = cursor.fetchone()
                    if row and "min_rvol" in row.keys() and row["min_rvol"] is not None:
                        return max(0.0, float(row["min_rvol"]))
                finally:
                    conn.close()
            except Exception as e:
                logging.getLogger(__name__).warning("Failed to read min_rvol from screener_config.sqlite: %s", e)
        return float(os.getenv("MIN_RVOL", "0.5"))

    @classmethod
    def get_retention_policy(cls) -> dict:
        """
        Dynamically reads data retention policy settings from screener_config.sqlite.
        Safe defaults keep auto-retention and backup pruning disabled until enabled by operator.
        """
        policy = {
            "retention_enabled": False,
            "deliberations_retention_days": 14,
            "cycles_retention_days": 30,
            "keep_order_linked_deliberations": True,
            "prune_backup_files": False,
        }
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                try:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute("SELECT * FROM screener_config WHERE id = 1")
                    row = cursor.fetchone()
                    if row:
                        keys = row.keys()
                        if "retention_enabled" in keys and row["retention_enabled"] is not None:
                            policy["retention_enabled"] = int(row["retention_enabled"]) != 0
                        if "deliberations_retention_days" in keys and row["deliberations_retention_days"] is not None:
                            policy["deliberations_retention_days"] = max(1, min(365, int(row["deliberations_retention_days"])))
                        if "cycles_retention_days" in keys and row["cycles_retention_days"] is not None:
                            policy["cycles_retention_days"] = max(1, min(365, int(row["cycles_retention_days"])))
                        if "keep_order_linked_deliberations" in keys and row["keep_order_linked_deliberations"] is not None:
                            policy["keep_order_linked_deliberations"] = int(row["keep_order_linked_deliberations"]) != 0
                        if "prune_backup_files" in keys and row["prune_backup_files"] is not None:
                            policy["prune_backup_files"] = int(row["prune_backup_files"]) != 0
                finally:
                    conn.close()
            except Exception as e:
                logging.getLogger(__name__).warning("Failed to read retention policy from screener_config.sqlite: %s", e)
        return policy

    @classmethod
    def get_exit_sentinel_include_broker_import(cls) -> bool:
        """
        Whether L4 Exit Sentinel should manage BROKER_IMPORT manual orders.
        Defaults to False so automated exits do not liquidate manual paper trades.
        """
        return os.getenv("EXIT_SENTINEL_INCLUDE_BROKER_IMPORT", "false").lower() in ("true", "1", "yes")

    @classmethod
    def get_agent_dispatch_interval_seconds(cls) -> int:
        """
        Dynamically reads agent_dispatch_interval_seconds from screener_config.sqlite.
        Clamps to [10, 3600] and falls back to AGENT_DISPATCH_INTERVAL_SECONDS (default 60).
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT agent_dispatch_interval_seconds FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                conn.close()
                if row and "agent_dispatch_interval_seconds" in row.keys() and row["agent_dispatch_interval_seconds"] is not None:
                    val = int(row["agent_dispatch_interval_seconds"])
                    return max(cls.AGENT_DISPATCH_INTERVAL_MIN, min(cls.AGENT_DISPATCH_INTERVAL_MAX, val))
            except Exception:
                pass
        return cls.AGENT_DISPATCH_INTERVAL_SECONDS

    @classmethod
    def get_scan_interval_seconds(cls) -> int:
        """
        Dynamically reads scan_interval_seconds from screener_config.sqlite.
        Clamps to [60, 3600] and falls back to 300 seconds.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT scan_interval_seconds FROM screener_config WHERE id = 1")
                row = cursor.fetchone()
                conn.close()
                if row and "scan_interval_seconds" in row.keys() and row["scan_interval_seconds"] is not None:
                    val = int(row["scan_interval_seconds"])
                    return max(60, min(3600, val))
            except Exception:
                pass
        return 300

    @classmethod
    def get_finnhub_api_key(cls) -> str:
        """
        Dynamically reads finnhub_api_key from screener_config.sqlite,
        falling back to FINNHUB_API_KEY env var.
        """
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                try:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute("SELECT finnhub_api_key FROM screener_config WHERE id = 1")
                    row = cursor.fetchone()
                    if row and "finnhub_api_key" in row.keys() and row["finnhub_api_key"]:
                        val = str(row["finnhub_api_key"]).strip()
                        if val:
                            return val
                finally:
                    conn.close()
            except Exception:
                pass
        return (cls.FINNHUB_API_KEY or "").strip()

    @classmethod
    def get_telegram_settings(cls) -> dict:
        """
        Dynamically reads Telegram alert settings from screener_config.sqlite,
        falling back to TELEGRAM_* env vars when DB/columns/values are absent.
        """
        settings = {
            "bot_token": (cls.TELEGRAM_BOT_TOKEN or "").strip(),
            "chat_id": (cls.TELEGRAM_CHAT_ID or "").strip(),
            "enabled": bool(cls.TELEGRAM_ENABLED),
            "notify_entry": bool(cls.TELEGRAM_NOTIFY_ENTRY),
            "notify_exit": bool(cls.TELEGRAM_NOTIFY_EXIT),
        }
        config_db = cls.SHARED_DATA_DIR / "screener_config.sqlite"
        if config_db.exists():
            conn = None
            try:
                import sqlite3
                conn = sqlite3.connect(str(config_db), timeout=2.0)
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT * FROM screener_config WHERE id = 1").fetchone()
                if row:
                    keys = row.keys()
                    if "telegram_bot_token" in keys and row["telegram_bot_token"] is not None:
                        db_token = str(row["telegram_bot_token"]).strip()
                        if db_token:
                            settings["bot_token"] = db_token
                    if "telegram_chat_id" in keys and row["telegram_chat_id"] is not None:
                        db_chat_id = str(row["telegram_chat_id"]).strip()
                        if db_chat_id:
                            settings["chat_id"] = db_chat_id
                    for col_name, setting_key in (
                        ("telegram_enabled", "enabled"),
                        ("telegram_notify_entry", "notify_entry"),
                        ("telegram_notify_exit", "notify_exit"),
                    ):
                        if col_name in keys and row[col_name] is not None:
                            try:
                                settings[setting_key] = int(row[col_name]) != 0
                            except (TypeError, ValueError):
                                logger.warning("Invalid %s in %s; keeping default %s", col_name, config_db, settings[setting_key])
            except Exception as exc:
                logger.warning("Failed to read Telegram settings from %s: %s", config_db, type(exc).__name__)
            finally:
                if conn is not None:
                    conn.close()
        return settings

    @classmethod
    def ensure_rsa_key(cls) -> Path:
        """
        Ensures a 1024-bit PKCS#1 RSA private key exists for OpenD protocol encryption.
        Stored with 0600 permissions inside OPEND_SESSION_DATA_DIR.
        """
        cls.OPEND_SESSION_DATA_DIR.mkdir(parents=True, exist_ok=True)
        key_path = cls.RSA_KEY_PATH
        if not key_path.exists():
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.hazmat.primitives import serialization
            key = rsa.generate_private_key(public_exponent=65537, key_size=1024)
            pem = key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption()
            )
            key_path.write_bytes(pem)
        try:
            key_path.chmod(0o600)
        except Exception:
            pass
        return key_path

    @classmethod
    def ensure_data_dir(cls) -> None:
        cls.SHARED_DATA_DIR.mkdir(parents=True, exist_ok=True)

    @classmethod
    def validate_secrets(cls) -> None:
        """
        Fail-fast check on startup: raises RuntimeError if mandatory secrets are missing.
        Ensures zero default / fallback secrets in production environments.
        """
        missing = []
        if not cls.PAPERCLIP_BRIDGE_SECRET or not cls.PAPERCLIP_BRIDGE_SECRET.strip():
            missing.append("PAPERCLIP_BRIDGE_SECRET")
        if not cls.BRIDGE_SERVICE_TOKEN or not cls.BRIDGE_SERVICE_TOKEN.strip():
            missing.append("BRIDGE_SERVICE_TOKEN")
        if missing:
            raise RuntimeError(
                f"Missing required security credentials: {', '.join(missing)}. "
                "Bridge L4 must fail-fast on startup when secret tokens are not configured."
            )
        if not cls.PAPERCLIP_API_KEY or not cls.PAPERCLIP_API_KEY.strip():
            logger.error(
                "PAPERCLIP_API_KEY is missing or empty! L1/L2/L3 Paperclip dispatches will fail with SKIPPED_NO_API_KEY."
            )
