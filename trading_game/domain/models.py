from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(slots=True)
class Asset:
    id_asset: int
    type_asset: str
    name: str
    ticker: str
    drift: float
    vol: float
    price: float
    volume: int
    total_units: float | None = None
    supply_type: str = "unknown"
    market_data_date: str | None = None
    initial_total_units: float | None = None
    supply_price_adjustment: float = 0.0
    supply_target_adjustment: float = 0.0
    supply_transition_days: int = 0

    def ownership_percent(self, quantity: int) -> float | None:
        if self.total_units is None or self.total_units <= 0:
            return None
        return max(0.0, float(quantity) / self.total_units * 100.0)

    def supply_index(self) -> float | None:
        """Current global quantity expressed on its game-start base of 100."""
        if (
            self.total_units is None or self.initial_total_units is None
            or self.total_units <= 0 or self.initial_total_units <= 0
        ):
            return None
        return 100.0 * float(self.total_units) / float(self.initial_total_units)

    def supply_target(
        self, elasticity: float = 0.5, convexity: float = 0.25,
        multiplier: float = 1.0,
    ) -> float:
        """Unbounded convex log-price target implied by the current quantity."""
        index = self.supply_index()
        if index is None:
            return 0.0
        shortage = math.log(100.0 / index)
        response = (
            max(0.0, float(elasticity)) * shortage
            + max(0.0, float(convexity)) * shortage * abs(shortage)
        )
        return max(0.0, float(multiplier)) * response


@dataclass(frozen=True, slots=True)
class Trade:
    day: int
    ticker: str
    side: str
    qty: int
    price: float


@dataclass(slots=True)
class NewsEffect:
    ticker: str
    name: str
    type_asset: str
    drift_shift: float
    vol_mult: float
    days_remaining: int
    start_day: int = 0
    duration: int = 0
    title: str = ""
    initial_shock: float = 0.0
    event_id: str = ""
    is_secondary: bool = False
    source_symbol: str = ""
    origin: str = "market"

    def apply(
        self, drift: float, vol: float, first_day: bool = False
    ) -> tuple[float, float]:
        shock = self.initial_shock if first_day else 0.0
        return drift + self.drift_shift + shock, vol * self.vol_mult
