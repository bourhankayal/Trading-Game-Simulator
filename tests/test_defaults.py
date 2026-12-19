from trading_game.__main__ import build_parser
from trading_game.application.game import Game
from trading_game.config import DEFAULT_START_CASH
from trading_game.domain.market import Market
from trading_game.domain.models import Asset


def test_new_games_default_to_one_hundred_thousand_for_every_competitor():
    market = Market(
        [Asset(1, "Stock", "Example", "AAA", 0.0, 0.01, 100.0, 1_000_000)],
        seed=3,
        news_probability=0,
    )

    game = Game(market)

    assert DEFAULT_START_CASH == 100_000
    assert game.portfolio.cash == DEFAULT_START_CASH
    assert all(
        opponent.portfolio.cash == DEFAULT_START_CASH
        for opponent in game.opponents.opponents
    )


def test_command_line_uses_the_shared_default_starting_cash():
    assert build_parser().parse_args([]).cash == DEFAULT_START_CASH
