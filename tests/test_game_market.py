import math

import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset, NewsEffect


def make_asset(ticker="AAA", price=100.0):
    return Asset(1, "Stock", "Example Corp", ticker, 0.001, 0.01, price, 1_000_000)


class FixedNews:
    def pick(self, day, ticker, rng):
        del day, ticker, rng
        return "Record profit growth", 2.0, 3


def test_market_is_seeded_and_updates_prices():
    first = Market([make_asset()], seed=42, news_probability=0)
    second = Market([make_asset()], seed=42, news_probability=0)
    first.step()
    second.step()
    assert first.snapshot() == second.snapshot()
    assert first.quote("Stock", "AAA") != 100


def test_market_spawns_typed_news():
    market = Market([make_asset()], seed=1, news_source=FixedNews(), news_probability=1)
    news = market.maybe_spawn_news()
    assert isinstance(news, NewsEffect)
    assert news.ticker == "AAA"
    assert 4 <= news.days_remaining <= 5
    assert news.initial_shock != 0


def test_quote_and_trade_impact():
    market = Market([make_asset()], news_probability=0)
    market.apply_trade_impact("Stock", "AAA", 10, "BUY", 0.01)
    assert market.quote("Stock", "AAA") == 101
    with pytest.raises(ValueError, match="Unknown pair"):
        market.quote("Stock", "MISSING")


def test_total_quantity_moves_price_once_from_its_base_100_reference():
    asset = Asset(1, "Stock", "Company", "RES", 0.0, 0.0, 100.0, 1_000, 1_000)
    market = Market([asset], seed=3, news_probability=0)
    assert market.supply_index("Stock", "RES") == pytest.approx(100.0)

    market.change_total_quantity("Stock", "RES", -100)
    assert market.supply_index("Stock", "RES") == pytest.approx(90.0)
    for _ in range(5):
        market.step()

    shortage = math.log(1_000 / 900)
    expected_factor = math.exp(0.5 * shortage + 0.25 * shortage ** 2)
    assert asset.price == pytest.approx(100 * expected_factor, abs=.06)
    settled_price = asset.price
    market.step()
    assert asset.price == settled_price

    market.change_total_quantity("Stock", "RES", 100)
    for _ in range(5):
        market.step()
    assert market.supply_index("Stock", "RES") == pytest.approx(100.0)
    assert asset.price == pytest.approx(100.0, abs=.08)


def test_large_supply_change_is_capped_on_its_first_day():
    asset = Asset(1, "Commodities", "Resource", "RES", 0.0, 0.0, 100.0, 1_000, 1_000)
    market = Market([asset], seed=3, news_probability=0)
    market.change_total_quantity("Commodities", "RES", -900)

    market.step()

    assert asset.price == pytest.approx(110.00, abs=.01)


@pytest.mark.parametrize("total_units", (300, 500, 2_000))
def test_commodities_use_the_stronger_bidirectional_king_response(total_units):
    asset = Asset(1, "Commodities", "Resource", "RES", 0, 0, 100, 1_000, 1_000)
    market = Market([asset], seed=3, news_probability=0)
    market.change_total_quantity("Commodities", "RES", total_units - 1_000)

    for _ in range(20):
        market.step()

    shortage = math.log(1_000 / total_units)
    expected_factor = math.exp(
        1.6 * (0.5 * shortage + 0.25 * shortage * abs(shortage))
    )
    assert asset.price == pytest.approx(100 * expected_factor, abs=.15)
    settled = asset.price
    market.step()
    assert asset.price == settled


def test_game_rejects_supply_destruction_below_combined_holdings():
    asset = Asset(1, "Stock", "Limited", "AAA", 0, 0, 10, 1_000, 10)
    market = Market([asset], seed=3, news_probability=0)
    game = Game(market, 1_000, seed=3)
    game.portfolio.buy(market, "AAA", "Stock", 3)

    with pytest.raises(ValueError, match="cannot fall below"):
        game.change_total_quantity("Stock", "AAA", -8)

    assert asset.total_units == 10
