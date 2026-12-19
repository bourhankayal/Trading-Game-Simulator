import pytest

from trading_game.application.game import Game
from trading_game.domain.market import Market
from trading_game.domain.models import Asset
from trading_game.domain.trader import TraderManager
from trading_game.infrastructure.savegames import JsonSaveGameRepository


def make_game(cash=100_000, save_store=None):
    market = Market(
        [
            Asset(1, "Stock", "Alpha", "AAA", 0, 0, 100, 100_000, 2_000),
            Asset(2, "ETF", "Beta", "BBB", 0, 0, 50, 100_000, 5_000),
        ],
        seed=1, news_probability=0,
    )
    return Game(market, cash, save_store=save_store, player_name="BK")


def test_short_reserves_collateral_and_counts_against_global_supply():
    game = make_game()
    before = game.available_units("Stock", "AAA")

    game.short_player_position("Stock", "AAA", 100)

    assert game.available_units("Stock", "AAA") == before - 100
    assert game.portfolio.short_positions["AAA"] == ("Stock", 100)
    assert game.portfolio.short_collateral == pytest.approx(10_000, rel=.002)
    assert game.portfolio.cash < 100_000
    assert game.portfolio.value(game.market) == pytest.approx(99_990, rel=.002)
    game.validate_global_supply()

    game.cover_player_position("Stock", "AAA", 40)
    assert game.available_units("Stock", "AAA") == before - 60
    assert game.portfolio.short_positions["AAA"][1] == 60
    assert game.portfolio.short_collateral_by_ticker["AAA"] > 0


def test_margin_buy_creates_debt_and_respects_leverage_limit():
    game = make_game()
    result = game.margin_buy_player("Stock", "AAA", 1_100)

    assert result["margin_borrowed"] > 0
    assert game.portfolio.margin_debt > 0
    assert game.margin_status()["leverage"] <= 1.5

    with pytest.raises(ValueError, match="maximum gross exposure"):
        game.margin_buy_player("Stock", "AAA", 500)


def test_oco_executes_one_exit_and_cancels_its_sibling():
    game = make_game()
    game.cmd_buy(["Stock", "AAA", "100"])
    current = game.market.quote("Stock", "AAA")
    stop, take = game.trader.place_protection(
        game, "Stock", "AAA", 100, current * .95, current * 1.05
    )

    game.market.assets["Stock"]["AAA"].price = current * .90
    game.market.day = 1
    game.trader.on_day(game)

    assert stop.status == "EXECUTED"
    assert take.status == "CANCELLED"
    assert "AAA" not in game.portfolio.positions


def test_algorithm_dsl_accepts_multiple_safe_conditions_and_rejects_python():
    parsed = TraderManager.parse_algorithm(
        "IF MA5 > MA20 AND RSI14 < 70 THEN BUY 3% STOP 5% TAKE 10%"
    )
    assert len(parsed["conditions"]) == 2
    assert parsed["connectors"] == ["AND"]
    assert parsed["action"] == "BUY"

    with pytest.raises(ValueError):
        TraderManager.parse_algorithm("import os; os.remove('save.json')")


def test_structured_strategy_reports_lines_and_supports_long_and_short_rules():
    code = """strategy "Trend both ways"
asset Stock:AAA

entry long when:
    MA5 > MA20
exit long when:
    MA5 < MA20
entry short when:
    MA5 < MA20
exit short when:
    MA5 > MA20
position:
    capital = 5%
    stop_loss = 4%
    take_profit = 8%
    trailing_stop = 3%
    max_holding_days = 20
"""
    parsed = TraderManager.parse_strategy(code)

    assert parsed["entry_long"]["conditions"][0]["indicator"] == "MA5"
    assert parsed["entry_short"]["conditions"][0]["operator"] == "<"
    assert parsed["position"]["trailing_stop_pct"] == 3

    with pytest.raises(ValueError, match="Line 2"):
        TraderManager.parse_strategy("entry long when:\n    PRICE moons")


def test_paper_algorithm_and_seen_history_backtest():
    game = make_game()
    game.market.price_history["Stock:AAA"] = [
        (day, 100.0 + day) for day in range(40)
    ]
    game.market.day = 39
    strategy = game.trader.add_algorithm(
        game, "Cross", "Stock", "AAA",
        "IF MA5 > MA20 THEN BUY 3% STOP 5% TAKE 10%",
        paper=True,
    )

    game.trader.on_day(game)
    result = game.trader.backtest(
        game, "Stock", "AAA", "IF MA5 > MA20 THEN BUY 3%"
    )

    assert strategy.paper_qty > 0
    assert result["days"] == 40
    assert result["trades"] == 1
    assert result["return_pct"] > 0


def test_structured_backtest_has_benchmark_metrics_and_trade_log():
    game = make_game()
    game.market.price_history["Stock:AAA"] = [
        (day, 100 + day if day < 40 else 180 - day) for day in range(70)
    ]
    code = """entry long when:
    MA5 > MA20
exit long when:
    MA5 < MA20
entry short when:
    MA5 < MA20
exit short when:
    MA5 > MA20
position:
    capital = 10%
    stop_loss = 8%
    take_profit = 20%
    max_holding_days = 20
"""

    result = game.trader.backtest(game, "Stock", "AAA", code)

    assert result["trades"] >= 2
    assert result["transactions"] >= result["trades"] * 2
    assert len(result["equity_curve"]) == 70
    assert len(result["benchmark_curve"]) == 70
    assert {trade["side"] for trade in result["trade_log"]} == {"LONG", "SHORT"}
    assert result["benchmark_budget"] == 10_000
    assert result["benchmark_budget_pct"] == 10
    expected_benchmark = 90_000 + 10_000 / 100 * 111
    assert result["benchmark_final"] == pytest.approx(expected_benchmark)


def test_backtest_is_attached_to_the_selected_named_strategy_and_persists():
    game = make_game()
    game.market.price_history["Stock:AAA"] = [
        (day, 100 + day if day < 40 else 180 - day) for day in range(70)
    ]
    game.market.day = 69
    code = """entry long when:
    MA5 > MA20
exit long when:
    MA5 < MA20
position:
    capital = 5%
    max_holding_days = 15
"""
    strategy = game.trader.add_algorithm(
        game, "Named momentum", "Stock", "AAA", code, paper=True
    )

    result = game.trader.backtest_strategy(game, strategy.id)

    assert result["strategy_id"] == strategy.id
    assert result["strategy_name"] == "Named momentum"
    assert result["asset"] == "Stock:AAA"
    assert strategy.backtest_history == [result]
    restored = TraderManager.from_dict(game.trader.to_dict())
    assert restored.algorithms[0].backtest_history == [result]


def test_strategy_revision_duplicate_archive_and_restore_keep_history():
    game = make_game()
    game.market.price_history["Stock:AAA"] = [
        (day, 100 + day if day < 40 else 180 - day) for day in range(70)
    ]
    game.market.day = 69
    first_code = """entry long when:
    MA5 > MA20
exit long when:
    MA5 < MA20
position:
    capital = 5%
"""
    second_code = first_code.replace("capital = 5%", "capital = 7%")
    strategy = game.trader.add_algorithm(
        game, "Revision test", "Stock", "AAA", first_code, paper=True
    )
    original_result = game.trader.backtest_strategy(game, strategy.id)

    updated = game.trader.update_algorithm(
        game, strategy.id, "Revision test v2", "Stock", "AAA", second_code,
        7, 2, 4, True,
    )
    duplicate = game.trader.duplicate_algorithm(game, strategy.id)
    game.trader.archive_algorithm(game, strategy.id)

    assert updated.revision == 2
    assert not updated.active
    assert updated.archived
    assert updated.backtest_history == [original_result]
    assert original_result["strategy_revision"] == 1
    assert original_result["code_snapshot"] == first_code.strip()
    assert duplicate.name == "Revision test v2 copy"
    assert not duplicate.active
    assert duplicate.backtest_history == []

    game.trader.restore_algorithm(game, strategy.id)
    assert not updated.archived
    assert not updated.active
    restored = TraderManager.from_dict(game.trader.to_dict())
    restored_strategy = restored.algorithm(strategy.id)
    assert restored_strategy.revision == 2
    assert restored_strategy.backtest_history == [original_result]


def test_trader_state_round_trip(tmp_path):
    repository = JsonSaveGameRepository(tmp_path / "save.json")
    game = make_game(save_store=repository)
    game.short_player_position("ETF", "BBB", 100)
    game.margin_buy_player("Stock", "AAA", 1_050)
    game.trader.place_order(
        game, "LIMIT_BUY", "ETF", "BBB", 1, 40,
        expires_day=20,
    )
    game.trader.add_algorithm(
        game, "Paper", "Stock", "AAA", "IF RSI14 < 30 THEN BUY 2%",
        paper=True,
    )
    repository.save(game)

    restored = make_game(cash=10, save_store=repository)
    repository.load(restored)

    assert restored.portfolio.short_positions == game.portfolio.short_positions
    assert restored.portfolio.short_collateral_by_ticker == game.portfolio.short_collateral_by_ticker
    assert restored.portfolio.margin_debt == pytest.approx(game.portfolio.margin_debt)
    assert restored.trader.to_dict() == game.trader.to_dict()
    restored.validate_global_supply()
