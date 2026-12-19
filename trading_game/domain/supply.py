from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any


def held_quantity(portfolios: Iterable[Any], asset_type: str, ticker: str) -> int:
    """Return the quantity held by every participant for one market asset."""
    total = 0
    for portfolio in portfolios:
        held_type, quantity = portfolio.positions.get(ticker, (asset_type, 0))
        if held_type == asset_type:
            total += int(quantity)
        short_type, borrowed = getattr(portfolio, "short_positions", {}).get(
            ticker, (asset_type, 0)
        )
        if short_type == asset_type:
            total += int(borrowed)
    return total


def available_quantity(
    market: Any,
    portfolios: Iterable[Any],
    asset_type: str,
    ticker: str,
) -> int | None:
    """Return globally available units, or None when supply is unknown."""
    asset = market.assets[asset_type][ticker]
    total_units = getattr(asset, "total_units", None)
    if total_units is None or total_units <= 0:
        return None
    maximum = math.floor(float(total_units))
    return max(0, maximum - held_quantity(portfolios, asset_type, ticker))


def validate_global_supply(market: Any, portfolios: Iterable[Any]) -> None:
    """Reject a state whose combined holdings exceed an asset's total supply."""
    participants = tuple(portfolios)
    for portfolio in participants:
        for ticker, (_asset_type, quantity) in portfolio.positions.items():
            if int(quantity) < 0:
                raise ValueError(f"Negative holding for {ticker}")
        for ticker, (_asset_type, quantity) in getattr(
            portfolio, "short_positions", {}
        ).items():
            if int(quantity) < 0:
                raise ValueError(f"Negative borrowed quantity for {ticker}")

    for asset_type, assets in market.assets.items():
        for ticker, asset in assets.items():
            total_units = getattr(asset, "total_units", None)
            if total_units is None or total_units <= 0:
                continue
            maximum = math.floor(float(total_units))
            held = held_quantity(participants, asset_type, ticker)
            if held > maximum:
                raise ValueError(
                    f"Combined holdings for {asset_type}:{ticker} exceed total supply "
                    f"({held:,} held of {maximum:,})"
                )
