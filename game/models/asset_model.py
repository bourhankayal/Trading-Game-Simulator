"""Backward-compatible import. Use trading_game.domain.models instead."""

from trading_game.domain.models import Asset

__all__ = ["Asset"]
