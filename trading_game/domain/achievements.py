from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from trading_game.application.game import Game


@dataclass(frozen=True, slots=True)
class AchievementDefinition:
    id: str
    title: str
    description: str
    category: str
    metric: str
    target: float
    points: int


@dataclass(frozen=True, slots=True)
class AchievementStatus:
    definition: AchievementDefinition
    value: float
    unlocked_day: int | None

    @property
    def unlocked(self) -> bool:
        return self.unlocked_day is not None

    @property
    def percent(self) -> float:
        if self.definition.target <= 0:
            return 100.0
        return min(100.0, max(0.0, self.value / self.definition.target * 100.0))


ACHIEVEMENTS = (
    # Trading
    AchievementDefinition("first_buy", "First Step", "Complete your first purchase.", "Trading", "buy_count", 1, 10),
    AchievementDefinition("first_sell", "Closing Bell", "Complete your first sale.", "Trading", "sell_count", 1, 10),
    AchievementDefinition("trades_10", "Active Trader", "Complete 10 transactions.", "Trading", "trade_count", 10, 15),
    AchievementDefinition("trades_50", "Market Regular", "Complete 50 transactions.", "Trading", "trade_count", 50, 25),
    AchievementDefinition("trades_100", "Trading Veteran", "Complete 100 transactions.", "Trading", "trade_count", 100, 40),
    AchievementDefinition("trades_250", "Trading Legend", "Complete 250 transactions.", "Trading", "trade_count", 250, 70),
    AchievementDefinition("notional_10k", "Five Figures", "Trade $10,000 in cumulative value.", "Trading", "trade_notional", 10_000, 15),
    AchievementDefinition("notional_100k", "Heavy Volume", "Trade $100,000 in cumulative value.", "Trading", "trade_notional", 100_000, 30),
    AchievementDefinition("notional_1m", "Market Mover", "Trade $1,000,000 in cumulative value.", "Trading", "trade_notional", 1_000_000, 50),
    AchievementDefinition("order_10k", "Bold Order", "Execute a single order worth $10,000.", "Trading", "biggest_trade", 10_000, 20),
    AchievementDefinition("order_100k", "Whale Order", "Execute a single order worth $100,000.", "Trading", "biggest_trade", 100_000, 40),

    # Diversification
    AchievementDefinition("positions_3", "Small Basket", "Hold 3 positions at the same time.", "Diversification", "position_count", 3, 10),
    AchievementDefinition("positions_5", "Diversified", "Hold 5 positions at the same time.", "Diversification", "position_count", 5, 20),
    AchievementDefinition("positions_10", "Wide Portfolio", "Hold 10 positions at the same time.", "Diversification", "position_count", 10, 35),
    AchievementDefinition("types_2", "Two Worlds", "Hold assets from 2 different categories.", "Diversification", "asset_type_count", 2, 10),
    AchievementDefinition("types_3", "Cross-Market", "Hold assets from 3 different categories.", "Diversification", "asset_type_count", 3, 20),
    AchievementDefinition("types_5", "Full Spectrum", "Hold assets from every category.", "Diversification", "asset_type_count", 5, 40),
    AchievementDefinition("symbols_10", "Explorer", "Trade 10 different assets.", "Diversification", "unique_assets_traded", 10, 20),
    AchievementDefinition("symbols_25", "Market Cartographer", "Trade 25 different assets.", "Diversification", "unique_assets_traded", 25, 40),

    # Performance
    AchievementDefinition("profit_100", "In the Green", "Reach $100 in total profit.", "Performance", "profit", 100, 10),
    AchievementDefinition("profit_1k", "Four-Figure Profit", "Reach $1,000 in total profit.", "Performance", "profit", 1_000, 20),
    AchievementDefinition("profit_10k", "Profit Engine", "Reach $10,000 in total profit.", "Performance", "profit", 10_000, 40),
    AchievementDefinition("return_5", "Momentum", "Reach a total return of 5%.", "Performance", "return_pct", 5, 10),
    AchievementDefinition("return_10", "Double Digits", "Reach a total return of 10%.", "Performance", "return_pct", 10, 20),
    AchievementDefinition("return_25", "Outstanding Return", "Reach a total return of 25%.", "Performance", "return_pct", 25, 35),
    AchievementDefinition("return_50", "Market Master", "Reach a total return of 50%.", "Performance", "return_pct", 50, 50),
    AchievementDefinition("winning_3", "Green Trio", "Hold 3 profitable positions at once.", "Performance", "winning_positions", 3, 15),
    AchievementDefinition("winning_5", "Winning Team", "Hold 5 profitable positions at once.", "Performance", "winning_positions", 5, 30),

    # Progression
    AchievementDefinition("day_7", "One Week", "Reach day 7.", "Progression", "day", 7, 10),
    AchievementDefinition("day_30", "One Month", "Reach day 30.", "Progression", "day", 30, 20),
    AchievementDefinition("day_100", "Long-Term Mindset", "Reach day 100.", "Progression", "day", 100, 35),
    AchievementDefinition("day_365", "Market Year", "Reach day 365.", "Progression", "day", 365, 60),
    AchievementDefinition("hold_7", "Patient Investor", "Hold one current position for 7 days.", "Progression", "holding_days", 7, 15),
    AchievementDefinition("hold_30", "Diamond Hands", "Hold one current position for 30 days.", "Progression", "holding_days", 30, 35),
    AchievementDefinition("owner_001", "A Piece of the Market", "Own 0.01% of one asset.", "Progression", "max_ownership", 0.01, 15),
    AchievementDefinition("owner_01", "Meaningful Stake", "Own 0.1% of one asset.", "Progression", "max_ownership", 0.1, 25),
    AchievementDefinition("owner_1", "Major Holder", "Own 1% of one asset.", "Progression", "max_ownership", 1, 40),
    AchievementDefinition("owner_10", "Market Titan", "Own 10% of one asset.", "Progression", "max_ownership", 10, 70),

    # Finance
    AchievementDefinition("savings_1k", "Safety Cushion", "Deposit $1,000 in the savings account.", "Finance", "savings", 1_000, 15),
    AchievementDefinition("savings_10k", "Rainy Day Fund", "Grow savings to $10,000.", "Finance", "savings", 10_000, 30),
    AchievementDefinition("first_loan", "Borrowed Time", "Use at least $1 of credit.", "Finance", "loan", 1, 10),
    AchievementDefinition("fees_100", "Cost of Business", "Pay $100 in cumulative fees.", "Finance", "fees", 100, 15),
    AchievementDefinition("fees_1k", "Premium Client", "Pay $1,000 in cumulative fees.", "Finance", "fees", 1_000, 30),
    AchievementDefinition("slippage_100", "Moving the Price", "Accumulate $100 of slippage.", "Finance", "slippage", 100, 20),
    AchievementDefinition("slippage_1k", "Liquidity Taker", "Accumulate $1,000 of slippage.", "Finance", "slippage", 1_000, 40),
)


ACHIEVEMENT_CATEGORIES = ("Trading", "Diversification", "Performance", "Progression", "Finance")


class AchievementTracker:
    def __init__(self, unlocked_days: dict[str, int] | None = None):
        valid_ids = {definition.id for definition in ACHIEVEMENTS}
        self.unlocked_days = {
            str(achievement_id): int(day)
            for achievement_id, day in (unlocked_days or {}).items()
            if achievement_id in valid_ids
        }
        self._pending_unlock_ids: list[str] = []

    def evaluate(self, game: Game) -> list[AchievementDefinition]:
        metrics = achievement_metrics(game)
        newly_unlocked = []
        for definition in ACHIEVEMENTS:
            if definition.id in self.unlocked_days:
                continue
            if metrics.get(definition.metric, 0.0) >= definition.target:
                self.unlocked_days[definition.id] = int(game.market.day)
                self._pending_unlock_ids.append(definition.id)
                newly_unlocked.append(definition)
        return newly_unlocked

    def drain_newly_unlocked(self) -> list[AchievementDefinition]:
        definitions = {definition.id: definition for definition in ACHIEVEMENTS}
        pending = [
            definitions[achievement_id]
            for achievement_id in self._pending_unlock_ids
            if achievement_id in definitions
        ]
        self._pending_unlock_ids.clear()
        return pending

    def statuses(self, game: Game) -> list[AchievementStatus]:
        metrics = achievement_metrics(game)
        statuses = []
        for definition in ACHIEVEMENTS:
            unlocked_day = self.unlocked_days.get(definition.id)
            value = float(metrics.get(definition.metric, 0.0))
            if unlocked_day is not None:
                value = max(value, definition.target)
            statuses.append(AchievementStatus(definition, value, unlocked_day))
        return statuses

    def to_dict(self) -> dict[str, Any]:
        return {"unlocked_days": dict(self.unlocked_days)}

    @classmethod
    def from_dict(cls, data: Any) -> AchievementTracker:
        if not isinstance(data, dict):
            return cls()
        unlocked_days = data.get("unlocked_days", {})
        return cls(unlocked_days if isinstance(unlocked_days, dict) else {})


def achievement_metrics(game: Game) -> dict[str, float]:
    portfolio = game.portfolio
    trades = portfolio.trades
    buy_trades = [trade for trade in trades if trade.side.upper() == "BUY"]
    sell_trades = [trade for trade in trades if trade.side.upper() == "SELL"]
    stats = portfolio.stats(game.market)
    ownership_values = []
    winning_positions = 0
    held_types = set()
    current_symbols = set()
    for ticker, (asset_type, quantity) in portfolio.positions.items():
        held_types.add(asset_type)
        current_symbols.add(f"{asset_type}:{ticker}")
        asset = game.market.assets[asset_type][ticker]
        ownership = asset.ownership_percent(quantity)
        if ownership is not None:
            ownership_values.append(ownership)
        average = portfolio.avg_buy_price.get(ticker, asset.price)
        if asset.price > average:
            winning_positions += 1

    open_quantities = {}
    open_since = {}
    for trade in trades:
        symbol = trade.ticker
        quantity = open_quantities.get(symbol, 0)
        if trade.side.upper() == "BUY":
            if quantity <= 0:
                open_since[symbol] = trade.day
            open_quantities[symbol] = quantity + trade.qty
        else:
            remaining = quantity - trade.qty
            if remaining > 0:
                open_quantities[symbol] = remaining
            else:
                open_quantities.pop(symbol, None)
                open_since.pop(symbol, None)
    holding_days = max(
        (
            game.market.day - open_since[symbol]
            for symbol in current_symbols
            if symbol in open_since
        ),
        default=0,
    )
    notionals = [abs(trade.qty * trade.price) for trade in trades]
    return {
        "buy_count": float(len(buy_trades)),
        "sell_count": float(len(sell_trades)),
        "trade_count": float(len(trades)),
        "trade_notional": float(sum(notionals)),
        "biggest_trade": float(max(notionals, default=0.0)),
        "unique_assets_traded": float(len({trade.ticker for trade in trades})),
        "position_count": float(len(portfolio.positions)),
        "asset_type_count": float(len(held_types)),
        "winning_positions": float(winning_positions),
        "profit": max(0.0, float(stats["total_value"]) - portfolio.start_value),
        "return_pct": max(0.0, float(stats["return_pct"])),
        "portfolio_value": float(stats["total_value"]),
        "day": float(game.market.day),
        "holding_days": float(max(0, holding_days)),
        "max_ownership": float(max(ownership_values, default=0.0)),
        "savings": float(portfolio.livret_a),
        "loan": float(portfolio.loan_balance),
        "fees": float(portfolio.total_fees_paid),
        "slippage": float(portfolio.total_slippage_paid),
    }
