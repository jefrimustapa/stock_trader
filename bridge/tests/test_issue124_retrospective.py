"""
Unit, BVA, and API tests for Issue #124:
- paper_orders telemetry columns (estimated_fee, actual_fee, max_buying_power_snapshot, entry_slippage)
- session_retrospectives table & upsert
- build_session_retrospective (Gross/Net P&L, Fee Drag %, anomalies, DST/NY cutoff boundaries)
- /api/v1/agents/retrospectives endpoints
"""

import json
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from bridge.src.agent_pipeline import AgentPipeline
from bridge.src.config import BridgeConfig
from bridge.src.retrospective import (
    build_session_retrospective,
    compute_entry_slippage,
    compute_order_estimated_fee,
    compute_trade_holding_nights,
    compute_trade_interest_fee,
    validate_trade_date,
)
from bridge.src.security import authenticate_request


def _make_pipeline(tmp_path: Path) -> AgentPipeline:
    db_path = tmp_path / "agent_activity.sqlite"
    with patch.object(BridgeConfig, "SHARED_DATA_DIR", tmp_path):
        pipeline = AgentPipeline(db_path=db_path)
    return pipeline


class TestRetrospectiveHelpersBVA:
    def test_validate_trade_date(self):
        assert validate_trade_date("2026-12-18") == "2026-12-18"
        with pytest.raises(ValueError):
            validate_trade_date("2026-12-18T00:00:00Z")
        with pytest.raises(ValueError):
            validate_trade_date("not-a-date")
        with pytest.raises(ValueError):
            validate_trade_date("2026-13-01")
        with pytest.raises(ValueError):
            validate_trade_date("")

    def test_compute_entry_slippage_bva(self):
        assert compute_entry_slippage(11.12, 11.10) == 0.02
        assert compute_entry_slippage(11.08, 11.10) == -0.02
        assert compute_entry_slippage(11.10, 11.10) == 0.0
        assert compute_entry_slippage(0.0, 11.10) is None
        assert compute_entry_slippage(11.10, 0.0) is None
        assert compute_entry_slippage(-1.0, 11.10) is None
        assert compute_entry_slippage(None, 11.10) is None
        assert compute_entry_slippage(11.10, None) is None
        assert compute_entry_slippage(float("nan"), 11.10) is None

    def test_compute_order_estimated_fee_bva(self):
        assert compute_order_estimated_fee(0.0, 10, "BUY") is None
        assert compute_order_estimated_fee(10.0, 0, "BUY") is None
        assert compute_order_estimated_fee(-5.0, 1, "SELL") is None
        fee_buy = compute_order_estimated_fee(20.0, 1, "BUY")
        fee_sell = compute_order_estimated_fee(20.0, 1, "SELL")
        assert fee_buy is not None and fee_buy >= 0.99
        assert fee_sell is not None and fee_sell > fee_buy  # SEC + FINRA TAF on SELL

    def test_zero_trades_zero_cost_basis(self):
        record = build_session_retrospective(
            trade_date="2026-12-18",
            orders=[],
            closed_trades=[],
            cycles=[],
            default_max_buying_power=250.0,
            now_utc=datetime(2026, 12, 18, 21, 5, 0, tzinfo=timezone.utc),
        )
        assert record["trade_date"] == "2026-12-18"
        assert record["orders_count"] == 0
        assert record["gross_pnl"] == 0.0
        assert record["est_fees"] == 0.0
        assert record["net_pnl"] == 0.0
        assert record["fee_drag_pct"] == 0.0
        assert record["max_buying_power"] == 250.0
        assert record["summary"]["anomalies"] == []

    def test_cutoff_and_late_entry_boundaries_est(self):
        # EST is UTC-5 on 2026-12-18
        orders = [
            # 14:29:59 EST -> normal (no anomaly)
            {"order_id": "1", "symbol": "US.AAA", "order_side": "BUY", "quantity": 1, "entry_price": 20.0,
             "status": "FILLED", "created_at": "2026-12-18T19:29:59+00:00"},
            # 14:30:00 EST -> LATE_ENTRY
            {"order_id": "2", "symbol": "US.BBB", "order_side": "BUY", "quantity": 1, "entry_price": 20.0,
             "status": "FILLED", "created_at": "2026-12-18T19:30:00+00:00"},
            # 14:45:00 EST -> LATE_ENTRY (at exact boundary, not breach)
            {"order_id": "3", "symbol": "US.CCC", "order_side": "BUY", "quantity": 1, "entry_price": 20.0,
             "status": "FILLED", "created_at": "2026-12-18T19:45:00+00:00"},
            # 14:45:01 EST -> CUTOFF_BREACH
            {"order_id": "4", "symbol": "US.DDD", "order_side": "BUY", "quantity": 1, "entry_price": 20.0,
             "status": "FILLED", "created_at": "2026-12-18T19:45:01+00:00"},
            # 15:50:00 EST SELL -> CANCELLED_ORDER (not cutoff breach)
            {"order_id": "5", "symbol": "US.EEE", "order_side": "SELL", "quantity": 1, "entry_price": 20.0,
             "status": "CANCELLED", "created_at": "2026-12-18T20:50:00+00:00"},
        ]
        cycles = [
            {"cycle_id": "CYC-1", "status": "DISPATCH_FAILED", "dispatch_error": "No API key",
             "created_at": "2026-12-18T16:37:00+00:00"},
            {"cycle_id": "CYC-2", "status": "COMPLETED",
             "created_at": "2026-12-18T19:00:00+00:00"},
        ]
        record = build_session_retrospective(
            trade_date="2026-12-18",
            orders=orders,
            closed_trades=[],
            cycles=cycles,
            default_max_buying_power=250.0,
        )
        anomalies = record["summary"]["anomalies"]
        by_order = {(a["order_id"], a["type"]) for a in anomalies if a["order_id"]}
        assert ("1", "LATE_ENTRY") not in by_order
        assert ("1", "CUTOFF_BREACH") not in by_order
        assert ("2", "LATE_ENTRY") in by_order
        assert ("3", "LATE_ENTRY") in by_order
        assert ("4", "CUTOFF_BREACH") in by_order
        assert ("5", "CANCELLED_ORDER") in by_order
        assert ("5", "CUTOFF_BREACH") not in by_order
        assert any(a["type"] == "DISPATCH_FAILED" and a["cycle_id"] == "CYC-1" for a in anomalies)

    def test_dst_summer_ny_date_conversion(self):
        # EDT is UTC-4 on 2026-07-15: 2026-07-15T18:46:00Z == 14:46:00 EDT (CUTOFF_BREACH)
        orders = [
            {"order_id": "dst1", "symbol": "US.NVDA", "order_side": "BUY", "quantity": 1, "entry_price": 100.0,
             "status": "FILLED", "created_at": "2026-07-15T18:46:00+00:00"},
        ]
        record = build_session_retrospective(
            trade_date="2026-07-15",
            orders=orders,
            closed_trades=[],
            cycles=[],
            default_max_buying_power=1000.0,
        )
        assert record["orders_count"] == 1
        assert any(a["type"] == "CUTOFF_BREACH" for a in record["summary"]["anomalies"])

    def test_gross_net_fee_drag_and_per_ticker(self):
        orders = [
            {"order_id": "b1", "symbol": "US.SIND", "order_side": "BUY", "quantity": 4, "dealt_qty": 4,
             "entry_price": 11.39, "dealt_avg_price": 11.39, "market_price": 11.35,
             "status": "FILLED", "estimated_fee": 2.02, "max_buying_power_snapshot": 250.0,
             "created_at": "2026-12-18T19:07:06+00:00"},
            {"order_id": "s1", "symbol": "US.SIND", "order_side": "SELL", "quantity": 4, "dealt_qty": 4,
             "entry_price": 11.96, "dealt_avg_price": 11.96, "market_price": 11.96,
             "status": "FILLED", "estimated_fee": 1.03, "max_buying_power_snapshot": 250.0,
             "created_at": "2026-12-18T20:50:09+00:00"},
        ]
        closed_trades = [
            {"symbol": "US.SIND", "quantity": 4, "buy_price": 11.39, "sell_price": 11.96,
             "total_cost": 45.56, "total_proceeds": 47.84, "realized_pnl_usd": 2.28, "fees_usd": 3.05,
             "exit_date": "2026-12-18T20:50:09+00:00"},
        ]
        record = build_session_retrospective(
            trade_date="2026-12-18",
            orders=orders,
            closed_trades=closed_trades,
            cycles=[],
            default_max_buying_power=500.0,
        )
        assert record["max_buying_power"] == 250.0  # prefers order snapshot
        assert record["gross_pnl"] == 2.28
        assert record["est_fees"] == 3.05
        assert record["net_pnl"] == -0.77
        assert record["fee_drag_pct"] == round((3.05 / 45.56) * 100.0, 2)
        ticker = record["summary"]["per_ticker"][0]
        assert ticker["symbol"] == "US.SIND"
        assert ticker["avg_entry_slippage"] == 0.02
        assert "# Session Retrospective — 2026-12-18" in record["summary_md"]


class TestPipelineSchemaAndPersistence:
    def test_schema_columns_and_upsert(self, tmp_path: Path):
        pipeline = _make_pipeline(tmp_path)
        with sqlite3.connect(str(pipeline.db_path)) as conn:
            paper_cols = {r[1] for r in conn.execute("PRAGMA table_info(paper_orders)").fetchall()}
            assert {"estimated_fee", "actual_fee", "max_buying_power_snapshot", "entry_slippage"}.issubset(paper_cols)
            retro_cols = {r[1] for r in conn.execute("PRAGMA table_info(session_retrospectives)").fetchall()}
            assert {
                "trade_date", "max_buying_power", "orders_count",
                "gross_pnl", "est_fees", "net_pnl", "fee_drag_pct",
                "summary_json", "summary_md", "created_at",
            }.issubset(retro_cols)

        # Generate twice -> upsert keeps 1 row
        with patch.object(pipeline, "get_max_buying_power_limit", return_value=250.0):
            r1 = pipeline.generate_session_retrospective("2026-12-18")
            r2 = pipeline.generate_session_retrospective("2026-12-18")
        assert r1["trade_date"] == r2["trade_date"] == "2026-12-18"
        items = pipeline.list_session_retrospectives(limit=10)
        assert len(items) == 1
        detail = pipeline.get_session_retrospective("2026-12-18")
        assert detail is not None
        assert isinstance(detail["summary"], dict)
        assert detail["summary_md"].startswith("# Session Retrospective")

    def test_sync_broker_orders_persists_telemetry_and_import(self, tmp_path: Path):
        pipeline = _make_pipeline(tmp_path)
        # Seed an existing submitted BUY order with market_price=10.00
        with sqlite3.connect(str(pipeline.db_path)) as conn:
            conn.execute("""
                INSERT INTO paper_orders (
                    client_order_id, order_id, cycle_id, symbol, order_side,
                    quantity, entry_price, market_price, stop_loss_price, take_profit_price,
                    status, opend_status, message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                "CID-1", "ORD-1", "CYC-1", "US.TEST", "BUY",
                5, 10.0, 10.0, 9.0, 12.0,
                "SUBMITTED", "CONNECTED", "test", "2026-12-18T15:00:00+00:00",
            ))
            conn.commit()

        mock_client = MagicMock()
        mock_client.query_orders.return_value = [
            {
                "order_id": "ORD-1",
                "code": "US.TEST",
                "trd_side": "BUY",
                "qty": 5,
                "price": 10.0,
                "order_status": "FILLED_ALL",
                "dealt_qty": 5,
                "dealt_avg_price": 10.05,
                "create_time": "2026-12-18 10:00:00",
            },
            {
                "order_id": "ORD-IMP",
                "code": "US.IMP",
                "trd_side": "SELL",
                "qty": 2,
                "price": 50.0,
                "market_price": 50.10,
                "order_status": "FILLED_ALL",
                "dealt_qty": 2,
                "dealt_avg_price": 50.00,
                "actual_fee": 1.25,
                "create_time": "2026-12-18 11:00:00",
            },
            {
                "order_id": "ORD-BADFEE",
                "code": "US.BAD",
                "trd_side": "BUY",
                "qty": 1,
                "price": 20.0,
                "order_status": "FILLED_ALL",
                "dealt_qty": 1,
                "dealt_avg_price": 20.0,
                "actual_fee": "N/A",
                "create_time": "2026-12-18 11:05:00",
            },
            {
                "order_id": "ORD-NANFEE",
                "code": "US.NAN",
                "trd_side": "BUY",
                "qty": 1,
                "price": 20.0,
                "order_status": "FILLED_ALL",
                "dealt_qty": 1,
                "dealt_avg_price": 20.0,
                "actual_fee": float("nan"),
                "create_time": "2026-12-18 11:06:00",
            },
        ]
        mock_client.query_history_orders.return_value = []
        pipeline.moomoo_client = mock_client

        with patch.object(pipeline, "get_max_buying_power_limit", return_value=250.0):
            pipeline.sync_broker_orders()

        with sqlite3.connect(str(pipeline.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            updated = dict(conn.execute("SELECT * FROM paper_orders WHERE order_id = 'ORD-1'").fetchone())
            imported = dict(conn.execute("SELECT * FROM paper_orders WHERE order_id = 'ORD-IMP'").fetchone())
            bad_fee = dict(conn.execute("SELECT * FROM paper_orders WHERE order_id = 'ORD-BADFEE'").fetchone())
            nan_fee = dict(conn.execute("SELECT * FROM paper_orders WHERE order_id = 'ORD-NANFEE'").fetchone())

        assert updated["entry_slippage"] == 0.05
        assert updated["estimated_fee"] is not None and updated["estimated_fee"] >= 0.99
        assert updated["actual_fee"] is None

        assert imported["entry_slippage"] == -0.1
        assert imported["estimated_fee"] is not None and imported["estimated_fee"] >= 0.99
        assert imported["actual_fee"] == 1.25
        assert imported["max_buying_power_snapshot"] == 250.0
        assert bad_fee["actual_fee"] is None
        assert nan_fee["actual_fee"] is None


class TestRetrospectiveApiRoutes:
    def test_list_generate_detail_and_error_codes(self, tmp_path: Path):
        from bridge.src.main import app
        pipeline = _make_pipeline(tmp_path)
        app.dependency_overrides[authenticate_request] = lambda: "test-user"
        try:
            with patch("bridge.src.routes.agents.get_agent_pipeline", return_value=pipeline), \
                 patch.object(pipeline, "get_max_buying_power_limit", return_value=250.0):
                client = TestClient(app)
                # Empty list
                resp = client.get("/api/v1/agents/retrospectives")
                assert resp.status_code == 200
                assert resp.json()["retrospectives"] == []

                # 404 missing date
                resp = client.get("/api/v1/agents/retrospectives/2026-12-18")
                assert resp.status_code == 404

                # 400 invalid date (including explicit empty string)
                resp = client.get("/api/v1/agents/retrospectives/bad-date")
                assert resp.status_code == 400
                resp = client.post("/api/v1/agents/retrospectives/generate", json={"trade_date": "bad-date"})
                assert resp.status_code == 400
                resp = client.post("/api/v1/agents/retrospectives/generate", json={"trade_date": ""})
                assert resp.status_code == 400

                # Generate valid date
                resp = client.post("/api/v1/agents/retrospectives/generate", json={"trade_date": "2026-12-18"})
                assert resp.status_code == 200
                assert resp.json()["trade_date"] == "2026-12-18"

                # List & detail
                resp = client.get("/api/v1/agents/retrospectives")
                assert resp.status_code == 200
                assert resp.json()["total"] == 1

                resp = client.get("/api/v1/agents/retrospectives/2026-12-18")
                assert resp.status_code == 200
                assert resp.json()["trade_date"] == "2026-12-18"
                assert "summary" in resp.json()
                assert "summary_md" in resp.json()
        finally:
            app.dependency_overrides.clear()


class TestRetrospectiveInterestRule16BVA:
    def test_holding_nights_boundaries(self):
        # Same-day intraday in NY (UTC wraps midnight, NY stays same day 2026-12-18)
        assert compute_trade_holding_nights(
            "2026-12-18T14:45:00+00:00",  # 09:45 NY
            "2026-12-18T20:30:00+00:00",  # 15:30 NY
        ) == 0
        # Overnight 1 night in NY
        assert compute_trade_holding_nights(
            "2026-12-17T20:00:00+00:00",  # 15:00 NY Dec 17
            "2026-12-18T15:00:00+00:00",  # 10:00 NY Dec 18
        ) == 1
        # Overnight 5 nights
        assert compute_trade_holding_nights(
            "2026-12-13T16:00:00+00:00",
            "2026-12-18T16:00:00+00:00",
        ) == 5
        # Inverted dates clamp to 0
        assert compute_trade_holding_nights(
            "2026-12-19T16:00:00+00:00",
            "2026-12-18T16:00:00+00:00",
        ) == 0
        # Missing or malformed dates return 0
        assert compute_trade_holding_nights(None, "2026-12-18T16:00:00+00:00") == 0
        assert compute_trade_holding_nights("bad-date", "2026-12-18T16:00:00+00:00") == 0
        assert compute_trade_holding_nights("2026-12-17T16:00:00+00:00", "") == 0

    def test_trade_interest_fee_short_and_long(self):
        # Intraday SHORT -> 0
        assert compute_trade_interest_fee({
            "side": "SHORT",
            "total_cost": 10000.0,
            "entry_date": "2026-12-18T14:45:00+00:00",
            "exit_date": "2026-12-18T19:45:00+00:00",
        }) == {"margin_interest": 0.0, "short_interest": 0.0, "holding_nights": 0}

        # Overnight SHORT (1 night) using total_cost
        res_short_1 = compute_trade_interest_fee({
            "side": "SHORT",
            "total_cost": 10000.0,
            "entry_date": "2026-12-17T19:00:00+00:00",
            "exit_date": "2026-12-18T19:00:00+00:00",
        })
        assert res_short_1 == {"margin_interest": 0.0, "short_interest": 1.67, "holding_nights": 1}

        # Overnight SHORT (5 nights) fallback to sell_price * quantity when total_cost is None
        res_short_fb = compute_trade_interest_fee({
            "side": "SHORT",
            "total_cost": None,
            "sell_price": 200.0,
            "quantity": 60,
            "entry_date": "2026-12-13T19:00:00+00:00",
            "exit_date": "2026-12-18T19:00:00+00:00",
        })
        # 12000 * (0.06 / 360) * 5 = $10.00
        assert res_short_fb == {"margin_interest": 0.0, "short_interest": 10.0, "holding_nights": 5}

        # Overnight LONG without borrowed_amount -> $0.00 (cash trade)
        res_long_cash = compute_trade_interest_fee({
            "side": "LONG",
            "total_cost": 10000.0,
            "entry_date": "2026-12-17T19:00:00+00:00",
            "exit_date": "2026-12-18T19:00:00+00:00",
        })
        assert res_long_cash == {"margin_interest": 0.0, "short_interest": 0.0, "holding_nights": 1}

        # Overnight LONG with borrowed_amount -> 4.8%/yr
        res_long_margin = compute_trade_interest_fee({
            "side": "LONG",
            "total_cost": 10000.0,
            "borrowed_amount": 5000.0,
            "entry_date": "2026-12-12T19:00:00+00:00",
            "exit_date": "2026-12-18T19:00:00+00:00",
        })
        # 5000 * (0.048 / 360) * 6 = $4.00
        assert res_long_margin == {"margin_interest": 4.0, "short_interest": 0.0, "holding_nights": 6}

        # Malformed trade object & double-negative fallback
        assert compute_trade_interest_fee(None) == {"margin_interest": 0.0, "short_interest": 0.0, "holding_nights": 0}
        assert compute_trade_interest_fee({
            "side": "SHORT",
            "total_cost": None,
            "sell_price": -100.0,
            "quantity": -10,
            "entry_date": "2026-12-17T19:00:00+00:00",
            "exit_date": "2026-12-18T19:00:00+00:00",
        }) == {"margin_interest": 0.0, "short_interest": 0.0, "holding_nights": 1}

    def test_e2e_retrospective_mixed_trades_with_interest(self):
        closed_trades = [
            # 1) Intraday LONG (no interest)
            {
                "symbol": "US.AAA",
                "side": "LONG",
                "entry_date": "2026-12-18T14:45:00+00:00",
                "exit_date": "2026-12-18T19:00:00+00:00",
                "total_cost": 1000.0,
                "sell_price": 105.0,
                "quantity": 10,
                "realized_pnl_usd": 50.0,
                "fees_usd": 2.50,
            },
            # 2) Overnight SHORT (5 nights, fallback notional $12,000 -> $10.00 short interest)
            {
                "symbol": "US.BBB",
                "side": "SHORT",
                "entry_date": "2026-12-13T19:00:00+00:00",
                "exit_date": "2026-12-18T19:00:00+00:00",
                "total_cost": None,
                "sell_price": 200.0,
                "quantity": 60,
                "realized_pnl_usd": 100.0,
                "fees_usd": 4.00,
            },
            # 3) Overnight LONG with borrowed_amount=$5,000 (6 nights -> $4.00 margin interest)
            {
                "symbol": "US.CCC",
                "side": "LONG",
                "entry_date": "2026-12-12T19:00:00+00:00",
                "exit_date": "2026-12-18T19:00:00+00:00",
                "total_cost": 10000.0,
                "borrowed_amount": 5000.0,
                "sell_price": 102.0,
                "quantity": 100,
                "realized_pnl_usd": 200.0,
                "fees_usd": 3.50,
            },
        ]
        record = build_session_retrospective(
            trade_date="2026-12-18",
            orders=[],
            closed_trades=closed_trades,
            cycles=[],
            default_max_buying_power=25000.0,
        )
        summary = record["summary"]
        parsed_json = json.loads(record["summary_json"])
        assert record["gross_pnl"] == 350.0
        assert record["est_fees"] == 10.0
        assert record["net_pnl"] == 340.0
        for key in ("margin_interest", "short_interest", "total_interest_fees", "net_pnl_after_interest"):
            assert key not in record, f"{key} must stay in summary only, not top-level record"
        assert summary["margin_interest"] == 4.0
        assert summary["short_interest"] == 10.0
        assert summary["total_interest_fees"] == 14.0
        assert summary["net_pnl_after_interest"] == 326.0
        assert parsed_json["margin_interest"] == 4.0
        assert parsed_json["short_interest"] == 10.0
        assert parsed_json["total_interest_fees"] == 14.0
        assert parsed_json["net_pnl_after_interest"] == 326.0

        by_sym = {row["symbol"]: row for row in summary["per_ticker"]}
        assert by_sym["US.AAA"]["total_interest_fees"] == 0.0
        assert by_sym["US.BBB"]["short_interest"] == 10.0
        assert by_sym["US.BBB"]["net_pnl_after_interest"] == 86.0
        assert by_sym["US.CCC"]["margin_interest"] == 4.0
        assert by_sym["US.CCC"]["net_pnl_after_interest"] == 192.5

        md = record["summary_md"]
        assert "Margin Financing Interest (4.8%/yr) | $4.00" in md
        assert "Short Selling Interest (6.0%/yr) | $10.00" in md
        assert "Total Interest Fees | $14.00" in md
        assert "Net P&L After Interest | $+326.00" in md

    def test_dynamic_rate_labels_and_config_parsers(self):
        import logging
        from bridge.src.config import _parse_positive_env_float, _parse_positive_env_int
        cfg_logger = logging.getLogger("bridge.src.config")
        with patch.object(cfg_logger, "warning") as mock_warn:
            for bad_val in ("bad", "0", "-0.05", "nan", "inf", "-inf"):
                with patch.dict("os.environ", {"TEST_RATE": bad_val}, clear=False):
                    assert _parse_positive_env_float("TEST_RATE", 0.048) == 0.048
            for bad_dc in ("bad", "0", "-5", "3.5"):
                with patch.dict("os.environ", {"TEST_DC": bad_dc}, clear=False):
                    assert _parse_positive_env_int("TEST_DC", 360) == 360
            assert mock_warn.call_count == 10
        with patch.dict("os.environ", {"TEST_RATE": "0.055", "TEST_DC": "365"}, clear=False):
            assert _parse_positive_env_float("TEST_RATE", 0.048) == 0.055
            assert _parse_positive_env_int("TEST_DC", 360) == 365

        with patch.object(BridgeConfig, "MOOMOO_MARGIN_INTEREST_RATE", 0.0475), \
             patch.object(BridgeConfig, "MOOMOO_SHORT_INTEREST_RATE", 0.0725):
            record = build_session_retrospective(
                trade_date="2026-12-18",
                orders=[],
                closed_trades=[
                    {
                        "symbol": "US.DYN",
                        "side": "LONG",
                        "entry_date": "2026-12-17T19:00:00+00:00",
                        "exit_date": "2026-12-18T19:00:00+00:00",
                        "total_cost": 10000.0,
                        "borrowed_amount": 5000.0,
                        "sell_price": 100.0,
                        "quantity": 100,
                        "realized_pnl_usd": 10.0,
                        "fees_usd": 1.0,
                    }
                ],
                cycles=[],
            )
            assert record["summary"]["margin_interest_rate"] == 0.0475
            assert record["summary"]["short_interest_rate"] == 0.0725
            assert "Margin Financing Interest (4.75%/yr)" in record["summary_md"]
            assert "Short Selling Interest (7.25%/yr)" in record["summary_md"]

    def test_pipeline_borrowed_amount_fifo_propagation(self, tmp_path: Path = None):
        td_ctx = tempfile.TemporaryDirectory() if tmp_path is None else None
        work_dir = Path(td_ctx.name) if td_ctx is not None else tmp_path
        try:
            pipeline = _make_pipeline(work_dir)
            with pipeline._get_connection() as conn:
                # BUY 10 shares with $6,000 borrowed ($600/share) on Dec 12
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                        dealt_qty, entry_price, dealt_avg_price, stop_loss_price,
                        take_profit_price, status, opend_status, source,
                        borrowed_amount, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    "c-buy-1", "ORD-B1", "CYC-1", "US.MRG", "BUY", 10,
                    10, 1000.0, 1000.0, 950.0,
                    1100.0, "FILLED", "CONNECTED", "AGENT_PIPELINE",
                    6000.0, "2026-12-12T16:00:00+00:00",
                ))
                # SELL 5 shares (half lot -> $3,000 borrowed) on Dec 18 (6 nights -> 3000 * 0.048/360 * 6 = $2.40)
                conn.execute("""
                    INSERT INTO paper_orders (
                        client_order_id, order_id, cycle_id, symbol, order_side, quantity,
                        dealt_qty, entry_price, dealt_avg_price, stop_loss_price,
                        take_profit_price, status, opend_status, source,
                        borrowed_amount, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    "c-sell-1", "ORD-S1", "CYC-2", "US.MRG", "SELL", 5,
                    5, 1020.0, 1020.0, 950.0,
                    1100.0, "FILLED", "CONNECTED", "AGENT_PIPELINE",
                    None, "2026-12-18T16:00:00+00:00",
                ))
                conn.commit()
            rec = pipeline.generate_session_retrospective(trade_date="2026-12-18")
            assert rec["summary"]["margin_interest"] == 2.4
            assert rec["summary"]["total_interest_fees"] == 2.4
            assert "Margin Financing Interest (4.8%/yr) | $2.40" in rec["summary_md"]
        finally:
            if td_ctx is not None:
                td_ctx.cleanup()
