import uuid
from datetime import datetime, time
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bridge.src.hard_rules import (
    HardRuleViolation,
    HardRulesEngine,
    OrderRequest,
)
from bridge.src.routes import trade as trade_routes

NY_TZ = ZoneInfo("America/New_York")

HALF_DAY_SCHEDULE = {
    "date": "2026-12-24",
    "is_trading_day": True,
    "trade_date_type": "MORNING",
    "is_early_close": True,
    "regular_open": time(9, 30, 0),
    "regular_close": time(13, 0, 0),
    "day_eod_cutoff": time(12, 50, 0),
    "source": "moomoo_opend",
}

HALF_DAY_ISO_SCHEDULE = {
    "date": "2026-12-24",
    "is_trading_day": True,
    "trade_date_type": "MORNING",
    "is_early_close": True,
    "regular_open": "09:30:00",
    "regular_close": "13:00:00",
    "day_eod_cutoff": "12:50:00",
    "source": "moomoo_opend",
}

FULL_DAY_SCHEDULE = {
    "date": "2026-12-28",
    "is_trading_day": True,
    "trade_date_type": "WHOLE",
    "is_early_close": False,
    "regular_open": time(9, 30, 0),
    "regular_close": time(16, 0, 0),
    "day_eod_cutoff": time(15, 50, 0),
    "source": "moomoo_opend",
}

CLOSED_SCHEDULE = {
    "date": "2026-12-25",
    "is_trading_day": False,
    "trade_date_type": "CLOSED",
    "is_early_close": False,
    "regular_open": None,
    "regular_close": None,
    "day_eod_cutoff": None,
    "source": "moomoo_opend",
}

AFTERNOON_SCHEDULE = {
    "date": "2026-12-29",
    "is_trading_day": True,
    "trade_date_type": "AFTERNOON",
    "is_early_close": False,
    "regular_open": time(13, 0, 0),
    "regular_close": time(16, 0, 0),
    "day_eod_cutoff": time(15, 50, 0),
    "source": "moomoo_opend",
}


def _ny(y: int, m: int, d: int, hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, ss, tzinfo=NY_TZ)


def _make_order(mode: str = "DAY", side: str = "BUY") -> OrderRequest:
    return OrderRequest(
        client_order_id=str(uuid.uuid4()),
        symbol="US.NVDA",
        quantity=10,
        entry_price=100.0,
        stop_loss_price=98.0,
        order_side=side,
        time_in_force="GTC" if mode == "SWING" else "DAY",
        trading_mode=mode,
    )


@pytest.fixture
def engine(tmp_path: Path) -> HardRulesEngine:
    return HardRulesEngine(tmp_path / "hard_rules.db")


class TestRule6RegressionHalfDay:
    """Regression: must fail on old hardcoded 14:45 / 16:00 implementation."""

    def test_half_day_day_buy_rejected_at_1227_ny(self, engine: HardRulesEngine):
        order = _make_order("DAY", "BUY")
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                check_time_ny=_ny(2026, 12, 24, 12, 27, 0),
                order=order,
                session_schedule=HALF_DAY_SCHEDULE,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "11:50:00" in exc.value.message

    def test_half_day_swing_buy_rejected_at_1300_ny(self, engine: HardRulesEngine):
        order = _make_order("SWING", "BUY")
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                check_time_ny=_ny(2026, 12, 24, 13, 0, 0),
                order=order,
                session_schedule=HALF_DAY_SCHEDULE,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "13:00:00" in exc.value.message


class TestRule6BoundaryValues:
    @pytest.mark.parametrize(
        "hh,mm,ss,should_pass",
        [
            (9, 44, 59, False),
            (9, 45, 0, True),
            (11, 49, 59, True),
            (11, 50, 0, False),
            (12, 27, 0, False),
        ],
    )
    def test_day_buy_half_day_bva(self, engine, hh, mm, ss, should_pass):
        order = _make_order("DAY", "BUY")
        dt = _ny(2026, 12, 24, hh, mm, ss)
        if should_pass:
            engine.validate_rule6_trading_window(dt, order=order, session_schedule=HALF_DAY_SCHEDULE)
        else:
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(dt, order=order, session_schedule=HALF_DAY_SCHEDULE)
            assert exc.value.rule_code == "RULE_6"

    @pytest.mark.parametrize("mode,side", [("SWING", "BUY"), ("DAY", "SELL"), ("SWING", "SELL")])
    @pytest.mark.parametrize(
        "hh,mm,ss,should_pass",
        [
            (9, 29, 59, False),
            (9, 30, 0, True),
            (12, 59, 59, True),
            (13, 0, 0, False),
        ],
    )
    def test_swing_and_sell_half_day_bva(self, engine, mode, side, hh, mm, ss, should_pass):
        order = _make_order(mode, side)
        dt = _ny(2026, 12, 24, hh, mm, ss)
        if should_pass:
            engine.validate_rule6_trading_window(dt, order=order, session_schedule=HALF_DAY_SCHEDULE)
        else:
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(dt, order=order, session_schedule=HALF_DAY_SCHEDULE)
            assert exc.value.rule_code == "RULE_6"

    @pytest.mark.parametrize(
        "mode,side,hh,mm,ss,should_pass",
        [
            ("DAY", "BUY", 14, 44, 59, True),
            ("DAY", "BUY", 14, 45, 0, False),
            ("SWING", "BUY", 15, 59, 59, True),
            ("SWING", "BUY", 16, 0, 0, False),
            ("DAY", "SELL", 15, 59, 59, True),
            ("DAY", "SELL", 16, 0, 0, False),
        ],
    )
    def test_full_day_schedule_bva(self, engine, mode, side, hh, mm, ss, should_pass):
        order = _make_order(mode, side)
        dt = _ny(2026, 12, 28, hh, mm, ss)
        if should_pass:
            engine.validate_rule6_trading_window(dt, order=order, session_schedule=FULL_DAY_SCHEDULE)
        else:
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(dt, order=order, session_schedule=FULL_DAY_SCHEDULE)
            assert exc.value.rule_code == "RULE_6"

    def test_none_schedule_fails_closed_for_buy_and_allows_weekday_sell(self, engine):
        # BUY must fail closed when session_schedule is None
        for mode in ("DAY", "SWING"):
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 28, 10, 0, 0),
                    order=_make_order(mode, "BUY"),
                    session_schedule=None,
                )
            assert exc.value.rule_code == "RULE_6"
            assert "SCHEDULE_UNAVAILABLE" in exc.value.message

        # Protective SELL allowed during weekday regular hours [09:30, 16:00)
        engine.validate_rule6_trading_window(
            _ny(2026, 12, 28, 10, 0, 0),
            order=_make_order("DAY", "SELL"),
            session_schedule=None,
        )
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 28, 16, 0, 0),
                order=_make_order("DAY", "SELL"),
                session_schedule=None,
            )
        assert exc.value.rule_code == "RULE_6"

    def test_unverified_source_allowlist_blocks_buy_allows_weekday_sell(self, engine):
        for bad_source in ("", "stale_cache", "unknown"):
            sched = dict(FULL_DAY_SCHEDULE, source=bad_source)
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 28, 10, 0, 0),
                    order=_make_order("DAY", "BUY"),
                    session_schedule=sched,
                )
            assert exc.value.rule_code == "RULE_6"
            assert "SCHEDULE_UNAVAILABLE" in exc.value.message

            # Protective SELL stays allowed on weekday regular hours
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 28, 10, 0, 0),
                order=_make_order("DAY", "SELL"),
                session_schedule=sched,
            )


class TestRule6Branches:
    def test_closed_day_rejects_buy_and_sell(self, engine: HardRulesEngine):
        for mode, side in [("DAY", "BUY"), ("SWING", "BUY"), ("DAY", "SELL")]:
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 25, 10, 0, 0),
                    order=_make_order(mode, side),
                    session_schedule=CLOSED_SCHEDULE,
                )
            assert exc.value.rule_code == "RULE_6"
            assert "CLOSED" in exc.value.message

    def test_iso_string_schedule_supported(self, engine: HardRulesEngine):
        order = _make_order("DAY", "BUY")
        engine.validate_rule6_trading_window(
            _ny(2026, 12, 24, 11, 49, 59),
            order=order,
            session_schedule=HALF_DAY_ISO_SCHEDULE,
        )
        with pytest.raises(HardRuleViolation):
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 24, 11, 50, 0),
                order=order,
                session_schedule=HALF_DAY_ISO_SCHEDULE,
            )

    def test_afternoon_open_shifts_day_start(self, engine: HardRulesEngine):
        order = _make_order("DAY", "BUY")
        with pytest.raises(HardRuleViolation):
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 29, 13, 14, 59),
                order=order,
                session_schedule=AFTERNOON_SCHEDULE,
            )
        engine.validate_rule6_trading_window(
            _ny(2026, 12, 29, 13, 15, 0),
            order=order,
            session_schedule=AFTERNOON_SCHEDULE,
        )

    def test_invalid_schedule_fields_fail_closed_with_warning(self, engine, caplog):
        bad_schedule = {
            "date": "2026-12-28",
            "is_trading_day": True,
            "regular_open": "bad-time",
            "regular_close": "99:99:99",
            "day_eod_cutoff": None,
            "source": "moomoo_opend",
        }
        order = _make_order("DAY", "BUY")
        with caplog.at_level("WARNING"):
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 28, 10, 0, 0),
                    order=order,
                    session_schedule=bad_schedule,
                )
        assert exc.value.rule_code == "RULE_6"
        assert "INVALID_SCHEDULE" in exc.value.message
        assert any("Invalid" in r.message or "Malformed" in r.message for r in caplog.records)

    def test_partial_early_close_fails_closed_missing_eod(self, engine: HardRulesEngine, caplog):
        partial = {
            "date": "2026-12-24",
            "is_trading_day": True,
            "trade_date_type": "MORNING",
            "regular_open": "09:30:00",
            "regular_close": "13:00:00",
            "day_eod_cutoff": None,
            "source": "moomoo_opend",
        }
        order = _make_order("DAY", "BUY")
        with caplog.at_level("WARNING"):
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(_ny(2026, 12, 24, 11, 50, 0), order=order, session_schedule=partial)
        assert exc.value.rule_code == "RULE_6"
        assert "INVALID_SCHEDULE" in exc.value.message

    def test_fallback_source_schedule_fails_closed(self, engine: HardRulesEngine):
        fallback_sched = {
            "date": "2026-12-24",
            "is_trading_day": True,
            "trade_date_type": "FALLBACK",
            "regular_open": time(9, 30, 0),
            "regular_close": time(16, 0, 0),
            "day_eod_cutoff": time(15, 50, 0),
            "source": "fallback",
        }
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 24, 10, 0, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=fallback_sched,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "SCHEDULE_UNAVAILABLE" in exc.value.message

    def test_non_dict_schedule_fails_closed(self, engine: HardRulesEngine):
        for bad in ["bad", ["x"], 123]:
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 24, 10, 0, 0),
                    order=_make_order("DAY", "BUY"),
                    session_schedule=bad,
                )
            assert exc.value.rule_code == "RULE_6"
            assert "INVALID_SCHEDULE" in exc.value.message
            # Protective SELL stays allowed during weekday regular hours on non-dict schedule
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 24, 10, 0, 0),
                order=_make_order("DAY", "SELL"),
                session_schedule=bad,
            )

    def test_invalid_or_missing_is_trading_day_fails_closed(self, engine: HardRulesEngine):
        for bad_val in [None, float("nan"), "unknown"]:
            sched = {
                "date": "2026-12-24",
                "is_trading_day": bad_val,
                "regular_open": "09:30:00",
                "regular_close": "13:00:00",
                "day_eod_cutoff": "12:50:00",
                "source": "moomoo_opend",
            }
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 24, 10, 0, 0),
                    order=_make_order("DAY", "BUY"),
                    session_schedule=sched,
                )
            assert exc.value.rule_code == "RULE_6"
            assert "INVALID_SCHEDULE" in exc.value.message

    def test_missing_or_garbage_date_fails_closed(self, engine: HardRulesEngine):
        for bad_date in [None, "", "2026-12-24garbage"]:
            sched = {
                "date": bad_date,
                "is_trading_day": True,
                "regular_open": "09:30:00",
                "regular_close": "13:00:00",
                "day_eod_cutoff": "12:50:00",
                "source": "moomoo_opend",
            }
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 24, 10, 0, 0),
                    order=_make_order("DAY", "BUY"),
                    session_schedule=sched,
                )
            assert exc.value.rule_code == "RULE_6"
            assert "INVALID_SCHEDULE" in exc.value.message

    def test_short_session_fails_closed_window_too_short(self, engine: HardRulesEngine):
        short_sched = {
            "date": "2026-12-29",
            "is_trading_day": True,
            "trade_date_type": "AFTERNOON",
            "regular_open": "13:00:00",
            "regular_close": "14:00:00",
            "day_eod_cutoff": "13:50:00",
            "source": "moomoo_opend",
        }
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 29, 13, 20, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=short_sched,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "WINDOW_TOO_SHORT" in exc.value.message

    def test_weekend_schedule_rejects_with_weekend_reason(self, engine: HardRulesEngine):
        weekend = {
            "date": "2026-12-26",
            "is_trading_day": False,
            "trade_date_type": "WEEKEND",
            "regular_open": None,
            "regular_close": None,
            "day_eod_cutoff": None,
        }
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 26, 10, 0, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=weekend,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "WEEKEND" in exc.value.message

    def test_inverted_bounds_fail_closed_with_warning(self, engine: HardRulesEngine, caplog):
        inverted = {
            "date": "2026-12-28",
            "is_trading_day": True,
            "regular_open": "16:00:00",
            "regular_close": "09:30:00",
            "day_eod_cutoff": "12:00:00",
            "source": "moomoo_opend",
        }
        with caplog.at_level("WARNING"):
            with pytest.raises(HardRuleViolation) as exc:
                engine.validate_rule6_trading_window(
                    _ny(2026, 12, 28, 10, 0, 0),
                    order=_make_order("DAY", "BUY"),
                    session_schedule=inverted,
                )
        assert exc.value.rule_code == "RULE_6"
        assert "INVALID_SCHEDULE" in exc.value.message
        assert any("ordering" in r.message for r in caplog.records)

    def test_stale_schedule_date_fails_closed(self, engine: HardRulesEngine):
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 24, 10, 0, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=FULL_DAY_SCHEDULE,  # date 2026-12-28 != 2026-12-24
            )
        assert exc.value.rule_code == "RULE_6"
        assert "STALE_SCHEDULE" in exc.value.message

    def test_tz_aware_iso_bound_fails_closed(self, engine: HardRulesEngine):
        tz_sched = {
            "date": "2026-12-24",
            "is_trading_day": True,
            "regular_open": "09:30:00",
            "regular_close": "13:00:00+00:00",
            "day_eod_cutoff": "12:50:00",
            "source": "moomoo_opend",
        }
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 24, 10, 0, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=tz_sched,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "INVALID_SCHEDULE" in exc.value.message

    def test_none_schedule_rejects_weekend_for_buy_and_sell(self, engine: HardRulesEngine):
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 26, 10, 0, 0),  # Saturday
                order=_make_order("DAY", "BUY"),
                session_schedule=None,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "SCHEDULE_UNAVAILABLE" in exc.value.message
        with pytest.raises(HardRuleViolation) as exc_sell:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 26, 10, 0, 0),  # Saturday
                order=_make_order("DAY", "SELL"),
                session_schedule=None,
            )
        assert exc_sell.value.rule_code == "RULE_6"
        assert "WEEKEND" in exc_sell.value.message

    def test_fallback_weekend_returns_weekend_reason(self, engine: HardRulesEngine):
        weekend_fb = {
            "date": "2026-12-26",
            "is_trading_day": False,
            "trade_date_type": "WEEKEND",
            "source": "fallback",
        }
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 26, 10, 0, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=weekend_fb,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "WEEKEND" in exc.value.message

    def test_string_false_is_trading_day_fails_closed(self, engine: HardRulesEngine):
        sched = {"date": "2026-12-25", "is_trading_day": "false", "trade_date_type": "CLOSED", "source": "moomoo_opend"}
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 25, 10, 0, 0),
                order=_make_order("DAY", "BUY"),
                session_schedule=sched,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "CLOSED" in exc.value.message

    def test_utc_timestamp_converted_to_ny(self, engine: HardRulesEngine):
        # 2026-12-24 16:50 UTC == 11:50 EST -> rejected on half-day DAY BUY
        utc_dt = datetime(2026, 12, 24, 16, 50, 0, tzinfo=ZoneInfo("UTC"))
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                utc_dt,
                order=_make_order("DAY", "BUY"),
                session_schedule=HALF_DAY_SCHEDULE,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "11:50:00" in exc.value.message

    def test_lowercase_trading_mode_normalized_in_error_message(self, engine: HardRulesEngine):
        with pytest.raises(HardRuleViolation) as exc:
            engine.validate_rule6_trading_window(
                _ny(2026, 12, 24, 13, 0, 0),
                trading_mode="swing",
                order=None,
                session_schedule=HALF_DAY_SCHEDULE,
            )
        assert exc.value.rule_code == "RULE_6"
        assert "SWING market session" in exc.value.message

    def test_l3_dynamic_window_label_uses_session_schedule(self):
        from bridge.src.hard_rules import resolve_rule6_window
        assert resolve_rule6_window(HALF_DAY_SCHEDULE, "DAY", False)["label"] == "09:45 - 11:50 NY"
        assert resolve_rule6_window(HALF_DAY_SCHEDULE, "SWING", False)["label"] == "09:30 - 13:00 NY"
        assert resolve_rule6_window(CLOSED_SCHEDULE, "DAY", False)["label"] == "CLOSED"
        assert resolve_rule6_window(None, "DAY", False)["label"] == "CLOSED (SCHEDULE_UNAVAILABLE)"
        assert "SELL fallback" in resolve_rule6_window(None, "DAY", True, check_date=_ny(2026, 12, 28, 10, 0).date())["label"]

    def test_agent_pipeline_l3_runtime_uses_half_day_schedule(self, tmp_path: Path):
        from bridge.src.agent_pipeline import AgentPipeline

        pipeline = AgentPipeline(db_path=tmp_path / "l3_half_day.db")
        pipeline.get_us_session_schedule = MagicMock(return_value=HALF_DAY_SCHEDULE)
        pipeline.get_max_buying_power_limit = MagicMock(return_value=50000.0)
        pipeline.hard_rules_engine.get_verified_equity = MagicMock(return_value=50000.0)

        candidate = {"symbol": "US.NVDA", "price": 100.0, "adv_20": 5_000_000.0, "trading_mode": "DAY"}
        haziq_res = {
            "passed": True,
            "entry_price": 100.0,
            "stop_loss_price": 98.0,
            "allocated_shares": 10,
        }
        res = pipeline.evaluate_danial_compliance(
            candidate=candidate,
            haziq_res=haziq_res,
            account_equity=50000.0,
            now_ny=_ny(2026, 12, 24, 12, 27, 0),
            mock_market_window=False,
            force_simulation=True,
            trading_mode="DAY",
        )
        r6 = next(c for c in res["rule_checks"] if c["rule"].startswith("Rule 6:"))
        assert r6["passed"] is False
        assert "09:45 - 11:50 NY" in r6["rule"]
        assert res["passed"] is False


class TestTradeSubmitRouteE2E:
    def test_submit_rejects_half_day_late_day_buy_with_422_rule6(self, tmp_path: Path):
        app = FastAPI()
        app.include_router(trade_routes.router)
        app.dependency_overrides[trade_routes.authenticate_request] = lambda: "test-user"

        local_engine = HardRulesEngine(tmp_path / "e2e_rules.db")
        mock_client = MagicMock()
        mock_client.get_account_equity.return_value = 50000.0
        mock_client.is_connected.return_value = False

        mock_pipeline = MagicMock()
        mock_pipeline.get_max_buying_power_limit.return_value = 50000.0
        mock_pipeline.get_us_session_schedule.return_value = HALF_DAY_SCHEDULE

        payload = {
            "client_order_id": str(uuid.uuid4()),
            "symbol": "US.NVDA",
            "quantity": 10,
            "entry_price": 100.0,
            "stop_loss_price": 98.0,
            "order_side": "BUY",
            "time_in_force": "DAY",
            "trading_mode": "DAY",
        }
        watchlist = {"US.NVDA": {"symbol": "US.NVDA", "adv_20": 5_000_000, "price": 100.0}}

        class _FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 24, 12, 27, 0, tzinfo=NY_TZ)

        with (
            patch.object(trade_routes, "engine", local_engine),
            patch.object(trade_routes, "get_moomoo_client", return_value=mock_client),
            patch.object(trade_routes, "get_agent_pipeline", return_value=mock_pipeline),
            patch.object(trade_routes, "_load_market_watchlist", return_value=watchlist),
            patch.object(trade_routes.BridgeConfig, "get_trading_enabled", return_value=True),
            patch.object(trade_routes, "datetime", _FakeDatetime),
        ):
            client = TestClient(app)
            resp = client.post("/api/v1/trade/submit", json=payload)

        assert resp.status_code == 422
        body = resp.json()
        assert body["detail"]["rule_code"] == "RULE_6"
        assert "11:50:00" in body["detail"]["error"]

    def test_schedule_exception_preserves_allocated_equity(self, tmp_path: Path):
        app = FastAPI()
        app.include_router(trade_routes.router)
        app.dependency_overrides[trade_routes.authenticate_request] = lambda: "test-user"

        local_engine = HardRulesEngine(tmp_path / "e2e_rules_err.db")
        mock_client = MagicMock()
        mock_client.get_account_equity.return_value = 50000.0
        mock_client.is_connected.return_value = False

        mock_pipeline = MagicMock()
        mock_pipeline.get_max_buying_power_limit.return_value = 12345.0
        mock_pipeline.get_us_session_schedule.side_effect = RuntimeError("opend down")

        payload = {
            "client_order_id": str(uuid.uuid4()),
            "symbol": "US.NVDA",
            "quantity": 10,
            "entry_price": 100.0,
            "stop_loss_price": 98.0,
            "order_side": "BUY",
            "time_in_force": "DAY",
            "trading_mode": "DAY",
        }
        watchlist = {"US.NVDA": {"symbol": "US.NVDA", "adv_20": 5_000_000, "price": 100.0}}

        class _FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 24, 12, 27, 0, tzinfo=NY_TZ)

        with (
            patch.object(trade_routes, "engine", local_engine),
            patch.object(trade_routes, "get_moomoo_client", return_value=mock_client),
            patch.object(trade_routes, "get_agent_pipeline", return_value=mock_pipeline),
            patch.object(trade_routes, "_load_market_watchlist", return_value=watchlist),
            patch.object(trade_routes.BridgeConfig, "get_trading_enabled", return_value=True),
            patch.object(trade_routes, "datetime", _FakeDatetime),
            patch.object(local_engine, "validate_all", side_effect=HardRuleViolation("RULE_6", "stopped")) as mock_va,
        ):
            TestClient(app).post("/api/v1/trade/submit", json=payload)

        assert mock_va.call_args.kwargs["allocated_equity"] == 12345.0
        sched = mock_va.call_args.kwargs["session_schedule"]
        assert sched["is_trading_day"] is False
        assert sched["trade_date_type"] == "SCHEDULE_UNAVAILABLE"
