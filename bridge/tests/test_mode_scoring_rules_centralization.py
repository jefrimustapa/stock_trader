import json
import logging
import math
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from bridge.src.agent_pipeline import (
    AgentPipeline,
    _classify_haziq_rejection_reason,
    calculate_composite_score,
)
from bridge.src.config import BridgeConfig
from bridge.src.fee_model import MoomooFeeModel
from bridge.src.paperclip_dispatcher import PaperclipDispatcher
from bridge.src.routes.agents import _build_danial_hard_rules_guide


def _make_pipeline(tmp_path: Path):
    db_path = tmp_path / "pipeline.sqlite"
    svc = AgentPipeline(db_path=db_path)
    return svc, db_path


def _seed_cycle_and_l1(svc: AgentPipeline, cycle_id: str, symbol: str, mode: str, s_tech: float, s_sent_norm: float):
    candidate = {"symbol": symbol, "trading_mode": mode, "price": 69.02, "adv_20": 5_000_000}
    with sqlite3.connect(svc.db_path) as conn:
        conn.execute(
            """
            INSERT INTO simulation_cycles (cycle_id, created_at, status, trading_mode)
            VALUES (?, datetime('now'), 'RUNNING', ?)
            """,
            (cycle_id, mode),
        )
        conn.execute(
            """
            INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at)
            VALUES (?, ?, 'BUY', ?, 'L1_PENDING', datetime('now'))
            """,
            (cycle_id, symbol, json.dumps(candidate)),
        )
        conn.commit()

    svc.record_agent_deliberation(
        cycle_id=cycle_id,
        symbol=symbol,
        agent="tariq",
        analysis={"agent": "Tariq", "trading_mode": mode, "passed": True, "s_tech": s_tech},
        wake_next=False,
    )
    svc.record_agent_deliberation(
        cycle_id=cycle_id,
        symbol=symbol,
        agent="nawwar",
        analysis={"agent": "Nawwar", "trading_mode": mode, "passed": True, "s_sent_norm": s_sent_norm},
        wake_next=False,
    )


def _fetch_delib(svc: AgentPipeline, cycle_id: str, symbol: str):
    with sqlite3.connect(svc.db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM agent_deliberations WHERE cycle_id = ? AND symbol = ?",
            (cycle_id, symbol),
        ).fetchone()
    assert row is not None
    return row, json.loads(row["haziq_synthesis"]), json.loads(row["nawwar_analysis"]), json.loads(row["tariq_analysis"])


class TestModeScoringRulesSSOT:
    def test_day_and_swing_rules_centralized(self):
        day = BridgeConfig.get_mode_scoring_rules("DAY")
        assert day["trading_mode"] == "DAY"
        assert day["w_tech"] == 0.80 and day["w_sent"] == 0.20
        assert day["min_s_total"] == 65.0
        assert day["min_s_tech"] == 60.0
        assert day["min_s_sent_norm"] == 50.0
        assert day["min_s_sent_raw"] == 0.0
        assert day["tp1_rr_ratio"] == 2.0
        assert day["earnings_gate_days"] == 5
        assert day["entry_window_ny"] == "09:45 - 14:45 NY"
        assert day["day_eod_cutoff_ny"] == "15:50"
        assert day["min_volume_ratio_20"] == BridgeConfig.get_min_volume_ratio_20()

        swing = BridgeConfig.get_mode_scoring_rules("SWING")
        assert swing["trading_mode"] == "SWING"
        assert swing["w_tech"] == 0.65 and swing["w_sent"] == 0.35
        assert swing["min_s_sent_norm"] == 80.0
        assert swing["min_s_sent_raw"] == 60.0
        assert swing["tp1_rr_ratio"] == 3.0
        assert swing["earnings_gate_days"] == 14
        assert swing["entry_window_ny"] == "09:30 - 16:00 NY"
        assert swing["day_eod_cutoff_ny"] is None
        assert swing["min_volume_ratio_20"] is None

    @pytest.mark.parametrize("empty_mode", [None, "", "   ", True, False])
    def test_empty_mode_uses_active_day_default(self, empty_mode):
        with patch.object(BridgeConfig, "get_trading_mode", return_value="DAY"):
            assert BridgeConfig.get_mode_scoring_rules(empty_mode)["trading_mode"] == "DAY"
        assert _classify_haziq_rejection_reason(
            analysis={"s_total": 70.0},
            tariq_data={"s_tech": 70.0},
            nawwar_data={"s_sent_norm": 60.0},
            mode=empty_mode if isinstance(empty_mode, str) else "",
        ) == "REJECTED_HAZIQ_COMPOSITE_THRESHOLD"

    @pytest.mark.parametrize("bad_mode", ["INVALID", "scalp", "SWNG"])
    def test_unknown_explicit_mode_fails_closed_to_swing(self, bad_mode):
        assert BridgeConfig.get_mode_scoring_rules(bad_mode)["trading_mode"] == "SWING"
        assert BridgeConfig.get_mode_scoring_rules(bad_mode)["min_s_sent_norm"] == 80.0

    def test_calculate_composite_score_matches_rules(self):
        assert calculate_composite_score(68.0, 82.0, "DAY") == 70.8
        assert calculate_composite_score(68.0, 82.0, "SWING") == 72.9


class TestHaziqRecomputeAndModePrecedence:
    def test_regression_us_trp_day_recomputes_72_9_to_70_8(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-TRP", "US.TRP", "DAY", s_tech=68.0, s_sent_norm=82.0)

        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-TRP",
                symbol="US.TRP",
                agent="haziq",
                analysis={
                    "agent": "Haziq",
                    "trading_mode": "DAY",
                    "passed": True,
                    "s_total": 72.9,
                    "entry_price": 69.02,
                    "stop_loss_price": 68.79,
                    "take_profit_price": 69.71,
                    "allocated_shares": 4,
                },
                wake_next=False,
            )

        row, haziq, _, _ = _fetch_delib(svc, "CYC-TRP", "US.TRP")
        assert haziq["s_total"] == 70.8
        assert haziq["reported_s_total"] == 72.9
        assert row["stage_reached"] == "L2_PASSED"
        assert any("S_TOTAL_MISMATCH" in rec.message for rec in caplog.records)

    def test_spoofed_swing_mode_in_day_cycle_uses_day_rules(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-SPOOF", "US.TRP", "DAY", s_tech=68.0, s_sent_norm=82.0)

        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-SPOOF",
                symbol="US.TRP",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "SWING", "passed": True, "s_total": 72.9},
                wake_next=False,
            )

        _, haziq, _, _ = _fetch_delib(svc, "CYC-SPOOF", "US.TRP")
        assert haziq["trading_mode"] == "DAY"
        assert haziq["reported_trading_mode"] == "SWING"
        assert haziq["s_total"] == 70.8
        assert any("MODE_NORMALIZED" in rec.message for rec in caplog.records)

    def test_whitespace_trading_mode_normalizes_without_warning(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-WS", "US.WS", "DAY", s_tech=70.0, s_sent_norm=70.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-WS",
                symbol="US.WS",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "   ", "passed": True, "s_total": 70.0},
                wake_next=False,
            )
        _, haziq, _, _ = _fetch_delib(svc, "CYC-WS", "US.WS")
        assert haziq["trading_mode"] == "DAY"
        assert "reported_trading_mode" not in haziq
        assert not any("MODE_NORMALIZED" in rec.message for rec in caplog.records)

    def test_missing_or_out_of_range_subscore_fails_closed(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-OOR", "US.OOR", "DAY", s_tech=150.0, s_sent_norm=70.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-OOR",
                symbol="US.OOR",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_total": 85.0},
                wake_next=False,
            )
        row, haziq, _, _ = _fetch_delib(svc, "CYC-OOR", "US.OOR")
        assert haziq["passed"] is False
        assert row["stage_reached"] == "L2_STRATEGY"
        assert any("MISSING_OR_INVALID_SUBSCORE" in rec.message for rec in caplog.records)

    def test_nawwar_missing_score_fails_closed(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-NW", "US.NW", "DAY", s_tech=70.0, s_sent_norm=70.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-NW",
                symbol="US.NW",
                agent="nawwar",
                analysis={"agent": "Nawwar", "trading_mode": "DAY", "passed": True, "s_sent_norm": None},
                wake_next=False,
            )
        _, _, nawwar, _ = _fetch_delib(svc, "CYC-NW", "US.NW")
        assert nawwar["passed"] is False
        assert nawwar["fail_fast"] is True
        assert any("OVERRIDE_PASSED_MISSING_SCORE" in rec.message for rec in caplog.records)

    def test_tariq_missing_or_low_score_fails_closed(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-TQ", "US.TQ", "DAY", s_tech=70.0, s_sent_norm=70.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-TQ",
                symbol="US.TQ",
                agent="tariq",
                analysis={"agent": "Tariq", "trading_mode": "DAY", "passed": True, "s_tech": 59.9},
                wake_next=False,
            )
        _, _, _, tariq = _fetch_delib(svc, "CYC-TQ", "US.TQ")
        assert tariq["passed"] is False
        assert tariq["fail_fast"] is True
        assert any("OVERRIDE_PASSED" in rec.message for rec in caplog.records)

    def test_haziq_cannot_spoof_subscore_over_corrupted_l1(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-L1BAD", "US.L1B", "DAY", s_tech=float("nan"), s_sent_norm=80.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-L1BAD",
                symbol="US.L1B",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_tech": 90.0, "s_sent_norm": 80.0, "s_total": 88.0},
                wake_next=False,
            )
        row, haziq, _, _ = _fetch_delib(svc, "CYC-L1BAD", "US.L1B")
        assert haziq["passed"] is False
        assert row["stage_reached"] == "L2_STRATEGY"
        assert any("MISSING_OR_INVALID_SUBSCORE" in rec.message for rec in caplog.records)

    def test_non_bool_passed_string_coerced_to_false(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-STRP", "US.STRP", "DAY", s_tech=75.0, s_sent_norm=80.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-STRP",
                symbol="US.STRP",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": "false", "s_total": 76.0},
                wake_next=False,
            )
        row, haziq, _, _ = _fetch_delib(svc, "CYC-STRP", "US.STRP")
        assert haziq["passed"] is False
        assert row["stage_reached"] == "L2_STRATEGY"
        assert any("INVALID_PASSED_TYPE" in rec.message for rec in caplog.records)

    def test_haziq_cannot_self_supply_missing_l1_key(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        with sqlite3.connect(svc.db_path) as conn:
            conn.execute(
                "INSERT INTO simulation_cycles (cycle_id, created_at, status, trading_mode) VALUES ('CYC-NOL1', datetime('now'), 'RUNNING', 'DAY')"
            )
            conn.execute(
                "INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, candidate_json, status, created_at) VALUES ('CYC-NOL1', 'US.NL1', 'BUY', ?, 'L1_PENDING', datetime('now'))",
                (json.dumps({"symbol": "US.NL1", "trading_mode": "DAY", "price": 50.0}),),
            )
            conn.commit()
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-NOL1",
                symbol="US.NL1",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_tech": 90.0, "s_sent_norm": 90.0, "s_total": 90.0},
                wake_next=False,
            )
        row, haziq, _, _ = _fetch_delib(svc, "CYC-NOL1", "US.NL1")
        assert haziq["passed"] is False
        assert row["stage_reached"] == "L2_STRATEGY"

    def test_day_mode_nawwar_zero_news_and_ambiguous_buyout_fail_closed(self, tmp_path):
        svc, _ = _make_pipeline(tmp_path)
        res_zero = svc.evaluate_nawwar_sentiment(
            {"symbol": "US.ZN", "price": 50.0, "change_pct": 1.0, "news_items": []},
            trading_mode="DAY",
        )
        assert res_zero["passed"] is False
        res_amb = svc.evaluate_nawwar_sentiment(
            {
                "symbol": "US.AMB",
                "price": 50.0,
                "change_pct": 1.0,
                "news_items": [{"title": "Company beats earnings and explores buyout deal"}],
            },
            trading_mode="DAY",
        )
        assert res_amb["passed"] is False

    def test_nawwar_hard_blocks_and_haziq_requires_l1_passed(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-HB", "US.HB", "DAY", s_tech=75.0, s_sent_norm=85.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-HB",
                symbol="US.HB",
                agent="nawwar",
                analysis={
                    "agent": "Nawwar",
                    "trading_mode": "DAY",
                    "passed": True,
                    "s_sent_norm": 85.0,
                    "buyout_hard_block": True,
                },
                wake_next=False,
            )
        _, _, nawwar, _ = _fetch_delib(svc, "CYC-HB", "US.HB")
        assert nawwar["passed"] is False
        assert nawwar["fail_fast"] is True
        assert any("OVERRIDE_PASSED_HARD_BLOCK" in rec.message for rec in caplog.records)

        caplog.clear()
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-HB",
                symbol="US.HB",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_total": 77.0},
                wake_next=False,
            )
        row, haziq, _, _ = _fetch_delib(svc, "CYC-HB", "US.HB")
        assert haziq["passed"] is False
        assert row["stage_reached"] == "L2_STRATEGY"
        assert any("OVERRIDE_PASSED_L1_NOT_PASSED" in rec.message for rec in caplog.records)

        # String "true" buyout hard block must also trigger fail-closed override
        caplog.clear()
        _seed_cycle_and_l1(svc, "CYC-HB2", "US.HB2", "DAY", s_tech=75.0, s_sent_norm=85.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-HB2",
                symbol="US.HB2",
                agent="nawwar",
                analysis={
                    "agent": "Nawwar",
                    "trading_mode": "DAY",
                    "passed": True,
                    "s_sent_norm": 85.0,
                    "buyout_hard_block": "true",
                },
                wake_next=False,
            )
        _, _, nawwar2, _ = _fetch_delib(svc, "CYC-HB2", "US.HB2")
        assert nawwar2["passed"] is False
        assert any("OVERRIDE_PASSED_HARD_BLOCK" in rec.message for rec in caplog.records)

        # Danial must not approve if Haziq/L1 failed
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-HB",
                symbol="US.HB",
                agent="danial",
                analysis={"agent": "Danial", "trading_mode": "DAY", "passed": True},
                wake_next=False,
            )
        with sqlite3.connect(svc.db_path) as conn:
            conn.row_factory = sqlite3.Row
            drow = conn.execute("SELECT * FROM agent_deliberations WHERE cycle_id='CYC-HB' AND symbol='US.HB'").fetchone()
        danial = json.loads(drow["danial_audit"])
        assert danial["passed"] is False
        assert danial["rejection_reason"] == "PREREQUISITE_STAGE_NOT_PASSED"
        assert any("OVERRIDE_PASSED_PREREQ_NOT_PASSED" in rec.message for rec in caplog.records)

    def test_gate_override_blocks_l2_passed_when_recomputed_score_fails(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        # DAY: 0.80*64 + 0.20*68 = 51.2 + 13.6 = 64.8 < 65.0
        _seed_cycle_and_l1(svc, "CYC-GATE", "US.AAA", "DAY", s_tech=64.0, s_sent_norm=68.0)

        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-GATE",
                symbol="US.AAA",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_total": 66.0},
                wake_next=False,
            )

        row, haziq, _, _ = _fetch_delib(svc, "CYC-GATE", "US.AAA")
        assert haziq["s_total"] == 64.8
        assert haziq["passed"] is False
        assert row["stage_reached"] == "L2_STRATEGY"
        assert row["final_decision"] == "REJECTED_HAZIQ_COMPOSITE_THRESHOLD"
        assert any("OVERRIDE_PASSED" in rec.message for rec in caplog.records)

    def test_tolerance_boundary_050_vs_051(self, tmp_path, caplog):
        svc, _ = _make_pipeline(tmp_path)
        # DAY: 0.80*70 + 0.20*70 = 70.0
        _seed_cycle_and_l1(svc, "CYC-TOL", "US.TOL", "DAY", s_tech=70.0, s_sent_norm=70.0)
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-TOL",
                symbol="US.TOL",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_total": 70.50},
                wake_next=False,
            )
        assert not any("S_TOTAL_MISMATCH" in rec.message for rec in caplog.records)
        _, haziq, _, _ = _fetch_delib(svc, "CYC-TOL", "US.TOL")
        assert haziq["s_total"] == 70.0
        assert haziq["reported_s_total"] == 70.50

        caplog.clear()
        with caplog.at_level(logging.WARNING):
            svc.record_agent_deliberation(
                cycle_id="CYC-TOL",
                symbol="US.TOL",
                agent="haziq",
                analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_total": 70.51},
                wake_next=False,
            )
        assert any("S_TOTAL_MISMATCH" in rec.message for rec in caplog.records)

    @pytest.mark.parametrize("bad_total", [None, True, "bad", float("nan"), float("inf")])
    def test_invalid_reported_s_total_normalizes_cleanly(self, tmp_path, bad_total):
        svc, _ = _make_pipeline(tmp_path)
        _seed_cycle_and_l1(svc, "CYC-BAD", "US.BAD", "DAY", s_tech=70.0, s_sent_norm=70.0)
        svc.record_agent_deliberation(
            cycle_id="CYC-BAD",
            symbol="US.BAD",
            agent="haziq",
            analysis={"agent": "Haziq", "trading_mode": "DAY", "passed": True, "s_total": bad_total},
            wake_next=False,
        )
        row, haziq, _, _ = _fetch_delib(svc, "CYC-BAD", "US.BAD")
        assert haziq["s_total"] == 70.0
        # Ensure persisted JSON is strictly valid (no bare NaN/Infinity tokens)
        json.loads(row["haziq_synthesis"], parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"Non-JSON constant: {c}")))


class TestDynamicRulesPropagationAndFeeDefault:
    def test_hard_rules_guide_matches_actual_engine_rules(self):
        with patch.object(BridgeConfig, "get_trading_mode", return_value="DAY"):
            day_guide = _build_danial_hard_rules_guide(buying_ceiling=1000.0)
        assert "5_order_qty_le_1pct_adv20" in day_guide["rules"]
        assert "8_daily_drawdown_le_5pct" in day_guide["rules"]
        assert "7_no_earnings_within_5_days" in day_guide["rules"]
        assert "day_trading_window_0945_1445_ny" in day_guide["rules"]
        assert day_guide["scoring_rules"]["w_tech"] == 0.80

        with patch.object(BridgeConfig, "get_trading_mode", return_value="SWING"):
            swing_guide = _build_danial_hard_rules_guide(buying_ceiling=1000.0)
        assert "7_no_earnings_within_14_days" in swing_guide["rules"]
        assert "swing_trading_window_0930_1600_ny" in swing_guide["rules"]
        assert "day_trading_window_0945_1445_ny" not in swing_guide["rules"]
        assert swing_guide["scoring_rules"]["w_tech"] == 0.65

    def test_dispatcher_prompts_reflect_runtime_mode_and_overrides(self):
        disp = PaperclipDispatcher(bridge_base_url="http://mcp-bridge:8000")
        with (
            patch.object(BridgeConfig, "get_trading_mode", return_value="DAY"),
            patch.object(BridgeConfig, "MIN_VOLUME_RATIO_20", 0.75),
        ):
            _, l1_tariq = disp._build_l1_task_spec("tariq", "CYC-1", "BUY", ["US.NVDA"])
            _, l1_nawwar = disp._build_l1_task_spec("nawwar", "CYC-1", "BUY", ["US.NVDA"])
            _, l2_haziq = disp._build_l2_task_spec("CYC-1", "BUY", ["US.NVDA"], [])
            _, l3_danial = disp._build_l3_task_spec("CYC-1", "US.NVDA", {"entry_price": 100.0})

        assert '"trading_mode": "DAY"' in l1_tariq
        assert "volume_ratio_20 >= 0.75" in l1_tariq
        assert '"trading_mode": "DAY"' in l1_nawwar
        assert "earnings_within_5d" in l1_nawwar
        assert "0.80 * S_tech + 0.20 * S_sent_norm" in l2_haziq
        assert "1:2.0" in l2_haziq
        assert '"stop_loss_price": 96.0' in l3_danial

        with patch.object(BridgeConfig, "get_trading_mode", return_value="SWING"):
            _, l1_nawwar_sw = disp._build_l1_task_spec("nawwar", "CYC-2", "BUY", ["US.NVDA"])
            _, l2_haziq_sw = disp._build_l2_task_spec("CYC-2", "BUY", ["US.NVDA"], [])
        assert "earnings_within_14d" in l1_nawwar_sw
        assert "0.65 * S_tech + 0.35 * S_sent_norm" in l2_haziq_sw
        assert "1:3.0" in l2_haziq_sw
        assert '"take_profit_price": 175.0' in l2_haziq_sw

    def test_fee_model_stamp_duty_fallback_matches_config_false(self):
        with patch.object(BridgeConfig, "MOOMOO_INCLUDE_STAMP_DUTY", False):
            assert MoomooFeeModel.get_config()["include_stamp_duty"] is False

    def test_min_volume_ratio_20_upper_cap_and_atomic_scoring_rules(self):
        with patch.object(BridgeConfig, "MIN_VOLUME_RATIO_20", 999.0):
            assert BridgeConfig.get_min_volume_ratio_20() == 0.5
        with patch.object(BridgeConfig, "DAILY_DRAWDOWN_LIMIT_PCT", float("nan")):
            assert BridgeConfig.get_daily_drawdown_limit_pct() == 5.0
        with patch.object(BridgeConfig, "MAX_ADV20_ORDER_PCT", True):
            assert BridgeConfig.get_max_adv20_order_pct() == 0.01
        with patch.object(BridgeConfig, "MIN_SHARE_PRICE_USD", -5.0):
            assert BridgeConfig.get_min_share_price_usd() == 5.0
        pre_resolved = BridgeConfig.get_mode_scoring_rules("SWING")
        with patch.object(BridgeConfig, "get_trading_mode", return_value="DAY"):
            guide = _build_danial_hard_rules_guide(buying_ceiling=1000.0, scoring_rules=pre_resolved)
        assert guide["trading_mode"] == "SWING"
        assert guide["scoring_rules"] == pre_resolved
        assert "swing_trading_window_0930_1600_ny" in guide["rules"]
        # Partial dict falls back safely instead of raising KeyError
        with patch.object(BridgeConfig, "get_trading_mode", return_value="DAY"):
            fallback_guide = _build_danial_hard_rules_guide(buying_ceiling=1000.0, scoring_rules={"trading_mode": "SWING"})
        assert fallback_guide["trading_mode"] == "DAY"
