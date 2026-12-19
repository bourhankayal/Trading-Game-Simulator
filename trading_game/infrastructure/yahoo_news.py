from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path

PROXIES = {"GC=F": "GLD", "SI=F": "SLV", "CL=F": "USO", "BZ=F": "BNO", "NG=F": "UNG"}


def estimate_weight(title: str) -> float:
    lowered = title.lower()
    if any(word in lowered for word in ("surge", "plunge", "crash", "record", "ban")):
        return 3.5
    if any(word in lowered for word in ("inflation", "fed", "rate", "tariff", "war")):
        return 2.5
    if any(word in lowered for word in ("beat", "upgrade", "gain", "miss", "drop")):
        return 2.0
    return 1.0


def duration_for(title: str) -> tuple[int, int, int]:
    lowered = title.lower()
    if any(word in lowered for word in ("earnings", "results", "quarter")):
        return 1, 3, 5
    if any(word in lowered for word in ("fed", "inflation", "opec", "tariff")):
        return 2, 5, 10
    return 1, 4, 7


def refresh_news(path: Path, tickers: Iterable[str], per_ticker: int = 15) -> int:
    """Explicit network operation. Never runs merely because a module is imported."""
    import yfinance as yf

    inserted = 0
    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM news_template")
        connection.execute("DELETE FROM news_cooldown")
        seen: set[str] = set()
        for ticker in tickers:
            try:
                items = (yf.Ticker(PROXIES.get(ticker, ticker)).news or [])[:per_ticker]
            except Exception:
                continue
            for item in items:
                title = item.get("title") or item.get("content", {}).get("title")
                if not title or title in seen:
                    continue
                minimum, maximum, cooldown = duration_for(title)
                connection.execute(
                    "INSERT INTO news_template (title, ticker, weight, duration_min, duration_max, cooldown_days) VALUES (?, ?, ?, ?, ?, ?)",
                    (title, ticker, estimate_weight(title), minimum, maximum, cooldown),
                )
                seen.add(title)
                inserted += 1
    return inserted
