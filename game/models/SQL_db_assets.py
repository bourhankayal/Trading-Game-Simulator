"""Legacy asset catalogue. Database updates are now explicit infrastructure tasks."""

from trading_game.config import DEFAULT_PATHS
from trading_game.infrastructure.sqlite_repositories import SqliteAssetRepository


assets = [
    (asset.name, asset.ticker, asset.type_asset)
    for asset in SqliteAssetRepository(DEFAULT_PATHS.market_db).list_assets()
]

__all__ = ["assets"]
