import random
from types import SimpleNamespace

import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset
from trading_game.domain.portfolio import Portfolio


class DummyMarket:
    def __init__(self, price=100.0, volume=1_000_000, total_units=None):
        self.day = 0
        self.rng = random.Random(7)
        self.assets = {
            "Stock": {
                "AAA": SimpleNamespace(
                    price=price,
                    volume=volume,
                    total_units=total_units,
                    ownership_percent=lambda quantity: (
                        None if not total_units else quantity / total_units * 100
                    ),
                )
            }
        }

    def quote(self, asset_type, ticker):
        return self.assets[asset_type][ticker].price

    def apply_trade_impact(self, asset_type, ticker, qty, side, impact_pct):
        del qty
        direction = 1 if side == "BUY" else -1
        self.assets[asset_type][ticker].price *= 1 + direction * impact_pct


def test_buy_and_sell_include_costs_and_update_positions():
    market = DummyMarket()
    portfolio = Portfolio(1_000)

    purchase = portfolio.buy(market, "AAA", "Stock", 5)
    assert purchase["fee"] > 0
    assert purchase["exec_price"] >= purchase["mid"]
    assert portfolio.positions["AAA"] == ("Stock", 5)

    sale = portfolio.sell(market, "AAA", "Stock", 2)
    assert sale["exec_price"] <= sale["mid"]
    assert portfolio.positions["AAA"] == ("Stock", 3)
    assert len(portfolio.trades) == 2


def test_bank_operations_and_daily_interest():
    portfolio = Portfolio(1_000)
    portfolio.deposit_livret(250)
    portfolio.take_loan(500)
    portfolio.accrue_daily()
    assert portfolio.livret_a > 250
    assert portfolio.loan_balance > 500
    portfolio.repay_loan(100)
    assert portfolio.loan_balance < 500


def test_portfolio_validates_orders():
    market = DummyMarket()
    portfolio = Portfolio(50)
    with pytest.raises(ValueError, match="enough money"):
        portfolio.buy(market, "AAA", "Stock", 1)
    with pytest.raises(ValueError, match="don't own"):
        portfolio.sell(market, "AAA", "Stock", 1)


def test_buy_cannot_exceed_the_asset_total_quantity():
    market = DummyMarket(price=1.0, total_units=10)
    portfolio = Portfolio(1_000)

    portfolio.buy(market, "AAA", "Stock", 7)
    portfolio.buy(market, "AAA", "Stock", 3)

    with pytest.raises(ValueError, match=r"Only 0 units available.*10 of 10"):
        portfolio.buy(market, "AAA", "Stock", 1)
    assert portfolio.positions["AAA"] == ("Stock", 10)


def test_order_preview_is_pure_and_reports_all_estimated_costs():
    market = DummyMarket(price=100.0, volume=10_000, total_units=100)
    portfolio = Portfolio(1_000)
    rng_state = market.rng.getstate()

    preview = portfolio.preview_order(market, "AAA", "Stock", 1, "BUY")

    assert market.rng.getstate() == rng_state
    assert preview["estimated_price"] >= preview["mid"]
    assert preview["fee"] > 0
    assert preview["slip_total"] > 0
    assert preview["total"] == pytest.approx(preview["gross"] + preview["fee"])
    assert preview["capital_share_pct"] > 5
    assert preview["resulting_ownership"] == 1


def test_max_order_quantities_respect_cash_supply_and_holdings():
    market = DummyMarket(price=100.0, volume=10_000, total_units=10)
    portfolio = Portfolio(1_000)

    assert portfolio.max_buy_quantity(market, "AAA", "Stock") == 9
    portfolio.buy(market, "AAA", "Stock", 4)
    assert portfolio.max_sell_quantity("AAA", "Stock") == 4
    assert portfolio.max_buy_quantity(market, "AAA", "Stock") <= 6


def test_player_orders_use_supply_remaining_after_rival_holdings():
    market = Market(
        [Asset(1, "Stock", "Limited Corp", "AAA", 0.0, 0.01, 1.0, 1_000, 10)],
        seed=3,
        news_probability=0,
    )
    game = Game(market, 1_000, seed=4)
    rival = game.opponents.opponents[0].portfolio
    rival.positions["AAA"] = ("Stock", 7)
    rival.avg_buy_price["AAA"] = 1.0

    assert game.available_units("Stock", "AAA") == 3
    assert game.max_player_buy_quantity("AAA", "Stock") == 3
    with pytest.raises(ValueError, match="3 units available globally"):
        game.preview_player_order("AAA", "Stock", 4, "BUY")

    game.cmd_buy(["Stock", "AAA", "3"])

    assert game.available_units("Stock", "AAA") == 0
    assert sum(
        portfolio.positions.get("AAA", ("Stock", 0))[1]
        for portfolio in game.participant_portfolios()
    ) == 10
    with pytest.raises(ValueError, match="0 units available globally"):
        game.cmd_buy(["Stock", "AAA", "1"])


def test_selling_units_returns_them_to_global_supply():
    market = Market(
        [Asset(1, "Stock", "Limited Corp", "AAA", 0.0, 0.01, 1.0, 1_000, 10)],
        seed=3,
        news_probability=0,
    )
    game = Game(market, 1_000, seed=4)
    game.opponents.REACTION_CHANCES = {
        strategy: 0.0 for strategy in game.opponents.REACTION_CHANCES
    }
    game.portfolio.buy(market, "AAA", "Stock", 10)

    assert game.available_units("Stock", "AAA") == 0
    game.cmd_sell(["Stock", "AAA", "4"])
    assert game.available_units("Stock", "AAA") == 4


def test_stats_are_derived_from_start_value():
    market = DummyMarket()
    portfolio = Portfolio(1_000)
    portfolio.positions["AAA"] = ("Stock", 2)
    stats = portfolio.stats(market)
    assert stats["total_value"] == 1_200
    assert stats["return_pct"] == 20
