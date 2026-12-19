from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from trading_game.application.game import Game


@dataclass(frozen=True, slots=True)
class UpgradeDefinition:
    id: str
    title: str
    branch: str
    tier: int
    price: float
    day: int
    prerequisite: str | None
    description: str
    effect: str
    min_trades: int = 0
    choice_group: str | None = None
    modifiers: tuple[tuple[str, float], ...] = ()


CENTER = (
    UpgradeDefinition("C0", "The First Ledger", "Center", 0, 2_000, 55, None,
                      "Discover long-term progression after learning the market.",
                      "Opens the General branch and the specialization portal.", 10,
                      modifiers=(("unlock_tree", 1.0),)),
)

GENERAL = (
    UpgradeDefinition("C1", "Risk Dashboard", "General", 1, 1_000, 85, "C0",
                      "Create a formal risk and performance desk.",
                      "Shows complete organization modifiers, exposure and liquidity planning.", 12,
                      modifiers=(("unlock_planning", 1.0),)),
    UpgradeDefinition("C2", "Negotiated Account", "General", 2, 2_500, 105, "C1",
                      "Negotiate better terms with your broker.",
                      "Trading fees reduced by 5%.", 16,
                      modifiers=(("fee_multiplier", .95),)),
    UpgradeDefinition("C3", "Organized Treasury", "General", 3, 6_000, 125, "C2",
                      "Structure cash reserves and prepare future optional savings automation.",
                      "Savings yield increased by 0.20 percentage point.", 20,
                      modifiers=(("savings_rate_bonus", .002),)),
    UpgradeDefinition("C4", "Credit Line", "General", 4, 15_000, 150, "C3",
                      "Secure a substantially larger emergency credit line.",
                      "Loan limit increased by $10,000.", 25,
                      modifiers=(("loan_bonus", 10_000),)),
    UpgradeDefinition("C5", "Execution Office", "General", 5, 35_000, 200, "C4",
                      "Improve execution preparation and market discipline.",
                      "Base slippage reduced by 5%.", 25,
                      modifiers=(("slippage_multiplier", .95),)),
    UpgradeDefinition("C6", "Central Holding", "General", 6, 60_000, 250, "C5",
                      "Coordinate the universal functions of the organization without granting a specialist power.",
                      "Fees and slippage reduced by another 5%, loan limit increased by $10,000 and savings yield by 0.20 point.", 40,
                      modifiers=(("fee_multiplier", .95), ("slippage_multiplier", .95),
                                 ("loan_bonus", 10_000), ("savings_rate_bonus", .002))),
)

# Backwards-compatible aggregate used by compact rival views and save tests.
TRUNK = CENTER + GENERAL


def _branch(
    branch: str,
    prefix: str,
    entries: tuple[tuple[str, str, str, tuple[tuple[str, float], ...]], ...],
):
    prices = (25_000, 40_000, 62_500, 100_000, 175_000, 225_000, 300_000)
    days = (200, 225, 250, 325, 425, 475, 550)
    trades = (30, 40, 55, 75, 100, 130, 170)
    nodes = []
    previous = "C0"
    for tier, ((title, description, effect, modifiers), price, day, min_trades) in enumerate(
        zip(entries, prices, days, trades), start=1
    ):
        node_id = f"{prefix}{tier}"
        nodes.append(UpgradeDefinition(
            node_id, title, branch, tier, price, day, previous,
            description, effect, min_trades, modifiers=modifiers,
        ))
        previous = node_id
    return tuple(nodes)


MARKET_MAKER = _branch("Market Maker", "MM", (
    ("Liquidity Lens", "Measure liquidity before committing capital.", "Slippage reduced by 5%.", (("slippage_multiplier", .95),)),
    ("Inventory Bands", "Formalize inventory limits across positions.", "Loan limit increased by $5,000.", (("loan_bonus", 5_000),)),
    ("Passive Desk", "Build a disciplined execution desk.", "Trading fees reduced by another 5%.", (("fee_multiplier", .95),)),
    ("Maker Rebate", "Earn stronger institutional brokerage terms.", "Trading fees reduced by another 10%.", (("fee_multiplier", .90),)),
    ("Two-Sided Quote", "Manage both sides of volatile markets.", "Slippage reduced by another 10%.", (("slippage_multiplier", .90),)),
    ("Smart Inventory", "Optimize capital tied up in inventory.", "Loan limit increased by $20,000.", (("loan_bonus", 20_000),)),
    ("Exchange Seat", "Operate as a major source of market liquidity.", "Fees and slippage reduced by another 20%.", (("fee_multiplier", .80), ("slippage_multiplier", .80))),
))

TRADER_PRO = _branch("Trader Pro", "TP", (
    ("Technical Analysis Station", "Read price action through moving averages, RSI, Bollinger bands, momentum, volatility, support and resistance.", "Unlocks a layered technical-analysis workspace and a daily opportunity scanner.", (("technical_analysis", 1.0),)),
    ("Protective Orders", "Attach explicit exit rules instead of watching every market tick.", "Unlocks stop-loss, take-profit and linked OCO protection orders.", (("protective_orders", 1.0),)),
    ("Short Selling Desk", "Borrow assets to express a bearish view while controlling recall and financing risk.", "Unlocks short selling, covering and daily borrow costs.", (("short_selling", 1.0),)),
    ("Margin Account", "Use measured leverage backed by portfolio equity and maintenance controls.", "Unlocks up to 1.5x gross exposure, financing costs and margin liquidation.", (("margin_account", 1.0), ("margin_multiplier", 1.5))),
    ("Advanced Orders", "Prepare conditional entries and dynamic exits without automating the whole strategy.", "Unlocks limit entries, trailing stops, duration and split-order preparation.", (("advanced_orders", 1.0),)),
    ("Algorithm Laboratory", "Build repeatable strategies from a safe market-specific rule language.", "Unlocks one sandboxed algorithm with budget, order and loss limits plus a kill switch.", (("algorithm_lab", 1.0),)),
    ("Quantitative Infrastructure", "Validate and supervise several systematic strategies as one controlled operation.", "Unlocks seen-history backtests, paper trading, three algorithms and global risk limits.", (("quant_infrastructure", 1.0),)),
))

BUSINESS = _branch("Business", "B", (
    ("Counterparty Radar", "Map counterparties and financing options.", "Loan limit increased by $5,000.", (("loan_bonus", 5_000),)),
    ("Negotiation Desk", "Negotiate recurring banking costs.", "Trading fees reduced by 5%.", (("fee_multiplier", .95),)),
    ("Contract Office", "Build the legal base for future contracts.", "Savings yield increased by 0.20 point.", (("savings_rate_bonus", .002),)),
    ("Collateral Optimizer", "Use the balance sheet more efficiently.", "Loan limit increased by $20,000.", (("loan_bonus", 20_000),)),
    ("Strategic Stakes", "Develop durable ownership positions.", "Savings yield increased by another 0.30 point.", (("savings_rate_bonus", .003),)),
    ("Acquisition Vehicle", "Create a structure for large acquisitions.", "Loan limit increased by $50,000.", (("loan_bonus", 50_000),)),
    ("Holding Company", "Coordinate a diversified financial group.", "Fees reduced by 15% and savings yield gains 0.50 point.", (("fee_multiplier", .85), ("savings_rate_bonus", .005))),
))

JOURNALIST = _branch("Journalist", "J", (
    ("News Analysis Desk", "Decode public information without pretending to predict the Brownian move.", "Shows exact news drift, volatility, remaining duration and cumulative theoretical effect.", (("news_analysis", 1.0),)),
    ("Source Network", "Receive fallible private leads before some public announcements.", "Unlocks one-day-ahead rumors with visible source reliability.", (("source_network", 1.0),)),
    ("Verification Cell", "Cross-check a source before risking capital on its claim.", "Unlocks credibility reports with a five-day cooldown.", (("verification_cell", 1.0),)),
    ("Investigation Unit", "Commission targeted research rather than waiting for a lead.", "Unlocks $3,000 investigations lasting 3–4 days, scanning the following seven days with a ten-day cooldown.", (("investigation_unit", 1.0),)),
    ("Editorial Desk", "Publish research or accept paid requests while managing conflicts of interest.", "Unlocks market articles, rival commissions, reputation, disclosure and backlash risk.", (("editorial_desk", 1.0),)),
    ("Sector Intelligence", "Trace the secondary economic consequences of a headline.", "Reveals scheduled spillovers across related assets before they become public.", (("sector_intelligence", 1.0),)),
    ("Global News Agency", "Control whether valuable information is kept, sold or released publicly.", "Unlocks information exclusivity, private sales to rivals and public distribution.", (("global_news_agency", 1.0),)),
))

UPGRADES = CENTER + GENERAL + MARKET_MAKER + TRADER_PRO + BUSINESS + JOURNALIST
UPGRADE_BY_ID = {node.id: node for node in UPGRADES}
BRANCHES = ("Market Maker", "Trader Pro", "Business", "Journalist")
BRANCH_NODES = {
    branch: tuple(node for node in UPGRADES if node.branch == branch)
    for branch in BRANCHES
}


class ProgressionManager:
    DISCOVERY_DAY = 55

    def __init__(
        self,
        purchased_days: dict[str, int] | None = None,
        specialization: str | None = None,
        specialization_day: int | None = None,
        last_purchase_day: int | None = None,
        discovery_announced: bool = False,
        ever_outranked_rival: bool = False,
        admin_mode: bool = False,
    ):
        self.purchased_days = {
            str(node_id): int(day)
            for node_id, day in (purchased_days or {}).items()
            if node_id in UPGRADE_BY_ID
        }
        self.specialization = specialization if specialization in BRANCHES else None
        self.specialization_day = (
            None if specialization_day is None else int(specialization_day)
        )
        self.last_purchase_day = (
            None if last_purchase_day is None else int(last_purchase_day)
        )
        self.discovery_announced = bool(discovery_announced)
        self.ever_outranked_rival = bool(ever_outranked_rival)
        self.admin_mode = bool(admin_mode)

    def enable_admin_mode(self, day: int = 0) -> None:
        """Unlock every node without charging cash, exclusively for named testers."""
        self.admin_mode = True
        self.discovery_announced = True
        self.specialization = "Trader Pro"
        self.specialization_day = int(day)
        self.purchased_days = {node.id: int(day) for node in UPGRADES}
        self.last_purchase_day = int(day)

    def observe(self, game: Game) -> bool:
        rows = game.opponents.leaderboard(
            game.market, game.portfolio, getattr(game, "player_name", "You")
        )
        player = next((row for row in rows if row["id"] == "player"), None)
        rivals = [row for row in rows if row["id"] != "player"]
        if player and any(player["value"] > rival["value"] + .01 for rival in rivals):
            self.ever_outranked_rival = True
        newly_discovered = (
            game.market.day >= self.DISCOVERY_DAY and not self.discovery_announced
        )
        if newly_discovered:
            self.discovery_announced = True
        return newly_discovered

    @staticmethod
    def _traded_asset_types(game: Game) -> set[str]:
        return {
            trade.ticker.split(":", 1)[0]
            for trade in game.portfolio.trades
            if ":" in trade.ticker
        }

    def status(self, game: Game, node_id: str) -> dict[str, Any]:
        node = UPGRADE_BY_ID[node_id]
        if self.admin_mode:
            return {"state": "purchased", "reasons": [], "node": node}
        reasons = []
        if node.id in self.purchased_days:
            return {"state": "purchased", "reasons": [], "node": node}
        if game.market.day < node.day:
            reasons.append(f"Reach day {node.day} ({game.market.day}/{node.day})")
        trades = len(game.portfolio.trades)
        if trades < node.min_trades:
            reasons.append(f"Complete {node.min_trades} market trades ({trades}/{node.min_trades})")
        if node.prerequisite and node.prerequisite not in self.purchased_days:
            reasons.append(f"Purchase {UPGRADE_BY_ID[node.prerequisite].title}")
        if node.id == "C0" and len(self._traded_asset_types(game)) < 2:
            reasons.append(
                f"Trade 2 asset classes ({len(self._traded_asset_types(game))}/2)"
            )
        if node.branch not in {"Center", "General"}:
            if self.specialization is None:
                reasons.append(f"Choose {node.branch} as your specialization")
            elif self.specialization != node.branch:
                reasons.append(f"Primary specialization is {self.specialization}")
            if node.tier == 1 and self.specialization_day is not None:
                branch_ready_day = self.specialization_day + 20
                if game.market.day < branch_ready_day:
                    reasons.append(f"Specialization setup until day {branch_ready_day}")
        cooldown = 10 if node.branch == "General" else (15 if node.tier <= 2 else 25)
        same_branch_purchase_days = [
            purchase_day
            for purchased_id, purchase_day in self.purchased_days.items()
            if UPGRADE_BY_ID[purchased_id].branch == node.branch
        ]
        last_branch_purchase = max(same_branch_purchase_days, default=None)
        if node.branch != "Center" and last_branch_purchase is not None:
            next_day = last_branch_purchase + cooldown
            if game.market.day < next_day:
                reasons.append(f"{node.branch} branch cooldown until day {next_day}")
        if game.portfolio.cash + 1e-9 < node.price:
            reasons.append(f"Need ${node.price:,.0f} cash")
        return {"state": "available" if not reasons else "locked", "reasons": reasons, "node": node}

    def choose_specialization(self, game: Game, branch: str) -> None:
        if branch not in BRANCHES:
            raise ValueError("Unknown specialization")
        if "C0" not in self.purchased_days:
            raise ValueError("Purchase The First Ledger first")
        if self.specialization is not None:
            raise ValueError("A primary specialization has already been chosen")
        self.specialization = branch
        self.specialization_day = int(game.market.day)

    def is_revealed(self, node_id: str) -> bool:
        """Expose only acquired nodes and the immediately reachable next step."""
        if self.admin_mode:
            return True
        node = UPGRADE_BY_ID[node_id]
        if node.id == "C0":
            return True
        if "C0" not in self.purchased_days:
            return False
        if node.branch == "General":
            return node.id in self.purchased_days or node.prerequisite in self.purchased_days
        if node.branch in BRANCHES:
            if self.specialization != node.branch:
                return False
            return node.id in self.purchased_days or node.prerequisite in self.purchased_days
        return False

    def purchase(self, game: Game, node_id: str) -> UpgradeDefinition:
        status = self.status(game, node_id)
        if status["state"] == "purchased":
            raise ValueError("This upgrade is already owned")
        if status["state"] != "available":
            raise ValueError("Upgrade locked:\n- " + "\n- ".join(status["reasons"]))
        node = status["node"]
        game.portfolio.cash = round(game.portfolio.cash - node.price, 2)
        self.purchased_days[node.id] = int(game.market.day)
        self.last_purchase_day = int(game.market.day)
        self.apply_effects(game)
        return node

    def reward_multiplier(self) -> float:
        return self.effect_values()["reward_multiplier"]

    def has_capability(self, capability: str) -> bool:
        return any(
            modifier == capability
            for node_id in self.purchased_days
            for modifier, _value in UPGRADE_BY_ID[node_id].modifiers
        )

    def effect_values(
        self,
        additional_node_id: str | None = None,
        excluded_node_id: str | None = None,
    ) -> dict[str, float]:
        purchased = set(self.purchased_days)
        if excluded_node_id:
            purchased.discard(excluded_node_id)
        if additional_node_id:
            purchased.add(additional_node_id)
        values = {
            "fee_rate": .001,
            "slippage_bps": 10.0,
            "loan_limit": 10_000.0,
            "savings_rate": .03,
            "reward_multiplier": 1.0,
        }
        for node_id in purchased:
            node = UPGRADE_BY_ID.get(node_id)
            if node is None:
                continue
            for modifier, amount in node.modifiers:
                if modifier == "fee_multiplier":
                    values["fee_rate"] *= amount
                elif modifier == "slippage_multiplier":
                    values["slippage_bps"] *= amount
                elif modifier == "loan_bonus":
                    values["loan_limit"] += amount
                elif modifier == "savings_rate_bonus":
                    values["savings_rate"] += amount
                elif modifier == "reward_bonus":
                    values["reward_multiplier"] += amount
        return values

    def apply_effects(self, game: Game) -> None:
        self.apply_to_portfolio(game.portfolio)

    def apply_to_portfolio(self, portfolio: Any) -> None:
        values = self.effect_values()
        portfolio.fee_rate = values["fee_rate"]
        portfolio.slippage_base_bps = values["slippage_bps"]
        portfolio.loan_limit = values["loan_limit"]
        portfolio.livret_rate_annual = values["savings_rate"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "purchased_days": dict(self.purchased_days),
            "specialization": self.specialization,
            "specialization_day": self.specialization_day,
            "last_purchase_day": self.last_purchase_day,
            "discovery_announced": self.discovery_announced,
            "ever_outranked_rival": self.ever_outranked_rival,
            "admin_mode": self.admin_mode,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ProgressionManager:
        if not isinstance(data, dict):
            return cls()
        return cls(
            data.get("purchased_days"), data.get("specialization"),
            data.get("specialization_day"), data.get("last_purchase_day"),
            data.get("discovery_announced", False),
            data.get("ever_outranked_rival", False),
            data.get("admin_mode", False),
        )
