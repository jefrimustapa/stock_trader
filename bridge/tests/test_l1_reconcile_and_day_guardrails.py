"""Regression, BVA, and wiring tests for L1 reconciler cooldown/cadence and DAY BUY guardrail fields."""

import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.routes.agents import _compact_technical_entry
from bridge.src.routes.market import build_candidate_kline_payload


def _make_mock_client(candles=None):
    client = MagicMock()
    client.is_connected.return_value = True
    client.get_connection_status.return_value = "CONNECTED"
    client._positions_stale = False
    client.query_positions.return_value = []
    client.query_orders.return_value = []
    client.get_account_info.return_value = {
        "total_assets": 100000.0,
        "cash": 100000.0,
        "buying_power": 100000.0,
    }
    client.submit_order.return_value = {"order_id": "ORD-OK", "status": "FILLED"}
    if candles is not None:
        client.get_history_kline.return_value = {"status": "OK", "candles": candles}
    else:
        client.get_history_kline.return_value = {"status": "OK", "candles": []}
    return client


def _sample_intraday_candles(n: int = 20, base_price: float = 10.0, high_spike: float = 10.8):
    """Build deterministic intraday 15m candles in regular NY session (2026-12-30)."""
    candles = []
    start = datetime(2026, 12, 30, 9, 30)
    for i in range(n):
        ts = (start + timedelta(minutes=15 * i)).strftime("%Y-%m-%d %H:%M:%S")
        close = round(base_price + (0.01 * (i % 3)), 4)
        high = round(high_spike if i == n - 3 else close + 0.15, 4)
        low = round(close - 0.15, 4)
        candles.append({
            "time": ts,
            "open": base_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": 10000 + i * 500,
        })
    return candles


def _make_pipeline(tmpdir: str, mock_client=None, dispatcher=None) -> AgentPipeline:
    db_path = Path(tmpdir) / "agent_activity.sqlite"
    client = mock_client or _make_mock_client()
    p = AgentPipeline(db_path=db_path, moomoo_client=client, dispatcher=dispatcher)
    p.get_max_buying_power_limit = lambda: 1000.0
    p.get_pause_buying_status = lambda: False
    p.hard_rules_engine.validate_all = MagicMock(return_value=None)
    return p


class TestCompactAndMarketKlinePayload(unittest.TestCase):
    def test_compact_technical_entry_preserves_session_high_and_vwap_both_modes(self):
        payload = {
            "data_source": "MOOMOO_KLINE_REAL",
            "kline_interval": "15m",
            "trading_mode": "DAY",
            "kline_fresh": True,
            "stale_reason": None,
            "atr_14": 0.42,
            "session_high": 12.80,
            "vwap": 12.35,
            "support_levels": [11.9],
            "resistance_levels": [13.0],
            "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3},
        }
        full_entry = _compact_technical_entry(payload, summary_only=False)
        summary_entry = _compact_technical_entry(payload, summary_only=True)

        self.assertEqual(full_entry.get("session_high"), 12.80)
        self.assertEqual(full_entry.get("vwap"), 12.35)
        self.assertEqual(summary_entry.get("session_high"), 12.80)
        self.assertEqual(summary_entry.get("vwap"), 12.35)

    def test_build_candidate_kline_payload_includes_session_high_and_vwap(self):
        candles = _sample_intraday_candles(n=20, base_price=10.0, high_spike=10.8)
        mock_client = _make_mock_client(candles=candles)
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            with patch("bridge.src.routes.market.get_agent_pipeline", return_value=pipeline), \
                 patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client), \
                 patch("bridge.src.routes.market.is_kline_fresh", return_value=(True, None)):
                payload = build_candidate_kline_payload("US.RGC", num=60, include_candles=False)

        self.assertIsNotNone(payload.get("session_high"))
        self.assertIsNotNone(payload.get("vwap"))
        self.assertEqual(payload["session_high"], 10.8)
        self.assertGreater(payload["vwap"], 0.0)

    def test_build_candidate_kline_payload_empty_candles_returns_none(self):
        mock_client = _make_mock_client(candles=[])
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            with patch("bridge.src.routes.market.get_agent_pipeline", return_value=pipeline), \
                 patch("bridge.src.routes.market.get_moomoo_client", return_value=mock_client):
                payload = build_candidate_kline_payload("US.EMPTY", num=60, include_candles=False)

        self.assertIn("session_high", payload)
        self.assertIn("vwap", payload)
        self.assertIsNone(payload["session_high"])
        self.assertIsNone(payload["vwap"])


class TestL1ReconcileActiveCycle(unittest.TestCase):
    def _seed_pending_tariq_cycle(self, pipeline: AgentPipeline, cycle_id: str, created_at: datetime):
        with pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO simulation_cycles (cycle_id, status, created_at, total_candidates)
                VALUES (?, 'DISPATCHED_TO_PAPERCLIP', ?, 1)
                """,
                (cycle_id, created_at.isoformat()),
            )
            conn.execute(
                """
                INSERT INTO pipeline_candidates (cycle_id, symbol, flow_type, status, candidate_json, created_at)
                VALUES (?, 'US.S', 'BUY', 'L1_NAWWAR_RECEIVED', '{"symbol":"US.S","flow_type":"BUY"}', ?)
                """,
                (cycle_id, created_at.isoformat()),
            )
            conn.commit()

    def test_reconcile_active_cycle_retriggers_idle_tariq_and_respects_cooldown(self):
        dispatcher = MagicMock()
        dispatcher.get_agent_status.return_value = {"status": "idle"}
        dispatcher.dispatch_l1_agents.return_value = {"status": "DISPATCHED"}
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, dispatcher=dispatcher)
            t0 = datetime(2026, 12, 30, 17, 29, 37, tzinfo=timezone.utc)
            self._seed_pending_tariq_cycle(pipeline, "CYC-TEST-RECON", t0)

            # First call reconciles immediately (no watchlist change needed)
            res1 = pipeline.reconcile_active_cycle(now_utc=t0 + timedelta(seconds=20), cooldown_seconds=15.0)
            self.assertEqual(res1["status"], "CYCLE_PENDING_SKIPPED")
            self.assertEqual(res1.get("reconciled_l1_agents"), ["tariq"])
            self.assertEqual(dispatcher.dispatch_l1_agents.call_count, 1)

            # Within 15s cooldown (14.9s later) -> skipped without polling Paperclip again
            res2 = pipeline.reconcile_active_cycle(now_utc=t0 + timedelta(seconds=34.9), cooldown_seconds=15.0)
            self.assertEqual(res2["status"], "COOLDOWN_SKIPPED")
            self.assertTrue(res2.get("active_cycle_pending"))
            self.assertEqual(dispatcher.dispatch_l1_agents.call_count, 1)

            # Invalid cooldown (NaN / bool) safely defaults to 15.0s instead of disabling cooldown
            res_nan = pipeline.reconcile_active_cycle(now_utc=t0 + timedelta(seconds=34.9), cooldown_seconds=float("nan"))
            self.assertEqual(res_nan["status"], "COOLDOWN_SKIPPED")
            res_bool = pipeline.reconcile_active_cycle(now_utc=t0 + timedelta(seconds=34.9), cooldown_seconds=False)
            self.assertEqual(res_bool["status"], "COOLDOWN_SKIPPED")

            # At exact 15s boundary -> runs again
            res3 = pipeline.reconcile_active_cycle(now_utc=t0 + timedelta(seconds=35.0), cooldown_seconds=15.0)
            self.assertEqual(res3["status"], "CYCLE_PENDING_SKIPPED")
            self.assertEqual(dispatcher.dispatch_l1_agents.call_count, 2)

            # Clock skew (negative elapsed) -> does not freeze reconciler
            res4 = pipeline.reconcile_active_cycle(now_utc=t0 + timedelta(seconds=10.0), cooldown_seconds=15.0)
            self.assertEqual(res4["status"], "CYCLE_PENDING_SKIPPED")
            self.assertEqual(dispatcher.dispatch_l1_agents.call_count, 3)

    def test_reconcile_active_cycle_returns_in_progress_when_locked(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir)
            pipeline._is_running = True
            res = pipeline.reconcile_active_cycle(now_utc=datetime.now(timezone.utc), cooldown_seconds=15.0)
            self.assertEqual(res["status"], "IN_PROGRESS_SKIPPED")


class TestDayBuyGuardrailFallbacks(unittest.TestCase):
    def _call_buy(self, pipeline: AgentPipeline, tariq: dict, candidate: dict, entry: float = 10.0, sl: float = 9.75, qty: int = 20):
        ts_iso = datetime.now(timezone.utc).isoformat()
        symbol = candidate.get("symbol", "US.RGC")
        cand = {
            "symbol": symbol,
            "trading_mode": "DAY",
            "account_equity": 1000.0,
            "price": entry,
            "market_price": entry,
            "adv_20": 5_000_000,
            "created_at": ts_iso,
            **candidate,
        }
        order_req = {
            "client_order_id": f"ORD-{symbol}-{uuid.uuid4().hex[:8]}",
            "symbol": symbol,
            "order_side": "BUY",
            "quantity": qty,
            "entry_price": entry,
            "stop_loss_price": sl,
            "time_in_force": "DAY",
            "trading_mode": "DAY",
        }
        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=pipeline.moomoo_client), \
             patch.object(BridgeConfig, "DAY_MAX_POSITIONS_PER_CLUSTER", 0), \
             patch.object(BridgeConfig, "DAY_SECTOR_SL_COOLDOWN_SECONDS", 0), \
             patch.object(BridgeConfig, "RULE1_INCLUDE_FEES", False):
            return pipeline._submit_approved_buy_order(
                cycle_id="CYC-GUARD-TEST",
                symbol=symbol,
                order_req_data=order_req,
                take_profit_price=round(entry + 0.75, 2),
                candidate=cand,
                mode="DAY",
                tariq_analysis=tariq,
                nawwar_analysis={"passed": True, "s_sent_norm": 70.0, "earnings_today": False},
                candidate_created_at=ts_iso,
            )

    def test_reads_indicators_atr_14_and_rejects_low_volatility(self):
        mock_client = _make_mock_client(candles=[])
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            # atr_14 = 0.05 on entry 10.0 => 0.5% (< DAY min ATR%)
            tariq = {
                "passed": True,
                "s_tech": 80.0,
                "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3, "atr_14": 0.05},
                "resistance_level": 11.5,
            }
            res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=10.0, sl=9.75, qty=30)
            self.assertIn("LOW_VOLATILITY_ATR", str(res.get("message", "")))

    def test_falls_back_to_moomoo_kline_for_intraday_fade_when_tariq_omits_fields(self):
        # High spike at 11.50, latest close ~10.00 -> pullback ~14.8% > max pullback and below VWAP
        candles = _sample_intraday_candles(n=20, base_price=10.0, high_spike=11.5)
        mock_client = _make_mock_client(candles=candles)
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            tariq = {
                "passed": True,
                "s_tech": 80.0,
                "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3},
                "resistance_level": 12.0,
            }
            with patch("bridge.src.agent_pipeline.is_kline_fresh", return_value=(True, None)):
                res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=9.80, sl=9.55, qty=30)
            self.assertTrue(mock_client.get_history_kline.called)
            self.assertIn("INTRADAY_FADE", str(res.get("message", "")))

    def test_fallback_skips_stale_klines_and_rejects_bad_bars(self):
        candles = _sample_intraday_candles(n=20, base_price=10.0, high_spike=11.5)
        mock_client = _make_mock_client(candles=candles)
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            tariq = {
                "passed": True,
                "s_tech": 80.0,
                "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3},
                "resistance_level": 12.0,
            }
            # Stale fallback klines must NOT trigger INTRADAY_FADE
            with patch("bridge.src.agent_pipeline.is_kline_fresh", return_value=(False, "STALE_KLINE")):
                res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=9.80, sl=9.55, qty=30)
            self.assertNotIn("INTRADAY_FADE", str(res.get("message", "")))

        # Corrupt bars (bool, NaN, inf, <=0) must be skipped cleanly in fallback ATR-14
        bad_candles = _sample_intraday_candles(n=20, base_price=10.0, high_spike=10.2)
        bad_candles[5]["high"] = True
        bad_candles[6]["high"] = float("nan")
        bad_candles[7]["low"] = float("inf")
        bad_candles[8]["close"] = -1.0
        mock_client_bad = _make_mock_client(candles=bad_candles)
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client_bad)
            tariq = {
                "passed": True,
                "s_tech": 80.0,
                "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3},
                "resistance_level": 12.0,
            }
            with patch("bridge.src.agent_pipeline.is_kline_fresh", return_value=(True, None)):
                res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=10.0, sl=9.75, qty=30)
            self.assertEqual(res.get("status"), "FILLED", msg=f"unexpected rejection: {res}")
            self.assertNotIn("nan", str(res.get("message", "")).lower())
            self.assertNotIn("inf", str(res.get("message", "")).lower())

    def test_fallback_respects_pause_buying_status_quota_guard(self):
        candles = _sample_intraday_candles(n=20, base_price=10.0, high_spike=11.5)
        mock_client = _make_mock_client(candles=candles)
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            pipeline.get_pause_buying_status = lambda: True
            tariq = {
                "passed": True,
                "s_tech": 80.0,
                "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3},
                "resistance_level": 12.0,
            }
            res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=9.80, sl=9.55, qty=30)
            self.assertFalse(mock_client.get_history_kline.called)
            self.assertNotIn("INTRADAY_FADE", str(res.get("message", "")))

    def test_compute_intraday_indicators_skips_corrupt_close_and_pdh_pdl(self):
        from bridge.src.agent_pipeline import compute_intraday_indicators
        candles = [
            {"time": "2026-12-29 15:55:00", "high": True, "low": float("nan"), "close": float("inf"), "volume": 1000},
            {"time": "2026-12-29 16:00:00", "high": 12.0, "low": 11.0, "close": 11.5, "volume": 1000},
            {"time": "2026-12-30 09:30:00", "high": 10.5, "low": 10.0, "close": 10.2, "volume": 2000},
            {"time": "2026-12-30 09:45:00", "high": 10.8, "low": 10.1, "close": "bad", "volume": 2000},
        ]
        ind = compute_intraday_indicators(candles)
        self.assertEqual(ind["pdh"], 12.0)
        self.assertEqual(ind["pdl"], 11.0)
        self.assertEqual(ind["session_high"], 10.8)
        self.assertIsNotNone(ind["vwap"])

    def test_invalid_partial_fade_field_rejected_before_fallback(self):
        candles = _sample_intraday_candles(n=20, base_price=10.0, high_spike=10.3)
        mock_client = _make_mock_client(candles=candles)
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            for tariq_override in (
                {"session_high": True},
                {"session_high": -10.0},
                {"vwap": "corrupt"},
                {"vwap": float("nan")},
            ):
                tariq = {
                    "passed": True,
                    "s_tech": 80.0,
                    "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3},
                    "resistance_level": 12.0,
                    **tariq_override,
                }
                res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=10.0, sl=9.75, qty=30)
                self.assertIn("INTRADAY_FADE", str(res.get("message", "")), msg=f"override={tariq_override!r}")
                self.assertFalse(mock_client.get_history_kline.called, msg="fallback must not run on invalid field")

    def test_compute_intraday_indicators_rejects_fake_dates_and_converts_utc_iso_to_ny(self):
        from bridge.src.agent_pipeline import compute_intraday_indicators
        candles = [
            {"time": "2026-12-30T14:30:00Z", "high": 10.5, "low": 10.0, "close": 10.2, "volume": 1000},
            # 2026-12-31T00:15:00Z is 2026-12-30 19:15 EST -> same NY session date (2026-12-30)
            {"time": "2026-12-31T00:15:00Z", "high": 10.9, "low": 10.1, "close": 10.6, "volume": 1000},
            # Invalid fake date must NOT hijack latest_date
            {"time": "9999-99-99 10:00:00", "high": 999.0, "low": 998.0, "close": 999.0, "volume": 1000},
        ]
        ind = compute_intraday_indicators(candles)
        self.assertEqual(ind["session_high"], 10.9)
        self.assertIsNone(ind["pdh"])

    def test_invalid_bool_and_non_finite_in_indicators_rejected(self):
        mock_client = _make_mock_client(candles=[])
        with tempfile.TemporaryDirectory() as tmpdir:
            pipeline = _make_pipeline(tmpdir, mock_client=mock_client)
            for bad_atr in (True, float("nan"), float("inf"), -1.0, 0.0):
                tariq = {
                    "passed": True,
                    "s_tech": 80.0,
                    "indicators": {"rsi_14": 58.0, "volume_ratio_20": 1.3, "atr_14": bad_atr},
                    "resistance_level": 11.5,
                }
                res = self._call_buy(pipeline, tariq, {"symbol": "US.RGC"}, entry=10.0, sl=9.75, qty=30)
                self.assertIn("LOW_VOLATILITY_ATR", str(res.get("message", "")), msg=f"bad_atr={bad_atr!r}")


if __name__ == "__main__":
    unittest.main()
