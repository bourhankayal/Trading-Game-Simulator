from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from trading_game.infrastructure.sqlite_repositories import SqliteAssetRepository


@dataclass(frozen=True, slots=True)
class YahooMarketMetadata:
    daily_volume: float | None
    total_units: float | None
    supply_type: str
    price: float | None


def metadata_from_info(info: dict[str, Any]) -> YahooMarketMetadata:
    """Normalize Yahoo fields for equities, funds and futures."""
    quote_type = str(info.get("quoteType") or "").upper()
    volume = _positive_number(info.get("volume") or info.get("regularMarketVolume"))
    price = _positive_number(info.get("regularMarketPrice") or info.get("currentPrice"))

    if quote_type == "FUTURE":
        return YahooMarketMetadata(
            volume, _positive_number(info.get("openInterest")), "open_interest", price
        )

    shares = _positive_number(
        info.get("sharesOutstanding") or info.get("impliedSharesOutstanding")
    )
    if quote_type in {"ETF", "MUTUALFUND"}:
        if shares is None:
            total_assets = _positive_number(info.get("totalAssets"))
            nav = _positive_number(info.get("navPrice")) or price
            if total_assets is not None and nav is not None:
                shares = total_assets / nav
        return YahooMarketMetadata(volume, shares, "fund_units", price)

    return YahooMarketMetadata(volume, shares, "shares", price)


def refresh_market_metadata(
    repository: SqliteAssetRepository, tickers: set[str] | None = None
) -> dict[str, int]:
    """Explicit Yahoo network refresh; cached values remain usable offline."""
    import yfinance as yf

    as_of = datetime.now(timezone.utc).date().isoformat()
    updated = 0
    missing = 0
    failed = 0
    for asset_id, _asset_type, ticker in repository.symbols():
        if tickers is not None and ticker not in tickers:
            continue
        try:
            metadata = metadata_from_info(yf.Ticker(ticker).get_info())
            repository.upsert_market_metadata(
                asset_id,
                metadata.daily_volume,
                metadata.total_units,
                metadata.supply_type,
                as_of,
            )
            # SHY replaces the non-tradeable ^TNX index, so it needs a valid price row.
            if ticker in {"SHY", "SB=F"} and metadata.price is not None:
                repository.add_price_snapshot(
                    asset_id, as_of, metadata.price, metadata.daily_volume
                )
            if metadata.total_units is None:
                missing += 1
            updated += 1
        except Exception:
            failed += 1
    return {"updated": updated, "missing_total": missing, "failed": failed}


def _positive_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None
