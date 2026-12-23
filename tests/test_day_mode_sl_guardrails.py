"""Tests for DAY-mode 15m ATR enforcement and max stop-loss % safety cap."""

import math
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.paperclip_dispatcher import PaperclipDispatcher
from bridge.src.routes.agents import _build_danial_hard_rules_guide, _compact_technical_entry, get_agent_cycle_context
from bridge.src.routes.market import build_candidate_kline_payload

NY_TZ = ZoneInfo("America/New_York")


def _make_recent_15m_candles(count: int = 20, base_price: float = 10.0) -> list[dict]:
    now_ny = datetime.now(NY_TZ)
    candles = []
    for i in range(count):
        candles.append({
            "time_key": now_ny.strftime("%Y-%m-%d 10:00:00"),
            "open": base_price,
            "high": round(base_price + 0.15, 2),
            "low": round(base_price - 0.10, 2),
            "close": round(base_price + 0.05, 2),
            "volume": 50000,
        })
    return candles


def _make_test_pipeline(tmpdir: str) -> AgentPipeline:
    db_path = Path(tmpdir) / "agent_activity.sqlite"
    mock_client = MagicMock()
    mock_client.is_connected.return_value = True
    mock_client.get_connection_status.return_value = "CONNECTED"
    mock_client.query_positions.return_value = []
    mock_client.query_pending_orders.return_value = []
    mock_client.query_accounts.return_value = [{"acc_id": "3123530", "total_assets": 1000.0, "cash": 1000.0}]
    mock_client.submit_order.return_value = {"order_id": "ORD-TEST-1", "status": "FILLED"}
    mock_client._positions_stale = False
    pipeline = AgentPipeline(db_path=db_path, moomoo_client=mock_client)
    pipeline.get_pause_buying_status = MagicMock(return_value=False)
    pipeline.get_max_buying_power_limit = MagicMock(return_value=1000.0)
    pipeline.hard_rules_engine.get_circuit_breaker_status = MagicMock(return_value=False)
    pipeline.hard_rules_engine.get_day_trades_last_5_days = MagicMock(return_value=0)
    pipeline.hard_rules_engine.validate_all = MagicMock(return_value={"passed": True, "rules": []})
    pipeline.hard_rules_engine.register_order_processed = MagicMock()
    return pipeline


class TestDayModeMaxSlConfig(unittest.TestCase):
    def setUp(self):
        self._orig = BridgeConfig.DAY_MODE_MAX_SL_PCT

    def tearDown(self):
        BridgeConfig.DAY_MODE_MAX_SL_PCT = self._orig

    def test_invalid_values_fallback_to_default_0_04(self):
        invalid_values = [0, 0.0, -0.01, 0.2001, 0.5, True, False, float("nan"), float("inf"), float("-inf"), "abc", None]
        for bad in invalid_values:
            with self.subTest(bad=bad):
                BridgeConfig.DAY_MODE_MAX_SL_PCT = bad
                self.assertEqual(BridgeConfig.get_day_mode_max_sl_pct(), 0.04)

    def test_valid_boundary_values(self):
        BridgeConfig.DAY_MODE_MAX_SL_PCT = 0.001
        self.assertEqual(BridgeConfig.get_day_mode_max_sl_pct(), 0.001)
        BridgeConfig.DAY_MODE_MAX_SL_PCT = 0.20
        self.assertEqual(BridgeConfig.get_day_mode_max_sl_pct(), 0.20)
        BridgeConfig.DAY_MODE_MAX_SL_PCT = 0.03
        self.assertEqual(BridgeConfig.get_day_mode_max_sl_pct(), 0.03)


class TestMarketKlineInterval(unittest.TestCase):
    def test_day_mode_requests_15m_history_and_freshness(self):
        mock_pipeline = MagicMock()
        mock_pipeline.get_pause_buying_status.return_value = False
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": _make_recent_15m_candles()}

        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"), \
             patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)) as mock_fresh:
            payload = build_candidate_kline_payload("US.USAR", num=60, caller="tariq", include_candles=False)

        mock_client.get_history_kline.assert_called_once_with("US.USAR", interval="15m", num=60)
        mock_fresh.assert_called_once()
        self.assertEqual(mock_fresh.call_args.kwargs.get("interval"), "15m")
        self.assertEqual(payload["kline_interval"], "15m")
        self.assertEqual(payload["trading_mode"], "DAY")

    def test_day_mode_fallback_cur_kline_uses_15m_and_releases_15m(self):
        mock_pipeline = MagicMock()
        mock_pipeline.get_pause_buying_status.return_value = False
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": []}
        mock_client.get_cur_kline_with_sub.return_value = {"status": "OK", "candles": _make_recent_15m_candles(), "sub_acquired": True}

        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"), \
             patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)):
            payload = build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False)

        mock_client.get_cur_kline_with_sub.assert_called_once_with("US.MP", interval="15m", num=60)
        mock_client.release_kline_subscription.assert_called_once_with("US.MP", interval="15m")
        self.assertEqual(payload["kline_interval"], "15m")

    def test_swing_mode_requests_day_interval(self):
        mock_pipeline = MagicMock()
        mock_pipeline.get_pause_buying_status.return_value = False
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": _make_recent_15m_candles()}

        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="SWING"), \
             patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)) as mock_fresh:
            payload = build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False)

        mock_client.get_history_kline.assert_called_once_with("US.MP", interval="day", num=60)
        self.assertEqual(mock_fresh.call_args.kwargs.get("interval"), "day")
        self.assertEqual(payload["kline_interval"], "day")
        self.assertEqual(payload["trading_mode"], "SWING")


class TestHaziqAndSubmitDaySlCap(unittest.TestCase):
    def setUp(self):
        self._orig_sl_pct = BridgeConfig.DAY_MODE_MAX_SL_PCT
        BridgeConfig.DAY_MODE_MAX_SL_PCT = 0.04
        self._tmpdir = tempfile.TemporaryDirectory()
        self.pipeline = _make_test_pipeline(self._tmpdir.name)

    def tearDown(self):
        BridgeConfig.DAY_MODE_MAX_SL_PCT = self._orig_sl_pct
        self._tmpdir.cleanup()

    def test_haziq_caps_day_mode_wide_atr_sl_and_avoids_rounding_self_reject(self):
        for price, atr_14 in [(6.435, 0.707), (6.43, 0.707), (44.14, 2.969)]:
            with self.subTest(price=price, atr_14=atr_14):
                candidate = {"symbol": "US.USAR", "price": price, "trading_mode": "DAY", "adv_20": 5_000_000}
                tariq = {"s_tech": 80.0, "atr_14": atr_14}
                nawwar = {"s_sent_norm": 82.0}
                res = self.pipeline.evaluate_haziq_synthesis(
                    candidate=candidate,
                    tariq_res=tariq,
                    nawwar_res=nawwar,
                    account_equity=1000.0,
                    trading_mode="DAY",
                )
                sl = res["stop_loss_price"]
                effective_price = round(price, 2) if price >= 1.0 else round(price, 4)
                expected_ceil_sl = math.ceil(effective_price * (1.0 - 0.04) * 100.0) / 100.0
                self.assertGreaterEqual(sl, expected_ceil_sl)
                sl_pct = (effective_price - sl) / effective_price
                self.assertLessEqual(sl_pct, 0.04 + 1e-9)

                # Must not self-reject in _submit_approved_buy_order on DAY_MODE_MAX_SL_CAP
                order_req = {
                    "client_order_id": f"TEST-SL-{price}",
                    "symbol": "US.USAR",
                    "order_side": "BUY",
                    "quantity": max(1, res["allocated_shares"]),
                    "entry_price": effective_price,
                    "stop_loss_price": sl,
                    "trading_mode": "DAY",
                    "time_in_force": "DAY",
                }
                with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}):
                    submit_resp = self.pipeline._submit_approved_buy_order(
                        cycle_id="CYC-TEST",
                        symbol="US.USAR",
                        order_req_data=order_req,
                        take_profit_price=res["take_profit_price"],
                        candidate=candidate,
                        mode="DAY",
                    )
                self.assertNotIn("DAY_MODE_MAX_SL_CAP", str(submit_resp.get("message", "")))

    def test_submit_rejects_day_mode_sl_above_cap_and_boundary(self):
        # 1) US.USAR regression: -16.4% SL rejected
        bad_order = {
            "client_order_id": "TEST-USAR-BAD",
            "symbol": "US.USAR",
            "order_side": "BUY",
            "quantity": 9,
            "entry_price": 6.425,
            "stop_loss_price": 5.37,
            "trading_mode": "DAY",
            "time_in_force": "DAY",
        }
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}):
            resp = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.USAR",
                order_req_data=bad_order,
                take_profit_price=8.03,
                candidate={"symbol": "US.USAR", "price": 6.425, "adv_20": 5_000_000},
                mode="DAY",
            )
        self.assertFalse(resp["success"])
        self.assertEqual(resp["status"], "REJECTED")
        self.assertIn("DAY_MODE_MAX_SL_CAP", resp["message"])

        # 2) Exact 4.00% passes DAY_MODE_MAX_SL_CAP
        exact_order = {
            "client_order_id": "TEST-EXACT-4",
            "symbol": "US.AAPL",
            "order_side": "BUY",
            "quantity": 2,
            "entry_price": 100.0,
            "stop_loss_price": 96.0,
            "trading_mode": "DAY",
            "time_in_force": "DAY",
        }
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}):
            resp_exact = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.AAPL",
                order_req_data=exact_order,
                take_profit_price=108.0,
                candidate={"symbol": "US.AAPL", "price": 100.0, "adv_20": 5_000_000},
                mode="DAY",
            )
        self.assertNotIn("DAY_MODE_MAX_SL_CAP", str(resp_exact.get("message", "")))

        # 3) 4.01% rejected
        over_order = {**exact_order, "client_order_id": "TEST-OVER-401", "stop_loss_price": 95.99}
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}):
            resp_over = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.AAPL",
                order_req_data=over_order,
                take_profit_price=108.0,
                candidate={"symbol": "US.AAPL", "price": 100.0, "adv_20": 5_000_000},
                mode="DAY",
            )
        self.assertFalse(resp_over["success"])
        self.assertIn("DAY_MODE_MAX_SL_CAP", resp_over["message"])

    def test_swing_mode_exempt_from_day_sl_cap(self):
        swing_order = {
            "client_order_id": "TEST-SWING-9PCT",
            "symbol": "US.MP",
            "order_side": "BUY",
            "quantity": 2,
            "entry_price": 44.0,
            "stop_loss_price": 40.04,  # 9.0%
            "trading_mode": "SWING",
            "time_in_force": "GTC",
        }
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}), \
             patch("bridge.src.config.BridgeConfig.get_trading_mode", return_value="SWING"):
            resp = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.MP",
                order_req_data=swing_order,
                take_profit_price=55.0,
                candidate={"symbol": "US.MP", "price": 44.0, "adv_20": 5_000_000},
                mode="SWING",
            )
        self.assertNotIn("DAY_MODE_MAX_SL_CAP", str(resp.get("message", "")))

    def test_db_day_mode_blocks_stale_swing_arg_bypass(self):
        bypass_order = {
            "client_order_id": "TEST-DB-DAY-BYPASS",
            "symbol": "US.MP",
            "order_side": "BUY",
            "quantity": 2,
            "entry_price": 44.0,
            "stop_loss_price": 40.04,  # 9.0%
            "trading_mode": "SWING",
            "time_in_force": "GTC",
        }
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}), \
             patch("bridge.src.config.BridgeConfig.get_trading_mode", return_value="DAY"):
            resp = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.MP",
                order_req_data=bypass_order,
                take_profit_price=55.0,
                candidate={"symbol": "US.MP", "price": 44.0, "adv_20": 5_000_000},
                mode="SWING",
            )
        self.assertFalse(resp["success"])
        self.assertIn("DAY_MODE_MISMATCH", resp["message"])

        # Same spoofed SWING/GTC with tight SL <= 4% is still blocked by DAY_MODE_MISMATCH
        tight_spoof = {**bypass_order, "client_order_id": "TEST-DB-DAY-SPOOF-TIGHT", "stop_loss_price": 43.0}
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}), \
             patch("bridge.src.config.BridgeConfig.get_trading_mode", return_value="DAY"):
            resp_tight = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.MP",
                order_req_data=tight_spoof,
                take_profit_price=50.0,
                candidate={"symbol": "US.MP", "price": 44.0, "adv_20": 5_000_000},
                mode="SWING",
            )
        self.assertFalse(resp_tight["success"])
        self.assertIn("DAY_MODE_MISMATCH", resp_tight["message"])

    def test_dynamic_override_0_03_updates_guide_prompt_haziq_and_submit(self):
        BridgeConfig.DAY_MODE_MAX_SL_PCT = 0.03
        with patch("bridge.src.config.BridgeConfig.get_trading_mode", return_value="DAY"):
            guide = _build_danial_hard_rules_guide(buying_ceiling=1000.0)
            self.assertEqual(guide["trading_mode"], "DAY")
            self.assertEqual(guide["kline_interval"], "15m")
            self.assertEqual(guide["day_mode_max_sl_pct"], 3.0)

            dispatcher = PaperclipDispatcher(bridge_base_url="http://127.0.0.1:8005")
            _, desc = dispatcher._build_l2_task_spec("CYC-1", "BUY", ["US.MP"], [])
            self.assertIn('"trading_mode": "DAY"', desc)
            self.assertIn("15m intraday ATR", desc)
            self.assertIn("SL <= 3% of entry", desc)

        res = self.pipeline.evaluate_haziq_synthesis(
            candidate={"symbol": "US.MP", "price": 100.0, "trading_mode": "DAY", "adv_20": 5_000_000},
            tariq_res={"s_tech": 80.0, "atr_14": 5.0},
            nawwar_res={"s_sent_norm": 82.0},
            account_equity=1000.0,
            trading_mode="DAY",
        )
        self.assertEqual(res["stop_loss_price"], 97.0)

        # Verify _submit_approved_buy_order also enforces dynamic 0.03 override
        override_order = {
            "client_order_id": "TEST-OVR-003",
            "symbol": "US.MP",
            "order_side": "BUY",
            "quantity": 2,
            "entry_price": 100.0,
            "stop_loss_price": 96.5,  # 3.5% > 3.0% override
            "trading_mode": "DAY",
            "time_in_force": "DAY",
        }
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}):
            resp_ovr = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.MP",
                order_req_data=override_order,
                take_profit_price=108.0,
                candidate={"symbol": "US.MP", "price": 100.0, "adv_20": 5_000_000},
                mode="DAY",
            )
        self.assertFalse(resp_ovr["success"])
        self.assertIn("DAY_MODE_MAX_SL_CAP", resp_ovr["message"])

        # Whitespace mode falls back to order_req_obj.trading_mode ("DAY")
        ws_order = {**override_order, "client_order_id": "TEST-WS-MODE"}
        with patch("bridge.src.agent_pipeline.MoomooFeeModel.evaluate_fee_drag_gate", return_value={"passed": True}):
            resp_ws = self.pipeline._submit_approved_buy_order(
                cycle_id="CYC-TEST",
                symbol="US.MP",
                order_req_data=ws_order,
                take_profit_price=108.0,
                candidate={"symbol": "US.MP", "price": 100.0, "adv_20": 5_000_000},
                mode="   ",
            )
        self.assertFalse(resp_ws["success"])
        self.assertIn("DAY_MODE_MAX_SL_CAP", resp_ws["message"])

        # Whitespace-only interval in market payload falls back to mode interval
        mock_pipeline = MagicMock()
        mock_pipeline.get_pause_buying_status.return_value = False
        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": _make_recent_15m_candles()}
        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"), \
             patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)):
            ws_payload = build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False, interval="   ")
        self.assertEqual(ws_payload["kline_interval"], "15m")

        # Invalid interval falls back to mode default instead of echoing unknown string
        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"), \
             patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)):
            bad_payload = build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False, interval="15min")
        self.assertEqual(bad_payload["kline_interval"], "15m")

        # Subscription is released ONLY when sub_acquired=True
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": []}
        mock_client.get_cur_kline_with_sub.return_value = {"status": "ERROR", "candles": [], "sub_acquired": False}
        mock_client.release_kline_subscription.reset_mock()
        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"):
            build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False)
        mock_client.release_kline_subscription.assert_not_called()

        mock_client.get_cur_kline_with_sub.return_value = {"status": "ERROR", "candles": [], "sub_acquired": True}
        mock_client.release_kline_subscription.reset_mock()
        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"):
            build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False)
        mock_client.release_kline_subscription.assert_called_once_with("US.MP", interval="15m")

        # Subscription is NOT released if get_cur_kline_with_sub raises before acquiring
        mock_client.get_cur_kline_with_sub.side_effect = RuntimeError("sub failed")
        mock_client.release_kline_subscription.reset_mock()
        with patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.BridgeConfig.get_trading_mode", return_value="DAY"):
            build_candidate_kline_payload("US.MP", num=60, caller="tariq", include_candles=False)
        mock_client.release_kline_subscription.assert_not_called()
        mock_client.get_cur_kline_with_sub.side_effect = None

    def test_sub_dollar_day_sl_cap_uses_4_decimal_precision(self):
        BridgeConfig.DAY_MODE_MAX_SL_PCT = 0.04
        res = self.pipeline.evaluate_haziq_synthesis(
            candidate={"symbol": "US.PENNY", "price": 0.10, "trading_mode": "DAY", "adv_20": 5_000_000},
            tariq_res={"s_tech": 80.0, "atr_14": 0.05},
            nawwar_res={"s_sent_norm": 82.0},
            account_equity=1000.0,
            trading_mode="DAY",
        )
        self.assertEqual(res["stop_loss_price"], 0.096)
        self.assertEqual(round(0.10 - res["stop_loss_price"], 4), 0.004)
        # Mode B fee floor may raise TP1 above the raw 1:2 R:R target (0.108)
        self.assertGreaterEqual(res["take_profit_price"], 0.108)
        # With $10 risk capital & $0.004/share risk, shares must exceed the old 0.05 fallback cap (200)
        self.assertGreater(res["allocated_shares"], 200)
        self.assertLessEqual((0.10 - res["stop_loss_price"]) / 0.10, 0.04 + 1e-9)

    def test_is_kline_fresh_enforces_intraday_15m_staleness(self):
        from bridge.src.agent_pipeline import is_kline_fresh

        now_ny = datetime(2026, 12, 23, 14, 0, 0, tzinfo=NY_TZ)  # Wed 14:00 NY
        # 2 trading days old (Mon) rejected for 15m
        ok_old_day, _ = is_kline_fresh([{"time_key": "2026-12-21 15:45:00"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_old_day)
        # Same-day bar > 120m old during RTH rejected for 15m
        ok_old_intraday, _ = is_kline_fresh([{"time_key": "2026-12-23 10:00:00"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_old_intraday)
        # Recent same-day 15m bar passes
        ok_fresh, _ = is_kline_fresh([{"time_key": "2026-12-23 13:45:00"}], interval="15m", now_ny=now_ny)
        self.assertTrue(ok_fresh)

        # Real get_cur_kline_with_sub intraday format (int `time` + `time_str`, no `time_key`)
        cur_bar = {"time": int(now_ny.timestamp()), "time_str": "2026-12-23 13:45:00"}
        ok_cur, _ = is_kline_fresh([cur_bar], interval="15m", now_ny=now_ny)
        self.assertTrue(ok_cur)
        # Numeric-only `time` fallback works without INVALID_KLINE_TIMESTAMP
        ok_unix, _ = is_kline_fresh([{"time": int(now_ny.timestamp())}], interval="15m", now_ny=now_ny)
        self.assertTrue(ok_unix)
        # Naive now_ny does not raise TypeError
        naive_now = datetime(2026, 12, 23, 14, 0, 0)
        ok_naive, _ = is_kline_fresh([{"time_str": "2026-12-23 13:45:00"}], interval="15m", now_ny=naive_now)
        self.assertTrue(ok_naive)
        # ISO T-separated timestamp and UTC now_ny both handled properly
        utc_now = datetime(2026, 12, 23, 19, 0, 0, tzinfo=timezone.utc)  # 14:00 NY
        ok_iso_stale, _ = is_kline_fresh([{"time_str": "2026-12-23T10:00:00"}], interval="15m", now_ny=utc_now)
        self.assertFalse(ok_iso_stale)
        # Offset-aware UTC Z timestamp (upper & lower): 15:00Z = 10:00 NY (4h stale at 14:00 NY)
        ok_z_stale, _ = is_kline_fresh([{"time_str": "2026-12-23T15:00:00Z"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_z_stale)
        ok_zl_stale, _ = is_kline_fresh([{"time_str": "2026-12-23T15:00:00z"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_zl_stale)
        # Weekend frozen Friday morning bar rejected
        sat_ny = datetime(2026, 12, 26, 12, 0, 0, tzinfo=NY_TZ)
        ok_wknd_morn, _ = is_kline_fresh([{"time_key": "2026-12-25 09:30:00"}], interval="15m", now_ny=sat_ny)
        self.assertFalse(ok_wknd_morn)
        # Previous trading day morning bar during RTH is rejected for 15m (not bypassed by max_trading_days=1)
        ok_prev_day_rth, _ = is_kline_fresh([{"time_key": "2026-12-22 09:45:00"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_prev_day_rth)
        # Non-finite or millisecond numeric Unix timestamps fail closed cleanly
        for bad_ts in (float("nan"), float("inf"), float("-inf"), 1798052400000):
            ok_bad, reason = is_kline_fresh([{"time": bad_ts}], interval="15m", now_ny=now_ny)
            self.assertFalse(ok_bad)
            self.assertIn("INVALID_KLINE_TIMESTAMP", reason)
        # Malformed time suffix fails closed cleanly (no silent fallback)
        ok_malformed, reason_m = is_kline_fresh([{"time_key": "2026-12-23 99:99:99"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_malformed)
        self.assertIn("INVALID_KLINE_TIMESTAMP", reason_m)
        # Future timestamp (clock skew) and future date fail closed cleanly
        ok_fut_time, reason_ft = is_kline_fresh([{"time_key": "2026-12-23 14:30:00"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_fut_time)
        self.assertIn("FUTURE_KLINE_TIMESTAMP", reason_ft)
        ok_fut_date, reason_fd = is_kline_fresh([{"time_key": "2099-01-01 10:00:00"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_fut_date)
        self.assertIn("FUTURE_KLINE_TIMESTAMP", reason_fd)
        # During opening grace window (09:35 NY), prior session's close bar is allowed,
        # but a prior session MORNING bar (09:45) is rejected
        open_grace_ny = datetime(2026, 12, 23, 9, 35, 0, tzinfo=NY_TZ)
        ok_open_grace, _ = is_kline_fresh([{"time_key": "2026-12-22 15:45:00"}], interval="15m", now_ny=open_grace_ny)
        self.assertTrue(ok_open_grace)
        ok_prior_morn, _ = is_kline_fresh([{"time_key": "2026-12-22 09:45:00"}], interval="15m", now_ny=open_grace_ny)
        self.assertFalse(ok_prior_morn)
        # Pre-market (08:00 NY) prior-session morning bar (10:00) is rejected; prior close (15:45) allowed
        pre_mkt_ny = datetime(2026, 12, 23, 8, 0, 0, tzinfo=NY_TZ)
        ok_pre_stale, _ = is_kline_fresh([{"time_key": "2026-12-22 10:00:00"}], interval="15m", now_ny=pre_mkt_ny)
        self.assertFalse(ok_pre_stale)
        ok_pre_close, _ = is_kline_fresh([{"time_key": "2026-12-22 15:45:00"}], interval="15m", now_ny=pre_mkt_ny)
        self.assertTrue(ok_pre_close)
        # Same-day bar frozen at 09:30 NY after market close (16:05 NY) is rejected
        after_close_ny = datetime(2026, 12, 23, 16, 5, 0, tzinfo=NY_TZ)
        ok_frozen, _ = is_kline_fresh([{"time_key": "2026-12-23 09:30:00"}], interval="15m", now_ny=after_close_ny)
        self.assertFalse(ok_frozen)
        # Prior-day 15:45 bar evaluated post-close (16:05 NY) is rejected (missing today's session)
        ok_missing_today, _ = is_kline_fresh([{"time_key": "2026-12-22 15:45:00"}], interval="15m", now_ny=after_close_ny)
        self.assertFalse(ok_missing_today)
        # Date-only bar passed for intraday 15m fails closed
        ok_date_only, reason_do = is_kline_fresh([{"time_key": "2026-12-23"}], interval="15m", now_ny=now_ny)
        self.assertFalse(ok_date_only)
        self.assertIn("MISSING_INTRADAY_TIME", reason_do)

    def test_tariq_pipeline_sub_acquired_refcount_parity(self):
        mock_client = self.pipeline.moomoo_client
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": []}
        cand = {"symbol": "US.MP", "price": 44.0, "trading_mode": "DAY", "adv_20": 5_000_000}

        open_now = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        with patch("bridge.src.config.BridgeConfig.get_trading_mode", return_value="DAY"):
            # sub_acquired=False must NOT release subscription
            mock_client.get_cur_kline_with_sub.return_value = {"status": "ERROR", "candles": [], "sub_acquired": False}
            mock_client.release_kline_subscription.reset_mock()
            self.pipeline.evaluate_tariq_technical(candidate=cand, trading_mode="DAY", now_ny=open_now)
            mock_client.release_kline_subscription.assert_not_called()

            # sub_acquired=True MUST release with interval="15m"
            mock_client.get_cur_kline_with_sub.return_value = {"status": "ERROR", "candles": [], "sub_acquired": True}
            mock_client.release_kline_subscription.reset_mock()
            self.pipeline.evaluate_tariq_technical(candidate=cand, trading_mode="DAY", now_ny=open_now)
            mock_client.release_kline_subscription.assert_called_once_with("US.MP", interval="15m")

            # Exception before return must NOT release
            mock_client.get_cur_kline_with_sub.side_effect = RuntimeError("sub failed")
            mock_client.release_kline_subscription.reset_mock()
            self.pipeline.evaluate_tariq_technical(candidate=cand, trading_mode="DAY", now_ny=open_now)
            mock_client.release_kline_subscription.assert_not_called()
            mock_client.get_cur_kline_with_sub.side_effect = None

    def test_direct_submit_trade_enforces_day_mode_guards(self):
        from fastapi import HTTPException
        from bridge.src.hard_rules import OrderRequest
        from bridge.src.routes.trade import submit_trade

        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_connection_status.return_value = "CONNECTED"
        mock_client.get_account_equity.return_value = 1000.0
        mock_client.submit_order.return_value = {"order_id": "ORD-DIRECT-1", "status": "SUBMITTED"}
        mock_engine = MagicMock()
        mock_engine.validate_all.return_value = None
        mock_engine.get_verified_equity.return_value = 1000.0
        mock_pipeline = MagicMock()
        mock_pipeline.get_max_buying_power_limit.return_value = 1000.0

        with patch("bridge.src.routes.trade.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.trade.engine", mock_engine), \
             patch("bridge.src.routes.trade.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.trade._load_market_watchlist", return_value={}), \
             patch("bridge.src.routes.trade.BridgeConfig.get_trading_mode", return_value="DAY"):
            # 1) Spoofed SWING/GTC blocked in DAY mode
            spoof_order = OrderRequest(
                client_order_id="DIR-SPOOF", symbol="US.AAPL", quantity=1,
                entry_price=100.0, stop_loss_price=97.0, order_side="BUY",
                time_in_force="GTC", trading_mode="SWING",
            )
            with self.assertRaises(HTTPException) as ctx_spoof:
                submit_trade(spoof_order, caller="test")
            self.assertEqual(ctx_spoof.exception.status_code, 400)
            self.assertEqual(ctx_spoof.exception.detail["rule_code"], "DAY_MODE_MISMATCH")

            # 2) DAY BUY > 4% SL blocked
            wide_order = OrderRequest(
                client_order_id="DIR-WIDE", symbol="US.AAPL", quantity=1,
                entry_price=100.0, stop_loss_price=95.0, order_side="BUY",
                time_in_force="DAY", trading_mode="DAY",
            )
            with self.assertRaises(HTTPException) as ctx_wide:
                submit_trade(wide_order, caller="test")
            self.assertEqual(ctx_wide.exception.status_code, 400)
            self.assertEqual(ctx_wide.exception.detail["rule_code"], "DAY_MODE_MAX_SL_CAP")

            # 3) SELL order exempt from DAY BUY guards
            sell_order = OrderRequest(
                client_order_id="DIR-SELL", symbol="US.AAPL", quantity=1,
                entry_price=100.0, stop_loss_price=110.0, order_side="SELL",
                time_in_force="DAY", trading_mode="DAY",
            )
            resp_sell = submit_trade(sell_order, caller="test")
            self.assertEqual(resp_sell.status, "SUBMITTED")


class TestCycleContextE2E(unittest.TestCase):
    def test_cycle_context_returns_15m_metadata_for_tariq_and_keeps_summary_keys_for_haziq(self):
        mock_pipeline = MagicMock()
        mock_pipeline.get_pending_candidates.return_value = {
            "candidates": [{"symbol": "US.USAR", "pipeline_status": "PENDING_L1"}]
        }
        mock_pipeline.get_deliberations.return_value = []
        mock_pipeline.get_pause_buying_status.return_value = False
        mock_pipeline.get_max_buying_power_limit.return_value = 1000.0
        mock_pipeline._is_tradable_position.return_value = True

        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_history_kline.return_value = {"status": "OK", "candles": _make_recent_15m_candles()}

        with patch("bridge.src.routes.agents.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_agent_pipeline", return_value=mock_pipeline), \
             patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
             patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)), \
             patch("bridge.src.config.BridgeConfig.get_trading_mode", return_value="DAY"), \
             patch("bridge.src.routes.trade.get_positions", return_value={"positions": []}), \
             patch("bridge.src.routes.trade.get_accounts_list", return_value=[]):
            tariq_ctx = get_agent_cycle_context(cycle_id="CYC-E2E", agent="tariq", num=60, trailing_bars=3, caller="tariq")
            haziq_ctx = get_agent_cycle_context(cycle_id="CYC-E2E", agent="haziq", num=60, trailing_bars=3, caller="haziq")

        self.assertEqual(tariq_ctx["technicals"]["US.USAR"]["kline_interval"], "15m")
        self.assertEqual(tariq_ctx["technicals"]["US.USAR"]["trading_mode"], "DAY")
        self.assertEqual(set(haziq_ctx["technicals"]["US.USAR"].keys()), {"kline_fresh", "atr_14", "latest_close"})
        self.assertEqual(haziq_ctx["hard_rules_guide"]["trading_mode"], "DAY")
        self.assertEqual(haziq_ctx["hard_rules_guide"]["kline_interval"], "15m")
        self.assertEqual(haziq_ctx["hard_rules_guide"]["day_mode_max_sl_pct"], 4.0)


if __name__ == "__main__":
    unittest.main()
