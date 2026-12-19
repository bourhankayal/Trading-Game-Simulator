"""Backward-compatible news helpers without import-time network access."""

import random

from trading_game.config import DEFAULT_PATHS
from trading_game.domain.market import effect_from_weight, sentiment_sign
from trading_game.domain.models import NewsEffect
from trading_game.infrastructure.sqlite_repositories import SqliteNewsRepository
from trading_game.infrastructure.yahoo_news import duration_for, estimate_weight, refresh_news


def default_duration_and_cooldown(title: str):
    return duration_for(title)


def setup_news_db():
    repository = SqliteNewsRepository(DEFAULT_PATHS.news_db)
    repository.ensure_schema()
    import sqlite3
    return sqlite3.connect(DEFAULT_PATHS.news_db)


def pick_news_for_ticker(day: int, ticker: str, rng: random.Random):
    picked = SqliteNewsRepository(DEFAULT_PATHS.news_db).pick(day, ticker, rng)
    if not picked:
        return None
    title, weight, duration = picked
    return 0, title, weight, duration


def init_news_db(per_ticker: int = 20):
    from trading_game.infrastructure.sqlite_repositories import SqliteAssetRepository
    assets = SqliteAssetRepository(DEFAULT_PATHS.market_db).list_assets()
    return refresh_news(DEFAULT_PATHS.news_db, [asset.ticker for asset in assets], per_ticker)


__all__ = [
    "NewsEffect", "default_duration_and_cooldown", "effect_from_weight",
    "estimate_weight", "init_news_db", "pick_news_for_ticker",
    "sentiment_sign", "setup_news_db",
]
