"""Backward-compatible application imports."""

from trading_game.application.game import Game
from trading_game.bootstrap import create_game
from trading_game.domain.models import Asset

__all__ = ["Asset", "Game", "create_game"]


if __name__ == "__main__":
    from trading_game.__main__ import main
    main()
