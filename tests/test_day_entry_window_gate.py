"""Unit, BVA, branch, regression, and E2E-style tests for pre-dispatch DAY entry window gate
and 09:45 NY screener wake-up alignment.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "bridge") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "bridge"))

NY_TZ = ZoneInfo("America/New_York")


def _load_screener_main():
    import screener.src.main as screener_main
    return screener_main


def _verified_full_day_schedule(d: date) -> dict:
    return {
        "date": d.isoformat(),
        "is_trading_day": True,
        "trade_date_type": "WHOLE",
        "is_early_close": False,
        "regular_open": time(9, 30, 0),
        "regular_close": time(16, 0, 0),
        "day_eod_cutoff": time(15, 50, 0),
        "source": "moomoo_opend",
    }


def _verified_half_day_schedule(d: date) -> dict:
    return {
        "date": d.isoformat(),
        "is_trading_day": True,
        "trade_date_type": "EARLY_CLOSE",
        "is_early_close": True,
        "regular_open": time(9, 30, 0),
        "regular_close": time(13, 0, 0),
        "day_eod_cutoff": time(12, 50, 0),
        "source": "moomoo_opend",
    }


def _make_pipeline(tmp_dir: str, watchlist_items: list[dict], positions: list[dict] | None = None):
    from bridge.src.agent_pipeline import AgentPipeline

    db_path = Path(tmp_dir) / "agent_activity.sqlite"
    wl_path = Path(tmp_dir) / "watchlist.json"
    wl_path.write_text(json.dumps({"generated_at": "2026-12-30T14:40:00+00:00", "watchlist": watchlist_items}))

    fake_client = MagicMock()
    fake_client.is_connected.return_value = True
    fake_client.get_account_equity.return_value = 100000.0
    fake_client.query_positions.return_value = positions or []

    fake_dispatcher = MagicMock()
    fake_dispatcher.dispatch_l1_agents.return_value = {
        "l1_tariq": {"status": "DISPATCHED"},
        "l1_nawwar": {"status": "DISPATCHED"},
    }

    pipeline = AgentPipeline(db_path=db_path, moomoo_client=fake_client, dispatcher=fake_dispatcher)
    pipeline.get_pause_buying_status = MagicMock(return_value=False)
    pipeline.get_max_buying_power_limit = MagicMock(return_value=100000.0)
    pipeline.get_allow_scale_in_status = MagicMock(return_value=False)
    pipeline._check_or_expire_active_cycle = MagicMock(return_value=None)
    pipeline.load_watchlist_candidates = MagicMock(return_value=watchlist_items)
    pipeline._filter_watchlist_changes = MagicMock(return_value=(watchlist_items, 0))
    pipeline._record_watchlist_dispatch = MagicMock()
    return pipeline, fake_dispatcher


def _sample_buy_candidate(symbol: str = "US.EIGQ") -> dict:
    return {
        "symbol": symbol,
        "name": "Sample Corp",
        "price": 10.0,
        "rvol_15m": 5.0,
        "change_pct": 12.0,
        "lane": "MOMENTUM",
    }


def _sample_held_position(symbol: str = "US.AAPL") -> dict:
    return {
        "code": symbol,
        "qty": 10,
        "can_sell_qty": 10,
        "cost_price": 180.0,
        "nominal_price": 182.0,
        "is_delisted": False,
        "is_tradable": True,
        "sec_status": "NORMAL",
    }


class TestPreDispatchDayWindowGate(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._tmp.cleanup()

    def test_regression_day_buy_blocked_before_0945_ny(self):
        """Regression: DAY BUY candidates at 09:42 NY must NOT reach L1 dispatcher."""
        pipeline, dispatcher = _make_pipeline(self._tmp.name, [_sample_buy_candidate("US.EIGQ")])
        now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
        pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(now_ny.date()))

        res = pipeline._execute_dispatch_pipeline_cycle_body(
            candidates=None,
            trading_mode="DAY",
            include_active_positions=True,
            wake_agents=True,
            now_ny=now_ny,
        )

        self.assertEqual(res["status"], "NO_CANDIDATES")
        self.assertEqual(res["candidates_dispatched"], 0)
        self.assertTrue(res.get("buy_window_deferred"))
        self.assertIsNotNone(res.get("buy_window_retry_at"))
        expected_retry = datetime(2026, 12, 30, 9, 45, 0, tzinfo=NY_TZ).astimezone(timezone.utc)
        self.assertEqual(datetime.fromisoformat(res["buy_window_retry_at"]), expected_retry)
        dispatcher.dispatch_l1_agents.assert_not_called()
        pipeline._record_watchlist_dispatch.assert_not_called()

    def test_bva_094459_blocked_094500_allowed(self):
        for sec_case, expected_dispatched, expected_deferred in [
            (time(9, 44, 59), 0, True),
            (time(9, 45, 0), 1, False),
            (time(14, 44, 59), 1, False),
            (time(14, 45, 0), 0, False),
        ]:
            with self.subTest(ny_time=sec_case.isoformat()):
                pipeline, dispatcher = _make_pipeline(self._tmp.name, [_sample_buy_candidate("US.BB")])
                now_ny = datetime.combine(date(2026, 12, 30), sec_case, tzinfo=NY_TZ)
                pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(now_ny.date()))

                res = pipeline._execute_dispatch_pipeline_cycle_body(
                    candidates=None,
                    trading_mode="DAY",
                    include_active_positions=True,
                    wake_agents=True,
                    now_ny=now_ny,
                )

                self.assertEqual(res["candidates_dispatched"], expected_dispatched)
                self.assertEqual(bool(res.get("buy_window_deferred")), expected_deferred)
                if expected_dispatched == 1:
                    dispatcher.dispatch_l1_agents.assert_called_once()
                else:
                    dispatcher.dispatch_l1_agents.assert_not_called()

    def test_half_day_early_close_boundary(self):
        for t, expected_dispatched in [(time(11, 49, 59), 1), (time(11, 50, 0), 0)]:
            with self.subTest(ny_time=t.isoformat()):
                pipeline, dispatcher = _make_pipeline(self._tmp.name, [_sample_buy_candidate("US.COKE")])
                now_ny = datetime.combine(date(2026, 12, 24), t, tzinfo=NY_TZ)
                pipeline.get_us_session_schedule = MagicMock(return_value=_verified_half_day_schedule(now_ny.date()))

                res = pipeline._execute_dispatch_pipeline_cycle_body(
                    candidates=None,
                    trading_mode="DAY",
                    include_active_positions=True,
                    wake_agents=True,
                    now_ny=now_ny,
                )
                self.assertEqual(res["candidates_dispatched"], expected_dispatched)
                self.assertFalse(bool(res.get("buy_window_deferred")))

    def test_swing_mode_allowed_before_0945_ny(self):
        pipeline, dispatcher = _make_pipeline(self._tmp.name, [_sample_buy_candidate("US.MSFT")])
        now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
        pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(now_ny.date()))

        with patch("bridge.src.agent_pipeline.BridgeConfig.get_trading_mode", return_value="SWING"):
            res = pipeline._execute_dispatch_pipeline_cycle_body(
                candidates=None,
                trading_mode="SWING",
                include_active_positions=True,
                wake_agents=True,
                now_ny=now_ny,
            )
        self.assertEqual(res["candidates_dispatched"], 1)
        self.assertFalse(bool(res.get("buy_window_deferred")))
        dispatcher.dispatch_l1_agents.assert_called_once()

    def test_mixed_flow_defers_buy_but_dispatches_held_position_sell(self):
        pipeline, dispatcher = _make_pipeline(
            self._tmp.name,
            [_sample_buy_candidate("US.EIGQ")],
            positions=[_sample_held_position("US.AAPL")],
        )
        now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
        pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(now_ny.date()))

        res = pipeline._execute_dispatch_pipeline_cycle_body(
            candidates=None,
            trading_mode="DAY",
            include_active_positions=True,
            wake_agents=True,
            now_ny=now_ny,
        )
        self.assertEqual(res["candidates_dispatched"], 1)
        self.assertTrue(res.get("buy_window_deferred"))
        dispatched_cands = dispatcher.dispatch_l1_agents.call_args.args[0]
        self.assertEqual([c["symbol"] for c in dispatched_cands], ["US.AAPL"])
        self.assertEqual(dispatched_cands[0]["flow_type"], "SELL")

    def test_fail_closed_schedule_unavailable_and_exception_no_typeerror(self):
        for sched_behavior in [None, {"source": "fallback", "is_trading_day": True}, RuntimeError("OpenD down")]:
            with self.subTest(schedule=repr(sched_behavior)):
                pipeline, dispatcher = _make_pipeline(
                    self._tmp.name,
                    [_sample_buy_candidate("US.EIGQ")],
                    positions=[_sample_held_position("US.AAPL")],
                )
                now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
                if isinstance(sched_behavior, Exception):
                    pipeline.get_us_session_schedule = MagicMock(side_effect=sched_behavior)
                else:
                    pipeline.get_us_session_schedule = MagicMock(return_value=sched_behavior)

                res = pipeline._execute_dispatch_pipeline_cycle_body(
                    candidates=None,
                    trading_mode="DAY",
                    include_active_positions=True,
                    wake_agents=True,
                    now_ny=now_ny,
                )
                self.assertEqual(res["candidates_dispatched"], 1)
                self.assertFalse(bool(res.get("buy_window_deferred")))
                dispatched_cands = dispatcher.dispatch_l1_agents.call_args.args[0]
                self.assertEqual([c["symbol"] for c in dispatched_cands], ["US.AAPL"])

    def test_empty_watchlist_before_0945_does_not_defer(self):
        pipeline, dispatcher = _make_pipeline(self._tmp.name, [])
        now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
        pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(now_ny.date()))

        res = pipeline._execute_dispatch_pipeline_cycle_body(
            candidates=None,
            trading_mode="DAY",
            include_active_positions=True,
            wake_agents=True,
            now_ny=now_ny,
        )
        self.assertEqual(res["status"], "NO_CANDIDATES")
        self.assertEqual(res["candidates_dispatched"], 0)
        self.assertFalse(bool(res.get("buy_window_deferred")))
        self.assertNotIn("buy_window_retry_at", res)
        dispatcher.dispatch_l1_agents.assert_not_called()

    def test_window_too_short_does_not_set_deferred(self):
        pipeline, dispatcher = _make_pipeline(self._tmp.name, [_sample_buy_candidate("US.EIGQ")])
        now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
        short_sched = {
            "date": "2026-12-30",
            "is_trading_day": True,
            "trade_date_type": "EARLY_CLOSE",
            "is_early_close": True,
            "regular_open": time(9, 30, 0),
            "regular_close": time(10, 0, 0),
            "day_eod_cutoff": time(9, 44, 0),
            "source": "moomoo_opend",
        }
        pipeline.get_us_session_schedule = MagicMock(return_value=short_sched)

        res = pipeline._execute_dispatch_pipeline_cycle_body(
            candidates=None,
            trading_mode="DAY",
            include_active_positions=True,
            wake_agents=True,
            now_ny=now_ny,
        )
        self.assertEqual(res["candidates_dispatched"], 0)
        self.assertFalse(bool(res.get("buy_window_deferred")))
        dispatcher.dispatch_l1_agents.assert_not_called()

    def test_explicit_candidates_bypass_automatic_gate(self):
        pipeline, dispatcher = _make_pipeline(self._tmp.name, [])
        now_ny = datetime(2026, 12, 30, 9, 42, 0, tzinfo=NY_TZ)
        pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(now_ny.date()))

        res = pipeline._execute_dispatch_pipeline_cycle_body(
            candidates=[_sample_buy_candidate("US.NVDA")],
            trading_mode="DAY",
            include_active_positions=False,
            wake_agents=True,
            now_ny=now_ny,
        )
        self.assertEqual(res["candidates_dispatched"], 1)
        dispatcher.dispatch_l1_agents.assert_called_once()

    def test_timezone_normalization_naive_and_utc_now_ny(self):
        for dt_in in [
            datetime(2026, 12, 30, 9, 42, 0),  # naive treated as NY
            datetime(2026, 12, 30, 14, 42, 0, tzinfo=timezone.utc),  # 09:42 NY
        ]:
            with self.subTest(now_ny=repr(dt_in)):
                pipeline, dispatcher = _make_pipeline(self._tmp.name, [_sample_buy_candidate("US.EIGQ")])
                pipeline.get_us_session_schedule = MagicMock(return_value=_verified_full_day_schedule(date(2026, 12, 30)))

                res = pipeline._execute_dispatch_pipeline_cycle_body(
                    candidates=None,
                    trading_mode="DAY",
                    include_active_positions=True,
                    wake_agents=True,
                    now_ny=dt_in,
                )
                self.assertEqual(res["candidates_dispatched"], 0)
                self.assertTrue(res.get("buy_window_deferred"))
                dispatcher.dispatch_l1_agents.assert_not_called()


class TestScreenerSleepAlignment(unittest.TestCase):
    def setUp(self):
        self.mod = _load_screener_main()

    def test_compute_next_scan_sleep_seconds_bva(self):
        cases = [
            # (now_ny, interval, mode, expected)
            (datetime(2026, 12, 30, 9, 40, 0, tzinfo=NY_TZ), 600, "DAY", 300),
            (datetime(2026, 12, 30, 9, 44, 30, 200000, tzinfo=NY_TZ), 600, "DAY", 30),
            (datetime(2026, 12, 30, 9, 44, 59, 900000, tzinfo=NY_TZ), 600, "DAY", 1),
            (datetime(2026, 12, 30, 9, 45, 0, tzinfo=NY_TZ), 600, "DAY", 600),
            (datetime(2026, 12, 30, 9, 30, 0, tzinfo=NY_TZ), 600, "DAY", 600),
            (datetime(2026, 12, 30, 9, 40, 0, tzinfo=NY_TZ), 600, "SWING", 600),
            # Naive NY datetime and UTC datetime
            (datetime(2026, 12, 30, 9, 40, 0), 600, "DAY", 300),
            (datetime(2026, 12, 30, 14, 40, 0, tzinfo=timezone.utc), 600, "DAY", 300),
            # Saturday
            (datetime(2026, 12, 26, 9, 40, 0, tzinfo=NY_TZ), 600, "DAY", 600),
            # NYSE holiday (Christmas 2026-12-25)
            (datetime(2026, 12, 25, 9, 40, 0, tzinfo=NY_TZ), 600, "DAY", 600),
        ]
        for now_dt, interval, mode, expected in cases:
            with self.subTest(now=repr(now_dt), interval=interval, mode=mode):
                actual = self.mod.compute_next_scan_sleep_seconds(now_dt, interval, mode)
                self.assertEqual(actual, expected)


class TestBridgeMainDeferralHelper(unittest.TestCase):
    def test_e2e_deferral_state_skips_poll_until_0945_then_dispatches(self):
        from bridge.src.main import _should_skip_deferred_dispatch, _update_deferral_state

        gen_at = "2026-12-30T14:40:00+00:00"
        t_0940 = datetime(2026, 12, 30, 14, 40, 0, tzinfo=timezone.utc)
        t_0942 = datetime(2026, 12, 30, 14, 42, 0, tzinfo=timezone.utc)
        t_0945 = datetime(2026, 12, 30, 14, 45, 0, tzinfo=timezone.utc)

        # Initial deferral response from pipeline (BUY deferred, 0 dispatched)
        disp_res = {
            "status": "NO_CANDIDATES",
            "candidates_dispatched": 0,
            "buy_window_deferred": True,
            "buy_window_retry_at": t_0945.isoformat(),
        }
        last_gen, def_gen, def_until = _update_deferral_state(
            disp_res=disp_res,
            current_gen_at=gen_at,
            last_dispatched_generated_at=None,
            deferred_gen_at=None,
            deferred_until_utc=None,
        )
        self.assertIsNone(last_gen)
        self.assertEqual(def_gen, gen_at)
        self.assertEqual(def_until, t_0945)

        # 5s polling ticks before 09:45 NY must be skipped
        self.assertTrue(_should_skip_deferred_dispatch(gen_at, t_0940, def_gen, def_until))
        self.assertTrue(_should_skip_deferred_dispatch(gen_at, t_0942, def_gen, def_until))

        # At 09:45:00 NY, skip stops so dispatch runs once
        self.assertFalse(_should_skip_deferred_dispatch(gen_at, t_0945, def_gen, def_until))

        # Successful dispatch at 09:45 NY advances last_dispatched_generated_at and clears deferral
        last_gen2, def_gen2, def_until2 = _update_deferral_state(
            disp_res={"status": "DISPATCHED_TO_PAPERCLIP", "candidates_dispatched": 2, "buy_window_deferred": False},
            current_gen_at=gen_at,
            last_dispatched_generated_at=last_gen,
            deferred_gen_at=def_gen,
            deferred_until_utc=def_until,
        )
        self.assertEqual(last_gen2, gen_at)
        self.assertIsNone(def_gen2)
        self.assertIsNone(def_until2)

    def test_mixed_dispatch_advances_last_generated_at(self):
        from bridge.src.main import _update_deferral_state

        gen_at = "2026-12-30T14:40:00+00:00"
        t_0945 = datetime(2026, 12, 30, 14, 45, 0, tzinfo=timezone.utc)
        last_gen, def_gen, def_until = _update_deferral_state(
            disp_res={
                "status": "DISPATCHED_TO_PAPERCLIP",
                "candidates_dispatched": 1,
                "buy_window_deferred": True,
                "buy_window_retry_at": t_0945.isoformat(),
            },
            current_gen_at=gen_at,
            last_dispatched_generated_at=None,
            deferred_gen_at=None,
            deferred_until_utc=None,
        )
        self.assertEqual(last_gen, gen_at)
        self.assertIsNone(def_gen)
        self.assertIsNone(def_until)

    def test_in_progress_skipped_retains_deferral_state(self):
        from bridge.src.main import _update_deferral_state

        gen_at = "2026-12-30T14:40:00+00:00"
        t_0945 = datetime(2026, 12, 30, 14, 45, 0, tzinfo=timezone.utc)
        last_gen, def_gen, def_until = _update_deferral_state(
            disp_res={"status": "IN_PROGRESS_SKIPPED", "in_flight": True},
            current_gen_at=gen_at,
            last_dispatched_generated_at=None,
            deferred_gen_at=gen_at,
            deferred_until_utc=t_0945,
        )
        self.assertIsNone(last_gen)
        self.assertEqual(def_gen, gen_at)
        self.assertEqual(def_until, t_0945)

    def test_malformed_retry_at_does_not_spin_loop(self):
        from bridge.src.main import _update_deferral_state

        gen_at = "2026-12-30T14:40:00+00:00"
        last_gen, def_gen, def_until = _update_deferral_state(
            disp_res={
                "status": "NO_CANDIDATES",
                "candidates_dispatched": 0,
                "buy_window_deferred": True,
                "buy_window_retry_at": "not-a-timestamp",
            },
            current_gen_at=gen_at,
            last_dispatched_generated_at=None,
            deferred_gen_at=None,
            deferred_until_utc=None,
        )
        self.assertEqual(last_gen, gen_at)
        self.assertIsNone(def_gen)
        self.assertIsNone(def_until)


if __name__ == "__main__":
    unittest.main(verbosity=2)
