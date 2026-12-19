from __future__ import annotations

from collections.abc import Callable, Sequence
import math
from typing import Any, Protocol

from trading_game.config import DEFAULT_START_CASH
from trading_game.domain.achievements import AchievementTracker
from trading_game.domain.brain_teasers import BrainTeaserManager
from trading_game.domain.casino import Casino, CasinoOutcome
from trading_game.domain.journalism import JournalismManager
from trading_game.domain.market import Market
from trading_game.domain.models import NewsEffect
from trading_game.domain.opponents import OpponentManager
from trading_game.domain.portfolio import Portfolio
from trading_game.domain.progression import ProgressionManager
from trading_game.domain.recovery import RecoveryArcade
from trading_game.domain.supply import available_quantity, held_quantity, validate_global_supply
from trading_game.domain.technical_analysis import TechnicalAnalysisService
from trading_game.domain.trader import TraderManager


ADMIN_PLAYER_NAMES = frozenset({"bk", "freeze"})


class SaveGameStore(Protocol):
    def exists(self) -> bool: ...
    def save(self, game: "Game", metadata: dict[str, Any] | None = None) -> None: ...
    def load(self, game: "Game") -> dict[str, Any]: ...


class Game:
    """Application service coordinating the market and one portfolio."""

    def __init__(
        self,
        market: Market,
        start_cash: float = DEFAULT_START_CASH,
        market_factory: Callable[[int | None], Market] | None = None,
        seed: int | None = None,
        save_store: SaveGameStore | None = None,
        player_name: str = "Player",
    ):
        self.seed = seed
        self.player_name = self._clean_player_name(player_name)
        self.admin_mode = self.player_name.casefold() in ADMIN_PLAYER_NAMES
        self.market = market
        self.portfolio = Portfolio(start_cash)
        self.opponents = OpponentManager(start_cash, self._opponent_seed(seed))
        self.casino = Casino(self._casino_seed(seed))
        self.brain_teasers = BrainTeaserManager(self._brain_teaser_seed(seed))
        self.progression = ProgressionManager()
        self.journalism = JournalismManager(self._journalism_seed(seed))
        if self.admin_mode:
            self.progression.enable_admin_mode(self.market.day)
            self.progression.apply_effects(self)
        self.recovery = RecoveryArcade(self._recovery_seed(seed))
        self.trader = TraderManager()
        self.opponents.observe(market)
        self.achievements = AchievementTracker()
        self.market_factory = market_factory
        self.save_store = save_store
        self.auto_portfolio = True
        self._commands = {
            "BUY": self.cmd_buy, "SELL": self.cmd_sell, "QUOTE": self.cmd_quote,
            "POS": self.cmd_pos, "PORT": self.cmd_portfolio,
            "PORTFOLIO": self.cmd_portfolio, "LOG": self.cmd_log,
            "STATS": self.cmd_stats, "NEXT": self.cmd_next,
            "SEED": self.cmd_seed, "SAVE": self.cmd_save,
            "LOAD": self.cmd_load, "HELP": lambda _: self.help(),
        }

    def reset_game(self, start_cash: float = DEFAULT_START_CASH) -> None:
        if self.market_factory:
            self.market = self.market_factory(self.seed)
        self.portfolio = Portfolio(start_cash)
        self.opponents = OpponentManager(start_cash, self._opponent_seed(self.seed))
        self.casino = Casino(self._casino_seed(self.seed))
        self.brain_teasers = BrainTeaserManager(self._brain_teaser_seed(self.seed))
        self.progression = ProgressionManager()
        self.journalism = JournalismManager(self._journalism_seed(self.seed))
        if self.admin_mode:
            self.progression.enable_admin_mode(self.market.day)
            self.progression.apply_effects(self)
        self.recovery = RecoveryArcade(self._recovery_seed(self.seed))
        self.trader = TraderManager()
        self.opponents.observe(self.market)
        self.achievements = AchievementTracker()

    def configure_starting_cash(self, start_cash: float) -> None:
        """Start all competitors from the same clean financial position."""
        self.portfolio = Portfolio(start_cash)
        self.opponents = OpponentManager(start_cash, self._opponent_seed(self.seed))
        self.casino = Casino(self._casino_seed(self.seed))
        self.brain_teasers = BrainTeaserManager(self._brain_teaser_seed(self.seed))
        self.progression = ProgressionManager()
        self.journalism = JournalismManager(self._journalism_seed(self.seed))
        if self.admin_mode:
            self.progression.enable_admin_mode(self.market.day)
            self.progression.apply_effects(self)
        self.recovery = RecoveryArcade(self._recovery_seed(self.seed))
        self.trader = TraderManager()
        self.opponents.observe(self.market)
        self.achievements = AchievementTracker()

    @staticmethod
    def _clean_player_name(name: str) -> str:
        cleaned = " ".join(str(name or "").split())
        return cleaned[:24] or "Player"

    def set_player_name(self, name: str) -> None:
        self.player_name = self._clean_player_name(name)
        self.admin_mode = self.player_name.casefold() in ADMIN_PLAYER_NAMES
        if self.admin_mode:
            self.progression.enable_admin_mode(self.market.day)
        else:
            self.progression.admin_mode = False
        self.progression.apply_effects(self)

    def technical_report(self, asset_type: str, ticker: str) -> dict[str, Any]:
        if not self.progression.has_capability("technical_analysis"):
            raise ValueError("Purchase Technical Analysis Station first")
        symbol = f"{asset_type}:{ticker}"
        history = self.market.price_history.get(symbol, [])
        return TechnicalAnalysisService.analyze(symbol, history).as_dict()

    def technical_scan(self, limit: int = 5) -> list[dict[str, Any]]:
        if not self.progression.has_capability("technical_analysis"):
            raise ValueError("Purchase Technical Analysis Station first")
        return [report.as_dict() for report in TechnicalAnalysisService.scan(
            self.market.price_history, limit
        )]

    def short_player_position(self, asset_type: str, ticker: str, qty: int) -> dict:
        if not self.progression.has_capability("short_selling"):
            raise ValueError("Purchase Short Selling Desk first")
        result = self.portfolio.short(
            self.market, ticker, asset_type, qty,
            available_units=self.available_units(asset_type, ticker),
        )
        self.validate_global_supply()
        self.achievements.evaluate(self)
        return result

    def cover_player_position(self, asset_type: str, ticker: str, qty: int) -> dict:
        if not self.progression.has_capability("short_selling"):
            raise ValueError("Purchase Short Selling Desk first")
        result = self.portfolio.cover(self.market, ticker, asset_type, qty)
        self.achievements.evaluate(self)
        return result

    def margin_buy_player(self, asset_type: str, ticker: str, qty: int) -> dict:
        if not self.progression.has_capability("margin_account"):
            raise ValueError("Purchase Margin Account first")
        result = self.portfolio.margin_buy(
            self.market, ticker, asset_type, qty,
            available_units=self.available_units(asset_type, ticker),
            multiplier=1.5,
        )
        self.validate_global_supply()
        self.achievements.evaluate(self)
        return result

    def margin_status(self) -> dict[str, float]:
        equity = float(self.portfolio.value(self.market))
        exposure = float(self.portfolio.gross_exposure(self.market))
        return {
            "equity": equity,
            "gross_exposure": exposure,
            "leverage": 0.0 if equity <= 0 else exposure / equity,
            "margin_debt": self.portfolio.margin_debt,
            "maintenance_ratio": 1.0 if exposure <= 0 else equity / exposure,
            "exposure_room": max(0.0, equity * 1.5 - exposure),
        }

    def _enforce_margin_maintenance(self) -> list[str]:
        events = []
        while self.portfolio.margin_debt > 0:
            status = self.margin_status()
            if status["gross_exposure"] <= 0 or status["maintenance_ratio"] >= .25:
                break
            if not self.portfolio.positions:
                break
            ticker, (asset_type, qty) = max(
                self.portfolio.positions.items(),
                key=lambda item: item[1][1] * self.market.quote(item[1][0], item[0]),
            )
            sell_qty = max(1, min(qty, math.ceil(qty * .25)))
            self.portfolio.sell(self.market, ticker, asset_type, sell_qty)
            repayment = min(self.portfolio.cash, self.portfolio.margin_debt)
            if repayment > 0:
                self.portfolio.repay_margin(repayment)
            message = f"MARGIN LIQUIDATION — sold {sell_qty:,} {asset_type}:{ticker}"
            self.trader._record(self.market.day, message)
            events.append(message)
        return events

    def banner(self) -> None:
        stats = self.portfolio.stats(self.market)
        positions = ", ".join(
            f"{kind}:{ticker}:{qty}"
            for ticker, (kind, qty) in self.portfolio.positions.items()
        ) or "none"
        print("\n=== TRADING GAME ===")
        print(
            f"Day: {stats['day']} | Cash: {stats['cash']:,.2f} | "
            f"Value: {stats['total_value']:,.2f} | PnL: {stats['pnl']:.2f} "
            f"({stats['return_pct']:.2f}%) | Positions: {positions}"
        )

    @staticmethod
    def help() -> None:
        print("""Commands:
  BUY <TYPE> <TICKER> <QTY>       buy at the current price
  SELL <TYPE> <TICKER> <QTY>      sell at the current price
  QUOTE [ALL | <TYPE> [TICKER]]   display prices
  POS | PORT                       display positions or portfolio
  LOG [N]                          display recent trades
  STATS                            display portfolio statistics
  NEXT                             advance one day
  SEED <int>                       restart the market with a seed
  SAVE | LOAD                      save or resume the current game
  HELP | QUIT                      help or exit""")

    def cmd_portfolio(self, _args=None) -> dict:
        stats = self.portfolio.stats(self.market)
        print(" | ".join(f"{key}: {value}" for key, value in stats.items()))
        self.cmd_pos()
        return stats

    def cmd_pos(self, _args=None) -> None:
        if not self.portfolio.positions:
            print("Positions: (none)")
        for ticker, (kind, qty) in self.portfolio.positions.items():
            price = self.market.quote(kind, ticker)
            print(f"{kind}:{ticker}: {qty} @ {price:.2f} = {qty * price:.2f}")
        print(f"Cash: {self.portfolio.cash:.2f}")

    def cmd_log(self, args: Sequence[str] | None = None) -> None:
        count = int(args[0]) if args else 10
        trades = self.portfolio.trades[-count:][::-1]
        if not trades:
            print("(no transactions)")
        for trade in trades:
            print(f"Day {trade.day}: {trade.side} {trade.qty} {trade.ticker} @ {trade.price:.2f}")

    def cmd_quote(self, args: Sequence[str] | None = None) -> dict[str, float]:
        if not args or args[0].upper() == "ALL":
            prices = self.market.snapshot()
        elif len(args) == 1:
            prices = self.market.snapshot(args[0])
        else:
            prices = {f"{args[0]}:{args[1].upper()}": self.market.quote(args[0], args[1].upper())}
        for symbol, price in prices.items():
            print(f"{symbol}: {price:.2f}")
        return prices

    def cmd_buy(self, args: Sequence[str]) -> dict:
        kind, ticker, qty = self._parse_order(args)
        result = self.portfolio.buy(
            self.market,
            ticker,
            kind,
            qty,
            available_units=self.available_units(kind, ticker),
        )
        self.opponents.react_to_player_trade(self.market, self.available_units)
        self.opponents.observe_progression_ranks(self.market, self.portfolio)
        self.achievements.evaluate(self)
        return result

    def cmd_sell(self, args: Sequence[str]) -> dict:
        kind, ticker, qty = self._parse_order(args)
        result = self.portfolio.sell(self.market, ticker, kind, qty)
        self.opponents.react_to_player_trade(self.market, self.available_units)
        self.opponents.observe_progression_ranks(self.market, self.portfolio)
        self.achievements.evaluate(self)
        return result

    def cmd_stats(self, _args=None) -> dict:
        stats = self.portfolio.stats(self.market)
        print(" | ".join(f"{key}: {value}" for key, value in stats.items()))
        return stats

    def cmd_next(self, _args=None):
        news = self.market.step()
        self.portfolio.accrue_daily()
        self.portfolio.accrue_trader_financing(self.market)
        if self.portfolio.loan_balance > 1:
            repayment = min(self.portfolio.cash, round(self.portfolio.loan_balance / 10, 2))
            if repayment > 0:
                self.portfolio.repay_loan(repayment)
        for opponent in self.opponents.opponents:
            opponent.portfolio.accrue_daily()
        self._enforce_margin_maintenance()
        self.trader.on_day(self)
        self.opponents.take_turn(self.market, self.available_units)
        self.opponents.resolve_side_activities(self.market)
        self.opponents.resolve_brain_teaser_milestone(self.market)
        self.opponents.manage_progression(self.market, self.portfolio)
        self.progression.observe(self)
        self.update_journalism()
        self.achievements.evaluate(self)
        self.banner()
        if news:
            print(f"\nNEWS day {self.market.day}: {news.title} ({news.type_asset}:{news.ticker})")
        return news

    def cmd_seed(self, args: Sequence[str]) -> None:
        if not args:
            raise ValueError("Usage: SEED <int>")
        seed = int(args[0])
        self.seed = seed
        if not self.market_factory:
            raise RuntimeError("This game has no market factory")
        self.market = self.market_factory(seed)
        self.opponents.seed = self._opponent_seed(seed)
        self.opponents.reset_observations(self.market)
        print(f"RNG seed set to {seed}")

    @staticmethod
    def _opponent_seed(seed: int | None) -> int | None:
        return None if seed is None else seed ^ 0x5F3759DF

    @staticmethod
    def _casino_seed(seed: int | None) -> int | None:
        return None if seed is None else seed ^ 0xC451A0

    @staticmethod
    def _brain_teaser_seed(seed: int | None) -> int | None:
        return None if seed is None else seed ^ 0xB2A17E

    @staticmethod
    def _journalism_seed(seed: int | None) -> int | None:
        return None if seed is None else seed ^ 0x70A7

    def update_journalism(self) -> list[dict[str, Any]]:
        self.journalism.update(
            self.market,
            source_network=self.progression.has_capability("source_network"),
            investigation_unit=self.progression.has_capability("investigation_unit"),
            editorial_desk=self.progression.has_capability("editorial_desk"),
            global_news_agency=self.progression.has_capability("global_news_agency"),
            opponents=self.opponents.opponents,
        )
        newly_paid = []
        for article in self.journalism.publications:
            if not article.get("resolution_applied") or article.get("revenue_applied"):
                continue
            revenue = max(0.0, float(article.get("editorial_revenue", 0.0)))
            self.portfolio.cash = round(self.portfolio.cash + revenue, 2)
            article["revenue_applied"] = True
            newly_paid.append(article)
        return newly_paid

    def verify_journalism_lead(self, lead_id: int) -> dict[str, Any]:
        if not self.progression.has_capability("verification_cell"):
            raise ValueError("Purchase Verification Cell first")
        return self.journalism.verify(lead_id, self.market.day)

    def start_journalism_investigation(self, target: str) -> dict[str, Any]:
        if not self.progression.has_capability("investigation_unit"):
            raise ValueError("Purchase Investigation Unit first")
        cost = self.journalism.INVESTIGATION_COST
        if self.portfolio.cash + 1e-9 < cost:
            raise ValueError(f"An investigation costs ${cost:,.0f}")
        investigation = self.journalism.start_investigation(self.market.day, target)
        self.portfolio.cash = round(self.portfolio.cash - cost, 2)
        return investigation

    def publish_journalism_article(
        self, asset_type: str, ticker: str, tone: str,
        disclosed: bool = True, commission_id: int | None = None,
    ) -> dict[str, Any]:
        if not self.progression.has_capability("editorial_desk"):
            raise ValueError("Purchase Editorial Desk first")
        if ticker not in self.market.assets.get(asset_type, {}):
            raise ValueError("Unknown article target")
        symbol = f"{asset_type}:{ticker}"
        requested = None
        if commission_id is not None:
            requested = next(
                (item for item in self.journalism.commissions if int(item["id"]) == int(commission_id)),
                None,
            )
            if requested is None or requested.get("status") != "offered":
                raise ValueError("This commission is no longer available")
            if requested["expires_day"] < self.market.day:
                raise ValueError("This commission has expired")
            if requested["symbol"] != symbol or requested["tone"] != tone:
                raise ValueError("The article must follow the selected commission")
        held = self.portfolio.positions.get(ticker)
        conflict = bool(
            (held and held[0] == asset_type and held[1] > 0)
            or requested is not None
        )
        article = self.journalism.prepare_article(
            self.market.day, symbol, tone, disclosed, conflict, commission_id
        )
        if requested is not None:
            opponent = next(
                item for item in self.opponents.opponents
                if item.id == requested["opponent_id"]
            )
            payment = min(float(requested["fee"]), opponent.portfolio.cash)
            opponent.portfolio.cash = round(opponent.portfolio.cash - payment, 2)
            self.portfolio.cash = round(self.portfolio.cash + payment, 2)
            requested["status"] = "completed"
            article["commission_fee"] = payment
            opponent.record(
                self.market.day,
                f"MEDIA COMMISSION — {symbol} — {tone} — ${payment:,.2f}",
                record_hold=True,
            )
        penalty = 5_000.0 if article["detected"] else 0.0
        if penalty:
            paid = min(self.portfolio.cash, penalty)
            self.portfolio.cash = round(self.portfolio.cash - paid, 2)
            article["regulatory_penalty"] = paid
        sign = 0.0 if tone == "neutral" else (1.0 if article["effective_tone"] == "positive" else -1.0)
        disclosure_factor = .72 if conflict and disclosed else 1.0
        duration = self.journalism.rng.randint(1, 3)
        target_move = self.journalism.estimated_article_move_pct()
        drift = sign * target_move / (duration + .75) * disclosure_factor
        effect = NewsEffect(
            ticker, self.market.assets[asset_type][ticker].name, asset_type,
            drift, 1.08 + abs(drift) * 80.0, duration,
            self.market.day + 1, duration,
            f"Published {tone} analysis of {ticker}", drift * .75,
            f"A{len(self.journalism.publications)}", False, "", "editorial",
        )
        self.market.schedule_editorial_effect(effect)
        return article

    def journalism_intelligence_valuation(
        self, item_type: str, item_id: int, opponent_id: str
    ) -> dict[str, Any]:
        if not self.progression.has_capability("global_news_agency"):
            raise ValueError("Purchase Global News Agency first")
        opponent = next(
            (item for item in self.opponents.opponents if item.id == opponent_id), None
        )
        if opponent is None:
            raise ValueError("Unknown rival")
        item = self.journalism.intelligence_item(item_type, item_id)
        if item.get("commercialized"):
            raise ValueError("This information has already been used")
        symbol = item.get("claimed_symbol") or item.get("symbol")
        direction = item.get("claimed_direction") or item.get("direction")
        if not symbol or direction not in {"positive", "negative"}:
            return {"interested": False, "reason": "The report has no actionable market signal"}
        asset_type, ticker = symbol.split(":", 1)
        if ticker not in self.market.assets.get(asset_type, {}):
            return {"interested": False, "reason": "The target asset is unavailable"}
        event_day = int(item.get("event_day", item.get("expected_day", self.market.day)))
        days_left = event_day - int(self.market.day)
        if days_left <= 1:
            return {
                "interested": False,
                "reason": "There is not enough time left to analyze and use the information",
            }
        quality = float(
            (item.get("verification") or {}).get(
                "credibility",
                item.get("confidence", float(item.get("source_reliability", .50)) * 100.0),
            )
        )
        price = float(self.market.quote(asset_type, ticker))
        long_position = opponent.portfolio.positions.get(ticker, (asset_type, 0))
        short_position = opponent.portfolio.short_positions.get(ticker, (asset_type, 0))
        long_exposure = price * long_position[1] if long_position[0] == asset_type else 0.0
        short_exposure = price * short_position[1] if short_position[0] == asset_type else 0.0
        if direction == "positive":
            planned_capital = min(
                opponent.portfolio.cash * .08,
                max(0.0, opponent.portfolio.value(self.market)) * .05,
            )
            actionable_capital = long_exposure + planned_capital
            objective = "support a long position or prepare an informed purchase"
        else:
            actionable_capital = long_exposure + short_exposure
            objective = "protect a long position or support an existing short"
        importance = str(item.get("importance", "moderate"))
        expected_move = {"limited": .005, "moderate": .012, "strong": .025}.get(
            importance, .010
        )
        time_factor = min(1.0, max(.35, days_left / 4.0))
        expected_benefit = actionable_capital * expected_move * quality / 100.0 * time_factor
        maximum_price = min(expected_benefit * .45, opponent.portfolio.cash * .02)
        return {
            "interested": maximum_price >= 25.0,
            "reason": (
                "The expected benefit is too small for this rival"
                if maximum_price < 25.0 else objective
            ),
            "opponent": opponent.name,
            "opponent_id": opponent.id,
            "information": item,
            "symbol": symbol,
            "direction": direction,
            "quality": round(quality, 2),
            "days_left": days_left,
            "actionable_capital": round(actionable_capital, 2),
            "expected_benefit": round(expected_benefit, 2),
            "maximum_price": round(maximum_price, 2),
        }

    def offer_journalism_intelligence(
        self, item_type: str, item_id: int, opponent_id: str, asking_price: float
    ) -> dict[str, Any]:
        valuation = self.journalism_intelligence_valuation(
            item_type, item_id, opponent_id
        )
        if not valuation.get("interested"):
            return {"status": "rejected", **valuation}
        asking_price = round(float(asking_price), 2)
        if not math.isfinite(asking_price) or asking_price <= 0:
            raise ValueError("Enter a positive asking price")
        maximum = float(valuation["maximum_price"])
        if asking_price <= maximum:
            return self._complete_journalism_intelligence_sale(
                item_type, item_id, valuation, asking_price
            )
        if asking_price <= maximum * 1.75:
            counter = round(maximum, 2)
            return {"status": "counter", "counter_offer": counter, **valuation}
        return {
            **valuation,
            "status": "rejected",
            "reason": "The asking price is too high relative to the expected benefit",
        }

    def accept_journalism_counteroffer(
        self, item_type: str, item_id: int, opponent_id: str, amount: float
    ) -> dict[str, Any]:
        valuation = self.journalism_intelligence_valuation(
            item_type, item_id, opponent_id
        )
        if not valuation.get("interested"):
            return {"status": "rejected", **valuation}
        expected_counter = round(float(valuation["maximum_price"]), 2)
        if abs(float(amount) - expected_counter) > .01:
            raise ValueError("This counter-offer is no longer valid")
        return self._complete_journalism_intelligence_sale(
            item_type, item_id, valuation, expected_counter
        )

    def _complete_journalism_intelligence_sale(
        self, item_type: str, item_id: int, valuation: dict[str, Any], payment: float
    ) -> dict[str, Any]:
        opponent = next(
            item for item in self.opponents.opponents
            if item.id == valuation["opponent_id"]
        )
        payment = round(min(float(payment), opponent.portfolio.cash), 2)
        opponent.portfolio.cash = round(opponent.portfolio.cash - payment, 2)
        self.portfolio.cash = round(self.portfolio.cash + payment, 2)
        self.journalism.mark_intelligence(
            item_type, item_id, f"sold:{opponent.id}"
        )
        opponent.record(
            self.market.day,
            f"BOUGHT PRIVATE INTELLIGENCE — ${payment:,.2f}",
            record_hold=True,
        )
        scheduled = self.opponents.queue_private_intelligence(
            opponent.id, self.market.day, valuation["symbol"],
            valuation["direction"], valuation["quality"],
            self.market.day + valuation["days_left"],
        )
        return {
            "status": "accepted", "payment": payment,
            "opponent": opponent.name, "information": valuation["information"],
            "rival_response": scheduled,
        }

    def keep_journalism_intelligence(self, item_type: str, item_id: int) -> dict[str, Any]:
        if not self.progression.has_capability("global_news_agency"):
            raise ValueError("Purchase Global News Agency first")
        return self.journalism.mark_intelligence(item_type, item_id, "kept")

    def release_journalism_intelligence(
        self, item_type: str, item_id: int
    ) -> dict[str, Any]:
        if not self.progression.has_capability("global_news_agency"):
            raise ValueError("Purchase Global News Agency first")
        item = self.journalism.intelligence_item(item_type, item_id)
        if item.get("commercialized"):
            raise ValueError("This information has already been used")
        symbol = item.get("claimed_symbol") or item.get("symbol")
        tone = item.get("claimed_direction") or item.get("direction")
        if not symbol or tone not in {"positive", "negative"}:
            raise ValueError("This report contains nothing publishable")
        asset_type, ticker = symbol.split(":", 1)
        article = self.publish_journalism_article(
            asset_type, ticker, tone, disclosed=True
        )
        self.journalism.mark_intelligence(item_type, item_id, "released")
        return article

    def cmd_save(
        self, _args: Sequence[str] | None = None, metadata: dict[str, Any] | None = None
    ) -> None:
        if not self.save_store:
            raise RuntimeError("Saving is not configured")
        self.save_store.save(self, metadata)

    def cmd_load(self, _args: Sequence[str] | None = None) -> dict[str, Any]:
        if not self.save_store or not self.save_store.exists():
            raise RuntimeError("No saved game found")
        return self.save_store.load(self)

    def has_saved_game(self) -> bool:
        return bool(self.save_store and self.save_store.exists())

    def brain_teaser_due(self) -> bool:
        return self.brain_teasers.is_due(self.market.day)

    def brain_teaser_reward_preview(self) -> dict[str, float]:
        rewards = self.brain_teasers.preview_rewards(self.portfolio.value(self.market))
        multiplier = self.progression.reward_multiplier()
        return {difficulty: round(value * multiplier, 2) for difficulty, value in rewards.items()}

    def start_brain_teaser(self, difficulty: str) -> dict:
        view = self.brain_teasers.start(
            difficulty,
            self.portfolio.value(self.market),
            self.market.day,
        )
        return self._with_progression_teaser_reward(view)

    def brain_teaser_active_view(self) -> dict:
        return self._with_progression_teaser_reward(
            self.brain_teasers.active_view()
        )

    def _with_progression_teaser_reward(self, view: dict) -> dict:
        adjusted = dict(view)
        adjusted["reward"] = round(
            float(view["reward"]) * self.progression.reward_multiplier(), 2
        )
        return adjusted

    def answer_brain_teaser(self, choice_index: int) -> dict:
        result = self.brain_teasers.answer(choice_index)
        reward = float(result.get("reward_paid", 0.0))
        if reward > 0:
            multiplier = self.progression.reward_multiplier()
            reward = round(reward * multiplier, 2)
            result["reward_paid"] = reward
            self.portfolio.cash = round(self.portfolio.cash + reward, 2)
            self.achievements.evaluate(self)
        return result

    def reveal_brain_teaser(self) -> dict:
        return self.brain_teasers.reveal()

    def skip_brain_teaser(self) -> dict:
        if self.brain_teasers.active is not None:
            return self.brain_teasers.skip_active()
        return self.brain_teasers.skip_due(self.market.day)

    def play_casino(self, game: str, wager: float, choice: str = "") -> CasinoOutcome:
        wager = self._valid_casino_wager(wager)
        self.start_casino_round(game, wager, choice)
        outcome = self.resolve_casino_round()
        return outcome

    def start_casino_round(
        self, game: str, wager: float, choice: str = ""
    ) -> CasinoOutcome:
        capital = self.portfolio.value(self.market)
        wager = self._valid_casino_wager(wager)
        outcome = self.casino.prepare(game, wager, choice)
        self.casino.reserve_daily_wager(
            self.market.day, wager, total_value=capital
        )
        self.portfolio.cash = round(self.portfolio.cash - wager, 2)
        return outcome

    def start_roulette_round(self, bets: list[dict]) -> CasinoOutcome:
        capital = self.portfolio.value(self.market)
        total = sum(float(bet.get("amount", 0)) for bet in bets)
        self._valid_casino_wager(total)
        outcome = self.casino.prepare_roulette(bets)
        self.casino.reserve_daily_wager(
            self.market.day, outcome.wager, total_value=capital
        )
        self.portfolio.cash = round(self.portfolio.cash - outcome.wager, 2)
        return outcome

    def resolve_casino_round(self) -> CasinoOutcome:
        outcome = self.casino.resolve_pending()
        self.portfolio.cash = round(self.portfolio.cash + outcome.payout, 2)
        self.achievements.evaluate(self)
        return outcome

    def start_blackjack(self, wager: float) -> dict:
        capital = self.portfolio.value(self.market)
        wager = self._valid_casino_wager(wager)
        self.portfolio.cash = round(self.portfolio.cash - wager, 2)
        try:
            state = self.casino.start_blackjack(wager)
            self.casino.reserve_daily_wager(
                self.market.day, wager, total_value=capital
            )
        except Exception:
            self.portfolio.cash = round(self.portfolio.cash + wager, 2)
            raise
        self._credit_blackjack_payout(state)
        return state

    def blackjack_hit(self) -> dict:
        state = self.casino.blackjack_hit()
        self._credit_blackjack_payout(state)
        return state

    def blackjack_stand(self) -> dict:
        state = self.casino.blackjack_stand()
        self._credit_blackjack_payout(state)
        return state

    def blackjack_double(self) -> dict:
        hand = self.casino.blackjack_hand
        if hand is None:
            raise ValueError("Deal a blackjack hand first")
        additional_wager = float(hand["wager"])
        capital = self.portfolio.value(self.market)
        self._valid_casino_wager(additional_wager, new_game=False)
        self.portfolio.cash = round(self.portfolio.cash - additional_wager, 2)
        try:
            state = self.casino.blackjack_double()
            self.casino.reserve_daily_wager(
                self.market.day, additional_wager, new_game=False,
                total_value=capital,
            )
        except Exception:
            self.portfolio.cash = round(self.portfolio.cash + additional_wager, 2)
            raise
        self._credit_blackjack_payout(state)
        return state

    def _credit_blackjack_payout(self, state: dict) -> None:
        if not state["active"] and float(state["payout"]) > 0:
            self.portfolio.cash = round(
                self.portfolio.cash + float(state["payout"]), 2
            )
        self.achievements.evaluate(self)

    def _valid_casino_wager(self, wager: float, new_game: bool = True) -> float:
        wager = round(float(wager), 2)
        if not math.isfinite(wager):
            raise ValueError("Casino wager must be a finite amount")
        if wager < 1.0:
            raise ValueError("Minimum casino wager is $1.00")
        if wager > self.portfolio.cash + 1e-9:
            raise ValueError("You don't have enough cash for this wager")
        self.casino.validate_daily_wager(
            self.market.day, wager, new_game=new_game,
            total_value=self.portfolio.value(self.market),
        )
        return wager

    def recovery_status(self) -> dict:
        value = self.portfolio.value(self.market)
        start = self.portfolio.start_value
        ratio = self.recovery.capital_ratio(value, start)
        return {
            "ratio": ratio,
            "multiplier": self.recovery.reward_multiplier(value, start),
            "per_game_cap": self.recovery.per_game_cap(value, start),
            "daily_cap": self.recovery.daily_cap(value, start),
            "remaining": self.recovery.remaining(self.market.day, value, start),
            "locked": False,
        }

    def award_recovery_game(self, game: str, base_reward: float, detail: str) -> float:
        value = self.portfolio.value(self.market)
        reward = self.recovery.award(
            self.market.day, value, self.portfolio.start_value,
            game, base_reward, detail,
        )
        self.portfolio.cash = round(self.portfolio.cash + reward, 2)
        self.achievements.evaluate(self)
        return reward

    @staticmethod
    def _recovery_seed(seed: int | None) -> int | None:
        return None if seed is None else int(seed) ^ 0xA8CADE

    def participant_portfolios(self) -> tuple[Portfolio, ...]:
        return (
            self.portfolio,
            *(opponent.portfolio for opponent in self.opponents.opponents),
        )

    def available_units(self, asset_type: str, ticker: str) -> int | None:
        return available_quantity(
            self.market, self.participant_portfolios(), asset_type, ticker
        )

    def change_total_quantity(
        self, asset_type: str, ticker: str, quantity_delta: float
    ) -> float:
        """Change economic supply without invalidating participant ownership."""
        asset = self.market.assets[asset_type][ticker]
        if asset.total_units is None:
            raise ValueError("This asset has no measurable total quantity")
        proposed = float(asset.total_units) + float(quantity_delta)
        held = held_quantity(
            self.participant_portfolios(), asset_type, ticker
        )
        if proposed + 1e-9 < held:
            raise ValueError(
                f"Total quantity cannot fall below the {held:,} units held or borrowed "
                "by market participants"
            )
        updated = self.market.change_total_quantity(
            asset_type, ticker, quantity_delta
        )
        self.validate_global_supply()
        return updated

    def preview_player_order(
        self, ticker: str, asset_type: str, qty: int, side: str
    ) -> dict:
        return self.portfolio.preview_order(
            self.market,
            ticker,
            asset_type,
            qty,
            side,
            available_units=(
                self.available_units(asset_type, ticker) if side.upper() == "BUY" else None
            ),
        )

    def max_player_buy_quantity(self, ticker: str, asset_type: str) -> int:
        return self.portfolio.max_buy_quantity(
            self.market,
            ticker,
            asset_type,
            available_units=self.available_units(asset_type, ticker),
        )

    def validate_global_supply(self) -> None:
        validate_global_supply(self.market, self.participant_portfolios())

    def _parse_order(self, args: Sequence[str]) -> tuple[str, str, int]:
        if len(args) != 3:
            raise ValueError("Format: <TYPE> <TICKER> <QTY>")
        kind, ticker, quantity = args[0], args[1].upper(), int(args[2])
        if kind not in self.market.assets:
            raise ValueError(f"Unknown type: {kind}")
        if ticker not in self.market.assets[kind]:
            raise ValueError(f"Unknown asset: ({kind}, {ticker})")
        if quantity <= 0:
            raise ValueError("QTY must be > 0")
        return kind, ticker, quantity

    def handle(self, line: str) -> bool:
        parts = line.strip().split()
        if not parts:
            return True
        command, args = parts[0].upper(), parts[1:]
        if command in {"QUIT", "EXIT"}:
            return False
        handler = self._commands.get(command)
        if handler is None:
            print("Unknown command. Type HELP.")
            return True
        try:
            handler(args)
            if command in {"BUY", "SELL", "NEXT", "SEED"} and self.save_store:
                self.cmd_save()
        except (ValueError, RuntimeError) as exc:
            print(f"Error: {exc}")
        return True

    def loop(self) -> None:
        print("Welcome! Type HELP for help.")
        self.banner()
        while self.handle(input("> ")):
            pass
        print("Goodbye!")
