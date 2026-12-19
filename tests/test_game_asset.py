from contextlib import redirect_stdout
from io import StringIO

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset


def market_factory(seed=None):
    return Market(
        [Asset(1, "Stock", "Example Corp", "AAA", 0.001, 0.01, 100.0, 1_000_000)],
        seed=seed,
        news_probability=0,
    )


def make_game():
    return Game(market_factory(1), 10_000, market_factory, seed=1)


def test_game_routes_buy_sell_and_next_commands():
    game = make_game()
    assert game.handle("BUY Stock AAA 2") is True
    assert game.portfolio.positions["AAA"][1] == 2
    assert game.handle("SELL Stock AAA 1") is True
    game.cmd_next()
    assert game.market.day == 1


def test_seed_restarts_market_without_resetting_portfolio():
    game = make_game()
    game.portfolio.positions["AAA"] = ("Stock", 3)
    game.cmd_seed(["99"])
    assert game.seed == 99
    assert game.market.day == 0
    assert game.portfolio.positions["AAA"] == ("Stock", 3)


def test_cli_output_and_exit_are_stable():
    game = make_game()
    output = StringIO()
    with redirect_stdout(output):
        game.banner()
        game.help()
    assert "TRADING GAME" in output.getvalue()
    assert "BUY" in output.getvalue()
    assert game.handle("QUIT") is False
