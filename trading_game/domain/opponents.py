from __future__ import annotations

import random
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Callable

from trading_game.domain.portfolio import Portfolio
from trading_game.domain.brain_teasers import DIFFICULTY_LABELS, DIFFICULTY_REWARDS
from trading_game.domain.casino import Casino
from trading_game.domain.progression import (
    BRANCH_NODES,
    GENERAL,
    UPGRADE_BY_ID,
    ProgressionManager,
)
from trading_game.domain.supply import available_quantity
from trading_game.domain.recovery import RecoveryArcade


SupplyAvailability = Callable[[str, str], int | None]


@dataclass(slots=True)
class Opponent:
    """A computer-controlled trader with its own portfolio and public strategy."""

    id: str
    name: str
    strategy: str
    description: str
    color: str
    portfolio: Portfolio
    last_action: str = "Waiting for the first market day"
    action_log: list[str] = field(default_factory=list)
    action_day: int = -1
    actions_today: int = 0
    progression: ProgressionManager = field(default_factory=ProgressionManager)
    brain_teasers_completed: int = 0
    casino: Casino = field(default_factory=Casino)
    recovery: RecoveryArcade = field(default_factory=RecoveryArcade)
    private_intelligence: list[dict[str, Any]] = field(default_factory=list)

    def prepare_day(self, day: int) -> None:
        if self.action_day != day:
            self.action_day = day
            self.actions_today = 0

    def record(self, day: int, action: str, record_hold: bool = False) -> None:
        self.prepare_day(day)
        self.last_action = action
        is_trade = action.startswith(("BUY ", "SELL "))
        if is_trade:
            self.actions_today += 1
        if is_trade or record_hold:
            self.action_log.append(f"Day {day}: {action}")
            self.action_log = self.action_log[-30:]


OPPONENT_PROFILES = (
    (
        "prudent",
        "Ariane Moreau",
        "Prudent",
        "Builds a defensive portfolio with bonds and ETFs, trading patiently.",
        "#557a95",
    ),
    (
        "momentum",
        "Milo Chen",
        "Momentum",
        "Follows recent winners and cuts positions when their trend reverses.",
        "#d08b36",
    ),
    (
        "contrarian",
        "Sofia Alvarez",
        "Contrarian",
        "Buys measured dips and takes profit after strong short-term rebounds.",
        "#7b61a8",
    ),
)


class OpponentManager:
    """Coordinates rival observations and up to three trades per market day."""

    MAX_DAILY_TRADES = 3
    REACTION_CHANCES = {"Prudent": 0.35, "Momentum": 0.65, "Contrarian": 0.55}
    BRAIN_TEASER_INTERVAL = 40
    BRAIN_TEASER_SUCCESS_CHANCES = {
        "Prudent": {"easy": 0.95, "intermediate": 0.90, "difficult": 0.85},
        "Momentum": {"easy": 0.90, "intermediate": 0.85, "difficult": 0.75},
        "Contrarian": {"easy": 0.85, "intermediate": 0.75, "difficult": 0.65},
    }
    BRAIN_TEASER_DIFFICULTY_WEIGHTS = {
        "Prudent": {"easy": 0.25, "intermediate": 0.45, "difficult": 0.30},
        "Momentum": {"easy": 0.20, "intermediate": 0.40, "difficult": 0.40},
        "Contrarian": {"easy": 0.15, "intermediate": 0.35, "difficult": 0.50},
    }
    SPECIALIZATIONS = {
        "Prudent": "Market Maker",
        "Momentum": "Trader Pro",
        "Contrarian": "Business",
    }
    UPGRADE_CASH_RESERVE = {
        "Prudent": 0.05,
        "Momentum": 0.02,
        "Contrarian": 0.03,
    }
    TRADING_CASH_RESERVE = {
        "Prudent": 0.25,
        "Momentum": 0.10,
        "Contrarian": 0.18,
    }
    UTILITY_HORIZON_DAYS = {
        "Prudent": 240,
        "Momentum": 150,
        "Contrarian": 180,
    }
    DECISION_FREQUENCY = {
        "Prudent": 1 / 3,
        "Momentum": 0.75,
        "Contrarian": 0.60,
    }
    TYPICAL_TRADE_FRACTION = {
        "Prudent": 0.10,
        "Momentum": 0.15,
        "Contrarian": 0.12,
    }
    UPGRADE_VALUE_HURDLE = 1.25
    CASINO_PARTICIPATION = {
        "Prudent": .08,
        "Momentum": .35,
        "Contrarian": .18,
    }

    def __init__(self, start_cash: float, seed: int | None = None):
        self.seed = seed
        self.rng = random.Random(seed)
        self.opponents = []
        for index, (identifier, name, strategy, description, color) in enumerate(
            OPPONENT_PROFILES
        ):
            casino_seed = None if seed is None else int(seed) ^ (0xCA5100 + index * 97)
            recovery_seed = None if seed is None else int(seed) ^ (0xA8CADE + index * 131)
            self.opponents.append(Opponent(
                identifier, name, strategy, description, color,
                Portfolio(start_cash), casino=Casino(casino_seed),
                recovery=RecoveryArcade(recovery_seed),
            ))
        self.price_history: dict[str, list[tuple[int, float]]] = {}
        self.last_processed_day = -1
        self.last_brain_teaser_day = -1
        self.last_progression_day = -1
        self.last_side_activity_day = -1
        self.last_upgrade_evaluations: dict[str, dict[str, Any]] = {}

    def reset(self, start_cash: float, market: Any | None = None) -> None:
        self.__init__(start_cash, self.seed)
        if market is not None:
            self.observe(market)

    def reset_observations(self, market: Any) -> None:
        self.price_history = {}
        self.last_processed_day = market.day - 1
        self.observe(market)

    def observe(self, market: Any) -> None:
        for symbol, price in market.snapshot().items():
            history = self.price_history.setdefault(symbol, [])
            point = (int(market.day), float(price))
            if history and history[-1][0] == market.day:
                history[-1] = point
            else:
                history.append(point)
            self.price_history[symbol] = history[-20:]

    def take_turn(
        self, market: Any, supply_available: SupplyAvailability | None = None
    ) -> list[str]:
        """Give every rival a daily opportunity after observing the new prices."""
        if market.day <= self.last_processed_day:
            return []
        self.observe(market)
        actions = []
        supply_available = supply_available or self._available_units(market)
        for opponent in self.opponents:
            opponent.prepare_day(market.day)
            self._manage_financing(opponent, market)
            action = self._act_on_pending_intelligence(
                opponent, market, supply_available
            )
            if action is None:
                action = self._attempt_trade(
                    opponent, market, record_hold=True,
                    supply_available=supply_available,
                )
            if action is not None:
                actions.append(action)
        self.last_processed_day = market.day
        return actions

    def react_to_player_trade(
        self, market: Any, supply_available: SupplyAvailability | None = None
    ) -> list[str]:
        """Offer one optional reaction after a player order, within the daily cap."""
        self.observe(market)
        actions = []
        supply_available = supply_available or self._available_units(market)
        for opponent in self.opponents:
            opponent.prepare_day(market.day)
            if opponent.actions_today >= self.MAX_DAILY_TRADES:
                continue
            if self.rng.random() > self.REACTION_CHANCES[opponent.strategy]:
                continue
            action = self._attempt_trade(
                opponent, market, record_hold=False, supply_available=supply_available
            )
            if action is not None:
                actions.append(action)
        return actions

    def resolve_brain_teaser_milestone(self, market: Any) -> list[dict[str, Any]]:
        """Resolve one independent, transparent milestone challenge per rival."""
        day = int(market.day)
        if (
            day <= 0
            or day % self.BRAIN_TEASER_INTERVAL != 0
            or day == self.last_brain_teaser_day
        ):
            return []
        results = []
        for opponent in self.opponents:
            weights = self.BRAIN_TEASER_DIFFICULTY_WEIGHTS[opponent.strategy]
            roll = self.rng.random()
            cumulative = 0.0
            difficulty = "difficult"
            for candidate in ("easy", "intermediate", "difficult"):
                cumulative += weights[candidate]
                if roll < cumulative:
                    difficulty = candidate
                    break
            success_chance = self.BRAIN_TEASER_SUCCESS_CHANCES[
                opponent.strategy
            ][difficulty]
            success = self.rng.random() < success_chance
            capital = float(opponent.portfolio.value(market))
            reward_rate = (
                DIFFICULTY_REWARDS[difficulty]
                * opponent.progression.reward_multiplier()
            )
            reward = round(capital * reward_rate, 2) if success else 0.0
            if reward > 0:
                opponent.portfolio.cash = round(opponent.portfolio.cash + reward, 2)
            opponent.brain_teasers_completed += 1
            status = f"SUCCESS +${reward:,.2f}" if success else "FAILED +$0.00"
            action = (
                f"BRAIN TEASER — {DIFFICULTY_LABELS[difficulty]} — {status} "
                f"({success_chance:.0%} success chance)"
            )
            opponent.record(day, action, record_hold=True)
            results.append({
                "opponent_id": opponent.id,
                "name": opponent.name,
                "strategy": opponent.strategy,
                "difficulty": difficulty,
                "success_chance": success_chance,
                "success": success,
                "capital_snapshot": round(capital, 2),
                "reward": reward,
            })
        self.last_brain_teaser_day = day
        return results

    def resolve_side_activities(self, market: Any) -> list[dict[str, Any]]:
        """Resolve independent casino and recovery play once per market day."""
        day = int(market.day)
        if day <= self.last_side_activity_day:
            return []
        results = []
        for opponent in self.opponents:
            results.extend(self._resolve_recovery_activity(opponent, market))
            casino_result = self._resolve_casino_activity(opponent, market)
            if casino_result is not None:
                results.append(casino_result)
        self.last_side_activity_day = day
        return results

    def _resolve_recovery_activity(
        self, opponent: Opponent, market: Any
    ) -> list[dict[str, Any]]:
        value = float(opponent.portfolio.value(market))
        start = opponent.portfolio.start_value
        if value < 50_000.0:
            attempts = 3
        elif value <= 200_000.0:
            attempts = 1 + int(self.rng.random() < .45)
        else:
            attempts = int(self.rng.random() < .25)
        results = []
        profiles = {
            "Prudent": ((30, 48), (260, 620), .72),
            "Momentum": ((40, 64), (190, 520), .64),
            "Contrarian": ((34, 55), (230, 580), .78),
        }
        click_range, reaction_range, memory_accuracy = profiles[opponent.strategy]
        for _attempt in range(attempts):
            remaining = opponent.recovery.remaining(
                market.day, value, start
            )
            if remaining <= 0:
                break
            game = self.rng.choice(("Clicker", "Reaction", "Memory"))
            if game == "Clicker":
                clicks = opponent.recovery.rng.randint(*click_range)
                base, detail = min(12.5, clicks * .25), f"{clicks} clicks"
            elif game == "Reaction":
                milliseconds = opponent.recovery.rng.randint(*reaction_range)
                base = 25.0 if milliseconds <= 250 else 18.0 if milliseconds <= 400 else 10.0 if milliseconds <= 650 else 5.0
                detail = f"{milliseconds} ms"
            else:
                correct = sum(
                    opponent.recovery.rng.random() < memory_accuracy
                    for _ in range(9)
                )
                base, detail = correct * 5.0, f"{correct}/9 correct"
            reward = opponent.recovery.award(
                market.day, value, start, game, base, detail
            )
            opponent.portfolio.cash = round(opponent.portfolio.cash + reward, 2)
            value += reward
            action = f"ARCADE — {game} — {detail} — +${reward:,.2f}"
            opponent.record(market.day, action, record_hold=True)
            results.append({
                "type": "arcade", "opponent_id": opponent.id,
                "game": game, "reward": reward, "detail": detail,
            })
        return results

    def _resolve_casino_activity(
        self, opponent: Opponent, market: Any
    ) -> dict[str, Any] | None:
        value = max(0.0, float(opponent.portfolio.value(market)))
        ratio = value / opponent.portfolio.start_value if opponent.portfolio.start_value > 0 else 0
        chance = self.CASINO_PARTICIPATION[opponent.strategy]
        if opponent.strategy == "Contrarian" and ratio < .75:
            chance = .35
        if self.rng.random() >= chance:
            return None
        reserve = max(
            opponent.portfolio.start_value * .10,
            value * self.TRADING_CASH_RESERVE[opponent.strategy],
        )
        disposable = max(0.0, opponent.portfolio.cash - reserve)
        if disposable < 5.0:
            return None
        maximum = min(
            Casino.wager_limits(value)[0],
            opponent.casino.daily_wager_remaining(market.day, value),
            disposable * .10,
        )
        if maximum < 5.0:
            return None
        wager = round(min(maximum, self.rng.choice((10.0, 25.0, 50.0, 100.0))), 2)
        game = self.rng.choice(("roulette", "slots", "dice", "coin", "high_card", "blackjack"))
        if game == "blackjack":
            opponent.casino.validate_daily_wager(
                market.day, wager, total_value=value
            )
            opponent.portfolio.cash = round(opponent.portfolio.cash - wager, 2)
            state = opponent.casino.start_blackjack(wager)
            opponent.casino.reserve_daily_wager(
                market.day, wager, total_value=value
            )
            while state["active"] and state["player_value"] < 16:
                state = opponent.casino.blackjack_hit()
            if state["active"]:
                state = opponent.casino.blackjack_stand()
            payout = float(state["payout"])
            opponent.portfolio.cash = round(opponent.portfolio.cash + payout, 2)
            net = round(payout - wager, 2)
            label, detail = "Blackjack", state["message"]
        else:
            choice = {
                "roulette": self.rng.choice(("red", "black", "even", "odd")),
                "dice": self.rng.choice(("under 7", "over 7", "exactly 7")),
                "coin": self.rng.choice(("heads", "tails")),
                "slots": "", "high_card": "",
            }[game]
            opponent.casino.validate_daily_wager(
                market.day, wager, total_value=value
            )
            outcome = opponent.casino.play(game, wager, choice)
            opponent.casino.reserve_daily_wager(
                market.day, wager, total_value=value
            )
            opponent.portfolio.cash = round(
                opponent.portfolio.cash - wager + outcome.payout, 2
            )
            net, label, detail = outcome.net, outcome.game, outcome.result
        action = f"CASINO — {label} — ${wager:,.2f} — {net:+,.2f}"
        opponent.record(market.day, action, record_hold=True)
        return {
            "type": "casino", "opponent_id": opponent.id,
            "game": label, "wager": wager, "net": net, "detail": detail,
        }

    def manage_progression(self, market: Any, player: Portfolio) -> list[dict[str, Any]]:
        """Let each rival consider at most one fairly funded upgrade per day."""
        day = int(market.day)
        if day <= self.last_progression_day:
            return []
        self.observe_progression_ranks(market, player)
        purchases = []
        for opponent in self.opponents:
            preferred = self.SPECIALIZATIONS[opponent.strategy]
            if "C0" in opponent.progression.purchased_days and not opponent.progression.specialization:
                opponent.progression.choose_specialization(
                    self._progression_context(opponent, market), preferred
                )
                opponent.record(
                    day, f"SPECIALIZATION — {preferred}", record_hold=True
                )
            context = self._progression_context(opponent, market)
            reserve_ratio = self.UPGRADE_CASH_RESERVE[opponent.strategy]
            value = max(0.0, float(opponent.portfolio.value(market)))
            reserve = max(opponent.portfolio.start_value * 0.10, value * reserve_ratio)
            choices = []
            for target in self.progression_candidates(opponent):
                status = opponent.progression.status(context, target.id)
                if status["state"] != "available":
                    continue
                evaluation = self.evaluate_upgrade(opponent, market, target)
                if not evaluation["worth_buying"]:
                    continue
                if target.price > 0 and opponent.portfolio.cash - target.price < reserve:
                    continue
                score = evaluation["estimated_value"] / max(1.0, evaluation["required_value"])
                choices.append((score, -target.price, target, evaluation))
            if not choices:
                target = self.progression_target(opponent)
                if target is not None:
                    self.last_upgrade_evaluations[opponent.id] = self.evaluate_upgrade(
                        opponent, market, target
                    )
                continue
            _score, _price_order, target, evaluation = max(choices, key=lambda item: item[:2])
            self.last_upgrade_evaluations[opponent.id] = evaluation
            bought = opponent.progression.purchase(context, target.id)
            if bought.id == "C0":
                opponent.progression.choose_specialization(context, preferred)
            action = (
                f"UPGRADE — {bought.title} — ${bought.price:,.0f}"
                + (f" — {preferred} selected" if bought.id == "C0" else "")
            )
            opponent.record(day, action, record_hold=True)
            purchases.append({
                "opponent_id": opponent.id,
                "upgrade_id": bought.id,
                "title": bought.title,
                "price": bought.price,
                "specialization": opponent.progression.specialization,
                "estimated_value": evaluation["estimated_value"],
            })
        self.last_progression_day = day
        return purchases

    def evaluate_upgrade(self, opponent: Opponent, market: Any, node: Any) -> dict[str, Any]:
        """Estimate an upgrade using visible data and the rival's actual behaviour."""
        if node.price <= 0:
            return {
                "upgrade_id": node.id,
                "estimated_value": 0.0,
                "required_value": 0.0,
                "worth_buying": True,
                "components": {"free_unlock": 0.0},
            }

        horizon = self.UTILITY_HORIZON_DAYS[opponent.strategy]
        projected_notional = self._projected_trade_notional(opponent, market, horizon)
        before = opponent.progression.effect_values()
        after = opponent.progression.effect_values(additional_node_id=node.id)
        components: dict[str, float] = {}

        fee_saving = projected_notional * max(0.0, before["fee_rate"] - after["fee_rate"])
        if fee_saving:
            components["fees"] = fee_saving
        slippage_saving = projected_notional * max(
            0.0, before["slippage_bps"] - after["slippage_bps"]
        ) / 10_000.0
        if slippage_saving:
            components["slippage"] = slippage_saving

        extra_credit = max(0.0, after["loan_limit"] - before["loan_limit"])
        if extra_credit:
            utilization = {"Prudent": .08, "Momentum": .35, "Contrarian": .25}[
                opponent.strategy
            ]
            # Reusable liquidity is valued only at the strategy's observed need,
            # never at its full nominal amount.
            components["credit"] = extra_credit * utilization * horizon / 365.0

        extra_savings_rate = max(0.0, after["savings_rate"] - before["savings_rate"])
        if extra_savings_rate:
            savings_base = max(
                opponent.portfolio.livret_a,
                opponent.portfolio.value(market) * (
                    .12 if opponent.strategy == "Contrarian" else .03
                ),
            )
            components["savings"] = savings_base * extra_savings_rate * horizon / 365.0

        extra_reward = max(
            0.0, after["reward_multiplier"] - before["reward_multiplier"]
        )
        if extra_reward:
            milestones = horizon / self.BRAIN_TEASER_INTERVAL
            components["challenges"] = (
                opponent.portfolio.value(market) * .05 * milestones * extra_reward
            )

        if any(modifier == "unlock_planning" for modifier, _ in node.modifiers):
            components["decision_quality"] = self._information_tool_value(
                opponent, market, projected_notional
            )
        if any(modifier == "technical_analysis" for modifier, _ in node.modifiers):
            components["technical_reading"] = self._information_tool_value(
                opponent, market, projected_notional
            ) * 1.35
        if any(modifier == "unlock_tree" for modifier, _ in node.modifiers):
            branch = self.SPECIALIZATIONS[opponent.strategy]
            branch_value = sum(
                self._direct_node_value(
                    opponent, market, branch_node, projected_notional, horizon
                ) * (.75 ** (branch_node.tier - 1))
                for branch_node in BRANCH_NODES[branch]
            )
            general_value = sum(
                self._direct_node_value(
                    opponent, market, general_node, projected_notional, horizon
                ) * (.80 ** (general_node.tier - 1))
                for general_node in GENERAL
            )
            components["organizational_access"] = (branch_value + general_value) * .60

        estimated = round(sum(components.values()), 2)
        required = round(node.price * self.UPGRADE_VALUE_HURDLE, 2)
        return {
            "upgrade_id": node.id,
            "estimated_value": estimated,
            "required_value": required,
            "worth_buying": estimated + 1e-9 >= required,
            "horizon_days": horizon,
            "projected_notional": round(projected_notional, 2),
            "components": {name: round(value, 2) for name, value in components.items()},
        }

    def _direct_node_value(
        self, opponent: Opponent, market: Any, node: Any,
        projected_notional: float, horizon: int,
    ) -> float:
        before = opponent.progression.effect_values()
        after = opponent.progression.effect_values(additional_node_id=node.id)
        value = projected_notional * max(0.0, before["fee_rate"] - after["fee_rate"])
        value += projected_notional * max(
            0.0, before["slippage_bps"] - after["slippage_bps"]
        ) / 10_000.0
        value += max(0.0, after["loan_limit"] - before["loan_limit"]) * {
            "Prudent": .08, "Momentum": .35, "Contrarian": .25,
        }[opponent.strategy] * horizon / 365.0
        value += max(0.0, after["savings_rate"] - before["savings_rate"]) * max(
            opponent.portfolio.livret_a,
            opponent.portfolio.value(market) * .10,
        ) * horizon / 365.0
        if any(modifier == "unlock_planning" for modifier, _ in node.modifiers):
            value += self._information_tool_value(
                opponent, market, projected_notional
            )
        if any(modifier == "technical_analysis" for modifier, _ in node.modifiers):
            value += self._information_tool_value(
                opponent, market, projected_notional
            ) * 1.35
        return value

    def _projected_trade_notional(
        self, opponent: Opponent, market: Any, horizon: int,
    ) -> float:
        value = max(0.0, float(opponent.portfolio.value(market)))
        capacity_projection = (
            value
            * self.TYPICAL_TRADE_FRACTION[opponent.strategy]
            * self.DECISION_FREQUENCY[opponent.strategy]
            * horizon
        )
        trades = opponent.portfolio.trades[-30:]
        if not trades:
            return capacity_projection
        day_span = max(10, max(trade.day for trade in trades) - min(trade.day for trade in trades) + 1)
        observed_daily = sum(abs(trade.qty * trade.price) for trade in trades) / day_span
        return max(capacity_projection, observed_daily * horizon)

    def _information_tool_value(
        self, opponent: Opponent, market: Any, projected_notional: float,
    ) -> float:
        preferred_types = {
            "Prudent": ("Bond", "ETF", "Real_Estate"),
            "Momentum": ("Stock", "ETF", "Commodities"),
            "Contrarian": ("Stock", "ETF", "Real_Estate"),
        }[opponent.strategy]
        volatilities = [
            float(asset.vol)
            for kind in preferred_types
            for asset in market.assets.get(kind, {}).values()
        ]
        average_volatility = (
            sum(volatilities) / len(volatilities) if volatilities else .005
        )
        # The office removes part of selection error. The estimate scales with
        # observable market noise and future capital actually expected to trade.
        avoided_error_rate = min(.006, max(.001, average_volatility * .80))
        return projected_notional * avoided_error_rate

    def observe_progression_ranks(self, market: Any, player: Portfolio) -> None:
        participants = [("player", player)] + [
            (opponent.id, opponent.portfolio) for opponent in self.opponents
        ]
        values = {
            identifier: float(portfolio.value(market))
            for identifier, portfolio in participants
        }
        for opponent in self.opponents:
            if any(
                values[opponent.id] > value + .01
                for identifier, value in values.items()
                if identifier != opponent.id
            ):
                opponent.progression.ever_outranked_rival = True

    def progression_candidates(self, opponent: Opponent) -> list[Any]:
        if "C0" not in opponent.progression.purchased_days:
            return [UPGRADE_BY_ID["C0"]]
        candidates = []
        for node in GENERAL:
            if node.id not in opponent.progression.purchased_days:
                candidates.append(node)
                break
        branch = opponent.progression.specialization or self.SPECIALIZATIONS[opponent.strategy]
        for node in BRANCH_NODES[branch]:
            if node.id not in opponent.progression.purchased_days:
                candidates.append(node)
                break
        return candidates

    def progression_target(self, opponent: Opponent):
        candidates = self.progression_candidates(opponent)
        return min(candidates, key=lambda node: (node.day, node.tier)) if candidates else None

    def progression_status(self, opponent: Opponent, market: Any) -> dict[str, Any] | None:
        target = self.progression_target(opponent)
        if target is None:
            return None
        return opponent.progression.status(
            self._progression_context(opponent, market), target.id
        )

    def progression_node_status(
        self, opponent: Opponent, market: Any, node_id: str
    ) -> dict[str, Any]:
        return opponent.progression.status(
            self._progression_context(opponent, market), node_id
        )

    def _progression_context(self, opponent: Opponent, market: Any) -> Any:
        milestones = self._equivalent_milestones(opponent, market)
        return SimpleNamespace(
            market=market,
            portfolio=opponent.portfolio,
            achievements=SimpleNamespace(
                unlocked_days={name: market.day for name in milestones}
            ),
            brain_teasers=SimpleNamespace(
                used_ids=list(range(opponent.brain_teasers_completed))
            ),
        )

    @staticmethod
    def _equivalent_milestones(opponent: Opponent, market: Any) -> set[str]:
        trades = opponent.portfolio.trades
        traded_types = {
            trade.ticker.split(":", 1)[0]
            for trade in trades if ":" in trade.ticker
        }
        stats = opponent.portfolio.stats(market)
        notional = sum(abs(trade.qty * trade.price) for trade in trades)
        checks = {
            "first_trade": len(trades) >= 1,
            "ten_trades": len(trades) >= 10,
            "twenty_five_trades": len(trades) >= 25,
            "two_asset_types": len(traded_types) >= 2,
            "three_asset_types": len(traded_types) >= 3,
            "three_positions": len(opponent.portfolio.positions) >= 3,
            "positive_return": float(stats["return_pct"]) > 0,
            "ten_thousand_notional": notional >= 10_000,
            "first_brain_teaser": opponent.brain_teasers_completed >= 1,
            "beat_competitor": opponent.progression.ever_outranked_rival,
        }
        return {name for name, achieved in checks.items() if achieved}

    def leaderboard(
        self, market: Any, player: Portfolio, player_name: str = "You"
    ) -> list[dict[str, Any]]:
        rows = [self._ranking_row(
            "player", player_name, "Player", "#2f8f4e", player,
            "Your decisions", market,
        )]
        rows.extend(
            self._ranking_row(
                opponent.id,
                opponent.name,
                opponent.strategy,
                opponent.color,
                opponent.portfolio,
                opponent.last_action,
                market,
                opponent.actions_today,
                opponent.progression.specialization,
                len(opponent.progression.purchased_days),
            )
            for opponent in self.opponents
        )
        rows.sort(
            key=lambda row: (-row["value"], row["id"] != "player", row["name"])
        )
        previous_value = None
        current_rank = 0
        for index, row in enumerate(rows, start=1):
            if previous_value is None or abs(row["value"] - previous_value) >= 0.01:
                current_rank = index
                previous_value = row["value"]
            row["rank"] = current_rank
        return rows

    @staticmethod
    def _ranking_row(
        identifier, name, strategy, color, portfolio, last_action, market,
        actions_today=0, specialization=None, upgrades=0,
    ):
        stats = portfolio.stats(market)
        return {
            "id": identifier,
            "name": name,
            "strategy": strategy,
            "color": color,
            "value": float(stats["total_value"]),
            "return_pct": float(stats["return_pct"]),
            "cash": float(stats["cash"]),
            "positions": len(portfolio.positions),
            "last_action": last_action,
            "actions_today": actions_today,
            "specialization": specialization,
            "upgrades": upgrades,
        }

    def _attempt_trade(
        self, opponent: Opponent, market: Any, record_hold: bool,
        supply_available: SupplyAvailability,
    ) -> str | None:
        if opponent.actions_today >= self.MAX_DAILY_TRADES:
            return None
        try:
            action = self._decide(opponent, market, supply_available)
        except (KeyError, ValueError):
            action = "HOLD — no executable opportunity"
        opponent.record(market.day, action, record_hold=record_hold)
        return action

    def queue_private_intelligence(
        self, opponent_id: str, day: int, symbol: str, direction: str,
        quality: float, event_day: int,
    ) -> str:
        """Store purchased information for a later, constrained rival decision."""
        opponent = next(item for item in self.opponents if item.id == opponent_id)
        action_day = min(int(event_day) - 1, int(day) + self.rng.choice((1, 2)))
        opponent.private_intelligence.append({
            "received_day": int(day),
            "action_day": action_day,
            "event_day": int(event_day),
            "symbol": str(symbol),
            "direction": str(direction),
            "quality": min(100.0, max(0.0, float(quality))),
            "status": "pending",
        })
        opponent.private_intelligence = opponent.private_intelligence[-12:]
        return f"Information queued for analysis by day {action_day}"

    def _act_on_pending_intelligence(
        self, opponent: Opponent, market: Any,
        supply_available: SupplyAvailability,
    ) -> str | None:
        pending = next((
            item for item in opponent.private_intelligence
            if item.get("status") == "pending"
            and int(item.get("action_day", market.day)) <= market.day
        ), None)
        if pending is None:
            return None
        if opponent.actions_today >= self.MAX_DAILY_TRADES:
            return None
        symbol = str(pending["symbol"])
        direction = str(pending["direction"])
        kind, ticker = symbol.split(":", 1)
        if market.day > int(pending.get("event_day", market.day)):
            action = "HOLD — purchased intelligence expired before execution"
        elif ticker not in market.assets.get(kind, {}):
            action = "HOLD — private intelligence target unavailable"
        elif direction == "positive":
            budget_fraction = min(.08, .02 + float(pending.get("quality", 50)) / 2000.0)
            action = self._buy_with_budget(
                opponent, market, kind, ticker, budget_fraction,
                "acting on purchased private intelligence", supply_available,
            )
        else:
            held_long = opponent.portfolio.positions.get(ticker, (kind, 0))[1]
            held_short = opponent.portfolio.short_positions.get(ticker, (kind, 0))[1]
            if held_long > 0:
                action = self._sell_fraction(
                    opponent, market, symbol, .25,
                    "reducing exposure after private intelligence",
                )
            elif held_short > 0:
                action = "HOLD — maintains short exposure after private intelligence"
            else:
                action = "HOLD — no exposure to protect after private intelligence"
        pending["status"] = "used"
        pending["result"] = action
        opponent.record(market.day, action, record_hold=True)
        return action

    def _decide(
        self, opponent: Opponent, market: Any,
        supply_available: SupplyAvailability,
    ) -> str:
        diversification = self._progression_diversification(
            opponent, market, supply_available
        )
        if diversification is not None:
            return diversification
        if opponent.strategy == "Prudent":
            return self._prudent_decision(opponent, market, supply_available)
        if opponent.strategy == "Momentum":
            return self._momentum_decision(opponent, market, supply_available)
        return self._contrarian_decision(opponent, market, supply_available)

    def _progression_diversification(
        self, opponent: Opponent, market: Any,
        supply_available: SupplyAvailability,
    ) -> str | None:
        if market.day < ProgressionManager.DISCOVERY_DAY or market.day % 10 != 0:
            return None
        traded_types = {
            trade.ticker.split(":", 1)[0]
            for trade in opponent.portfolio.trades if ":" in trade.ticker
        }
        target_count = 2 if "C0" not in opponent.progression.purchased_days else 3
        if len(traded_types) >= target_count:
            return None
        preferred_types = {
            "Prudent": ("Bond", "ETF", "Real_Estate"),
            "Momentum": ("Stock", "ETF", "Commodities"),
            "Contrarian": ("Stock", "ETF", "Real_Estate"),
        }[opponent.strategy]
        unexplored = tuple(kind for kind in preferred_types if kind not in traded_types)
        candidates = self._initial_candidates(market, unexplored, "volume")
        if not candidates:
            return None
        return self._buy_from_shortlist(
            opponent, market, candidates, 0.08,
            "strategic diversification for organizational progression",
            supply_available,
        )

    def _prudent_decision(
        self, opponent: Opponent, market: Any,
        supply_available: SupplyAvailability,
    ) -> str:
        if market.day > 1 and market.day % 3 != 1:
            return "HOLD — waiting for the next allocation window"
        candidates = [
            (
                opponent.portfolio.positions.get(ticker, (kind, 0))[1] * asset.price,
                asset.vol,
                asset.price,
                kind,
                ticker,
            )
            for kind in ("Bond", "ETF", "Real_Estate")
            for ticker, asset in market.assets.get(kind, {}).items()
        ]
        if not candidates:
            return "HOLD — no defensive asset available"
        return self._buy_from_shortlist(
            opponent, market, sorted(candidates)[:5], 0.10, "defensive allocation",
            supply_available,
        )

    def _momentum_decision(
        self, opponent: Opponent, market: Any,
        supply_available: SupplyAvailability,
    ) -> str:
        changes = self._recent_changes()
        held = self._held_changes(opponent, changes)
        if held:
            symbol, change = min(held.items(), key=lambda item: item[1])
            if change <= -0.004:
                return self._sell_fraction(opponent, market, symbol, 0.25, "trend reversal")
        if changes:
            candidates = self._trend_candidates(
                opponent, market, changes, strongest_first=True, threshold=0.005
            )
            if candidates:
                return self._buy_from_shortlist(
                    opponent, market, candidates, 0.15, "positive momentum",
                    supply_available,
                )
        elif market.day <= 1:
            candidates = self._initial_candidates(market, ("Stock", "ETF", "Commodities"), "volume")
            return self._buy_from_shortlist(
                opponent, market, candidates, 0.12, "initial liquid allocation",
                supply_available,
            )
        return "HOLD — no strong momentum signal"

    def _contrarian_decision(
        self, opponent: Opponent, market: Any,
        supply_available: SupplyAvailability,
    ) -> str:
        changes = self._recent_changes()
        held = self._held_changes(opponent, changes)
        if held:
            symbol, change = max(held.items(), key=lambda item: item[1])
            if change >= 0.008:
                return self._sell_fraction(opponent, market, symbol, 0.20, "profit taking")
        if changes:
            candidates = self._trend_candidates(
                opponent, market, changes, strongest_first=False, threshold=-0.006
            )
            if candidates:
                return self._buy_from_shortlist(
                    opponent, market, candidates, 0.12, "buying the dip",
                    supply_available,
                )
        elif market.day <= 1:
            candidates = self._initial_candidates(market, ("Stock", "ETF", "Real_Estate"), "price")
            return self._buy_from_shortlist(
                opponent, market, candidates, 0.10, "initial value allocation",
                supply_available,
            )
        return "HOLD — no attractive price dislocation"

    @staticmethod
    def _initial_candidates(market: Any, asset_types: tuple[str, ...], order_by: str):
        candidates = []
        for kind in asset_types:
            for ticker, asset in market.assets.get(kind, {}).items():
                score = -float(asset.volume) if order_by == "volume" else float(asset.price)
                candidates.append((score, float(asset.price), kind, ticker))
        return sorted(candidates)[:5]

    def _trend_candidates(
        self, opponent: Opponent, market: Any,
        changes: dict[str, float],
        strongest_first: bool,
        threshold: float,
    ) -> list[tuple[float, float, str, str]]:
        ranked = sorted(
            changes.items(), key=lambda item: item[1], reverse=strongest_first
        )
        candidates = []
        for symbol, change in ranked[:5]:
            effective_threshold = threshold
            if "C1" in opponent.progression.purchased_days:
                asset = market.assets[symbol.split(":", 1)[0]][symbol.split(":", 1)[1]]
                round_trip_cost = (
                    2 * opponent.portfolio.fee_rate
                    + 2 * opponent.portfolio.slippage_base_bps / 10_000.0
                    + min(.002, float(asset.vol) * .05)
                )
                effective_threshold = (
                    threshold + round_trip_cost
                    if strongest_first else threshold - round_trip_cost
                )
            qualifies = (
                change >= effective_threshold if strongest_first
                else change <= effective_threshold
            )
            if not qualifies:
                continue
            if opponent.progression.has_capability("technical_analysis"):
                history = self.price_history.get(symbol, [])
                if len(history) >= 15:
                    prices = [float(price) for _day, price in history]
                    fast_average = sum(prices[-5:]) / 5.0
                    slow_average = sum(prices[-15:]) / 15.0
                    aligned = (
                        fast_average > slow_average if strongest_first
                        else fast_average < slow_average
                    )
                    if not aligned:
                        continue
            kind, ticker = symbol.split(":", 1)
            score = -change if strongest_first else change
            candidates.append((score, market.quote(kind, ticker), kind, ticker))
        return candidates

    def _recent_changes(self) -> dict[str, float]:
        changes = {}
        for symbol, history in self.price_history.items():
            if len(history) >= 3 and history[-3][1] > 0:
                changes[symbol] = history[-1][1] / history[-3][1] - 1.0
        return changes

    @staticmethod
    def _held_changes(opponent: Opponent, changes: dict[str, float]) -> dict[str, float]:
        return {
            f"{kind}:{ticker}": changes[f"{kind}:{ticker}"]
            for ticker, (kind, _qty) in opponent.portfolio.positions.items()
            if f"{kind}:{ticker}" in changes
        }

    def _buy_from_shortlist(
        self, opponent: Opponent, market: Any, candidates: list[tuple],
        cash_fraction: float, reason: str,
        supply_available: SupplyAvailability,
    ) -> str:
        candidate_limit = 5 if (
            "C1" in opponent.progression.purchased_days
            or opponent.progression.has_capability("technical_analysis")
        ) else 3
        for candidate in candidates[:candidate_limit]:
            kind, ticker = candidate[-2], candidate[-1]
            available = supply_available(kind, ticker)
            if opponent.portfolio.max_buy_quantity(
                market, ticker, kind, available_units=available
            ) > 0:
                return self._buy_with_budget(
                    opponent, market, kind, ticker, cash_fraction, reason,
                    supply_available,
                )
        return "HOLD — no affordable opportunity in the shortlist"

    def _buy_with_budget(
        self, opponent: Opponent, market: Any, kind: str, ticker: str,
        cash_fraction: float, reason: str,
        supply_available: SupplyAvailability,
    ) -> str:
        price = market.quote(kind, ticker)
        minimum_order = price * (1.0 + opponent.portfolio.fee_rate)
        protected_cash = max(
            opponent.portfolio.start_value * 0.05,
            opponent.portfolio.value(market)
            * self.TRADING_CASH_RESERVE[opponent.strategy],
        )
        spendable_cash = max(0.0, opponent.portfolio.cash - protected_cash)
        used_credit = False
        signal = abs(self._recent_changes().get(f"{kind}:{ticker}", 0.0))
        owns_credit_tool = any(
            modifier == "loan_bonus"
            for node_id in opponent.progression.purchased_days
            for modifier, _amount in UPGRADE_BY_ID[node_id].modifiers
        )
        monthly_loan_cost = opponent.portfolio.get_loan_rate() * 30.0 / 365.0
        if (
            owns_credit_tool
            and signal > monthly_loan_cost * 1.5
            and spendable_cash + 1e-9 < minimum_order
        ):
            loan_room = max(
                0.0,
                opponent.portfolio.loan_limit - opponent.portfolio.loan_balance,
            )
            required = (
                protected_cash + minimum_order * 1.10 - opponent.portfolio.cash
            )
            tactical_limit = max(0.0, opponent.portfolio.value(market) * .15)
            borrowing = min(loan_room, tactical_limit, max(0.0, required))
            if borrowing >= 1.0:
                opponent.portfolio.take_loan(borrowing)
                spendable_cash = max(0.0, opponent.portfolio.cash - protected_cash)
                used_credit = True
        if spendable_cash + 1e-9 < minimum_order:
            return f"HOLD — preserving cash for progression and risk"
        budget = min(
            spendable_cash,
            max(opponent.portfolio.cash * cash_fraction, minimum_order),
        )
        quantity = min(
            int(budget / max(price * (1.0 + opponent.portfolio.fee_rate), 0.01)),
            opponent.portfolio.max_buy_quantity(
                market, ticker, kind, available_units=supply_available(kind, ticker)
            ),
        )
        if quantity <= 0:
            return f"HOLD — insufficient cash for {ticker}"
        opponent.portfolio.buy(
            market,
            ticker,
            kind,
            quantity,
            available_units=supply_available(kind, ticker),
        )
        credit_note = " with tactical credit" if used_credit else ""
        return f"BUY {quantity:,} {ticker} — {reason}{credit_note}"

    def _manage_financing(self, opponent: Opponent, market: Any) -> None:
        """Use unlocked banking tools without turning them into free capital."""
        portfolio = opponent.portfolio
        value = max(0.0, portfolio.value(market))
        reserve = max(
            portfolio.start_value * .10,
            value * self.TRADING_CASH_RESERVE[opponent.strategy],
        )

        if portfolio.cash < reserve and portfolio.livret_a > 0:
            portfolio.withdraw_livret(min(portfolio.livret_a, reserve - portfolio.cash))

        if portfolio.loan_balance > 0 and portfolio.cash > reserve:
            repayment = min(
                portfolio.loan_balance,
                portfolio.cash - reserve,
                max(1.0, portfolio.loan_balance * .10),
            )
            if repayment > 0:
                portfolio.repay_loan(repayment)

        owns_savings_tool = any(
            modifier == "savings_rate_bonus"
            for node_id in opponent.progression.purchased_days
            for modifier, _amount in UPGRADE_BY_ID[node_id].modifiers
        )
        if opponent.strategy != "Contrarian" or not owns_savings_tool:
            return
        target_savings = value * .10
        excess_cash = max(0.0, portfolio.cash - reserve)
        deposit = min(excess_cash, max(0.0, target_savings - portfolio.livret_a))
        if deposit >= 1.0:
            portfolio.deposit_livret(deposit)

    def _available_units(self, market: Any) -> SupplyAvailability:
        def lookup(asset_type: str, ticker: str) -> int | None:
            return available_quantity(
                market,
                (opponent.portfolio for opponent in self.opponents),
                asset_type,
                ticker,
            )

        return lookup

    @staticmethod
    def _sell_fraction(
        opponent: Opponent, market: Any, symbol: str, fraction: float, reason: str,
    ) -> str:
        kind, ticker = symbol.split(":", 1)
        held = opponent.portfolio.max_sell_quantity(ticker, kind)
        quantity = min(held, max(1, int(held * fraction)))
        if quantity <= 0:
            return f"HOLD — no {ticker} available to sell"
        opponent.portfolio.sell(market, ticker, kind, quantity)
        return f"SELL {quantity:,} {ticker} — {reason}"
