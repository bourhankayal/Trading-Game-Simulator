import random
import sqlite3

from trading_game.infrastructure.sqlite_repositories import SqliteNewsRepository
from trading_game.infrastructure.yahoo_news import duration_for, estimate_weight


def test_news_classification_helpers():
    assert estimate_weight("Stock crashes after record outage") == 3.5
    assert estimate_weight("Fed rate decision") == 2.5
    assert duration_for("Quarter earnings") == (1, 3, 5)


def test_sqlite_news_repository_respects_cooldown(tmp_path):
    path = tmp_path / "news.db"
    repository = SqliteNewsRepository(path)
    repository.ensure_schema()
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO news_template (title, ticker, weight, duration_min, duration_max, cooldown_days) VALUES (?, ?, ?, ?, ?, ?)",
            ("AAA beats estimates", "AAA", 2.0, 2, 2, 5),
        )

    first = repository.pick(0, "AAA", random.Random(1))
    assert first == ("AAA beats estimates", 2.0, 2)
    assert repository.pick(3, "AAA", random.Random(1)) is None
    assert repository.pick(5, "AAA", random.Random(1)) is not None
