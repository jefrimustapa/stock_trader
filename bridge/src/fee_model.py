"""
Moomoo Fee Model for US Equities (HOM-374 / Issue #12)
Compliant with Moomoo Malaysia US Fee Schedule:
https://www.moomoo.com/my/support/topic9_136

Strict USD ($) denomination:
- Commission: 0.03% (min $0.01 per order)
- Platform Fee: $0.99 / order
- Settlement Fee: $0.003 / share (max 1% of trade value)
- SEC Fee: 0.0000206 * trade value (min $0.01, sell only)
- FINRA TAF: $0.000166 / share (min $0.01, max $8.30, sell only)
- Malaysian Stamp Duty: RM 1.00 per RM 1,000 (or fractional part thereof), converted to USD
"""

import math
import os
from typing import Dict, Any, Optional
from .config import BridgeConfig


class MoomooFeeModel:
    """
    Realistic fee calculation engine for Moomoo Malaysia trading US stocks.
    Strictly outputs all fees and thresholds in USD ($).
    """

    @classmethod
    def get_config(cls) -> Dict[str, Any]:
        return {
            "platform_fee": getattr(BridgeConfig, "MOOMOO_PLATFORM_FEE", 0.99),
            "commission_rate": getattr(BridgeConfig, "MOOMOO_COMMISSION_RATE", 0.0003),
            "commission_min": getattr(BridgeConfig, "MOOMOO_COMMISSION_MIN", 0.01),
            "settlement_fee_per_share": getattr(BridgeConfig, "MOOMOO_SETTLEMENT_FEE_PER_SHARE", 0.003),
            "settlement_fee_max_pct": getattr(BridgeConfig, "MOOMOO_SETTLEMENT_FEE_MAX_PCT", 0.01),
            "sec_fee_rate": getattr(BridgeConfig, "MOOMOO_SEC_FEE_RATE", 0.0000206),
            "sec_fee_min": getattr(BridgeConfig, "MOOMOO_SEC_FEE_MIN", 0.01),
            "finra_taf_per_share": getattr(BridgeConfig, "MOOMOO_FINRA_TAF_PER_SHARE", 0.000166),
            "finra_taf_min": getattr(BridgeConfig, "MOOMOO_FINRA_TAF_MIN", 0.01),
            "finra_taf_max": getattr(BridgeConfig, "MOOMOO_FINRA_TAF_MAX", 8.30),
            "include_stamp_duty": getattr(BridgeConfig, "MOOMOO_INCLUDE_STAMP_DUTY", True),
            "usd_myr_rate": getattr(BridgeConfig, "MOOMOO_USD_MYR_RATE", 4.45),
            "margin_interest_rate": getattr(BridgeConfig, "MOOMOO_MARGIN_INTEREST_RATE", 0.048),
            "short_interest_rate": getattr(BridgeConfig, "MOOMOO_SHORT_INTEREST_RATE", 0.06),
            "interest_day_count": getattr(BridgeConfig, "MOOMOO_INTEREST_DAY_COUNT", 360),
        }

    @classmethod
    def calculate_order_fee(
        cls,
        price: float,
        quantity: int,
        side: str = "BUY",
        include_stamp_duty: Optional[bool] = None,
        usd_myr_rate: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Calculates itemized and total order fee in USD ($) for a single leg (BUY or SELL).
        """
        if quantity <= 0 or price <= 0:
            return {
                "side": side.upper(),
                "price": price,
                "quantity": quantity,
                "trade_amount": 0.0,
                "commission": 0.0,
                "platform_fee": 0.0,
                "settlement_fee": 0.0,
                "sec_fee": 0.0,
                "finra_taf": 0.0,
                "stamp_duty_usd": 0.0,
                "total_fee": 0.0,
                "currency": "USD"
            }

        cfg = cls.get_config()
        use_stamp_duty = cfg["include_stamp_duty"] if include_stamp_duty is None else include_stamp_duty
        rate_myr = cfg["usd_myr_rate"] if usd_myr_rate is None else usd_myr_rate
        if rate_myr <= 0:
            rate_myr = 4.45

        side_clean = side.strip().upper()
        trade_amount = round(float(price) * int(quantity), 2)

        # 1. Broker Commission: 0.03% (min $0.01)
        raw_comm = trade_amount * cfg["commission_rate"]
        commission = max(cfg["commission_min"], round(raw_comm, 2))

        # 2. Platform Fee: $0.99 flat
        platform_fee = cfg["platform_fee"]

        # 3. Settlement Fee: $0.003 / share (capped at 1% of trade amount)
        raw_settlement = quantity * cfg["settlement_fee_per_share"]
        max_settlement = trade_amount * cfg["settlement_fee_max_pct"]
        settlement_fee = round(min(raw_settlement, max_settlement), 2)

        # 4. Regulatory fees (SEC & FINRA TAF apply only to SELL orders)
        sec_fee = 0.0
        finra_taf = 0.0
        if side_clean == "SELL":
            # SEC fee: 0.0000206 * trade_amount, min $0.01
            raw_sec = trade_amount * cfg["sec_fee_rate"]
            sec_fee = max(cfg["sec_fee_min"], round(raw_sec, 2))

            # FINRA TAF: $0.000166 / share, min $0.01, max $8.30
            raw_taf = quantity * cfg["finra_taf_per_share"]
            finra_taf = max(cfg["finra_taf_min"], min(cfg["finra_taf_max"], round(raw_taf, 2)))

        # 5. Malaysian Stamp Duty (converted to USD)
        # RM 1.00 for every RM 1,000 (or fractional part thereof) of trade amount
        stamp_duty_usd = 0.0
        if use_stamp_duty and trade_amount > 0:
            notional_myr = trade_amount * rate_myr
            stamp_myr = math.ceil(notional_myr / 1000.0) * 1.0
            stamp_duty_usd = round(stamp_myr / rate_myr, 2)

        total_fee = round(commission + platform_fee + settlement_fee + sec_fee + finra_taf + stamp_duty_usd, 2)

        return {
            "side": side_clean,
            "price": price,
            "quantity": quantity,
            "trade_amount": trade_amount,
            "commission": commission,
            "platform_fee": platform_fee,
            "settlement_fee": settlement_fee,
            "sec_fee": sec_fee,
            "finra_taf": finra_taf,
            "stamp_duty_usd": stamp_duty_usd,
            "total_fee": total_fee,
            "currency": "USD"
        }

    @classmethod
    def calculate_roundtrip_fee(
        cls,
        entry_price: float,
        quantity: int,
        exit_price: Optional[float] = None,
        include_stamp_duty: Optional[bool] = None,
        usd_myr_rate: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Calculates round-trip fees (BUY leg + SELL leg) in USD ($).
        If exit_price is omitted, entry_price is used as the nominal exit.
        """
        eff_exit_price = entry_price if exit_price is None else exit_price
        buy_res = cls.calculate_order_fee(
            price=entry_price,
            quantity=quantity,
            side="BUY",
            include_stamp_duty=include_stamp_duty,
            usd_myr_rate=usd_myr_rate
        )
        sell_res = cls.calculate_order_fee(
            price=eff_exit_price,
            quantity=quantity,
            side="SELL",
            include_stamp_duty=include_stamp_duty,
            usd_myr_rate=usd_myr_rate
        )
        total_roundtrip = round(buy_res["total_fee"] + sell_res["total_fee"], 2)

        return {
            "buy_fee": buy_res,
            "sell_fee": sell_res,
            "total_fee": total_roundtrip,
            "entry_price": entry_price,
            "exit_price": eff_exit_price,
            "quantity": quantity,
            "currency": "USD"
        }

    @classmethod
    def calculate_breakeven_sl(
        cls,
        entry_price: float,
        quantity: int,
        include_stamp_duty: Optional[bool] = None,
        usd_myr_rate: Optional[float] = None
    ) -> float:
        """
        Calculates dynamic Break-Even Stop Loss ($SL_{BE}$) in USD ($).
        Formula: SL_BE = Entry + (Fee_roundtrip / Quantity)
        Rounds up (ceiling to nearest cent) and iterates if necessary to guarantee
        that Net P&L >= $0.00 upon execution at SL_BE.
        """
        if quantity <= 0 or entry_price <= 0:
            return entry_price

        # Initial estimate based on round-trip fee at entry_price
        rt = cls.calculate_roundtrip_fee(
            entry_price=entry_price,
            quantity=quantity,
            exit_price=entry_price,
            include_stamp_duty=include_stamp_duty,
            usd_myr_rate=usd_myr_rate
        )
        fee_rt = rt["total_fee"]
        buffer_per_share = math.ceil((fee_rt / quantity) * 100.0) / 100.0
        sl_be = round(entry_price + buffer_per_share, 2)

        # Verification loop to strictly guarantee Net P&L >= 0.00
        buy_fee = rt["buy_fee"]["total_fee"]
        while True:
            sell_fee = cls.calculate_order_fee(
                price=sl_be,
                quantity=quantity,
                side="SELL",
                include_stamp_duty=include_stamp_duty,
                usd_myr_rate=usd_myr_rate
            )["total_fee"]
            gross_pl = (sl_be - entry_price) * quantity
            net_pl = gross_pl - (buy_fee + sell_fee)
            if round(net_pl, 2) >= 0.0:
                break
            sl_be = round(sl_be + 0.01, 2)

        return sl_be

    @classmethod
    def evaluate_fee_drag_gate(
        cls,
        entry_price: float,
        target_price: float,
        quantity: int,
        min_notional: Optional[float] = None,
        min_profit_to_fee_ratio: float = 2.0,
        max_fee_drag_pct: Optional[float] = None,
        include_stamp_duty: Optional[bool] = None,
        usd_myr_rate: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates whether a trade clears minimum notional, maximum round-trip fee-drag %,
        and expected-profit-to-fee thresholds so small allocations are not eroded by Moomoo fees.
        """
        if min_notional is None or isinstance(min_notional, bool):
            eff_min_notional = BridgeConfig.get_fee_gate_min_notional()
        else:
            try:
                parsed_min = float(min_notional)
                eff_min_notional = (
                    parsed_min
                    if (math.isfinite(parsed_min) and parsed_min > 0.0)
                    else BridgeConfig.get_fee_gate_min_notional()
                )
            except (TypeError, ValueError):
                eff_min_notional = BridgeConfig.get_fee_gate_min_notional()

        if max_fee_drag_pct is None or isinstance(max_fee_drag_pct, bool):
            eff_max_fee_drag_pct = BridgeConfig.get_fee_gate_max_fee_drag_pct()
        else:
            try:
                parsed_drag = float(max_fee_drag_pct)
                eff_max_fee_drag_pct = (
                    parsed_drag
                    if (math.isfinite(parsed_drag) and 0.0 < parsed_drag <= 10.0)
                    else BridgeConfig.get_fee_gate_max_fee_drag_pct()
                )
            except (TypeError, ValueError):
                eff_max_fee_drag_pct = BridgeConfig.get_fee_gate_max_fee_drag_pct()

        if isinstance(min_profit_to_fee_ratio, bool):
            min_profit_to_fee_ratio = 2.0
        else:
            try:
                parsed_ratio = float(min_profit_to_fee_ratio)
                min_profit_to_fee_ratio = parsed_ratio if (math.isfinite(parsed_ratio) and parsed_ratio > 0.0) else 2.0
            except (TypeError, ValueError):
                min_profit_to_fee_ratio = 2.0

        invalid_trade_input = False
        if isinstance(quantity, bool) or isinstance(entry_price, bool) or isinstance(target_price, bool):
            invalid_trade_input = True
        else:
            try:
                entry_val = float(entry_price)
                target_val = float(target_price)
                qty_val = float(quantity)
                if (
                    not math.isfinite(entry_val)
                    or not math.isfinite(target_val)
                    or not math.isfinite(qty_val)
                    or qty_val <= 0
                    or entry_val <= 0
                    or qty_val != int(qty_val)
                ):
                    invalid_trade_input = True
                else:
                    entry_price = entry_val
                    target_price = target_val
                    quantity = int(qty_val)
            except (TypeError, ValueError):
                invalid_trade_input = True

        if invalid_trade_input:
            return {
                "passed": False,
                "notional": 0.0,
                "min_notional": eff_min_notional,
                "roundtrip_fee": 0.0,
                "fee_drag_pct": 0.0,
                "max_fee_drag_pct": eff_max_fee_drag_pct,
                "expected_gross_profit": 0.0,
                "profit_to_fee_ratio": 0.0,
                "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
                "reason": "Quantity and entry price must be finite positive numbers",
            }

        notional = round(float(entry_price) * int(quantity), 2)
        if not math.isfinite(notional) or notional <= 0.0:
            return {
                "passed": False,
                "notional": 0.0,
                "min_notional": eff_min_notional,
                "roundtrip_fee": 0.0,
                "fee_drag_pct": 0.0,
                "max_fee_drag_pct": eff_max_fee_drag_pct,
                "expected_gross_profit": 0.0,
                "profit_to_fee_ratio": 0.0,
                "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
                "reason": "Order notional must be finite and positive",
            }
        rt = cls.calculate_roundtrip_fee(
            entry_price=entry_price,
            quantity=quantity,
            exit_price=target_price,
            include_stamp_duty=include_stamp_duty,
            usd_myr_rate=usd_myr_rate,
        )
        roundtrip_fee = rt["total_fee"]
        if not isinstance(roundtrip_fee, (int, float)) or isinstance(roundtrip_fee, bool) or not math.isfinite(float(roundtrip_fee)):
            return {
                "passed": False,
                "notional": notional,
                "min_notional": eff_min_notional,
                "roundtrip_fee": 0.0,
                "fee_drag_pct": 0.0,
                "max_fee_drag_pct": eff_max_fee_drag_pct,
                "expected_gross_profit": 0.0,
                "profit_to_fee_ratio": 0.0,
                "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
                "reason": "Calculated round-trip fee is invalid or non-finite",
            }
        roundtrip_fee = float(roundtrip_fee)
        raw_fee_drag_pct = (roundtrip_fee / notional) * 100.0 if notional > 0 else float("inf")
        fee_drag_pct = round(raw_fee_drag_pct, 2) if math.isfinite(raw_fee_drag_pct) else 0.0
        expected_gross_profit = round(max(0.0, (float(target_price) - float(entry_price)) * int(quantity)), 2)
        raw_profit_to_fee_ratio = (expected_gross_profit / roundtrip_fee) if roundtrip_fee > 0 else 0.0
        profit_to_fee_ratio = round(raw_profit_to_fee_ratio, 4)

        if notional < eff_min_notional:
            return {
                "passed": False,
                "notional": notional,
                "min_notional": eff_min_notional,
                "roundtrip_fee": roundtrip_fee,
                "fee_drag_pct": fee_drag_pct,
                "max_fee_drag_pct": eff_max_fee_drag_pct,
                "expected_gross_profit": expected_gross_profit,
                "profit_to_fee_ratio": profit_to_fee_ratio,
                "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
                "reason": f"Order notional ${notional:.2f} below minimum ${eff_min_notional:.2f}",
            }

        if raw_fee_drag_pct > eff_max_fee_drag_pct:
            return {
                "passed": False,
                "notional": notional,
                "min_notional": eff_min_notional,
                "roundtrip_fee": roundtrip_fee,
                "fee_drag_pct": fee_drag_pct,
                "max_fee_drag_pct": eff_max_fee_drag_pct,
                "expected_gross_profit": expected_gross_profit,
                "profit_to_fee_ratio": profit_to_fee_ratio,
                "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
                "reason": (
                    f"Round-trip fee drag {raw_fee_drag_pct:.3f}% (${roundtrip_fee:.2f} / ${notional:.2f}) "
                    f"exceeds {eff_max_fee_drag_pct:.2f}% maximum"
                ),
            }

        if roundtrip_fee <= 0 or raw_profit_to_fee_ratio < min_profit_to_fee_ratio:
            return {
                "passed": False,
                "notional": notional,
                "min_notional": eff_min_notional,
                "roundtrip_fee": roundtrip_fee,
                "fee_drag_pct": fee_drag_pct,
                "max_fee_drag_pct": eff_max_fee_drag_pct,
                "expected_gross_profit": expected_gross_profit,
                "profit_to_fee_ratio": profit_to_fee_ratio,
                "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
                "reason": (
                    f"Expected profit ${expected_gross_profit:.2f} / round-trip fee ${roundtrip_fee:.2f} "
                    f"({profit_to_fee_ratio:.2f}x) below {min_profit_to_fee_ratio:.2f}x minimum"
                ),
            }

        return {
            "passed": True,
            "notional": notional,
            "min_notional": eff_min_notional,
            "roundtrip_fee": roundtrip_fee,
            "fee_drag_pct": fee_drag_pct,
            "max_fee_drag_pct": eff_max_fee_drag_pct,
            "expected_gross_profit": expected_gross_profit,
            "profit_to_fee_ratio": profit_to_fee_ratio,
            "min_profit_to_fee_ratio": min_profit_to_fee_ratio,
            "reason": (
                f"Notional ${notional:.2f}, fee drag {fee_drag_pct:.2f}%, "
                f"and profit/fee {profit_to_fee_ratio:.2f}x pass fee-drag gate"
            ),
        }

    @classmethod
    def _calculate_daily_interest(
        cls,
        interest_type: str,
        principal: float,
        days: int = 1,
        annual_rate: Optional[float] = None,
        day_count: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Shared daily simple-interest helper for Moomoo Paper Trading Rule #16 (topic9_200).
        Safely returns interest_usd=0.0 for zero, negative, non-finite, or malformed inputs.
        """
        cfg = cls.get_config()
        default_rate = cfg["margin_interest_rate"] if interest_type == "MARGIN" else cfg["short_interest_rate"]
        raw_rate = default_rate if annual_rate is None else annual_rate
        raw_day_count = cfg["interest_day_count"] if day_count is None else day_count

        try:
            principal_f = 0.0 if isinstance(principal, bool) else float(principal)
        except (TypeError, ValueError):
            principal_f = 0.0
        try:
            rate_f = 0.0 if isinstance(raw_rate, bool) else float(raw_rate)
        except (TypeError, ValueError):
            rate_f = 0.0
        days_i = 0 if isinstance(days, bool) or not isinstance(days, int) else days
        dc_i = 0 if isinstance(raw_day_count, bool) or not isinstance(raw_day_count, int) else raw_day_count

        if (
            not math.isfinite(principal_f)
            or not math.isfinite(rate_f)
            or principal_f <= 0.0
            or rate_f <= 0.0
            or days_i <= 0
            or dc_i <= 0
        ):
            safe_principal = round(principal_f, 2) if math.isfinite(principal_f) else 0.0
            safe_rate = rate_f if math.isfinite(rate_f) else 0.0
            return {
                "interest_type": interest_type,
                "principal": safe_principal,
                "days": max(0, days_i),
                "annual_rate": safe_rate,
                "day_count": max(0, dc_i),
                "interest_usd": 0.0,
                "currency": "USD",
            }

        raw_interest = principal_f * (rate_f / dc_i) * days_i
        interest_usd = round(raw_interest, 2) if math.isfinite(raw_interest) else 0.0
        return {
            "interest_type": interest_type,
            "principal": round(principal_f, 2),
            "days": days_i,
            "annual_rate": rate_f,
            "day_count": dc_i,
            "interest_usd": interest_usd,
            "currency": "USD",
        }

    @classmethod
    def calculate_margin_interest(
        cls,
        borrowed_amount: float,
        days: int = 1,
        annual_rate: Optional[float] = None,
        day_count: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Calculates margin financing interest (default 4.8% annualized per Moomoo topic9_200 Rule #16)."""
        return cls._calculate_daily_interest(
            interest_type="MARGIN",
            principal=borrowed_amount,
            days=days,
            annual_rate=annual_rate,
            day_count=day_count,
        )

    @classmethod
    def calculate_short_interest(
        cls,
        short_notional: float,
        days: int = 1,
        annual_rate: Optional[float] = None,
        day_count: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Calculates short selling interest (default 6.0% annualized per Moomoo topic9_200 Rule #16)."""
        return cls._calculate_daily_interest(
            interest_type="SHORT",
            principal=short_notional,
            days=days,
            annual_rate=annual_rate,
            day_count=day_count,
        )
