from __future__ import annotations

import math
import random
from typing import Protocol

from trading_game.domain.models import Trade


class MarketQuotes(Protocol):
    day: int
    assets: dict

    def quote(self, type_asset: str, ticker: str) -> float: ...

    def apply_trade_impact(
        self, type_asset: str, ticker: str, qty: int, side: str, impact_pct: float
    ) -> None: ...


class Portfolio:
    """Cash, positions, transactions, savings and debt for one player."""

    def __init__(self, cash: float):
        self.cash = float(cash)
        self.start_value = float(cash)
        self.positions: dict[str, tuple[str, int]] = {}
        self.avg_buy_price: dict[str, float] = {}
        self.short_positions: dict[str, tuple[str, int]] = {}
        self.avg_short_price: dict[str, float] = {}
        self.short_collateral = 0.0
        self.short_collateral_by_ticker: dict[str, float] = {}
        self.margin_debt = 0.0
        self.total_financing_paid = 0.0
        self.trades: list[Trade] = []
        self.livret_a = 0.0
        self.livret_rate_annual = 0.03
        self.loan_balance = 0.0
        self.loan_limit = 10_000
        self.fee_rate = 0.001
        self.slippage_base_bps = 10.0
        self.total_fees_paid = 0.0
        self.total_slippage_paid = 0.0

    def reset(self, cash: float) -> None:
        self.__init__(cash)

    def get_loan_rate(self) -> float:
        return min(0.025 + int(self.loan_balance // 2_500) * 0.01, 0.15)

    def value(self, market: MarketQuotes) -> float:
        positions = sum(
            qty * market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.positions.items()
        )
        short_liability = sum(
            qty * market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.short_positions.items()
        )
        return (
            self.cash + positions + self.short_collateral - short_liability
            + self.livret_a - self.loan_balance - self.margin_debt
        )

    def gross_exposure(self, market: MarketQuotes) -> float:
        longs = sum(
            qty * market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.positions.items()
        )
        shorts = sum(
            qty * market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.short_positions.items()
        )
        return longs + shorts

    def deposit_livret(self, amount: float) -> None:
        amount = self._positive(amount)
        moved = min(amount, self.cash)
        self.cash -= moved
        self.livret_a += moved

    def withdraw_livret(self, amount: float) -> None:
        amount = self._positive(amount)
        moved = min(amount, self.livret_a)
        self.livret_a -= moved
        self.cash += moved

    def take_loan(self, amount: float) -> None:
        amount = self._positive(amount)
        if self.loan_balance + amount > self.loan_limit:
            raise ValueError("Loan limit reached")
        self.loan_balance += amount
        self.cash += amount

    def repay_loan(self, amount: float) -> None:
        amount = self._positive(amount)
        paid = min(amount, self.cash, self.loan_balance)
        if paid <= 0:
            raise ValueError("Not enough cash to repay")
        self.cash -= paid
        self.loan_balance = max(0.0, self.loan_balance - paid)

    def accrue_daily(self) -> None:
        self.livret_a *= 1.0 + self.livret_rate_annual / 365.0
        self.loan_balance *= 1.0 + self.get_loan_rate() / 365.0

    def accrue_trader_financing(self, market: MarketQuotes) -> float:
        """Charge explicit daily borrow and margin costs."""
        short_notional = sum(
            qty * market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.short_positions.items()
        )
        short_cost = short_notional * .03 / 365.0
        margin_cost = self.margin_debt * .08 / 365.0
        cost = round(short_cost + margin_cost, 2)
        self.cash -= cost
        self.total_financing_paid += cost
        return cost

    def short(
        self, market: MarketQuotes, ticker: str, asset_type: str, qty: int,
        available_units: int | None = None,
    ) -> dict:
        qty = self._quantity(qty)
        if available_units is not None and qty > max(0, int(available_units)):
            raise ValueError(f"Only {max(0, int(available_units)):,} units available to borrow")
        held_type, previous_qty = self.short_positions.get(ticker, (asset_type, 0))
        if held_type != asset_type:
            raise ValueError("Type mismatch for this ticker")
        mid = float(market.quote(asset_type, ticker))
        maximum_short_notional = max(0.0, self.value(market) * .50)
        current_short_notional = sum(
            amount * market.quote(kind, symbol)
            for symbol, (kind, amount) in self.short_positions.items()
        )
        if current_short_notional + mid * qty > maximum_short_notional + 1e-9:
            raise ValueError("Short exposure is limited to 50% of portfolio equity")
        execution, slip, impact_pct = self._execution_price(
            market, asset_type, ticker, qty, "SELL"
        )
        gross = execution * qty
        fee = gross * self.fee_rate
        if fee > self.cash + 1e-9:
            raise ValueError("Not enough free cash to pay short-sale fees")
        new_qty = previous_qty + qty
        previous_avg = self.avg_short_price.get(ticker, 0.0)
        self.cash -= fee
        self.short_collateral += gross
        self.short_collateral_by_ticker[ticker] = (
            self.short_collateral_by_ticker.get(ticker, 0.0) + gross
        )
        self.short_positions[ticker] = (asset_type, new_qty)
        self.avg_short_price[ticker] = (
            execution if previous_qty == 0
            else (previous_avg * previous_qty + execution * qty) / new_qty
        )
        market.apply_trade_impact(asset_type, ticker, qty, "SELL", impact_pct)
        self._record(market.day, ticker, asset_type, "SHORT", qty, execution, fee, slip)
        return self._trade_info(
            "SHORT", asset_type, ticker, qty, mid, execution, fee, slip, -fee
        )

    def cover(self, market: MarketQuotes, ticker: str, asset_type: str, qty: int) -> dict:
        qty = self._quantity(qty)
        held_type, held_qty = self.short_positions.get(ticker, (asset_type, 0))
        if held_type != asset_type or held_qty <= 0:
            raise ValueError("There is no short position to cover")
        if qty > held_qty:
            raise ValueError(f"Only {held_qty:,} borrowed units can be covered")
        mid = float(market.quote(asset_type, ticker))
        execution, slip, impact_pct = self._execution_price(
            market, asset_type, ticker, qty, "BUY"
        )
        gross = execution * qty
        fee = gross * self.fee_rate
        ticker_collateral = self.short_collateral_by_ticker.get(
            ticker, self.avg_short_price.get(ticker, execution) * held_qty
        )
        collateral_release = ticker_collateral * qty / held_qty
        cash_delta = collateral_release - gross - fee
        self.short_collateral = max(0.0, self.short_collateral - collateral_release)
        remaining_collateral = ticker_collateral - collateral_release
        self.cash += cash_delta
        remaining = held_qty - qty
        if remaining:
            self.short_positions[ticker] = (asset_type, remaining)
            self.short_collateral_by_ticker[ticker] = remaining_collateral
        else:
            self.short_positions.pop(ticker, None)
            self.avg_short_price.pop(ticker, None)
            self.short_collateral_by_ticker.pop(ticker, None)
        market.apply_trade_impact(asset_type, ticker, qty, "BUY", impact_pct)
        self._record(market.day, ticker, asset_type, "COVER", qty, execution, fee, slip)
        return self._trade_info(
            "COVER", asset_type, ticker, qty, mid, execution, fee, slip, cash_delta
        )

    def margin_buy(
        self, market: MarketQuotes, ticker: str, asset_type: str, qty: int,
        available_units: int | None = None, multiplier: float = 1.5,
    ) -> dict:
        qty = self._quantity(qty)
        preview_mid = float(market.quote(asset_type, ticker))
        equity = max(0.0, self.value(market))
        exposure_room = max(0.0, equity * float(multiplier) - self.gross_exposure(market))
        if preview_mid * qty > exposure_room + 1e-9:
            raise ValueError(
                f"This order exceeds {multiplier:.2f}x maximum gross exposure"
            )
        _mid, execution, _slip, _impact = self._estimated_execution_price(
            market, asset_type, ticker, qty, "BUY", slippage_multiplier=1.1
        )
        estimated_total = execution * qty * (1.0 + self.fee_rate)
        borrowed = max(0.0, estimated_total - self.cash)
        self.cash += borrowed
        self.margin_debt += borrowed
        try:
            info = self.buy(
                market, ticker, asset_type, qty, available_units=available_units
            )
        except Exception:
            self.cash -= borrowed
            self.margin_debt -= borrowed
            raise
        info["margin_borrowed"] = borrowed
        return info

    def repay_margin(self, amount: float) -> float:
        amount = self._positive(amount)
        paid = min(amount, self.cash, self.margin_debt)
        if paid <= 0:
            raise ValueError("No available cash to repay margin")
        self.cash -= paid
        self.margin_debt -= paid
        return paid

    def preview_order(
        self, market: MarketQuotes, ticker: str, asset_type: str, qty: int, side: str,
        available_units: int | None = None,
    ) -> dict:
        qty = self._quantity(qty)
        side = side.upper()
        if side not in {"BUY", "SELL"}:
            raise ValueError("Side must be BUY or SELL")

        held_type, held_qty = self.positions.get(ticker, (asset_type, 0))
        if held_type != asset_type:
            raise ValueError("Type mismatch for this ticker")
        asset = market.assets[asset_type][ticker]
        if side == "BUY":
            total_units = getattr(asset, "total_units", None)
            if total_units is not None and total_units > 0:
                available = max(0, math.floor(float(total_units)) - held_qty)
                if available_units is not None:
                    available = min(available, max(0, int(available_units)))
                if qty > available:
                    raise ValueError(f"Only {available:,} units available globally")
        elif qty > held_qty:
            raise ValueError(f"Only {held_qty:,} units available to sell")

        mid, execution, slip, impact_pct = self._estimated_execution_price(
            market, asset_type, ticker, qty, side
        )
        gross = execution * qty
        fee = gross * self.fee_rate
        total = gross + fee if side == "BUY" else gross - fee
        if side == "BUY" and total > self.cash + 1e-9:
            raise ValueError("You don't have enough money")

        resulting_qty = held_qty + qty if side == "BUY" else held_qty - qty
        ownership = asset.ownership_percent(resulting_qty)
        capital = abs(float(self.value(market)))
        capital_share_pct = 100.0 if capital <= 1e-9 else gross / capital * 100.0
        return {
            "side": side,
            "symbol": f"{asset_type}:{ticker}",
            "qty": qty,
            "mid": mid,
            "estimated_price": execution,
            "fee": fee,
            "slip_per_unit": slip,
            "slip_total": abs(slip) * qty,
            "gross": gross,
            "total": total,
            "capital_share_pct": capital_share_pct,
            "resulting_qty": resulting_qty,
            "resulting_ownership": ownership,
            "impact_pct": impact_pct,
        }

    def max_buy_quantity(
        self, market: MarketQuotes, ticker: str, asset_type: str,
        available_units: int | None = None,
    ) -> int:
        mid = float(market.quote(asset_type, ticker))
        if mid <= 0 or self.cash <= 0:
            return 0
        held_type, held_qty = self.positions.get(ticker, (asset_type, 0))
        if held_type != asset_type:
            return 0
        asset = market.assets[asset_type][ticker]
        supply_limit = math.floor(self.cash / mid)
        total_units = getattr(asset, "total_units", None)
        if total_units is not None and total_units > 0:
            supply_limit = min(
                supply_limit,
                max(0, math.floor(float(total_units)) - held_qty),
            )
            if available_units is not None:
                supply_limit = min(supply_limit, max(0, int(available_units)))

        low, high = 0, max(0, supply_limit)
        while low < high:
            candidate = (low + high + 1) // 2
            _, execution, _, _ = self._estimated_execution_price(
                market, asset_type, ticker, candidate, "BUY", slippage_multiplier=1.1
            )
            total = execution * candidate * (1.0 + self.fee_rate)
            if total <= self.cash + 1e-9:
                low = candidate
            else:
                high = candidate - 1
        return low

    def max_sell_quantity(self, ticker: str, asset_type: str) -> int:
        held_type, held_qty = self.positions.get(ticker, (asset_type, 0))
        return held_qty if held_type == asset_type else 0

    def buy(
        self, market: MarketQuotes, ticker: str, asset_type: str, qty: int,
        available_units: int | None = None,
    ) -> dict:
        qty = self._quantity(qty)
        previous_type, previous_qty = self.positions.get(ticker, (asset_type, 0))
        if previous_type != asset_type:
            raise ValueError("Type mismatch for this ticker")

        asset = market.assets[asset_type][ticker]
        total_units = getattr(asset, "total_units", None)
        if total_units is not None and total_units > 0:
            maximum = math.floor(float(total_units))
            available = max(0, maximum - previous_qty)
            if available_units is not None:
                available = min(available, max(0, int(available_units)))
            if qty > available:
                if available_units is None:
                    raise ValueError(
                        f"Only {available:,} units available "
                        f"(you own {previous_qty:,} of {maximum:,})"
                    )
                raise ValueError(
                    f"Only {available:,} units available globally "
                    f"({maximum:,} total units)"
                )

        mid = float(market.quote(asset_type, ticker))
        execution, slip, impact_pct = self._execution_price(
            market, asset_type, ticker, qty, "BUY"
        )
        gross = execution * qty
        fee = gross * self.fee_rate
        total = gross + fee
        if total > self.cash + 1e-9:
            raise ValueError("You don't have enough money")

        new_qty = previous_qty + qty
        previous_avg = self.avg_buy_price.get(ticker, 0.0)
        self.cash -= total
        self.positions[ticker] = (asset_type, new_qty)
        self.avg_buy_price[ticker] = (
            execution if previous_qty == 0
            else (previous_avg * previous_qty + execution * qty) / new_qty
        )
        market.apply_trade_impact(asset_type, ticker, qty, "BUY", impact_pct)
        self._record(market.day, ticker, asset_type, "BUY", qty, execution, fee, slip)
        return self._trade_info("BUY", asset_type, ticker, qty, mid, execution, fee, slip, -total)

    def sell(self, market: MarketQuotes, ticker: str, asset_type: str, qty: int) -> dict:
        qty = self._quantity(qty)
        if ticker not in self.positions:
            raise ValueError("You don't own this asset")
        held_type, held_qty = self.positions[ticker]
        if held_type != asset_type:
            raise ValueError("Type mismatch for this ticker")
        if qty > held_qty:
            raise ValueError("Not enough quantity to sell")

        mid = float(market.quote(asset_type, ticker))
        execution, slip, impact_pct = self._execution_price(
            market, asset_type, ticker, qty, "SELL"
        )
        gross = execution * qty
        fee = gross * self.fee_rate
        net = gross - fee
        self.cash += net
        remaining = held_qty - qty
        if remaining:
            self.positions[ticker] = (asset_type, remaining)
        else:
            self.positions.pop(ticker)
            self.avg_buy_price.pop(ticker, None)
        market.apply_trade_impact(asset_type, ticker, qty, "SELL", impact_pct)
        self._record(market.day, ticker, asset_type, "SELL", qty, execution, fee, slip)
        return self._trade_info("SELL", asset_type, ticker, qty, mid, execution, fee, slip, net)

    def stats(self, market: MarketQuotes) -> dict[str, float]:
        total = self.value(market)
        short_liability = sum(
            qty * market.quote(asset_type, ticker)
            for ticker, (asset_type, qty) in self.short_positions.items()
        )
        pnl = total - self.start_value
        roi = 100 * pnl / self.start_value if self.start_value else 0.0
        return {
            "day": market.day,
            "total_value": round(total, 2),
            "pnl": round(pnl, 2),
            "return_pct": round(roi, 2),
            "cash": round(self.cash, 2),
            "livretA": round(self.livret_a, 2),
            "loan": round(self.loan_balance, 2),
            "short_liability": round(short_liability, 2),
            "margin_debt": round(self.margin_debt, 2),
            "gross_exposure": round(self.gross_exposure(market), 2),
        }

    def _execution_price(self, market, asset_type, ticker, qty, side):
        rng = getattr(market, "rng", random)
        _, execution, signed_slip, impact_pct = self._estimated_execution_price(
            market,
            asset_type,
            ticker,
            qty,
            side,
            slippage_multiplier=rng.uniform(0.9, 1.1),
        )
        return execution, signed_slip, impact_pct

    def _estimated_execution_price(
        self, market, asset_type, ticker, qty, side, slippage_multiplier=1.0
    ):
        mid = float(market.quote(asset_type, ticker))
        volume = float(getattr(market.assets[asset_type][ticker], "volume", 0.0))
        impact = math.sqrt(qty / (volume + 1.0))
        slip_pct = max(
            0.0,
            self.slippage_base_bps / 10_000 * impact * float(slippage_multiplier),
        )
        signed_slip = mid * slip_pct * (1 if side == "BUY" else -1)
        return mid, mid + signed_slip, signed_slip, slip_pct * 0.2

    def _record(self, day, ticker, asset_type, side, qty, price, fee, slip):
        self.total_fees_paid += fee
        self.total_slippage_paid += abs(slip) * qty
        self.trades.append(Trade(day, f"{asset_type}:{ticker}", side, qty, price))

    @staticmethod
    def _trade_info(side, asset_type, ticker, qty, mid, price, fee, slip, cash_delta):
        return {
            "side": side, "symbol": f"{asset_type}:{ticker}", "qty": qty,
            "mid": mid, "exec_price": price, "fee": fee,
            "slip_per_unit": slip, "slip_total": slip * qty,
            "total_cash_delta": cash_delta,
        }

    @staticmethod
    def _positive(amount: float) -> float:
        amount = float(amount)
        if amount <= 0:
            raise ValueError("Amount must be > 0")
        return amount

    @staticmethod
    def _quantity(qty: int) -> int:
        qty = int(qty)
        if qty <= 0:
            raise ValueError("Quantity must be > 0")
        return qty
