"""Backward-compatible import. Use trading_game.domain.market instead."""

from trading_game.domain.market import Market, effect_from_weight, sentiment_sign

__all__ = ["Market", "effect_from_weight", "sentiment_sign"]
