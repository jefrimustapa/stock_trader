import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class PositionReconciler:
    """
    Periodic 60-second reconciliation daemon.
    1. Compares broker position state vs local memory/database.
    2. Injects Hard Stop Loss orders (DAY or GTC based on TRADING_MODE) if unprotected position detected.
    3. Trailing stop and volatility surge detection (> 2.5x ATR) for SWING mode.
    4. Emits 5-second heartbeats to sentinel_status.json with trading_mode badge.
    """

    def __init__(self, status_file: Path, check_interval: int = 60, heartbeat_interval: int = 5, trading_mode: str = "DAY"):
        self.status_file = status_file
        self.check_interval = check_interval
        self.heartbeat_interval = heartbeat_interval
        self.trading_mode = trading_mode.upper() if trading_mode else "DAY"
        self._running = False
        self._positions: Dict[str, Dict[str, Any]] = {}

    def emit_heartbeat(self, status: str = "ACTIVE") -> None:
        """Writes 5s sentinel pulse."""
        self.status_file.parent.mkdir(parents=True, exist_ok=True)
        live_mode = self.trading_mode
        try:
            from .config import BridgeConfig
            live_mode = BridgeConfig.get_trading_mode()
        except Exception:
            pass
        data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": status,
            "trading_mode": live_mode,
            "managed_positions": len(self._positions),
            "reconciliation_active": self._running
        }
        temp_file = self.status_file.with_suffix(".tmp")
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        temp_file.replace(self.status_file)

    def reconcile_positions(
        self,
        broker_positions: List[Dict[str, Any]],
        broker_orders: List[Dict[str, Any]],
        atrs: Optional[Dict[str, float]] = None,
        swing_lows: Optional[Dict[str, float]] = None,
        swing_highs: Optional[Dict[str, float]] = None
    ) -> List[Dict[str, Any]]:
        """
        Detects open positions (Long qty > 0 or Short qty < 0) without protective Hard Stop Loss orders.
        Returns list of injected SL corrections with DAY or GTC time-in-force.
        Anti-Stop-Hunt Protection: Uses structural swing lows (Long) / swing highs (Short)
        and 1.5x ATR volatility buffer to prevent smart money liquidity sweep traps.
        """
        corrections = []
        sl_symbols = set()

        # Identify existing STOP_LOSS orders
        for order in broker_orders:
            if order.get("order_type") in ("STOP", "STOP_LIMIT", "STOP_LOSS") and order.get("status") in ("SUBMITTED", "PENDING"):
                sl_symbols.add(order.get("symbol"))

        # Check each open position (Long or Short)
        from .config import BridgeConfig
        enforce_mode_exit = BridgeConfig.get_mode_exit_enforcement_enabled()
        active_mode = BridgeConfig.get_trading_mode() if enforce_mode_exit else self.trading_mode

        for pos in broker_positions:
            symbol = pos["symbol"]
            qty = pos.get("quantity", 0)
            if qty != 0 and symbol not in sl_symbols:
                is_short = qty < 0
                abs_qty = abs(qty)
                raw_pos_mode = str(pos.get("trading_mode") or "").strip().upper()
                pos_mode = raw_pos_mode if raw_pos_mode in ("DAY", "SWING") else active_mode
                time_in_force = "GTC" if pos_mode == "SWING" else "DAY"
                logger.warning(
                    "RECONCILIATION ALERT: Open %s position in %s has NO protective Hard Stop Loss. Injecting emergency SL (%s).",
                    "SHORT" if is_short else "LONG",
                    symbol,
                    time_in_force
                )
                entry_price = float(pos.get("entry_price", 100.0))

                # Volatility buffer calculation (1.5x ATR_14)
                atr = atrs.get(symbol) if atrs and symbol in atrs else None
                if not atr or atr <= 0:
                    atr = max(0.10, round(entry_price * 0.03, 2))
                sl_buffer = round(1.5 * atr, 2)

                if is_short:
                    structural_high = swing_highs.get(symbol) if swing_highs and symbol in swing_highs else None
                    anchor = structural_high if (structural_high is not None and structural_high > 0) else entry_price
                    default_sl_price = round(anchor + sl_buffer, 2)
                else:
                    structural_low = swing_lows.get(symbol) if swing_lows and symbol in swing_lows else None
                    anchor = structural_low if (structural_low is not None and structural_low > 0) else entry_price
                    default_sl_price = round(max(0.01, anchor - sl_buffer), 2)

                correction = {
                    "action": "INJECT_STOP_LOSS",
                    "symbol": symbol,
                    "quantity": abs_qty,
                    "order_side": "BUY" if is_short else "SELL",
                    "stop_price": default_sl_price,
                    "atr": atr,
                    "time_in_force": time_in_force,
                    "trading_mode": active_mode,
                    "reason": "MISSING_PROTECTIVE_STOP_LOSS"
                }
                corrections.append(correction)

        return corrections

    def check_volatility_alerts(
        self,
        current_prices: Dict[str, float],
        reference_prices: Dict[str, float],
        atrs: Dict[str, float],
        threshold_multiplier: float = 2.5
    ) -> List[Dict[str, Any]]:
        """
        Detects extraordinary price movements (> 2.5x ATR) to trigger immediate wake.
        Particularly crucial in SWING mode for overnight/intraday gap defense.
        """
        alerts = []
        for symbol, curr_p in current_prices.items():
            ref_p = reference_prices.get(symbol)
            atr = atrs.get(symbol, 0.0)
            if ref_p is not None and atr > 0.0:
                price_delta = abs(curr_p - ref_p)
                if price_delta > (threshold_multiplier * atr):
                    alerts.append({
                        "symbol": symbol,
                        "current_price": curr_p,
                        "reference_price": ref_p,
                        "delta": round(price_delta, 2),
                        "atr": atr,
                        "multiplier": round(price_delta / atr, 2),
                        "alert": "VOLATILITY_SURGE_EXCEEDED"
                    })
        return alerts

    async def run_heartbeat_loop(self) -> None:
        """Background task emitting heartbeats every 5 seconds."""
        while self._running:
            try:
                self.emit_heartbeat("ACTIVE")
            except Exception as e:
                logger.error("Heartbeat error: %s", e)
            await asyncio.sleep(self.heartbeat_interval)

    async def run_reconciliation_loop(self) -> None:
        """Background task executing reconciliation and L4 Exit Sentinel every 60 seconds."""
        while self._running:
            try:
                logger.info("Executing periodic 60s position reconciliation and L4 Exit Sentinel check...")
                from .config import BridgeConfig
                self.trading_mode = BridgeConfig.get_trading_mode()
                from .agent_pipeline import get_agent_pipeline
                pipeline = get_agent_pipeline()
                pipeline.sync_broker_orders()
                pipeline.evaluate_exit_sentinel()
            except Exception as e:
                logger.error("Reconciliation cycle error: %s", e)
            await asyncio.sleep(self.check_interval)

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False
        try:
            self.emit_heartbeat("STOPPED")
        except Exception:
            pass
