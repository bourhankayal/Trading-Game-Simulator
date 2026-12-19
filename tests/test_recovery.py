import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset


def make_game(cash=1_000):
    market = Market(
        [Asset(1, "Stock", "Example", "AAA", 0.0, 0.01, 100.0, 1_000)],
        seed=7,
        news_probability=0,
    )
    return Game(market, 1_000, seed=7) if cash == 1_000 else _with_cash(market, cash)


def _with_cash(market, cash):
    game = Game(market, 1_000, seed=7)
    game.portfolio.cash = cash
    return game


def test_recovery_limits_are_one_quarter_of_casino_limits():
    game = make_game(cash=40_000)
    status = game.recovery_status()
    assert status["multiplier"] == 1
    assert status["per_game_cap"] == 25
    assert status["daily_cap"] == 100

    reward = game.award_recovery_game("Clicker", 50, "perfect")
    assert reward == 25
    assert game.portfolio.cash == 40_025

    assert game.recovery.reward_limits(100_000) == (25, 125)
    assert game.recovery.reward_limits(300_000) == (50, 200)


def test_recovery_daily_reward_is_capped_and_resets_next_day():
    game = make_game(cash=40_000)
    for _ in range(4):
        assert game.award_recovery_game("Clicker", 100, "perfect") == 25
    assert game.award_recovery_game("Memory", 20, "perfect") == 0

    game.market.day += 1
    assert game.recovery_status()["remaining"] == 100


def test_recovery_arcade_stays_available_above_double_starting_capital():
    game = make_game(cash=300_000)
    assert game.recovery_status()["locked"] is False
    assert game.award_recovery_game("Reaction", 100, "fast") == 50


def test_memory_game_generates_nine_figures_by_default():
    game = make_game()
    sequence = game.recovery.memory_sequence()

    assert len(sequence) == 9
    assert set(sequence) <= set("123456")
