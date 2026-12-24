"""BVA and branch coverage tests for Moomoo OpenD market session & DAY EOD alignment."""

import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.moomoo_client import MoomooClient, RET_OK
from screener.src import main as screener_main

NY_TZ = ZoneInfo("America/New_York")


class TestMoomooTradingDayInfoBVA(unittest.TestCase):
    def setUp(self):
        self.client = MoomooClient("127.0.0.1", 11111)

    def test_whole_morning_afternoon_and_holiday_mapping(self):
        mock_ctx = MagicMock()
        mock_ctx.request_trading_days.side_effect = [
            (RET_OK, [{"time": "2026-12-23", "trade_date_type": "WHOLE"}]),
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "MORNING"}]),
            (RET_OK, [{"time": "2026-12-28", "trade_date_type": "AFTERNOON"}]),
            (RET_OK, []),
        ]
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            whole = self.client.get_us_trading_day_info(date(2026, 12, 23))
            morning = self.client.get_us_trading_day_info(date(2026, 12, 24))
            afternoon = self.client.get_us_trading_day_info(date(2026, 12, 28))
            holiday = self.client.get_us_trading_day_info(date(2026, 12, 25))

        self.assertTrue(whole["is_trading_day"])
        self.assertFalse(whole["is_early_close"])
        self.assertEqual(whole["regular_open"], "09:30:00")
        self.assertEqual(whole["regular_close"], "16:00:00")
        self.assertEqual(whole["day_eod_cutoff"], "15:50:00")

        self.assertTrue(morning["is_trading_day"])
        self.assertTrue(morning["is_early_close"])
        self.assertEqual(morning["regular_open"], "09:30:00")
        self.assertEqual(morning["regular_close"], "13:00:00")
        self.assertEqual(morning["day_eod_cutoff"], "12:50:00")

        self.assertTrue(afternoon["is_trading_day"])
        self.assertFalse(afternoon["is_early_close"])
        self.assertEqual(afternoon["regular_open"], "13:00:00")
        self.assertEqual(afternoon["regular_close"], "16:00:00")
        self.assertEqual(afternoon["day_eod_cutoff"], "15:50:00")

        self.assertFalse(holiday["is_trading_day"])
        self.assertEqual(holiday["trade_date_type"], "CLOSED")
        self.assertIsNone(holiday["regular_close"])
        self.assertEqual(holiday["source"], "moomoo_opend")

    def test_unavailable_branches_and_no_error_caching(self):
        with patch.object(self.client, "get_quote_context", return_value=None):
            res = self.client.get_us_trading_day_info(date(2026, 12, 24))
        self.assertEqual(res["source"], "unavailable")
        self.assertIsNone(res["is_trading_day"])

        mock_ctx = MagicMock()
        mock_ctx.request_trading_days.side_effect = [
            (-1, "timeout"),
            (RET_OK, "not-a-list"),
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "UNKNOWN_TYPE"}]),
            RuntimeError("socket closed"),
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "MORNING"}]),
        ]
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            self.assertEqual(self.client.get_us_trading_day_info(date(2026, 12, 24))["source"], "unavailable")
            self.assertEqual(self.client.get_us_trading_day_info(date(2026, 12, 24))["source"], "unavailable")
            self.assertEqual(self.client.get_us_trading_day_info(date(2026, 12, 24))["source"], "unavailable")
            self.assertEqual(self.client.get_us_trading_day_info(date(2026, 12, 24))["source"], "unavailable")
            ok = self.client.get_us_trading_day_info(date(2026, 12, 24))
        self.assertEqual(ok["source"], "moomoo_opend")
        self.assertEqual(ok["trade_date_type"], "MORNING")

    def test_cache_hit_expiry_and_force_refresh(self):
        mock_ctx = MagicMock()
        mock_ctx.request_trading_days.side_effect = [
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "MORNING"}]),
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "WHOLE"}]),
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "MORNING"}]),
        ]
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx), \
             patch("bridge.src.moomoo_client.time.monotonic", side_effect=[100.0, 100.0, 200.0, 3800.0, 3800.0, 3810.0, 3810.0]):
            first = self.client.get_us_trading_day_info(date(2026, 12, 24))
            cached = self.client.get_us_trading_day_info(date(2026, 12, 24))
            expired = self.client.get_us_trading_day_info(date(2026, 12, 24))
            forced = self.client.get_us_trading_day_info(date(2026, 12, 24), force_refresh=True)

        self.assertEqual(first["trade_date_type"], "MORNING")
        self.assertEqual(cached["trade_date_type"], "MORNING")
        self.assertEqual(expired["trade_date_type"], "WHOLE")
        self.assertEqual(forced["trade_date_type"], "MORNING")
        self.assertEqual(mock_ctx.request_trading_days.call_count, 3)

    def test_missing_request_trading_days_attr_and_none_trade_date_market(self):
        mock_ctx = object()
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            res = self.client.get_us_trading_day_info(date(2026, 12, 24))
        self.assertEqual(res["source"], "unavailable")

        mock_ctx_ok = MagicMock()
        mock_ctx_ok.request_trading_days.return_value = (RET_OK, [{"time": "2026-12-24", "trade_date_type": "MORNING"}])
        with patch("bridge.src.moomoo_client.TradeDateMarket", None), \
             patch.object(self.client, "get_quote_context", return_value=mock_ctx_ok):
            res2 = self.client.get_us_trading_day_info(date(2026, 12, 24), force_refresh=True)
        self.assertEqual(res2["trade_date_type"], "MORNING")
        mock_ctx_ok.request_trading_days.assert_called_once_with(
            market="US",
            start="2026-12-24",
            end="2026-12-24",
        )

    def test_datetime_coercion_and_timestamp_entry_match(self):
        mock_ctx = MagicMock()
        mock_ctx.request_trading_days.return_value = (
            RET_OK,
            [{"time": "2026-12-24 00:00:00", "trade_date_type": "MORNING"}],
        )
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx):
            res = self.client.get_us_trading_day_info(datetime(2026, 12, 24, 12, 50, 0, tzinfo=NY_TZ))
        self.assertTrue(res["is_trading_day"])
        self.assertEqual(res["trade_date_type"], "MORNING")
        mock_ctx.request_trading_days.assert_called_once_with(
            market="US",
            start="2026-12-24",
            end="2026-12-24",
        )

    def test_negative_cache_closed_uses_short_ttl(self):
        mock_ctx = MagicMock()
        mock_ctx.request_trading_days.side_effect = [
            (RET_OK, []),
            (RET_OK, [{"time": "2026-12-24", "trade_date_type": "MORNING"}]),
        ]
        with patch.object(self.client, "get_quote_context", return_value=mock_ctx), \
             patch("bridge.src.moomoo_client.time.monotonic", side_effect=[100.0, 100.0, 130.0, 165.0, 165.0]):
            first = self.client.get_us_trading_day_info(date(2026, 12, 24))
            cached = self.client.get_us_trading_day_info(date(2026, 12, 24))
            refreshed = self.client.get_us_trading_day_info(date(2026, 12, 24))
        self.assertFalse(first["is_trading_day"])
        self.assertFalse(cached["is_trading_day"])
        self.assertTrue(refreshed["is_trading_day"])
        self.assertEqual(refreshed["trade_date_type"], "MORNING")
        self.assertEqual(mock_ctx.request_trading_days.call_count, 2)


class TestAgentPipelineSessionAndEODAlignmentBVA(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_pipeline.sqlite"
        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.cancel_order.return_value = {"success": True}
        self.pipeline = AgentPipeline(
            db_path=self.db_path,
            moomoo_client=self.mock_client,
        )

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _morning_info(self, d="2026-12-24"):
        return {
            "date": d,
            "is_trading_day": True,
            "trade_date_type": "MORNING",
            "is_early_close": True,
            "regular_open": "09:30:00",
            "regular_close": "13:00:00",
            "day_eod_cutoff": "12:50:00",
            "source": "moomoo_opend",
        }

    def _whole_info(self, d="2026-12-23"):
        return {
            "date": d,
            "is_trading_day": True,
            "trade_date_type": "WHOLE",
            "is_early_close": False,
            "regular_open": "09:30:00",
            "regular_close": "16:00:00",
            "day_eod_cutoff": "15:50:00",
            "source": "moomoo_opend",
        }

    def _holiday_info(self, d="2026-12-25"):
        return {
            "date": d,
            "is_trading_day": False,
            "trade_date_type": "CLOSED",
            "is_early_close": False,
            "regular_open": None,
            "regular_close": None,
            "day_eod_cutoff": None,
            "source": "moomoo_opend",
        }

    def test_regular_hours_early_close_holiday_and_fallbacks(self):
        self.mock_client.get_us_market_status.return_value = {
            "raw_state": "MORNING", "is_open": True, "source": "moomoo_opend"
        }
        self.mock_client.get_us_trading_day_info.return_value = self._morning_info()

        ok, _ = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 24, 12, 59, 59, tzinfo=NY_TZ))
        closed, reason = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 24, 13, 0, 0, tzinfo=NY_TZ))
        self.assertTrue(ok)
        self.assertFalse(closed)
        self.assertIn("09:30-13:00", reason)

        # Holiday closes even if live status says open
        self.mock_client.get_us_trading_day_info.return_value = self._holiday_info()
        h_open, h_reason = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 25, 11, 0, 0, tzinfo=NY_TZ))
        self.assertFalse(h_open)
        self.assertIn("holiday", h_reason.lower())

        # UNAVAILABLE live status falls through to schedule fallback
        self.mock_client.get_us_market_status.return_value = {
            "raw_state": "UNAVAILABLE", "is_open": False, "source": "unavailable"
        }
        self.mock_client.get_us_trading_day_info.return_value = {
            "date": "2026-12-23", "is_trading_day": None, "trade_date_type": "UNAVAILABLE", "source": "unavailable"
        }
        fb_open, _ = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ))
        fb_closed, _ = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 23, 16, 0, 0, tzinfo=NY_TZ))
        self.assertTrue(fb_open)
        self.assertFalse(fb_closed)

        # Live CLOSED state overrides open clock
        self.mock_client.get_us_market_status.return_value = {
            "raw_state": "CLOSED", "category": "closed", "is_open": False, "source": "moomoo_opend"
        }
        self.mock_client.get_us_trading_day_info.return_value = self._whole_info()
        br_open, br_reason = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ))
        self.assertFalse(br_open)
        self.assertIn("CLOSED", br_reason)

        # Live extended session (PRE/AFTER/OVERNIGHT) is rejected for regular hours
        self.mock_client.get_us_market_status.return_value = {
            "raw_state": "AFTER_HOURS_BEGIN", "category": "extended", "is_open": True, "source": "moomoo_opend"
        }
        ext_open, ext_reason = self.pipeline.is_us_regular_trading_hours(datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ))
        self.assertFalse(ext_open)
        self.assertIn("AFTER_HOURS_BEGIN", ext_reason)

        # check_broker_status=False skips OpenD completely
        self.mock_client.reset_mock()
        no_br_open, _ = self.pipeline.is_us_regular_trading_hours(
            datetime(2026, 12, 25, 11, 0, 0, tzinfo=NY_TZ),
            check_broker_status=False,
        )
        self.assertTrue(no_br_open)
        self.mock_client.get_us_market_status.assert_not_called()
        self.mock_client.get_us_trading_day_info.assert_not_called()

    def test_day_eod_flatten_window_bva(self):
        # Half-day (MORNING): [12:50:00, 13:00:00)
        self.mock_client.get_us_trading_day_info.return_value = self._morning_info()
        self.assertFalse(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 24, 12, 49, 59, tzinfo=NY_TZ)))
        self.assertTrue(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 24, 12, 50, 0, tzinfo=NY_TZ)))
        self.assertTrue(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 24, 12, 59, 59, tzinfo=NY_TZ)))
        self.assertFalse(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 24, 13, 0, 0, tzinfo=NY_TZ)))

        # Full day (WHOLE): [15:50:00, 16:00:00)
        self.mock_client.get_us_trading_day_info.return_value = self._whole_info()
        self.assertFalse(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 23, 15, 49, 59, tzinfo=NY_TZ)))
        self.assertTrue(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 23, 15, 50, 0, tzinfo=NY_TZ)))
        self.assertFalse(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 23, 16, 0, 0, tzinfo=NY_TZ)))

        # Holiday: always False
        self.mock_client.get_us_trading_day_info.return_value = self._holiday_info()
        self.assertFalse(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 25, 12, 55, 0, tzinfo=NY_TZ)))
        self.assertFalse(self.pipeline._is_day_eod_flatten_window(datetime(2026, 12, 25, 15, 55, 0, tzinfo=NY_TZ)))

    def test_cancel_unfilled_day_orders_on_half_day(self):
        self.mock_client.get_us_trading_day_info.return_value = self._morning_info()
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status,
                    trading_mode, message, source, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("C-HALF-1", "ORD-HALF-1", "CYC-1", "US.AAPL", "BUY", 10, 200.0, 195.0, 210.0, "SUBMITTED", "SUBMITTED", "DAY", "entry", "AGENT_L4", "2026-12-24T15:00:00+00:00"),
            )
            conn.commit()

        # Before 12:50: does not cancel
        self.assertEqual(self.pipeline.cancel_unfilled_day_orders(datetime(2026, 12, 24, 12, 49, 59, tzinfo=NY_TZ)), [])
        # At 12:50: cancels with dynamic 12:50 label
        cancelled = self.pipeline.cancel_unfilled_day_orders(datetime(2026, 12, 24, 12, 50, 0, tzinfo=NY_TZ))
        self.assertEqual(len(cancelled), 1)
        self.assertEqual(cancelled[0]["order_id"], "ORD-HALF-1")
        with self.pipeline._get_connection() as conn:
            row = conn.execute("SELECT status, message FROM paper_orders WHERE order_id = ?", ("ORD-HALF-1",)).fetchone()
        self.assertEqual(row["status"], "CANCELLED")
        self.assertIn("12:50 NY CANCEL", row["message"])

    def test_evaluate_exit_sentinel_flattens_day_position_on_half_day(self):
        self.mock_client.get_us_trading_day_info.return_value = self._morning_info()
        self.mock_client.query_positions.return_value = [
            {"code": "US.MSFT", "qty": 5, "cost_price": 400.0, "nominal_price": 402.0, "can_sell_qty": 5}
        ]
        self.mock_client.get_security_tradability.return_value = {"tradable": True}
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status,
                    trading_mode, message, source, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("C-POS-1", "ORD-POS-1", "CYC-1", "US.MSFT", "BUY", 5, 400.0, 390.0, 420.0, "FILLED", "FILLED_ALL", "DAY", "entry", "AGENT_L4", "2026-12-24T15:00:00+00:00"),
            )
            conn.commit()

        with patch.object(self.pipeline, "get_trading_enabled_status", return_value=True), \
             patch.object(self.pipeline, "execute_position_exit", return_value={"status": "EXITED", "symbol": "US.MSFT"}) as mock_exit:
            exits = self.pipeline.evaluate_exit_sentinel(
                mock_market_prices={"US.MSFT": 402.0},
                now_ny=datetime(2026, 12, 24, 12, 50, 0, tzinfo=NY_TZ),
            )
        self.assertEqual(len(exits), 1)
        mock_exit.assert_called_once()
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_DAY_TIME_EXIT")

    def test_dispatch_pipeline_cycle_returns_dynamic_market_closed_reason(self):
        self.mock_client.get_us_market_status.return_value = {
            "raw_state": "MORNING", "is_open": True, "source": "moomoo_opend"
        }
        self.mock_client.get_us_trading_day_info.return_value = self._holiday_info()
        with patch.object(self.pipeline, "get_trading_enabled_status", return_value=True):
            res = self.pipeline.dispatch_pipeline_cycle(force_market_hours=False)
        self.assertEqual(res["status"], "MARKET_CLOSED")
        self.assertIn("holiday", res["message"].lower())


class TestScreenerOpendMarketStatusBVA(unittest.TestCase):
    def test_map_opend_market_state_all_variants(self):
        for s in ("MORNING", "AFTERNOON", "MarketState.morning"):
            self.assertEqual(screener_main.map_opend_market_state(s), ("OPEN", True))
        for s in (
            "PRE_MARKET_BEGIN", "PRE_MARKET_END",
            "AFTER_HOURS_BEGIN", "AFTER_HOURS_END",
            "OVERNIGHT", "NIGHT", "NIGHT_OPEN",
            "WAITING_OPEN", "AUCTION",
        ):
            self.assertEqual(screener_main.map_opend_market_state(s), ("PRE_POST", False))
        for s in ("CLOSED", "REST", "NONE", "NIGHT_END"):
            self.assertEqual(screener_main.map_opend_market_state(s), ("CLOSED", False))
        for s in (None, "", "   ", "UNAVAILABLE", "UNKNOWN_FUTURE"):
            self.assertIsNone(screener_main.map_opend_market_state(s))

    def test_fetch_market_universe_qot_not_logged_in_returns_none_market_status(self):
        mock_ctx = MagicMock()
        mock_ctx._status = screener_main.ContextStatus.READY if screener_main.ContextStatus else "READY"
        mock_ctx.get_global_state.return_value = (screener_main.RET_OK, {"qot_logined": False, "market_us": "MORNING"})
        mock_ctx.get_history_kl_quota.return_value = (screener_main.RET_OK, (0, 100, []))
        mock_ctx.get_market_snapshot.return_value = (screener_main.RET_OK, MagicMock(empty=True))
        mock_ctx.stock_screen.return_value = (screener_main.RET_OK, (True, 0, []))

        with patch.object(screener_main, "OpenQuoteContext", return_value=mock_ctx), \
             patch.object(screener_main, "StockScreenRequest", MagicMock()), \
             patch.object(screener_main, "SimpleProperty", MagicMock()), \
             patch.object(screener_main, "get_us_exchange_mapping", return_value={"US.AAPL": "US_NASDAQ"}):
            res = screener_main.fetch_market_universe("127.0.0.1", 11111)
        self.assertIsNone(res.market_status)

    def test_screener_main_falls_back_when_opend_market_status_is_none(self):
        fake_res = screener_main.FetchMarketUniverseResult([], 0.0, "OPEND_UNAVAILABLE", "down", 0, 0, market_status=None)
        fake_output = MagicMock(
            source="OPEND_UNAVAILABLE",
            market_status="CLOSED",
            watchlist=[],
            funnel=MagicMock(
                cloud_raw_returned=0,
                otc_filtered_count=0,
                stage0_quality_passed=0,
                lane_momentum_candidates=0,
                lane_setup_candidates=0,
            ),
        )
        with patch.object(screener_main, "fetch_market_universe", return_value=fake_res), \
             patch.object(screener_main, "determine_market_status", return_value=("CLOSED", False)) as mock_det, \
             patch.object(screener_main, "CloudScreener") as mock_cs_cls, \
             patch.object(screener_main, "QuotaTracker"), \
             patch.object(screener_main.signal, "signal"), \
             patch.object(screener_main.time, "sleep", side_effect=lambda _: setattr(screener_main, "running", False)):
            mock_cs = mock_cs_cls.return_value
            mock_cs.trading_mode = "DAY"
            mock_cs.process_and_save.return_value = fake_output
            screener_main.running = True
            screener_main.main()
            screener_main.running = True

        mock_det.assert_called_once()
        self.assertEqual(mock_cs.process_and_save.call_args.kwargs["market_status"], "CLOSED")
        self.assertEqual(mock_cs.process_and_save.call_args.kwargs["is_live"], False)


if __name__ == "__main__":
    unittest.main()
