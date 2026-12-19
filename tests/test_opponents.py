import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset, Trade
from trading_game.domain.opponents import OpponentManager
from trading_game.domain.portfolio import Portfolio


def make_market():
    return Market(
        [
            Asset(1, "Bond", "Safe Bond", "SAFE", 0.0, 0.002, 100.0, 1_000_000),
            Asset(2, "Stock", "Rising Corp", "UP", 0.0, 0.02, 100.0, 1_000_000),
            Asset(3, "Stock", "Falling Corp", "DOWN", 0.0, 0.02, 100.0, 1_000_000),
        ],
        seed=5,
        news_probability=0,
    )


def test_rivals_use_distinct_strategies_and_one_daily_opportunity():
    market = make_market()
    manager = OpponentManager(10_000, seed=7)
    manager.observe(market)

    market.day = 1
    market.assets["Stock"]["UP"].price = 101.0
    market.assets["Stock"]["DOWN"].price = 99.0
    manager.take_turn(market)

    prudent, momentum, contrarian = manager.opponents
    assert len(prudent.portfolio.trades) == 1
    assert len(momentum.portfolio.trades) == 1
    assert len(contrarian.portfolio.trades) == 1

    market.day = 2
    market.assets["Stock"]["UP"].price = 103.0
    market.assets["Stock"]["DOWN"].price = 97.0
    manager.take_turn(market)

    assert momentum.last_action.startswith("SELL")
    assert contrarian.portfolio.positions["DOWN"][1] > 0
    trade_counts = [len(opponent.portfolio.trades) for opponent in manager.opponents]

    assert manager.take_turn(market) == []
    assert [len(opponent.portfolio.trades) for opponent in manager.opponents] == trade_counts


def test_rivals_can_react_to_player_orders_but_never_exceed_three_daily_trades():
    market = make_market()
    manager = OpponentManager(10_000, seed=7)
    manager.REACTION_CHANCES = {strategy: 1.0 for strategy in manager.REACTION_CHANCES}
    manager.observe(market)
    market.day = 1
    manager.take_turn(market)

    for _ in range(5):
        manager.react_to_player_trade(market)

    assert all(opponent.actions_today == 3 for opponent in manager.opponents)
    assert all(len(opponent.portfolio.trades) == 3 for opponent in manager.opponents)


def test_successful_player_orders_trigger_rival_opportunities():
    game = Game(make_market(), 10_000, seed=7)
    game.opponents.REACTION_CHANCES = {
        strategy: 1.0 for strategy in game.opponents.REACTION_CHANCES
    }

    for _ in range(4):
        game.cmd_buy(["Bond", "SAFE", "1"])

    assert all(opponent.actions_today == 3 for opponent in game.opponents.opponents)


def test_momentum_skips_an_unaffordable_favorite_for_an_executable_opportunity():
    market = Market(
        [
            Asset(1, "Stock", "Expensive", "BIG", 0.0, 0.02, 4_000.0, 1_000_000),
            Asset(2, "Stock", "Affordable", "SMALL", 0.0, 0.02, 50.0, 1_000_000),
        ],
        seed=5,
        news_probability=0,
    )
    manager = OpponentManager(1_000, seed=7)
    manager.observe(market)
    market.day = 1
    market.assets["Stock"]["BIG"].price = 4_500.0
    market.assets["Stock"]["SMALL"].price = 52.0
    manager.observe(market)
    market.day = 2
    market.assets["Stock"]["BIG"].price = 5_000.0
    market.assets["Stock"]["SMALL"].price = 55.0

    manager.take_turn(market)

    momentum = next(item for item in manager.opponents if item.strategy == "Momentum")
    assert "BIG" not in momentum.portfolio.positions
    assert momentum.portfolio.positions["SMALL"][1] > 0
    assert momentum.last_action.startswith("BUY")


def test_leaderboard_contains_player_and_all_rivals_in_value_order():
    market = make_market()
    manager = OpponentManager(10_000, seed=8)
    player = Portfolio(12_000)

    rows = manager.leaderboard(market, player)

    assert [row["rank"] for row in rows] == [1, 2, 2, 2]
    assert rows[0]["id"] == "player"
    assert {row["strategy"] for row in rows[1:]} == {"Prudent", "Momentum", "Contrarian"}
    assert all(rows[index]["value"] >= rows[index + 1]["value"] for index in range(3))

    tied_rows = manager.leaderboard(market, Portfolio(10_000))
    assert [row["rank"] for row in tied_rows] == [1, 1, 1, 1]


def test_rivals_cannot_buy_more_than_the_supply_left_by_the_player():
    market = Market(
        [Asset(1, "Bond", "Limited Bond", "TINY", 0.0, 0.002, 1.0, 1_000, 5)],
        seed=5,
        news_probability=0,
    )
    game = Game(market, 1_000, seed=7)
    game.portfolio.buy(market, "TINY", "Bond", 4)
    market.day = 1

    game.opponents.take_turn(market, game.available_units)

    combined = sum(
        portfolio.positions.get("TINY", ("Bond", 0))[1]
        for portfolio in game.participant_portfolios()
    )
    assert combined == 5
    assert game.available_units("Bond", "TINY") == 0


def test_rivals_resolve_independent_brain_teasers_once_per_milestone():
    market = make_market()
    manager = OpponentManager(10_000, seed=17)
    market.day = 40
    cash_before = {
        opponent.id: opponent.portfolio.cash for opponent in manager.opponents
    }

    results = manager.resolve_brain_teaser_milestone(market)

    assert len(results) == 3
    assert {result["opponent_id"] for result in results} == {
        "prudent", "momentum", "contrarian"
    }
    for result in results:
        opponent = next(
            item for item in manager.opponents
            if item.id == result["opponent_id"]
        )
        assert opponent.portfolio.cash == cash_before[opponent.id] + result["reward"]
        assert "BRAIN TEASER" in opponent.last_action
        assert (result["reward"] > 0) is result["success"]
    assert manager.last_brain_teaser_day == 40
    assert manager.resolve_brain_teaser_milestone(market) == []


def test_rival_brain_teaser_probabilities_are_balanced_by_strategy():
    manager = OpponentManager(10_000, seed=1)
    expected = {
        "Prudent": (0.8975, 0.02525),
        "Momentum": (0.82, 0.0253),
        "Contrarian": (0.715, 0.0240875),
    }

    for strategy, weights in manager.BRAIN_TEASER_DIFFICULTY_WEIGHTS.items():
        overall_win = sum(
            weights[level]
            * manager.BRAIN_TEASER_SUCCESS_CHANCES[strategy][level]
            for level in weights
        )
        expected_reward = sum(
            weights[level]
            * manager.BRAIN_TEASER_SUCCESS_CHANCES[strategy][level]
            * {"easy": 0.01, "intermediate": 0.025, "difficult": 0.05}[level]
            for level in weights
        )

        assert sum(weights.values()) == 1
        assert overall_win == pytest.approx(expected[strategy][0])
        assert expected_reward == pytest.approx(expected[strategy][1])


def test_rival_brain_teaser_uses_profile_choice_and_success_thresholds():
    class SequenceRng:
        def __init__(self, values):
            self.values = iter(values)

        def random(self):
            return next(self.values)

    market = make_market()
    market.day = 40
    manager = OpponentManager(10_000, seed=1)
    manager.rng = SequenceRng((
        0.24, 0.94,  # Prudent: Easy, succeeds below 95%.
        0.30, 0.86,  # Momentum: Intermediate, fails above 85%.
        0.60, 0.64,  # Contrarian: Difficult, succeeds below 65%.
    ))

    results = manager.resolve_brain_teaser_milestone(market)

    assert [result["difficulty"] for result in results] == [
        "easy", "intermediate", "difficult"
    ]
    assert [result["success"] for result in results] == [True, False, True]
    assert [result["success_chance"] for result in results] == [0.95, 0.85, 0.65]
    assert [result["reward"] for result in results] == [100.0, 0.0, 500.0]


def _give_rival_market_activity(opponent, count=30):
    kinds = ("Bond", "Stock", "ETF")
    tickers = ("SAFE", "UP", "FUND")
    opponent.portfolio.trades = [
        Trade(index, f"{kinds[index % 3]}:{tickers[index % 3]}", "BUY", 1, 100)
        for index in range(count)
    ]


def test_rivals_pay_for_the_center_then_progress_general_independently():
    market = make_market()
    manager = OpponentManager(1_000_000, seed=4)
    player = Portfolio(1_000_000)
    for opponent in manager.opponents:
        _give_rival_market_activity(opponent)

    market.day = 55
    purchases = manager.manage_progression(market, player)
    assert {item["upgrade_id"] for item in purchases} == {"C0"}
    assert all(opponent.portfolio.cash == 998_000 for opponent in manager.opponents)
    assert {
        opponent.progression.specialization for opponent in manager.opponents
    } == {"Market Maker", "Trader Pro", "Business"}

    market.day = 85
    purchases = manager.manage_progression(market, player)
    assert {item["upgrade_id"] for item in purchases} == {"C1"}
    assert all(opponent.portfolio.cash == 997_000 for opponent in manager.opponents)
    assert all("UPGRADE" in opponent.last_action for opponent in manager.opponents)
    assert manager.manage_progression(market, player) == []


def test_prudent_rival_defers_center_at_default_capital():
    market = make_market()
    market.day = 55
    manager = OpponentManager(100_000, seed=4)
    prudent = next(r for r in manager.opponents if r.strategy == "Prudent")
    _give_rival_market_activity(prudent)
    manager.manage_progression(market, Portfolio(100_000))
    assert not manager.last_upgrade_evaluations[prudent.id]["worth_buying"]
    assert "C0" not in prudent.progression.purchased_days
    assert prudent.portfolio.cash == 100_000


def test_each_rival_selects_its_profile_specialization_without_general_gate():
    market = make_market()
    market.day = 200
    manager = OpponentManager(100_000_000, seed=4)
    player = Portfolio(150_000)
    expected = {
        "Prudent": "Market Maker",
        "Momentum": "Trader Pro",
        "Contrarian": "Business",
    }
    for opponent in manager.opponents:
        _give_rival_market_activity(opponent)
        opponent.progression.purchased_days["C0"] = 55
        opponent.progression.last_purchase_day = 55

    purchases = manager.manage_progression(market, player)

    for opponent in manager.opponents:
        assert opponent.progression.specialization == expected[opponent.strategy]
        assert opponent.progression.specialization_day == 200
        assert "C6" not in opponent.progression.purchased_days


def test_rival_waits_when_an_information_upgrade_is_not_worth_its_cost():
    market = make_market()
    market.day = 85
    manager = OpponentManager(10_000, seed=4)
    player = Portfolio(10_000)
    for opponent in manager.opponents:
        _give_rival_market_activity(opponent)
        opponent.progression.purchased_days["C0"] = 55
        opponent.progression.last_purchase_day = 55

    purchases = manager.manage_progression(market, player)

    assert purchases == []
    for opponent in manager.opponents:
        evaluation = manager.last_upgrade_evaluations[opponent.id]
        assert evaluation["upgrade_id"] == "C1"
        assert evaluation["components"]["decision_quality"] > 0
        assert evaluation["worth_buying"] is False
        assert opponent.portfolio.cash == 10_000


def test_risk_office_expands_shortlist_and_filters_signals_after_costs():
    market = make_market()
    manager = OpponentManager(10_000, seed=4)
    momentum = next(item for item in manager.opponents if item.strategy == "Momentum")
    changes = {"Stock:UP": .006}

    assert manager._trend_candidates(
        momentum, market, changes, strongest_first=True, threshold=.005
    )
    momentum.progression.purchased_days["C1"] = 85
    assert manager._trend_candidates(
        momentum, market, changes, strongest_first=True, threshold=.005
    ) == []


def test_rivals_use_unlocked_credit_only_for_a_strong_visible_signal():
    market = make_market()
    manager = OpponentManager(10_000, seed=4)
    momentum = next(item for item in manager.opponents if item.strategy == "Momentum")
    momentum.progression.purchased_days["C4"] = 150
    momentum.progression.apply_to_portfolio(momentum.portfolio)
    momentum.portfolio.cash = 100
    momentum.portfolio.positions["SAFE"] = ("Bond", 99)
    manager.price_history["Stock:UP"] = [(0, 100), (1, 101), (2, 103)]

    action = manager._buy_with_budget(
        momentum, market, "Stock", "UP", .15, "positive momentum",
        manager._available_units(market),
    )

    assert action.startswith("BUY")
    assert "tactical credit" in action
    assert momentum.portfolio.loan_balance > 0


def test_business_rival_uses_an_unlocked_savings_upgrade():
    market = make_market()
    manager = OpponentManager(100_000, seed=4)
    contrarian = next(item for item in manager.opponents if item.strategy == "Contrarian")
    contrarian.progression.purchased_days["B3"] = 250
    contrarian.progression.apply_to_portfolio(contrarian.portfolio)

    manager._manage_financing(contrarian, market)

    assert contrarian.portfolio.livret_a == pytest.approx(10_000)
    assert contrarian.portfolio.cash == pytest.approx(90_000)


def test_rivals_have_independent_casino_and_recovery_activity():
    market = make_market()
    market.day = 1
    manager = OpponentManager(10_000, seed=41)
    manager.CASINO_PARTICIPATION = {
        strategy: 1.0 for strategy in manager.CASINO_PARTICIPATION
    }

    results = manager.resolve_side_activities(market)

    assert manager.resolve_side_activities(market) == []
    assert {item["opponent_id"] for item in results if item["type"] == "casino"} == {
        "prudent", "momentum", "contrarian",
    }
    for opponent in manager.opponents:
        assert opponent.casino.games_played == 1
        assert 0 < opponent.casino.wagered_today <= 100
        assert opponent.recovery.rewarded_today <= 25
        assert any("CASINO" in entry for entry in opponent.action_log)


def test_struggling_rival_gets_three_arcade_attempts_and_rich_one_at_most():
    market = make_market()
    market.day = 4
    manager = OpponentManager(10_000, seed=12)
    struggling = manager.opponents[0]
    struggling.portfolio.cash = 4_000
    rich = manager.opponents[1]
    rich.portfolio.cash = 250_001

    struggling_results = manager._resolve_recovery_activity(struggling, market)
    rich_results = manager._resolve_recovery_activity(rich, market)

    assert len(struggling_results) == 3
    assert all(item["type"] == "arcade" for item in struggling_results)
    assert len(rich_results) <= 1
    assert struggling.recovery.rewarded_today <= 25


def test_rival_upgrade_effects_apply_to_its_own_portfolio_only():
    market = make_market()
    manager = OpponentManager(100_000, seed=4)
    prudent = next(item for item in manager.opponents if item.strategy == "Prudent")
    prudent.progression.purchased_days.update({"C2": 105, "MM1": 220})
    prudent.progression.apply_to_portfolio(prudent.portfolio)

    assert prudent.portfolio.fee_rate == pytest.approx(.00095)
    assert prudent.portfolio.slippage_base_bps == pytest.approx(9.5)
    assert all(
        opponent.portfolio.fee_rate == .001
        for opponent in manager.opponents if opponent is not prudent
    )
