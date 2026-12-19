"""Backward-compatible imports. Use trading_game.domain instead."""

from trading_game.domain.models import Trade
from trading_game.domain.portfolio import Portfolio

__all__ = ["Portfolio", "Trade"]
