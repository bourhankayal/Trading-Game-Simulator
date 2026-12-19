import sqlite3

import pytest

from trading_game.infrastructure.sqlite_repositories import (
    SqliteAssetRepository,
    calibrated_market_parameters,
)
from trading_game.infrastructure.yahoo_market_data import metadata_from_info


def test_yahoo_metadata_normalizes_equities_funds_and_futures():
    equity = metadata_from_info(
        {"quoteType": "EQUITY", "sharesOutstanding": 1_000, "volume": 50, "regularMarketPrice": 20}
    )
    fund = metadata_from_info(
        {"quoteType": "ETF", "totalAssets": 10_000, "navPrice": 25, "volume": 80}
    )
    future = metadata_from_info(
        {"quoteType": "FUTURE", "openInterest": 700, "volume": 90}
    )

    assert (equity.total_units, equity.supply_type) == (1_000, "shares")
    assert (fund.total_units, fund.supply_type) == (400, "fund_units")
    assert (future.total_units, future.supply_type) == (700, "open_interest")


def test_repository_replaces_tnx_and_loads_cached_metadata(tmp_path):
    path = tmp_path / "market.db"
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE Asset (
                id_asset INTEGER PRIMARY KEY, name TEXT, ticker TEXT,
                type TEXT, currency TEXT, drift REAL, vol REAL
            );
            CREATE TABLE Price (
                id_price INTEGER PRIMARY KEY, id_asset INTEGER, date DATE,
                price REAL, volume REAL, UNIQUE(id_asset, date)
            );
            INSERT INTO Asset VALUES (1, 'US 10Y Treasury Yield', '^TNX', 'Bond', 'USD', 0.001, 0.01);
            INSERT INTO Price (id_asset, date, price, volume) VALUES (1, '2025-01-01', 4.2, 0);
        """)

    repository = SqliteAssetRepository(path)
    repository.ensure_schema()
    repository.upsert_market_metadata(1, 2_000, 10_000, "fund_units", "2026-08-19")
    repository.add_price_snapshot(1, "2026-08-19", 82.0, 2_000)
    asset = repository.list_assets()[0]

    assert asset.ticker == "SHY"
    assert asset.price == 82.0
    assert asset.volume == 2_000
    assert asset.total_units == 10_000
    assert asset.ownership_percent(250) == 2.5
    assert asset.drift == 0.001
    assert asset.vol == pytest.approx(0.009)


def test_market_calibration_strengthens_trend_and_reduces_noise():
    assert calibrated_market_parameters("Bond", 0.0, 0.002) == pytest.approx((0.00008, 0.0018))
    assert calibrated_market_parameters("Commodities", 0.0002, 0.02) == pytest.approx((0.00025, 0.018))
    assert calibrated_market_parameters("Stock", 0.0004, 0.01) == pytest.approx((0.0005, 0.0085))
