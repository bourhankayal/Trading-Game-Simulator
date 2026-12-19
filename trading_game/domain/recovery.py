from __future__ import annotations

import random

from trading_game.domain.casino import Casino


class RecoveryArcade:
    """Small skill rewards with strict wealth-sensitive daily limits."""

    def __init__(self, seed: int | None = None):
        self.seed = seed
        self.rng = random.Random(seed)
        self.reward_day = 0
        self.rewarded_today = 0.0
        self.total_rewarded = 0.0
        self.history: list[dict] = []

    @staticmethod
    def capital_ratio(total_value: float, start_value: float) -> float:
        return float("inf") if start_value <= 0 else total_value / start_value

    @classmethod
    def reward_limits(cls, total_value: float) -> tuple[float, float]:
        """Arcade caps mirror casino wealth tiers at one quarter size."""
        single, daily = Casino.wager_limits(total_value)
        return round(single / 4.0, 2), round(daily / 4.0, 2)

    @classmethod
    def per_game_cap(cls, total_value: float, start_value: float = 0.0) -> float:
        return cls.reward_limits(total_value)[0]

    @classmethod
    def daily_cap(cls, total_value: float, start_value: float = 0.0) -> float:
        return cls.reward_limits(total_value)[1]

    @classmethod
    def reward_multiplier(cls, total_value: float, start_value: float) -> float:
        return 1.0

    def remaining(self, day: int, total_value: float, start_value: float) -> float:
        cap = self.daily_cap(total_value, start_value)
        used = self.rewarded_today if int(day) == self.reward_day else 0.0
        return max(0.0, round(cap - used, 2))

    def award(
        self, day: int, total_value: float, start_value: float,
        game: str, base_reward: float, detail: str,
    ) -> float:
        if int(day) != self.reward_day:
            self.reward_day = int(day)
            self.rewarded_today = 0.0
        reward = min(
            max(0.0, round(float(base_reward), 2)),
            self.per_game_cap(total_value, start_value),
            self.remaining(day, total_value, start_value),
        )
        self.rewarded_today = round(self.rewarded_today + reward, 2)
        self.total_rewarded = round(self.total_rewarded + reward, 2)
        self.history.append({
            "day": int(day), "game": str(game), "reward": reward, "detail": str(detail),
        })
        self.history = self.history[-30:]
        return reward

    def reaction_delay_ms(self) -> int:
        return self.rng.randint(1_400, 3_500)

    def memory_sequence(self, length: int = 9) -> str:
        return "".join(str(self.rng.randrange(1, 7)) for _ in range(length))
