"""
Read-only replay backtest engine and CLI runner (Phase 1).

Reads historical `paper_orders` or `pipeline_candidates` from a SQLite DB using
strict read-only URI mode (`?mode=ro`), replays Rule 6 entry windows and SL/TP/EOD
exits against cached historical K-line bars, and computes Gross vs Net P&L using
MoomooFeeModel and retrospective interest fee helpers.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sqlite3
import sys
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .backtest_cache import BacktestKlineCache, _normalize_interval, _parse_bar_timestamp_ny, _parse_finite_float
from .fee_model import MoomooFeeModel
from .trading_engine import compute_position_sizing
from .hard_rules import (
    DEFAULT_DAY_EOD_CUTOFF,
    DEFAULT_DAY_ENTRY_CUTOFF,
    DEFAULT_REGULAR_CLOSE,
    DEFAULT_REGULAR_OPEN,
)
from .retrospective import compute_trade_interest_fee, parse_iso_datetime, to_ny_date_str, validate_trade_date

logger = logging.getLogger(__name__)

NY_TZ = ZoneInfo("America/New_York")
DEFAULT_DAY_ENTRY_START = time(9, 45, 0)
CANCELLED_STATUSES = frozenset({"CANCELLED", "CANCELED", "FAILED", "REJECTED"})
FILLED_STATUSES = frozenset({"FILLED", "FILLED_ALL", "FILLED_PART", "PARTIAL_FILLED"})
PARTIAL_FILLED_STATUSES = frozenset({"FILLED_PART", "PARTIAL_FILLED"})
PLACEHOLDER_IDS = frozenset({"", "NONE", "N/A", "NULL", "PENDING", "UNKNOWN"})
EXIT_SOURCES = frozenset({"AGENT_EARLY_EXIT", "STOP_LOSS", "TAKE_PROFIT", "CHANDELIER_TRAILING"})
ALLOWED_SOURCES = ("orders", "candidates")
ALLOWED_MODES = ("ALL", "DAY", "SWING")


def max_allowed_ny_date(now: Optional[datetime] = None) -> str:
    """Return latest allowed NY trade date (YYYY-MM-DD).

    Allows today's NY date once US regular trading hours close (16:00:00 ET);
    otherwise returns yesterday's NY date.
    """
    ref = now if now is not None else datetime.now(NY_TZ)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=NY_TZ)
    now_ny = ref.astimezone(NY_TZ)
    if now_ny.time() >= DEFAULT_REGULAR_CLOSE:
        return now_ny.date().isoformat()
    return (now_ny.date() - timedelta(days=1)).isoformat()


def _parse_time_arg(value: Any, name: str) -> time:
    if isinstance(value, time) and not isinstance(value, datetime):
        if value.tzinfo is not None:
            raise ValueError(f"{name} must be naive NY time, got {value!r}")
        return value
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} must not be empty")
    parsed = time.fromisoformat(text)
    if parsed.tzinfo is not None:
        raise ValueError(f"{name} must be naive NY time, got {value!r}")
    return parsed


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return False


def _normalize_iso_z(raw: Any) -> Any:
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.endswith("z"):
            return f"{stripped[:-1]}Z"
    return raw


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    return parse_iso_datetime(_normalize_iso_z(raw))


def _to_ny_date(raw: Any) -> Optional[str]:
    return to_ny_date_str(_normalize_iso_z(raw))


def _is_same_or_sidecar(a: Path, b: Path) -> bool:
    for first, second in ((a, b), (b, a)):
        for suffix in ("", "-wal", "-shm", "-journal"):
            target = Path(f"{second}{suffix}")
            if first == target:
                return True
            if first.exists() and target.exists() and os.path.samefile(first, target):
                return True
    return False


def _assert_distinct_paths(
    db_path: Path | str,
    cache_db_path: Path | str,
    out_path: Optional[Path | str] = None,
) -> None:
    """Prevent cache DB or output file from colliding with the read-only source DB or its SQLite sidecars."""
    src = Path(db_path).resolve()
    cache = Path(cache_db_path).resolve()
    if _is_same_or_sidecar(cache, src):
        raise ValueError(f"cache_db ({cache}) must be distinct from read-only source db ({src}) and its sidecars")
    if out_path is not None:
        out = Path(out_path).resolve()
        if _is_same_or_sidecar(out, src):
            raise ValueError(f"output path ({out}) must be distinct from source db ({src}) and its sidecars")
        if _is_same_or_sidecar(out, cache):
            raise ValueError(f"output path ({out}) must be distinct from cache_db ({cache}) and its sidecars")


def _open_readonly(db_path: Path | str) -> sqlite3.Connection:
    resolved = Path(db_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Source database not found: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


@dataclass
class BacktestConfig:
    from_date: str
    to_date: str
    source: str = "orders"
    trading_mode: str = "ALL"
    interval: Optional[str] = "5m"
    entry_start: Optional[time] = None
    entry_cutoff: Optional[time] = None
    eod_cutoff: time = DEFAULT_DAY_EOD_CUTOFF
    min_rvol: Optional[float] = None
    max_rvol: Optional[float] = None
    min_price: Optional[float] = None
    min_volume: Optional[float] = None
    max_candidates_per_lane: Optional[int] = None
    sl_pct: float = 0.02
    tp_pct: float = 0.04
    slippage_bps: float = 0.0
    starting_equity: float = 10000.0
    mode_exit_enforcement_enabled: Optional[bool] = None
    allow_scale_in: Optional[bool] = None
    max_buying_power: Optional[float] = None
    scan_interval_seconds: Optional[int] = None
    defer_default_window_check: bool = False

    def __post_init__(self) -> None:
        self.from_date = validate_trade_date(self.from_date)
        self.to_date = validate_trade_date(self.to_date)
        if self.from_date > self.to_date:
            raise ValueError(f"from_date ({self.from_date}) must be <= to_date ({self.to_date})")
        max_ny_date = max_allowed_ny_date()
        if self.from_date > max_ny_date or self.to_date > max_ny_date:
            raise ValueError(
                f"Backtest dates must be completed NY trading dates (on or before {max_ny_date})"
            )

        self.source = str(self.source or "").strip().lower()
        if self.source not in ALLOWED_SOURCES:
            raise ValueError(f"Unsupported source '{self.source}'. Allowed: {ALLOWED_SOURCES}")

        self.trading_mode = str(self.trading_mode or "").strip().upper()
        if self.trading_mode not in ALLOWED_MODES:
            raise ValueError(f"Unsupported trading_mode '{self.trading_mode}'. Allowed: {ALLOWED_MODES}")

        if self.interval is None or not str(self.interval).strip():
            self.interval = None
        else:
            self.interval = _normalize_interval(self.interval)
        if self.trading_mode == "DAY" and self.interval == "day":
            raise ValueError(
                "interval='day' cannot be used with trading_mode='DAY' (no intraday post-entry bars)"
            )

        if self.entry_start is not None:
            self.entry_start = _parse_time_arg(self.entry_start, "entry_start")
        if self.entry_cutoff is not None:
            self.entry_cutoff = _parse_time_arg(self.entry_cutoff, "entry_cutoff")
        self.eod_cutoff = _parse_time_arg(self.eod_cutoff, "eod_cutoff")
        if self.entry_start is not None and self.entry_cutoff is not None and self.entry_start >= self.entry_cutoff:
            raise ValueError(f"entry_start ({self.entry_start}) must be < entry_cutoff ({self.entry_cutoff})")

        modes_to_check = ("DAY", "SWING") if self.trading_mode == "ALL" else (self.trading_mode,)
        for mode_name in modes_to_check:
            eff_start, eff_cutoff = self.effective_window(mode_name)
            defer_day = self.defer_default_window_check and mode_name == "DAY"
            if not defer_day and eff_start >= eff_cutoff:
                raise ValueError(
                    f"Effective {mode_name} entry window is inverted: start={eff_start} >= cutoff={eff_cutoff}"
                )
            if mode_name == "DAY":
                check_start = self.entry_start if defer_day else eff_start
                check_cutoff = self.entry_cutoff if defer_day else eff_cutoff
                if check_start is not None and self.eod_cutoff <= check_start:
                    raise ValueError(
                        f"eod_cutoff ({self.eod_cutoff}) must be > DAY entry_start ({check_start})"
                    )
                if check_cutoff is not None and check_cutoff > self.eod_cutoff:
                    raise ValueError(
                        f"DAY entry_cutoff ({check_cutoff}) must be <= eod_cutoff ({self.eod_cutoff})"
                    )

        if self.min_rvol is not None:
            val = _parse_finite_float(self.min_rvol)
            if val is None or val < 0.0:
                raise ValueError(f"min_rvol must be finite and >= 0, got {self.min_rvol!r}")
            self.min_rvol = val

        sl = _parse_finite_float(self.sl_pct)
        if sl is None or sl <= 0.0 or sl >= 1.0:
            raise ValueError(f"sl_pct must be finite and in (0, 1), got {self.sl_pct!r}")
        self.sl_pct = sl

        tp = _parse_finite_float(self.tp_pct)
        if tp is None or tp <= 0.0 or tp >= 1.0:
            raise ValueError(f"tp_pct must be finite and in (0, 1), got {self.tp_pct!r}")
        self.tp_pct = tp

        bps = _parse_finite_float(self.slippage_bps)
        if bps is None or bps < 0.0 or bps >= 10000.0:
            raise ValueError(f"slippage_bps must be finite and in [0, 10000), got {self.slippage_bps!r}")
        self.slippage_bps = bps

        eq = _parse_finite_float(self.starting_equity)
        if eq is None or eq <= 0.0:
            raise ValueError(f"starting_equity must be finite and > 0, got {self.starting_equity!r}")
        self.starting_equity = eq

        if self.mode_exit_enforcement_enabled is not None and not isinstance(self.mode_exit_enforcement_enabled, bool):
            raise ValueError(
                f"mode_exit_enforcement_enabled must be a bool or None, got {self.mode_exit_enforcement_enabled!r}"
            )
        if self.allow_scale_in is not None and not isinstance(self.allow_scale_in, bool):
            raise ValueError(
                f"allow_scale_in must be a bool or None, got {self.allow_scale_in!r}"
            )
        if self.max_buying_power is not None:
            if isinstance(self.max_buying_power, bool):
                raise ValueError(f"max_buying_power must not be a bool, got {self.max_buying_power!r}")
            bp = _parse_finite_float(self.max_buying_power)
            if bp is None or bp < 50.0 or bp > 100_000_000.0:
                raise ValueError(
                    f"max_buying_power must be finite and in [50, 100000000], got {self.max_buying_power!r}"
                )
            self.max_buying_power = bp
        if self.scan_interval_seconds is not None:
            if (
                isinstance(self.scan_interval_seconds, bool)
                or not isinstance(self.scan_interval_seconds, int)
                or self.scan_interval_seconds < 60
                or self.scan_interval_seconds > 3600
            ):
                raise ValueError(
                    f"scan_interval_seconds must be an integer in [60, 3600], got {self.scan_interval_seconds!r}"
                )
        if self.max_rvol is not None:
            if isinstance(self.max_rvol, bool):
                raise ValueError(f"max_rvol must not be a bool, got {self.max_rvol!r}")
            mr = _parse_finite_float(self.max_rvol)
            if mr is None or mr < 0.1 or mr > 100.0:
                raise ValueError(f"max_rvol must be finite and in [0.1, 100.0], got {self.max_rvol!r}")
            self.max_rvol = mr
        if self.min_rvol is not None and self.max_rvol is not None and self.min_rvol > self.max_rvol:
            raise ValueError(
                f"min_rvol ({self.min_rvol}) must be <= max_rvol ({self.max_rvol})"
            )
        if self.min_price is not None:
            if isinstance(self.min_price, bool):
                raise ValueError(f"min_price must not be a bool, got {self.min_price!r}")
            mp = _parse_finite_float(self.min_price)
            if mp is None or mp < 5.0 or mp > 10_000.0:
                raise ValueError(f"min_price must be finite and in [5.0, 10000.0], got {self.min_price!r}")
            self.min_price = mp
        if self.min_volume is not None:
            if isinstance(self.min_volume, bool):
                raise ValueError(f"min_volume must not be a bool, got {self.min_volume!r}")
            mv = _parse_finite_float(self.min_volume)
            if mv is None or mv < 50_000.0 or mv > 1_000_000_000.0:
                raise ValueError(
                    f"min_volume must be finite and in [50000, 1000000000], got {self.min_volume!r}"
                )
            self.min_volume = mv
        if self.max_candidates_per_lane is not None:
            if (
                isinstance(self.max_candidates_per_lane, bool)
                or not isinstance(self.max_candidates_per_lane, int)
                or self.max_candidates_per_lane < 1
                or self.max_candidates_per_lane > 20
            ):
                raise ValueError(
                    f"max_candidates_per_lane must be an integer in [1, 20], got {self.max_candidates_per_lane!r}"
                )

    def effective_window(self, mode: str) -> Tuple[time, time]:
        if mode == "SWING":
            start = self.entry_start if self.entry_start is not None else DEFAULT_REGULAR_OPEN
            cutoff = self.entry_cutoff if self.entry_cutoff is not None else DEFAULT_REGULAR_CLOSE
            return start, cutoff
        start = self.entry_start if self.entry_start is not None else DEFAULT_DAY_ENTRY_START
        cutoff = self.entry_cutoff if self.entry_cutoff is not None else DEFAULT_DAY_ENTRY_CUTOFF
        return start, cutoff


@dataclass
class BacktestResult:
    meta: Dict[str, Any]
    summary: Dict[str, Any]
    cache: Dict[str, Any]
    equity_curve: List[Dict[str, Any]]
    trades: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "meta": self.meta,
            "summary": self.summary,
            "cache": self.cache,
            "equity_curve": self.equity_curve,
            "trades": self.trades,
        }


def _compute_roundtrip_fees(entry_price: float, exit_price: float, quantity: int, position_side: str) -> float:
    """Compute realistic per-leg Moomoo fees respecting LONG vs SHORT leg ordering."""
    if quantity <= 0 or entry_price <= 0.0 or exit_price <= 0.0:
        return 0.0
    if position_side == "SHORT":
        entry_leg = MoomooFeeModel.calculate_order_fee(price=entry_price, quantity=quantity, side="SELL")
        exit_leg = MoomooFeeModel.calculate_order_fee(price=exit_price, quantity=quantity, side="BUY")
    else:
        entry_leg = MoomooFeeModel.calculate_order_fee(price=entry_price, quantity=quantity, side="BUY")
        exit_leg = MoomooFeeModel.calculate_order_fee(price=exit_price, quantity=quantity, side="SELL")
    return round(float(entry_leg.get("total_fee", 0.0)) + float(exit_leg.get("total_fee", 0.0)), 2)


def _apply_slippage(price: float, slippage_bps: float, is_buy: bool) -> float:
    if price <= 0.0 or not math.isfinite(price):
        raise ValueError(f"Cannot apply slippage to non-positive/non-finite price: {price!r}")
    factor = max(0.0, slippage_bps) / 10000.0
    adjusted = round(price * (1.0 + factor) if is_buy else price * (1.0 - factor), 4)
    if adjusted <= 0.0:
        raise ValueError(f"Slippage {slippage_bps} bps produced non-positive fill price {adjusted}")
    return adjusted


def _load_records(db_path: Path | str, cfg: BacktestConfig) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    conn = _open_readonly(db_path)
    try:
        if cfg.source == "orders":
            return _load_order_records(conn, cfg)
        return _load_candidate_records(conn, cfg)
    finally:
        conn.close()


def _is_exit_order_row(item: Dict[str, Any]) -> bool:
    cycle_id = str(item.get("cycle_id") or "").strip().upper()
    order_id = str(item.get("order_id") or "").strip().upper()
    client_order_id = str(item.get("client_order_id") or "").strip().upper()
    source_str = str(item.get("source") or "").strip().upper()
    if (
        cycle_id.startswith("EXIT-")
        or order_id.startswith("ORD-EXIT-")
        or client_order_id.startswith("EXIT-")
        or source_str.startswith("EXIT_")
        or source_str in EXIT_SOURCES
    ):
        return True
    side_raw = str(item.get("order_side") or "").strip().upper()
    # In paper_orders, plain SELL/BUY_TO_COVER/COVER rows are position exits; short entries use SHORT / SELL_SHORT.
    if side_raw in ("SELL", "BUY_TO_COVER", "COVER"):
        return True
    return False


def _order_ref_id(item: Dict[str, Any]) -> str:
    oid = str(item.get("order_id") or "").strip()
    if oid.upper() not in PLACEHOLDER_IDS:
        return oid
    cid = str(item.get("client_order_id") or "").strip()
    if cid.upper() not in PLACEHOLDER_IDS:
        return cid
    return f"row-{item['id']}"


def _order_dedup_key(item: Dict[str, Any]) -> str:
    oid = str(item.get("order_id") or "").strip()
    if oid.upper() not in PLACEHOLDER_IDS:
        return f"oid:{oid}"
    cid = str(item.get("client_order_id") or "").strip()
    if cid.upper() not in PLACEHOLDER_IDS:
        return f"cid:{cid}"
    return f"row:{item['id']}"


def _load_order_records(conn: sqlite3.Connection, cfg: BacktestConfig) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    rows = conn.execute(
        """
        SELECT id, client_order_id, order_id, cycle_id, symbol, order_side, quantity,
               entry_price, stop_loss_price, take_profit_price, status, source, created_at,
               trading_mode, market_price, dealt_qty, dealt_avg_price, borrowed_amount
        FROM paper_orders
        ORDER BY id ASC
        """
    ).fetchall()

    dedup: Dict[str, Dict[str, Any]] = {}
    excluded_exit_rows = 0
    for row in rows:
        item = dict(row)
        ny_date = _to_ny_date(item.get("created_at"))
        if not ny_date or ny_date < cfg.from_date or ny_date > cfg.to_date:
            continue
        if _is_exit_order_row(item):
            excluded_exit_rows += 1
            continue
        item["_ny_date"] = ny_date
        key = _order_dedup_key(item)
        existing = dedup.get(key)
        if existing is None:
            dedup[key] = item
        else:
            def _rank(row_dict: Dict[str, Any]) -> Tuple[int, float, int, int]:
                st = str(row_dict.get("status") or "").strip().upper()
                dq = _parse_finite_float(row_dict.get("dealt_qty"), 0.0) or 0.0
                px = _parse_finite_float(row_dict.get("dealt_avg_price"), 0.0) or 0.0
                rid = int(row_dict.get("id") or 0)
                return (1 if st in FILLED_STATUSES else 0, dq, 1 if px > 0.0 else 0, rid)

            if _rank(item) > _rank(existing):
                dedup[key] = item

    records: List[Dict[str, Any]] = []
    for item in dedup.values():
        side_raw = str(item.get("order_side") or "").strip().upper()
        if side_raw in ("SHORT", "SELL_SHORT"):
            pos_side = "SHORT"
            unknown_side = False
        elif side_raw == "BUY":
            pos_side = "LONG"
            unknown_side = False
        else:
            pos_side = "LONG"
            unknown_side = True
        mode = str(item.get("trading_mode") or "DAY").strip().upper()
        if mode not in ("DAY", "SWING"):
            mode = "DAY"
        status_str = "UNKNOWN_SIDE" if unknown_side else str(item.get("status") or "").strip().upper()
        dealt_qty_raw = item.get("dealt_qty")
        qty_dealt = _parse_finite_float(dealt_qty_raw)
        qty_ord = _parse_finite_float(item.get("quantity"), 0.0) or 0.0
        if status_str in FILLED_STATUSES:
            if qty_dealt is not None and qty_dealt > 0.0:
                qty = int(qty_dealt)
            elif dealt_qty_raw is None and status_str not in PARTIAL_FILLED_STATUSES:
                qty = int(qty_ord)
            else:
                qty = 0
        else:
            qty = 0

        entry_px = _parse_finite_float(item.get("dealt_avg_price"))
        if entry_px is None or entry_px <= 0.0:
            entry_px = _parse_finite_float(item.get("entry_price"))
        if entry_px is None or entry_px <= 0.0:
            entry_px = _parse_finite_float(item.get("market_price"))

        records.append(
            {
                "ref_id": _order_ref_id(item),
                "cycle_id": str(item.get("cycle_id") or ""),
                "symbol": str(item.get("symbol") or "").strip().upper(),
                "position_side": pos_side,
                "trading_mode": mode,
                "status": status_str,
                "created_at": item.get("created_at"),
                "ny_date": item["_ny_date"],
                "quantity": qty,
                "entry_price": entry_px,
                "stop_loss_price": _parse_finite_float(item.get("stop_loss_price")),
                "take_profit_price": _parse_finite_float(item.get("take_profit_price")),
                "borrowed_amount": _parse_finite_float(item.get("borrowed_amount"), 0.0) or 0.0,
                "rvol_15m": None,
            }
        )
    return records, {"excluded_exit_rows": excluded_exit_rows, "excluded_monitoring_rows": 0}


def _load_candidate_records(conn: sqlite3.Connection, cfg: BacktestConfig) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    rows = conn.execute(
        """
        SELECT id, cycle_id, symbol, flow_type, candidate_json, status, created_at
        FROM pipeline_candidates
        ORDER BY id ASC
        """
    ).fetchall()

    records: List[Dict[str, Any]] = []
    excluded_monitoring_rows = 0
    for row in rows:
        item = dict(row)
        ny_date = _to_ny_date(item.get("created_at"))
        if not ny_date or ny_date < cfg.from_date or ny_date > cfg.to_date:
            continue

        raw_json = item.get("candidate_json") or "{}"
        malformed = False
        try:
            payload = json.loads(raw_json)
            if not isinstance(payload, dict):
                payload = {}
                malformed = True
        except (ValueError, TypeError):
            logger.warning("Malformed candidate_json for pipeline_candidates.id=%s", item.get("id"))
            payload = {}
            malformed = True

        flow = str(item.get("flow_type") or payload.get("flow_type") or "BUY").strip().upper()
        # In agent_pipeline.py, flow_type == "SELL" and is_monitoring_only mark already-held exits, not SHORT entries.
        eff_allow_scale_in = (
            cfg.allow_scale_in if cfg.allow_scale_in is not None else _as_bool(payload.get("allow_scale_in"))
        )
        is_monitoring = (
            flow == "SELL"
            or _as_bool(payload.get("is_monitoring_only"))
            or (_as_bool(payload.get("is_held")) and not eff_allow_scale_in)
        )
        if not malformed and is_monitoring:
            excluded_monitoring_rows += 1
            continue

        if flow in ("SHORT", "SELL_SHORT"):
            pos_side = "SHORT"
            unknown_flow = False
        elif flow == "BUY":
            pos_side = "LONG"
            unknown_flow = False
        else:
            pos_side = "LONG"
            unknown_flow = True
        mode = str(payload.get("trading_mode") or "DAY").strip().upper()
        if mode not in ("DAY", "SWING"):
            mode = "DAY"
        entry_px = _parse_finite_float(payload.get("price"))
        rvol = _parse_finite_float(payload.get("rvol_15m"))

        rec_status = (
            "MALFORMED_JSON"
            if malformed
            else ("UNKNOWN_FLOW" if unknown_flow else str(item.get("status") or "").strip().upper())
        )
        # Dynamic Rule 1 + resolve_position_limits sizing for candidates (no hardcoded default_quantity).
        eff_equity = (
            min(float(cfg.starting_equity), float(cfg.max_buying_power))
            if cfg.max_buying_power is not None and float(cfg.max_buying_power) > 0
            else float(cfg.starting_equity)
        )
        cand_qty = 0
        cand_sizing_reason = "INVALID_PRICE"
        is_terminal_err = rec_status in CANCELLED_STATUSES or rec_status in ("MALFORMED_JSON", "UNKNOWN_FLOW", "UNKNOWN_SIDE")
        if not is_terminal_err and entry_px is not None and float(entry_px) > 0:
            cand_sl = float(entry_px) * (1.0 + cfg.sl_pct if pos_side == "SHORT" else 1.0 - cfg.sl_pct)
            sizing_res = compute_position_sizing(float(entry_px), cand_sl, eff_equity, eff_equity)
            cand_qty = int(sizing_res.get("qty") or 0)
            cand_sizing_reason = str(sizing_res.get("reason") or "RULE1_ZERO_QTY")
        records.append(
            {
                "ref_id": f"cand-{item.get('id')}",
                "cycle_id": str(item.get("cycle_id") or ""),
                "symbol": str(item.get("symbol") or payload.get("symbol") or "").strip().upper(),
                "position_side": pos_side,
                "trading_mode": mode,
                "status": rec_status if (is_terminal_err or cand_qty > 0) else f"FILTERED_OUT:{cand_sizing_reason}",
                "created_at": item.get("created_at"),
                "ny_date": ny_date,
                "quantity": cand_qty if cand_qty > 0 else 0,
                "entry_price": entry_px,
                "stop_loss_price": None,
                "take_profit_price": None,
                "borrowed_amount": 0.0,
                "rvol_15m": rvol,
            }
        )
    return records, {"excluded_exit_rows": 0, "excluded_monitoring_rows": excluded_monitoring_rows}


def _resolve_sl_tp(rec: Dict[str, Any], entry_fill: float, cfg: BacktestConfig) -> Tuple[float, float]:
    pos_side = rec["position_side"]
    sl_raw = rec.get("stop_loss_price")
    tp_raw = rec.get("take_profit_price")

    if sl_raw is not None and sl_raw > 0.0:
        if (pos_side == "LONG" and sl_raw < entry_fill) or (pos_side == "SHORT" and sl_raw > entry_fill):
            sl_price = round(sl_raw, 4)
        else:
            sl_price = round(entry_fill * (1.0 - cfg.sl_pct if pos_side == "LONG" else 1.0 + cfg.sl_pct), 4)
    else:
        sl_price = round(entry_fill * (1.0 - cfg.sl_pct if pos_side == "LONG" else 1.0 + cfg.sl_pct), 4)

    if tp_raw is not None and tp_raw > 0.0:
        if (pos_side == "LONG" and tp_raw > entry_fill) or (pos_side == "SHORT" and tp_raw < entry_fill):
            tp_price = round(tp_raw, 4)
        else:
            tp_price = round(entry_fill * (1.0 + cfg.tp_pct if pos_side == "LONG" else 1.0 - cfg.tp_pct), 4)
    else:
        tp_price = round(entry_fill * (1.0 + cfg.tp_pct if pos_side == "LONG" else 1.0 - cfg.tp_pct), 4)

    if sl_price <= 0.0 or tp_price <= 0.0:
        raise ValueError(f"Resolved SL/TP must be positive, got sl={sl_price}, tp={tp_price}")
    return sl_price, tp_price


def _check_entry_eligibility(
    rec: Dict[str, Any],
    cfg: BacktestConfig,
) -> Tuple[Optional[str], Optional[Tuple[datetime, float, float, float]]]:
    """Evaluate all deterministic entry filters before touching K-line cache or OpenD quota."""
    if isinstance(rec["status"], str) and rec["status"].startswith("FILTERED_OUT:"):
        return rec["status"], None

    if rec["status"] in CANCELLED_STATUSES or rec["status"] in ("MALFORMED_JSON", "UNKNOWN_FLOW", "UNKNOWN_SIDE"):
        return f"FILTERED_OUT:{rec['status']}", None

    if cfg.source == "orders" and rec["status"] not in FILLED_STATUSES:
        return "FILTERED_OUT:UNFILLED", None

    if cfg.trading_mode != "ALL" and rec["trading_mode"] != cfg.trading_mode:
        return "FILTERED_OUT:MODE_MISMATCH", None

    if cfg.interval == "day" and rec["trading_mode"] == "DAY":
        return "FILTERED_OUT:DAILY_BARS_UNSUPPORTED_FOR_DAY", None

    if not rec["symbol"]:
        return "FILTERED_OUT:EMPTY_SYMBOL", None

    entry_dt_utc = _parse_iso_utc(rec["created_at"])
    if entry_dt_utc is None:
        return "FILTERED_OUT:INVALID_TIMESTAMP", None
    entry_dt_ny = entry_dt_utc.astimezone(NY_TZ)

    win_start, win_cutoff = cfg.effective_window(rec["trading_mode"])
    entry_tod = entry_dt_ny.timetz().replace(tzinfo=None)
    if entry_tod < win_start or entry_tod >= win_cutoff:
        return "FILTERED_OUT:OUTSIDE_RULE6_WINDOW", None

    if cfg.min_rvol is not None:
        rvol_val = rec.get("rvol_15m")
        if rvol_val is None:
            return "FILTERED_OUT:MISSING_RVOL", None
        if rvol_val < cfg.min_rvol:
            return "FILTERED_OUT:LOW_RVOL", None

    raw_entry = _parse_finite_float(rec.get("entry_price"))
    qty = rec.get("quantity", 0)
    if raw_entry is None or raw_entry <= 0.0 or qty <= 0:
        return "FILTERED_OUT:INVALID_PRICE_OR_QTY", None

    is_long = rec["position_side"] == "LONG"
    try:
        entry_fill = _apply_slippage(raw_entry, cfg.slippage_bps, is_buy=is_long)
    except ValueError:
        return "FILTERED_OUT:INVALID_FILL_PRICE", None
    try:
        sl_price, tp_price = _resolve_sl_tp(rec, entry_fill, cfg)
    except ValueError:
        return "FILTERED_OUT:INVALID_SL_TP", None

    return None, (entry_dt_ny, entry_fill, sl_price, tp_price)


def _simulate_single_trade(
    rec: Dict[str, Any],
    bars: List[Dict[str, Any]],
    cfg: BacktestConfig,
) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "ref_id": rec["ref_id"],
        "cycle_id": rec["cycle_id"],
        "symbol": rec["symbol"],
        "position_side": rec["position_side"],
        "trading_mode": rec["trading_mode"],
        "ny_date": rec["ny_date"],
        "entry_time": rec["created_at"],
        "exit_time": None,
        "quantity": rec["quantity"],
        "entry_price": rec["entry_price"],
        "exit_price": None,
        "sl_price": None,
        "tp_price": None,
        "exit_reason": None,
        "mfe": 0.0,
        "mae": 0.0,
        "gross_pnl": 0.0,
        "est_fees": 0.0,
        "interest_fee": 0.0,
        "holding_nights": 0,
        "net_pnl": 0.0,
    }

    skip_reason, precomputed = _check_entry_eligibility(rec, cfg)
    if skip_reason is not None or precomputed is None:
        base["exit_reason"] = skip_reason or "FILTERED_OUT:UNKNOWN"
        return base

    entry_dt_ny, entry_fill, sl_price, tp_price = precomputed
    qty = int(rec["quantity"])
    is_long = rec["position_side"] == "LONG"
    base["entry_price"] = entry_fill
    base["sl_price"] = sl_price
    base["tp_price"] = tp_price

    enforce_mode_exit = (
        True if cfg.mode_exit_enforcement_enabled is None else bool(cfg.mode_exit_enforcement_enabled)
    )
    # Intraday bars are open-time keyed so bar_dt >= entry_dt_ny includes the entry bar.
    # For daily bars, exclude the entry day's full OHLC bar (it contains pre-entry price action).
    eligible_bars: List[Tuple[datetime, Dict[str, Any]]] = []
    is_daily = cfg.interval == "day"
    for bar in bars:
        bar_dt = _parse_bar_timestamp_ny(bar.get("time"), is_daily=is_daily)
        if bar_dt is None:
            continue
        if cfg.interval == "day":
            if bar_dt.date() <= entry_dt_ny.date():
                continue
        elif bar_dt < entry_dt_ny:
            continue
        if enforce_mode_exit and rec["trading_mode"] == "DAY" and bar_dt.strftime("%Y-%m-%d") != rec["ny_date"]:
            continue
        eligible_bars.append((bar_dt, bar))

    if not eligible_bars:
        base["exit_reason"] = "NO_DATA"
        return base

    raw_exit: Optional[float] = None
    exit_dt_ny: Optional[datetime] = None
    exit_reason: Optional[str] = None
    mfe = 0.0
    mae = 0.0

    for bar_dt, bar in eligible_bars:
        bar_open = float(bar["open"])
        bar_high = float(bar["high"])
        bar_low = float(bar["low"])

        # Evaluate DAY EOD cutoff at bar_open BEFORE updating MFE/MAE or checking SL/TP,
        # so price action occurring after eod_cutoff cannot leak into the exit.
        if enforce_mode_exit and rec["trading_mode"] == "DAY" and cfg.interval != "day":
            bar_tod = bar_dt.timetz().replace(tzinfo=None)
            if bar_tod >= cfg.eod_cutoff:
                raw_exit, exit_dt_ny, exit_reason = bar_open, bar_dt, "EOD_CUTOFF"
                break

        if is_long:
            mfe = max(mfe, bar_high - entry_fill)
            mae = min(mae, bar_low - entry_fill)
            # Pessimistic SL-first precedence with gap-through open fill.
            if bar_low <= sl_price:
                raw_exit, exit_dt_ny, exit_reason = min(bar_open, sl_price), bar_dt, "STOP_LOSS"
                break
            if bar_high >= tp_price:
                raw_exit, exit_dt_ny, exit_reason = tp_price, bar_dt, "TAKE_PROFIT"
                break
        else:
            mfe = max(mfe, entry_fill - bar_low)
            mae = min(mae, entry_fill - bar_high)
            if bar_high >= sl_price:
                raw_exit, exit_dt_ny, exit_reason = max(bar_open, sl_price), bar_dt, "STOP_LOSS"
                break
            if bar_low <= tp_price:
                raw_exit, exit_dt_ny, exit_reason = tp_price, bar_dt, "TAKE_PROFIT"
                break

    if raw_exit is None or exit_dt_ny is None:
        last_dt, last_bar = eligible_bars[-1]
        raw_exit = float(last_bar["close"])
        exit_dt_ny = last_dt
        exit_reason = "EOD_LAST_BAR" if (enforce_mode_exit and rec["trading_mode"] == "DAY") else "MARK_TO_MARKET"

    try:
        exit_fill = _apply_slippage(raw_exit, cfg.slippage_bps, is_buy=not is_long)
    except ValueError:
        base["exit_reason"] = "FILTERED_OUT:INVALID_FILL_PRICE"
        return base
    gross_pnl = round((exit_fill - entry_fill) * qty if is_long else (entry_fill - exit_fill) * qty, 2)
    est_fees = _compute_roundtrip_fees(entry_fill, exit_fill, qty, rec["position_side"])

    interest_payload = compute_trade_interest_fee(
        {
            "entry_date": entry_dt_ny.isoformat(),
            "exit_date": exit_dt_ny.isoformat(),
            "side": rec["position_side"],
            "sell_price": entry_fill if not is_long else exit_fill,
            "quantity": qty,
            "borrowed_amount": rec.get("borrowed_amount", 0.0),
        }
    )
    interest_fee = round(
        float(interest_payload.get("margin_interest", 0.0)) + float(interest_payload.get("short_interest", 0.0)),
        2,
    )
    holding_nights = int(interest_payload.get("holding_nights", 0))
    net_pnl = round(gross_pnl - est_fees - interest_fee, 2)

    base.update(
        {
            "exit_time": exit_dt_ny.isoformat(),
            "exit_price": exit_fill,
            "exit_reason": exit_reason,
            "mfe": round(mfe, 4),
            "mae": round(mae, 4),
            "gross_pnl": gross_pnl,
            "est_fees": est_fees,
            "interest_fee": interest_fee,
            "holding_nights": holding_nights,
            "net_pnl": net_pnl,
        }
    )
    return base


def _compute_summary(
    trades: List[Dict[str, Any]],
    starting_equity: float,
    decision_log: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    executed = [
        t
        for t in trades
        if t.get("exit_reason") is not None
        and not str(t["exit_reason"]).startswith("FILTERED_OUT")
        and t["exit_reason"] != "NO_DATA"
    ]
    if decision_log is not None:
        filtered_count = sum(1 for d in decision_log if str(d.get("decision") or "").upper() == "SKIP")
        no_data_count = sum(1 for d in decision_log if str(d.get("decision") or "").upper() == "NO_DATA")
    else:
        filtered_count = sum(1 for t in trades if str(t.get("exit_reason") or "").startswith("FILTERED_OUT"))
        no_data_count = sum(1 for t in trades if t.get("exit_reason") == "NO_DATA")

    gross_pnl = round(sum(float(t["gross_pnl"]) for t in executed), 2)
    est_fees = round(sum(float(t["est_fees"]) for t in executed), 2)
    interest_fees = round(sum(float(t["interest_fee"]) for t in executed), 2)
    net_pnl = round(sum(float(t["net_pnl"]) for t in executed), 2)

    wins = [t for t in executed if float(t["net_pnl"]) > 0.0]
    losses = [t for t in executed if float(t["net_pnl"]) < 0.0]
    gross_profit = sum(float(t["net_pnl"]) for t in wins)
    gross_loss = abs(sum(float(t["net_pnl"]) for t in losses))

    win_rate = round((len(wins) / len(executed)) * 100.0, 2) if executed else 0.0
    profit_factor: Optional[float]
    if gross_loss > 0.0:
        profit_factor = round(gross_profit / gross_loss, 4)
    else:
        profit_factor = None

    total_cost_drag = est_fees + interest_fees
    total_notional = sum(float(t["entry_price"]) * int(t["quantity"]) for t in executed)
    fee_drag_pct = round((total_cost_drag / total_notional) * 100.0, 4) if total_notional > 0.0 else 0.0

    # Equity curve & max drawdown in USD (sorted by parsed UTC datetime for DST safety)
    _epoch = datetime.min.replace(tzinfo=timezone.utc)
    ordered_exec = sorted(
        executed,
        key=lambda t: _parse_iso_utc(t.get("exit_time") or t.get("entry_time")) or _epoch,
    )
    equity = round(starting_equity, 2)
    peak = equity
    max_drawdown_usd = 0.0
    max_drawdown_pct = 0.0
    equity_curve: List[Dict[str, Any]] = []

    for t in ordered_exec:
        equity = round(equity + float(t["net_pnl"]), 2)
        if equity > peak:
            peak = equity
        dd = round(peak - equity, 2)
        if dd > max_drawdown_usd:
            max_drawdown_usd = dd
        dd_pct = round((dd / peak) * 100.0, 2) if peak > 0.0 else 0.0
        if dd_pct > max_drawdown_pct:
            max_drawdown_pct = dd_pct
        equity_curve.append(
            {
                "time": t.get("exit_time"),
                "symbol": t.get("symbol"),
                "net_pnl": t.get("net_pnl"),
                "equity": equity,
                "drawdown_usd": dd,
            }
        )

    summary = {
        "total_records": len(trades),
        "executed_trades": len(executed),
        "filtered_out": filtered_count,
        "no_data": no_data_count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": win_rate,
        "gross_pnl": gross_pnl,
        "est_fees": est_fees,
        "interest_fees": interest_fees,
        "net_pnl": net_pnl,
        "fee_drag_pct": fee_drag_pct,
        "profit_factor": profit_factor,
        "starting_equity": round(starting_equity, 2),
        "ending_equity": equity,
        "max_drawdown_usd": max_drawdown_usd,
        "max_drawdown_pct": max_drawdown_pct,
    }
    return summary, equity_curve


def run_backtest(
    db_path: Path | str,
    cache: BacktestKlineCache,
    config: BacktestConfig,
) -> Dict[str, Any]:
    _assert_distinct_paths(db_path, cache.cache_db_path)
    records, loader_meta = _load_records(db_path, config)
    bars_by_symbol: Dict[str, List[Dict[str, Any]]] = {}

    eff_interval = config.interval or ("day" if config.trading_mode == "SWING" else "5m")
    sim_config = replace(config, interval=eff_interval) if config.interval is None else config
    for rec in records:
        skip_reason, _ = _check_entry_eligibility(rec, sim_config)
        if skip_reason is not None:
            continue
        sym = rec["symbol"]
        if sym in bars_by_symbol:
            continue
        bars_by_symbol[sym] = cache.get_bars(sym, eff_interval, sim_config.from_date, sim_config.to_date)

    trades = [_simulate_single_trade(rec, bars_by_symbol.get(rec["symbol"], []), sim_config) for rec in records]
    summary, equity_curve = _compute_summary(trades, config.starting_equity)

    bias_note = (
        "Candidate replay has survivorship bias: only symbols that passed the screener are included."
        if config.source == "candidates"
        else "Order replay reflects historical filled/attempted entry orders deduplicated by order_id."
    )

    return BacktestResult(
        meta={
            "from_date": config.from_date,
            "to_date": config.to_date,
            "source": config.source,
            "trading_mode": config.trading_mode,
            "interval": eff_interval,
            "sl_pct": config.sl_pct,
            "tp_pct": config.tp_pct,
            "min_rvol": config.min_rvol,
            "slippage_bps": config.slippage_bps,
            "entry_start": (
                config.entry_start.strftime("%H:%M:%S")
                if config.entry_start is not None
                else (None if config.trading_mode == "ALL" else config.effective_window(config.trading_mode)[0].strftime("%H:%M:%S"))
            ),
            "entry_cutoff": (
                config.entry_cutoff.strftime("%H:%M:%S")
                if config.entry_cutoff is not None
                else (None if config.trading_mode == "ALL" else config.effective_window(config.trading_mode)[1].strftime("%H:%M:%S"))
            ),
            "eod_cutoff": config.eod_cutoff.strftime("%H:%M:%S"),
            "mode_exit_enforcement_enabled": config.mode_exit_enforcement_enabled,
            "allow_scale_in": config.allow_scale_in,
            "max_buying_power": config.max_buying_power,
            "scan_interval_seconds": config.scan_interval_seconds,
            "excluded_exit_rows": loader_meta.get("excluded_exit_rows", 0),
            "excluded_monitoring_rows": loader_meta.get("excluded_monitoring_rows", 0),
            "bias_note": bias_note,
            "read_only": True,
        },
        summary=summary,
        cache=cache.stats(),
        equity_curve=equity_curve,
        trades=trades,
    ).to_dict()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only replay backtest engine for stock_trader.")
    parser.add_argument("--db", required=True, help="Path to source agent_activity.sqlite (opened read-only).")
    parser.add_argument("--cache-db", required=True, help="Path to local backtest_cache.sqlite.")
    parser.add_argument("--from", dest="from_date", required=True, help="Start NY trade date (YYYY-MM-DD).")
    parser.add_argument("--to", dest="to_date", required=True, help="End NY trade date (YYYY-MM-DD).")
    parser.add_argument("--source", default="orders", choices=ALLOWED_SOURCES, help="Replay source table.")
    parser.add_argument("--mode", dest="trading_mode", default="ALL", choices=ALLOWED_MODES, help="Trading mode filter.")
    parser.add_argument("--interval", default="5m", choices=("1m", "5m", "15m", "day"), help="K-line bar interval.")
    parser.add_argument("--entry-start", default=None, help="Optional entry window start (HH:MM:SS NY).")
    parser.add_argument("--entry-cutoff", default=None, help="Optional entry window cutoff (HH:MM:SS NY).")
    parser.add_argument("--eod-cutoff", default=DEFAULT_DAY_EOD_CUTOFF.strftime("%H:%M:%S"), help="DAY EOD cutoff (HH:MM:SS NY).")
    parser.add_argument("--min-rvol", type=float, default=None, help="Optional minimum rvol_15m filter.")
    parser.add_argument("--sl-pct", type=float, default=0.02, help="Fallback stop-loss fraction (0 < x < 1).")
    parser.add_argument("--tp-pct", type=float, default=0.04, help="Fallback take-profit fraction (0 < x < 1).")
    parser.add_argument("--slippage-bps", type=float, default=0.0, help="Conservative slippage in basis points.")
    parser.add_argument("--starting-equity", type=float, default=10000.0, help="Starting equity in USD.")
    parser.add_argument("--no-fetch", action="store_true", help="Disable live OpenD K-line fetches (cache only).")
    parser.add_argument("--max-fetches", type=int, default=None, help="Optional maximum new K-line fetches allowed (default: unlimited).")
    parser.add_argument("--out", default=None, help="Optional output file path for strict JSON.")
    return parser


def main(
    argv: Optional[List[str]] = None,
    fetcher: Optional[Callable[[str, str, str, str], Dict[str, Any]]] = None,
    quota_fn: Optional[Callable[[], Any]] = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        cfg = BacktestConfig(
            from_date=args.from_date,
            to_date=args.to_date,
            source=args.source,
            trading_mode=args.trading_mode,
            interval=args.interval,
            entry_start=args.entry_start,
            entry_cutoff=args.entry_cutoff,
            eod_cutoff=args.eod_cutoff,
            min_rvol=args.min_rvol,
            sl_pct=args.sl_pct,
            tp_pct=args.tp_pct,
            slippage_bps=args.slippage_bps,
            starting_equity=args.starting_equity,
        )
        _assert_distinct_paths(args.db, args.cache_db, args.out)
        if not args.no_fetch and fetcher is None:
            raise ValueError(
                "Live OpenD fetcher is not wired in Phase 1 CLI yet; pass --no-fetch for cache-only replay."
            )
        cache = BacktestKlineCache(
            cache_db_path=args.cache_db,
            fetcher=fetcher,
            quota_fn=quota_fn,
            max_new_fetches=args.max_fetches,
            allow_fetch=not args.no_fetch,
        )
        result = run_backtest(args.db, cache, cfg)
        payload = json.dumps(result, indent=2, allow_nan=False)
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(out_path.parent),
                prefix=f".{out_path.name}.",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
                    tmp_file.write(payload)
                os.replace(tmp_name, out_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        else:
            print(payload)
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, allow_nan=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
