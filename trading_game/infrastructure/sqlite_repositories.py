from __future__ import annotations

import random
import sqlite3
from pathlib import Path

from trading_game.domain.models import Asset


def calibrated_market_parameters(asset_type: str, drift: float, volatility: float) -> tuple[float, float]:
    """Return gentler daily parameters while preserving each asset's identity."""
    if asset_type == "Bond":
        adjusted_drift = max(drift, 0.00008)
        volatility_multiplier = 0.90
    else:
        adjusted_drift = drift * 1.25
        volatility_multiplier = 0.90 if asset_type == "Commodities" else 0.85
    return adjusted_drift, volatility * volatility_multiplier


class SqliteAssetRepository:
    def __init__(self, path: Path):
        self.path = Path(path)

    def ensure_schema(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(f"Market database not found: {self.path}")
        with sqlite3.connect(self.path) as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS AssetMarketMetadata (
                    id_asset INTEGER PRIMARY KEY,
                    daily_volume REAL,
                    total_units REAL,
                    supply_type TEXT NOT NULL DEFAULT 'unknown',
                    as_of TEXT,
                    source TEXT NOT NULL DEFAULT 'Yahoo Finance',
                    FOREIGN KEY (id_asset) REFERENCES Asset(id_asset)
                );
                UPDATE Asset
                SET ticker = 'SHY', name = 'iShares 1-3 Year Treasury Bond ETF'
                WHERE ticker = '^TNX';
                UPDATE Asset
                SET ticker = 'SB=F', name = 'Sugar #11 Futures'
                WHERE ticker = 'CT=F';
            """)

    def list_assets(self) -> list[Asset]:
        self.ensure_schema()
        query = """
            SELECT a.id_asset, a.type, a.name, a.ticker,
                   COALESCE(a.drift, 0), COALESCE(a.vol, 0),
                   COALESCE(p.price, 0),
                   COALESCE(m.daily_volume, p.volume, 0),
                   m.total_units, COALESCE(m.supply_type, 'unknown'), m.as_of
            FROM Asset a
            LEFT JOIN Price p ON p.id_price = (
                SELECT p2.id_price FROM Price p2
                WHERE p2.id_asset = a.id_asset
                ORDER BY p2.date DESC, p2.id_price DESC LIMIT 1
            )
            LEFT JOIN AssetMarketMetadata m ON m.id_asset = a.id_asset
            ORDER BY a.type, a.ticker
        """
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute(query).fetchall()
        assets = []
        for row in rows:
            drift, volatility = calibrated_market_parameters(
                row[1], float(row[4]), float(row[5])
            )
            assets.append(Asset(
                int(row[0]), row[1], row[2], row[3], drift, volatility,
                float(row[6]), int(row[7]),
                None if row[8] is None else float(row[8]), row[9], row[10],
            ))
        return assets

    def symbols(self) -> list[tuple[int, str, str]]:
        self.ensure_schema()
        with sqlite3.connect(self.path) as connection:
            return [
                (int(asset_id), asset_type, ticker)
                for asset_id, asset_type, ticker in connection.execute(
                    "SELECT id_asset, type, ticker FROM Asset ORDER BY type, ticker"
                )
            ]

    def upsert_market_metadata(
        self,
        asset_id: int,
        daily_volume: float | None,
        total_units: float | None,
        supply_type: str,
        as_of: str,
    ) -> None:
        self.ensure_schema()
        with sqlite3.connect(self.path) as connection:
            connection.execute("""
                INSERT INTO AssetMarketMetadata
                    (id_asset, daily_volume, total_units, supply_type, as_of)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id_asset) DO UPDATE SET
                    daily_volume = excluded.daily_volume,
                    total_units = excluded.total_units,
                    supply_type = excluded.supply_type,
                    as_of = excluded.as_of,
                    source = 'Yahoo Finance'
            """, (asset_id, daily_volume, total_units, supply_type, as_of))

    def add_price_snapshot(
        self, asset_id: int, date: str, price: float, volume: float | None
    ) -> None:
        with sqlite3.connect(self.path) as connection:
            connection.execute("""
                INSERT INTO Price (id_asset, date, price, volume)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id_asset, date) DO UPDATE SET
                    price = excluded.price, volume = excluded.volume
            """, (asset_id, date, price, volume or 0))


class SqliteNewsRepository:
    def __init__(self, path: Path):
        self.path = Path(path)

    def ensure_schema(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS news_template (
                    id_news INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 1.0,
                    duration_min INTEGER NOT NULL,
                    duration_max INTEGER NOT NULL,
                    cooldown_days INTEGER
                );
                CREATE TABLE IF NOT EXISTS news_cooldown (
                    id_news INTEGER PRIMARY KEY,
                    next_day INTEGER NOT NULL DEFAULT 0
                );
                UPDATE news_template SET ticker = 'SHY' WHERE ticker = '^TNX';
                UPDATE news_template SET ticker = 'SB=F' WHERE ticker = 'CT=F';
            """)

    def pick(self, day: int, ticker: str, rng: random.Random) -> tuple[str, float, int] | None:
        self.ensure_schema()
        with sqlite3.connect(self.path) as connection:
            rows = connection.execute("""
                SELECT nt.id_news, nt.title, nt.weight, nt.duration_min,
                       nt.duration_max, COALESCE(nt.cooldown_days, 0)
                FROM news_template nt
                LEFT JOIN news_cooldown nc ON nc.id_news = nt.id_news
                WHERE nt.ticker = ? AND (nc.next_day IS NULL OR nc.next_day <= ?)
            """, (ticker, day)).fetchall()
            if not rows:
                return None
            news_id, title, weight, minimum, maximum, cooldown = rng.choice(rows)
            duration = rng.randint(int(minimum), int(maximum))
            connection.execute("""
                INSERT INTO news_cooldown (id_news, next_day) VALUES (?, ?)
                ON CONFLICT(id_news) DO UPDATE SET next_day = excluded.next_day
            """, (news_id, day + int(cooldown)))
        return title, float(weight), duration
