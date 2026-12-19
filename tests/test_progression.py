import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset, Trade
from trading_game.domain.progression import (
    BRANCH_NODES,
    GENERAL,
    TRUNK,
    ProgressionManager,
    UPGRADE_BY_ID,
)
from trading_game.infrastructure.savegames import JsonSaveGameRepository


EXPECTED_SINGLE_NODE_EFFECTS = {
    "C0": {"capability": "unlock_tree"},
    "C1": {"capability": "unlock_planning"},
    "C2": {"fee_rate": .00095},
    "C3": {"savings_rate": .032},
    "C4": {"loan_limit": 20_000},
    "C5": {"slippage_bps": 9.5},
    "C6": {
        "fee_rate": .00095, "slippage_bps": 9.5,
        "loan_limit": 20_000, "savings_rate": .032,
    },
    "MM1": {"slippage_bps": 9.5},
    "MM2": {"loan_limit": 15_000},
    "MM3": {"fee_rate": .00095},
    "MM4": {"fee_rate": .0009},
    "MM5": {"slippage_bps": 9.0},
    "MM6": {"loan_limit": 30_000},
    "MM7": {"fee_rate": .0008, "slippage_bps": 8.0},
    "TP1": {"capability": "technical_analysis"},
    "TP2": {"capability": "protective_orders"},
    "TP3": {"capability": "short_selling"},
    "TP4": {"capability": "margin_account"},
    "TP5": {"capability": "advanced_orders"},
    "TP6": {"capability": "algorithm_lab"},
    "TP7": {"capability": "quant_infrastructure"},
    "B1": {"loan_limit": 15_000},
    "B2": {"fee_rate": .00095},
    "B3": {"savings_rate": .032},
    "B4": {"loan_limit": 30_000},
    "B5": {"savings_rate": .033},
    "B6": {"loan_limit": 60_000},
    "B7": {"fee_rate": .00085, "savings_rate": .035},
    "J1": {"capability": "news_analysis"},
    "J2": {"capability": "source_network"},
    "J3": {"capability": "verification_cell"},
    "J4": {"capability": "investigation_unit"},
    "J5": {"capability": "editorial_desk"},
    "J6": {"capability": "sector_intelligence"},
    "J7": {"capability": "global_news_agency"},
}


def make_game(cash=2_000_000, save_store=None):
    market = Market(
        [
            Asset(1, "Stock", "Company", "AAA", 0, .01, 10, 1_000_000),
            Asset(2, "Bond", "Bond", "BBB", 0, .01, 10, 1_000_000),
            Asset(3, "ETF", "Fund", "CCC", 0, .01, 10, 1_000_000),
        ],
        seed=4,
        news_probability=0,
    )
    return Game(market, cash, seed=4, save_store=save_store)


def add_market_activity(game, count=200):
    kinds = ("Stock", "Bond", "ETF")
    tickers = ("AAA", "BBB", "CCC")
    for index in range(count):
        kind = kinds[index % 3]
        ticker = tickers[index % 3]
        game.portfolio.trades.append(
            Trade(index, f"{kind}:{ticker}", "BUY", 1, 10)
        )


def test_tree_stays_hidden_until_day_55_and_requires_real_market_activity():
    game = make_game()
    game.market.day = 54
    assert not game.progression.observe(game)
    game.market.day = 55
    assert game.progression.observe(game)
    assert game.progression.status(game, "C0")["state"] == "locked"

    add_market_activity(game, 10)
    assert game.progression.status(game, "C0")["state"] == "available"


def test_equal_start_does_not_count_as_outranking_a_rival():
    game = make_game()
    game.progression.observe(game)
    assert not game.progression.ever_outranked_rival
    game.portfolio.cash += 1
    game.progression.observe(game)
    assert game.progression.ever_outranked_rival


def test_general_branch_does_not_gate_specialization_and_prices_stay_fixed():
    game = make_game()
    add_market_activity(game)
    game.market.day = 55
    before = game.portfolio.cash
    game.progression.purchase(game, "C0")
    assert game.portfolio.cash == before - 2_000
    game.progression.choose_specialization(game, "Market Maker")
    assert not any(node.id in game.progression.purchased_days for node in GENERAL)
    game.market.day = 199
    assert game.progression.status(game, "MM1")["state"] == "locked"
    game.market.day = 200
    game.progression.purchased_days.update({
        "C1": 85, "C2": 105, "C3": 125, "C4": 150,
    })
    game.progression.purchase(game, "C5")
    # A General purchase never starts the Market Maker branch cooldown.
    assert game.progression.status(game, "MM1")["state"] == "available"
    before = game.portfolio.cash
    bought = game.progression.purchase(game, "MM1")
    assert bought.price == 25_000
    assert game.portfolio.cash == before - 25_000
    assert UPGRADE_BY_ID["MM7"].price == 300_000


def test_fog_reveals_only_the_next_general_and_specialist_nodes():
    game = make_game()
    add_market_activity(game)
    game.market.day = 55

    assert game.progression.is_revealed("C0")
    assert not game.progression.is_revealed("C1")
    game.progression.purchase(game, "C0")
    assert game.progression.is_revealed("C1")
    assert not game.progression.is_revealed("C2")
    assert not game.progression.is_revealed("TP1")

    game.progression.choose_specialization(game, "Trader Pro")
    assert game.progression.is_revealed("TP1")
    assert not game.progression.is_revealed("TP2")
    assert not game.progression.is_revealed("MM1")


def test_progression_round_trip_reapplies_effects(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = make_game(save_store=repository)
    add_market_activity(game, 20)
    game.market.day = 105
    game.progression.purchased_days.update({"C0": 75, "C1": 85, "C2": 105})
    game.progression.specialization = None
    game.progression.apply_effects(game)
    repository.save(game)

    restored = make_game(cash=10, save_store=repository)
    repository.load(restored)
    assert restored.progression.purchased_days == game.progression.purchased_days
    assert restored.portfolio.fee_rate == .00095


def test_journalist_nodes_are_capabilities_not_unrelated_reward_bonuses():
    manager = ProgressionManager({"J1": 200, "J3": 250, "J5": 425})
    assert manager.reward_multiplier() == pytest.approx(1.0)
    assert manager.has_capability("news_analysis")
    assert manager.has_capability("verification_cell")
    assert manager.has_capability("editorial_desk")


def test_every_upgrade_has_one_centralized_and_verified_effect_definition():
    assert len(UPGRADE_BY_ID) == 35
    assert set(EXPECTED_SINGLE_NODE_EFFECTS) == set(UPGRADE_BY_ID)
    assert all(node.modifiers for node in UPGRADE_BY_ID.values())


@pytest.mark.parametrize(
    ("branch", "expected"),
    (
        ("Market Maker", {
            "fee_rate": .00061731, "slippage_bps": 6.1731,
            "loan_limit": 55_000, "savings_rate": .034,
            "reward_multiplier": 1.0,
        }),
        ("Trader Pro", {
            "fee_rate": .0009025, "slippage_bps": 9.025,
            "loan_limit": 30_000, "savings_rate": .034,
            "reward_multiplier": 1.0,
        }),
        ("Business", {
            "fee_rate": .00072876875, "slippage_bps": 9.025,
            "loan_limit": 105_000, "savings_rate": .044,
            "reward_multiplier": 1.0,
        }),
        ("Journalist", {
            "fee_rate": .0009025, "slippage_bps": 9.025,
            "loan_limit": 30_000, "savings_rate": .034,
            "reward_multiplier": 1.0,
        }),
    ),
)
def test_complete_branch_cumulative_effects_are_exact(branch, expected):
    purchased = {
        node.id: index
        for index, node in enumerate(TRUNK + BRANCH_NODES[branch], start=1)
    }
    manager = ProgressionManager(purchased)
    assert manager.effect_values() == pytest.approx(expected)

    portfolio = make_game().portfolio
    manager.apply_to_portfolio(portfolio)
    assert portfolio.fee_rate == pytest.approx(expected["fee_rate"])
    assert portfolio.slippage_base_bps == pytest.approx(expected["slippage_bps"])
    assert portfolio.loan_limit == pytest.approx(expected["loan_limit"])
    assert portfolio.livret_rate_annual == pytest.approx(expected["savings_rate"])


@pytest.mark.parametrize("node_id", tuple(EXPECTED_SINGLE_NODE_EFFECTS))
def test_each_upgrade_applies_its_advertised_effect(node_id):
    expected = EXPECTED_SINGLE_NODE_EFFECTS[node_id]
    manager = ProgressionManager({node_id: 1})
    values = manager.effect_values()
    if "capability" in expected:
        assert manager.has_capability(expected["capability"])
    for key, expected_value in expected.items():
        if key != "capability":
            assert values[key] == pytest.approx(expected_value)


def test_fee_slippage_credit_and_savings_effects_reach_real_portfolio_operations():
    game = make_game(cash=1_000_000)
    baseline_order = game.preview_player_order("AAA", "Stock", 1_000, "BUY")
    game.progression.purchased_days.update({
        "C2": 105, "C3": 125, "C4": 150, "C5": 200,
        "B6": 475, "B3": 250,
    })
    game.progression.apply_effects(game)
    upgraded_order = game.preview_player_order("AAA", "Stock", 1_000, "BUY")

    assert upgraded_order["fee"] == pytest.approx(
        upgraded_order["gross"] * .00095
    )
    assert upgraded_order["slip_total"] == pytest.approx(
        baseline_order["slip_total"] * .95
    )
    assert game.portfolio.loan_limit == 70_000
    game.portfolio.take_loan(70_000)
    before_savings = 10_000.0
    game.portfolio.livret_a = before_savings
    game.portfolio.accrue_daily()
    assert game.portfolio.livret_a == pytest.approx(
        before_savings * (1 + .034 / 365)
    )


def test_journalist_reward_is_identical_in_preview_question_and_payment():
    game = make_game(cash=10_000)
    game.market.day = 50
    game.progression.purchased_days.update({"J1": 200, "J3": 250, "J5": 425, "J7": 550})
    preview = game.brain_teaser_reward_preview()["easy"]
    view = game.start_brain_teaser("easy")
    active_view = game.brain_teaser_active_view()
    result = game.answer_brain_teaser(view["correct_index"])

    assert game.progression.reward_multiplier() == pytest.approx(1.0)
    assert preview == view["reward"] == active_view["reward"] == 100.0
    assert result["reward_paid"] == 100.0
    assert game.portfolio.cash == 10_100.0


@pytest.mark.parametrize("branch", tuple(BRANCH_NODES))
def test_every_complete_specialization_keeps_all_effects_after_save(tmp_path, branch):
    repository = JsonSaveGameRepository(tmp_path / f"{branch}.json")
    game = make_game(save_store=repository)
    node_ids = [node.id for node in TRUNK] + [
        node.id for node in BRANCH_NODES[branch]
    ]
    game.progression.purchased_days = {
        node_id: index for index, node_id in enumerate(node_ids, start=75)
    }
    game.progression.specialization = branch
    game.progression.apply_effects(game)
    expected = game.progression.effect_values()
    repository.save(game)

    restored = make_game(cash=10, save_store=repository)
    repository.load(restored)

    assert restored.progression.effect_values() == pytest.approx(expected)
    assert restored.portfolio.fee_rate == pytest.approx(expected["fee_rate"])
    assert restored.portfolio.slippage_base_bps == pytest.approx(expected["slippage_bps"])
    assert restored.portfolio.loan_limit == pytest.approx(expected["loan_limit"])
    assert restored.portfolio.livret_rate_annual == pytest.approx(expected["savings_rate"])


@pytest.mark.parametrize("name", ("BK", "bk", " Freeze ", "FREEZE"))
def test_named_admins_unlock_every_upgrade_without_spending_cash(name):
    game = make_game(cash=100_000)
    game.set_player_name(name)

    assert game.admin_mode
    assert game.portfolio.cash == 100_000
    assert set(game.progression.purchased_days) == set(UPGRADE_BY_ID)
    assert all(game.progression.is_revealed(node_id) for node_id in UPGRADE_BY_ID)
    assert game.progression.has_capability("quant_infrastructure")
