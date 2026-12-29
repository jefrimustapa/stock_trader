"""BVA, branch, dynamic-override, cache, and 2026-12-29 replay tests for INTRADAY_FADE, SECTOR_CLUSTER_CAP, and SECTOR_SL_COOLDOWN."""

import json
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from bridge.src.agent_pipeline import AgentPipeline, compute_intraday_indicators
from bridge.src.config import BridgeConfig

NY_TZ = ZoneInfo("America/New_York")


def _make_mock_client(positions=None, open_orders=None):
    client = MagicMock()
    client.is_connected.return_value = True
    client.get_connection_status.return_value = "CONNECTED"
    client._positions_stale = False
    client.query_positions.return_value = positions if positions is not None else []
    client.query_orders.return_value = open_orders if open_orders is not None else []
    client.get_account_info.return_value = {
        "total_assets": 100000.0,
        "cash": 100000.0,
        "buying_power": 100000.0,
    }
    client.submit_order.return_value = {"order_id": "ORD-OK", "status": "FILLED"}
    return client


def _make_pipeline(tmpdir: str, mock_client=None) -> AgentPipeline:
    db_path = Path(tmpdir) / "agent_activity.sqlite"
    client = mock_client or _make_mock_client()
    p = AgentPipeline(db_path=db_path, moomoo_client=client)
    p.get_max_buying_power_limit = lambda: 1000.0
    p.get_pause_buying_status = lambda: False
    p.hard_rules_engine.validate_all = MagicMock(return_value=None)
    return p


def _seed_sector_cache(pipeline: AgentPipeline, symbol: str, industry: str, theme: str, company_name: str, age_s: int = 0):
    ts = (datetime.now(timezone.utc) - timedelta(seconds=age_s)).isoformat()
    with pipeline._get_connection() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO symbol_sector_cache (symbol, industry, theme, company_name, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (symbol, industry, theme, company_name, ts),
        )
        conn.commit()


class TestDaySectorAndFadeGuards(unittest.TestCase):
    def _call_buy(
        self,
        pipeline: AgentPipeline,
        *,
        symbol: str = "US.TEST",
        company_name: str = "",
        entry_price: float = 10.0,
        sl: float = 9.70,
        tp: float = 10.60,
        qty: int = 30,
        rsi_14: float = 60.0,
        vr20: float = 1.20,
        resistance_level: float = 11.00,
        atr_14: float = 0.20,
        session_high=10.20,
        vwap=9.90,
        mode: str = "DAY",
    ):
        ts_ny = datetime.now(timezone.utc)
        tariq = {
            "passed": True,
            "s_tech": 80.0,
            "indicators": {"rsi_14": rsi_14, "volume_ratio_20": vr20},
            "resistance_level": resistance_level,
            "atr_14": atr_14,
        }
        if session_high is not None:
            tariq["session_high"] = session_high
        if vwap is not None:
            tariq["vwap"] = vwap
        candidate = {
            "symbol": symbol,
            "name": company_name,
            "trading_mode": mode,
            "account_equity": 1000.0,
            "price": entry_price,
            "market_price": entry_price,
            "adv_20": 5_000_000,
            "created_at": ts_ny.isoformat(),
        }
        order_req = {
            "client_order_id": f"ORD-{symbol}-{uuid.uuid4().hex[:8]}",
            "symbol": symbol,
            "order_side": "BUY",
            "quantity": qty,
            "entry_price": entry_price,
            "stop_loss_price": sl,
            "time_in_force": "DAY",
            "trading_mode": mode,
        }
        with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=pipeline.moomoo_client):
            return pipeline._submit_approved_buy_order(
                cycle_id="CYC-G",
                symbol=symbol,
                order_req_data=order_req,
                take_profit_price=tp,
                candidate=candidate,
                mode=mode,
                tariq_analysis=tariq,
                nawwar_analysis={"passed": True, "s_sent_norm": 70.0, "earnings_today": False},
                candidate_created_at=ts_ny.isoformat(),
            )

    def test_ac1_compute_intraday_indicators_includes_session_high(self):
        candles = [
            {"time": "2026-12-28 15:55:00", "high": 99.0, "low": 98.0, "close": 98.5, "volume": 1000},
            {"time": "2026-12-29 09:30:00", "high": 10.5, "low": 10.0, "close": 10.4, "volume": 2000},
            {"time": "2026-12-29 10:00:00", "high": 11.41, "low": 10.6, "close": 11.0, "volume": 3000},
        ]
        ind = compute_intraday_indicators(candles)
        self.assertAlmostEqual(ind["session_high"], 11.41, places=4)
        self.assertIsNone(compute_intraday_indicators([])["session_high"])

    def test_ac1_intraday_fade_bva_and_vwap_reclaim(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = _make_pipeline(tmp)
            with patch.object(BridgeConfig, "DAY_MAX_POSITIONS_PER_CLUSTER", 0), \
                 patch.object(BridgeConfig, "DAY_SECTOR_SL_COOLDOWN_SECONDS", 0):
                # 3.50% pullback below VWAP -> PASS
                self.assertEqual(self._call_buy(pipeline, entry_price=9.65, session_high=10.0, vwap=9.80)["status"], "FILLED")
                # 3.51% pullback below VWAP -> REJECT
                r_rej = self._call_buy(pipeline, entry_price=9.649, session_high=10.0, vwap=9.80)
                self.assertEqual(r_rej["status"], "REJECTED")
                self.assertIn("INTRADAY_FADE", r_rej["message"])
                # 5.0% pullback ABOVE VWAP (reclaimed) -> PASS
                self.assertEqual(self._call_buy(pipeline, entry_price=9.50, session_high=10.0, vwap=9.45)["status"], "FILLED")
                # Missing session_high or vwap -> warn & skip (PASS)
                self.assertEqual(self._call_buy(pipeline, session_high=None, vwap=9.80)["status"], "FILLED")
                self.assertEqual(self._call_buy(pipeline, session_high=10.0, vwap=None)["status"], "FILLED")
                # bool / NaN / inf -> REJECT
                self.assertIn("INTRADAY_FADE", self._call_buy(pipeline, session_high=True, vwap=9.80)["message"])
                self.assertIn("INTRADAY_FADE", self._call_buy(pipeline, session_high=float("nan"), vwap=9.80)["message"])
                self.assertIn("INTRADAY_FADE", self._call_buy(pipeline, session_high=10.0, vwap=float("inf"))["message"])
                # SWING mode unaffected by INTRADAY_FADE
                with patch.object(BridgeConfig, "get_trading_mode", return_value="SWING"):
                    self.assertEqual(self._call_buy(pipeline, mode="SWING", entry_price=9.00, session_high=10.0, vwap=9.80)["status"], "FILLED")

    def test_ac2_pairwise_cluster_overlap_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = _make_pipeline(tmp)
            _seed_sector_cache(pipeline, "RGTI", "Semiconductors", "quantum", "Rigetti Computing, Inc.")
            _seed_sector_cache(pipeline, "QBTS", "Technology", "quantum", "D-Wave Quantum Inc.")
            _seed_sector_cache(pipeline, "IONQ", "Semiconductors", "quantum", "IonQ, Inc.")
            _seed_sector_cache(pipeline, "USAR", "Metals & Mining", "rare_earth", "USA Rare Earth, Inc.")

            with patch("urllib.request.urlopen") as mock_http:
                rgti = pipeline._resolve_symbol_cluster_keys("US.RGTI")
                qbts = pipeline._resolve_symbol_cluster_keys("US.QBTS")
                ionq = pipeline._resolve_symbol_cluster_keys("US.IONQ")
                usar = pipeline._resolve_symbol_cluster_keys("US.USAR")
                mock_http.assert_not_called()

            self.assertTrue(rgti & qbts)
            self.assertTrue(rgti & ionq)
            self.assertTrue(qbts & ionq)
            self.assertFalse(usar & rgti)
            self.assertFalse(usar & qbts)
            self.assertFalse(usar & ionq)

            # Timeout on uncached symbol falls back to pure-play alias cleanly
            with patch("bridge.src.config.BridgeConfig.get_finnhub_api_key", return_value="dummy"), \
                 patch("urllib.request.urlopen", side_effect=TimeoutError("timeout")):
                fallback_keys = pipeline._resolve_symbol_cluster_keys("US.QUBT")
            self.assertIn("theme:quantum", fallback_keys)

            # Positive profile2 HTTP 200 persists to SQLite; empty {} does NOT poison cache
            fake_resp = MagicMock()
            fake_resp.read.return_value = json.dumps({"finnhubIndustry": "Energy", "name": "NGL Energy Partners"}).encode("utf-8")
            fake_resp.__enter__.return_value = fake_resp
            with patch("bridge.src.config.BridgeConfig.get_finnhub_api_key", return_value="secret_tok"), \
                 patch("urllib.request.urlopen", return_value=fake_resp):
                ngl_keys = pipeline._resolve_symbol_cluster_keys("US.NGL")
            self.assertIn("industry:energy", ngl_keys)
            with pipeline._get_connection() as conn:
                cached = conn.execute("SELECT industry FROM symbol_sector_cache WHERE symbol='NGL'").fetchone()
            self.assertEqual(cached["industry"], "Energy")

            empty_resp = MagicMock()
            empty_resp.read.return_value = b"{}"
            empty_resp.__enter__.return_value = empty_resp
            with patch("bridge.src.config.BridgeConfig.get_finnhub_api_key", return_value="secret_tok"), \
                 patch("urllib.request.urlopen", return_value=empty_resp):
                pipeline._resolve_symbol_cluster_keys("US.EMPTY")
            with pipeline._get_connection() as conn:
                empty_cached = conn.execute("SELECT * FROM symbol_sector_cache WHERE symbol='EMPTY'").fetchone()
            self.assertIsNone(empty_cached)

            # Word-boundary regex avoids false positives on QuantumScape / Cryptography
            with patch("bridge.src.config.BridgeConfig.get_finnhub_api_key", return_value=""):
                qs_keys = pipeline._resolve_symbol_cluster_keys("US.QS", company_name="QuantumScape Corp")
                cr_keys = pipeline._resolve_symbol_cluster_keys("US.CRYP", company_name="Global Cryptography Inc")
            self.assertNotIn("theme:quantum", qs_keys)
            self.assertNotIn("theme:crypto", cr_keys)

    def test_ac1_session_high_ignores_nan_and_non_positive(self):
        candles = [
            {"time": "2026-12-29 09:30:00", "high": float("nan"), "low": 10.0, "close": 10.2, "volume": 1000},
            {"time": "2026-12-29 09:35:00", "high": 0.0, "low": 0.0, "close": 10.2, "volume": 1000},
            {"time": "2026-12-29 09:40:00", "high": 10.75, "low": 10.1, "close": 10.5, "volume": 1000},
        ]
        self.assertAlmostEqual(compute_intraday_indicators(candles)["session_high"], 10.75, places=4)
        # Untimestamped candles must NOT compute multi-day session_high
        self.assertIsNone(compute_intraday_indicators([{"high": 99.0, "low": 98.0, "close": 98.5, "volume": 1000}])["session_high"])

    def test_ac3_sector_cluster_cap_default_2_and_scale_in_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[
                    {"code": "US.RGTI", "qty": 10, "can_sell_qty": 10, "cost_price": 10.0, "nominal_price": 10.5},
                    {"code": "US.QBTS", "qty": 10, "can_sell_qty": 10, "cost_price": 9.0, "nominal_price": 9.2},
                ]
            )
            pipeline = _make_pipeline(tmp, mock_client=mock_client)
            _seed_sector_cache(pipeline, "RGTI", "Semiconductors", "quantum", "Rigetti Computing, Inc.")
            _seed_sector_cache(pipeline, "QBTS", "Technology", "quantum", "D-Wave Quantum Inc.")
            _seed_sector_cache(pipeline, "IONQ", "Semiconductors", "quantum", "IonQ, Inc.")
            _seed_sector_cache(pipeline, "USAR", "Metals & Mining", "rare_earth", "USA Rare Earth, Inc.")

            # Holding RGTI + QBTS (2/2 in quantum) blocks IONQ
            r_blk = self._call_buy(pipeline, symbol="US.IONQ", entry_price=32.5, sl=31.5, tp=34.5, qty=9, resistance_level=34.45, atr_14=0.6, session_high=33.0, vwap=32.4)
            self.assertEqual(r_blk["status"], "REJECTED")
            self.assertIn("SECTOR_CLUSTER_CAP", r_blk["message"])

            # Same-symbol scale-in on RGTI is NOT blocked by SECTOR_CLUSTER_CAP
            r_scale = self._call_buy(pipeline, symbol="US.RGTI", entry_price=10.5, sl=10.2, tp=11.1, qty=10, resistance_level=11.4, atr_14=0.2, session_high=10.7, vwap=10.4)
            self.assertNotIn("SECTOR_CLUSTER_CAP", r_scale.get("message", ""))

            # Unrelated sector USAR is allowed
            r_ok = self._call_buy(pipeline, symbol="US.USAR", entry_price=7.2, sl=7.0, tp=7.6, qty=20, resistance_level=7.6, atr_14=0.2, session_high=7.3, vwap=7.15)
            self.assertNotIn("SECTOR_CLUSTER_CAP", r_ok.get("message", ""))

            # Dynamic override max=1: bare ticker 'RGTI' still self-excludes 'US.RGTI' position
            with patch.object(BridgeConfig, "DAY_MAX_POSITIONS_PER_CLUSTER", 1):
                r_one = self._call_buy(pipeline, symbol="US.IONQ", entry_price=32.5, sl=31.5, tp=34.5, qty=9, resistance_level=34.45, atr_14=0.6, session_high=33.0, vwap=32.4)
                self.assertIn("SECTOR_CLUSTER_CAP", r_one["message"])
                self.assertIn("max 1", r_one["message"])

            # Whitespace-padded mode=' DAY ' is rejected by OrderRequest validation (cannot bypass guards)
            r_spoof = self._call_buy(pipeline, symbol="US.USAR", mode=" DAY ", entry_price=9.50, session_high=10.0, vwap=9.80, resistance_level=10.5, atr_14=0.2)
            self.assertEqual(r_spoof["status"], "REJECTED")

            with patch.object(BridgeConfig, "DAY_MAX_POSITIONS_PER_CLUSTER", 0):
                r_off = self._call_buy(pipeline, symbol="US.IONQ", entry_price=32.5, sl=31.5, tp=34.5, qty=9, resistance_level=34.45, atr_14=0.6, session_high=33.0, vwap=32.4)
                self.assertNotIn("SECTOR_CLUSTER_CAP", r_off.get("message", ""))

    def test_dynamic_overrides_and_e2e_replay_2026_12_29(self):
        now_utc = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            pipeline = _make_pipeline(tmp)
            _seed_sector_cache(pipeline, "RGTI", "Semiconductors", "quantum", "Rigetti Computing, Inc.")
            _seed_sector_cache(pipeline, "QBTS", "Technology", "quantum", "D-Wave Quantum Inc.")
            _seed_sector_cache(pipeline, "IONQ", "Semiconductors", "quantum", "IonQ, Inc.")
            _seed_sector_cache(pipeline, "NGL", "Energy", "", "NGL Energy Partners")

            # Non-default DAY_MAX_PULLBACK_FROM_HIGH_PCT=2.0 rejects 2.5% pullback below VWAP
            with patch.object(BridgeConfig, "DAY_MAX_PULLBACK_FROM_HIGH_PCT", 2.0):
                r_pb = self._call_buy(pipeline, symbol="US.NGL", entry_price=9.75, session_high=10.0, vwap=9.85, resistance_level=10.5, atr_14=0.2)
                self.assertIn("INTRADAY_FADE", r_pb["message"])

            # 2026-12-29 replay: RGTI stopped out 10m ago -> QBTS & IONQ blocked, NGL (Energy) FILLED
            with pipeline._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side,
                        quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                        status, opend_status, trading_mode, source, created_at
                    ) VALUES ('SL-RGTI', '8801', 'EXIT-29', 'US.RGTI', 'SELL', 30, 30, 10.58, 0.0, 0.0,
                              'FILLED', 'CONNECTED', 'DAY', 'EXIT_SENTINEL_STOP_LOSS', ?)
                    """,
                    ((now_utc - timedelta(seconds=600)).isoformat(),),
                )
                conn.commit()

            # Real 2026-12-29 QBTS (-4.59% below session_high & < VWAP) is blocked immediately by INTRADAY_FADE
            self.assertIn("INTRADAY_FADE", self._call_buy(pipeline, symbol="US.QBTS", entry_price=9.14, sl=8.93, tp=9.68, qty=30, resistance_level=9.58, atr_14=0.18, session_high=9.58, vwap=9.25)["message"])
            # Even if QBTS/IONQ reclaim VWAP, SECTOR_SL_COOLDOWN blocks them for 45m after RGTI SL
            self.assertIn("SECTOR_SL_COOLDOWN", self._call_buy(pipeline, symbol="US.IONQ", entry_price=32.49, sl=31.46, tp=34.55, qty=9, resistance_level=34.45, atr_14=0.60, session_high=33.00, vwap=32.40)["message"])
            r_ngl = self._call_buy(pipeline, symbol="US.NGL", entry_price=16.50, sl=16.10, tp=17.40, qty=20, resistance_level=17.20, atr_14=0.30, session_high=16.65, vwap=16.40)
            self.assertEqual(r_ngl["status"], "FILLED")

    def test_ac4_sector_sl_cooldown_and_unrelated_sector_open(self):
        now_utc = datetime.now(timezone.utc)
        cases = [
            ("sl_2699s_blocks_quantum", 2699, 2700, "US.QBTS", True),
            ("sl_2700s_allows_quantum", 2700, 2700, "US.QBTS", False),
            ("cooldown_0_disables", 10, 0, "US.QBTS", False),
            ("future_skew_warns_and_allows", -30, 2700, "US.QBTS", False),
            ("unrelated_sector_always_open", 60, 2700, "US.USAR", False),
        ]
        for label, age_s, cooldown_s, target_sym, expect_block in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                pipeline = _make_pipeline(tmp)
                _seed_sector_cache(pipeline, "RGTI", "Semiconductors", "quantum", "Rigetti Computing, Inc.")
                _seed_sector_cache(pipeline, "QBTS", "Technology", "quantum", "D-Wave Quantum Inc.")
                _seed_sector_cache(pipeline, "USAR", "Metals & Mining", "rare_earth", "USA Rare Earth, Inc.")
                with pipeline._get_connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO paper_orders (
                            client_order_id, order_id, cycle_id, symbol, order_side,
                            quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                            status, opend_status, trading_mode, source, created_at
                        ) VALUES (?, ?, ?, 'US.RGTI', 'SELL', 30, 30, 10.58, 0.0, 0.0,
                                  'FILLED', 'CONNECTED', 'DAY', 'EXIT_SENTINEL_STOP_LOSS', ?)
                        """,
                        (f"SL-{uuid.uuid4().hex[:6]}", "9991", "EXIT-1", (now_utc - timedelta(seconds=age_s)).isoformat()),
                    )
                    conn.commit()
                with patch.object(BridgeConfig, "DAY_SECTOR_SL_COOLDOWN_SECONDS", cooldown_s):
                    res = self._call_buy(pipeline, symbol=target_sym, entry_price=10.0, sl=9.70, tp=10.60, qty=30, resistance_level=11.0, atr_14=0.2, session_high=10.2, vwap=9.9)
                if expect_block:
                    self.assertEqual(res["status"], "REJECTED")
                    self.assertIn("SECTOR_SL_COOLDOWN", res["message"])
                else:
                    self.assertNotIn("SECTOR_SL_COOLDOWN", res.get("message", ""))


if __name__ == "__main__":
    unittest.main()
