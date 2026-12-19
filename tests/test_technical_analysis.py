import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset
from trading_game.domain.technical_analysis import TechnicalAnalysisService


def rising_history(points=40):
    return [(day, 100.0 + day * 1.25) for day in range(points)]


def test_analysis_calculates_real_indicators_and_explains_a_rising_series():
    report = TechnicalAnalysisService.analyze("Stock:AAA", rising_history())

    assert report.history_points == 40
    assert report.indicators["MA 10"] == pytest.approx(
        sum(price for _day, price in rising_history()[-10:]) / 10
    )
    assert report.indicators["RSI 14"] == 100
    assert report.score > 0
    assert report.bullish_signals
    assert "not a prediction" in report.summary


def test_market_records_history_and_regular_players_need_the_upgrade():
    market = Market(
        [Asset(1, "Stock", "Alpha", "AAA", .001, .01, 100, 1_000)],
        seed=5, news_probability=0,
    )
    game = Game(market, player_name="Someone")
    for _ in range(5):
        market.step()

    assert len(market.price_history["Stock:AAA"]) == 6
    with pytest.raises(ValueError, match="Technical Analysis Station"):
        game.technical_report("Stock", "AAA")

    game.progression.purchased_days["TP1"] = market.day
    assert game.technical_report("Stock", "AAA")["history_points"] == 6


def test_admin_analysis_history_survives_save_round_trip(tmp_path):
    from trading_game.infrastructure.savegames import JsonSaveGameRepository

    repository = JsonSaveGameRepository(tmp_path / "save.json")
    market = Market(
        [Asset(1, "Stock", "Alpha", "AAA", .001, .01, 100, 1_000)],
        seed=7, news_probability=0,
    )
    game = Game(market, save_store=repository, player_name="BK")
    for _ in range(35):
        market.step()
    repository.save(game)

    restored = Game(
        Market([Asset(1, "Stock", "Alpha", "AAA", .001, .01, 100, 1_000)]),
        save_store=repository,
    )
    repository.load(restored)

    assert restored.player_name == "BK"
    assert restored.admin_mode
    assert len(restored.market.price_history["Stock:AAA"]) == 36
    assert restored.technical_report("Stock", "AAA")["indicators"]["MA 30"] is not None
