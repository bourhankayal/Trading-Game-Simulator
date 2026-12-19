import json

import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset, NewsEffect
from trading_game.infrastructure.savegames import JsonSaveGameRepository, SaveGameError


def make_market(seed=12):
    return Market(
        [Asset(1, "Stock", "Example Corp", "AAA", 0.001, 0.01, 100.0, 1_000_000)],
        seed=seed,
        news_probability=0,
    )


def test_save_slot_summary_and_delete(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame_slot_2.json")
    game = Game(
        make_market(), 2_000, save_store=repository, seed=12,
        player_name="Morgan",
    )
    game.portfolio.buy(game.market, "AAA", "Stock", 3)
    repository.save(game, {"screen": "dashboard"})

    summary = repository.summary()

    assert summary["player_name"] == "Morgan"
    assert summary["day"] == 0
    assert summary["total_value"] == pytest.approx(game.portfolio.value(game.market))
    assert summary["saved_at"]

    repository.delete()

    assert not repository.exists()


def test_complete_game_round_trip(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = Game(
        make_market(), 2_000, save_store=repository, seed=12,
        player_name="Alex",
    )
    game.portfolio.buy(game.market, "AAA", "Stock", 3)
    game.portfolio.deposit_livret(200)
    game.portfolio.take_loan(500)
    game.play_casino("coin", 25, "heads")
    game.recovery.award(0, 800, 2_000, "Reaction", 10, "310 ms")
    game.opponents.opponents[0].progression.purchased_days.update(
        {"C0": 75, "C2": 105, "MM1": 220}
    )
    game.opponents.opponents[0].progression.apply_to_portfolio(
        game.opponents.opponents[0].portfolio
    )
    game.opponents.opponents[0].brain_teasers_completed = 2
    game.opponents.opponents[0].casino.play("coin", 10, "heads")
    game.opponents.opponents[0].casino.reserve_daily_wager(game.market.day, 10)
    game.opponents.opponents[0].recovery.award(
        game.market.day, 1_000, 2_000, "Memory", 10, "2/9 correct"
    )
    game.opponents.queue_private_intelligence(
        game.opponents.opponents[0].id, game.market.day,
        "Stock:AAA", "positive", 82, game.market.day + 3,
    )
    game.journalism.readership = 12_345
    game.market.active_news.append(
        NewsEffect("AAA", "Example Corp", "Stock", 0.002, 1.2, 3, 1, 4, "Strong growth")
    )
    game.market.step()
    repository.save(game, {"deadline": 365, "equity_curve": [[0, 2_000]]})

    restored = Game(make_market(99), 10, save_store=repository)
    restored.market.assets["Stock"]["AAA"].total_units = 50_000
    restored.market.assets["Stock"]["AAA"].volume = 1_234
    metadata = repository.load(restored)

    assert restored.market.day == game.market.day
    assert restored.player_name == "Alex"
    assert restored.market.price_history == game.market.price_history
    assert restored.market.snapshot() == game.market.snapshot()
    assert restored.market.active_news == game.market.active_news
    assert restored.market.assets["Stock"]["AAA"].total_units == 50_000
    assert restored.market.assets["Stock"]["AAA"].volume == 1_234
    assert restored.portfolio.positions == game.portfolio.positions
    assert restored.portfolio.trades == game.portfolio.trades
    assert restored.portfolio.livret_a == game.portfolio.livret_a
    assert restored.portfolio.loan_balance == game.portfolio.loan_balance
    assert restored.journalism.readership == 12_345
    assert len(restored.opponents.opponents) == 3
    assert [opponent.portfolio.cash for opponent in restored.opponents.opponents] == [
        opponent.portfolio.cash for opponent in game.opponents.opponents
    ]
    assert restored.opponents.price_history == game.opponents.price_history
    assert restored.opponents.opponents[0].progression.purchased_days == {
        "C0": 75, "C2": 105, "MM1": 220,
    }
    assert restored.opponents.opponents[0].portfolio.fee_rate == pytest.approx(.00095)
    assert restored.opponents.opponents[0].portfolio.slippage_base_bps == pytest.approx(9.5)
    assert restored.opponents.opponents[0].brain_teasers_completed == 2
    assert restored.opponents.opponents[0].casino.history == game.opponents.opponents[0].casino.history
    assert restored.opponents.opponents[0].private_intelligence == (
        game.opponents.opponents[0].private_intelligence
    )
    assert restored.opponents.opponents[0].casino.wagered_today == 10
    assert restored.opponents.opponents[0].recovery.history == game.opponents.opponents[0].recovery.history
    assert restored.casino.games_played == game.casino.games_played
    assert restored.casino.total_wagered == game.casino.total_wagered
    assert restored.casino.history == game.casino.history
    assert restored.casino.wager_day == game.casino.wager_day
    assert restored.casino.wagered_today == game.casino.wagered_today
    assert restored.casino.games_today == game.casino.games_today
    assert restored.recovery.rewarded_today == game.recovery.rewarded_today
    assert restored.recovery.history == game.recovery.history
    assert "deadline" not in metadata

    # The random generator state is restored too, so the simulation continues identically.
    game.market.step()
    restored.market.step()
    assert restored.market.snapshot() == game.market.snapshot()
    assert restored.play_casino("roulette", 10, "black") == game.play_casino(
        "roulette", 10, "black"
    )


def test_dynamic_total_quantity_and_supply_transition_survive_reload(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    original_market = Market(
        [Asset(1, "Commodities", "Resource", "RES", 0, 0, 100, 1_000, 1_000)],
        seed=4, news_probability=0,
    )
    game = Game(original_market, 2_000, save_store=repository, seed=4)
    game.change_total_quantity("Commodities", "RES", -100)
    game.market.step()
    repository.save(game)

    refreshed_market = Market(
        [Asset(1, "Commodities", "Resource", "RES", 0, 0, 100, 1_000, 2_000)],
        seed=99, news_probability=0,
    )
    restored = Game(refreshed_market, 2_000, save_store=repository)
    repository.load(restored)
    asset = restored.market.assets["Commodities"]["RES"]

    assert asset.total_units == 900
    assert asset.initial_total_units == 1_000
    assert asset.supply_index() == pytest.approx(90)
    assert asset.supply_price_adjustment == pytest.approx(
        game.market.assets["Commodities"]["RES"].supply_price_adjustment
    )
    assert asset.supply_transition_days == 4


def test_save_falls_back_when_onedrive_refuses_atomic_replace(tmp_path, monkeypatch):
    path = tmp_path / "savegame.json"
    path.write_text('{"old": true}', encoding="utf-8")
    repository = JsonSaveGameRepository(path)
    game = Game(make_market(), 2_000, save_store=repository, seed=12)

    def refuse_replace(_source, _target):
        raise PermissionError(13, "OneDrive denied atomic replacement")

    monkeypatch.setattr(type(path), "replace", refuse_replace)
    repository.save(game)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["game"]["market"]["day"] == 0
    assert not path.with_name("savegame.json.tmp").exists()


def test_pending_cinematic_casino_round_survives_save_and_load(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = Game(make_market(), 2_000, save_store=repository, seed=12)
    prepared = game.start_casino_round("slots", 25)
    repository.save(game)

    restored = Game(make_market(99), 10, save_store=repository)
    repository.load(restored)

    assert restored.portfolio.cash == 1_975
    assert restored.casino.pending_round == prepared.to_dict()
    assert restored.casino.games_played == 0
    assert restored.resolve_casino_round() == prepared
    assert restored.portfolio.cash == pytest.approx(1_975 + prepared.payout)


def test_invalid_save_never_partially_mutates_game(tmp_path):
    path = tmp_path / "savegame.json"
    path.write_text(json.dumps({"version": 999, "game": {}}), encoding="utf-8")
    repository = JsonSaveGameRepository(path)
    game = Game(make_market(), 2_000, save_store=repository)

    with pytest.raises(SaveGameError, match="Unsupported"):
        repository.load(game)

    assert game.market.day == 0
    assert game.portfolio.cash == 2_000


def test_save_rejects_combined_holdings_above_total_supply(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    market = Market(
        [Asset(1, "Stock", "Limited Corp", "AAA", 0.0, 0.01, 1.0, 1_000, 10)],
        seed=5,
        news_probability=0,
    )
    game = Game(market, 2_000, save_store=repository)
    game.portfolio.positions["AAA"] = ("Stock", 7)
    game.opponents.opponents[0].portfolio.positions["AAA"] = ("Stock", 4)

    with pytest.raises(SaveGameError, match="11 held of 10"):
        repository.save(game)

    assert not repository.exists()


def test_load_rejects_combined_holdings_above_total_supply(tmp_path):
    path = tmp_path / "savegame.json"
    repository = JsonSaveGameRepository(path)
    market = Market(
        [Asset(1, "Stock", "Limited Corp", "AAA", 0.0, 0.01, 1.0, 1_000, 10)],
        seed=5,
        news_probability=0,
    )
    repository.save(Game(market, 2_000, save_store=repository))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["game"]["portfolio"]["positions"]["AAA"] = ["Stock", 7]
    payload["game"]["opponents"]["opponents"][0]["portfolio"]["positions"]["AAA"] = [
        "Stock", 4,
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")
    restored = Game(market, 500, save_store=repository)

    with pytest.raises(SaveGameError, match="11 held of 10"):
        repository.load(restored)

    assert restored.portfolio.cash == 500
    assert restored.portfolio.positions == {}


def test_load_old_save_without_rivals_creates_fair_default_opponents(tmp_path):
    path = tmp_path / "savegame.json"
    repository = JsonSaveGameRepository(path)
    game = Game(make_market(), 2_000, save_store=repository, seed=12)
    repository.save(game)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["game"].pop("opponents")
    path.write_text(json.dumps(payload), encoding="utf-8")

    restored = Game(make_market(), 10, save_store=repository)
    repository.load(restored)

    assert len(restored.opponents.opponents) == 3
    assert all(opponent.portfolio.cash == 2_000 for opponent in restored.opponents.opponents)
    assert restored.opponents.last_processed_day == restored.market.day


def test_load_old_save_without_casino_creates_a_clean_casino(tmp_path):
    path = tmp_path / "savegame.json"
    repository = JsonSaveGameRepository(path)
    game = Game(make_market(), 2_000, save_store=repository, seed=12)
    repository.save(game)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["game"].pop("casino")
    path.write_text(json.dumps(payload), encoding="utf-8")

    restored = Game(make_market(), 10, save_store=repository)
    repository.load(restored)

    assert restored.casino.games_played == 0
    assert restored.casino.history == []


def test_active_blackjack_hand_continues_identically_after_load(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = None
    for seed in range(100):
        candidate = Game(make_market(seed), 2_000, save_store=repository, seed=seed)
        if candidate.start_blackjack(100)["active"]:
            game = candidate
            break
    assert game is not None
    repository.save(game)

    restored = Game(make_market(999), 10, save_store=repository)
    repository.load(restored)

    assert restored.casino.blackjack_hand == game.casino.blackjack_hand
    assert restored.portfolio.cash == game.portfolio.cash
    assert restored.blackjack_stand() == game.blackjack_stand()
    assert restored.portfolio.cash == game.portfolio.cash


def test_rival_simulation_continues_identically_after_load(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = Game(make_market(), 10_000, save_store=repository, seed=12)
    for _ in range(4):
        game.cmd_next()
    repository.save(game)

    restored = Game(make_market(99), 10, save_store=repository)
    repository.load(restored)

    game.cmd_next()
    restored.cmd_next()

    assert restored.market.snapshot() == game.market.snapshot()
    assert [
        (
            opponent.portfolio.cash, opponent.portfolio.positions,
            opponent.last_action, opponent.actions_today,
        )
        for opponent in restored.opponents.opponents
    ] == [
        (
            opponent.portfolio.cash, opponent.portfolio.positions,
            opponent.last_action, opponent.actions_today,
        )
        for opponent in game.opponents.opponents
    ]


def test_load_migrates_news_without_end_day(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game = Game(make_market(), 2_000, save_store=repository)
    repository.save(
        game,
        {
            "all_news": [
                {
                    "start_day": 12,
                    "days_remaining": 3,
                    "symbol": "Stock:AAA",
                    "title": "Legacy news",
                }
            ]
        },
    )

    metadata = repository.load(game)

    assert metadata["all_news"][0]["end_day"] == 15


def test_load_replaces_legacy_tnx_with_tradeable_shy(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    legacy_market = Market(
        [Asset(11, "Bond", "US 10Y Treasury Yield", "^TNX", 0.001, 0.01, 4.2, 0)],
        news_probability=0,
    )
    repository.save(Game(legacy_market, 2_000, save_store=repository))
    current_market = Market(
        [
            Asset(
                11, "Bond", "iShares 1-3 Year Treasury Bond ETF", "SHY",
                0.001, 0.01, 82.02, 2_314_757, 209_300_000, "fund_units",
            )
        ],
        news_probability=0,
    )
    restored = Game(current_market, 2_000, save_store=repository)

    repository.load(restored)

    assert "^TNX" not in restored.market.assets["Bond"]
    assert restored.market.assets["Bond"]["SHY"].price == 82.02


def test_load_replaces_legacy_cotton_with_sugar(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    cotton_market = Market(
        [Asset(12, "Commodities", "Cotton", "CT=F", 0.001, 0.01, 85.0, 10_000)],
        news_probability=0,
    )
    legacy = Game(cotton_market, 2_000, save_store=repository)
    legacy.portfolio.buy(cotton_market, "CT=F", "Commodities", 2)
    repository.save(legacy)
    sugar_market = Market(
        [
            Asset(
                12, "Commodities", "Sugar #11 Futures", "SB=F",
                0.001, 0.01, 17.48, 161_749, 466_077, "open_interest",
            )
        ],
        news_probability=0,
    )
    restored = Game(sugar_market, 2_000, save_store=repository)

    repository.load(restored)

    assert "CT=F" not in restored.market.assets["Commodities"]
    assert restored.market.assets["Commodities"]["SB=F"].price == 17.48
    assert restored.portfolio.positions["SB=F"][1] == 2
    assert restored.portfolio.trades[0].ticker == "Commodities:SB=F"
