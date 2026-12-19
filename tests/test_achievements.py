from trading_game.application.game import Game
from trading_game.domain.achievements import (
    ACHIEVEMENTS,
    ACHIEVEMENT_CATEGORIES,
    achievement_metrics,
)
from trading_game.domain.market import Market
from trading_game.domain.models import Asset
from trading_game.infrastructure.savegames import JsonSaveGameRepository


def market_factory(seed=None):
    return Market(
        [
            Asset(
                1, "Stock", "Example Corp", "AAA",
                0.001, 0.01, 100.0, 1_000_000, 1_000,
            )
        ],
        seed=seed,
        news_probability=0,
    )


def make_game(save_store=None):
    return Game(
        market_factory(1),
        100_000,
        market_factory,
        seed=1,
        save_store=save_store,
    )


def test_achievement_catalog_is_large_and_structured():
    assert len(ACHIEVEMENTS) == 45
    assert {definition.category for definition in ACHIEVEMENTS} == set(ACHIEVEMENT_CATEGORIES)
    assert len({definition.id for definition in ACHIEVEMENTS}) == len(ACHIEVEMENTS)


def test_trading_achievements_unlock_and_remain_unlocked():
    game = make_game()

    game.cmd_buy(["Stock", "AAA", "2"])
    assert "first_buy" in game.achievements.unlocked_days

    pending = game.achievements.drain_newly_unlocked()
    assert "first_buy" in {definition.id for definition in pending}
    assert game.achievements.drain_newly_unlocked() == []

    game.cmd_sell(["Stock", "AAA", "2"])
    assert "first_sell" in game.achievements.unlocked_days
    assert "first_buy" in game.achievements.unlocked_days


def test_holding_days_uses_the_first_purchase_of_a_current_position():
    game = make_game()
    game.cmd_buy(["Stock", "AAA", "1"])
    game.market.day = 5
    game.cmd_buy(["Stock", "AAA", "1"])
    game.market.day = 8

    assert achievement_metrics(game)["holding_days"] == 8


def test_holding_days_restart_after_a_position_is_closed():
    game = make_game()
    game.cmd_buy(["Stock", "AAA", "1"])
    game.market.day = 3
    game.cmd_sell(["Stock", "AAA", "1"])
    game.market.day = 5
    game.cmd_buy(["Stock", "AAA", "1"])
    game.market.day = 8

    assert achievement_metrics(game)["holding_days"] == 3


def test_achievements_are_saved_and_restored(tmp_path):
    store = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = make_game(store)
    game.cmd_buy(["Stock", "AAA", "2"])
    game.cmd_save(metadata={"screen": "achievements"})

    restored = make_game(store)
    metadata = restored.cmd_load()

    assert "first_buy" in restored.achievements.unlocked_days
    assert metadata == {"screen": "achievements"}
