from collections import Counter

import pytest

from trading_game.application.game import Game
from trading_game.domain.brain_teasers import BRAIN_TEASERS, BrainTeaserManager
from trading_game.domain.market import Market
from trading_game.domain.models import Asset
from trading_game.infrastructure.savegames import JsonSaveGameRepository


def make_game(seed=21, cash=1_000, save_store=None):
    market = Market(
        [Asset(1, "Stock", "Example", "AAA", 0.0, 0.01, 100.0, 1_000)],
        seed=seed,
        news_probability=0,
    )
    return Game(market, cash, seed=seed, save_store=save_store)


def test_deck_contains_150_valid_questions_balanced_across_levels():
    counts = Counter(teaser.difficulty for teaser in BRAIN_TEASERS)

    assert len(BRAIN_TEASERS) == 150
    assert len({teaser.id for teaser in BRAIN_TEASERS}) == 150
    assert counts == {"easy": 50, "intermediate": 50, "difficult": 50}
    assert all(len(teaser.choices) == len(set(teaser.choices)) == 4 for teaser in BRAIN_TEASERS)
    assert all(0 <= teaser.correct_index < 4 for teaser in BRAIN_TEASERS)
    assert all(teaser.answer == teaser.choices[teaser.correct_index] for teaser in BRAIN_TEASERS)


def test_question_has_one_heart_and_finishes_after_one_wrong_answer():
    manager = BrainTeaserManager(seed=7)
    view = manager.start("easy", capital=10_000, day=40)
    wrong_choice = next(index for index in range(4) if index != view["correct_index"])

    result = manager.answer(wrong_choice)

    assert view["hearts"] == 1
    assert result["status"] == "failed" and result["reward_paid"] == 0
    assert manager.active is None
    assert manager.next_due_day == 80


@pytest.mark.parametrize(
    ("difficulty", "expected_reward"),
    (("easy", 10), ("intermediate", 25), ("difficult", 50)),
)
def test_correct_answer_credits_percentage_of_total_capital(difficulty, expected_reward):
    game = make_game(cash=1_000)
    game.market.day = 40
    view = game.start_brain_teaser(difficulty)

    result = game.answer_brain_teaser(view["correct_index"])

    assert result["status"] == "correct"
    assert result["reward_paid"] == expected_reward
    assert game.portfolio.cash == 1_000 + expected_reward


def test_reveal_and_skip_forfeit_reward_and_advance_the_milestone():
    game = make_game()
    game.market.day = 40
    game.start_brain_teaser("difficult")

    revealed = game.reveal_brain_teaser()

    assert revealed["status"] == "revealed"
    assert revealed["reward_paid"] == 0
    assert game.portfolio.cash == 1_000
    assert game.brain_teasers.next_due_day == 80

    game.market.day = 80
    skipped = game.skip_brain_teaser()
    assert skipped["status"] == "skipped"
    assert game.brain_teasers.next_due_day == 120


def test_active_question_survives_save_and_load(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = make_game(save_store=repository)
    game.market.day = 40
    view = game.start_brain_teaser("intermediate")
    repository.save(game)

    restored = make_game(seed=99, cash=10, save_store=repository)
    repository.load(restored)

    restored_view = restored.brain_teasers.active_view()
    assert restored_view["teaser_id"] == view["teaser_id"]
    assert restored_view["hearts"] == 1
    assert restored_view["attempted_indices"] == []
    assert restored.brain_teasers.rng.getstate() == game.brain_teasers.rng.getstate()


def test_old_save_starts_at_the_next_future_milestone():
    manager = BrainTeaserManager.from_dict(None, seed=4, current_day=137)
    exact_milestone = BrainTeaserManager.from_dict(None, seed=4, current_day=80)

    assert manager.next_due_day == 160
    assert not manager.is_due(137)
    assert exact_milestone.next_due_day == 80
    assert exact_milestone.is_due(80)


def test_legacy_fifty_day_schedule_is_migrated_to_forty_day_milestones():
    legacy = BrainTeaserManager(seed=4).to_dict()
    legacy.pop("interval_days")
    legacy["next_due_day"] = 50

    manager = BrainTeaserManager.from_dict(legacy, seed=4, current_day=39)

    assert manager.next_due_day == 40


def test_rival_milestone_results_are_not_repeated_after_load(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = make_game(save_store=repository)
    game.market.day = 40
    results = game.opponents.resolve_brain_teaser_milestone(game.market)
    repository.save(game)

    restored = make_game(seed=99, cash=10, save_store=repository)
    repository.load(restored)

    assert len(results) == 3
    assert restored.opponents.last_brain_teaser_day == 40
    assert restored.opponents.resolve_brain_teaser_milestone(restored.market) == []
