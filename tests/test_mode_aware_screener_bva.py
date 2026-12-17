import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from screener.src.config import ScreenerConfig
from screener.src.schemas import FunnelStageMetrics
from screener.src.quota_tracker import QuotaTracker
from screener.src.cloud_screener import CloudScreener


def _stock(
    symbol: str,
    *,
    price: float = 25.0,
    market_cap: float = 2_000_000_000.0,
    adv_20: float = 2_000_000.0,
    change_pct: float = 3.0,
    rvol_15m: float = 1.6,
    dist_52w: float = -0.10,
    high: float | None = None,
    low: float | None = None,
    open_price: float | None = None,
):
    return {
        "symbol": symbol,
        "name": symbol,
        "price": price,
        "market_cap": market_cap,
        "adv_20": adv_20,
        "change_pct": change_pct,
        "rvol_15m": rvol_15m,
        "price_to_52w_high": dist_52w,
        "dist_52w": dist_52w,
        "high": high,
        "low": low,
        "open_price": open_price,
        "exchange": "US_NASDAQ",
    }


class TestModeAwareScreenerBVA(unittest.TestCase):
    def test_mode_presets_defined(self):
        swing = ScreenerConfig.get_mode_preset("SWING")
        day = ScreenerConfig.get_mode_preset("DAY")
        self.assertEqual(swing["cloud_min_price_to_52w_high"], -0.25)
        self.assertEqual(swing["lane_priority"], ("SETUP", "MOMENTUM"))
        self.assertIsNone(day["cloud_min_price_to_52w_high"])
        self.assertEqual(day["mom_min_rvol"], 1.50)
        self.assertEqual(day["min_volatility_pct"], 0.03)
        self.assertEqual(day["lane_priority"], ("MOMENTUM", "SETUP"))

    def test_stage0_52w_high_day_vs_swing_bva(self):
        with TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            beaten_down = _stock("US.CAT", dist_52w=-0.50, rvol_15m=2.0, change_pct=5.0)
            too_deep = _stock("US.DEEP", dist_52w=-0.66, rvol_15m=2.0, change_pct=5.0)

            cs_swing = CloudScreener(quota_tracker=tracker, output_file=tmp / "w_swing.json", trading_mode="SWING")
            f_swing = FunnelStageMetrics()
            passed_swing = cs_swing.filter_stage0_quality([beaten_down, too_deep], f_swing)
            self.assertEqual(passed_swing, [])

            cs_day = CloudScreener(quota_tracker=tracker, output_file=tmp / "w_day.json", trading_mode="DAY")
            f_day = FunnelStageMetrics()
            passed_day = cs_day.filter_stage0_quality([beaten_down, too_deep], f_day)
            self.assertEqual([s["symbol"] for s in passed_day], ["US.CAT", "US.DEEP"])

    def test_day_momentum_rvol_and_volatility_bva(self):
        with TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tracker = QuotaTracker(db_path=tmp / "quota.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs_day = CloudScreener(quota_tracker=tracker, output_file=tmp / "w_day.json", trading_mode="DAY")

            # RVOL 1.49 rejected, 1.50 accepted (with >= 3.0% intraday range)
            low_rvol = _stock("US.LOWRV", rvol_15m=1.49, change_pct=4.0, high=26.0, low=25.0, price=25.0)
            edge_rvol = _stock("US.EDGERV", rvol_15m=1.50, change_pct=4.0, high=25.75, low=25.0, price=25.0)
            low_vol = _stock("US.LOWVOL", rvol_15m=2.0, change_pct=4.0, high=25.5, low=25.0, price=25.0)

            enriched = cs_day.calculate_snapshot_metrics([low_rvol, edge_rvol, low_vol], spy_change_pct=0.0)
            funnel = FunnelStageMetrics()
            res = cs_day.evaluate_momentum_lane(enriched, funnel)
            self.assertEqual([s["symbol"] for s in res], ["US.EDGERV"])
            reasons = {d["symbol"]: d["reason"] for d in funnel.dropped_reasons}
            self.assertEqual(reasons["US.LOWRV"], "RVOL_BELOW_MOMENTUM_MIN")
            self.assertEqual(reasons["US.LOWVOL"], "VOLATILITY_BELOW_DAY_MIN")

    def test_lane_priority_and_funnel_trading_mode(self):
        with TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mom = _stock("US.MOM1", change_pct=4.0, rvol_15m=2.0, dist_52w=-0.05)
            setup = _stock("US.SET1", change_pct=0.2, rvol_15m=0.8, dist_52w=-0.03)

            t_day = QuotaTracker(db_path=tmp / "q_day.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs_day = CloudScreener(quota_tracker=t_day, output_file=tmp / "w_day.json", trading_mode="DAY")
            out_day = cs_day.process_and_save([mom, setup], spy_change_pct=0.0, source="REAL")
            self.assertEqual(out_day.funnel.trading_mode, "DAY")
            self.assertEqual([s.lane for s in out_day.watchlist], ["MOMENTUM", "SETUP"])

            t_swing = QuotaTracker(db_path=tmp / "q_swing.sqlite", max_30d_symbols=100, max_realtime_symbols=15)
            cs_swing = CloudScreener(quota_tracker=t_swing, output_file=tmp / "w_swing.json", trading_mode="SWING")
            out_swing = cs_swing.process_and_save([mom, setup], spy_change_pct=0.0, source="REAL")
            self.assertEqual(out_swing.funnel.trading_mode, "SWING")
            self.assertEqual([s.lane for s in out_swing.watchlist], ["SETUP", "MOMENTUM"])

    def test_funnel_schema_trading_mode_default_none(self):
        m = FunnelStageMetrics()
        self.assertIsNone(m.trading_mode)
        m2 = FunnelStageMetrics(trading_mode="SWING")
        self.assertEqual(m2.trading_mode, "SWING")


if __name__ == "__main__":
    unittest.main()
