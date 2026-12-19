from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
import re
from typing import TYPE_CHECKING, Any

from trading_game.domain.technical_analysis import TechnicalAnalysisService

if TYPE_CHECKING:
    from trading_game.application.game import Game


ORDER_KINDS = {
    "LIMIT_BUY", "LIMIT_SELL", "STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP",
    "STOP_COVER", "TAKE_COVER",
}
ALGORITHM_RE = re.compile(
    r"^\s*IF\s+(MA(?:5|10|20|30)|RSI14|MOM(?:5|20))\s*"
    r"(>=|<=|>|<)\s*(MA(?:5|10|20|30)|RSI14|MOM(?:5|20)|-?\d+(?:\.\d+)?)\s+THEN\s+"
    r"(BUY|SELL|SHORT|COVER)\s+(\d+(?:\.\d+)?)%"
    r"(?:\s+STOP\s+(\d+(?:\.\d+)?)%)?"
    r"(?:\s+TAKE\s+(\d+(?:\.\d+)?)%)?\s*$",
    re.IGNORECASE,
)
CONDITION_RE = re.compile(
    r"^\s*(MA(?:5|10|20|30)|RSI14|MOM(?:5|20))\s*"
    r"(>=|<=|>|<)\s*(MA(?:5|10|20|30)|RSI14|MOM(?:5|20)|-?\d+(?:\.\d+)?)\s*$",
    re.IGNORECASE,
)
ACTION_RE = re.compile(
    r"^\s*(BUY|SELL|SHORT|COVER)\s+(\d+(?:\.\d+)?)%"
    r"(?:\s+STOP\s+(\d+(?:\.\d+)?)%)?"
    r"(?:\s+TAKE\s+(\d+(?:\.\d+)?)%)?\s*$",
    re.IGNORECASE,
)
SECTION_NAMES = {
    "entry long when:": "entry_long",
    "exit long when:": "exit_long",
    "entry short when:": "entry_short",
    "exit short when:": "exit_short",
    "position:": "position",
}


@dataclass(slots=True)
class ManagedOrder:
    id: int
    kind: str
    asset_type: str
    ticker: str
    qty: int
    trigger_price: float
    created_day: int
    expires_day: int | None = None
    oco_group: str | None = None
    trailing_pct: float | None = None
    peak_price: float | None = None
    status: str = "OPEN"
    message: str = ""
    activate_day: int | None = None

    @property
    def symbol(self) -> str:
        return f"{self.asset_type}:{self.ticker}"


@dataclass(slots=True)
class AlgorithmStrategy:
    id: int
    name: str
    asset_type: str
    ticker: str
    code: str
    budget_pct: float
    max_orders_per_day: int
    max_loss_pct: float
    paper: bool = False
    active: bool = True
    paused_reason: str = ""
    orders_today: int = 0
    last_day: int = -1
    reference_value: float = 0.0
    paper_cash: float = 100_000.0
    paper_qty: int = 0
    log: list[str] = field(default_factory=list)
    managed_side: str = ""
    managed_qty: int = 0
    entry_price: float = 0.0
    entry_day: int = -1
    trailing_peak: float = 0.0
    legacy: bool = False
    backtest_history: list[dict[str, Any]] = field(default_factory=list)
    archived: bool = False
    revision: int = 1

    @property
    def symbol(self) -> str:
        return f"{self.asset_type}:{self.ticker}"


class TraderManager:
    """Stateful advanced orders and a deliberately small, safe trading DSL."""

    def __init__(self):
        self.orders: list[ManagedOrder] = []
        self.algorithms: list[AlgorithmStrategy] = []
        self.activity: list[str] = []
        self.next_order_id = 1
        self.next_algorithm_id = 1
        self.max_daily_loss_pct = 5.0
        self.max_gross_exposure_pct = 150.0
        self.day_reference = -1
        self.day_start_value = 0.0

    def place_order(
        self, game: Game, kind: str, asset_type: str, ticker: str, qty: int,
        trigger_price: float, expires_day: int | None = None,
        oco_group: str | None = None, trailing_pct: float | None = None,
        activate_day: int | None = None,
    ) -> ManagedOrder:
        kind = str(kind).upper()
        if kind not in ORDER_KINDS:
            raise ValueError("Unknown advanced order type")
        capability = "protective_orders" if kind in {
            "STOP_LOSS", "TAKE_PROFIT", "STOP_COVER", "TAKE_COVER"
        } else "advanced_orders"
        if not game.progression.has_capability(capability):
            raise ValueError(f"Purchase the upgrade that unlocks {capability.replace('_', ' ')}")
        qty = int(qty)
        trigger_price = float(trigger_price)
        if qty <= 0 or trigger_price <= 0 or not math.isfinite(trigger_price):
            raise ValueError("Quantity and trigger price must be positive")
        current = game.market.quote(asset_type, ticker)
        held = game.portfolio.positions.get(ticker, (asset_type, 0))[1]
        if kind in {"STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP", "LIMIT_SELL"}:
            reserved = self._reserved_exit_quantity(ticker, excluding_group=oco_group)
            if qty > max(0, held - reserved):
                raise ValueError(
                    f"Only {max(0, held - reserved):,} unreserved units are available for this exit order"
                )
        if kind == "STOP_LOSS" and trigger_price >= current:
            raise ValueError("A long stop-loss must be below the current price")
        if kind == "TAKE_PROFIT" and trigger_price <= current:
            raise ValueError("A long take-profit must be above the current price")
        short_qty = game.portfolio.short_positions.get(ticker, (asset_type, 0))[1]
        if kind in {"STOP_COVER", "TAKE_COVER"}:
            reserved_short = self._reserved_short_cover_quantity(
                ticker, excluding_group=oco_group
            )
            if qty > max(0, short_qty - reserved_short):
                raise ValueError(
                    f"Only {max(0, short_qty - reserved_short):,} unreserved borrowed units can be protected"
                )
        if kind == "STOP_COVER" and trigger_price <= current:
            raise ValueError("A short stop must be above the current price")
        if kind == "TAKE_COVER" and trigger_price >= current:
            raise ValueError("A short take-profit must be below the current price")
        if kind == "TRAILING_STOP":
            trailing_pct = float(trailing_pct or 0.0)
            if not 0 < trailing_pct < 50:
                raise ValueError("Trailing distance must be between 0% and 50%")
            trigger_price = current * (1.0 - trailing_pct / 100.0)
        order = ManagedOrder(
            id=self.next_order_id, kind=kind, asset_type=asset_type,
            ticker=ticker, qty=qty, trigger_price=trigger_price,
            created_day=int(game.market.day),
            expires_day=None if expires_day is None else int(expires_day),
            oco_group=oco_group, trailing_pct=trailing_pct,
            peak_price=current if kind == "TRAILING_STOP" else None,
            activate_day=None if activate_day is None else int(activate_day),
        )
        self.next_order_id += 1
        self.orders.append(order)
        self._record(game.market.day, f"ORDER #{order.id} OPEN — {kind} {qty:,} {order.symbol}")
        return order

    def place_split_orders(
        self, game: Game, kind: str, asset_type: str, ticker: str,
        total_qty: int, trigger_price: float, parts: int,
        expires_day: int | None = None,
    ) -> list[ManagedOrder]:
        if not game.progression.has_capability("advanced_orders"):
            raise ValueError("Purchase Advanced Orders first")
        parts = max(1, min(10, int(parts)))
        total_qty = int(total_qty)
        if total_qty < parts:
            raise ValueError("Total quantity must be at least the number of slices")
        base, remainder = divmod(total_qty, parts)
        created = []
        try:
            for index in range(parts):
                created.append(self.place_order(
                    game, kind, asset_type, ticker,
                    base + (1 if index < remainder else 0), trigger_price,
                    expires_day=expires_day,
                    activate_day=int(game.market.day) + index,
                ))
        except Exception:
            for order in created:
                order.status = "CANCELLED"
                order.message = "Split order creation rolled back"
            raise
        return created

    def _reserved_exit_quantity(
        self, ticker: str, excluding_group: str | None = None
    ) -> int:
        standalone = 0
        groups: dict[str, int] = {}
        for order in self.orders:
            if order.status != "OPEN" or order.ticker != ticker:
                continue
            if order.kind not in {"STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP", "LIMIT_SELL"}:
                continue
            if excluding_group and order.oco_group == excluding_group:
                continue
            if order.oco_group:
                groups[order.oco_group] = max(groups.get(order.oco_group, 0), order.qty)
            else:
                standalone += order.qty
        return standalone + sum(groups.values())

    def _reserved_short_cover_quantity(
        self, ticker: str, excluding_group: str | None = None
    ) -> int:
        standalone = 0
        groups: dict[str, int] = {}
        for order in self.orders:
            if order.status != "OPEN" or order.ticker != ticker:
                continue
            if order.kind not in {"STOP_COVER", "TAKE_COVER"}:
                continue
            if excluding_group and order.oco_group == excluding_group:
                continue
            if order.oco_group:
                groups[order.oco_group] = max(groups.get(order.oco_group, 0), order.qty)
            else:
                standalone += order.qty
        return standalone + sum(groups.values())

    def place_protection(
        self, game: Game, asset_type: str, ticker: str, qty: int,
        stop_price: float | None, take_price: float | None,
    ) -> list[ManagedOrder]:
        if stop_price is None and take_price is None:
            raise ValueError("Enter a stop-loss, a take-profit, or both")
        current = game.market.quote(asset_type, ticker)
        held = game.portfolio.positions.get(ticker, (asset_type, 0))[1]
        if int(qty) <= 0 or int(qty) > held:
            raise ValueError(f"Only {held:,} owned units can be protected")
        if stop_price is not None and float(stop_price) >= current:
            raise ValueError("A long stop-loss must be below the current price")
        if take_price is not None and float(take_price) <= current:
            raise ValueError("A long take-profit must be above the current price")
        group = f"OCO-{game.market.day}-{self.next_order_id}" if stop_price and take_price else None
        created = []
        if stop_price is not None:
            created.append(self.place_order(
                game, "STOP_LOSS", asset_type, ticker, qty, stop_price,
                oco_group=group,
            ))
        if take_price is not None:
            created.append(self.place_order(
                game, "TAKE_PROFIT", asset_type, ticker, qty, take_price,
                oco_group=group,
            ))
        return created

    def place_short_protection(
        self, game: Game, asset_type: str, ticker: str, qty: int,
        stop_price: float | None, take_price: float | None,
    ) -> list[ManagedOrder]:
        if stop_price is None and take_price is None:
            raise ValueError("Enter a short stop, a short take-profit, or both")
        current = game.market.quote(asset_type, ticker)
        held = game.portfolio.short_positions.get(ticker, (asset_type, 0))[1]
        if int(qty) <= 0 or int(qty) > held:
            raise ValueError(f"Only {held:,} borrowed units can be protected")
        if stop_price is not None and float(stop_price) <= current:
            raise ValueError("A short stop must be above the current price")
        if take_price is not None and float(take_price) >= current:
            raise ValueError("A short take-profit must be below the current price")
        group = f"OCO-{game.market.day}-{self.next_order_id}" if stop_price and take_price else None
        created = []
        if stop_price is not None:
            created.append(self.place_order(
                game, "STOP_COVER", asset_type, ticker, qty, stop_price,
                oco_group=group,
            ))
        if take_price is not None:
            created.append(self.place_order(
                game, "TAKE_COVER", asset_type, ticker, qty, take_price,
                oco_group=group,
            ))
        return created

    def cancel_order(self, order_id: int) -> ManagedOrder:
        order = next((item for item in self.orders if item.id == int(order_id)), None)
        if order is None or order.status != "OPEN":
            raise ValueError("This order is no longer open")
        order.status = "CANCELLED"
        order.message = "Cancelled manually"
        return order

    def on_day(self, game: Game) -> list[str]:
        day = int(game.market.day)
        if self.day_reference != day:
            self.day_reference = day
            self.day_start_value = float(game.portfolio.value(game.market))
        events = self._resolve_orders(game)
        events.extend(self._run_algorithms(game))
        return events

    def _resolve_orders(self, game: Game) -> list[str]:
        events = []
        for order in tuple(self.orders):
            if order.status != "OPEN":
                continue
            if order.activate_day is not None and game.market.day < order.activate_day:
                continue
            if order.expires_day is not None and game.market.day > order.expires_day:
                order.status = "EXPIRED"
                order.message = "Duration elapsed"
                continue
            price = game.market.quote(order.asset_type, order.ticker)
            if order.kind == "TRAILING_STOP":
                order.peak_price = max(float(order.peak_price or price), price)
                order.trigger_price = order.peak_price * (1.0 - float(order.trailing_pct) / 100.0)
            triggered = (
                price <= order.trigger_price
                if order.kind in {"LIMIT_BUY", "STOP_LOSS", "TRAILING_STOP", "TAKE_COVER"}
                else price >= order.trigger_price
            )
            if not triggered:
                continue
            try:
                if order.kind == "LIMIT_BUY":
                    game.portfolio.buy(
                        game.market, order.ticker, order.asset_type, order.qty,
                        available_units=game.available_units(order.asset_type, order.ticker),
                    )
                elif order.kind in {"STOP_COVER", "TAKE_COVER"}:
                    held = game.portfolio.short_positions.get(
                        order.ticker, (order.asset_type, 0)
                    )[1]
                    game.portfolio.cover(
                        game.market, order.ticker, order.asset_type,
                        min(order.qty, held),
                    )
                else:
                    held = game.portfolio.positions.get(
                        order.ticker, (order.asset_type, 0)
                    )[1]
                    game.portfolio.sell(
                        game.market, order.ticker, order.asset_type,
                        min(order.qty, held),
                    )
                order.status = "EXECUTED"
                order.message = f"Executed near ${price:,.2f}"
                event = f"ORDER #{order.id} EXECUTED — {order.kind} {order.symbol}"
                events.append(event)
                self._record(game.market.day, event)
                if order.oco_group:
                    for sibling in self.orders:
                        if sibling.id != order.id and sibling.oco_group == order.oco_group and sibling.status == "OPEN":
                            sibling.status = "CANCELLED"
                            sibling.message = f"OCO sibling #{order.id} executed"
            except Exception as exc:
                order.status = "REJECTED"
                order.message = str(exc)
                event = f"ORDER #{order.id} REJECTED — {exc}"
                events.append(event)
                self._record(game.market.day, event)
        return events

    def add_algorithm(
        self, game: Game, name: str, asset_type: str, ticker: str, code: str,
        budget_pct: float = 3.0, max_orders_per_day: int = 1,
        max_loss_pct: float = 3.0, paper: bool = False,
    ) -> AlgorithmStrategy:
        if not game.progression.has_capability("algorithm_lab"):
            raise ValueError("Purchase Algorithm Laboratory first")
        maximum = 3 if game.progression.has_capability("quant_infrastructure") else 1
        if len([algo for algo in self.algorithms if algo.active and not algo.archived]) >= maximum:
            raise ValueError(f"Only {maximum} active algorithm(s) are allowed")
        definition = self.parse_strategy(code)
        declared_asset = str(definition.get("asset", "")).strip()
        if declared_asset and declared_asset.casefold() != f"{asset_type}:{ticker}".casefold():
            raise ValueError(
                f"Strategy declares {declared_asset}, but {asset_type}:{ticker} is selected"
            )
        budget_pct = float(budget_pct)
        max_loss_pct = float(max_loss_pct)
        if not 0 < budget_pct <= 25:
            raise ValueError("Algorithm budget must be between 0% and 25%")
        if not 0 < max_loss_pct <= 20:
            raise ValueError("Loss limit must be between 0% and 20%")
        strategy = AlgorithmStrategy(
            self.next_algorithm_id, str(name).strip()[:30] or "Strategy",
            asset_type, ticker, code.strip(), budget_pct,
            max(1, min(3, int(max_orders_per_day))), max_loss_pct,
            bool(paper), reference_value=float(game.portfolio.value(game.market)),
            legacy=bool(definition.get("legacy")),
        )
        self.next_algorithm_id += 1
        self.algorithms.append(strategy)
        self._record(game.market.day, f"ALGO #{strategy.id} STARTED — {strategy.name}")
        return strategy

    def update_algorithm(
        self, game: Game, strategy_id: int, name: str,
        asset_type: str, ticker: str, code: str,
        budget_pct: float, max_orders_per_day: int,
        max_loss_pct: float, paper: bool,
    ) -> AlgorithmStrategy:
        strategy = self.algorithm(strategy_id)
        if strategy.managed_side:
            raise ValueError("Close the strategy's managed position before editing it")
        definition = self.parse_strategy(code)
        declared_asset = str(definition.get("asset", "")).strip()
        if declared_asset and declared_asset.casefold() != f"{asset_type}:{ticker}".casefold():
            raise ValueError(
                f"Strategy declares {declared_asset}, but {asset_type}:{ticker} is selected"
            )
        budget_pct = float(budget_pct)
        max_loss_pct = float(max_loss_pct)
        if not 0 < budget_pct <= 25:
            raise ValueError("Algorithm budget must be between 0% and 25%")
        if not 0 < max_loss_pct <= 20:
            raise ValueError("Loss limit must be between 0% and 20%")
        changed = (
            strategy.name != (str(name).strip()[:30] or "Strategy")
            or strategy.asset_type != asset_type or strategy.ticker != ticker
            or strategy.code.strip() != code.strip()
            or strategy.budget_pct != budget_pct
            or strategy.max_orders_per_day != max(1, min(3, int(max_orders_per_day)))
            or strategy.max_loss_pct != max_loss_pct
            or strategy.paper != bool(paper)
        )
        strategy.name = str(name).strip()[:30] or "Strategy"
        strategy.asset_type = asset_type
        strategy.ticker = ticker
        strategy.code = code.strip()
        strategy.budget_pct = budget_pct
        strategy.max_orders_per_day = max(1, min(3, int(max_orders_per_day)))
        strategy.max_loss_pct = max_loss_pct
        strategy.paper = bool(paper)
        strategy.legacy = bool(definition.get("legacy"))
        if changed:
            strategy.revision += 1
            strategy.active = False
            strategy.paused_reason = "Edited — review before resuming"
            strategy.reference_value = float(game.portfolio.value(game.market))
            self._record(
                game.market.day,
                f"ALGO #{strategy.id} UPDATED — {strategy.name} revision {strategy.revision}",
            )
        return strategy

    def duplicate_algorithm(self, game: Game, strategy_id: int) -> AlgorithmStrategy:
        source = self.algorithm(strategy_id)
        duplicate = AlgorithmStrategy(
            id=self.next_algorithm_id,
            name=(f"{source.name} copy")[:30],
            asset_type=source.asset_type, ticker=source.ticker, code=source.code,
            budget_pct=source.budget_pct,
            max_orders_per_day=source.max_orders_per_day,
            max_loss_pct=source.max_loss_pct, paper=source.paper,
            active=False, paused_reason="Duplicate ready for review",
            reference_value=float(game.portfolio.value(game.market)),
            legacy=source.legacy,
        )
        self.next_algorithm_id += 1
        self.algorithms.append(duplicate)
        self._record(
            game.market.day,
            f"ALGO #{source.id} DUPLICATED AS #{duplicate.id} — {duplicate.name}",
        )
        return duplicate

    def archive_algorithm(self, game: Game, strategy_id: int) -> AlgorithmStrategy:
        strategy = self.algorithm(strategy_id)
        if strategy.managed_side:
            raise ValueError("Close the strategy's managed position before archiving it")
        strategy.active = False
        strategy.archived = True
        strategy.paused_reason = "Archived"
        self._record(game.market.day, f"ALGO #{strategy.id} ARCHIVED — {strategy.name}")
        return strategy

    def restore_algorithm(self, game: Game, strategy_id: int) -> AlgorithmStrategy:
        strategy = self.algorithm(strategy_id)
        strategy.archived = False
        strategy.active = False
        strategy.paused_reason = "Restored — paused"
        self._record(game.market.day, f"ALGO #{strategy.id} RESTORED — {strategy.name}")
        return strategy

    def algorithm(self, strategy_id: int) -> AlgorithmStrategy:
        strategy = next(
            (item for item in self.algorithms if item.id == int(strategy_id)), None
        )
        if strategy is None:
            raise ValueError("Unknown strategy")
        return strategy

    @classmethod
    def parse_algorithm(cls, code: str) -> dict[str, Any]:
        """Backward-compatible entry point for saved one-line rules."""
        return cls.parse_strategy(code)

    @classmethod
    def parse_strategy(cls, code: str) -> dict[str, Any]:
        text = str(code).strip()
        match = re.fullmatch(r"IF\s+(.+?)\s+THEN\s+(.+)", text, re.IGNORECASE)
        if match:
            condition_text, action_text = match.groups()
            rule = cls._parse_condition_expression(condition_text, 1)
            action_match = ACTION_RE.fullmatch(action_text)
            if not action_match:
                raise ValueError(f"Line 1: invalid action: {action_text}")
            action, amount, stop, take = action_match.groups()
            action = action.upper()
            section = {
                "BUY": "entry_long", "SELL": "exit_long",
                "SHORT": "entry_short", "COVER": "exit_short",
            }[action]
            definition = cls._empty_definition()
            definition[section] = rule
            definition["position"].update({
                "capital_pct": float(amount),
                "stop_loss_pct": None if stop is None else float(stop),
                "take_profit_pct": None if take is None else float(take),
            })
            definition.update({
                "legacy": True, "action": action,
                "amount_pct": float(amount),
                "conditions": rule["conditions"], "connectors": rule["connectors"],
                "indicator": rule["conditions"][0]["indicator"],
                "operator": rule["conditions"][0]["operator"],
                "threshold": rule["conditions"][0]["threshold"],
                "stop_pct": None if stop is None else float(stop),
                "take_pct": None if take is None else float(take),
            })
            return definition

        definition = cls._empty_definition()
        current_section = None
        raw_conditions: dict[str, list[tuple[int, str]]] = {
            name: [] for name in ("entry_long", "exit_long", "entry_short", "exit_short")
        }
        for line_number, raw_line in enumerate(text.splitlines(), start=1):
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            lowered = line.casefold()
            if lowered.startswith("strategy "):
                definition["name"] = line[9:].strip().strip('"')[:40]
                continue
            if lowered.startswith("asset "):
                definition["asset"] = line[6:].strip()
                continue
            if lowered in SECTION_NAMES:
                current_section = SECTION_NAMES[lowered]
                continue
            if current_section is None:
                raise ValueError(f"Line {line_number}: expected a strategy section")
            if current_section == "position":
                assignment = re.fullmatch(
                    r"(capital|stop_loss|take_profit|trailing_stop|max_holding_days)\s*=\s*"
                    r"(\d+(?:\.\d+)?)\s*(%)?",
                    lowered,
                )
                if not assignment:
                    raise ValueError(f"Line {line_number}: invalid position setting")
                key, value, percent = assignment.groups()
                if key != "max_holding_days" and percent != "%":
                    raise ValueError(f"Line {line_number}: {key} requires a % value")
                mapped = {
                    "capital": "capital_pct", "stop_loss": "stop_loss_pct",
                    "take_profit": "take_profit_pct", "trailing_stop": "trailing_stop_pct",
                    "max_holding_days": "max_holding_days",
                }[key]
                definition["position"][mapped] = float(value) if percent else int(float(value))
                parsed_value = definition["position"][mapped]
                if mapped == "trailing_stop_pct" and not 0 < parsed_value < 50:
                    raise ValueError(f"Line {line_number}: trailing_stop must be between 0% and 50%")
                if mapped in {"stop_loss_pct", "take_profit_pct"} and not 0 < parsed_value <= 100:
                    raise ValueError(f"Line {line_number}: {key} must be between 0% and 100%")
                if mapped == "max_holding_days" and not 1 <= parsed_value <= 3650:
                    raise ValueError(f"Line {line_number}: max_holding_days must be between 1 and 3650")
                continue
            raw_conditions[current_section].append((line_number, line))

        for section, lines in raw_conditions.items():
            if lines:
                combined = {"conditions": [], "connectors": []}
                for index, (line_number, line) in enumerate(lines):
                    prefix = re.match(r"^(and|or)\s+", line, re.IGNORECASE)
                    if index and not prefix:
                        raise ValueError(
                            f"Line {line_number}: begin additional conditions with AND or OR"
                        )
                    connector = prefix.group(1).upper() if prefix else None
                    expression = line[prefix.end():] if prefix else line
                    rule = cls._parse_condition_expression(expression, line_number)
                    if connector:
                        combined["connectors"].append(connector)
                    combined["conditions"].extend(rule["conditions"])
                    combined["connectors"].extend(rule["connectors"])
                if len(combined["conditions"]) > 5:
                    raise ValueError(
                        f"Line {lines[-1][0]}: use no more than five conditions per section"
                    )
                definition[section] = combined
        if not definition["entry_long"]["conditions"] and not definition["entry_short"]["conditions"]:
            raise ValueError("Strategy requires an ENTRY LONG or ENTRY SHORT section")
        capital = float(definition["position"]["capital_pct"])
        if not 0 < capital <= 25:
            raise ValueError("Position capital must be between 0% and 25%")
        definition["legacy"] = False
        return definition

    @staticmethod
    def _empty_definition() -> dict[str, Any]:
        empty_rule = lambda: {"conditions": [], "connectors": []}
        return {
            "name": "", "asset": "", "legacy": False,
            "entry_long": empty_rule(), "exit_long": empty_rule(),
            "entry_short": empty_rule(), "exit_short": empty_rule(),
            "position": {
                "capital_pct": 3.0, "stop_loss_pct": None,
                "take_profit_pct": None, "trailing_stop_pct": None,
                "max_holding_days": None,
            },
        }

    @staticmethod
    def _parse_condition_expression(expression: str, line_number: int) -> dict[str, Any]:
        normalized = re.sub(r"\s+", " ", expression.strip())
        pieces = re.split(r"\s+(AND|OR)\s+", normalized, flags=re.IGNORECASE)
        condition_parts = pieces[::2]
        connectors = [item.upper() for item in pieces[1::2]]
        if not 1 <= len(condition_parts) <= 5:
            raise ValueError(f"Line {line_number}: use between one and five conditions")
        conditions = []
        for part in condition_parts:
            part = re.sub(r"^(and|or)\s+", "", part, flags=re.IGNORECASE)
            condition = CONDITION_RE.fullmatch(part)
            if not condition:
                raise ValueError(f"Line {line_number}: invalid condition: {part}")
            indicator, operator, threshold = condition.groups()
            threshold = threshold.upper()
            conditions.append({
                "indicator": indicator.upper(), "operator": operator,
                "threshold": (
                    threshold if threshold.startswith(("MA", "RSI", "MOM"))
                    else float(threshold)
                ),
            })
        return {"conditions": conditions, "connectors": connectors}

    def _run_algorithms(self, game: Game) -> list[str]:
        events = []
        if not game.progression.has_capability("algorithm_lab"):
            return events
        current_value = float(game.portfolio.value(game.market))
        daily_loss = (
            0.0 if self.day_start_value <= 0
            else (self.day_start_value - current_value) / self.day_start_value * 100.0
        )
        if daily_loss >= self.max_daily_loss_pct:
            self.kill_switch(f"Global daily loss limit reached ({daily_loss:.2f}%)")
            return ["ALGORITHMS PAUSED — global daily loss limit"]
        for strategy in self.algorithms:
            if not strategy.active or strategy.archived:
                continue
            if strategy.last_day != game.market.day:
                strategy.last_day = int(game.market.day)
                strategy.orders_today = 0
            if strategy.orders_today >= strategy.max_orders_per_day:
                continue
            base = strategy.reference_value or current_value
            strategy_loss = 0.0 if base <= 0 else (base - current_value) / base * 100.0
            if not strategy.paper and strategy_loss >= strategy.max_loss_pct:
                strategy.active = False
                strategy.paused_reason = f"Loss limit reached ({strategy_loss:.2f}%)"
                continue
            try:
                parsed = self.parse_strategy(strategy.code)
                history = game.market.price_history.get(strategy.symbol, [])
                report = TechnicalAnalysisService.analyze(strategy.symbol, history)
                if parsed.get("legacy"):
                    if not self._rule_matches(parsed, report.indicators):
                        continue
                    event = self._execute_legacy_action(game, strategy, parsed)
                else:
                    event = self._execute_strategy_step(
                        game, strategy, parsed, report.indicators
                    )
                    if not event:
                        continue
            except Exception as exc:
                event = f"ALGO #{strategy.id} SKIP — {exc}"
            strategy.log.append(f"Day {game.market.day}: {event}")
            strategy.log[:] = strategy.log[-100:]
            self._record(game.market.day, event)
            events.append(event)
        return events

    def _execute_legacy_action(self, game: Game, strategy: AlgorithmStrategy, parsed: dict) -> str:
        price = game.market.quote(strategy.asset_type, strategy.ticker)
        if strategy.paper:
            return self._paper_action(strategy, parsed, price, game.market.day)
        capital = max(0.0, game.portfolio.value(game.market))
        budget = capital * min(strategy.budget_pct, parsed["amount_pct"]) / 100.0
        action = parsed["action"]
        qty = max(1, int(budget / max(price, .01)))
        projected_exposure = game.portfolio.gross_exposure(game.market) + qty * price
        exposure_limit = capital * self.max_gross_exposure_pct / 100.0
        if action in {"BUY", "SHORT"} and projected_exposure > exposure_limit + 1e-9:
            raise ValueError("global algorithm exposure limit")
        if action == "BUY":
            qty = min(qty, game.max_player_buy_quantity(strategy.ticker, strategy.asset_type))
            if qty <= 0:
                raise ValueError("no affordable quantity")
            game.portfolio.buy(
                game.market, strategy.ticker, strategy.asset_type, qty,
                available_units=game.available_units(strategy.asset_type, strategy.ticker),
            )
            if parsed["stop_pct"] or parsed["take_pct"]:
                self.place_protection(
                    game, strategy.asset_type, strategy.ticker, qty,
                    price * (1 - parsed["stop_pct"] / 100.0) if parsed["stop_pct"] else None,
                    price * (1 + parsed["take_pct"] / 100.0) if parsed["take_pct"] else None,
                )
        elif action == "SELL":
            held = game.portfolio.positions.get(strategy.ticker, (strategy.asset_type, 0))[1]
            qty = min(held, max(1, math.ceil(held * parsed["amount_pct"] / 100.0)))
            if qty <= 0:
                raise ValueError("no long position to sell")
            game.portfolio.sell(game.market, strategy.ticker, strategy.asset_type, qty)
        elif action == "SHORT":
            if not game.progression.has_capability("short_selling"):
                raise ValueError("short selling is locked")
            game.portfolio.short(
                game.market, strategy.ticker, strategy.asset_type, qty,
                game.available_units(strategy.asset_type, strategy.ticker),
            )
            if parsed["stop_pct"] or parsed["take_pct"]:
                self.place_short_protection(
                    game, strategy.asset_type, strategy.ticker, qty,
                    price * (1 + parsed["stop_pct"] / 100.0) if parsed["stop_pct"] else None,
                    price * (1 - parsed["take_pct"] / 100.0) if parsed["take_pct"] else None,
                )
        else:
            held = game.portfolio.short_positions.get(
                strategy.ticker, (strategy.asset_type, 0)
            )[1]
            qty = min(held, max(1, math.ceil(held * parsed["amount_pct"] / 100.0)))
            if qty <= 0:
                raise ValueError("no short position to cover")
            game.portfolio.cover(game.market, strategy.ticker, strategy.asset_type, qty)
        strategy.orders_today += 1
        return f"ALGO #{strategy.id} {action} {qty:,} {strategy.symbol}"

    def _execute_strategy_step(
        self, game: Game, strategy: AlgorithmStrategy, parsed: dict,
        indicators: dict[str, float | None],
    ) -> str:
        """Advance one structured strategy without executing arbitrary player code."""
        price = float(game.market.quote(strategy.asset_type, strategy.ticker))
        position = parsed["position"]
        side = strategy.managed_side

        if side:
            exit_reason = self._strategy_exit_reason(
                strategy, position, price, int(game.market.day), indicators, parsed
            )
            if exit_reason:
                return self._close_strategy_position(
                    game, strategy, price, exit_reason
                )
            return ""

        if self._rule_matches(parsed["entry_long"], indicators):
            return self._open_strategy_position(game, strategy, parsed, price, "LONG")
        if self._rule_matches(parsed["entry_short"], indicators):
            return self._open_strategy_position(game, strategy, parsed, price, "SHORT")
        return ""

    def _open_strategy_position(
        self, game: Game, strategy: AlgorithmStrategy, parsed: dict,
        price: float, side: str,
    ) -> str:
        capital = max(0.0, float(game.portfolio.value(game.market)))
        capital_pct = min(strategy.budget_pct, parsed["position"]["capital_pct"])
        budget = capital * capital_pct / 100.0
        qty = int(budget / max(price, .01))
        if qty <= 0:
            raise ValueError("strategy budget cannot buy one unit")
        projected = game.portfolio.gross_exposure(game.market) + qty * price
        if projected > capital * self.max_gross_exposure_pct / 100.0 + 1e-9:
            raise ValueError("global algorithm exposure limit")

        if strategy.paper:
            if side == "LONG":
                qty = min(qty, int(strategy.paper_cash / max(price, .01)))
                if qty <= 0:
                    raise ValueError("paper account has insufficient cash")
                strategy.paper_cash -= qty * price
                strategy.paper_qty += qty
                action = "BUY"
            else:
                strategy.paper_cash += qty * price
                strategy.paper_qty -= qty
                action = "SELL SHORT"
        elif side == "LONG":
            qty = min(qty, game.max_player_buy_quantity(strategy.ticker, strategy.asset_type))
            if qty <= 0:
                raise ValueError("no affordable quantity")
            info = game.portfolio.buy(
                game.market, strategy.ticker, strategy.asset_type, qty,
                available_units=game.available_units(strategy.asset_type, strategy.ticker),
            )
            price = float(info["exec_price"])
            action = "BUY"
        else:
            if not game.progression.has_capability("short_selling"):
                raise ValueError("short selling is locked")
            info = game.portfolio.short(
                game.market, strategy.ticker, strategy.asset_type, qty,
                game.available_units(strategy.asset_type, strategy.ticker),
            )
            price = float(info["exec_price"])
            action = "SELL SHORT"

        strategy.managed_side = side
        strategy.managed_qty = qty
        strategy.entry_price = price
        strategy.entry_day = int(game.market.day)
        strategy.trailing_peak = price
        strategy.orders_today += 1
        mode = "PAPER" if strategy.paper else "ALGO"
        return f"{mode} #{strategy.id} {action} {qty:,} {strategy.symbol} @ ${price:,.2f}"

    def _strategy_exit_reason(
        self, strategy: AlgorithmStrategy, position: dict[str, Any], price: float,
        day: int, indicators: dict[str, float | None], parsed: dict[str, Any],
    ) -> str:
        entry = max(strategy.entry_price, .01)
        side = strategy.managed_side
        if side == "LONG":
            strategy.trailing_peak = max(strategy.trailing_peak or entry, price)
            if position["stop_loss_pct"] is not None and price <= entry * (1 - position["stop_loss_pct"] / 100):
                return "stop-loss"
            if position["take_profit_pct"] is not None and price >= entry * (1 + position["take_profit_pct"] / 100):
                return "take-profit"
            if position["trailing_stop_pct"] is not None and price <= strategy.trailing_peak * (1 - position["trailing_stop_pct"] / 100):
                return "trailing stop"
            rule = parsed["exit_long"]
        else:
            strategy.trailing_peak = min(strategy.trailing_peak or entry, price)
            if position["stop_loss_pct"] is not None and price >= entry * (1 + position["stop_loss_pct"] / 100):
                return "short stop-loss"
            if position["take_profit_pct"] is not None and price <= entry * (1 - position["take_profit_pct"] / 100):
                return "short take-profit"
            if position["trailing_stop_pct"] is not None and price >= strategy.trailing_peak * (1 + position["trailing_stop_pct"] / 100):
                return "short trailing stop"
            rule = parsed["exit_short"]
        maximum_days = position["max_holding_days"]
        if maximum_days is not None and day - strategy.entry_day >= maximum_days:
            return "maximum holding period"
        return "exit signal" if self._rule_matches(rule, indicators) else ""

    def _close_strategy_position(
        self, game: Game, strategy: AlgorithmStrategy, price: float, reason: str,
    ) -> str:
        side, qty = strategy.managed_side, strategy.managed_qty
        if strategy.paper:
            if side == "LONG":
                qty = min(qty, max(0, strategy.paper_qty))
                strategy.paper_cash += qty * price
                strategy.paper_qty -= qty
                action = "SELL"
            else:
                qty = min(qty, max(0, -strategy.paper_qty))
                strategy.paper_cash -= qty * price
                strategy.paper_qty += qty
                action = "BUY BACK"
        elif side == "LONG":
            held = game.portfolio.positions.get(
                strategy.ticker, (strategy.asset_type, 0)
            )[1]
            qty = min(qty, held)
            if qty <= 0:
                self._reset_strategy_position(strategy)
                raise ValueError("managed long position no longer exists")
            info = game.portfolio.sell(
                game.market, strategy.ticker, strategy.asset_type, qty
            )
            price = float(info["exec_price"])
            action = "SELL"
        else:
            held = game.portfolio.short_positions.get(
                strategy.ticker, (strategy.asset_type, 0)
            )[1]
            qty = min(qty, held)
            if qty <= 0:
                self._reset_strategy_position(strategy)
                raise ValueError("managed short position no longer exists")
            info = game.portfolio.cover(
                game.market, strategy.ticker, strategy.asset_type, qty
            )
            price = float(info["exec_price"])
            action = "BUY BACK"
        pnl = (price - strategy.entry_price) * qty * (1 if side == "LONG" else -1)
        self._reset_strategy_position(strategy)
        strategy.orders_today += 1
        mode = "PAPER" if strategy.paper else "ALGO"
        return (
            f"{mode} #{strategy.id} {action} {qty:,} {strategy.symbol} @ ${price:,.2f} "
            f"— {reason}, P&L ${pnl:+,.2f}"
        )

    @staticmethod
    def _reset_strategy_position(strategy: AlgorithmStrategy) -> None:
        strategy.managed_side = ""
        strategy.managed_qty = 0
        strategy.entry_price = 0.0
        strategy.entry_day = -1
        strategy.trailing_peak = 0.0

    @staticmethod
    def _paper_action(strategy: AlgorithmStrategy, parsed: dict, price: float, day: int) -> str:
        action = parsed["action"]
        budget = strategy.paper_cash * min(strategy.budget_pct, parsed["amount_pct"]) / 100.0
        qty = max(1, int(budget / max(price, .01)))
        if action == "BUY":
            qty = min(qty, int(strategy.paper_cash / max(price, .01)))
            strategy.paper_cash -= qty * price
            strategy.paper_qty += qty
        elif action == "SELL":
            qty = min(strategy.paper_qty, max(1, math.ceil(strategy.paper_qty * parsed["amount_pct"] / 100.0)))
            strategy.paper_cash += qty * price
            strategy.paper_qty -= qty
        else:
            raise ValueError("paper mode currently supports BUY and SELL")
        strategy.orders_today += 1
        return f"PAPER #{strategy.id} {action} {qty:,} {strategy.symbol} @ ${price:,.2f}"

    def backtest(
        self, game: Game, asset_type: str, ticker: str, code: str,
        start_day: int | None = None, end_day: int | None = None,
        initial_capital: float = 100_000.0, include_costs: bool = True,
    ) -> dict[str, Any]:
        if not game.progression.has_capability("quant_infrastructure"):
            raise ValueError("Purchase Quantitative Infrastructure first")
        parsed = self.parse_strategy(code)
        declared_asset = str(parsed.get("asset", "")).strip()
        if declared_asset and declared_asset.casefold() != f"{asset_type}:{ticker}".casefold():
            raise ValueError(
                f"Strategy declares {declared_asset}, but {asset_type}:{ticker} is selected"
            )
        all_history = sorted(game.market.price_history.get(f"{asset_type}:{ticker}", []))
        history = all_history
        history = [
            (int(day), float(price)) for day, price in history
            if (start_day is None or int(day) >= int(start_day))
            and (end_day is None or int(day) <= int(end_day))
        ]
        if len(history) < 20:
            raise ValueError("At least 20 seen market days are required")
        initial_capital = float(initial_capital)
        if initial_capital <= 0:
            raise ValueError("Initial capital must be positive")
        fee_rate = float(game.portfolio.fee_rate) if include_costs else 0.0
        slip_rate = float(game.portfolio.slippage_base_bps) / 10_000 if include_costs else 0.0
        cash, qty, side = initial_capital, 0, ""
        entry_price, entry_day, entry_fee, trailing = 0.0, -1, 0.0, 0.0
        equity_curve, benchmark_curve, transactions, round_pnls = [], [], [], []
        long_pnl = short_pnl = 0.0
        base_price = history[0][1]
        benchmark_budget = initial_capital * parsed["position"]["capital_pct"] / 100.0
        benchmark_cash = initial_capital - benchmark_budget
        benchmark_qty = benchmark_budget / base_price

        def transact(day, action, trade_side, amount, price, pnl=0.0, reason="signal"):
            transactions.append({
                "day": day, "action": action, "side": trade_side, "qty": amount,
                "price": round(price, 4), "pnl": round(pnl, 2), "reason": reason,
            })

        for index, (day, raw_price) in enumerate(history):
            visible = [point for point in all_history if int(point[0]) <= day]
            report = TechnicalAnalysisService.analyze(f"{asset_type}:{ticker}", visible)
            indicators = report.indicators
            position = parsed["position"]
            reason = ""
            if side:
                if side == "LONG":
                    trailing = max(trailing, raw_price)
                    if position["stop_loss_pct"] is not None and raw_price <= entry_price * (1 - position["stop_loss_pct"] / 100): reason = "stop-loss"
                    elif position["take_profit_pct"] is not None and raw_price >= entry_price * (1 + position["take_profit_pct"] / 100): reason = "take-profit"
                    elif position["trailing_stop_pct"] is not None and raw_price <= trailing * (1 - position["trailing_stop_pct"] / 100): reason = "trailing stop"
                    elif self._rule_matches(parsed["exit_long"], indicators): reason = "exit signal"
                else:
                    trailing = min(trailing, raw_price)
                    if position["stop_loss_pct"] is not None and raw_price >= entry_price * (1 + position["stop_loss_pct"] / 100): reason = "short stop-loss"
                    elif position["take_profit_pct"] is not None and raw_price <= entry_price * (1 - position["take_profit_pct"] / 100): reason = "short take-profit"
                    elif position["trailing_stop_pct"] is not None and raw_price >= trailing * (1 + position["trailing_stop_pct"] / 100): reason = "short trailing stop"
                    elif self._rule_matches(parsed["exit_short"], indicators): reason = "exit signal"
                if position["max_holding_days"] is not None and day - entry_day >= position["max_holding_days"]:
                    reason = reason or "maximum holding period"
            if side and reason:
                execution = raw_price * (1 - slip_rate if side == "LONG" else 1 + slip_rate)
                gross = execution * qty
                fee = gross * fee_rate
                pnl = ((execution - entry_price) if side == "LONG" else (entry_price - execution)) * qty - fee - entry_fee
                cash += gross - fee if side == "LONG" else -(gross + fee)
                transact(day, "SELL" if side == "LONG" else "BUY BACK", side, qty, execution, pnl, reason)
                round_pnls.append(pnl)
                if side == "LONG": long_pnl += pnl
                else: short_pnl += pnl
                qty, side = 0, ""
            if not side:
                new_side = (
                    "LONG" if self._rule_matches(parsed["entry_long"], indicators)
                    else "SHORT" if self._rule_matches(parsed["entry_short"], indicators)
                    else ""
                )
                if new_side:
                    budget = cash * position["capital_pct"] / 100.0
                    execution = raw_price * (1 + slip_rate if new_side == "LONG" else 1 - slip_rate)
                    amount = int(budget / max(execution * (1 + fee_rate), .01))
                    if amount > 0:
                        gross, fee = execution * amount, execution * amount * fee_rate
                        cash += -(gross + fee) if new_side == "LONG" else gross - fee
                        qty, side, entry_price, entry_day, entry_fee, trailing = amount, new_side, execution, day, fee, execution
                        transact(day, "BUY" if side == "LONG" else "SELL SHORT", side, qty, execution, -fee, "entry signal")
            equity = cash + (qty * raw_price if side == "LONG" else -qty * raw_price if side == "SHORT" else 0.0)
            equity_curve.append([day, round(equity, 2)])
            benchmark_curve.append([
                day, round(benchmark_cash + benchmark_qty * raw_price, 2)
            ])

        if side:
            day, raw_price = history[-1]
            execution = raw_price * (1 - slip_rate if side == "LONG" else 1 + slip_rate)
            fee = execution * qty * fee_rate
            pnl = ((execution - entry_price) if side == "LONG" else (entry_price - execution)) * qty - fee - entry_fee
            cash += execution * qty - fee if side == "LONG" else -(execution * qty + fee)
            transact(day, "SELL" if side == "LONG" else "BUY BACK", side, qty, execution, pnl, "end of backtest")
            round_pnls.append(pnl)
            if side == "LONG": long_pnl += pnl
            else: short_pnl += pnl
            equity_curve[-1] = [day, round(cash, 2)]
        final = cash
        peak, max_drawdown = initial_capital, 0.0
        for _day, equity in equity_curve:
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, (peak - equity) / peak * 100 if peak else 0.0)
        wins = [pnl for pnl in round_pnls if pnl > 0]
        losses = [pnl for pnl in round_pnls if pnl < 0]
        benchmark_final = benchmark_curve[-1][1]
        return {
            "start_day": history[0][0], "end_day": history[-1][0],
            "start_value": round(initial_capital, 2), "final_value": round(final, 2),
            "return_pct": round((final / initial_capital - 1.0) * 100.0, 2),
            "benchmark_final": round(benchmark_final, 2),
            "benchmark_return_pct": round((benchmark_final / initial_capital - 1.0) * 100.0, 2),
            "benchmark_budget": round(benchmark_budget, 2),
            "benchmark_budget_pct": round(parsed["position"]["capital_pct"], 2),
            "max_drawdown_pct": round(max_drawdown, 2),
            "trades": len(round_pnls), "transactions": len(transactions),
            "win_rate_pct": round(len(wins) / len(round_pnls) * 100.0, 2) if round_pnls else 0.0,
            "average_gain": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "average_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "long_pnl": round(long_pnl, 2), "short_pnl": round(short_pnl, 2),
            "days": len(history), "equity_curve": equity_curve,
            "benchmark_curve": benchmark_curve, "trade_log": transactions,
        }

    def backtest_strategy(
        self, game: Game, strategy_id: int,
        start_day: int | None = None, end_day: int | None = None,
        initial_capital: float = 100_000.0, include_costs: bool = True,
    ) -> dict[str, Any]:
        """Backtest one saved strategy and retain its result on its own sheet."""
        strategy = self.algorithm(strategy_id)
        result = self.backtest(
            game, strategy.asset_type, strategy.ticker, strategy.code,
            start_day=start_day, end_day=end_day,
            initial_capital=initial_capital, include_costs=include_costs,
        )
        result.update({
            "strategy_id": strategy.id,
            "strategy_name": strategy.name,
            "asset": strategy.symbol,
            "run_day": int(game.market.day),
            "include_costs": bool(include_costs),
            "strategy_revision": strategy.revision,
            "code_snapshot": strategy.code,
            "settings_snapshot": {
                "budget_pct": strategy.budget_pct,
                "max_orders_per_day": strategy.max_orders_per_day,
                "max_loss_pct": strategy.max_loss_pct,
                "paper": strategy.paper,
            },
        })
        strategy.backtest_history.append(result)
        strategy.backtest_history[:] = strategy.backtest_history[-12:]
        self._record(
            game.market.day,
            f"BACKTEST #{strategy.id} {strategy.name} — "
            f"{result['return_pct']:+.2f}% vs {result['benchmark_return_pct']:+.2f}%",
        )
        return result

    def kill_switch(self, reason: str = "Manual kill switch") -> None:
        for strategy in self.algorithms:
            if not strategy.archived:
                strategy.active = False
                strategy.paused_reason = reason

    @staticmethod
    def _indicator_value(name: str, indicators: dict[str, float | None]) -> float | None:
        mapping = {
            "MA5": "MA 5", "MA10": "MA 10", "MA20": "MA 20", "MA30": "MA 30",
            "RSI14": "RSI 14", "MOM5": "Momentum 5d (%)", "MOM20": "Momentum 20d (%)",
        }
        return indicators[mapping[name]]

    @classmethod
    def _threshold_value(
        cls, threshold: float | str, indicators: dict[str, float | None]
    ) -> float | None:
        return (
            cls._indicator_value(threshold, indicators)
            if isinstance(threshold, str) else float(threshold)
        )

    @classmethod
    def _rule_matches(
        cls, parsed: dict[str, Any], indicators: dict[str, float | None]
    ) -> bool:
        results = []
        for condition in parsed.get("conditions", [parsed]):
            value = cls._indicator_value(condition["indicator"], indicators)
            threshold = cls._threshold_value(condition["threshold"], indicators)
            results.append(
                False if value is None or threshold is None
                else cls._compare(value, condition["operator"], threshold)
            )
        if not results:
            return False
        result = results[0]
        for connector, current in zip(parsed.get("connectors", []), results[1:]):
            result = result and current if connector == "AND" else result or current
        return result

    @staticmethod
    def _compare(value: float, operator: str, threshold: float) -> bool:
        return {
            ">": value > threshold, ">=": value >= threshold,
            "<": value < threshold, "<=": value <= threshold,
        }[operator]

    def _record(self, day: int, message: str) -> None:
        self.activity.append(f"Day {day}: {message}")
        self.activity[:] = self.activity[-200:]

    def to_dict(self) -> dict[str, Any]:
        return {
            "orders": [asdict(order) for order in self.orders],
            "algorithms": [asdict(strategy) for strategy in self.algorithms],
            "activity": list(self.activity),
            "next_order_id": self.next_order_id,
            "next_algorithm_id": self.next_algorithm_id,
            "max_daily_loss_pct": self.max_daily_loss_pct,
            "max_gross_exposure_pct": self.max_gross_exposure_pct,
            "day_reference": self.day_reference,
            "day_start_value": self.day_start_value,
        }

    @classmethod
    def from_dict(cls, data: Any) -> TraderManager:
        manager = cls()
        if not isinstance(data, dict):
            return manager
        manager.orders = [ManagedOrder(**item) for item in data.get("orders", [])]
        manager.algorithms = [AlgorithmStrategy(**item) for item in data.get("algorithms", [])]
        manager.activity = [str(item) for item in data.get("activity", [])][-200:]
        manager.next_order_id = int(data.get("next_order_id", 1))
        manager.next_algorithm_id = int(data.get("next_algorithm_id", 1))
        manager.max_daily_loss_pct = float(data.get("max_daily_loss_pct", 5.0))
        manager.max_gross_exposure_pct = float(data.get("max_gross_exposure_pct", 150.0))
        manager.day_reference = int(data.get("day_reference", -1))
        manager.day_start_value = float(data.get("day_start_value", 0.0))
        return manager
