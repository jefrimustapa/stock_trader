"""Regression, BVA, and E2E tests for 2026-12-29 retrospective P0-P2 fixes."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

BRIDGE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BRIDGE_DIR not in sys.path:
    sys.path.insert(0, BRIDGE_DIR)

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.hard_rules import HardRulesEngine


def _make_mock_client(positions=None, pending_orders=None):
    client = MagicMock()
    client.trd_env = "SIMULATE"
    client.is_connected.return_value = True
    client.get_connection_status.return_value = "CONNECTED"
    client._positions_stale = False
    client.query_positions.return_value = list(positions or [])
    client.query_orders.return_value = list(pending_orders or [])
    client.get_pending_orders.return_value = list(pending_orders or [])
    client.get_account_info.return_value = {
        "total_assets": 1000.0,
        "cash": 1000.0,
        "buying_power": 1000.0,
        "new_stock_buying_limit": 1000.0,
        "max_power": 1000.0,
    }
    client.query_account_info.return_value = client.get_account_info.return_value
    client.submit_order.return_value = {"order_id": "900001", "status": "FILLED"}
    return client


def _make_pipeline(tmpdir: str, mock_client=None, mode: str = "DAY") -> AgentPipeline:
    db_path = Path(tmpdir) / "agent_activity.sqlite"
    pipeline = AgentPipeline(
        db_path=db_path,
        moomoo_client=mock_client or _make_mock_client(),
    )
    pipeline.trading_mode = mode
    pipeline.get_trading_enabled_status = lambda: True
    pipeline.get_pause_buying_status = lambda: False
    pipeline.get_max_buying_power_limit = lambda: 1000.0
    pipeline.hard_rules_engine.validate_all = MagicMock(return_value=None)
    pipeline._resolve_symbol_cluster_keys = lambda sym, company_name="", allow_network=True: (
        {"theme:quantum"} if str(sym).upper().endswith(("RGTI", "QBTS", "IONQ")) else set()
    )
    return pipeline


def _insert_order(
    pipeline: AgentPipeline,
    *,
    order_id: str,
    symbol: str,
    side: str,
    qty: int,
    price: float,
    status: str = "FILLED",
    source: str = "AGENT_PIPELINE",
    est_fee: float = 1.20,
    actual_fee=None,
    created_at: str = None,
):
    ts = created_at or datetime.now(timezone.utc).isoformat()
    with pipeline._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO paper_orders (
                client_order_id, order_id, cycle_id, symbol, order_side,
                quantity, dealt_qty, entry_price, dealt_avg_price, stop_loss_price,
                take_profit_price, status, opend_status, time_in_force,
                trading_mode, source, estimated_fee, actual_fee, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"CID-{order_id}",
                order_id,
                "CYC-TEST",
                symbol,
                side,
                qty,
                qty if status == "FILLED" else 0,
                price,
                price if status == "FILLED" else 0.0,
                round(price * 0.97, 2) if side == "BUY" else 0.0,
                round(price * 1.06, 2) if side == "BUY" else 0.0,
                status,
                "CONNECTED",
                "DAY",
                "DAY",
                source,
                est_fee,
                actual_fee,
                ts,
            ),
        )
        conn.commit()


def _buy(
    pipeline: AgentPipeline,
    *,
    symbol: str = "US.AAPL",
    entry_price: float = 10.0,
    sl: float = 9.70,
    tp: float = 10.60,
    qty: int = 20,
    atr_14=0.15,
    mode: str = "DAY",
    signal_ts: str = None,
):
    now_iso = signal_ts or datetime.now(timezone.utc).isoformat()
    with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=pipeline.moomoo_client):
        return pipeline._submit_approved_buy_order(
            cycle_id="CYC-TEST",
            symbol=symbol,
            candidate={
                "symbol": symbol,
                "price": entry_price,
                "nominal_price": entry_price,
                "account_equity": 1000.0,
                "adv_20": 5_000_000,
                "signal_timestamp": now_iso,
                "resistance_level": round(entry_price * 1.05, 2),
                "atr_14": atr_14,
                "session_high": round(entry_price * 1.01, 2),
                "vwap": round(entry_price * 0.99, 2),
                "created_at": now_iso,
            },
            tariq_analysis={
                "indicators": {
                    "rsi_14": 60.0,
                    "volume_ratio_20": 1.5,
                    "atr_14": atr_14,
                },
                "resistance_level": round(entry_price * 1.05, 2),
                "session_high": round(entry_price * 1.01, 2),
                "vwap": round(entry_price * 0.99, 2),
            },
            nawwar_analysis={"passed": True, "s_sent_norm": 70.0, "earnings_today": False},
            order_req_data={
                "client_order_id": f"CID-{symbol}-{qty}-{id(now_iso)}-{datetime.now(timezone.utc).timestamp()}",
                "symbol": symbol,
                "quantity": qty,
                "entry_price": entry_price,
                "stop_loss_price": sl,
                "order_side": "BUY",
                "time_in_force": "DAY" if mode == "DAY" else "GTC",
                "trading_mode": mode,
            },
            take_profit_price=tp,
            mode=mode,
            candidate_created_at=now_iso,
        )


class TestRetro20261229Fixes(unittest.TestCase):
    def test_config_defaults_and_invalid_fallbacks(self):
        self.assertEqual(BridgeConfig.get_day_max_positions_per_cluster(), 1)
        self.assertEqual(BridgeConfig.get_day_max_daily_net_loss_pct(), 2.5)
        self.assertEqual(BridgeConfig.get_day_max_consecutive_sl(), 2)
        self.assertEqual(BridgeConfig.get_symbol_exit_cooldown_seconds(), 3600)
        self.assertTrue(BridgeConfig.get_day_reject_wide_atr_sl())
        self.assertTrue(BridgeConfig.get_rule1_include_fees())

        with patch.object(BridgeConfig, "DAY_MAX_DAILY_NET_LOSS_PCT", float("nan")):
            self.assertEqual(BridgeConfig.get_day_max_daily_net_loss_pct(), 2.5)
        with patch.object(BridgeConfig, "DAY_MAX_DAILY_NET_LOSS_PCT", True):
            self.assertEqual(BridgeConfig.get_day_max_daily_net_loss_pct(), 2.5)
        with patch.object(BridgeConfig, "DAY_MAX_CONSECUTIVE_SL", 2.5):
            self.assertEqual(BridgeConfig.get_day_max_consecutive_sl(), 2)
        with patch.object(BridgeConfig, "SYMBOL_EXIT_COOLDOWN_SECONDS", -10):
            self.assertEqual(BridgeConfig.get_symbol_exit_cooldown_seconds(), 3600)
        with patch.object(BridgeConfig, "DAY_REJECT_WIDE_ATR_SL", "invalid"):
            self.assertTrue(BridgeConfig.get_day_reject_wide_atr_sl())
        with patch.object(BridgeConfig, "RULE1_INCLUDE_FEES", "invalid"):
            self.assertTrue(BridgeConfig.get_rule1_include_fees())

    def test_ac2_daily_net_loss_cap_includes_fees_and_bva(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # Gross loss = -$20.00 (2.0% < 2.5%), Fees = $5.00 -> Net loss = -$25.00 (2.5% == cap -> BLOCK)
            _insert_order(p, order_id="B1", symbol="US.AAPL", side="BUY", qty=10, price=30.0, est_fee=2.50, created_at=(now - timedelta(minutes=90)).isoformat())
            _insert_order(p, order_id="S1", symbol="US.AAPL", side="SELL", qty=10, price=28.0, est_fee=2.50, source="AGENT_EARLY_EXIT", created_at=(now - timedelta(minutes=80)).isoformat())

            stats = p._compute_today_day_risk_stats(now_utc=now)
            self.assertTrue(stats["ok"])
            self.assertEqual(stats["today_net_pnl"], -25.0)
            self.assertEqual(stats["consecutive_sl"], 0)

            r_blk = _buy(p, symbol="US.MSFT")
            self.assertEqual(r_blk["status"], "REJECTED")
            self.assertIn("DAILY_NET_LOSS_CAP", r_blk["message"])

            # Dynamic override to 2.51% allows -$25.00 (2.50% < 2.51%)
            with patch.object(BridgeConfig, "DAY_MAX_DAILY_NET_LOSS_PCT", 2.51):
                r_ok = _buy(p, symbol="US.MSFT")
                self.assertNotIn("DAILY_NET_LOSS_CAP", r_ok.get("message", ""))

            # Override to 0 disables gate
            with patch.object(BridgeConfig, "DAY_MAX_DAILY_NET_LOSS_PCT", 0.0):
                r_off = _buy(p, symbol="US.MSFT")
                self.assertNotIn("DAILY_NET_LOSS_CAP", r_off.get("message", ""))

    def test_ac2_consecutive_sl_circuit_breaker_and_profitable_reset(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # 1 SL: allowed
            _insert_order(p, order_id="B1", symbol="US.AAA", side="BUY", qty=10, price=10.0, est_fee=1.0, created_at=(now - timedelta(minutes=120)).isoformat())
            _insert_order(p, order_id="S1", symbol="US.AAA", side="SELL", qty=10, price=9.8, est_fee=1.0, source="EXIT_SENTINEL_STOP_LOSS", created_at=(now - timedelta(minutes=110)).isoformat())
            r_one = _buy(p, symbol="US.MSFT")
            self.assertNotIn("CONSECUTIVE_SL_CIRCUIT_BREAKER", r_one.get("message", ""))

            # 2nd consecutive SL: blocked
            _insert_order(p, order_id="B2", symbol="US.BBB", side="BUY", qty=10, price=10.0, est_fee=1.0, created_at=(now - timedelta(minutes=100)).isoformat())
            _insert_order(p, order_id="S2", symbol="US.BBB", side="SELL", qty=10, price=9.8, est_fee=1.0, source="EXIT_SENTINEL_STOP_LOSS", created_at=(now - timedelta(minutes=90)).isoformat())
            r_two = _buy(p, symbol="US.MSFT")
            self.assertEqual(r_two["status"], "REJECTED")
            self.assertIn("CONSECUTIVE_SL_CIRCUIT_BREAKER", r_two["message"])

            # Dynamic override to 3 allows 2 SLs
            with patch.object(BridgeConfig, "DAY_MAX_CONSECUTIVE_SL", 3):
                r_dyn = _buy(p, symbol="US.MSFT")
                self.assertNotIn("CONSECUTIVE_SL_CIRCUIT_BREAKER", r_dyn.get("message", ""))

            # Full profitable exit resets streak to 0 (partial EXIT_SENTINEL_TP1 does not)
            _insert_order(p, order_id="B3", symbol="US.CCC", side="BUY", qty=10, price=10.0, est_fee=1.0, created_at=(now - timedelta(minutes=80)).isoformat())
            _insert_order(p, order_id="S3P", symbol="US.CCC", side="SELL", qty=4, price=10.8, est_fee=1.0, source="EXIT_SENTINEL_TP1", created_at=(now - timedelta(minutes=75)).isoformat())
            self.assertEqual(p._compute_today_day_risk_stats(now_utc=now)["consecutive_sl"], 2)
            _insert_order(p, order_id="S3", symbol="US.CCC", side="SELL", qty=6, price=10.8, est_fee=1.0, source="EXIT_SENTINEL_CHANDELIER_TRAILING", created_at=(now - timedelta(minutes=70)).isoformat())
            stats = p._compute_today_day_risk_stats(now_utc=now)
            self.assertEqual(stats["consecutive_sl"], 0)
            r_reset = _buy(p, symbol="US.MSFT")
            self.assertNotIn("CONSECUTIVE_SL_CIRCUIT_BREAKER", r_reset.get("message", ""))

    def test_ac2_partial_exit_fifo_and_db_error_fail_closed(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # 10 sh @ $10 (fee $2 = $0.20/sh), partial TP1 4 sh @ $11 (fee $1), SL 6 sh @ $9.50 (fee $1.20)
            _insert_order(p, order_id="BP", symbol="US.PART", side="BUY", qty=10, price=10.0, est_fee=2.0, created_at=(now - timedelta(minutes=60)).isoformat())
            _insert_order(p, order_id="SP1", symbol="US.PART", side="SELL", qty=4, price=11.0, est_fee=1.0, source="EXIT_SENTINEL_TP1", created_at=(now - timedelta(minutes=50)).isoformat())
            _insert_order(p, order_id="SP2", symbol="US.PART", side="SELL", qty=6, price=9.5, est_fee=1.2, source="EXIT_SENTINEL_STOP_LOSS", created_at=(now - timedelta(minutes=40)).isoformat())
            # Net: (4*1 - 0.8 - 1.0) + (6*-0.5 - 1.2 - 1.2) = 2.2 - 5.4 = -3.20
            stats = p._compute_today_day_risk_stats(now_utc=now)
            self.assertEqual(stats["today_net_pnl"], -3.2)
            self.assertEqual(stats["consecutive_sl"], 1)

            # DB error fails closed
            with patch.object(p, "_get_connection", side_effect=sqlite3.OperationalError("db locked")):
                r_err = _buy(p, symbol="US.MSFT")
                self.assertEqual(r_err["status"], "REJECTED")
                self.assertIn("DAY_RISK_STATS_UNAVAILABLE", r_err["message"])

            # actual_fee takes precedence over estimated_fee
            _insert_order(p, order_id="AF1", symbol="US.AFEE", side="BUY", qty=10, price=10.0, est_fee=9.0, actual_fee=1.10, created_at=(now - timedelta(minutes=30)).isoformat())
            _insert_order(p, order_id="AF2", symbol="US.AFEE", side="SELL", qty=10, price=10.5, est_fee=9.0, actual_fee=1.15, source="EXIT_SENTINEL_TP1", created_at=(now - timedelta(minutes=20)).isoformat())
            # Prior -3.20 + (5.00 - 1.10 - 1.15) = -0.45
            stats_af = p._compute_today_day_risk_stats(now_utc=now)
            self.assertEqual(stats_af["today_net_pnl"], -0.45)

    def test_ac3_watermark_defaults_to_pre_tp1(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # DDL default for omitted phase column
            with p._get_connection() as conn:
                conn.execute(
                    "INSERT INTO exit_sentinel_watermarks (symbol, position_side, high_water_mark, low_water_mark, updated_at) VALUES (?, ?, ?, ?, ?)",
                    ("US.TEST", "LONG", 10.0, 10.0, datetime.now(timezone.utc).isoformat()),
                )
                conn.commit()
                row = conn.execute("SELECT phase FROM exit_sentinel_watermarks WHERE symbol = 'US.TEST'").fetchone()
                self.assertEqual(row["phase"], "PRE_TP1")

            # _archive_watermark fallback when phase is NULL
            with p._get_connection() as conn:
                p._archive_watermark_row(
                    conn,
                    {"symbol": "US.NULLP", "position_side": "LONG", "high_water_mark": 10.0, "low_water_mark": 9.8, "phase": None, "updated_at": datetime.now(timezone.utc).isoformat()},
                    exit_reason="TEST_NULL",
                    trading_mode="DAY",
                )
                conn.commit()
                arch = conn.execute("SELECT phase FROM position_excursion_history WHERE symbol = 'US.NULLP'").fetchone()
                self.assertEqual(arch["phase"], "PRE_TP1")

    def test_ac4_symbol_exit_cooldown_bva_and_clock_skew(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # Chandelier exit 3599s ago blocks re-entry
            _insert_order(p, order_id="C1", symbol="US.USAR", side="SELL", qty=10, price=7.59, source="EXIT_SENTINEL_CHANDELIER_TRAILING", created_at=(now - timedelta(seconds=3595)).isoformat())
            r_blk = _buy(p, symbol="US.USAR", entry_price=7.60, sl=7.40, tp=8.00, qty=20, atr_14=0.10)
            self.assertEqual(r_blk["status"], "REJECTED")
            self.assertIn("SYMBOL_EXIT_COOLDOWN", r_blk["message"])

            # 3601s ago allowed
            with p._get_connection() as conn:
                conn.execute("UPDATE paper_orders SET created_at = ? WHERE order_id = 'C1'", ((now - timedelta(seconds=3605)).isoformat(),))
                conn.commit()
            r_ok = _buy(p, symbol="US.USAR", entry_price=7.60, sl=7.40, tp=8.00, qty=20, atr_14=0.10)
            self.assertNotIn("SYMBOL_EXIT_COOLDOWN", r_ok.get("message", ""))

            # Future timestamp (clock skew) warns and skips cooldown
            with p._get_connection() as conn:
                conn.execute("UPDATE paper_orders SET created_at = ? WHERE order_id = 'C1'", ((now + timedelta(seconds=300)).isoformat(),))
                conn.commit()
            r_skew = _buy(p, symbol="US.USAR", entry_price=7.60, sl=7.40, tp=8.00, qty=20, atr_14=0.10)
            self.assertNotIn("SYMBOL_EXIT_COOLDOWN", r_skew.get("message", ""))

            # Regression: cluster cap = 0 and sector SL cooldown = 0 must NOT crash on norm_bare_sym
            with p._get_connection() as conn:
                conn.execute("UPDATE paper_orders SET created_at = ? WHERE order_id = 'C1'", ((now - timedelta(seconds=60)).isoformat(),))
                conn.commit()
            with patch.object(BridgeConfig, "DAY_MAX_POSITIONS_PER_CLUSTER", 0), \
                 patch.object(BridgeConfig, "DAY_SECTOR_SL_COOLDOWN_SECONDS", 0), \
                 patch.object(BridgeConfig, "SYMBOL_EXIT_COOLDOWN_SECONDS", 3600):
                r_no_cluster = _buy(p, symbol="US.USAR", entry_price=7.60, sl=7.40, tp=8.00, qty=20, atr_14=0.10)
                self.assertEqual(r_no_cluster["status"], "REJECTED")
                self.assertIn("SYMBOL_EXIT_COOLDOWN", r_no_cluster["message"])

    def test_ac5_natural_atr_sl_cap_rejects_forced_tight_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # 1.5 * 0.243 / 7.66 = 4.76% > 4.0% even though SL 7.36 is 3.92%
            r_blk = _buy(p, symbol="US.USAR", entry_price=7.66, sl=7.36, tp=8.26, qty=20, atr_14=0.243)
            self.assertEqual(r_blk["status"], "REJECTED")
            self.assertIn("DAY_NATURAL_ATR_SL_CAP", r_blk["message"])

            # Exact boundary 4.00% allowed
            r_ok = _buy(p, symbol="US.USAR", entry_price=10.0, sl=9.60, tp=10.80, qty=20, atr_14=(0.40 / 1.5))
            self.assertNotIn("DAY_NATURAL_ATR_SL_CAP", r_ok.get("message", ""))

            # Invalid empty/NaN tariq atr_14 must fall back to valid candidate atr_14
            with patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=p.moomoo_client):
                now_iso = datetime.now(timezone.utc).isoformat()
                r_fb = p._submit_approved_buy_order(
                    cycle_id="CYC-FB",
                    symbol="US.USAR",
                    candidate={
                        "symbol": "US.USAR", "price": 7.66, "nominal_price": 7.66,
                        "account_equity": 1000.0, "adv_20": 5_000_000,
                        "resistance_level": 8.20, "atr_14": 0.243,
                        "session_high": 7.75, "vwap": 7.60, "created_at": now_iso,
                    },
                    tariq_analysis={"indicators": {"rsi_14": 60.0, "volume_ratio_20": 1.5, "atr_14": ""}, "atr_14": ""},
                    nawwar_analysis={"passed": True, "s_sent_norm": 70.0, "earnings_today": False},
                    order_req_data={
                        "client_order_id": f"CID-FB-{datetime.now(timezone.utc).timestamp()}",
                        "symbol": "US.USAR", "quantity": 20, "entry_price": 7.66, "stop_loss_price": 7.36,
                        "order_side": "BUY", "time_in_force": "DAY", "trading_mode": "DAY",
                    },
                    take_profit_price=8.26, mode="DAY", candidate_created_at=now_iso,
                )
            self.assertEqual(r_fb["status"], "REJECTED")
            self.assertIn("DAY_NATURAL_ATR_SL_CAP", r_fb["message"])

            # Disabled flag skips check
            with patch.object(BridgeConfig, "DAY_REJECT_WIDE_ATR_SL", False):
                r_off = _buy(p, symbol="US.USAR", entry_price=7.66, sl=7.36, tp=8.26, qty=20, atr_14=0.243)
                self.assertNotIn("DAY_NATURAL_ATR_SL_CAP", r_off.get("message", ""))

    def test_ac6_fee_inclusive_combined_risk_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp)
            # Gross risk = 30 * (10.00 - 9.69) = $9.30 <= $10.00, but + est RT fee ~$2.40 > $10.00
            r_blk = _buy(p, symbol="US.AAPL", entry_price=10.00, sl=9.69, tp=10.62, qty=30, atr_14=0.15)
            self.assertEqual(r_blk["status"], "REJECTED")
            self.assertIn("COMBINED_RISK_CAP", r_blk["message"])
            self.assertIn("RT fee", r_blk["message"])

            with patch.object(BridgeConfig, "RULE1_INCLUDE_FEES", False):
                r_off = _buy(p, symbol="US.AAPL", entry_price=10.00, sl=9.69, tp=10.62, qty=30, atr_14=0.15)
                self.assertNotIn("COMBINED_RISK_CAP", r_off.get("message", ""))

    def test_ac7_skipped_sentinel_exit_in_flight(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.QBTS", "qty": 36, "can_sell_qty": 0, "cost_price": 9.135, "nominal_price": 8.93}]
            )
            p = _make_pipeline(tmp, mock_client=mock_client)
            _insert_order(
                p,
                order_id="3360407",
                symbol="US.QBTS",
                side="SELL",
                qty=36,
                price=8.935,
                status="FILLED",
                source="EXIT_SENTINEL_STOP_LOSS",
                created_at=(now - timedelta(seconds=15)).isoformat(),
            )
            res = p.execute_position_exit(symbol="US.QBTS", quantity=36, reason="SL breached")
            self.assertFalse(res["success"])
            self.assertTrue(res.get("skipped"))
            self.assertEqual(res.get("skip_code"), "SENTINEL_EXIT_IN_FLIGHT")

            # SUBMITTED sentinel exit also skips regardless of age
            with p._get_connection() as conn:
                conn.execute("UPDATE paper_orders SET status = 'SUBMITTED', created_at = ? WHERE order_id = '3360407'", ((now - timedelta(minutes=10)).isoformat(),))
                conn.commit()
            res_sub = p.execute_position_exit(symbol="US.QBTS", quantity=36, reason="SL breached")
            self.assertTrue(res_sub.get("skipped"))
            self.assertEqual(res_sub.get("skip_code"), "SENTINEL_EXIT_IN_FLIGHT")

            # Future timestamp (clock skew) on FILLED exit skips in-flight match
            with p._get_connection() as conn:
                conn.execute("UPDATE paper_orders SET status = 'FILLED', created_at = ? WHERE order_id = '3360407'", ((now + timedelta(seconds=300)).isoformat(),))
                conn.commit()
            res_skew = p.execute_position_exit(symbol="US.QBTS", quantity=36, reason="SL breached")
            self.assertFalse(res_skew.get("skipped"))
            self.assertEqual(res_skew.get("status"), "REJECTED")

    def test_swing_mode_not_blocked_by_new_day_guards(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_pipeline(tmp, mode="SWING")
            with patch.object(BridgeConfig, "TRADING_MODE", "SWING"), patch.object(BridgeConfig, "get_trading_mode", return_value="SWING"):
                _insert_order(p, order_id="B1", symbol="US.AAA", side="BUY", qty=10, price=10.0, est_fee=1.0, created_at=(now - timedelta(minutes=90)).isoformat())
                _insert_order(p, order_id="S1", symbol="US.AAA", side="SELL", qty=10, price=9.5, est_fee=1.0, source="EXIT_SENTINEL_STOP_LOSS", created_at=(now - timedelta(minutes=80)).isoformat())
                _insert_order(p, order_id="B2", symbol="US.BBB", side="BUY", qty=10, price=10.0, est_fee=1.0, created_at=(now - timedelta(minutes=70)).isoformat())
                _insert_order(p, order_id="S2", symbol="US.BBB", side="SELL", qty=10, price=9.5, est_fee=1.0, source="EXIT_SENTINEL_STOP_LOSS", created_at=(now - timedelta(minutes=60)).isoformat())
                r_sw = _buy(p, symbol="US.AAA", entry_price=10.0, sl=9.50, tp=11.50, qty=15, atr_14=0.5, mode="SWING")
                self.assertNotIn("DAILY_NET_LOSS_CAP", r_sw.get("message", ""))
                self.assertNotIn("CONSECUTIVE_SL_CIRCUIT_BREAKER", r_sw.get("message", ""))
                self.assertNotIn("SYMBOL_EXIT_COOLDOWN", r_sw.get("message", ""))
                self.assertNotIn("DAY_NATURAL_ATR_SL_CAP", r_sw.get("message", ""))

    def test_e2e_replay_2026_12_29_blocks_churn_and_cluster(self):
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            mock_client = _make_mock_client(
                positions=[{"code": "US.RGTI", "qty": 30, "can_sell_qty": 30, "cost_price": 10.89, "nominal_price": 10.90}]
            )
            p = _make_pipeline(tmp, mock_client=mock_client)
            # 1) US.USAR exited via Chandelier 30m ago -> re-entry blocked
            _insert_order(p, order_id="3360152", symbol="US.USAR", side="SELL", qty=42, price=7.59, source="EXIT_SENTINEL_CHANDELIER_TRAILING", created_at=(now - timedelta(minutes=30)).isoformat())
            r_usar2 = _buy(p, symbol="US.USAR", entry_price=7.66, sl=7.36, tp=8.26, qty=25, atr_14=0.243)
            self.assertEqual(r_usar2["status"], "REJECTED")
            self.assertIn("SYMBOL_EXIT_COOLDOWN", r_usar2["message"])
            # 2) US.RGTI open -> US.QBTS blocked by default cluster cap = 1
            r_qbts = _buy(p, symbol="US.QBTS", entry_price=9.18, sl=8.93, tp=9.68, qty=30, atr_14=0.16)
            self.assertEqual(r_qbts["status"], "REJECTED")
            self.assertIn("SECTOR_CLUSTER_CAP", r_qbts["message"])


if __name__ == "__main__":
    unittest.main()
