"""
Regression, BVA, and branch tests for L4 Exit Sentinel stale TP1 lookup.

Ensures tp1_row in AgentPipeline.run_exit_sentinel() only matches TP1 exits
that occurred strictly after the current position's entry order (id > entry_id),
and never inherits historical TP1 exits from prior closed trades or when
entry_row is missing.
"""

import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from bridge.src.agent_pipeline import AgentPipeline


class _MockMoomooClient:
    def __init__(self, positions=None, quotes=None):
        self._positions = positions or []
        self._quotes = quotes or {}
        self.trd_env = "SIMULATE"

    def is_connected(self):
        return True

    def get_connection_status(self):
        return "CONNECTED"

    def query_positions(self):
        return list(self._positions)

    def query_orders(self):
        return []

    def get_stock_quote(self, symbol):
        return self._quotes.get(symbol, {})

    def submit_order(self, order_dict):
        return {"status": "SUBMITTED", "order_id": "MOCK-EXIT-1", "message": "ok"}

    def get_cur_kline_with_sub(self, symbol, num=30, ktype="K_5M", **kwargs):
        return []

    def cancel_order(self, order_id):
        return {"success": True, "order_id": order_id, "status": "CANCELLED"}


class TestExitSentinelStaleTp1Regression(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "test_stale_tp1.sqlite"
        self.mock_client = _MockMoomooClient()
        self.pipeline = AgentPipeline(db_path=self.db_path, moomoo_client=self.mock_client)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _insert_order(
        self,
        *,
        client_order_id: str,
        order_id: str,
        cycle_id: str,
        symbol: str,
        order_side: str,
        quantity: int,
        entry_price: float,
        sl_price: float = 0.0,
        tp_price: float = 0.0,
        status: str = "FILLED",
        source: str = "AGENT_PIPELINE",
        message: str = "test",
        trading_mode: str = "DAY",
    ) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.pipeline._get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode,
                    source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, 'DAY', ?, ?, ?)
                """,
                (
                    client_order_id,
                    order_id,
                    cycle_id,
                    symbol,
                    order_side,
                    quantity,
                    entry_price,
                    sl_price,
                    tp_price,
                    status,
                    message,
                    trading_mode,
                    source,
                    now_iso,
                ),
            )
            return int(cur.lastrowid)

    def _get_watermark_phase(self, symbol: str, side: str = "LONG"):
        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                "SELECT phase FROM exit_sentinel_watermarks WHERE symbol = ? AND position_side = ?",
                (symbol, side),
            ).fetchone()
            return row["phase"] if row else None

    def _run_sentinel(self, *, atrs=None):
        with patch.object(self.pipeline, "_is_day_eod_flatten_window", return_value=False), \
             patch.object(self.pipeline, "execute_position_exit", return_value={"success": True}) as mock_exit:
            exits = self.pipeline.evaluate_exit_sentinel(atrs=atrs or {"US.USAR": 0.15})
        return exits, mock_exit

    def test_e2e_us_usar_reentry_after_prior_tp1_holds_pre_tp1(self):
        """
        E2E Regression (US.USAR 2026-12-28 -> 2026-12-29):
        Prior trade hit EXIT_SENTINEL_TP1 (3359291) and closed at EOD (3359475).
        New BUY fills at $7.565 (SL $7.34, TP1 $8.05). At $7.535, Exit Sentinel
        MUST stay in PRE_TP1 and MUST NOT fire EXIT_SENTINEL_CHANDELIER_TRAILING.
        """
        # Trade 1 (2026-12-28)
        self._insert_order(
            client_order_id="ORD-OLD-BUY", order_id="3358868", cycle_id="CYC-OLD",
            symbol="US.USAR", order_side="BUY", quantity=40,
            entry_price=6.402, sl_price=6.52, tp_price=6.91,
        )
        self._insert_order(
            client_order_id="EXIT-OLD-TP1", order_id="3359291", cycle_id="EXIT-20261228",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=6.935, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 20 shares at $6.92",
        )
        self._insert_order(
            client_order_id="EXIT-OLD-EOD", order_id="3359475", cycle_id="EXIT-20261228",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=6.765, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            message="Position Exit [EXIT_SENTINEL_DAY_TIME_EXIT]: Sold 20 shares at $6.76",
        )
        # Trade 2 (2026-12-29) — new entry
        self._insert_order(
            client_order_id="ORD-NEW-BUY", order_id="3360151", cycle_id="CYC-NEW",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_bva_valid_post_entry_tp1_triggers_chandelier_trailing(self):
        """BVA (id > entry_id): TP1 filled after current entry activates Chandelier Trailing."""
        entry_id = self._insert_order(
            client_order_id="ORD-BUY-2", order_id="ORD-B2", cycle_id="CYC-2",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
        )
        tp1_id = self._insert_order(
            client_order_id="EXIT-TP1-2", order_id="ORD-S2", cycle_id="EXIT-2",
            symbol="US.USAR", order_side="SELL", quantity=21,
            entry_price=8.06, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 21 shares at $8.06",
        )
        self.assertGreater(tp1_id, entry_id)

        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 21, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_bva_strict_greater_than_ignores_equal_id(self):
        """BVA (id == entry_id): SQL guard uses strict '>', never matches the entry's own id."""
        entry_id = self._insert_order(
            client_order_id="ORD-EQ", order_id="ORD-EQ1", cycle_id="CYC-EQ",
            symbol="US.USAR", order_side="BUY", quantity=10,
            entry_price=10.0, sl_price=9.5, tp_price=11.0,
        )
        with self.pipeline._get_connection() as conn:
            row = conn.execute(
                """
                SELECT id FROM paper_orders
                WHERE symbol = ? AND order_side = ? AND id > ?
                  AND (source = 'EXIT_SENTINEL_TP1' OR message LIKE '%TP1%')
                  AND status NOT IN ('CANCELLED', 'REJECTED', 'EXPIRED')
                LIMIT 1
                """,
                ("US.USAR", "BUY", entry_id),
            ).fetchone()
        self.assertIsNone(row)

    def test_branch_missing_entry_row_does_not_inherit_old_tp1(self):
        """Branch: broker-imported position with entry_row=None ignores historical TP1 exits."""
        self._insert_order(
            client_order_id="EXIT-HIST-TP1", order_id="ORD-H1", cycle_id="EXIT-H",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=6.935, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 20 shares at $6.92",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_cancelled_rejected_expired_tp1_ignored(self):
        """Branch: non-active TP1 orders after entry_id do not activate POST_TP1."""
        self._insert_order(
            client_order_id="ORD-BUY-C", order_id="ORD-BC", cycle_id="CYC-C",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
        )
        for bad_status in ("CANCELLED", "REJECTED", "EXPIRED"):
            self._insert_order(
                client_order_id=f"EXIT-TP1-{bad_status}", order_id=f"ORD-{bad_status}", cycle_id="EXIT-C",
                symbol="US.USAR", order_side="SELL", quantity=21,
                entry_price=8.06, status=bad_status, source="EXIT_SENTINEL_TP1",
                message="Position Exit [EXIT_SENTINEL_TP1]",
            )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_short_reentry_after_prior_tp1_holds_pre_tp1(self):
        """Branch (SHORT parity): prior BUY TP1 exit does not trigger Chandelier on new SHORT."""
        self._insert_order(
            client_order_id="ORD-OLD-SHORT", order_id="ORD-OS", cycle_id="CYC-OS",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=8.00, sl_price=8.40, tp_price=7.20,
        )
        self._insert_order(
            client_order_id="EXIT-OLD-SHORT-TP1", order_id="ORD-OST", cycle_id="EXIT-OS",
            symbol="US.USAR", order_side="BUY", quantity=10,
            entry_price=7.18, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Bought 10 shares at $7.18",
        )
        self._insert_order(
            client_order_id="ORD-NEW-SHORT", order_id="ORD-NS", cycle_id="CYC-NS",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=7.50, sl_price=7.80, tp_price=6.90,
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": -20, "cost_price": 7.50, "nominal_price": 7.55}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.55, "price": 7.55}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "SHORT"), "PRE_TP1")


if __name__ == "__main__":
    unittest.main()
