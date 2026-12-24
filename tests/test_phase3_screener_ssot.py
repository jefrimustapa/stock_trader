import os
import sqlite3
from pathlib import Path
from unittest.mock import patch

from screener.src.cloud_screener import CloudScreener
from screener.src.config import ScreenerConfig, _parse_env_float
from screener.src.schemas import QuotaStatus


def _write_config_db(db_path: Path, min_rvol, max_rvol=20.0, trading_mode="DAY", updated_by="operator"):
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE screener_config (
                id INTEGER PRIMARY KEY,
                min_price REAL,
                min_market_cap REAL,
                min_volume REAL,
                min_rvol REAL,
                max_rvol REAL,
                max_candidates_per_lane INTEGER,
                max_cloud_results INTEGER,
                max_buying_power REAL,
                trading_mode TEXT,
                trading_enabled INTEGER,
                updated_by TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO screener_config VALUES (1, 10.0, 1000000000.0, 1000000.0, ?, ?, 5, 1000, 100000.0, ?, 1, ?)
            """,
            (min_rvol, max_rvol, trading_mode, updated_by),
        )
        conn.commit()


def test_parse_env_float_handles_blank_and_invalid():
    with patch.dict(os.environ, {"TEST_F": ""}):
        assert _parse_env_float("TEST_F", 1.50) == 1.50
        assert _parse_env_float("TEST_F", None, allow_none=True) is None
    with patch.dict(os.environ, {"TEST_F": "nan"}):
        assert _parse_env_float("TEST_F", 1.50) == 1.50
    with patch.dict(os.environ, {"TEST_F": "bad"}):
        assert _parse_env_float("TEST_F", 1.30) == 1.30
    with patch.dict(os.environ, {"TEST_F": "2.25"}):
        assert _parse_env_float("TEST_F", 1.50) == 2.25


def test_day_sqlite_user_override_vs_system_seed(tmp_path):
    db_path = tmp_path / "screener_config.sqlite"
    orig_dir = ScreenerConfig.SHARED_DATA_DIR
    orig_db = ScreenerConfig.CONFIG_DB_PATH
    try:
        ScreenerConfig.SHARED_DATA_DIR = tmp_path
        ScreenerConfig.CONFIG_DB_PATH = db_path
        ScreenerConfig.reset_to_defaults()
        assert ScreenerConfig.get_effective_mom_min_rvol("DAY") == 1.50
        assert ScreenerConfig.get_effective_mom_min_rvol("SWING") == 1.30

        # System seed (0.50) must NOT override DAY/SWING presets — with updated_by="system" or "operator"
        _write_config_db(db_path, min_rvol=0.50, trading_mode="DAY", updated_by="system")
        ScreenerConfig.load_active_config()
        assert ScreenerConfig._min_rvol_db_override is False
        assert ScreenerConfig.get_effective_mom_min_rvol("DAY") == 1.50
        assert ScreenerConfig.get_effective_mom_min_rvol("SWING") == 1.30

        db_path.unlink()
        _write_config_db(db_path, min_rvol=0.50, trading_mode="DAY", updated_by="operator")
        ScreenerConfig.load_active_config()
        assert ScreenerConfig._min_rvol_db_override is False
        assert ScreenerConfig.get_effective_mom_min_rvol("DAY") == 1.50
        assert ScreenerConfig.get_effective_mom_min_rvol("SWING") == 1.30

        # Missing DB file returns mode preset min_rvol consistently
        db_path.unlink()
        missing_cfg = ScreenerConfig.load_active_config()
        assert missing_cfg["min_rvol"] == 1.50
        assert ScreenerConfig._min_rvol_db_override is False

        # Explicit user override MUST apply in DAY mode
        _write_config_db(db_path, min_rvol=1.10, trading_mode="DAY", updated_by="operator")
        ScreenerConfig.load_active_config()
        assert ScreenerConfig._min_rvol_db_override is True
        assert ScreenerConfig.get_effective_mom_min_rvol("DAY") == 1.10

        screener = CloudScreener(quota_tracker=None, output_file=tmp_path / "watchlist.json", trading_mode="DAY")
        stock = {
            "symbol": "US.TEST",
            "change_pct": 4.0,
            "rvol_15m": 1.25,
            "rs_spy": 1.5,
            "dist_52w_high": -0.05,
            "price": 50.0,
            "high": 52.0,
            "low": 49.0,
            "open": 50.0,
            "prev_close": 48.0,
        }
        kept = screener.evaluate_momentum_lane([stock])
        assert len(kept) == 1
        assert kept[0]["symbol"] == "US.TEST"

        # reset_to_defaults clears override flag
        ScreenerConfig.reset_to_defaults()
        assert ScreenerConfig._min_rvol_db_override is False
        assert ScreenerConfig.get_effective_mom_min_rvol("DAY") == 1.50
    finally:
        ScreenerConfig.SHARED_DATA_DIR = orig_dir
        ScreenerConfig.CONFIG_DB_PATH = orig_db
        ScreenerConfig.reset_to_defaults()


def test_setup_min_rvol_decoupled_and_validated():
    orig_mom = ScreenerConfig.MOM_MIN_RVOL
    orig_setup = ScreenerConfig.SETUP_MIN_RVOL
    try:
        ScreenerConfig.MOM_MIN_RVOL = 2.0
        ScreenerConfig.SETUP_MIN_RVOL = 0.60
        assert ScreenerConfig.get_setup_min_rvol() == 0.60

        ScreenerConfig.SETUP_MIN_RVOL = float("nan")
        assert ScreenerConfig.get_setup_min_rvol() == 0.50
        ScreenerConfig.SETUP_MIN_RVOL = True
        assert ScreenerConfig.get_setup_min_rvol() == 0.50
        ScreenerConfig.SETUP_MIN_RVOL = -1.0
        assert ScreenerConfig.get_setup_min_rvol() == 0.50
    finally:
        ScreenerConfig.MOM_MIN_RVOL = orig_mom
        ScreenerConfig.SETUP_MIN_RVOL = orig_setup


def test_quota_status_default_and_compose_parameterization():
    q = QuotaStatus(kline_30d_used=0, kline_30d_remaining=100)
    assert q.realtime_remaining == 100

    compose_path = Path(__file__).resolve().parents[1] / "docker-compose.yml"
    compose_text = compose_path.read_text(encoding="utf-8")
    assert "SCAN_INTERVAL_SECONDS=${SCAN_INTERVAL_SECONDS:-300}" in compose_text
    assert "DAY_MOM_MIN_RVOL=${DAY_MOM_MIN_RVOL:-1.50}" in compose_text
    assert "SETUP_MIN_RVOL=${SETUP_MIN_RVOL:-0.50}" in compose_text
    assert "SWING_CLOUD_MIN_PRICE_TO_52W_HIGH=${SWING_CLOUD_MIN_PRICE_TO_52W_HIGH:--0.25}" in compose_text
