from __future__ import annotations

import math
import random
from statistics import NormalDist
from collections.abc import Iterable
from typing import Protocol

from trading_game.domain.models import Asset, NewsEffect


NEWS_RELATIONS = {
    "AAPL": (("QQQ", .8), ("SPY", .45), ("VTI", .45)),
    "MSFT": (("QQQ", .8), ("SPY", .45), ("VTI", .45)),
    "GOOGL": (("QQQ", .75), ("SPY", .4)),
    "AMZN": (("QQQ", .75), ("SPY", .4)),
    "META": (("QQQ", .7), ("SPY", .35)),
    "NVDA": (("QQQ", .85), ("SPY", .4)),
    "TSLA": (("QQQ", .55), ("VTI", .3)),
    "XOM": (("CL=F", .7), ("BZ=F", .6), ("SPY", .2)),
    "CL=F": (("BZ=F", .8), ("XOM", .65)),
    "BZ=F": (("CL=F", .8), ("XOM", .6)),
    "GC=F": (("SI=F", .65), ("TIP", .25)),
    "SI=F": (("GC=F", .6), ("HG=F", .3)),
    "ZC=F": (("ZS=F", .4), ("ZW=F", .35)),
    "ZS=F": (("ZC=F", .4), ("ZW=F", .3)),
    "ZW=F": (("ZC=F", .35), ("ZS=F", .3)),
    "TLT": (("IEF", .7), ("BND", .45), ("AMT", .2)),
    "IEF": (("TLT", .65), ("BND", .45)),
    "SPY": (("VTI", .8), ("URTH", .45), ("QQQ", .4)),
    "QQQ": (("SPY", .45), ("VTI", .4), ("URTH", .35)),
}


class NewsSource(Protocol):
    def pick(self, day: int, ticker: str, rng: random.Random) -> tuple[str, float, int] | None: ...


class Market:
    """In-memory market simulation, independent from databases and the network."""

    SUPPLY_ELASTICITY = 0.5
    SUPPLY_CONVEXITY = 0.25
    KING_COMMODITY_MULTIPLIER = 1.6
    SUPPLY_RESPONSE_DAYS = 5
    MAX_DAILY_SUPPLY_MOVE = 0.10

    def __init__(
        self,
        assets: Iterable[Asset],
        seed: int | None = None,
        news_source: NewsSource | None = None,
        news_probability: float = 0.5,
    ):
        self.rng = random.Random(seed)
        self.day = 0
        self.news_source = news_source
        self.news_probability = news_probability
        self.active_news: list[NewsEffect] = []
        self.scheduled_news: dict[int, list[NewsEffect]] = {}
        self.news_schedule_horizon = 7
        self._next_event_id = 1
        self.assets: dict[str, dict[str, Asset]] = {}
        for asset in assets:
            if (
                asset.initial_total_units is None
                and asset.total_units is not None
                and asset.total_units > 0
            ):
                asset.initial_total_units = float(asset.total_units)
            self.assets.setdefault(asset.type_asset, {})[asset.ticker] = asset
        self.price_history: dict[str, list[tuple[int, float]]] = {
            f"{kind}:{ticker}": [(0, float(asset.price))]
            for kind, items in self.assets.items()
            for ticker, asset in items.items()
        }

    def _build_news_for_day(self, day: int) -> list[NewsEffect]:
        available_types = [kind for kind, items in self.assets.items() if items]
        if not available_types or self.rng.random() >= self.news_probability:
            return []
        asset_type = self.rng.choice(available_types)
        asset = self.rng.choice(list(self.assets[asset_type].values()))
        picked = self.news_source.pick(day, asset.ticker, self.rng) if self.news_source else None
        if picked:
            title, weight, duration = picked
            drift_shift, vol_mult = effect_from_weight(title, weight, self.rng)
            duration = max(3, min(8, int(duration) + self.rng.randint(1, 2)))
        else:
            title = f"{asset.name} update"
            duration = self.rng.randint(3, 8)
            drift_shift = self.rng.uniform(-0.003, 0.003)
            vol_mult = self.rng.uniform(1.0, 1.8)
        direction = 1 if drift_shift >= 0 else -1
        target_probability = self.rng.uniform(.50, .70)
        target_z = _normal_quantile(target_probability)
        daily_sigma = max(1e-9, asset.vol * vol_mult)
        initial_shock = direction * target_z * daily_sigma - (asset.drift + drift_shift)
        event_id = f"N{self._next_event_id}"
        self._next_event_id += 1
        effect = NewsEffect(
            asset.ticker, asset.name, asset_type, drift_shift, vol_mult,
            duration, int(day), duration, title, initial_shock, event_id,
        )
        return [effect, *self._secondary_effects(effect)]

    def _secondary_effects(self, primary: NewsEffect) -> list[NewsEffect]:
        """Create modest same-sector spillovers for later journalist analysis."""
        by_ticker = {
            ticker: asset
            for assets in self.assets.values()
            for ticker, asset in assets.items()
        }
        candidates: list[tuple[Asset, float]] = []
        for ticker, coefficient in NEWS_RELATIONS.get(primary.ticker, ()):
            if ticker in by_ticker:
                candidates.append((by_ticker[ticker], coefficient))
        related_tickers = {asset.ticker for asset, _coefficient in candidates}
        candidates.extend(
            (asset, .28)
            for ticker, asset in self.assets.get(primary.type_asset, {}).items()
            if ticker != primary.ticker and ticker not in related_tickers
        )
        if not candidates or self.rng.random() >= .65:
            return []
        self.rng.shuffle(candidates)
        effects = []
        for peer, relation in candidates[:self.rng.randint(1, min(2, len(candidates)))]:
            same_direction = self.rng.random() < .75
            sign = 1.0 if same_direction else -1.0
            drift = primary.drift_shift * sign * relation * self.rng.uniform(.65, 1.0)
            effects.append(NewsEffect(
                peer.ticker, peer.name, peer.type_asset, drift,
                1.0 + max(0.0, primary.vol_mult - 1.0) * .35,
                primary.duration, primary.start_day, primary.duration,
                f"Sector spillover from {primary.ticker}",
                primary.initial_shock * sign * self.rng.uniform(.12, .28),
                primary.event_id, True,
                f"{primary.type_asset}:{primary.ticker}", "spillover",
            ))
        return effects

    def ensure_news_schedule(self, horizon: int | None = None) -> None:
        horizon = self.news_schedule_horizon if horizon is None else max(1, int(horizon))
        for day in range(self.day + 1, self.day + horizon + 1):
            if day not in self.scheduled_news:
                self.scheduled_news[day] = self._build_news_for_day(day)

    def scheduled_between(self, first_day: int, last_day: int) -> list[NewsEffect]:
        self.ensure_news_schedule(max(self.news_schedule_horizon, last_day - self.day))
        return [
            effect
            for day in range(max(self.day + 1, int(first_day)), int(last_day) + 1)
            for effect in self.scheduled_news.get(day, [])
        ]

    def schedule_editorial_effect(self, effect: NewsEffect) -> None:
        self.scheduled_news.setdefault(int(effect.start_day), []).append(effect)

    def maybe_spawn_news(self) -> NewsEffect | None:
        effects = self._build_news_for_day(self.day)
        self.active_news.extend(effects)
        return next((item for item in effects if not item.is_secondary), None)

    def step(self) -> NewsEffect | None:
        self.ensure_news_schedule()
        self.day += 1
        todays_news = self.scheduled_news.pop(self.day, [])
        self.active_news.extend(todays_news)
        spawned = next((item for item in todays_news if not item.is_secondary), None)
        for asset_type, assets in self.assets.items():
            for asset in assets.values():
                drift, vol = asset.drift, asset.vol
                for effect in self.active_news:
                    if effect.type_asset == asset_type and effect.ticker == asset.ticker:
                        drift, vol = effect.apply(
                            drift, vol, first_day=effect.start_day == self.day
                        )
                supply_step = self._supply_price_step(asset)
                market_factor = 1.0 + drift + vol * self.rng.gauss(0, 1)
                next_price = asset.price * max(0.0001, market_factor) * math.exp(supply_step)
                asset.price = round(max(0.01, next_price if next_price == next_price else asset.price), 2)
                symbol = f"{asset_type}:{asset.ticker}"
                self.price_history.setdefault(symbol, []).append((self.day, float(asset.price)))
        for effect in self.active_news:
            effect.days_remaining -= 1
        self.active_news = [effect for effect in self.active_news if effect.days_remaining > 0]
        self.ensure_news_schedule()
        return spawned

    def _supply_price_step(self, asset: Asset) -> float:
        """Apply only the unapplied part of a supply target, never a recurring bias."""
        multiplier = (
            self.KING_COMMODITY_MULTIPLIER
            if asset.type_asset == "Commodities" else 1.0
        )
        target = asset.supply_target(
            self.SUPPLY_ELASTICITY, self.SUPPLY_CONVEXITY, multiplier
        )
        if not math.isclose(target, asset.supply_target_adjustment, abs_tol=1e-12):
            asset.supply_target_adjustment = target
            asset.supply_transition_days = self.SUPPLY_RESPONSE_DAYS
        remaining = target - float(asset.supply_price_adjustment)
        if abs(remaining) <= 1e-12:
            asset.supply_price_adjustment = target
            asset.supply_transition_days = 0
            return 0.0
        days = max(1, int(asset.supply_transition_days))
        requested = remaining / days
        upward_limit = math.log1p(self.MAX_DAILY_SUPPLY_MOVE)
        downward_limit = math.log1p(-self.MAX_DAILY_SUPPLY_MOVE)
        step = min(upward_limit, max(downward_limit, requested))
        asset.supply_price_adjustment += step
        asset.supply_transition_days = max(0, days - 1)
        remainder = target - asset.supply_price_adjustment
        if asset.supply_transition_days == 0 and abs(remainder) > 1e-12:
            applicable_limit = upward_limit if remainder > 0 else abs(downward_limit)
            asset.supply_transition_days = max(
                1, math.ceil(abs(remainder) / applicable_limit)
            )
        return step

    def supply_index(self, asset_type: str, ticker: str) -> float | None:
        return self.assets[asset_type][ticker].supply_index()

    def change_total_quantity(
        self, asset_type: str, ticker: str, quantity_delta: float
    ) -> float:
        """Change economic supply without conflating it with ordinary asset transfers."""
        asset = self.assets[asset_type][ticker]
        if asset.total_units is None or asset.initial_total_units is None:
            raise ValueError("This asset has no measurable total quantity")
        updated = float(asset.total_units) + float(quantity_delta)
        if not math.isfinite(updated) or updated <= 0:
            raise ValueError("Total quantity must remain positive")
        asset.total_units = updated
        return updated

    def apply_trade_impact(self, asset_type: str, ticker: str, qty: int, side: str, impact_pct: float) -> None:
        del qty
        asset = self.assets[asset_type][ticker]
        direction = 1.0 if side.upper() == "BUY" else -1.0
        asset.price = round(max(0.01, asset.price * (1.0 + direction * max(0.0, impact_pct))), 2)

    def quote(self, asset_type: str, ticker: str) -> float:
        try:
            return self.assets[asset_type][ticker].price
        except KeyError as exc:
            raise ValueError(f"Unknown pair ({asset_type}, {ticker})") from exc

    def snapshot(self, asset_type: str | None = None) -> dict[str, float]:
        if asset_type is not None:
            return {ticker: round(asset.price, 2) for ticker, asset in self.assets[asset_type].items()}
        return {
            f"{kind}:{ticker}": round(asset.price, 2)
            for kind, assets in self.assets.items()
            for ticker, asset in assets.items()
        }


POSITIVE_WORDS = {"surge", "profit", "rally", "gain", "beats", "record", "upgrade", "growth", "strong", "recover"}
NEGATIVE_WORDS = {"outage", "sell", "fall", "slump", "layoffs", "probe", "risk", "drop", "decline", "miss", "crash", "ban", "war", "tariff", "sanction"}


def sentiment_sign(title: str) -> int:
    words = set(title.lower().replace("-", " ").split())
    score = len(words & POSITIVE_WORDS) - len(words & NEGATIVE_WORDS)
    return (score > 0) - (score < 0)


def effect_from_weight(title: str, weight: float, rng: random.Random) -> tuple[float, float]:
    sign = sentiment_sign(title) or (1 if rng.random() < 0.5 else -1)
    drift = max(-0.005, min(0.005, sign * 0.0015 * weight * rng.uniform(0.8, 1.2)))
    volatility = min(1.8, 1.0 + rng.uniform(0.05, 0.15) + 0.25 * max(0.0, weight - 1.0))
    return drift, volatility


def _normal_quantile(probability: float) -> float:
    """Return the z-score used to target a first-day directional probability."""
    probability = min(.999999, max(.000001, float(probability)))
    return NormalDist().inv_cdf(probability)
