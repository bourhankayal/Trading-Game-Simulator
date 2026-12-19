from __future__ import annotations

from dataclasses import replace

from trading_game.application.game import Game
from trading_game.config import DEFAULT_PATHS, DEFAULT_START_CASH, ProjectPaths
from trading_game.domain.market import Market
from trading_game.infrastructure.sqlite_repositories import SqliteAssetRepository, SqliteNewsRepository
from trading_game.infrastructure.savegames import JsonSaveGameRepository
from trading_game.infrastructure.yahoo_market_data import refresh_market_metadata
from trading_game.infrastructure.yahoo_news import refresh_news


def create_game(
    seed: int | None = None,
    start_cash: float = DEFAULT_START_CASH,
    paths: ProjectPaths = DEFAULT_PATHS,
    update_news: bool = False,
    update_market_data: bool = False,
    player_name: str = "Player",
) -> Game:
    assets_repo = SqliteAssetRepository(paths.market_db)
    assets_repo.ensure_schema()
    news_repo = SqliteNewsRepository(paths.news_db)
    news_repo.ensure_schema()
    if update_market_data:
        refresh_market_metadata(assets_repo)
    assets = assets_repo.list_assets()
    if update_news:
        refresh_news(paths.news_db, [asset.ticker for asset in assets])

    def market_factory(current_seed: int | None) -> Market:
        # A fresh market must not reuse mutated Asset instances.
        fresh_assets = [replace(asset) for asset in assets_repo.list_assets()]
        return Market(fresh_assets, seed=current_seed, news_source=news_repo)

    save_store = JsonSaveGameRepository(paths.save_file)
    return Game(
        market_factory(seed), start_cash, market_factory, seed, save_store,
        player_name=player_name,
    )
