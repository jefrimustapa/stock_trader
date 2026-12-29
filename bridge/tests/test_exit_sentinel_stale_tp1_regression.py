"""
Regression, BVA, and branch tests for L4 Exit Sentinel stale TP1 lookup.

Ensures tp1_row in AgentPipeline.evaluate_exit_sentinel() only matches TP1 exits
within the current open position episode (ordered chronologically by created_at, id):
- Prior closed trade TP1 does NOT carry over to a new re-entry (US.USAR incident).
- Scale-in / add-on after a partial TP1 exit PRESERVES POST_TP1 state.
- Out-of-order BROKER_IMPORT entry with id > tp1_id still preserves POST_TP1.
- Opposite-side exit covers are never matched as entry_row.
- Missing entry_row (orphan broker position) never inherits old TP1 exits.
- LONG and SHORT parity both hold.
"""

import shutil
import tempfile
import unittest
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
        created_at: str = "2026-12-28T15:00:00+00:00",
        dealt_qty=None,
    ) -> int:
        with self.pipeline._get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, dealt_qty, entry_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, time_in_force, trading_mode,
                    source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, 'DAY', ?, ?, ?)
                """,
                (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, dealt_qty, entry_price, sl_price, tp_price, status,
                    message, trading_mode, source, created_at,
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

    def _run_sentinel(self, *, atrs=None, include_broker_import: bool = False):
        prev_val = getattr(self.pipeline, "include_broker_import_in_exit_sentinel", False)
        self.pipeline.include_broker_import_in_exit_sentinel = include_broker_import
        try:
            with patch.object(self.pipeline, "_is_day_eod_flatten_window", return_value=False), \
                 patch.object(self.pipeline, "execute_position_exit", return_value={"success": True}) as mock_exit:
                exits = self.pipeline.evaluate_exit_sentinel(atrs=atrs or {"US.USAR": 0.15})
        finally:
            self.pipeline.include_broker_import_in_exit_sentinel = prev_val
        return exits, mock_exit

    def test_e2e_us_usar_reentry_after_prior_tp1_holds_pre_tp1(self):
        """E2E Regression (US.USAR 2026-12-28 -> 2026-12-29): closed TP1 must not fire on re-entry."""
        self._insert_order(
            client_order_id="ORD-OLD-BUY", order_id="3358868", cycle_id="CYC-OLD",
            symbol="US.USAR", order_side="BUY", quantity=40,
            entry_price=6.402, sl_price=6.52, tp_price=6.91,
            created_at="2026-12-28T14:48:33+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-OLD-TP1", order_id="3359291", cycle_id="EXIT-20261228",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=6.935, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 20 shares at $6.92",
            created_at="2026-12-28T17:20:18+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-OLD-EOD", order_id="3359475", cycle_id="EXIT-20261228",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=6.765, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            message="Position Exit [EXIT_SENTINEL_DAY_TIME_EXIT]: Sold 20 shares at $6.76",
            created_at="2026-12-28T20:50:19+00:00",
        )
        self._insert_order(
            client_order_id="ORD-NEW-BUY", order_id="3360151", cycle_id="CYC-NEW",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:22+00:00",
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
        """Valid TP1 inside current open episode activates POST_TP1 Chandelier Trailing."""
        self._insert_order(
            client_order_id="ORD-BUY-2", order_id="ORD-B2", cycle_id="CYC-2",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:22+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-TP1-2", order_id="ORD-S2", cycle_id="EXIT-2",
            symbol="US.USAR", order_side="SELL", quantity=21,
            entry_price=8.06, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 21 shares at $8.06",
            created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 21, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_bva_scale_in_after_tp1_preserves_post_tp1_state(self):
        """Scale-in add-on BUY after partial TP1 MUST keep POST_TP1 (no double-TP1 / reset)."""
        self._insert_order(
            client_order_id="ORD-SCALE-1", order_id="ORD-SC1", cycle_id="CYC-SC1",
            symbol="US.USAR", order_side="BUY", quantity=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-SCALE-TP1", order_id="ORD-SCTP1", cycle_id="EXIT-SC",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 20 shares at $7.65",
            created_at="2026-12-29T15:10:00+00:00",
        )
        # Add-on BUY while still holding 20 shares (never flattened to 0)
        self._insert_order(
            client_order_id="ORD-SCALE-2", order_id="ORD-SC2", cycle_id="CYC-SC2",
            symbol="US.USAR", order_side="BUY", quantity=10,
            entry_price=7.70, sl_price=7.40, tp_price=8.30,
            created_at="2026-12-29T15:20:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 30, "cost_price": 7.23, "nominal_price": 7.20}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.20, "price": 7.20}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_bva_out_of_order_broker_import_preserves_tp1_state(self):
        """Out-of-order BROKER_IMPORT (id > tp1_id, mixed -05:00 NY vs +00:00 UTC) stays POST_TP1."""
        tp1_id = self._insert_order(
            client_order_id="EXIT-OO-TP1", order_id="ORD-OOT", cycle_id="EXIT-OO",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 20 shares at $7.65",
            created_at="2026-12-29T15:10:00+00:00",  # 10:10 NY
        )
        imported_entry_id = self._insert_order(
            client_order_id="BROKER-IMPORT-1", order_id="ORD-OOE", cycle_id="BROKER_IMPORT",
            symbol="US.USAR", order_side="BUY", quantity=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60, source="BROKER_IMPORT",
            created_at="2026-12-29T09:45:00-05:00",  # 14:45 UTC (earlier than 15:10 UTC)
        )
        self.assertGreater(imported_entry_id, tp1_id)

        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 20, "cost_price": 7.00, "nominal_price": 6.95}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 6.95, "price": 6.95}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15}, include_broker_import=True)

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_bva_mixed_ny_utc_offsets_select_latest_entry_and_reset_tp1(self):
        """Later NY-offset synced entry (10:05-05:00 == 15:05Z) beats earlier UTC TP1 (15:00Z)."""
        self._insert_order(
            client_order_id="ORD-TZ-OLD", order_id="ORD-TZ1", cycle_id="CYC-TZ1",
            symbol="US.USAR", order_side="BUY", quantity=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",  # 09:45 NY
        )
        self._insert_order(
            client_order_id="EXIT-TZ-TP1", order_id="ORD-TZ2", cycle_id="EXIT-TZ",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=7.60, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-29T14:55:00+00:00",  # 09:55 NY
        )
        self._insert_order(
            client_order_id="EXIT-TZ-CLOSE", order_id="ORD-TZ3", cycle_id="EXIT-TZ",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=7.50, source="EXIT_SENTINEL_CHANDELIER_TRAILING",
            message="Position Exit [EXIT_SENTINEL_CHANDELIER_TRAILING]",
            created_at="2026-12-29T15:00:00+00:00",  # 10:00 NY
        )
        # Re-entry synced with NY offset (10:05-05:00 == 15:05 UTC, AFTER 15:00 UTC close)
        self._insert_order(
            client_order_id="ORD-TZ-NEW", order_id="ORD-TZ4", cycle_id="CYC-TZ2",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T10:05:00-05:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_bva_partial_fill_cancelled_order_preserves_episode_net_qty(self):
        """Partial fill on a CANCELLED order uses dealt_qty so episode net_qty stays accurate."""
        self._insert_order(
            client_order_id="ORD-PF-BUY", order_id="ORD-PF1", cycle_id="CYC-PF",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=20,
            entry_price=7.00, sl_price=6.70, tp_price=7.60, status="CANCELLED",
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-PF-BUY2", order_id="ORD-PF2", cycle_id="CYC-PF2",
            symbol="US.USAR", order_side="BUY", quantity=10, dealt_qty=10,
            entry_price=7.10, sl_price=6.80, tp_price=7.70,
            created_at="2026-12-29T14:50:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-PF-TP1", order_id="ORD-PF3", cycle_id="EXIT-PF",
            symbol="US.USAR", order_side="SELL", quantity=15, dealt_qty=15,
            entry_price=7.70, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 15, "cost_price": 7.03, "nominal_price": 6.95}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 6.95, "price": 6.95}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_branch_long_to_short_flip_resets_tp1_state(self):
        """Flipping LONG -> SHORT resets ep_tp1 so prior LONG TP1 cannot fire on new SHORT."""
        self._insert_order(
            client_order_id="ORD-FL-1", order_id="ORD-FL1", cycle_id="CYC-FL1",
            symbol="US.USAR", order_side="BUY", quantity=20,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-FL-TP1", order_id="ORD-FL2", cycle_id="EXIT-FL",
            symbol="US.USAR", order_side="SELL", quantity=10,
            entry_price=7.60, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-29T15:00:00+00:00",
        )
        # Oversell flips LONG +10 -> SHORT -20
        self._insert_order(
            client_order_id="ORD-FL-SHORT", order_id="ORD-FL3", cycle_id="CYC-FL2",
            symbol="US.USAR", order_side="SELL", quantity=30,
            entry_price=7.50, sl_price=7.80, tp_price=6.90,
            created_at="2026-12-29T15:05:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": -20, "cost_price": 7.50, "nominal_price": 7.55}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.55, "price": 7.55}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "SHORT"), "PRE_TP1")

    def test_branch_short_scale_in_after_tp1_preserves_post_tp1_state(self):
        """SHORT parity: scale-in SELL after partial BUY TP1 keeps POST_TP1."""
        self._insert_order(
            client_order_id="ORD-SS-1", order_id="ORD-SS1", cycle_id="CYC-SS1",
            symbol="US.USAR", order_side="SELL", quantity=40,
            entry_price=8.00, sl_price=8.30, tp_price=7.40,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-SS-TP1", order_id="ORD-SS2", cycle_id="EXIT-SS",
            symbol="US.USAR", order_side="BUY", quantity=20,
            entry_price=7.35, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-29T15:00:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-SS-2", order_id="ORD-SS3", cycle_id="CYC-SS2",
            symbol="US.USAR", order_side="SELL", quantity=10,
            entry_price=7.30, sl_price=7.60, tp_price=6.70,
            created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": -30, "cost_price": 7.77, "nominal_price": 7.80}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.80, "price": 7.80}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "SHORT"), "POST_TP1")

    def test_branch_opposite_side_cover_not_matched_as_entry_row(self):
        """Prior SHORT's BUY cover (EXIT_SENTINEL_*) must not be treated as a LONG entry_row."""
        self._insert_order(
            client_order_id="ORD-SH-1", order_id="ORD-S1", cycle_id="CYC-S1",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=8.00, sl_price=8.30, tp_price=7.40,
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-SH-COVER", order_id="ORD-SC", cycle_id="EXIT-S",
            symbol="US.USAR", order_side="BUY", quantity=20,
            entry_price=7.40, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Bought 20 shares at $7.40",
            created_at="2026-12-28T16:00:00+00:00",
        )
        # New orphan LONG at broker with no local entry row
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_missing_entry_row_does_not_inherit_old_tp1(self):
        """Broker-imported position with entry_row=None ignores historical TP1 exits."""
        self._insert_order(
            client_order_id="EXIT-HIST-TP1", order_id="ORD-H1", cycle_id="EXIT-H",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=6.935, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Sold 20 shares at $6.92",
            created_at="2026-12-28T17:20:18+00:00",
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
        """Non-active TP1 orders inside an open episode do not activate POST_TP1."""
        self._insert_order(
            client_order_id="ORD-BUY-C", order_id="ORD-BC", cycle_id="CYC-C",
            symbol="US.USAR", order_side="BUY", quantity=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        for idx, bad_status in enumerate(("CANCELLED", "REJECTED", "EXPIRED")):
            self._insert_order(
                client_order_id=f"EXIT-TP1-{bad_status}", order_id=f"ORD-{bad_status}", cycle_id="EXIT-C",
                symbol="US.USAR", order_side="SELL", quantity=21,
                entry_price=8.06, status=bad_status, source="EXIT_SENTINEL_TP1",
                message="Position Exit [EXIT_SENTINEL_TP1]",
                created_at=f"2026-12-29T15:0{idx}:00+00:00",
            )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_cancelled_tp1_with_partial_fill_sets_post_tp1(self):
        """CANCELLED_PART mapped to CANCELLED with dealt_qty > 0 MUST still set POST_TP1."""
        self._insert_order(
            client_order_id="ORD-CP-BUY", order_id="ORD-CP1", cycle_id="CYC-CP",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-CP-TP1", order_id="ORD-CP2", cycle_id="EXIT-CP",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=10,
            entry_price=7.65, status="CANCELLED", source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 30, "cost_price": 7.00, "nominal_price": 6.95}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 6.95, "price": 6.95}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_branch_unfilled_pending_limit_entry_does_not_leak_old_tp1(self):
        """Unfilled SUBMITTED limit BUY (dealt_qty=0) must not block prior close from resetting TP1."""
        self._insert_order(
            client_order_id="ORD-UF-OLD", order_id="ORD-UF1", cycle_id="CYC-UF1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-UF-RESTING", order_id="ORD-UF2", cycle_id="CYC-UF2",
            symbol="US.USAR", order_side="BUY", quantity=10, dealt_qty=0,
            entry_price=6.90, sl_price=6.60, tp_price=7.50, status="SUBMITTED",
            created_at="2026-12-28T14:50:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-UF-TP1", order_id="ORD-UF3", cycle_id="EXIT-UF",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.60, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-28T15:10:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-UF-CLOSE", order_id="ORD-UF4", cycle_id="EXIT-UF",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.50, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            message="Position Exit [EXIT_SENTINEL_DAY_TIME_EXIT]",
            created_at="2026-12-28T20:50:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-UF-NEW", order_id="ORD-UF5", cycle_id="CYC-UF3",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_unrecorded_prehistory_shares_tp1_does_not_drop_post_tp1(self):
        """When TP1 sells 50% of live qty including unrecorded pre-history shares, POST_TP1 stays active."""
        self._insert_order(
            client_order_id="ORD-PH-BUY", order_id="ORD-PH1", cycle_id="CYC-PH",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",
        )
        # Live position was 60 (40 unrecorded pre-history + 20 recorded), so TP1 sold 30
        self._insert_order(
            client_order_id="EXIT-PH-TP1", order_id="ORD-PH2", cycle_id="EXIT-PH",
            symbol="US.USAR", order_side="SELL", quantity=30, dealt_qty=30,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 30, "cost_price": 7.00, "nominal_price": 6.95}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 6.95, "price": 6.95}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_branch_prehistory_tp1_then_eod_close_resets_for_reentry(self):
        """Pre-history shares -> TP1 -> EOD close MUST reset TP1 before next-day re-entry."""
        # Day 1: 40 unrecorded + BUY 20 -> TP1 SELL 30 -> EOD SELL 30
        self._insert_order(
            client_order_id="ORD-PR-B1", order_id="ORD-PR1", cycle_id="CYC-PR1",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-PR-TP1", order_id="ORD-PR2", cycle_id="EXIT-PR1",
            symbol="US.USAR", order_side="SELL", quantity=30, dealt_qty=30,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-28T17:20:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-PR-EOD", order_id="ORD-PR3", cycle_id="EXIT-PR1",
            symbol="US.USAR", order_side="SELL", quantity=30, dealt_qty=30,
            entry_price=7.50, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            message="Position Exit [EXIT_SENTINEL_DAY_TIME_EXIT]",
            created_at="2026-12-28T20:50:00+00:00",
        )
        # Day 2: new BUY 20 (smaller than pre-history gap)
        self._insert_order(
            client_order_id="ORD-PR-B2", order_id="ORD-PR4", cycle_id="CYC-PR2",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 20, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_malformed_created_at_tp1_sorts_before_valid_entry(self):
        """Old TP1 row with blank/malformed created_at sorts before valid dated orders."""
        self._insert_order(
            client_order_id="EXIT-BAD-TS", order_id="ORD-BT1", cycle_id="EXIT-BT",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=6.90, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="",
        )
        self._insert_order(
            client_order_id="ORD-GOOD-BUY", order_id="ORD-BT2", cycle_id="CYC-BT",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_full_close_message_mentioning_tp1_still_resets(self):
        """A full-close exit whose message mentions 'TP1' MUST still reset ep_tp1 and net_qty."""
        self._insert_order(
            client_order_id="ORD-FM-B1", order_id="ORD-FM1", cycle_id="CYC-FM1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-FM-TP1", order_id="ORD-FM2", cycle_id="EXIT-FM1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-28T17:20:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-FM-CLOSE", order_id="ORD-FM3", cycle_id="EXIT-FM1",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.50, source="AGENT_EARLY_EXIT",
            message="Post-TP1 climax exhaustion exit",
            created_at="2026-12-28T18:00:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-FM-B2", order_id="ORD-FM4", cycle_id="CYC-FM2",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_full_target_exit_resets_tp1_state(self):
        """EXIT_SENTINEL_FULL_TARGET resets ep_tp1 even with pre-history shares or TP1 in message."""
        self._insert_order(
            client_order_id="ORD-FT-B1", order_id="ORD-FT1", cycle_id="CYC-FT1",
            symbol="US.USAR", order_side="BUY", quantity=20, dealt_qty=20,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-FT-1", order_id="ORD-FT2", cycle_id="EXIT-FT1",
            symbol="US.USAR", order_side="SELL", quantity=10, dealt_qty=10,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]",
            created_at="2026-12-28T16:00:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-FT-2", order_id="ORD-FT3", cycle_id="EXIT-FT1",
            symbol="US.USAR", order_side="SELL", quantity=10, dealt_qty=10,
            entry_price=7.80, source="EXIT_SENTINEL_FULL_TARGET",
            message="Mode B full-target exit after TP1",
            created_at="2026-12-28T17:00:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-FT-B2", order_id="ORD-FT4", cycle_id="CYC-FT2",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_unfilled_pending_entry_excluded_from_entry_candidates(self):
        """A newer unfilled SUBMITTED/PENDING limit BUY (dealt_qty=0) must NOT replace live entry_row."""
        self._insert_order(
            client_order_id="ORD-UE-LIVE", order_id="ORD-UE1", cycle_id="CYC-UE1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60, source="AGENT_PIPELINE",
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-UE-RESTING-BROKER", order_id="ORD-UE2", cycle_id="BROKER_IMPORT",
            symbol="US.USAR", order_side="BUY", quantity=10, dealt_qty=0,
            entry_price=6.50, sl_price=6.00, tp_price=8.00, status="SUBMITTED", source="BROKER_IMPORT",
            created_at="2026-12-29T15:00:00+00:00",
        )
        # Live price drops to live entry_row SL ($6.70) — must still trigger STOP_LOSS (not skipped as BROKER_IMPORT)
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 40, "cost_price": 7.00, "nominal_price": 6.68}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 6.68, "price": 6.68}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_STOP_LOSS")

    def test_branch_naive_opend_timestamp_treated_as_ny_tz(self):
        """Naive timestamp '2026-12-29 10:05:00' is NY_TZ (15:05Z), after UTC close '15:00Z'."""
        self._insert_order(
            client_order_id="ORD-NV-1", order_id="ORD-NV1", cycle_id="CYC-NV1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-NV-TP1", order_id="ORD-NV2", cycle_id="EXIT-NV",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.60, source="EXIT_SENTINEL_TP1",
            created_at="2026-12-29T14:55:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-NV-CLOSE", order_id="ORD-NV3", cycle_id="EXIT-NV",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.50, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            created_at="2026-12-29T15:00:00+00:00",
        )
        # Naive OpenD timestamp: 10:05:00 NY == 15:05:00 UTC (AFTER 15:00:00 UTC close)
        self._insert_order(
            client_order_id="ORD-NV-NEW", order_id="ORD-NV4", cycle_id="CYC-NV2",
            symbol="US.USAR", order_side="BUY", quantity=42, dealt_qty=42,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29 10:05:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 42, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_non_tp1_source_mentioning_tp1_in_message_ignored(self):
        """A non-EXIT_SENTINEL_TP1 order whose message mentions 'TP1' must not arm POST_TP1."""
        self._insert_order(
            client_order_id="ORD-MSG-1", order_id="ORD-MS1", cycle_id="CYC-MS1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.565, sl_price=7.34, tp_price=8.05,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-MSG-2", order_id="ORD-MS2", cycle_id="BROKER_IMPORT",
            symbol="US.USAR", order_side="SELL", quantity=10, dealt_qty=10,
            entry_price=7.60, source="BROKER_IMPORT",
            message="Manual trim before TP1",
            created_at="2026-12-29T14:55:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 30, "cost_price": 7.565, "nominal_price": 7.535}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 7.535, "price": 7.535}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(exits, [])
        mock_exit.assert_not_called()
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "PRE_TP1")

    def test_branch_partial_manual_liquidation_after_tp1_preserves_post_tp1(self):
        """Partial MANUAL_LIQUIDATION after TP1 must NOT reset POST_TP1 while shares remain."""
        self._insert_order(
            client_order_id="ORD-ML-1", order_id="ORD-ML1", cycle_id="CYC-ML1",
            symbol="US.USAR", order_side="BUY", quantity=40, dealt_qty=40,
            entry_price=7.00, sl_price=6.70, tp_price=7.60,
            created_at="2026-12-29T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-ML-TP1", order_id="ORD-ML2", cycle_id="EXIT-ML",
            symbol="US.USAR", order_side="SELL", quantity=20, dealt_qty=20,
            entry_price=7.65, source="EXIT_SENTINEL_TP1",
            created_at="2026-12-29T15:00:00+00:00",
        )
        # User manually trims 5 of the remaining 20 shares
        self._insert_order(
            client_order_id="EXIT-ML-TRIM", order_id="ORD-ML3", cycle_id="EXIT-ML2",
            symbol="US.USAR", order_side="SELL", quantity=5, dealt_qty=5,
            entry_price=7.70, source="MANUAL_LIQUIDATION",
            created_at="2026-12-29T15:10:00+00:00",
        )
        self.mock_client._positions = [
            {"code": "US.USAR", "qty": 15, "cost_price": 7.00, "nominal_price": 6.95}
        ]
        self.mock_client._quotes = {"US.USAR": {"cur_price": 6.95, "price": 6.95}}

        exits, mock_exit = self._run_sentinel(atrs={"US.USAR": 0.15})

        self.assertEqual(len(exits), 1)
        self.assertEqual(mock_exit.call_args.kwargs["reason"], "EXIT_SENTINEL_CHANDELIER_TRAILING")
        self.assertEqual(self._get_watermark_phase("US.USAR", "LONG"), "POST_TP1")

    def test_branch_short_reentry_after_prior_tp1_holds_pre_tp1(self):
        """SHORT parity: prior closed SHORT's BUY TP1 exit does not fire on new SHORT."""
        self._insert_order(
            client_order_id="ORD-OLD-SHORT", order_id="ORD-OS", cycle_id="CYC-OS",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=8.00, sl_price=8.40, tp_price=7.20,
            created_at="2026-12-28T14:45:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-OLD-SHORT-TP1", order_id="ORD-OST", cycle_id="EXIT-OS",
            symbol="US.USAR", order_side="BUY", quantity=10,
            entry_price=7.18, source="EXIT_SENTINEL_TP1",
            message="Position Exit [EXIT_SENTINEL_TP1]: Bought 10 shares at $7.18",
            created_at="2026-12-28T16:00:00+00:00",
        )
        self._insert_order(
            client_order_id="EXIT-OLD-SHORT-EOD", order_id="ORD-OSE", cycle_id="EXIT-OS",
            symbol="US.USAR", order_side="BUY", quantity=10,
            entry_price=7.25, source="EXIT_SENTINEL_DAY_TIME_EXIT",
            message="Position Exit [EXIT_SENTINEL_DAY_TIME_EXIT]",
            created_at="2026-12-28T20:50:00+00:00",
        )
        self._insert_order(
            client_order_id="ORD-NEW-SHORT", order_id="ORD-NS", cycle_id="CYC-NS",
            symbol="US.USAR", order_side="SELL", quantity=20,
            entry_price=7.50, sl_price=7.80, tp_price=6.90,
            created_at="2026-12-29T14:45:00+00:00",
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
