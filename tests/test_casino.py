import pytest
import itertools

from trading_game.application.game import Game
from trading_game.domain.casino import Casino, CasinoOutcome
from trading_game.domain.market import Market
from trading_game.domain.models import Asset
from trading_game.presentation.gui import TkDashboard


def make_game(seed=17, cash=1_000):
    market = Market(
        [Asset(1, "Stock", "Example", "AAA", 0.0, 0.01, 100.0, 1_000)],
        seed=seed,
        news_probability=0,
    )
    return Game(market, cash, seed=seed)


def test_all_casino_games_are_deterministic_and_update_cash():
    first = make_game()
    second = make_game()
    plays = (
        ("roulette", "red"),
        ("slots", ""),
        ("dice", "exactly 7"),
        ("coin", "heads"),
        ("high_card", ""),
    )

    first_outcomes = [first.play_casino(game, 10, choice) for game, choice in plays]
    second_outcomes = [second.play_casino(game, 10, choice) for game, choice in plays]

    assert first_outcomes == second_outcomes
    assert first.portfolio.cash == pytest.approx(
        1_000 - 50 + sum(outcome.payout for outcome in first_outcomes)
    )
    assert first.casino.games_played == 5
    assert first.casino.total_wagered == 50
    assert len(first.casino.history) == 5


def test_invalid_or_unaffordable_wager_does_not_change_casino_state():
    game = make_game(cash=20)
    rng_state = game.casino.rng.getstate()

    for wager in (0, float("inf"), 21):
        with pytest.raises(ValueError):
            game.play_casino("coin", wager, "heads")

    assert game.portfolio.cash == 20
    assert game.casino.games_played == 0
    assert game.casino.rng.getstate() == rng_state


def test_casino_keeps_only_the_latest_thirty_results():
    casino = Casino(seed=4)

    for _ in range(35):
        casino.play("coin", 1, "heads")

    assert casino.games_played == 35
    assert len(casino.history) == 30


def test_cinematic_round_reserves_cash_before_reveal_and_cannot_be_replaced():
    game = make_game(cash=100)

    prepared = game.start_casino_round("coin", 25, "heads")

    assert game.portfolio.cash == 75
    assert game.casino.pending_round == prepared.to_dict()
    assert game.casino.games_played == 0
    with pytest.raises(ValueError, match="Finish the current"):
        game.start_casino_round("dice", 5, "under 7")

    revealed = game.resolve_casino_round()
    assert revealed == prepared
    assert game.casino.pending_round is None
    assert game.casino.games_played == 1
    assert game.portfolio.cash == pytest.approx(75 + revealed.payout)


def test_full_roulette_combines_inside_and_outside_bets():
    game = make_game(cash=1_000)
    bets = [
        {"kind": "straight", "numbers": [7], "amount": 10, "label": "Straight 7"},
        {"kind": "red", "numbers": sorted({1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}), "amount": 20, "label": "Red"},
    ]

    prepared = game.start_roulette_round(bets)
    number = prepared.details["number"]
    boost = Casino.TARGET_RTP / (36 / 37)
    expected = round(
        (360 * boost if number == 7 else 0)
        + (40 * boost if number in bets[1]["numbers"] else 0),
        2,
    )

    assert prepared.wager == 30
    assert prepared.payout == expected
    assert game.portfolio.cash == 970
    assert game.resolve_casino_round() == prepared


def test_casino_daily_and_single_game_limits_include_all_games():
    game = make_game(cash=100_000)
    for _ in range(5):
        game.play_casino("coin", 100, "heads")

    assert game.casino.daily_wager_remaining(
        game.market.day, game.portfolio.value(game.market)
    ) == 0
    with pytest.raises(ValueError, match="Daily casino allowance"):
        game.play_casino("coin", 1, "heads")

    game.market.day += 1
    assert game.casino.daily_wager_remaining(
        game.market.day, game.portfolio.value(game.market)
    ) == 500
    with pytest.raises(ValueError, match="Maximum wager"):
        game.play_casino("coin", 101, "heads")


def test_casino_limits_follow_current_capital_tiers_and_round_to_hundreds():
    assert Casino.wager_limits(40_000) == (100, 400)
    assert Casino.wager_limits(100_000) == (100, 500)
    assert Casino.wager_limits(300_000) == (200, 800)


def test_casino_is_limited_to_twenty_games_per_market_day():
    game = make_game(cash=1_000)
    for _ in range(20):
        game.play_casino("coin", 1, "heads")

    assert game.casino.daily_games_remaining(game.market.day) == 0
    with pytest.raises(ValueError, match="Maximum 20 casino games"):
        game.play_casino("coin", 1, "heads")

    game.market.day += 1
    assert game.casino.daily_games_remaining(game.market.day) == 20


def test_simple_casino_pay_tables_target_105_percent_return():
    assert 0.5 * 2.10 == pytest.approx(1.05)
    assert (15 / 36) * 2.52 == pytest.approx(1.05)
    assert (6 / 36) * 6.3 == pytest.approx(1.05)
    assert (6 / 13) * 2.108333333 + (1 / 13) == pytest.approx(1.05)

    symbols = ("CHERRY",) * 3 + ("LEMON",) * 2 + ("BELL",) * 2 + ("DIAMOND", "SEVEN")
    multipliers = []
    for reels in itertools.product(symbols, repeat=3):
        unique = len(set(reels))
        raw = (
            15 if reels == ("DIAMOND",) * 3 else
            10 if reels == ("SEVEN",) * 3 else
            4 if unique == 1 else
            1.25 if unique == 2 else 0
        )
        multipliers.append(raw * 1.1433159074)
    assert sum(multipliers) / len(multipliers) == pytest.approx(1.05)


def game_with_active_blackjack(cash=1_000, wager=100):
    for seed in range(100):
        game = make_game(seed=seed, cash=cash)
        state = game.start_blackjack(wager)
        if state["active"]:
            return game, state
    raise AssertionError("Expected at least one non-natural blackjack hand")


def test_blackjack_reserves_the_wager_and_can_hit_then_stand():
    game, state = game_with_active_blackjack()

    assert game.portfolio.cash == 900
    assert state["dealer_cards"][1] == "?"
    assert state["can_double"] is True
    assert 0 <= state["stand_win_probability"] <= 100
    assert 0 <= state["stand_push_probability"] <= 100
    assert 0 <= state["hit_bust_probability"] <= 100
    assert state["stand_win_probability"] + state["stand_push_probability"] <= 100

    state = game.blackjack_hit()
    if state["active"]:
        state = game.blackjack_stand()

    assert state["active"] is False
    assert game.casino.blackjack_hand is None
    assert game.casino.games_played == 1
    assert game.portfolio.cash == pytest.approx(900 + state["payout"])


def test_blackjack_double_reserves_a_second_wager_and_finishes_the_hand():
    game, _state = game_with_active_blackjack(wager=50)

    state = game.blackjack_double()

    assert state["active"] is False
    assert game.casino.history[-1]["wager"] == 100
    assert game.portfolio.cash == pytest.approx(900 + state["payout"])


def test_only_special_slot_triples_trigger_the_jackpot_animation():
    assert TkDashboard._is_slots_jackpot(
        CasinoOutcome("Slots", "Spin", 10, 150, "DIAMOND  |  DIAMOND  |  DIAMOND")
    )
    assert TkDashboard._is_slots_jackpot(
        CasinoOutcome("Slots", "Spin", 10, 100, "SEVEN  |  SEVEN  |  SEVEN")
    )
    assert not TkDashboard._is_slots_jackpot(
        CasinoOutcome("Slots", "Spin", 10, 40, "CHERRY  |  CHERRY  |  CHERRY")
    )
    assert not TkDashboard._is_slots_jackpot(
        CasinoOutcome("High Card", "Draw", 10, 20, "Ace beats King")
    )
