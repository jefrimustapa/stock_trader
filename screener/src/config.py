import logging
import math
import os
import sqlite3
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


def _parse_env_float(
    name: str,
    default: Optional[float],
    allow_none: bool = False,
    min_value: Optional[float] = None,
) -> Optional[float]:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return None if allow_none else default
    try:
        val = float(str(raw).strip())
        if math.isfinite(val) and (min_value is None or val >= min_value):
            return val
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid %s=%r; falling back to default %r", name, raw, None if allow_none else default)
    return None if allow_none else default


def _safe_db_float(val) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        parsed = float(val)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def _parse_env_int(
    name: str,
    default: int,
    min_value: int = 1,
    max_value: Optional[int] = None,
) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
        if val >= min_value and (max_value is None or val <= max_value):
            return val
    except (TypeError, ValueError):
        pass
    logger.warning("Invalid %s=%r; falling back to default %d", name, raw, default)
    return default


class ScreenerConfig:
    """Configuration settings for L0 Screener Daemon."""
    OPEND_HOST: str = os.getenv("MOOMOO_OPEND_HOST", "moomoo-opend")
    OPEND_PORT: int = int(os.getenv("MOOMOO_OPEND_PORT", "11111"))
    OPEND_SESSION_DATA_DIR: Path = Path(os.getenv("OPEND_SESSION_DATA_DIR", "/opend_session_data"))
    RSA_KEY_PATH: Path = OPEND_SESSION_DATA_DIR / "rsa_key.pem"
    SHARED_DATA_DIR: Path = Path(os.getenv("SHARED_DATA_DIR", "/app/shared_data"))
    WATCHLIST_PATH: Path = SHARED_DATA_DIR / "watchlist.json"
    QUOTA_DB_PATH: Path = SHARED_DATA_DIR / "quota_tracker.sqlite"
    CONFIG_DB_PATH: Path = SHARED_DATA_DIR / "screener_config.sqlite"
    AGENT_ACTIVITY_DB_PATH: Path = SHARED_DATA_DIR / "agent_activity.sqlite"
    EXCHANGE_CACHE_PATH: Path = SHARED_DATA_DIR / "exchange_cache.json"
    MAX_CANDIDATES_PER_CLUSTER: int = _parse_env_int(
        "MAX_CANDIDATES_PER_CLUSTER", 2, min_value=0, max_value=10
    )
    CLUSTER_CACHE_MAX_AGE_SECONDS: int = 30 * 86400
    DEFAULT_SCAN_INTERVAL_SECONDS: int = _parse_env_int("SCAN_INTERVAL_SECONDS", 300, min_value=60)
    SCAN_INTERVAL_SECONDS: int = DEFAULT_SCAN_INTERVAL_SECONDS
    MAX_KLINE_30D_SYMBOLS: int = int(os.getenv("MAX_KLINE_30D_SYMBOLS", "100"))
    MAX_REALTIME_SUBSCRIPTIONS: int = int(os.getenv("MAX_REALTIME_SUBSCRIPTIONS", "15"))

    # Trading Mode Configuration (HOM-328 / Issue #14 / Blueprint Sec 7)
    TRADING_MODE: str = os.getenv("TRADING_MODE", "DAY").upper().strip()
    if TRADING_MODE not in ("DAY", "SWING"):
        TRADING_MODE = "DAY"
    TRADING_ENABLED: bool = True
    PAUSE_BUYING: bool = False
    SWING_BASELINE_SCHEDULE: str = os.getenv("SWING_BASELINE_SCHEDULE", "09:00,13:00,16:30")
    SWING_EMA_PERIOD: int = int(os.getenv("SWING_EMA_PERIOD", "20"))
    SWING_VOL_SMA_PERIOD: int = int(os.getenv("SWING_VOL_SMA_PERIOD", "50"))

    # Exchange Filtering & Cache (HOM-271)
    ALLOWED_EXCHANGES: Tuple[str, ...] = tuple(
        x.strip() for x in os.getenv("ALLOWED_EXCHANGES", "US_NYSE,US_NASDAQ,US_AMEX").split(",") if x.strip()
    )
    EXCHANGE_CACHE_TTL_SECONDS: int = int(os.getenv("EXCHANGE_CACHE_TTL_SECONDS", "3600"))

    # Cloud Screening Pagination & Pacing (HOM-769)
    DEFAULT_MAX_CLOUD_RESULTS: int = int(os.getenv("MAX_CLOUD_RESULTS", "1000"))
    MAX_CLOUD_RESULTS: int = DEFAULT_MAX_CLOUD_RESULTS
    CLOUD_MAX_RESULTS_PER_QUERY: int = int(os.getenv("CLOUD_MAX_RESULTS_PER_QUERY", "2000"))
    CLOUD_PAGE_SIZE: int = int(os.getenv("CLOUD_PAGE_SIZE", "200"))
    CLOUD_PAGE_DELAY_SECONDS: float = float(os.getenv("CLOUD_PAGE_DELAY_SECONDS", "0.5"))
    CLOUD_RATE_LIMIT_CALLS: int = int(os.getenv("CLOUD_RATE_LIMIT_CALLS", "10"))
    CLOUD_RATE_LIMIT_WINDOW_SECONDS: float = float(os.getenv("CLOUD_RATE_LIMIT_WINDOW_SECONDS", "31.0"))
    CLOUD_MARKET_CAP_BUCKETS: Tuple[float, ...] = (
        1_000_000_000.0,
        3_000_000_000.0,
        10_000_000_000.0,
        50_000_000_000.0,
    )

    # Default configuration values (fallback / env defaults)
    DEFAULT_CLOUD_MIN_PRICE: float = float(_parse_env_float("CLOUD_MIN_PRICE", 10.0, min_value=0.0))
    DEFAULT_CLOUD_MIN_MARKET_CAP: float = float(_parse_env_float("CLOUD_MIN_MARKET_CAP", 1000000000.0, min_value=0.0))  # $1B
    DEFAULT_CLOUD_MIN_ADV20: float = float(_parse_env_float("CLOUD_MIN_ADV20", 1000000.0, min_value=0.0))
    DEFAULT_MOM_MIN_RVOL: float = float(_parse_env_float("MOM_MIN_RVOL", 1.30, min_value=0.0))
    DEFAULT_MOM_MAX_RVOL: float = float(_parse_env_float("MOM_MAX_RVOL", 20.00, min_value=0.0))
    DEFAULT_SETUP_MIN_RVOL: float = float(_parse_env_float("SETUP_MIN_RVOL", 0.50, min_value=0.0))
    DEFAULT_MAX_CANDIDATES_PER_LANE: int = int(os.getenv("MAX_CANDIDATES_PER_LANE", "5"))
    DEFAULT_MAX_BUYING_POWER: float = float(_parse_env_float("MAX_BUYING_POWER", 100000.0, min_value=0.0))

    # Stage 0: Coarse Cloud Screening parameters
    CLOUD_MIN_PRICE: float = DEFAULT_CLOUD_MIN_PRICE
    CLOUD_HARD_MIN_PRICE: float = 5.0
    CLOUD_MIN_MARKET_CAP: float = DEFAULT_CLOUD_MIN_MARKET_CAP
    CLOUD_HARD_MIN_MARKET_CAP: float = 500_000_000.0  # $500M
    CLOUD_MIN_ADV20: float = DEFAULT_CLOUD_MIN_ADV20
    CLOUD_MIN_PRICE_TO_52W_HIGH: float = float(_parse_env_float("CLOUD_MIN_PRICE_TO_52W_HIGH", -0.25))

    # Global Mode Presets (HOM-769 follow-up: DAY vs SWING)
    MODE_PRESETS: dict = {
        "SWING": {
            "cloud_min_price_to_52w_high": float(
                _parse_env_float("SWING_CLOUD_MIN_PRICE_TO_52W_HIGH", CLOUD_MIN_PRICE_TO_52W_HIGH)
            ),
            "mom_min_rvol": float(_parse_env_float("SWING_MOM_MIN_RVOL", 1.30, min_value=0.0)),
            "mom_max_change_pct": float(_parse_env_float("SWING_MOM_MAX_CHANGE_PCT", 15.0, min_value=0.0)),
            "min_volatility_pct": float(_parse_env_float("SWING_MIN_VOLATILITY_PCT", 0.015, min_value=0.0)),
            "max_volatility_pct": float(_parse_env_float("SWING_MAX_VOLATILITY_PCT", 0.05, min_value=0.0)),
            "lane_priority": ("SETUP", "MOMENTUM"),
        },
        "DAY": {
            "cloud_min_price_to_52w_high": _parse_env_float(
                "DAY_CLOUD_MIN_PRICE_TO_52W_HIGH", None, allow_none=True
            ),
            "mom_min_rvol": float(_parse_env_float("DAY_MOM_MIN_RVOL", 1.50, min_value=0.0)),
            "mom_max_change_pct": float(_parse_env_float("DAY_MOM_MAX_CHANGE_PCT", 15.0, min_value=0.0)),
            "min_volatility_pct": float(_parse_env_float("DAY_MIN_VOLATILITY_PCT", 0.03, min_value=0.0)),
            "max_volatility_pct": None,
            "lane_priority": ("MOMENTUM", "SETUP"),
        },
    }

    _min_rvol_db_override: bool = False

    @classmethod
    def get_max_candidates_per_cluster(cls) -> int:
        """Return validated per-lane cluster cap (0 disables, range 0..10, fallback 2)."""
        raw = getattr(cls, "MAX_CANDIDATES_PER_CLUSTER", 2)
        if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
            logger.warning("Invalid MAX_CANDIDATES_PER_CLUSTER=%r; falling back to 2", raw)
            return 2
        try:
            val = int(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid MAX_CANDIDATES_PER_CLUSTER=%r; falling back to 2", raw)
            return 2
        if val < 0 or val > 10:
            logger.warning("MAX_CANDIDATES_PER_CLUSTER=%r out of [0, 10]; falling back to 2", val)
            return 2
        return val

    @classmethod
    def get_mode_preset(cls, mode: str | None = None) -> dict:
        """Returns the active screening preset for DAY or SWING mode."""
        key = str(mode or cls.TRADING_MODE or "DAY").strip().upper()
        if key not in cls.MODE_PRESETS:
            key = "DAY"
        return cls.MODE_PRESETS[key]

    @classmethod
    def get_effective_mom_min_rvol(cls, mode: str | None = None) -> float:
        """Return active Momentum min RVOL: explicit user DB override wins over mode preset."""
        if cls._min_rvol_db_override:
            raw = cls.MOM_MIN_RVOL
            if not isinstance(raw, bool):
                try:
                    val = float(raw)
                    if math.isfinite(val) and val >= 0.0:
                        return val
                except (TypeError, ValueError):
                    pass
            logger.warning("Invalid MOM_MIN_RVOL override %r; falling back to mode preset.", raw)
        preset = cls.get_mode_preset(mode)
        preset_val = _safe_db_float(preset.get("mom_min_rvol"))
        if preset_val is not None and preset_val >= 0.0:
            return preset_val
        key = str(mode or cls.TRADING_MODE or "DAY").strip().upper()
        return 1.30 if key == "SWING" else 1.50

    @classmethod
    def get_setup_min_rvol(cls) -> float:
        """Return validated SETUP lane minimum RVOL (decoupled from MOM_MIN_RVOL)."""
        raw = cls.SETUP_MIN_RVOL
        if not isinstance(raw, bool):
            try:
                val = float(raw)
                if math.isfinite(val) and val >= 0.0:
                    if val >= float(cls.SETUP_MAX_RVOL):
                        logger.warning(
                            "SETUP_MIN_RVOL=%.2f >= SETUP_MAX_RVOL=%.2f; SETUP lane will match no symbols.",
                            val,
                            float(cls.SETUP_MAX_RVOL),
                        )
                    return val
            except (TypeError, ValueError):
                pass
        logger.warning("Invalid SETUP_MIN_RVOL=%r; falling back to default 0.50.", raw)
        return 0.50

    # Lane 1: MOMENTUM (Breakout / Expansion)
    MOM_MIN_CHANGE_PCT: float = 1.50
    MOM_MAX_CHANGE_PCT: float = 15.00
    MOM_MIN_RVOL: float = DEFAULT_MOM_MIN_RVOL
    MOM_MAX_RVOL: float = DEFAULT_MOM_MAX_RVOL
    MOM_MIN_RS_SPY: float = 0.00

    # Lane 2: SETUP (VCP / Wyckoff Accumulation)
    SETUP_MIN_CHANGE_PCT: float = -1.50
    SETUP_MAX_CHANGE_PCT: float = 1.50
    SETUP_MIN_52W_DIST: float = -0.10  # within 10% of 52W high
    SETUP_MIN_RVOL: float = DEFAULT_SETUP_MIN_RVOL
    SETUP_MAX_RVOL: float = 1.10
    SETUP_MAX_BBW: float = 0.100  # Bollinger Band Width <= 0.10
    SETUP_MAX_ATR_PCT: float = 0.030  # ATR(14) / Price <= 3.0%

    # K-line Enrichment & Quota Budgeting
    MAX_CANDIDATES_PER_LANE: int = DEFAULT_MAX_CANDIDATES_PER_LANE
    MAX_BUYING_POWER: float = DEFAULT_MAX_BUYING_POWER
    MAX_NEW_SYMBOLS_PER_DAY: int = int(os.getenv("MAX_NEW_SYMBOLS_PER_DAY", "4"))

    @classmethod
    def ensure_data_dir(cls) -> None:
        try:
            cls.SHARED_DATA_DIR.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.debug("Could not create data dir %s: %s", cls.SHARED_DATA_DIR, e)

    @classmethod
    def reset_to_defaults(cls) -> None:
        """Resets active config state to default environment values."""
        cls.CLOUD_MIN_PRICE = cls.DEFAULT_CLOUD_MIN_PRICE
        cls.CLOUD_HARD_MIN_PRICE = 5.0
        cls.CLOUD_MIN_MARKET_CAP = cls.DEFAULT_CLOUD_MIN_MARKET_CAP
        cls.CLOUD_HARD_MIN_MARKET_CAP = 500_000_000.0
        cls.CLOUD_MIN_ADV20 = cls.DEFAULT_CLOUD_MIN_ADV20
        cls.MOM_MIN_RVOL = cls.DEFAULT_MOM_MIN_RVOL
        cls.MOM_MAX_RVOL = cls.DEFAULT_MOM_MAX_RVOL
        cls.SETUP_MIN_RVOL = cls.DEFAULT_SETUP_MIN_RVOL
        cls._min_rvol_db_override = False
        cls.MAX_CANDIDATES_PER_LANE = cls.DEFAULT_MAX_CANDIDATES_PER_LANE
        cls.MAX_CLOUD_RESULTS = cls.DEFAULT_MAX_CLOUD_RESULTS
        cls.MAX_BUYING_POWER = cls.DEFAULT_MAX_BUYING_POWER
        default_mode = os.getenv("TRADING_MODE", "DAY").upper().strip()
        cls.TRADING_MODE = default_mode if default_mode in ("DAY", "SWING") else "DAY"
        cls.TRADING_ENABLED = True
        cls.PAUSE_BUYING = False
        cls.SCAN_INTERVAL_SECONDS = cls.DEFAULT_SCAN_INTERVAL_SECONDS

    @classmethod
    def load_active_config(cls) -> dict:
        """
        Dynamically reads active screening configuration from SQLite database.
        Enforces hard safety floor (min_price >= $1.00) and candidate lane limits (1-20).
        If database or row is missing, resets to environment defaults.
        Returns active configuration dictionary.
        """
        cls.ensure_data_dir()

        if not cls.CONFIG_DB_PATH.exists():
            cls.reset_to_defaults()
            return {
                "min_price": cls.CLOUD_MIN_PRICE,
                "min_market_cap": cls.CLOUD_MIN_MARKET_CAP,
                "min_volume": cls.CLOUD_MIN_ADV20,
                "min_rvol": cls.get_effective_mom_min_rvol(cls.TRADING_MODE),
                "max_rvol": cls.MOM_MAX_RVOL,
                "max_candidates_per_lane": cls.MAX_CANDIDATES_PER_LANE,
                "max_cloud_results": cls.MAX_CLOUD_RESULTS,
                "max_buying_power": cls.MAX_BUYING_POWER,
                "trading_mode": cls.TRADING_MODE,
                "trading_enabled": cls.TRADING_ENABLED,
                "pause_buying": cls.PAUSE_BUYING,
                "scan_interval_seconds": cls.SCAN_INTERVAL_SECONDS,
            }

        conn = None
        try:
            conn = sqlite3.connect(str(cls.CONFIG_DB_PATH), timeout=5.0)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM screener_config WHERE id = 1"
            )
            row = cursor.fetchone()
            cls._min_rvol_db_override = False
            if row:
                min_p = _safe_db_float(row["min_price"])
                min_cap = _safe_db_float(row["min_market_cap"])
                min_vol = _safe_db_float(row["min_volume"])
                min_rv = _safe_db_float(row["min_rvol"])
                max_rv = _safe_db_float(row["max_rvol"])

                # Enforce safety bounds
                if min_p is not None and min_p >= 1.0:
                    cls.CLOUD_MIN_PRICE = min_p
                    cls.CLOUD_HARD_MIN_PRICE = min_p
                if min_cap is not None and min_cap >= 10_000_000.0:
                    cls.CLOUD_MIN_MARKET_CAP = min_cap
                    cls.CLOUD_HARD_MIN_MARKET_CAP = min_cap
                if min_vol is not None and min_vol >= 50_000.0:
                    cls.CLOUD_MIN_ADV20 = min_vol
                updated_by_val = (
                    str(row["updated_by"]).strip().lower()
                    if "updated_by" in row.keys() and row["updated_by"] is not None
                    else ""
                )
                has_explicit_flag = "min_rvol_override" in row.keys()
                min_rv_valid = min_rv is not None and min_rv >= 0.0
                if min_rv_valid:
                    cls.MOM_MIN_RVOL = min_rv
                    if has_explicit_flag:
                        try:
                            raw_flag = row["min_rvol_override"]
                            cls._min_rvol_db_override = (
                                int(raw_flag or 0) != 0 if not isinstance(raw_flag, bool) else raw_flag
                            )
                        except (ValueError, TypeError) as e:
                            logger.warning("Invalid min_rvol_override in db: %r (%s)", row["min_rvol_override"], e)
                    elif updated_by_val and updated_by_val != "system" and abs(min_rv - 0.50) > 1e-6:
                        # Legacy DBs share row-level updated_by across unrelated toggles
                        # (trading_mode / pause_buying); ignore untouched 0.50 system seed.
                        cls._min_rvol_db_override = True
                else:
                    logger.warning("Invalid min_rvol in db: %r, keeping %s", row["min_rvol"], cls.MOM_MIN_RVOL)
                compare_min = min_rv if min_rv_valid else cls.get_effective_mom_min_rvol(cls.TRADING_MODE)
                if max_rv is not None and max_rv >= compare_min:
                    cls.MOM_MAX_RVOL = max_rv
                elif max_rv is None or max_rv < compare_min:
                    logger.warning("Invalid max_rvol in db: %r (min=%.2f), keeping %s", row["max_rvol"], compare_min, cls.MOM_MAX_RVOL)

                if "max_candidates_per_lane" in row.keys() and row["max_candidates_per_lane"] is not None:
                    try:
                        max_lane = int(row["max_candidates_per_lane"])
                        if 1 <= max_lane <= 20:
                            cls.MAX_CANDIDATES_PER_LANE = max_lane
                        else:
                            logger.warning("max_candidates_per_lane %s out of bounds [1, 20], keeping %s", max_lane, cls.MAX_CANDIDATES_PER_LANE)
                    except (ValueError, TypeError) as e:
                        logger.warning("Invalid max_candidates_per_lane in db: %s", e)

                if "max_cloud_results" in row.keys() and row["max_cloud_results"] is not None:
                    try:
                        max_cloud = int(row["max_cloud_results"])
                        if 100 <= max_cloud <= 10000:
                            cls.MAX_CLOUD_RESULTS = max_cloud
                        else:
                            logger.warning("max_cloud_results %s out of bounds [100, 10000], keeping %s", max_cloud, cls.MAX_CLOUD_RESULTS)
                    except (ValueError, TypeError) as e:
                        logger.warning("Invalid max_cloud_results in db: %s", e)

                if "max_buying_power" in row.keys() and row["max_buying_power"] is not None:
                    try:
                        max_bp = float(row["max_buying_power"])
                        if max_bp >= 50.0:
                            cls.MAX_BUYING_POWER = max_bp
                        else:
                            logger.warning("max_buying_power %s below floor 50.0, keeping %s", max_bp, cls.MAX_BUYING_POWER)
                    except (ValueError, TypeError) as e:
                        logger.warning("Invalid max_buying_power in db: %s", e)

                if "trading_mode" in row.keys() and row["trading_mode"] is not None:
                    mode = str(row["trading_mode"]).strip().upper()
                    if mode in ("DAY", "SWING"):
                        cls.TRADING_MODE = mode
                    else:
                        logger.warning("Invalid trading_mode in db: %s, keeping %s", mode, cls.TRADING_MODE)

                if "trading_enabled" in row.keys() and row["trading_enabled"] is not None:
                    try:
                        cls.TRADING_ENABLED = int(row["trading_enabled"]) != 0
                    except (ValueError, TypeError) as e:
                        logger.warning("Invalid trading_enabled in db: %s", e)

                if "pause_buying" in row.keys() and row["pause_buying"] is not None:
                    try:
                        cls.PAUSE_BUYING = int(row["pause_buying"]) != 0
                    except (ValueError, TypeError) as e:
                        logger.warning("Invalid pause_buying in db: %s", e)

                if "scan_interval_seconds" in row.keys() and row["scan_interval_seconds"] is not None:
                    try:
                        scan_iv = int(row["scan_interval_seconds"])
                        if 60 <= scan_iv <= 3600:
                            cls.SCAN_INTERVAL_SECONDS = scan_iv
                        else:
                            logger.warning("scan_interval_seconds %s out of bounds [60, 3600], keeping %s", scan_iv, cls.SCAN_INTERVAL_SECONDS)
                    except (ValueError, TypeError) as e:
                        logger.warning("Invalid scan_interval_seconds in db: %s", e)
            else:
                cls.reset_to_defaults()

        except Exception as e:
            logger.warning("Could not read dynamic screener config from %s: %s", cls.CONFIG_DB_PATH, e)
        finally:
            if conn is not None:
                conn.close()

        return {
            "min_price": cls.CLOUD_MIN_PRICE,
            "min_market_cap": cls.CLOUD_MIN_MARKET_CAP,
            "min_volume": cls.CLOUD_MIN_ADV20,
            "min_rvol": cls.get_effective_mom_min_rvol(cls.TRADING_MODE),
            "max_rvol": cls.MOM_MAX_RVOL,
            "max_candidates_per_lane": cls.MAX_CANDIDATES_PER_LANE,
            "max_cloud_results": cls.MAX_CLOUD_RESULTS,
            "max_buying_power": cls.MAX_BUYING_POWER,
            "trading_mode": cls.TRADING_MODE,
            "trading_enabled": cls.TRADING_ENABLED,
            "pause_buying": cls.PAUSE_BUYING,
            "scan_interval_seconds": cls.SCAN_INTERVAL_SECONDS,
        }

