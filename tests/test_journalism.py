import pytest
from statistics import NormalDist

from trading_game.application.game import Game
from trading_game.domain.journalism import JournalismManager
from trading_game.domain.market import Market
from trading_game.domain.models import Asset, NewsEffect
from trading_game.infrastructure.savegames import JsonSaveGameRepository


def make_game(seed=17, cash=1_000_000):
    market = Market(
        [
            Asset(1, "Stock", "Alpha", "AAA", .0002, .012, 100, 1_000_000),
            Asset(2, "Stock", "Beta", "BBB", .0002, .012, 80, 1_000_000),
        ],
        seed=seed, news_probability=0,
    )
    game = Game(market, cash, seed=seed)
    game.progression.enable_admin_mode(0)
    return game


def test_news_schedule_is_fixed_seven_days_ahead_and_persistable(tmp_path):
    game = make_game()
    game.market.news_probability = 1
    game.market.ensure_news_schedule()

    assert set(game.market.scheduled_news) == set(range(1, 8))
    assert all(game.market.scheduled_news[day] for day in range(1, 8))
    assert all(
        3 <= effect.duration <= 8
        for effects in game.market.scheduled_news.values()
        for effect in effects
    )
    for effects in game.market.scheduled_news.values():
        primary = next(item for item in effects if not item.is_secondary)
        asset = game.market.assets[primary.type_asset][primary.ticker]
        mean = asset.drift + primary.drift_shift + primary.initial_shock
        sigma = asset.vol * primary.vol_mult
        same_direction_probability = (
            NormalDist().cdf(mean / sigma)
            if primary.drift_shift >= 0
            else NormalDist().cdf(-mean / sigma)
        )
        assert .50 <= same_direction_probability <= .70

    repository = JsonSaveGameRepository(tmp_path / "savegame.json")
    game.save_store = repository
    repository.save(game)
    before = {
        day: [effect.event_id for effect in effects]
        for day, effects in game.market.scheduled_news.items()
    }
    repository.load(game)
    after = {
        day: [effect.event_id for effect in effects]
        for day, effects in game.market.scheduled_news.items()
    }
    assert after == before


def test_verification_has_five_day_cooldown():
    manager = JournalismManager(seed=3)
    manager.leads = [
        {
            "id": 1, "actual_symbol": "Stock:AAA", "claimed_symbol": "Stock:AAA",
            "actual_direction": "positive", "claimed_direction": "positive",
            "importance": "moderate", "verified": False, "verification": None,
        },
        {
            "id": 2, "actual_symbol": "Stock:BBB", "claimed_symbol": "Stock:BBB",
            "actual_direction": "positive", "claimed_direction": "positive",
            "importance": "moderate", "verified": False, "verification": None,
        },
    ]
    manager.verify(1, 10)
    assert manager.verify_ready_day == 15
    with pytest.raises(ValueError, match="day 15"):
        manager.verify(2, 14)
    assert manager.verify(2, 15)["verified"] is True


def test_investigation_cost_duration_window_and_cooldown():
    game = make_game(seed=5)
    game.market.day = 100
    game.market.scheduled_news[105] = [
        NewsEffect(
            "AAA", "Alpha", "Stock", .002, 1.2, 5, 105, 5,
            "Alpha event", .003, "fixed-event",
        )
    ]
    before = game.portfolio.cash
    investigation = game.start_journalism_investigation("Stock:AAA")
    assert investigation["complete_day"] in {103, 104}
    assert game.portfolio.cash == before - 3_000
    assert game.journalism.investigation_ready_day == 110
    game.market.day = investigation["complete_day"]
    game.update_journalism()
    report = game.journalism.investigation_reports[-1]
    assert report["found"] is True
    assert report["symbol"] == "Stock:AAA"


def test_article_is_scheduled_and_hidden_conflict_can_be_penalized():
    game = make_game(seed=2)
    game.portfolio.positions["AAA"] = ("Stock", 10)
    article = game.publish_journalism_article(
        "Stock", "AAA", "positive", disclosed=True
    )
    scheduled = game.market.scheduled_news[1]
    assert article["conflict"] is True
    assert article["detected"] is False
    assert any(effect.origin == "editorial" for effect in scheduled)
    with pytest.raises(ValueError, match="day 5"):
        game.publish_journalism_article("Stock", "AAA", "positive")


def test_rival_commission_is_tied_to_exposure_and_expected_benefit():
    game = make_game(seed=9)
    rival = game.opponents.opponents[0]
    rival.portfolio.positions["AAA"] = ("Stock", 10_000)

    for day in range(5, 205, 5):
        game.market.day = day
        game.journalism._maybe_offer_commission(game.market, [rival])
        if game.journalism.commissions:
            break

    commission = game.journalism.commissions[-1]
    assert commission["symbol"] == "Stock:AAA"
    assert commission["tone"] == "positive"
    assert commission["objective"] == "Support an existing long position"
    assert commission["exposure"] == pytest.approx(1_000_000)
    assert 30 <= commission["benefit_share_pct"] <= 40
    assert commission["fee"] < commission["expected_benefit"]


def test_private_intelligence_sale_negotiates_and_queues_later_action():
    game = make_game(seed=11)
    game.market.day = 10
    game.journalism.investigation_reports.append({
        "reported_day": 10,
        "target": "Stock:AAA",
        "found": True,
        "symbol": "Stock:AAA",
        "direction": "positive",
        "importance": "strong",
        "expected_day": 14,
        "confidence": 90,
        "summary": "Actionable report",
        "commercialized": "",
    })
    rival = game.opponents.opponents[0]
    before_trades = len(rival.portfolio.trades)
    before_cash = game.portfolio.cash

    valuation = game.journalism_intelligence_valuation("report", 0, rival.id)
    rejected = game.offer_journalism_intelligence(
        "report", 0, rival.id, valuation["maximum_price"] * 2
    )
    assert rejected["status"] == "rejected"
    assert game.journalism.investigation_reports[0]["commercialized"] == ""

    countered = game.offer_journalism_intelligence(
        "report", 0, rival.id, valuation["maximum_price"] * 1.2
    )
    assert countered["status"] == "counter"
    assert game.journalism.investigation_reports[0]["commercialized"] == ""

    result = game.accept_journalism_counteroffer(
        "report", 0, rival.id, countered["counter_offer"]
    )

    assert result["status"] == "accepted"
    assert game.portfolio.cash == before_cash + countered["counter_offer"]
    assert len(rival.portfolio.trades) == before_trades
    assert rival.private_intelligence[-1]["status"] == "pending"
    assert rival.private_intelligence[-1]["action_day"] in {11, 12}


def test_resolved_publication_pays_revenue_and_tracks_readers():
    game = make_game(seed=21)
    before = game.portfolio.cash
    initial_readership = game.journalism.readership
    article = game.publish_journalism_article("Stock", "AAA", "positive")

    game.cmd_next()

    assert article["resolution_applied"] is True
    assert article["revenue_applied"] is True
    assert article["audience_level"] in {"Flop", "Regular", "Hit", "Viral"}
    assert article["readers"] > 0
    assert article["readership_applied"] is True
    assert article["readership_after"] == initial_readership + article["readership_change"]
    assert game.portfolio.cash == pytest.approx(before + article["editorial_revenue"])
    stats = game.journalism.newspaper_stats()
    assert stats["articles"] == 1
    assert stats["total_readers"] == article["readers"]
    assert stats["readership"] == article["readership_after"]
    assert stats["revenue"] == pytest.approx(article["editorial_revenue"])
