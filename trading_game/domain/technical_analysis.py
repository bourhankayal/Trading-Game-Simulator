from __future__ import annotations

from dataclasses import dataclass
import math
import statistics
from typing import Any, Iterable


def _sma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def _returns(values: list[float]) -> list[float]:
    return [b / a - 1.0 for a, b in zip(values, values[1:]) if a > 0]


def _rsi(values: list[float], window: int = 14) -> float | None:
    if len(values) <= window:
        return None
    changes = [b - a for a, b in zip(values[-window - 1 :], values[-window:])]
    gains = sum(max(change, 0.0) for change in changes) / window
    losses = sum(max(-change, 0.0) for change in changes) / window
    if losses <= 1e-12:
        return 100.0 if gains > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def _fmt(value: float | None, suffix: str = "") -> str:
    return "not enough history" if value is None else f"{value:,.2f}{suffix}"


@dataclass(frozen=True, slots=True)
class TechnicalReport:
    symbol: str
    price: float
    history_points: int
    regime: str
    risk: str
    score: int
    confidence: int
    horizon: str
    summary: str
    bullish_signals: tuple[str, ...]
    bearish_signals: tuple[str, ...]
    contradictions: tuple[str, ...]
    indicators: dict[str, float | None]
    entry_zone: tuple[float, float]
    invalidation: float
    suggested_capital_pct: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "price": self.price,
            "history_points": self.history_points,
            "regime": self.regime,
            "risk": self.risk,
            "score": self.score,
            "confidence": self.confidence,
            "horizon": self.horizon,
            "summary": self.summary,
            "bullish_signals": list(self.bullish_signals),
            "bearish_signals": list(self.bearish_signals),
            "contradictions": list(self.contradictions),
            "indicators": dict(self.indicators),
            "entry_zone": self.entry_zone,
            "invalidation": self.invalidation,
            "suggested_capital_pct": self.suggested_capital_pct,
        }


class TechnicalAnalysisService:
    """Deterministic analysis of information already visible to the player."""

    WINDOWS = (5, 10, 20, 30)

    @classmethod
    def analyze(cls, symbol: str, history: Iterable[tuple[int, float]]) -> TechnicalReport:
        ordered = sorted({int(day): float(price) for day, price in history if float(price) > 0}.items())
        values = [price for _day, price in ordered]
        if not values:
            raise ValueError("No price history is available for this asset")
        price = values[-1]
        ma5, ma10, ma20, ma30 = (_sma(values, window) for window in cls.WINDOWS)
        rsi = _rsi(values)
        recent_returns = _returns(values[-21:])
        volatility = (
            statistics.stdev(recent_returns) * math.sqrt(365.0) * 100.0
            if len(recent_returns) >= 2 else None
        )
        momentum5 = (price / values[-6] - 1.0) * 100.0 if len(values) >= 6 else None
        momentum20 = (price / values[-21] - 1.0) * 100.0 if len(values) >= 21 else None
        band_mid = ma20
        band_std = statistics.pstdev(values[-20:]) if len(values) >= 20 else None
        band_upper = band_mid + 2 * band_std if band_mid is not None and band_std is not None else None
        band_lower = band_mid - 2 * band_std if band_mid is not None and band_std is not None else None
        support = min(values[-20:])
        resistance = max(values[-20:])

        bullish: list[str] = []
        bearish: list[str] = []
        score = 0
        if ma10 is not None and ma30 is not None:
            if ma10 > ma30:
                bullish.append("The 10-day average is above the 30-day average.")
                score += 2
            elif ma10 < ma30:
                bearish.append("The 10-day average is below the 30-day average.")
                score -= 2
        if ma20 is not None:
            if price > ma20:
                bullish.append("Price is trading above its 20-day average.")
                score += 1
            elif price < ma20:
                bearish.append("Price is trading below its 20-day average.")
                score -= 1
        if momentum5 is not None:
            if momentum5 > 1.0:
                bullish.append(f"Five-day momentum is positive ({momentum5:+.1f}%).")
                score += 1
            elif momentum5 < -1.0:
                bearish.append(f"Five-day momentum is negative ({momentum5:+.1f}%).")
                score -= 1
        if rsi is not None:
            if rsi >= 70:
                bearish.append(f"RSI is stretched ({rsi:.0f}); pullback risk is elevated.")
                score -= 1
            elif rsi <= 30:
                bullish.append(f"RSI is depressed ({rsi:.0f}); rebound potential is present.")
                score += 1
        if band_upper is not None and price >= band_upper:
            bearish.append("Price is touching the upper Bollinger band.")
            score -= 1
        elif band_lower is not None and price <= band_lower:
            bullish.append("Price is touching the lower Bollinger band.")
            score += 1

        contradictions: list[str] = []
        if bullish and bearish:
            contradictions.append(
                "Trend and timing indicators disagree; confirmation is weaker than the headline direction."
            )
        if momentum5 is not None and momentum20 is not None and momentum5 * momentum20 < 0:
            contradictions.append("Short-term momentum has reversed against the 20-day move.")
        enough = min(1.0, max(0.15, (len(values) - 1) / 30.0))
        agreement = abs(score) / max(1, len(bullish) + len(bearish))
        confidence = round(min(90.0, 25.0 + 45.0 * enough + 20.0 * agreement))
        regime = (
            "Strong bullish" if score >= 4 else "Bullish" if score >= 2 else
            "Strong bearish" if score <= -4 else "Bearish" if score <= -2 else "Mixed / neutral"
        )
        risk = (
            "High" if volatility is not None and volatility >= 35 else
            "Moderate" if volatility is None or volatility >= 18 else "Contained"
        )
        horizon = "short term" if momentum5 is not None and abs(momentum5) >= 2 else "medium term"
        direction = "upside" if score > 0 else "downside" if score < 0 else "neither direction"
        qualifier = "with conflicting signals" if contradictions else "with reasonable indicator agreement"
        summary = (
            f"{regime} setup: indicators currently lean toward {direction} {qualifier}. "
            f"Risk is {risk.lower()}; this is an interpretation of past prices, not a prediction."
        )
        vol_fraction = (volatility or 25.0) / 100.0 / math.sqrt(365.0)
        width = max(price * 0.005, price * vol_fraction)
        entry = (max(0.01, price - width), price + width)
        invalidation = max(0.01, support * 0.995 if score >= 0 else resistance * 1.005)
        suggested = max(1.0, min(10.0, 150.0 / max(volatility or 25.0, 10.0)))
        return TechnicalReport(
            symbol, price, len(values), regime, risk, score, confidence, horizon, summary,
            tuple(bullish), tuple(bearish), tuple(contradictions),
            {
                "MA 5": ma5, "MA 10": ma10, "MA 20": ma20, "MA 30": ma30,
                "RSI 14": rsi, "Momentum 5d (%)": momentum5,
                "Momentum 20d (%)": momentum20, "Annualized volatility (%)": volatility,
                "Bollinger lower": band_lower, "Bollinger middle": band_mid,
                "Bollinger upper": band_upper, "Support 20d": support,
                "Resistance 20d": resistance,
            },
            (round(entry[0], 2), round(entry[1], 2)), round(invalidation, 2), round(suggested, 1),
        )

    @classmethod
    def scan(cls, price_history: dict[str, list[tuple[int, float]]], limit: int = 5) -> list[TechnicalReport]:
        reports = [cls.analyze(symbol, history) for symbol, history in price_history.items()]
        reports.sort(key=lambda report: (abs(report.score), report.confidence), reverse=True)
        return reports[: max(1, int(limit))]


def format_indicator(name: str, value: float | None) -> str:
    suffix = "%" if "(%)" in name or "RSI" in name or "volatility" in name else ""
    return _fmt(value, suffix)
