"""
BVA, Branch, Atomicity, and E2E tests for persisting MFE/MAE excursion history
from exit_sentinel_watermarks into position_excursion_history.
"""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import pydantic  # noqa: F401
except ImportError:
    class _StubBaseModel:
        def __init__(self, **kwargs):
            for k, v in kwargs.items():
                setattr(self, k, v)

    mock_pydantic = MagicMock()
    mock_pydantic.BaseModel = _StubBaseModel
    mock_pydantic.Field = lambda *args, **kwargs: None
    sys.modules["pydantic"] = mock_pydantic

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig

NY_TZ = ZoneInfo("America/New_York")


class TestMfeMaeExcursionHistoryBVA(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_excursion.sqlite"
        self.orig_equity_db = BridgeConfig.EQUITY_BASELINE_DB
        self.orig_shared_dir = BridgeConfig.SHARED_DATA_DIR
        BridgeConfig.EQUITY_BASELINE_DB = Path(self.tmp_dir.name) / "test_baseline.sqlite"
        BridgeConfig.SHARED_DATA_DIR = Path(self.tmp_dir.name)

        self.mock_client = MagicMock()
        self.mock_client.is_connected.return_value = True
        self.mock_client.get_connection_status.return_value = "CONNECTED"
        self.mock_client.get_account_equity.return_value = 100000.0
        self.mock_client.query_orders.return_value = []
        self.mock_client.query_history_orders.return_value = []
        self.mock_client.query_positions.return_value = []
        self.mock_client.cancel_order.return_value = {"status": "CANCELLED"}
        self.mock_client.submit_order.return_value = {"order_id": "OPEND-EXIT-1", "status": "SUBMITTED"}
        self.mock_client.get_trading_day_info.return_value = {
            "is_trading_day": True,
            "trade_date_type": "WHOLE",
            "is_early_close": False,
            "regular_open": "09:30:00",
            "regular_close": "16:00:00",
            "day_eod_cutoff": "15:50:00",
            "source": "moomoo_opend",
        }

        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        BridgeConfig.EQUITY_BASELINE_DB = self.orig_equity_db
        BridgeConfig.SHARED_DATA_DIR = self.orig_shared_dir
        self.tmp_dir.cleanup()

    def _get_history(self, symbol=None):
        with self.pipeline._get_connection() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM position_excursion_history WHERE symbol = ? ORDER BY id ASC",
                    (symbol,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM position_excursion_history ORDER BY id ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def _get_active(self, symbol=None):
        with self.pipeline._get_connection() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM exit_sentinel_watermarks WHERE symbol = ?",
                    (symbol,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM exit_sentinel_watermarks ORDER BY symbol ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def _insert_order(
        self,
        *,
        order_id,
        symbol,
        order_side="BUY",
        quantity=2,
        entry_price=10.0,
        sl=9.5,
        tp1=11.0,
        status="FILLED",
        trading_mode="DAY",
        source="AGENT_PIPELINE",
        message="",
    ):
        with self.pipeline._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                    entry_price, stop_loss_price, take_profit_price, status, opend_status,
                    message, created_at, trading_mode, source
                )
                VALUES (?, ?, 'CYC-1', ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, '2026-12-23T15:00:00+00:00', ?, ?)
                """,
                (
                    f"CLI-{order_id}", order_id, symbol, order_side, quantity,
                    entry_price, sl, tp1, status, message, trading_mode, source,
                ),
            )
            conn.commit()

    def test_coerce_optional_positive_float_bva(self):
        fn = AgentPipeline._coerce_optional_positive_float
        self.assertIsNone(fn(None))
        self.assertIsNone(fn(True))
        self.assertIsNone(fn(False))
        self.assertIsNone(fn(0))
        self.assertIsNone(fn(0.0))
        self.assertIsNone(fn(-1.5))
        self.assertIsNone(fn(float("nan")))
        self.assertIsNone(fn(float("inf")))
        self.assertIsNone(fn(float("-inf")))
        self.assertIsNone(fn("abc"))
        self.assertIsNone(fn(10**400))
        self.assertEqual(fn("12.34"), 12.34)
        self.assertEqual(fn(0.0001), 0.0001)

    def test_clear_existing_archives_and_deletes_active(self):
        self.pipeline._update_chandelier_watermark("US.AAPL", False, 100.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.AAPL", False, 105.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.AAPL", False, 98.5, phase="PRE_TP1")

        self.pipeline._clear_chandelier_watermark(
            "US.AAPL",
            exit_reason="EXIT_SENTINEL_STOP_LOSS",
            trading_mode=" day ",
            entry_price=100.0,
            sl_price=98.0,
            tp1_price=106.0,
            exit_price=97.9,
        )

        self.assertEqual(self._get_active("US.AAPL"), [])
        hist = self._get_history("US.AAPL")
        self.assertEqual(len(hist), 1)
        row = hist[0]
        self.assertEqual(row["symbol"], "US.AAPL")
        self.assertEqual(row["position_side"], "LONG")
        self.assertEqual(row["trading_mode"], "DAY")
        self.assertEqual(row["phase"], "PRE_TP1")
        self.assertAlmostEqual(row["high_water_mark"], 105.0)
        self.assertAlmostEqual(row["low_water_mark"], 98.5)
        self.assertAlmostEqual(row["entry_price"], 100.0)
        self.assertAlmostEqual(row["sl_price"], 98.0)
        self.assertAlmostEqual(row["tp1_price"], 106.0)
        self.assertAlmostEqual(row["exit_price"], 97.9)
        self.assertEqual(row["exit_reason"], "EXIT_SENTINEL_STOP_LOSS")
        self.assertIsNotNone(row["watermark_updated_at"])
        self.assertIsNotNone(row["archived_at"])

    def test_clear_missing_symbol_is_noop(self):
        self.pipeline._clear_chandelier_watermark("US.MISSING", exit_reason="TEST")
        self.assertEqual(self._get_history("US.MISSING"), [])
        self.assertEqual(self._get_active("US.MISSING"), [])

    def test_clear_null_and_zero_context_fields_store_null(self):
        self.pipeline._update_chandelier_watermark("US.MSFT", False, 200.0, phase="PRE_TP1")
        self.pipeline._clear_chandelier_watermark(
            "US.MSFT",
            exit_reason="",
            trading_mode="   ",
            entry_price=0.0,
            sl_price=-1.0,
            tp1_price=None,
            exit_price=float("nan"),
        )
        hist = self._get_history("US.MSFT")
        self.assertEqual(len(hist), 1)
        row = hist[0]
        self.assertEqual(row["exit_reason"], "CLEARED")
        self.assertIsNone(row["trading_mode"])
        self.assertIsNone(row["entry_price"])
        self.assertIsNone(row["sl_price"])
        self.assertIsNone(row["tp1_price"])
        self.assertIsNone(row["exit_price"])

    def test_same_side_same_phase_creates_no_history(self):
        self.pipeline._update_chandelier_watermark("US.NVDA", False, 120.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.NVDA", False, 125.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.NVDA", False, 118.0, phase="PRE_TP1")
        self.assertEqual(self._get_history("US.NVDA"), [])
        active = self._get_active("US.NVDA")
        self.assertEqual(len(active), 1)
        self.assertAlmostEqual(active[0]["high_water_mark"], 125.0)
        self.assertAlmostEqual(active[0]["low_water_mark"], 118.0)

    def test_phase_transition_archives_and_distinguishes_direction(self):
        self.pipeline._update_chandelier_watermark("US.AMD", False, 150.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.AMD", False, 160.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.AMD", False, 158.0, phase="POST_TP1")

        hist = self._get_history("US.AMD")
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["phase"], "PRE_TP1")
        self.assertEqual(hist[0]["exit_reason"], "PHASE_RESET_TO_POST_TP1")
        self.assertAlmostEqual(hist[0]["high_water_mark"], 160.0)
        self.assertAlmostEqual(hist[0]["low_water_mark"], 150.0)

        active = self._get_active("US.AMD")[0]
        self.assertEqual(active["phase"], "POST_TP1")
        self.assertAlmostEqual(active["high_water_mark"], 158.0)
        self.assertAlmostEqual(active["low_water_mark"], 158.0)

        # Reverse phase transition uses generic PHASE_RESET
        self.pipeline._update_chandelier_watermark("US.AMD", False, 155.0, phase="PRE_TP1")
        hist = self._get_history("US.AMD")
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[1]["exit_reason"], "PHASE_RESET")

    def test_side_flip_archives_prior_side(self):
        self.pipeline._update_chandelier_watermark("US.TSLA", False, 250.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.TSLA", True, 245.0, phase="PRE_TP1")
        hist = self._get_history("US.TSLA")
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["position_side"], "LONG")
        self.assertEqual(hist[0]["exit_reason"], "SIDE_FLIP")
        active = self._get_active("US.TSLA")[0]
        self.assertEqual(active["position_side"], "SHORT")
        self.assertAlmostEqual(active["high_water_mark"], 245.0)

    def test_repeat_trade_appends_separate_history_rows(self):
        self.pipeline._update_chandelier_watermark("US.META", False, 500.0, phase="PRE_TP1")
        self.pipeline._clear_chandelier_watermark("US.META", exit_reason="EXIT_SENTINEL_STOP_LOSS", exit_price=490.0)
        self.pipeline._update_chandelier_watermark("US.META", False, 510.0, phase="PRE_TP1")
        self.pipeline._clear_chandelier_watermark("US.META", exit_reason="EXIT_SENTINEL_DAY_TIME_EXIT", exit_price=515.0)

        hist = self._get_history("US.META")
        self.assertEqual(len(hist), 2)
        self.assertEqual([h["exit_reason"] for h in hist], ["EXIT_SENTINEL_STOP_LOSS", "EXIT_SENTINEL_DAY_TIME_EXIT"])

    def test_prune_stale_watermarks_archives_only_deleted(self):
        self.pipeline._update_chandelier_watermark("US.KEEP", False, 50.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.GONE1", False, 60.0, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.GONE2", True, 70.0, phase="POST_TP1")

        pruned = self.pipeline._prune_stale_watermarks({"US.KEEP"})
        self.assertEqual(pruned, 2)
        self.assertEqual([r["symbol"] for r in self._get_active()], ["US.KEEP"])
        hist = self._get_history()
        self.assertEqual({h["symbol"] for h in hist}, {"US.GONE1", "US.GONE2"})
        self.assertTrue(all(h["exit_reason"] == "STALE_PRUNE" for h in hist))

        # Empty active set prunes and archives remaining symbol
        pruned_all = self.pipeline._prune_stale_watermarks(set())
        self.assertEqual(pruned_all, 1)
        self.assertEqual(self._get_active(), [])
        self.assertEqual(len(self._get_history()), 3)
        self.assertEqual(self._get_history()[-1]["symbol"], "US.KEEP")

    def test_archive_failure_rolls_back_delete_atomically(self):
        self.pipeline._update_chandelier_watermark("US.ATOM", False, 42.0, phase="PRE_TP1")
        with patch.object(self.pipeline, "_archive_watermark_row", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.OperationalError):
                self.pipeline._clear_chandelier_watermark("US.ATOM", exit_reason="EXIT_SENTINEL_STOP_LOSS")
        # Active watermark must still exist because transaction rolled back
        self.assertEqual(len(self._get_active("US.ATOM")), 1)
        self.assertEqual(self._get_history("US.ATOM"), [])

    def test_e2e_day_time_exit_with_and_without_entry_sl_tp1(self):
        self.mock_client.get_stock_quote.return_value = None
        now_eod = datetime(2026, 12, 23, 15, 55, 0, tzinfo=NY_TZ)

        # Case 1: entry_row has SL and TP1
        self._insert_order(order_id="BUY-EOD-1", symbol="US.EOD1", entry_price=10.0, sl=9.5, tp1=11.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.EOD1", False, 10.6, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.EOD1", False, 9.8, phase="PRE_TP1")

        # Case 2: entry_row has SL=0 / TP1=0 (stored as NULL)
        self._insert_order(order_id="BUY-EOD-2", symbol="US.EOD2", entry_price=20.0, sl=0.0, tp1=0.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.EOD2", False, 20.4, phase="PRE_TP1")

        self.mock_client.query_positions.return_value = [
            {"code": "US.EOD1", "qty": 2, "cost_price": 10.0, "nominal_price": 10.1, "can_sell_qty": 2},
            {"code": "US.EOD2", "qty": 2, "cost_price": 20.0, "nominal_price": 19.9, "can_sell_qty": 2},
        ]
        self.pipeline.evaluate_exit_sentinel(
            mock_market_prices={"US.EOD1": 10.1, "US.EOD2": 19.9},
            now_ny=now_eod,
        )

        # Active watermarks cleared for both
        self.assertEqual(self._get_active("US.EOD1"), [])
        self.assertEqual(self._get_active("US.EOD2"), [])

        h1 = self._get_history("US.EOD1")[0]
        self.assertEqual(h1["exit_reason"], "EXIT_SENTINEL_DAY_TIME_EXIT")
        self.assertEqual(h1["trading_mode"], "DAY")
        self.assertAlmostEqual(h1["high_water_mark"], 10.6)
        self.assertAlmostEqual(h1["low_water_mark"], 9.8)
        self.assertAlmostEqual(h1["sl_price"], 9.5)
        self.assertAlmostEqual(h1["tp1_price"], 11.0)
        self.assertAlmostEqual(h1["exit_price"], 10.1)

        h2 = self._get_history("US.EOD2")[0]
        self.assertEqual(h2["exit_reason"], "EXIT_SENTINEL_DAY_TIME_EXIT")
        self.assertIsNone(h2["sl_price"])
        self.assertIsNone(h2["tp1_price"])

    def test_e2e_stop_loss_trailing_and_swing_volatility_surge(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)

        # 1. Stop Loss
        self._insert_order(order_id="BUY-SL", symbol="US.SLX", entry_price=50.0, sl=48.0, tp1=54.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.SLX", False, 51.5, phase="PRE_TP1")

        # 2. Chandelier Trailing (post-TP1)
        self._insert_order(order_id="BUY-TR", symbol="US.TRX", entry_price=100.0, sl=100.2, tp1=110.0, trading_mode="SWING")
        self._insert_order(
            order_id="SELL-TP1", symbol="US.TRX", order_side="SELL", quantity=1,
            entry_price=110.0, sl=0.0, tp1=0.0, trading_mode="SWING",
            source="EXIT_SENTINEL_TP1", message="TP1 partial",
        )
        self.pipeline._update_chandelier_watermark("US.TRX", False, 112.0, phase="POST_TP1")

        # 3. SWING Volatility Surge (> 2.5x ATR)
        self._insert_order(order_id="BUY-VS", symbol="US.VSX", entry_price=40.0, sl=36.0, tp1=52.0, trading_mode="SWING")
        self.pipeline._update_chandelier_watermark("US.VSX", False, 45.0, phase="PRE_TP1")

        self.mock_client.query_positions.return_value = [
            {"code": "US.SLX", "qty": 2, "cost_price": 50.0, "nominal_price": 47.5, "can_sell_qty": 2},
            {"code": "US.TRX", "qty": 1, "cost_price": 100.0, "nominal_price": 99.5, "can_sell_qty": 1},
            {"code": "US.VSX", "qty": 2, "cost_price": 40.0, "nominal_price": 46.0, "can_sell_qty": 2},
        ]
        with patch.object(BridgeConfig, "get_mode_exit_enforcement_enabled", return_value=True):
            self.pipeline.evaluate_exit_sentinel(
                mock_market_prices={"US.SLX": 47.5, "US.TRX": 99.5, "US.VSX": 46.0},
                atrs={"US.SLX": 1.0, "US.TRX": 2.0, "US.VSX": 2.0},
                now_ny=now_mid,
            )

        self.assertEqual(self._get_active("US.SLX"), [])
        self.assertEqual(self._get_active("US.TRX"), [])
        self.assertEqual(self._get_active("US.VSX"), [])

        h_sl = self._get_history("US.SLX")[0]
        self.assertEqual(h_sl["exit_reason"], "EXIT_SENTINEL_STOP_LOSS")
        self.assertEqual(h_sl["trading_mode"], "DAY")
        self.assertAlmostEqual(h_sl["high_water_mark"], 51.5)
        self.assertAlmostEqual(h_sl["sl_price"], 48.0)
        self.assertAlmostEqual(h_sl["tp1_price"], 54.0)
        self.assertAlmostEqual(h_sl["exit_price"], 47.5)

        h_tr = self._get_history("US.TRX")[0]
        self.assertEqual(h_tr["exit_reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(h_tr["trading_mode"], "SWING")
        self.assertEqual(h_tr["phase"], "POST_TP1")
        self.assertAlmostEqual(h_tr["high_water_mark"], 112.0)
        self.assertAlmostEqual(h_tr["entry_price"], 100.0)
        self.assertAlmostEqual(h_tr["sl_price"], 100.2)
        self.assertAlmostEqual(h_tr["tp1_price"], 110.0)
        self.assertAlmostEqual(h_tr["exit_price"], 99.5)

        h_vs = self._get_history("US.VSX")[0]
        self.assertEqual(h_vs["exit_reason"], "EXIT_SENTINEL_SWING_VOLATILITY_SURGE")
        self.assertEqual(h_vs["trading_mode"], "SWING")
        self.assertAlmostEqual(h_vs["high_water_mark"], 46.0)
        self.assertAlmostEqual(h_vs["low_water_mark"], 45.0)
        self.assertAlmostEqual(h_vs["sl_price"], 36.0)
        self.assertAlmostEqual(h_vs["tp1_price"], 52.0)
        self.assertAlmostEqual(h_vs["exit_price"], 46.0)

    def test_invalid_current_price_does_not_poison_watermark(self):
        self.pipeline._update_chandelier_watermark("US.BAD", False, 50.0, phase="PRE_TP1")
        for bad_px in (float("nan"), float("inf"), float("-inf"), -10.0, 0.0, None, True):
            # Same side & same phase returns existing watermark
            hwm, lwm = self.pipeline._update_chandelier_watermark("US.BAD", False, bad_px, phase="PRE_TP1")
            self.assertAlmostEqual(hwm, 50.0)
            self.assertAlmostEqual(lwm, 50.0)
            # Cross-phase (POST_TP1) or cross-side (SHORT) must NOT leak PRE_TP1 LONG watermark
            phwm, plwm = self.pipeline._update_chandelier_watermark("US.BAD", False, bad_px, phase="POST_TP1")
            self.assertEqual((phwm, plwm), (0.0, 0.0))
            shwm, slwm = self.pipeline._update_chandelier_watermark("US.BAD", True, bad_px, phase="PRE_TP1")
            self.assertEqual((shwm, slwm), (0.0, 0.0))
        active = self._get_active("US.BAD")[0]
        self.assertEqual(active["phase"], "PRE_TP1")
        self.assertAlmostEqual(active["high_water_mark"], 50.0)
        self.assertAlmostEqual(active["low_water_mark"], 50.0)
        self.assertEqual(self._get_history("US.BAD"), [])

    def test_should_clear_watermark_after_exit_bva(self):
        fn = AgentPipeline._should_clear_watermark_after_exit
        self.assertTrue(fn({"success": True, "quantity": 2}, 2))
        self.assertTrue(fn({"success": True, "quantity": 3}, 2))
        self.assertFalse(fn({"success": True, "quantity": 1}, 2))
        self.assertFalse(fn({"success": True, "quantity": float("inf")}, 2))
        self.assertFalse(fn({"success": True, "quantity": float("-inf")}, 2))
        self.assertFalse(fn({"success": True, "quantity": float("nan")}, 2))
        self.assertFalse(fn({"success": True, "quantity": 1.9}, 1))
        self.assertFalse(fn({"success": True, "quantity": 2}, 1.9))
        self.assertFalse(fn({"success": True, "quantity": True}, 1))
        self.assertFalse(fn({"success": True, "quantity": None}, 1))
        self.assertFalse(fn({"success": True, "quantity": 0}, 0))
        self.assertFalse(fn({"success": True, "skipped": True, "quantity": 2}, 2))
        self.assertFalse(fn({"success": False, "quantity": 2}, 2))

    def test_failed_skipped_or_partial_exit_preserves_watermark(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        self._insert_order(order_id="BUY-FAIL", symbol="US.FAIL", entry_price=50.0, sl=48.0, tp1=54.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.FAIL", False, 51.0, phase="PRE_TP1")
        self.mock_client.query_positions.return_value = [
            {"code": "US.FAIL", "qty": 4, "cost_price": 50.0, "nominal_price": 47.0, "can_sell_qty": 4},
        ]
        for bad_res in (
            {"success": False, "status": "REJECTED", "quantity": 4},
            {"success": True, "skipped": True, "quantity": 4},
            {"success": True, "quantity": 2},  # partial exit clamped by can_sell_qty
        ):
            with patch.object(self.pipeline, "execute_position_exit", return_value=bad_res):
                self.pipeline.evaluate_exit_sentinel(
                    mock_market_prices={"US.FAIL": 47.0},
                    now_ny=now_mid,
                )
            self.assertEqual(len(self._get_active("US.FAIL")), 1)
            self.assertEqual(self._get_history("US.FAIL"), [])

    def test_day_time_exit_folds_exit_tick_into_hwm_lwm(self):
        self.mock_client.get_stock_quote.return_value = None
        now_eod = datetime(2026, 12, 23, 15, 55, 0, tzinfo=NY_TZ)
        self._insert_order(order_id="BUY-TICK", symbol="US.TCK", entry_price=10.0, sl=9.5, tp1=11.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.TCK", False, 10.2, phase="PRE_TP1")
        self.mock_client.query_positions.return_value = [
            {"code": "US.TCK", "qty": 2, "cost_price": 10.0, "nominal_price": 10.9, "can_sell_qty": 2},
        ]
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.TCK": 10.9}, now_ny=now_eod)
        h = self._get_history("US.TCK")[0]
        self.assertAlmostEqual(h["high_water_mark"], 10.9)
        self.assertAlmostEqual(h["low_water_mark"], 10.2)
        self.assertAlmostEqual(h["exit_price"], 10.9)

    def test_mode_b_full_target_archives_with_context(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        # 1 share -> Mode B full target exit (not eligible for 50% partial TP1)
        self._insert_order(order_id="BUY-MB", symbol="US.MBX", quantity=1, entry_price=20.0, sl=18.0, tp1=25.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.MBX", False, 24.0, phase="PRE_TP1")
        self.mock_client.query_positions.return_value = [
            {"code": "US.MBX", "qty": 1, "cost_price": 20.0, "nominal_price": 25.5, "can_sell_qty": 1},
        ]
        self.pipeline.evaluate_exit_sentinel(mock_market_prices={"US.MBX": 25.5}, now_ny=now_mid)
        self.assertEqual(self._get_active("US.MBX"), [])
        h = self._get_history("US.MBX")[0]
        self.assertEqual(h["exit_reason"], "EXIT_SENTINEL_FULL_TARGET")
        self.assertEqual(h["trading_mode"], "DAY")
        self.assertAlmostEqual(h["high_water_mark"], 25.5)
        self.assertAlmostEqual(h["low_water_mark"], 24.0)
        self.assertAlmostEqual(h["sl_price"], 18.0)
        self.assertAlmostEqual(h["tp1_price"], 25.0)
        self.assertAlmostEqual(h["exit_price"], 25.5)

    def test_disconnected_client_skips_stale_watermark_prune(self):
        self.pipeline._update_chandelier_watermark("US.KEEP", False, 30.0, phase="PRE_TP1")
        self.mock_client.is_connected.return_value = False
        self.pipeline.evaluate_exit_sentinel(now_ny=datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ))
        self.assertEqual(len(self._get_active("US.KEEP")), 1)
        self.assertEqual(self._get_history("US.KEEP"), [])

        # Connected client with _positions_stale=True must also skip stale prune
        self.mock_client.is_connected.return_value = True
        self.mock_client._positions_stale = True
        self.mock_client.query_positions.return_value = []
        self.pipeline.evaluate_exit_sentinel(now_ny=datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ))
        self.assertEqual(len(self._get_active("US.KEEP")), 1)
        self.assertEqual(self._get_history("US.KEEP"), [])

    def test_post_tp1_invalid_price_skips_spurious_trailing_exit(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        self._insert_order(order_id="BUY-TP-BAD", symbol="US.TPB", entry_price=100.0, sl=95.0, tp1=110.0, trading_mode="SWING")
        self._insert_order(
            order_id="SELL-TP-BAD", symbol="US.TPB", order_side="SELL", quantity=1,
            entry_price=110.0, sl=0.0, tp1=0.0, trading_mode="SWING",
            source="EXIT_SENTINEL_TP1", message="TP1 partial",
        )
        self.mock_client.query_positions.return_value = [
            {"code": "US.TPB", "qty": 1, "cost_price": 100.0, "nominal_price": 0.0, "can_sell_qty": 1},
        ]
        for bad_px in (0.0, -5.0, float("nan"), float("inf")):
            with patch.object(self.pipeline, "execute_position_exit") as mock_exit:
                self.pipeline.evaluate_exit_sentinel(
                    mock_market_prices={"US.TPB": bad_px},
                    atrs={"US.TPB": 2.0},
                    now_ny=now_mid,
                )
                mock_exit.assert_not_called()
        self.assertEqual(self._get_active("US.TPB"), [])
        self.assertEqual(self._get_history("US.TPB"), [])

    def test_pre_tp1_invalid_price_skips_exit_and_side_guard_preserves_new_side(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        self._insert_order(order_id="BUY-PRE-BAD", symbol="US.PRB", entry_price=50.0, sl=48.0, tp1=54.0, trading_mode="DAY")
        self.mock_client.query_positions.return_value = [
            {"code": "US.PRB", "qty": 2, "cost_price": 50.0, "nominal_price": 50.0, "can_sell_qty": 2},
        ]
        for bad_px in (0.0, -5.0, float("nan"), float("inf")):
            with patch.object(self.pipeline, "execute_position_exit") as mock_exit:
                self.pipeline.evaluate_exit_sentinel(
                    mock_market_prices={"US.PRB": bad_px},
                    now_ny=now_mid,
                )
                mock_exit.assert_not_called()

        # Side guard: clearing LONG must NOT archive/delete a SHORT watermark on the same symbol
        self.pipeline._update_chandelier_watermark("US.SIDE", True, 80.0, phase=" POST_TP1 ")
        self.assertEqual(self._get_active("US.SIDE")[0]["phase"], "POST_TP1")
        self.pipeline._clear_chandelier_watermark("US.SIDE", exit_reason="EXIT_SENTINEL_STOP_LOSS", expected_side="LONG")
        self.assertEqual(len(self._get_active("US.SIDE")), 1)
        self.assertEqual(self._get_history("US.SIDE"), [])

    def test_lock_timeout_on_clear_does_not_abort_remaining_positions(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        self._insert_order(order_id="BUY-L1", symbol="US.LK1", entry_price=50.0, sl=48.0, tp1=54.0, trading_mode="DAY")
        self._insert_order(order_id="BUY-L2", symbol="US.LK2", entry_price=60.0, sl=58.0, tp1=64.0, trading_mode="DAY")
        self.pipeline._update_chandelier_watermark("US.LK1", False, 50.5, phase="PRE_TP1")
        self.pipeline._update_chandelier_watermark("US.LK2", False, 60.5, phase="PRE_TP1")
        self.mock_client.query_positions.return_value = [
            {"code": "US.LK1", "qty": 2, "cost_price": 50.0, "nominal_price": 47.0, "can_sell_qty": 2},
            {"code": "US.LK2", "qty": 2, "cost_price": 60.0, "nominal_price": 57.0, "can_sell_qty": 2},
        ]
        orig_clear = self.pipeline._clear_chandelier_watermark
        def flaky_clear(sym, **kw):
            if sym == "US.LK1":
                raise sqlite3.OperationalError("database is locked")
            return orig_clear(sym, **kw)
        with patch.object(self.pipeline, "_clear_chandelier_watermark", side_effect=flaky_clear):
            exits = self.pipeline.evaluate_exit_sentinel(
                mock_market_prices={"US.LK1": 47.0, "US.LK2": 57.0},
                now_ny=now_mid,
            )
        # Both exits were appended and US.LK2 watermark was still archived/cleared
        self.assertEqual(len(exits), 2)
        self.assertEqual(self._get_active("US.LK2"), [])
        self.assertEqual(len(self._get_history("US.LK2")), 1)

    def test_lock_timeout_on_update_does_not_abort_exit_monitoring(self):
        self.mock_client.get_stock_quote.return_value = None
        now_mid = datetime(2026, 12, 23, 11, 0, 0, tzinfo=NY_TZ)
        # PRE_TP1 position hitting SL should still exit even if PRE_TP1 watermark update fails
        self._insert_order(order_id="BUY-U1", symbol="US.UP1", entry_price=50.0, sl=48.0, tp1=54.0, trading_mode="DAY")
        # POST_TP1 position whose watermark update fails should skip cleanly without aborting subsequent position
        self._insert_order(order_id="BUY-U2", symbol="US.UP2", entry_price=100.0, sl=100.2, tp1=110.0, trading_mode="SWING")
        self._insert_order(
            order_id="SELL-U2-TP1", symbol="US.UP2", order_side="SELL", quantity=1,
            entry_price=110.0, sl=0.0, tp1=0.0, trading_mode="SWING",
            source="EXIT_SENTINEL_TP1", message="TP1 partial",
        )
        self._insert_order(order_id="BUY-U3", symbol="US.UP3", entry_price=60.0, sl=58.0, tp1=64.0, trading_mode="DAY")

        self.mock_client.query_positions.return_value = [
            {"code": "US.UP1", "qty": 2, "cost_price": 50.0, "nominal_price": 47.0, "can_sell_qty": 2},
            {"code": "US.UP2", "qty": 1, "cost_price": 100.0, "nominal_price": 99.0, "can_sell_qty": 1},
            {"code": "US.UP3", "qty": 2, "cost_price": 60.0, "nominal_price": 57.0, "can_sell_qty": 2},
        ]
        orig_update = self.pipeline._update_chandelier_watermark
        def flaky_update(sym, *args, **kw):
            if sym in ("US.UP1", "US.UP2"):
                raise sqlite3.OperationalError("database is locked")
            return orig_update(sym, *args, **kw)
        with patch.object(self.pipeline, "_update_chandelier_watermark", side_effect=flaky_update):
            exits = self.pipeline.evaluate_exit_sentinel(
                mock_market_prices={"US.UP1": 47.0, "US.UP2": 99.0, "US.UP3": 57.0},
                now_ny=now_mid,
            )
        # US.UP1 and US.UP3 both exited; US.UP2 skipped cleanly without crashing loop
        self.assertEqual([e["symbol"] for e in exits], ["US.UP1", "US.UP3"])


if __name__ == "__main__":
    unittest.main()
