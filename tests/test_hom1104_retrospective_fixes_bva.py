import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent.parent))

from bridge.src.agent_pipeline import AgentPipeline, is_kline_fresh
from bridge.src.fee_model import MoomooFeeModel
from bridge.src.hard_rules import (
    HardRuleViolation,
    HardRulesEngine,
    OrderRequest,
    resolve_effective_equity,
)
from bridge.src.moomoo_client import MoomooClient, RET_OK

NY_TZ = ZoneInfo("America/New_York")


class _FakeKlineCtx:
    """Mock OpenD quote context returning paginated K-line pages."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def request_history_kline(self, code, start, end, ktype, max_count, page_req_key=None):
        self.calls.append(
            {
                "code": code,
                "start": start,
                "end": end,
                "ktype": ktype,
                "max_count": max_count,
                "page_req_key": page_req_key,
            }
        )
        idx = 0 if page_req_key is None else int(page_req_key)
        rows, next_key = self.pages[idx]
        return RET_OK, rows, next_key


class TestFix1KlinePaginationAndFreshness(unittest.TestCase):
    """Fix 1: get_history_kline pagination to latest bars + is_kline_fresh BVA."""

    def test_get_history_kline_returns_latest_num_bars_across_pages(self):
        page0 = (
            [
                {"time": "2026-09-01", "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 1000},
                {"time": "2026-09-02", "open": 10.5, "high": 11, "low": 10, "close": 10.8, "volume": 1000},
                {"time": "2026-09-03", "open": 10.8, "high": 11.2, "low": 10.5, "close": 11.0, "volume": 1000},
            ],
            "1",
        )
        page1 = (
            [
                {"time": "2026-12-14", "open": 20, "high": 21, "low": 19.5, "close": 20.5, "volume": 2000},
                {"time": "2026-12-15", "open": 20.5, "high": 21.5, "low": 20, "close": 21.2, "volume": 2500},
                {"time": "2026-12-16", "open": 21.2, "high": 22.0, "low": 21.0, "close": 21.8, "volume": 3000},
            ],
            None,
        )
        fake_ctx = _FakeKlineCtx([page0, page1])

        client = MoomooClient.__new__(MoomooClient)
        client._connected = True
        client.get_connection_status = MagicMock(return_value="CONNECTED")
        client.get_quote_context = MagicMock(return_value=fake_ctx)

        res = client.get_history_kline("US.CBLL", interval="day", num=3, start_date="2026-09-01", end_date="2026-12-16")
        self.assertEqual(res["status"], "OK")
        self.assertEqual(len(fake_ctx.calls), 2)
        self.assertEqual([c["time"] for c in res["candles"]], ["2026-12-14", "2026-12-15", "2026-12-16"])

    def test_is_kline_fresh_bva_boundaries(self):
        # Reference: Wednesday 2026-12-16 NY
        now_ny = datetime(2026, 12, 16, 11, 0, tzinfo=NY_TZ)

        # 0 trading days behind (same day): PASS
        ok, _ = is_kline_fresh([{"time": "2026-12-16 10:30:00", "close": 10.0}], now_ny=now_ny)
        self.assertTrue(ok)

        # 2 trading days behind (Mon 2026-12-14 -> Wed 2026-12-16 = 2 trading days): PASS
        ok, _ = is_kline_fresh([{"time": "2026-12-14", "close": 10.0}], now_ny=now_ny, max_trading_days=2)
        self.assertTrue(ok)

        # 3 trading days behind (Fri 2026-12-11 -> Wed 2026-12-16 = Mon, Tue, Wed = 3 trading days): REJECT
        ok, reason = is_kline_fresh([{"time": "2026-12-11", "close": 10.0}], now_ny=now_ny, max_trading_days=2)
        self.assertFalse(ok)
        self.assertIn("STALE_KLINE", reason)

        # Empty candles: REJECT
        ok, reason = is_kline_fresh([], now_ny=now_ny)
        self.assertFalse(ok)
        self.assertEqual(reason, "EMPTY_CANDLES")

        # Missing timestamp: REJECT
        ok, reason = is_kline_fresh([{"close": 10.0}], now_ny=now_ny)
        self.assertFalse(ok)
        self.assertEqual(reason, "MISSING_KLINE_TIMESTAMP")

    def test_tariq_rejects_stale_kline_for_new_entry(self):
        temp_dir = tempfile.mkdtemp()
        try:
            pipeline = AgentPipeline(db_path=Path(temp_dir) / "pipe.db")
            stale_candles = [
                {"time": f"2026-09-0{i}", "open": 10, "high": 11, "low": 9, "close": 10.0 + i * 0.2, "volume": 50000}
                for i in range(1, 7)
            ]
            res = pipeline.evaluate_tariq_technical(
                {
                    "symbol": "US.CBLL",
                    "price": 11.2,
                    "is_held": False,
                    "candles": stale_candles,
                },
                now_ny=datetime(2026, 12, 16, 11, 0, tzinfo=NY_TZ),
            )
            self.assertFalse(res["kline_fresh"])
            self.assertFalse(res["passed"])
            self.assertIn("STALE_KLINE", res["stale_reason"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


class TestFix2ScaleInCapAndRisk(unittest.TestCase):
    """Fix 2: Enforce 20% single-counter cap and combined symbol risk when allow_scale_in=True."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "pipe.db"
        self.pipeline = AgentPipeline(db_path=self.db_path)
        fake_client = MagicMock()
        fake_client._positions_stale = False
        fake_client.get_connection_status.return_value = "CONNECTED"
        fake_client.query_positions.return_value = []
        p = patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=fake_client)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _base_candidate(self, equity=10000.0, held_value=1800.0):
        return {
            "symbol": "US.CBLL",
            "price": 10.0,
            "is_held": True,
            "allow_scale_in": True,
            "held_qty": int(held_value / 10.0),
            "held_value": held_value,
            "held_risk": 50.0,
            "adv20": 1_000_000,
            "trading_mode": "SWING",
            "allocated_equity": equity,
        }

    def test_scale_in_combined_exposure_bva(self):
        equity = 10000.0  # 20% cap = $2000.00
        now_ny = datetime(2026, 12, 16, 11, 0, tzinfo=NY_TZ)

        # 18% held ($1800) + 5% new order ($500 = 50 shares @ $10) = 23% (> 20%): REJECT
        cand = self._base_candidate(equity=equity, held_value=1800.0)
        haziq_over = {
            "entry_price": 10.0,
            "stop_loss_price": 9.5,
            "take_profit_price": 12.0,
            "allocated_shares": 50,
            "position_value": 500.0,
            "passed": True,
        }
        res_over = self.pipeline.evaluate_danial_compliance(
            cand, haziq_over, account_equity=equity, now_ny=now_ny, mock_market_window=True, force_simulation=True
        )
        self.assertFalse(res_over["passed"])
        self.assertIn("20% Cap", res_over["rejection_reason"])

        # 15% held ($1500) + 5% new order ($500 = 50 shares @ $10) = 20.00% ($2000): PASS
        cand_exact = self._base_candidate(equity=equity, held_value=1500.0)
        res_exact = self.pipeline.evaluate_danial_compliance(
            cand_exact, haziq_over, account_equity=equity, now_ny=now_ny, mock_market_window=True, force_simulation=True
        )
        self.assertTrue(res_exact["passed"], res_exact.get("rejection_reason"))

        # 15% held ($1500) + 51 shares ($510 = 20.1%): REJECT
        haziq_20_1 = dict(haziq_over, allocated_shares=51, position_value=510.0)
        res_20_1 = self.pipeline.evaluate_danial_compliance(
            cand_exact, haziq_20_1, account_equity=equity, now_ny=now_ny, mock_market_window=True, force_simulation=True
        )
        self.assertFalse(res_20_1["passed"])
        self.assertIn("20% Cap", res_20_1["rejection_reason"])

    def test_haziq_sizes_scale_in_within_remaining_20pct_cap(self):
        equity = 10000.0
        cand = self._base_candidate(equity=equity, held_value=1800.0)
        tariq = {"s_tech": 85.0, "passed": True, "atr_14": 0.4}
        nawwar = {"s_sent": 80.0, "passed": True}
        haziq = self.pipeline.evaluate_haziq_synthesis(cand, tariq, nawwar, account_equity=equity, trading_mode="SWING")
        self.assertLessEqual(1800.0 + haziq["position_value"], 2000.0)


class TestFix3DayModeCutoff1445NY(unittest.TestCase):
    """Fix 3: Block DAY entries at/after 14:45:00 NY while keeping SELL and SWING intact."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.engine = HardRulesEngine(db_path=Path(self.temp_dir) / "rules.db")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _order(self, side="BUY", tif="DAY", mode="DAY"):
        return OrderRequest(
            symbol="US.CBLL",
            order_side=side,
            quantity=10,
            entry_price=10.0,
            stop_loss_price=9.5,
            client_order_id=f"cid-{side}-{tif}-{mode}",
            time_in_force=tif,
            trading_mode=mode,
        )

    def test_day_buy_window_bva(self):
        sched = {
            "date": "2026-12-16",
            "is_trading_day": True,
            "trade_date_type": "WHOLE",
            "regular_open": "09:30:00",
            "regular_close": "16:00:00",
            "day_eod_cutoff": "15:50:00",
            "source": "moomoo_opend",
        }
        # 14:44:59 NY -> PASS
        self.engine.validate_rule6_trading_window(
            datetime(2026, 12, 16, 14, 44, 59, tzinfo=NY_TZ), order=self._order("BUY", "DAY"), session_schedule=sched
        )
        # 14:45:00 NY -> REJECT
        with self.assertRaises(HardRuleViolation) as ctx:
            self.engine.validate_rule6_trading_window(
                datetime(2026, 12, 16, 14, 45, 0, tzinfo=NY_TZ), order=self._order("BUY", "DAY"), session_schedule=sched
            )
        self.assertEqual(ctx.exception.rule_code, "RULE_6")

        # DAY SELL at 15:50:00 NY -> PASS
        self.engine.validate_rule6_trading_window(
            datetime(2026, 12, 16, 15, 50, 0, tzinfo=NY_TZ), order=self._order("SELL", "DAY"), session_schedule=sched
        )
        # SWING BUY (GTC, mode=SWING) at 15:30:00 NY -> PASS
        self.engine.validate_rule6_trading_window(
            datetime(2026, 12, 16, 15, 30, 0, tzinfo=NY_TZ), order=self._order("BUY", "GTC", "SWING"), session_schedule=sched
        )


class TestFix4CooldownAndFeeDragGate(unittest.TestCase):
    """Fix 4: Post-exit cooldown (60m) and fee-drag / minimum notional gate."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "pipe.db"
        self.pipeline = AgentPipeline(db_path=self.db_path)
        fake_client = MagicMock()
        fake_client._positions_stale = False
        fake_client.get_connection_status.return_value = "CONNECTED"
        fake_client.query_positions.return_value = []
        p = patch("bridge.src.agent_pipeline.get_moomoo_client", return_value=fake_client)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _insert_exit_order(self, symbol, created_at_iso):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity, entry_price,
                    stop_loss_price, take_profit_price, status, opend_status, source, created_at
                ) VALUES (?, ?, 'cycle-test', ?, 'SELL', 10, 10.0, 0.0, 0.0, 'FILLED', 'SIMULATE', 'EXIT_SENTINEL', ?)
                """,
                (f"exit-{symbol}-{created_at_iso}", f"oid-{symbol}", symbol, created_at_iso),
            )
            conn.commit()

    def test_post_exit_cooldown_bva(self):
        exit_time = datetime(2026, 12, 16, 15, 0, 0, tzinfo=timezone.utc)
        self._insert_exit_order("US.MLTX", exit_time.isoformat())

        # 3 minutes after exit -> REJECT
        ok_3m, reason = self.pipeline.check_post_exit_cooldown(
            "US.MLTX", now_utc=exit_time + timedelta(minutes=3), cooldown_minutes=60
        )
        self.assertFalse(ok_3m)
        self.assertIn("cooldown", reason.lower())

        # 59 minutes after exit -> REJECT
        ok_59m, _ = self.pipeline.check_post_exit_cooldown(
            "US.MLTX", now_utc=exit_time + timedelta(minutes=59), cooldown_minutes=60
        )
        self.assertFalse(ok_59m)

        # 60 minutes after exit -> PASS
        ok_60m, _ = self.pipeline.check_post_exit_cooldown(
            "US.MLTX", now_utc=exit_time + timedelta(minutes=60), cooldown_minutes=60
        )
        self.assertTrue(ok_60m)

    def test_fee_drag_gate_bva(self):
        # Notional < $100 ($40 = 4 * $10) -> REJECT
        res_small = MoomooFeeModel.evaluate_fee_drag_gate(entry_price=10.0, target_price=12.0, quantity=4)
        self.assertFalse(res_small["passed"])
        self.assertIn("below minimum", res_small["reason"])

        # Notional >= $100 & fee drag <= 1.0% ($300 = 3 * $100, ~$2.16 RT fee = 0.72%),
        # but expected gross profit $3.00 vs ~$2.16 fee (~1.39x < 2.0x) -> REJECT
        res_low_ratio = MoomooFeeModel.evaluate_fee_drag_gate(entry_price=100.0, target_price=101.0, quantity=3)
        self.assertFalse(res_low_ratio["passed"])
        self.assertIn("below 2.00x minimum", res_low_ratio["reason"])

        # Notional >= $100 & fee drag <= 1.0% ($300 = 3 * $100),
        # expected gross profit $15.00 vs ~$2.16 fee (~6.9x >= 2.0x) -> PASS
        res_ok = MoomooFeeModel.evaluate_fee_drag_gate(entry_price=100.0, target_price=105.0, quantity=3)
        self.assertTrue(res_ok["passed"])
        self.assertLessEqual(res_ok["fee_drag_pct"], 1.0)
        self.assertGreaterEqual(res_ok["profit_to_fee_ratio"], 2.0)


class TestFix5AllocatedEquityPDTAndE2E(unittest.TestCase):
    """Fix 5: Enforce allocated_equity (< $25k PDT) over raw SIMULATE broker balance + E2E run_cycle."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "pipe.db"
        self.engine = HardRulesEngine(db_path=self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_resolve_effective_equity_bva(self):
        self.assertEqual(resolve_effective_equity(1_001_000.0, 250.0), 250.0)
        self.assertEqual(resolve_effective_equity(200.0, 250.0), 200.0)
        self.assertEqual(resolve_effective_equity(24_999.99, 25_000.0), 24_999.99)
        self.assertEqual(resolve_effective_equity(1_001_000.0, None), 1_001_000.0)

    def test_validate_all_enforces_pdt_with_allocated_equity(self):
        # Record 3 day trades in the last 5 business days
        with sqlite3.connect(self.db_path) as conn:
            for i in range(3):
                conn.execute(
                    "INSERT INTO day_trade_log (trade_date, symbol, quantity) VALUES (?, ?, ?)",
                    ("2026-12-16", f"US.TEST{i}", 10),
                )
            conn.execute(
                """
                INSERT INTO intraday_executions (trade_date, symbol, order_side, quantity, client_order_id, created_at)
                VALUES ('2026-12-16', 'US.CBLL', 'SELL', 5, 'cid-prev-sell', '2026-12-16T10:00:00Z')
                """
            )
            conn.commit()

        order = OrderRequest(
            symbol="US.CBLL",
            order_side="BUY",
            quantity=5,
            entry_price=10.0,
            stop_loss_price=9.9,
            client_order_id="cid-pdt-test",
            time_in_force="DAY",
        )
        now_ny = datetime(2026, 12, 16, 11, 0, tzinfo=NY_TZ)
        full_day_schedule = {
            "date": "2026-12-16",
            "is_trading_day": True,
            "trade_date_type": "WHOLE",
            "regular_open": "09:30:00",
            "regular_close": "16:00:00",
            "day_eod_cutoff": "15:50:00",
            "source": "moomoo_opend",
        }

        # With broker_equity=$1,001,000 and allocated_equity=$24,999.99 -> PDT enforced (RULE_3)
        with self.assertRaises(HardRuleViolation) as ctx:
            self.engine.validate_all(
                order=order,
                account_equity=1_001_000.0,
                trade_date="2026-12-16",
                current_equity=1_001_000.0,
                check_time_ny=now_ny,
                market_data_cache={"US.CBLL": {"adv_20": 1_000_000}},
                allocated_equity=24_999.99,
                session_schedule=full_day_schedule,
            )
        self.assertEqual(ctx.exception.rule_code, "RULE_3")

        # With allocated_equity=$25,000.00 -> PDT exempt (PASS)
        res = self.engine.validate_all(
            order=order,
            account_equity=1_001_000.0,
            trade_date="2026-12-16",
            current_equity=1_001_000.0,
            check_time_ny=now_ny,
            market_data_cache={"US.CBLL": {"adv_20": 1_000_000}},
            allocated_equity=25_000.00,
            session_schedule=full_day_schedule,
        )
        self.assertTrue(res["valid"])

    def test_e2e_run_cycle_with_mocked_moomoo_client(self):
        """E2E: run_cycle with $1M broker equity vs $250 allocated equity, recent exit cooldown, and scale-in cap."""
        pipeline = AgentPipeline(db_path=self.db_path)

        # Insert recent exit for US.MLTX (5 min ago)
        recent_exit = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity, entry_price,
                    stop_loss_price, take_profit_price, status, opend_status, source, created_at
                ) VALUES ('exit-mltx', 'oid-mltx', 'cycle-e2e', 'US.MLTX', 'SELL', 5, 10.0, 0.0, 0.0, 'FILLED', 'SIMULATE', 'EXIT_SENTINEL', ?)
                """,
                (recent_exit,),
            )
            conn.commit()

        mock_client = MagicMock()
        mock_client.is_connected.return_value = True
        mock_client.get_account_equity.return_value = 1_001_000.0
        mock_client.query_positions.return_value = []
        mock_client.get_history_kline.return_value = {
            "status": "OK",
            "candles": [
                {"time": "2026-12-14", "open": 10, "high": 10.5, "low": 9.8, "close": 10.2, "volume": 100000},
                {"time": "2026-12-15", "open": 10.2, "high": 10.8, "low": 10.0, "close": 10.6, "volume": 120000},
                {"time": "2026-12-16", "open": 10.6, "high": 11.2, "low": 10.4, "close": 11.0, "volume": 150000},
                {"time": "2026-12-16", "open": 11.0, "high": 11.4, "low": 10.8, "close": 11.2, "volume": 160000},
                {"time": "2026-12-16", "open": 11.2, "high": 11.6, "low": 11.0, "close": 11.5, "volume": 170000},
            ],
        }

        with patch.object(pipeline, "get_max_buying_power_limit", return_value=250.0), \
             patch.object(pipeline, "get_pause_buying_status", return_value=False):
            pipeline.moomoo_client = mock_client
            result = pipeline._execute_dispatch_pipeline_cycle_body(
                candidates=[
                    {
                        "symbol": "US.MLTX",
                        "price": 10.0,
                        "adv20": 500_000,
                        "s_sent": 85.0,
                        "trading_mode": "SWING",
                    }
                ],
                trading_mode="SWING",
                now_ny=datetime(2026, 12, 16, 11, 0, tzinfo=NY_TZ),
                include_active_positions=False,
                wake_agents=False,
            )

        self.assertIn("cycle_id", result)


if __name__ == "__main__":
    unittest.main()
