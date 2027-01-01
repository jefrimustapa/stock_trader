import json
import logging
import math
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from urllib.parse import quote

from .config import ScreenerConfig
from .schemas import (
    WatchlistOutput,
    WatchlistStock,
    QuotaStatus,
    FunnelStageMetrics,
    SetupMetrics,
    LaneEnum
)
from .quota_tracker import QuotaTracker, QuotaExceededError
from .l0_snapshot_store import DEFAULT_SNAPSHOT_DB_NAME, save_l0_snapshot

logger = logging.getLogger(__name__)

_NON_COMMON_NAME_RE = re.compile(
    r"\b(?:PERP|PFD|PRF|VAR\s+RT|VARIABLE\s+RATE|CUMULATIVE|DEPOSITARY\s+SHARES|WARRANTS?|WTS?|RIGHTS|DEBENTURES?|ETN|ETF)\b"
    r"|\bPR\s+[A-Z]\b"
    r"|\b(?:PREF|PREFERRED)\b(?!\s+BANK\b)"
    r"|\b(?:UNITS|NOTES)(?:\s+(?:DUE\s+)?\d{4}(?:-\d{2}-\d{2})?)?\s*$",
    re.IGNORECASE,
)

_FALLBACK_CLUSTER_KEYWORDS: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bcopper\b", re.IGNORECASE), "copper"),
    (re.compile(r"\bgold\b", re.IGNORECASE), "gold"),
    (re.compile(r"\bsilver\b", re.IGNORECASE), "silver"),
    (re.compile(r"\b(?:mining|minerals|mines)\b", re.IGNORECASE), "mining"),
    (re.compile(r"\buranium\b", re.IGNORECASE), "uranium"),
    (re.compile(r"\bquantum\b", re.IGNORECASE), "quantum"),
    (re.compile(r"\bcrypto\b", re.IGNORECASE), "crypto"),
    (re.compile(r"\btanker(?:s)?\b", re.IGNORECASE), "tanker"),
    (re.compile(r"\breit\b", re.IGNORECASE), "reit"),
    (re.compile(r"\bbank\b", re.IGNORECASE), "bank"),
)


def is_non_common_equity(symbol: str, name: Optional[str]) -> bool:
    """Return True if instrument name indicates a non-common equity (preferred/warrant/right/ETF/ETN)."""
    text = str(name or "").strip()
    if not text:
        return False
    return bool(_NON_COMMON_NAME_RE.search(text))


def _normalize_cluster_slug(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    slug = re.sub(r"\s+", "_", str(raw).strip().lower())
    return slug or None


def _clean_ticker_key(symbol: str) -> str:
    clean_ticker = str(symbol or "").strip().upper()
    if clean_ticker.startswith("US."):
        clean_ticker = clean_ticker[3:]
    return clean_ticker


def _parse_fresh_cache_entry(
    clean_ticker: str,
    industry_val: Any,
    theme_val: Any,
    updated_at_raw: Any,
    ref_now: datetime,
) -> Tuple[str, ...]:
    cache_fresh = False
    if updated_at_raw:
        try:
            ts = datetime.fromisoformat(str(updated_at_raw).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            age_s = (ref_now - ts).total_seconds()
            if age_s < 0.0:
                logger.warning(
                    "symbol_sector_cache negative age %.1fs for %s (updated_at=%r); treating as stale.",
                    age_s, clean_ticker, updated_at_raw,
                )
            elif age_s <= ScreenerConfig.CLUSTER_CACHE_MAX_AGE_SECONDS:
                cache_fresh = True
        except (ValueError, TypeError) as ts_err:
            logger.warning(
                "Invalid symbol_sector_cache updated_at=%r for %s: %s",
                updated_at_raw, clean_ticker, ts_err,
            )
    if not cache_fresh:
        return ()
    slugs = set()
    if theme_val:
        for part in str(theme_val).split(","):
            slug = _normalize_cluster_slug(part)
            if slug:
                slugs.add(slug)
    industry_slug = _normalize_cluster_slug(industry_val)
    if industry_slug:
        slugs.add(industry_slug)
        for pattern, kw_key in _FALLBACK_CLUSTER_KEYWORDS:
            if pattern.search(str(industry_val)):
                slugs.add(kw_key)
    return tuple(sorted(slugs))


def _load_sector_cache_bulk(
    symbols: List[str],
    db_path: Optional[Path],
    now: Optional[datetime] = None,
) -> Dict[str, Tuple[str, ...]]:
    """Load fresh symbol_sector_cache entries for all symbols using a single read-only SQLite connection."""
    target_db = Path(db_path) if db_path is not None else ScreenerConfig.AGENT_ACTIVITY_DB_PATH
    tickers = sorted({t for sym in symbols if (t := _clean_ticker_key(sym))})
    if not tickers or not target_db.exists():
        return {}
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    result: Dict[str, Tuple[str, ...]] = {}
    conn = None
    try:
        uri = f"file:{quote(str(target_db.resolve()), safe='/')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        chunk_size = 500
        for i in range(0, len(tickers), chunk_size):
            batch = tickers[i:i + chunk_size]
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT symbol, industry, theme, updated_at FROM symbol_sector_cache WHERE symbol IN ({placeholders})",
                batch,
            ).fetchall()
            for sym, industry_val, theme_val, updated_at_raw in rows:
                clean_sym = _clean_ticker_key(sym)
                keys = _parse_fresh_cache_entry(clean_sym, industry_val, theme_val, updated_at_raw, ref_now)
                if keys:
                    result[clean_sym] = keys
    except (sqlite3.Error, OSError) as db_err:
        logger.warning("symbol_sector_cache bulk lookup failed (%d symbols): %s", len(tickers), db_err)
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return result


def _safe_finite_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        parsed = float(val)
        return parsed if math.isfinite(parsed) else None
    except (TypeError, ValueError):
        return None


def resolve_cluster_keys(
    symbol: str,
    name: Optional[str] = "",
    db_path: Optional[Path] = None,
    now: Optional[datetime] = None,
    cache_map: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Tuple[str, ...]:
    """Resolve sorted normalized sector/theme cluster keys from cache (or bulk cache_map) merged with name keywords."""
    clean_ticker = _clean_ticker_key(symbol)
    keys = set()
    if cache_map is not None:
        cached = cache_map.get(clean_ticker)
        if cached:
            keys.update(cached)
    elif clean_ticker:
        loaded = _load_sector_cache_bulk([clean_ticker], db_path=db_path, now=now)
        cached = loaded.get(clean_ticker)
        if cached:
            keys.update(cached)

    name_text = str(name or "").strip()
    if name_text:
        for pattern, cluster_key in _FALLBACK_CLUSTER_KEYWORDS:
            if pattern.search(name_text):
                keys.add(cluster_key)
    return tuple(sorted(keys))


def resolve_cluster_key(
    symbol: str,
    name: Optional[str] = "",
    db_path: Optional[Path] = None,
    now: Optional[datetime] = None,
    cache_map: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Optional[str]:
    """Return primary normalized cluster key (first sorted slug) or None when unknown."""
    keys = resolve_cluster_keys(symbol, name=name, db_path=db_path, now=now, cache_map=cache_map)
    return keys[0] if keys else None


class CloudScreener:
    """
    Executes multi-stage hybrid L0 market screening (Approach C).
    Stage 0: Coarse cloud gate & baseline quality (Price >= $5.00/$10.00, Cap >= $500M/$1B, ADV20 >= 1M, 52W High Prox >= -25%).
    Stage 1: Batch snapshot metric calculation (change_pct, rs_spy, rvol_15m, dist_52w).
    Stage 2: Dual-lane routing & specialized factor scoring (MOMENTUM vs SETUP).
    Stage 3: Top-tier K-line enrichment gate with quota budgeting (Top 3-5 candidates per lane).
    """

    def __init__(
        self,
        quota_tracker: QuotaTracker,
        output_file: Path,
        trading_mode: str = "DAY",
        snapshot_db_path: Optional[Path] = None,
        sector_db_path: Optional[Path] = None,
    ):
        self.quota_tracker = quota_tracker
        self.output_file = Path(output_file)
        self.trading_mode = trading_mode.upper() if trading_mode else "DAY"
        self.snapshot_db_path = (
            Path(snapshot_db_path)
            if snapshot_db_path is not None
            else (self.output_file.parent / DEFAULT_SNAPSHOT_DB_NAME)
        )
        self.sector_db_path = (
            Path(sector_db_path)
            if sector_db_path is not None
            else (self.output_file.parent / "agent_activity.sqlite")
        )

    def filter_stage0_quality(
        self,
        raw_stocks: List[Dict[str, Any]],
        funnel: Optional[FunnelStageMetrics] = None
    ) -> List[Dict[str, Any]]:
        """Stage 0: Apply baseline institutional quality cutoffs."""
        passed = []
        for s in raw_stocks:
            symbol = str(s.get("symbol", "N/A"))
            price = float(s.get("price", 0.0))
            cap = float(s.get("market_cap", 0.0))
            adv20 = float(s.get("adv_20", 0.0))
            raw_dist = s.get("price_to_52w_high") if s.get("price_to_52w_high") is not None else s.get("dist_52w")
            dist_52w = float(raw_dist) if raw_dist is not None else None
            exchange = s.get("exchange")

            # Exchange cutoff (Defense-in-depth: Reject OTC counters)
            if exchange is not None and exchange not in ScreenerConfig.ALLOWED_EXCHANGES:
                if funnel:
                    funnel.otc_filtered_count += 1
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "STAGE0_QUALITY",
                        "reason": "OTC_EXCHANGE_REJECTED",
                        "actual_value": None,
                        "threshold": None
                    })
                continue

            # Instrument quality cutoff (reject preferred/perpetual/warrant/right/ETF/ETN)
            if is_non_common_equity(symbol, s.get("name")):
                if funnel:
                    funnel.non_common_filtered_count += 1
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "STAGE0_QUALITY",
                        "reason": "NON_COMMON_EQUITY_REJECTED",
                        "actual_value": None,
                        "threshold": None
                    })
                continue

            # Hard baseline cutoffs
            if price < ScreenerConfig.CLOUD_HARD_MIN_PRICE:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "STAGE0_QUALITY",
                        "reason": "PRICE_BELOW_MINIMUM",
                        "actual_value": price,
                        "threshold": ScreenerConfig.CLOUD_HARD_MIN_PRICE
                    })
                continue

            if cap < ScreenerConfig.CLOUD_HARD_MIN_MARKET_CAP:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "STAGE0_QUALITY",
                        "reason": "MARKET_CAP_BELOW_MINIMUM",
                        "actual_value": cap,
                        "threshold": ScreenerConfig.CLOUD_HARD_MIN_MARKET_CAP
                    })
                continue

            if adv20 < ScreenerConfig.CLOUD_MIN_ADV20:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "STAGE0_QUALITY",
                        "reason": "ADV20_BELOW_MINIMUM",
                        "actual_value": adv20,
                        "threshold": ScreenerConfig.CLOUD_MIN_ADV20
                    })
                continue

            # 52W High Proximity cutoff (mode-aware: DAY=None/disabled by default, SWING=-0.25)
            mode_preset = ScreenerConfig.get_mode_preset(self.trading_mode)
            raw_min_52w = mode_preset.get("cloud_min_price_to_52w_high")
            if raw_min_52w is not None and (dist_52w is None or dist_52w < float(raw_min_52w)):
                min_52w = float(raw_min_52w)
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "STAGE0_QUALITY",
                        "reason": "52W_HIGH_PROXIMITY_EXCEEDED",
                        "actual_value": dist_52w,
                        "threshold": min_52w
                    })
                continue

            item = dict(s)
            item["price"] = price
            item["market_cap"] = cap
            item["adv_20"] = adv20
            item["dist_52w"] = dist_52w
            if exchange is not None:
                item["exchange"] = exchange
            passed.append(item)

        if funnel:
            funnel.stage0_quality_passed = len(passed)
        return passed

    # Backward compatibility wrapper
    def filter_stage1(self, raw_stocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Legacy Stage 1 compatibility method."""
        passed = []
        for s in raw_stocks:
            price = float(s.get("price", 0.0))
            cap = float(s.get("market_cap", 0.0))
            adv20 = float(s.get("adv_20", 0.0))
            change_pct = float(s.get("change_pct", 0.0))
            if price >= 5.0 and cap >= 500_000_000 and adv20 >= 1_000_000 and 2.0 <= change_pct <= 12.0:
                passed.append(s)
        return passed

    def calculate_snapshot_metrics(
        self,
        stocks: List[Dict[str, Any]],
        spy_change_pct: float
    ) -> List[Dict[str, Any]]:
        """Stage 1: Computes intraday relative strength and distance metrics."""
        enriched = []
        for s in stocks:
            item = dict(s)
            change_pct = float(item.get("change_pct", 0.0))
            rs_spy = round(change_pct - spy_change_pct, 2)
            item["change_pct"] = change_pct
            item["rs_spy"] = rs_spy
            item["rvol_15m"] = float(item.get("rvol_15m", 1.0))
            raw_dist = item.get("dist_52w") if item.get("dist_52w") is not None else item.get("price_to_52w_high")
            item["dist_52w"] = float(raw_dist) if raw_dist is not None else None

            price = float(item.get("price", 0.0) or 0.0)
            high = item.get("high")
            low = item.get("low")
            open_price = item.get("open_price")
            raw_prev_close = item.get("prev_close")
            prev_close: Optional[float] = None
            if raw_prev_close is not None:
                try:
                    pc_f = float(raw_prev_close)
                    if pc_f > 0:
                        prev_close = pc_f
                except (ValueError, TypeError):
                    pass
            elif price > 0 and (1.0 + change_pct / 100.0) > 0:
                prev_close = price / (1.0 + change_pct / 100.0)

            if price > 0 and high is not None and low is not None:
                try:
                    h_f = float(high)
                    l_f = float(low)
                    if prev_close is not None and prev_close > 0:
                        h_f = max(h_f, prev_close)
                        l_f = min(l_f, prev_close)
                    if h_f >= l_f:
                        item["intraday_range_pct"] = round((h_f - l_f) / price, 4)
                except (ValueError, TypeError):
                    pass
            if open_price is not None and prev_close is not None and prev_close > 0:
                try:
                    o_f = float(open_price)
                    item["gap_pct"] = round(((o_f - prev_close) / prev_close) * 100.0, 2)
                except (ValueError, TypeError):
                    pass
            enriched.append(item)
        return enriched

    # Backward compatibility wrapper
    def filter_stage2(self, stage1_stocks: List[Dict[str, Any]], spy_change_pct: float) -> List[Dict[str, Any]]:
        """Legacy Stage 2 compatibility method."""
        passed = []
        for s in stage1_stocks:
            stock_change = float(s.get("change_pct", 0.0))
            rs = round(stock_change - spy_change_pct, 2)
            if rs > 0.0:
                item = dict(s)
                item["rs_spy"] = rs
                passed.append(item)
        return passed

    def evaluate_momentum_lane(
        self,
        stocks: List[Dict[str, Any]],
        funnel: Optional[FunnelStageMetrics] = None
    ) -> List[Dict[str, Any]]:
        """
        Stage 2a: Evaluates MOMENTUM / Breakout lane.
        Hard Cutoffs:
        - change_pct >= +1.50% and <= +15.00%
        - rvol_15m >= 1.30
        - rs_spy > 0.0
        Scoring: 40% Norm(RS) + 35% Norm(RVOL) + 25% Norm(52W_Prox)
        """
        qualifying = []
        mode_preset = ScreenerConfig.get_mode_preset(self.trading_mode)
        effective_min_rvol = ScreenerConfig.get_effective_mom_min_rvol(self.trading_mode)
        min_vol_pct = mode_preset.get("min_volatility_pct")
        max_vol_pct = mode_preset.get("max_volatility_pct")
        raw_max_chg = mode_preset.get("mom_max_change_pct", ScreenerConfig.MOM_MAX_CHANGE_PCT)
        effective_max_chg = float(raw_max_chg) if raw_max_chg is not None else None
        for s in stocks:
            symbol = str(s.get("symbol", "N/A"))
            change_pct = _safe_finite_float(s.get("change_pct", 0.0))
            if change_pct is None:
                logger.warning("Skipping %s in MOMENTUM lane: invalid change_pct=%r", symbol, s.get("change_pct"))
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "INVALID_CHANGE_PCT",
                        "actual_value": None,
                        "threshold": effective_max_chg
                    })
                continue
            rvol = _safe_finite_float(s.get("rvol_15m", 1.0))
            if rvol is None:
                logger.warning("Skipping %s in MOMENTUM lane: invalid rvol_15m=%r", symbol, s.get("rvol_15m"))
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "INVALID_RVOL",
                        "actual_value": None,
                        "threshold": effective_min_rvol
                    })
                continue
            rs_spy = _safe_finite_float(s.get("rs_spy", 0.0))
            if rs_spy is None:
                logger.warning("Skipping %s in MOMENTUM lane: invalid rs_spy=%r", symbol, s.get("rs_spy"))
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "INVALID_RS_SPY",
                        "actual_value": None,
                        "threshold": ScreenerConfig.MOM_MIN_RS_SPY
                    })
                continue
            raw_dist_52w = s.get("dist_52w")
            parsed_dist_52w = _safe_finite_float(raw_dist_52w)
            dist_52w = parsed_dist_52w if parsed_dist_52w is not None else -1.0
            raw_intraday_range = s.get("intraday_range_pct")
            intraday_range_pct = _safe_finite_float(raw_intraday_range) if raw_intraday_range is not None else None
            if raw_intraday_range is not None and intraday_range_pct is None:
                logger.warning("Skipping %s in MOMENTUM lane: invalid intraday_range_pct=%r", symbol, raw_intraday_range)
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "INVALID_VOLATILITY",
                        "actual_value": None,
                        "threshold": float(min_vol_pct) if min_vol_pct is not None else None
                    })
                continue

            if change_pct < ScreenerConfig.MOM_MIN_CHANGE_PCT:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "CHANGE_PCT_BELOW_MOMENTUM_MIN",
                        "actual_value": change_pct,
                        "threshold": ScreenerConfig.MOM_MIN_CHANGE_PCT
                    })
                continue

            if effective_max_chg is not None and change_pct > effective_max_chg:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "CHANGE_PCT_ABOVE_MAX_CAP",
                        "actual_value": change_pct,
                        "threshold": effective_max_chg
                    })
                continue

            if rvol < effective_min_rvol:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "RVOL_BELOW_MOMENTUM_MIN",
                        "actual_value": rvol,
                        "threshold": effective_min_rvol
                    })
                continue

            if self.trading_mode == "DAY" and min_vol_pct is not None and intraday_range_pct is not None:
                if float(intraday_range_pct) < float(min_vol_pct):
                    if funnel:
                        funnel.dropped_reasons.append({
                            "symbol": symbol,
                            "stage": "LANE_MOMENTUM",
                            "reason": "VOLATILITY_BELOW_DAY_MIN",
                            "actual_value": float(intraday_range_pct),
                            "threshold": float(min_vol_pct)
                        })
                    continue

            if self.trading_mode == "SWING" and max_vol_pct is not None and intraday_range_pct is not None:
                if float(intraday_range_pct) > float(max_vol_pct):
                    if funnel:
                        funnel.dropped_reasons.append({
                            "symbol": symbol,
                            "stage": "LANE_MOMENTUM",
                            "reason": "VOLATILITY_ABOVE_SWING_MAX",
                            "actual_value": float(intraday_range_pct),
                            "threshold": float(max_vol_pct)
                        })
                    continue

            if rvol > ScreenerConfig.MOM_MAX_RVOL:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "RVOL_ABOVE_MOMENTUM_MAX",
                        "actual_value": rvol,
                        "threshold": ScreenerConfig.MOM_MAX_RVOL
                    })
                continue

            if rs_spy <= ScreenerConfig.MOM_MIN_RS_SPY:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_MOMENTUM",
                        "reason": "RS_SPY_NOT_POSITIVE",
                        "actual_value": rs_spy,
                        "threshold": ScreenerConfig.MOM_MIN_RS_SPY
                    })
                continue

            # Normalized Factor Scoring
            norm_rs = min(100.0, max(0.0, rs_spy * 10.0))
            norm_rvol = min(100.0, max(0.0, (rvol - 1.0) * 33.33))
            if self.trading_mode == "DAY":
                norm_change = min(100.0, max(0.0, change_pct * 10.0))
                score = round(0.35 * norm_rs + 0.40 * norm_rvol + 0.25 * norm_change, 1)
            else:
                norm_52w = min(100.0, max(0.0, (1.0 + dist_52w) * 100.0))
                score = round(0.40 * norm_rs + 0.35 * norm_rvol + 0.25 * norm_52w, 1)

            item = dict(s)
            item["lane"] = LaneEnum.MOMENTUM.value
            item["lane_score"] = min(100.0, max(0.0, score))
            item["setup_metrics"] = None
            qualifying.append(item)

        qualifying.sort(key=lambda x: x["lane_score"], reverse=True)
        if funnel:
            funnel.lane_momentum_candidates = len(qualifying)
        return qualifying

    def evaluate_setup_lane(
        self,
        stocks: List[Dict[str, Any]],
        spy_change_pct: float,
        funnel: Optional[FunnelStageMetrics] = None
    ) -> List[Dict[str, Any]]:
        """
        Stage 2b: Evaluates SETUP / VCP / Wyckoff Accumulation lane.
        Hard Cutoffs:
        - -1.50% <= change_pct <= +1.50%
        - dist_52w >= -0.10 (within 10% of 52W High)
        - rvol_15m <= 1.10 (volume dry-up)
        Scoring: 40% Norm(52W_Prox) + 35% Norm(Tightness) + 25% Norm(RS_trend)
        """
        qualifying = []
        setup_min_rvol = ScreenerConfig.get_setup_min_rvol()
        for s in stocks:
            symbol = str(s.get("symbol", "N/A"))
            change_pct = float(s.get("change_pct", 0.0))
            raw_rvol = s.get("rvol_15m")
            if raw_rvol is None:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "RVOL_MISSING",
                        "actual_value": None,
                        "threshold": setup_min_rvol
                    })
                continue
            try:
                rvol = float(raw_rvol)
            except (TypeError, ValueError):
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "RVOL_INVALID",
                        "actual_value": raw_rvol,
                        "threshold": setup_min_rvol
                    })
                continue
            if rvol < setup_min_rvol:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "RVOL_BELOW_MIN",
                        "actual_value": rvol,
                        "threshold": setup_min_rvol
                    })
                continue
            raw_dist_52w = s.get("dist_52w")
            if raw_dist_52w is None:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "52W_DISTANCE_MISSING",
                        "actual_value": None,
                        "threshold": ScreenerConfig.SETUP_MIN_52W_DIST
                    })
                continue
            dist_52w = float(raw_dist_52w)

            if change_pct < ScreenerConfig.SETUP_MIN_CHANGE_PCT or change_pct > ScreenerConfig.SETUP_MAX_CHANGE_PCT:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "CHANGE_PCT_NOT_CONSOLIDATING",
                        "actual_value": change_pct,
                        "threshold": ScreenerConfig.SETUP_MAX_CHANGE_PCT
                    })
                continue

            if dist_52w < ScreenerConfig.SETUP_MIN_52W_DIST:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "52W_DISTANCE_TOO_FAR",
                        "actual_value": dist_52w,
                        "threshold": ScreenerConfig.SETUP_MIN_52W_DIST
                    })
                continue

            if rvol > ScreenerConfig.SETUP_MAX_RVOL:
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "LANE_SETUP",
                        "reason": "RVOL_TOO_HIGH_FOR_DRYUP",
                        "actual_value": rvol,
                        "threshold": ScreenerConfig.SETUP_MAX_RVOL
                    })
                continue

            # Normalized Factor Scoring
            norm_52w = min(100.0, max(0.0, (1.0 - abs(dist_52w) / 0.10) * 100.0))
            norm_tight = min(100.0, max(0.0, (1.0 - rvol / 1.10) * 100.0))
            norm_rs_trend = min(100.0, max(0.0, (change_pct - spy_change_pct + 2.0) * 25.0))

            score = round(0.40 * norm_52w + 0.35 * norm_tight + 0.25 * norm_rs_trend, 1)

            # Baseline setup metrics (enriched further if K-line available)
            setup_metrics = SetupMetrics(
                dist_to_52w_high_pct=round(abs(dist_52w) * 100.0, 2),
                bb_width=float(s.get("bb_width", 0.08)) if s.get("bb_width") is not None else None,
                atr_14_pct=float(s.get("atr_14_pct", 0.022)) if s.get("atr_14_pct") is not None else None,
                dry_volume_ratio=round(rvol, 2)
            )

            item = dict(s)
            item["lane"] = LaneEnum.SETUP.value
            item["lane_score"] = min(100.0, max(0.0, score))
            item["setup_metrics"] = setup_metrics
            qualifying.append(item)

        qualifying.sort(key=lambda x: x["lane_score"], reverse=True)
        if funnel:
            funnel.lane_setup_candidates = len(qualifying)
        return qualifying

    def _get_remaining_kline_quota_safe(self) -> Optional[int]:
        """Safely reads remaining 30-day K-line quota, returning None for mocked/legacy trackers."""
        get_rem = getattr(self.quota_tracker, "get_remaining_kline_quota", None)
        if not callable(get_rem):
            return None
        try:
            rem_val = get_rem()
            if isinstance(rem_val, (int, float)) and not isinstance(rem_val, bool):
                return max(0, int(rem_val))
        except Exception:
            return None
        return None

    def _is_symbol_active_safe(self, symbol: str) -> bool:
        """Safely checks if symbol is already in OpenD's 30-day active K-line list."""
        is_active_fn = getattr(self.quota_tracker, "is_symbol_active", None)
        if not callable(is_active_fn):
            return False
        try:
            res = is_active_fn(symbol)
            return res if isinstance(res, bool) else False
        except Exception:
            return False

    def _can_admit_in_cycle(
        self,
        symbol: str,
        remaining_quota: Optional[int],
        new_symbols_admitted: int,
    ) -> Tuple[bool, int]:
        """
        Checks whether a symbol can be admitted in the current L0 cycle without
        burning 30-day K-line quota. Returns (admitted, updated_new_symbols_admitted).
        """
        if not self.quota_tracker.can_request_symbol(symbol):
            return False, new_symbols_admitted

        if remaining_quota is not None and not self._is_symbol_active_safe(symbol):
            if new_symbols_admitted >= remaining_quota:
                return False, new_symbols_admitted
            return True, new_symbols_admitted + 1

        return True, new_symbols_admitted

    def enrich_kline_gate(
        self,
        momentum_candidates: List[Dict[str, Any]],
        setup_candidates: List[Dict[str, Any]],
        funnel: Optional[FunnelStageMetrics] = None,
        quote_ctx: Any = None
    ) -> List[WatchlistStock]:
        """
        Stage 3: Top-tier K-line enrichment gate with quota budgeting.
        Takes Top 3-5 candidates from each lane.
        Enforces quota budget checks without writing phantom K-line burns.
        """
        max_per_lane = ScreenerConfig.MAX_CANDIDATES_PER_LANE
        max_per_cluster = ScreenerConfig.get_max_candidates_per_cluster()
        all_lane_symbols = [
            cand.get("symbol", "")
            for cand in (*momentum_candidates, *setup_candidates)
        ]
        cache_map = (
            _load_sector_cache_bulk(all_lane_symbols, db_path=self.sector_db_path)
            if max_per_cluster > 0
            else {}
        )

        def _select_diverse_lane(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            selected: List[Dict[str, Any]] = []
            cluster_counts: Dict[str, int] = {}
            seen_counts: Dict[str, int] = {}
            for cand in candidates:
                if len(selected) >= max_per_lane:
                    break
                if max_per_cluster > 0:
                    cluster_keys = resolve_cluster_keys(
                        cand.get("symbol", ""),
                        cand.get("name", ""),
                        cache_map=cache_map,
                    )
                    if cluster_keys:
                        capped_key = next(
                            (ck for ck in cluster_keys if cluster_counts.get(ck, 0) >= max_per_cluster),
                            None,
                        )
                        if capped_key is not None:
                            seen_counts[capped_key] = seen_counts.get(capped_key, 0) + 1
                            if funnel:
                                funnel.cluster_capped_count += 1
                                funnel.dropped_reasons.append({
                                    "symbol": cand.get("symbol", "N/A"),
                                    "stage": "KLINE_GATE",
                                    "reason": "CLUSTER_CAP_REACHED",
                                    "actual_value": float(seen_counts[capped_key]),
                                    "threshold": float(max_per_cluster),
                                })
                            continue
                        for ck in cluster_keys:
                            cluster_counts[ck] = cluster_counts.get(ck, 0) + 1
                            seen_counts[ck] = seen_counts.get(ck, 0) + 1
                selected.append(cand)
            return selected

        mode_preset = ScreenerConfig.get_mode_preset(self.trading_mode)
        lane_priority = mode_preset.get("lane_priority", ("MOMENTUM", "SETUP"))
        raw_lane_buckets = {"MOMENTUM": momentum_candidates, "SETUP": setup_candidates}

        selected_candidates = []
        for lane_name in lane_priority:
            selected_candidates.extend(_select_diverse_lane(raw_lane_buckets.get(lane_name, [])))

        final_stocks: List[WatchlistStock] = []
        kline_count = 0
        remaining_quota = self._get_remaining_kline_quota_safe()
        new_symbols_admitted = 0

        for item in selected_candidates:
            symbol = item["symbol"]

            admitted, new_symbols_admitted = self._can_admit_in_cycle(
                symbol, remaining_quota, new_symbols_admitted
            )
            if not admitted:
                logger.warning("Quota full. Skipping K-line enrichment for %s", symbol)
                if funnel:
                    funnel.dropped_reasons.append({
                        "symbol": symbol,
                        "stage": "KLINE_GATE",
                        "reason": "QUOTA_30D_EXHAUSTED",
                        "actual_value": None,
                        "threshold": 100.0
                    })
                continue

            kline_count += 1

            interest_zone = None
            if self.trading_mode == "SWING":
                raw_dist = item.get("dist_52w")
                if raw_dist is not None and abs(float(raw_dist)) <= 0.05:
                    interest_zone = "SMC_ORDER_BLOCK_DEMAND"
                else:
                    interest_zone = "SWING_CONFLUENCE_SR"
            elif self.trading_mode == "DAY":
                rvol = float(item.get("rvol_15m", 0.0) or 0.0)
                chg = abs(float(item.get("change_pct", 0.0) or 0.0))
                if rvol >= 2.0:
                    interest_zone = "INTRADAY_RVOL_SURGE"
                elif chg >= 3.0:
                    interest_zone = "INTRADAY_GAP_MOMENTUM"
                else:
                    interest_zone = "INTRADAY_OPENING_RANGE"

            # Build WatchlistStock model
            stock_obj = WatchlistStock(
                symbol=symbol,
                name=item.get("name", symbol),
                price=float(item["price"]),
                change_pct=float(item["change_pct"]),
                adv_20=float(item["adv_20"]),
                rs_spy=float(item["rs_spy"]),
                rvol_15m=float(item["rvol_15m"]),
                lane=item["lane"],
                lane_score=float(item["lane_score"]),
                setup_metrics=item.get("setup_metrics"),
                status="READY_FOR_ANALYSIS",
                exchange=item.get("exchange"),
                trading_mode=self.trading_mode,
                interest_zone=interest_zone
            )
            final_stocks.append(stock_obj)

        if funnel:
            funnel.kline_analyzed_count = kline_count
            funnel.final_watchlist_count = len(final_stocks)

        return final_stocks

    # Backward compatibility wrapper
    def filter_stage3(self, stage2_stocks: List[Dict[str, Any]], max_candidates: int = 15) -> List[WatchlistStock]:
        """Legacy Stage 3 compatibility method."""
        sorted_candidates = sorted(stage2_stocks, key=lambda x: x.get("rs_spy", 0.0), reverse=True)
        final_list: List[WatchlistStock] = []
        remaining_quota = self._get_remaining_kline_quota_safe()
        new_symbols_admitted = 0

        for item in sorted_candidates:
            if len(final_list) >= max_candidates:
                break
            symbol = item["symbol"]
            rvol_15m = float(item.get("rvol_15m", 1.0))
            if rvol_15m < 1.5:
                continue
            admitted, new_symbols_admitted = self._can_admit_in_cycle(
                symbol, remaining_quota, new_symbols_admitted
            )
            if not admitted:
                continue
            final_list.append(WatchlistStock(
                symbol=symbol,
                name=item.get("name", symbol),
                price=float(item["price"]),
                change_pct=float(item["change_pct"]),
                adv_20=float(item["adv_20"]),
                rs_spy=float(item["rs_spy"]),
                rvol_15m=rvol_15m,
                lane=LaneEnum.MOMENTUM.value,
                lane_score=80.0,
                setup_metrics=None,
                status="READY_FOR_ANALYSIS",
                exchange=item.get("exchange")
            ))
        return final_list

    def process_and_save(
        self,
        raw_stocks: List[Dict[str, Any]],
        spy_change_pct: float,
        timestamp: Optional[datetime] = None,
        market_status: str = "OPEN",
        is_live: bool = True,
        data_as_of: Optional[str] = None,
        source: str = "REAL",
        warning: Optional[str] = None,
        quote_ctx: Any = None,
        cloud_skipped_count: int = 0,
        otc_filtered_count: int = 0
    ) -> WatchlistOutput:
        """Runs the full hybrid multi-stage pipeline and writes watchlist.json atomically."""
        ts = timestamp or datetime.now(timezone.utc)
        effective_data_as_of = data_as_of or ts.isoformat()

        effective_min_rvol = ScreenerConfig.get_effective_mom_min_rvol(self.trading_mode)
        funnel = FunnelStageMetrics(
            trading_mode=self.trading_mode,
            cloud_raw_returned=len(raw_stocks) + cloud_skipped_count + otc_filtered_count if source != "OPEND_UNAVAILABLE" else 0,
            cloud_max_results=ScreenerConfig.MAX_CLOUD_RESULTS,
            max_candidates_per_lane=ScreenerConfig.MAX_CANDIDATES_PER_LANE,
            min_price=ScreenerConfig.CLOUD_MIN_PRICE,
            min_market_cap=ScreenerConfig.CLOUD_MIN_MARKET_CAP,
            min_volume=ScreenerConfig.CLOUD_MIN_ADV20,
            min_rvol=effective_min_rvol,
            max_rvol=ScreenerConfig.MOM_MAX_RVOL,
            cloud_skipped_incomplete=cloud_skipped_count if source != "OPEND_UNAVAILABLE" else 0,
            otc_filtered_count=otc_filtered_count if source != "OPEND_UNAVAILABLE" else 0
        )

        if source == "OPEND_UNAVAILABLE":
            watchlist_stocks = []
            enriched: List[Dict[str, Any]] = []
            momentum_candidates: List[Dict[str, Any]] = []
            setup_candidates: List[Dict[str, Any]] = []
        else:
            # Stage 0: Coarse Quality Filter
            stage0 = self.filter_stage0_quality(raw_stocks, funnel)

            # Stage 1: Batch Snapshot Enrichment
            enriched = self.calculate_snapshot_metrics(stage0, spy_change_pct)

            # Stage 2: Dual-Lane Routing & Factor Scoring
            momentum_candidates = self.evaluate_momentum_lane(enriched, funnel)
            setup_candidates = self.evaluate_setup_lane(enriched, spy_change_pct, funnel)

            # Stage 3: Top-Tier K-Line Enrichment Gate
            watchlist_stocks = self.enrich_kline_gate(
                momentum_candidates,
                setup_candidates,
                funnel,
                quote_ctx=quote_ctx
            )

        if source == "REAL" and is_live:
            try:
                save_l0_snapshot(
                    self.snapshot_db_path,
                    enriched_stocks=enriched,
                    momentum_candidates=momentum_candidates,
                    setup_candidates=setup_candidates,
                    watchlist_symbols=[w.symbol for w in watchlist_stocks],
                    trading_mode=self.trading_mode,
                    spy_change_pct=spy_change_pct,
                    generated_at=ts.isoformat(),
                    data_as_of=effective_data_as_of,
                    fallback_ts=ts,
                    source=source,
                    is_live=is_live,
                    market_status=market_status,
                )
            except Exception as exc:
                logger.warning("Failed to persist L0 daily snapshot to %s: %s", self.snapshot_db_path, exc)

        quota_summary = self.quota_tracker.get_quota_summary(ts)
        quota_status = QuotaStatus(**quota_summary)

        output = WatchlistOutput(
            generated_at=ts.isoformat(),
            market_status=market_status,
            is_live=is_live,
            data_as_of=effective_data_as_of,
            trading_mode=self.trading_mode,
            source=source,
            warning=warning,
            funnel=funnel,
            watchlist=watchlist_stocks,
            quota_status=quota_status,
            total_screened_cloud=funnel.cloud_raw_returned,
            stage1_passed=funnel.stage0_quality_passed,
            stage2_passed=funnel.lane_momentum_candidates + funnel.lane_setup_candidates
        )

        self.output_file.parent.mkdir(parents=True, exist_ok=True)
        temp_file = self.output_file.with_suffix(f".tmp.{ts.timestamp()}")
        with open(temp_file, "w", encoding="utf-8") as f:
            f.write(output.model_dump_json(indent=2))
        temp_file.replace(self.output_file)

        return output
