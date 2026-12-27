"""Direct unit, BVA, and live-vs-backtest parity tests for bridge/src/trading_engine.py."""

from __future__ import annotations

from datetime import date, time

from bridge.src.agent_pipeline import AgentPipeline, calculate_composite_score as ap_calc_score
from bridge.src.fee_model import MoomooFeeModel
from bridge.src.trading_engine import (
    calculate_composite_score,
    calculate_fee_aware_breakeven_sl,
    calculate_runner_sell_breakeven_sl,
    compute_chandelier_trailing_sl,
    compute_position_sizing,
    evaluate_composite_gate,
    evaluate_exit_decision,
    evaluate_tp1_fee_eligibility,
    is_nyse_early_close,
    is_nyse_holiday,
    resolve_session_window,
)


def test_calendar_and_window_bva():
    assert is_nyse_holiday(date(2026, 12, 25)) is True
    assert is_nyse_holiday(date(2026, 12, 24)) is False
    assert is_nyse_early_close(date(2026, 12, 24)) is True
    ws, wc, eod = resolve_session_window(date(2026, 12, 24), "DAY", time(9, 45), time(14, 45), time(15, 50))
    assert (ws, wc, eod) == (time(9, 45), time(11, 50), time(12, 50))


def test_composite_score_shared_with_agent_pipeline():
    assert ap_calc_score is calculate_composite_score
    day_pass = evaluate_composite_gate(70.0, 50.0, "DAY")
    assert day_pass["passed"] is True
    assert day_pass["s_total"] == 66.0
    swing_fail = evaluate_composite_gate(80.0, 50.0, "SWING")
    assert swing_fail["passed"] is False
    assert swing_fail["min_s_sent_norm"] == 80.0
    swing_pass = evaluate_composite_gate(80.0, 80.0, "SWING")
    assert swing_pass["passed"] is True


def test_tp1_fee_eligibility_and_wrapper_parity():
    assert AgentPipeline._evaluate_tp1_fee_eligibility(100.0, 108.0, 1)["eligible"] is False
    live_res = AgentPipeline._evaluate_tp1_fee_eligibility(100.0, 108.0, 10)
    eng_res = evaluate_tp1_fee_eligibility(100.0, 108.0, 10)
    assert live_res == eng_res
    assert eng_res["eligible"] is True
    assert eng_res["tp_qty"] == 5


def test_breakeven_sl_long_short_net_nonnegative():
    for is_short in (False, True):
        be = calculate_fee_aware_breakeven_sl(100.0, 5, is_short=is_short)
        assert AgentPipeline._calculate_fee_aware_breakeven_sl(100.0, 5, is_short=is_short) == be
        rt = MoomooFeeModel.calculate_roundtrip_fee(
            entry_price=be if is_short else 100.0,
            quantity=5,
            exit_price=100.0 if is_short else be,
        )["total_fee"]
        gross = (100.0 - be) * 5 if is_short else (be - 100.0) * 5
        assert round(gross - rt, 2) >= 0.0

    rbe = calculate_runner_sell_breakeven_sl(100.0, 5)
    sfee = float(MoomooFeeModel.calculate_order_fee(price=rbe, quantity=5, side="SELL")["total_fee"])
    assert round(((rbe - 100.0) * 5) - sfee, 2) >= 0.0


def test_evaluate_exit_decision_priority():
    # DAY EOD beats SL/TP
    eod = evaluate_exit_decision(
        entry_price=100.0, current_price=105.0, bar_high=110.0, bar_low=90.0, bar_open=101.0,
        sl_price=96.0, tp1_price=108.0, qty=10, trading_mode="DAY",
        now_tod=time(12, 50), eod_cutoff=time(12, 50),
    )
    assert eod["action"] == "EXIT_FULL" and eod["reason"] == "EOD_CUTOFF"

    # SL beats TP1 on same bar
    sl = evaluate_exit_decision(
        entry_price=100.0, current_price=105.0, bar_high=110.0, bar_low=95.0, bar_open=100.0,
        sl_price=96.0, tp1_price=108.0, qty=10, trading_mode="DAY",
        now_tod=time(10, 30), eod_cutoff=time(15, 50),
    )
    assert sl["action"] == "EXIT_FULL" and sl["reason"] == "STOP_LOSS"

    # SWING TP1 Mode A beats SWING volatility surge (> 2.5x ATR)
    tp1 = evaluate_exit_decision(
        entry_price=100.0, current_price=110.0, bar_high=110.0, bar_low=99.0, bar_open=100.0,
        sl_price=96.0, tp1_price=108.0, qty=10, trading_mode="SWING",
        now_tod=time(10, 30), eod_cutoff=time(15, 50), atr=2.0, enforce_mode_exit=True,
    )
    assert tp1["action"] == "EXIT_TP1_PARTIAL" and tp1["qty"] == 5

    # Slipped TP1 fill crossing below entry (LONG) must NOT trigger Mode A or TAKE_PROFIT.
    slipped_loss = evaluate_exit_decision(
        entry_price=100.0, current_price=108.0, bar_high=109.0, bar_low=99.0, bar_open=100.0,
        sl_price=96.0, tp1_price=108.0, qty=10, trading_mode="DAY",
        now_tod=time(10, 30), eod_cutoff=time(15, 50), tp1_fill_price=90.0,
    )
    assert slipped_loss["action"] == "HOLD" and slipped_loss["reason"] == "tp1_net_pnl_guard"

    # Chandelier floor at entry
    assert compute_chandelier_trailing_sl(100.0, 102.0, 2.0) == 100.0
    assert compute_chandelier_trailing_sl(100.0, 110.0, 2.0) == 106.0

    # UPDATE_TRAIL_SL post-TP1
    trail = evaluate_exit_decision(
        entry_price=100.0, current_price=110.0, bar_high=112.0, bar_low=108.0, bar_open=109.0,
        sl_price=101.0, tp1_price=108.0, qty=5, trading_mode="DAY",
        now_tod=time(11, 0), eod_cutoff=time(15, 50), tp1_hit=True, hwm=110.0, atr=2.0,
    )
    assert trail["action"] == "UPDATE_TRAIL_SL" and trail["new_sl_price"] == 108.0

    # Mode B TAKE_PROFIT when qty == 1
    mode_b = evaluate_exit_decision(
        entry_price=100.0, current_price=110.0, bar_high=110.0, bar_low=99.0, bar_open=100.0,
        sl_price=96.0, tp1_price=108.0, qty=1, trading_mode="DAY",
        now_tod=time(10, 30), eod_cutoff=time(15, 50),
    )
    assert mode_b["action"] == "EXIT_FULL" and mode_b["reason"] == "TAKE_PROFIT"

    # SHORT side trailing stop ratchets down using low watermark
    short_trail = evaluate_exit_decision(
        entry_price=100.0, current_price=90.0, bar_high=92.0, bar_low=88.0, bar_open=91.0,
        sl_price=99.0, tp1_price=92.0, qty=5, trading_mode="DAY",
        now_tod=time(11, 0), eod_cutoff=time(15, 50), tp1_hit=True, hwm=90.0, atr=2.0, is_short=True,
    )
    assert short_trail["action"] == "UPDATE_TRAIL_SL" and short_trail["new_sl_price"] == 92.0


def test_compute_position_sizing_caps():
    assert compute_position_sizing(100.0, 80.0, 1000.0, 1000.0, risk_pct=0.01)["qty"] == 0
    assert compute_position_sizing(100.0, float("nan"), 1000.0, 1000.0, risk_pct=0.01)["qty"] == 0
    assert compute_position_sizing(100.0, 95.0, 1000.0, 1000.0, risk_pct=float("inf"))["qty"] == 0
    ok = compute_position_sizing(50.0, 49.0, 1000.0, 1000.0, risk_pct=0.01)
    assert ok["qty"] == 6  # capped by 33.33% single-counter limit ($333.30 // $50)
    capped = compute_position_sizing(50.0, 49.0, 10_000.0, 10_000.0, risk_pct=0.01, existing_sym_risk=95.0)
    assert capped["qty"] == 5  # $5 remaining risk / $1 per share
    exhausted = compute_position_sizing(50.0, 49.0, 10_000.0, 10_000.0, risk_pct=0.01, existing_sym_risk=100.0)
    assert exhausted["qty"] == 0 and exhausted["reason"] == "COMBINED_RISK_CAP"
    adv = compute_position_sizing(50.0, 49.0, 100_000.0, 100_000.0, risk_pct=0.01, adv_20=500.0)
    assert adv["qty"] == 5  # 1% of 500 ADV20


if __name__ == "__main__":
    fns = [v for k, v in list(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"ALL {len(fns)} TRADING ENGINE TESTS PASSED")
