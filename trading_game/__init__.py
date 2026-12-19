"""Trading game package."""

from trading_game.application.game import Game
from trading_game.bootstrap import create_game

__all__ = ["Game", "create_game"]
__version__ = "0.2.0"

