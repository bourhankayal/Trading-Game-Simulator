from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from trading_game.domain.achievements import AchievementTracker
from trading_game.domain.brain_teasers import BrainTeaserManager
from trading_game.domain.casino import Casino
from trading_game.domain.journalism import JournalismManager
from trading_game.domain.market import Market
from trading_game.domain.models import Asset, NewsEffect, Trade
from trading_game.domain.opponents import OpponentManager
from trading_game.domain.portfolio import Portfolio
from trading_game.domain.progression import ProgressionManager
from trading_game.domain.recovery import RecoveryArcade
from trading_game.domain.supply import validate_global_supply
from trading_game.domain.trader import TraderManager

if TYPE_CHECKING:
    from trading_game.application.game import Game


SAVE_VERSION = 1
TICKER_ALIASES = {"^TNX": "SHY", "CT=F": "SB=F"}
SYMBOL_ALIASES = {"Bond:^TNX": "Bond:SHY", "Commodities:CT=F": "Commodities:SB=F"}


class SaveGameError(RuntimeError):
    """Raised when a save cannot be read or restored safely."""


class JsonSaveGameRepository:
    """Versioned and atomic JSON persistence for a complete game session."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.is_file()

    def save(self, game: Game, metadata: dict[str, Any] | None = None) -> None:
        try:
            validate_global_supply(game.market, game.participant_portfolios())
        except ValueError as exc:
            raise SaveGameError(f"Unable to save an invalid market supply: {exc}") from exc
        if metadata is None:
            metadata = self._existing_metadata()
        payload = {
            "version": SAVE_VERSION,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "game": {
                "seed": game.seed,
                "player_name": game.player_name,
                "auto_portfolio": game.auto_portfolio,
                "market": self._market_to_dict(game.market),
                "portfolio": self._portfolio_to_dict(game.portfolio),
                "opponents": self._opponents_to_dict(game.opponents),
                "casino": self._casino_to_dict(game.casino),
                "brain_teasers": game.brain_teasers.to_dict(),
                "achievements": game.achievements.to_dict(),
                "progression": game.progression.to_dict(),
                "recovery": self._recovery_to_dict(game.recovery),
                "trader": game.trader.to_dict(),
                "journalism": game.journalism.to_dict(),
            },
            "metadata": metadata,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f"{self.path.name}.tmp")
        encoded = json.dumps(payload, ensure_ascii=False, indent=2)
        try:
            temporary.write_text(encoded, encoding="utf-8")
            try:
                temporary.replace(self.path)
            except PermissionError:
                # OneDrive Files On-Demand can temporarily expose the existing
                # save as a reparse point that Windows refuses to replace. The
                # new payload is already complete and validated in `temporary`,
                # so overwrite the target without deleting its directory entry.
                self.path.write_text(encoded, encoding="utf-8")
                try:
                    temporary.unlink()
                except OSError:
                    pass
        except OSError as exc:
            raise SaveGameError(f"Unable to save the game: {exc}") from exc

    def delete(self) -> None:
        """Delete this save and any abandoned atomic-write temporary file."""
        try:
            if self.path.exists():
                self.path.unlink()
            temporary = self.path.with_name(f"{self.path.name}.tmp")
            if temporary.exists():
                temporary.unlink()
        except OSError as exc:
            raise SaveGameError(f"Unable to delete the saved game: {exc}") from exc

    def summary(self) -> dict[str, Any]:
        """Read the small amount of information needed by the save-slot menu."""
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload.get("version") != SAVE_VERSION:
                raise SaveGameError("Unsupported save version")
            state = payload["game"]
            market = state["market"]
            portfolio = state["portfolio"]
            prices = {
                (str(asset["type_asset"]), str(asset["ticker"])): float(asset["price"])
                for asset in market.get("assets", [])
            }
            long_value = sum(
                int(position[1]) * prices.get((str(position[0]), str(ticker)), 0.0)
                for ticker, position in portfolio.get("positions", {}).items()
            )
            short_value = sum(
                int(position[1]) * prices.get((str(position[0]), str(ticker)), 0.0)
                for ticker, position in portfolio.get("short_positions", {}).items()
            )
            total_value = (
                float(portfolio.get("cash", 0.0))
                + long_value
                + float(portfolio.get("short_collateral", 0.0))
                - short_value
                + float(portfolio.get("livret_a", 0.0))
                - float(portfolio.get("loan_balance", 0.0))
                - float(portfolio.get("margin_debt", 0.0))
            )
            saved_at = payload.get("saved_at")
            if not saved_at:
                saved_at = datetime.fromtimestamp(
                    self.path.stat().st_mtime, tz=timezone.utc
                ).isoformat()
            return {
                "player_name": str(state.get("player_name", "Player")),
                "day": int(market.get("day", 0)),
                "total_value": round(total_value, 2),
                "saved_at": str(saved_at),
            }
        except SaveGameError:
            raise
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise SaveGameError(f"Invalid or unreadable save: {exc}") from exc

    def _existing_metadata(self) -> dict[str, Any]:
        if not self.exists():
            return {}
        try:
            metadata = json.loads(self.path.read_text(encoding="utf-8")).get("metadata", {})
            return _migrate_metadata(metadata) if isinstance(metadata, dict) else {}
        except (OSError, AttributeError, json.JSONDecodeError):
            return {}

    def load(self, game: Game) -> dict[str, Any]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload.get("version") != SAVE_VERSION:
                raise SaveGameError("Unsupported save version")
            state = payload["game"]
            market = self._market_from_dict(
                state["market"], game.market.news_source, game.market
            )
            portfolio = self._portfolio_from_dict(state["portfolio"])
            opponents = self._opponents_from_dict(
                state.get("opponents"), portfolio.start_value, market, state.get("seed")
            )
            validate_global_supply(
                market,
                (portfolio, *(opponent.portfolio for opponent in opponents.opponents)),
            )
            casino = self._casino_from_dict(state.get("casino"), state.get("seed"))
            brain_teasers = BrainTeaserManager.from_dict(
                state.get("brain_teasers"), state.get("seed"), market.day
            )
            achievements = AchievementTracker.from_dict(state.get("achievements", {}))
            progression = ProgressionManager.from_dict(state.get("progression", {}))
            recovery = self._recovery_from_dict(state.get("recovery"), state.get("seed"))
            trader = TraderManager.from_dict(state.get("trader", {}))
            journalism = JournalismManager.from_dict(
                state.get("journalism"),
                None if state.get("seed") is None else int(state["seed"]) ^ 0x70A7,
            )
        except SaveGameError:
            raise
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise SaveGameError(f"Invalid or unreadable save: {exc}") from exc

        # Assign only after the entire file has been validated and reconstructed.
        game.seed = state.get("seed")
        loaded_player_name = state.get("player_name", "Player")
        game.auto_portfolio = bool(state.get("auto_portfolio", True))
        game.market = market
        game.portfolio = portfolio
        game.opponents = opponents
        game.casino = casino
        game.brain_teasers = brain_teasers
        game.achievements = achievements
        game.progression = progression
        game.recovery = recovery
        game.trader = trader
        game.journalism = journalism
        game.set_player_name(loaded_player_name)
        game.progression.apply_effects(game)
        metadata = payload.get("metadata", {})
        return _migrate_metadata(metadata if isinstance(metadata, dict) else {})

    @staticmethod
    def _market_to_dict(market: Market) -> dict[str, Any]:
        return {
            "day": market.day,
            "news_probability": market.news_probability,
            "rng_state": market.rng.getstate(),
            "assets": [
                asdict(asset)
                for assets in market.assets.values()
                for asset in assets.values()
            ],
            "active_news": [asdict(effect) for effect in market.active_news],
            "scheduled_news": {
                str(day): [asdict(effect) for effect in effects]
                for day, effects in market.scheduled_news.items()
            },
            "next_event_id": market._next_event_id,
            "price_history": market.price_history,
        }

    @staticmethod
    def _market_from_dict(
        data: dict[str, Any], news_source: Any, current_market: Market
    ) -> Market:
        assets = []
        for item in data["assets"]:
            asset_type = item.get("type_asset")
            saved_ticker = item.get("ticker")
            current_ticker = TICKER_ALIASES.get(saved_ticker, saved_ticker)
            current = current_market.assets.get(asset_type, {}).get(current_ticker)
            if saved_ticker in TICKER_ALIASES and current is not None:
                assets.append(Asset(**asdict(current)))
            else:
                if current is not None:
                    # Legacy saves had no quantity baseline, so their external
                    # market metadata remains refreshable. Once a run has a
                    # baseline, current quantity is simulation state and must
                    # survive reloads (production/consumption may have changed it).
                    has_supply_baseline = item.get("initial_total_units") is not None
                    item = {
                        **item,
                        "drift": current.drift,
                        "vol": current.vol,
                        "volume": current.volume,
                        "total_units": (
                            item.get("total_units")
                            if has_supply_baseline else current.total_units
                        ),
                        "initial_total_units": (
                            item.get("initial_total_units")
                            if has_supply_baseline else current.total_units
                        ),
                        "supply_type": current.supply_type,
                        "market_data_date": current.market_data_date,
                    }
                assets.append(Asset(**item))
        market = Market(
            assets,
            news_source=news_source,
            news_probability=float(data.get("news_probability", 0.5)),
        )
        market.day = int(data["day"])
        saved_history = data.get("price_history")
        if isinstance(saved_history, dict):
            market.price_history = {
                SYMBOL_ALIASES.get(str(symbol), str(symbol)): [
                    (int(point[0]), float(point[1]))
                    for point in points
                    if isinstance(point, (list, tuple)) and len(point) == 2
                ]
                for symbol, points in saved_history.items()
                if isinstance(points, list)
            }
            for kind, items in market.assets.items():
                for ticker, asset in items.items():
                    market.price_history.setdefault(
                        f"{kind}:{ticker}", [(market.day, float(asset.price))]
                    )
        market.active_news = []
        for item in data.get("active_news", []):
            ticker = item.get("ticker")
            replacement_ticker = TICKER_ALIASES.get(ticker)
            if replacement_ticker:
                replacement = current_market.assets.get(item.get("type_asset"), {}).get(
                    replacement_ticker
                )
                if replacement is not None:
                    item = {
                        **item,
                        "ticker": replacement_ticker,
                        "name": replacement.name,
                    }
            market.active_news.append(NewsEffect(**item))
        market.scheduled_news = {}
        for day, effects in data.get("scheduled_news", {}).items():
            restored = []
            for item in effects if isinstance(effects, list) else []:
                ticker = TICKER_ALIASES.get(item.get("ticker"), item.get("ticker"))
                restored.append(NewsEffect(**{**item, "ticker": ticker}))
            market.scheduled_news[int(day)] = restored
        market._next_event_id = max(1, int(data.get("next_event_id", 1)))
        market.rng.setstate(_lists_to_tuples(data["rng_state"]))
        return market

    @staticmethod
    def _portfolio_to_dict(portfolio: Portfolio) -> dict[str, Any]:
        return {
            "cash": portfolio.cash,
            "start_value": portfolio.start_value,
            "positions": portfolio.positions,
            "avg_buy_price": portfolio.avg_buy_price,
            "short_positions": portfolio.short_positions,
            "avg_short_price": portfolio.avg_short_price,
            "short_collateral": portfolio.short_collateral,
            "short_collateral_by_ticker": portfolio.short_collateral_by_ticker,
            "margin_debt": portfolio.margin_debt,
            "total_financing_paid": portfolio.total_financing_paid,
            "trades": [asdict(trade) for trade in portfolio.trades],
            "livret_a": portfolio.livret_a,
            "livret_rate_annual": portfolio.livret_rate_annual,
            "loan_balance": portfolio.loan_balance,
            "loan_limit": portfolio.loan_limit,
            "fee_rate": portfolio.fee_rate,
            "slippage_base_bps": portfolio.slippage_base_bps,
            "total_fees_paid": portfolio.total_fees_paid,
            "total_slippage_paid": portfolio.total_slippage_paid,
        }

    @staticmethod
    def _portfolio_from_dict(data: dict[str, Any]) -> Portfolio:
        portfolio = Portfolio(float(data["start_value"]))
        portfolio.cash = float(data["cash"])
        portfolio.positions = {
            TICKER_ALIASES.get(ticker, ticker): (str(position[0]), int(position[1]))
            for ticker, position in data.get("positions", {}).items()
        }
        portfolio.avg_buy_price = {
            TICKER_ALIASES.get(ticker, ticker): float(price)
            for ticker, price in data.get("avg_buy_price", {}).items()
        }
        portfolio.short_positions = {
            TICKER_ALIASES.get(ticker, ticker): (str(position[0]), int(position[1]))
            for ticker, position in data.get("short_positions", {}).items()
        }
        portfolio.avg_short_price = {
            TICKER_ALIASES.get(ticker, ticker): float(price)
            for ticker, price in data.get("avg_short_price", {}).items()
        }
        portfolio.short_collateral_by_ticker = {
            TICKER_ALIASES.get(ticker, ticker): float(value)
            for ticker, value in data.get("short_collateral_by_ticker", {}).items()
        }
        portfolio.trades = [
            Trade(**{
                **trade,
                "ticker": SYMBOL_ALIASES.get(str(trade["ticker"]), str(trade["ticker"])),
            })
            for trade in data.get("trades", [])
        ]
        for name in (
            "livret_a", "livret_rate_annual", "loan_balance", "loan_limit",
            "fee_rate", "slippage_base_bps", "total_fees_paid", "total_slippage_paid",
            "short_collateral", "margin_debt", "total_financing_paid",
        ):
            if name in data:
                setattr(portfolio, name, float(data[name]))
        if portfolio.short_positions and not portfolio.short_collateral_by_ticker:
            portfolio.short_collateral_by_ticker = {
                ticker: portfolio.avg_short_price.get(ticker, 0.0) * qty
                for ticker, (_kind, qty) in portfolio.short_positions.items()
            }
        return portfolio

    @classmethod
    def _opponents_to_dict(cls, manager: OpponentManager) -> dict[str, Any]:
        return {
            "seed": manager.seed,
            "rng_state": manager.rng.getstate(),
            "last_processed_day": manager.last_processed_day,
            "last_brain_teaser_day": manager.last_brain_teaser_day,
            "last_progression_day": manager.last_progression_day,
            "last_side_activity_day": manager.last_side_activity_day,
            "last_upgrade_evaluations": manager.last_upgrade_evaluations,
            "price_history": manager.price_history,
            "opponents": [
                {
                    "id": opponent.id,
                    "portfolio": cls._portfolio_to_dict(opponent.portfolio),
                    "last_action": opponent.last_action,
                    "action_log": opponent.action_log,
                    "action_day": opponent.action_day,
                    "actions_today": opponent.actions_today,
                    "progression": opponent.progression.to_dict(),
                    "brain_teasers_completed": opponent.brain_teasers_completed,
                    "casino": cls._casino_to_dict(opponent.casino),
                    "recovery": cls._recovery_to_dict(opponent.recovery),
                    "private_intelligence": opponent.private_intelligence,
                }
                for opponent in manager.opponents
            ],
        }

    @classmethod
    def _opponents_from_dict(
        cls,
        data: Any,
        start_cash: float,
        market: Market,
        game_seed: int | None,
    ) -> OpponentManager:
        derived_seed = None if game_seed is None else int(game_seed) ^ 0x5F3759DF
        if not isinstance(data, dict):
            manager = OpponentManager(start_cash, derived_seed)
            manager.observe(market)
            manager.last_processed_day = market.day
            return manager

        manager = OpponentManager(start_cash, data.get("seed", derived_seed))
        saved_by_id = {
            item.get("id"): item
            for item in data.get("opponents", [])
            if isinstance(item, dict)
        }
        for opponent in manager.opponents:
            saved = saved_by_id.get(opponent.id)
            if not saved:
                continue
            opponent.portfolio = cls._portfolio_from_dict(saved["portfolio"])
            opponent.last_action = str(saved.get("last_action", opponent.last_action))
            opponent.action_log = [str(item) for item in saved.get("action_log", [])][-30:]
            opponent.action_day = int(saved.get("action_day", -1))
            opponent.actions_today = min(
                OpponentManager.MAX_DAILY_TRADES,
                max(0, int(saved.get("actions_today", 0))),
            )
            opponent.progression = ProgressionManager.from_dict(
                saved.get("progression", {})
            )
            opponent.progression.apply_to_portfolio(opponent.portfolio)
            opponent.brain_teasers_completed = max(
                0, int(saved.get("brain_teasers_completed", 0))
            )
            if isinstance(saved.get("casino"), dict):
                opponent.casino = cls._casino_from_dict(
                    saved["casino"], opponent.casino.seed
                )
            if isinstance(saved.get("recovery"), dict):
                opponent.recovery = cls._recovery_from_dict(
                    saved["recovery"], opponent.recovery.seed
                )
            opponent.private_intelligence = [
                dict(item) for item in saved.get("private_intelligence", [])
                if isinstance(item, dict)
            ][-12:]
        manager.price_history = {
            str(symbol): [(int(point[0]), float(point[1])) for point in history]
            for symbol, history in data.get("price_history", {}).items()
        }
        manager.last_processed_day = int(data.get("last_processed_day", market.day))
        manager.last_brain_teaser_day = int(
            data.get(
                "last_brain_teaser_day",
                market.day - (market.day % OpponentManager.BRAIN_TEASER_INTERVAL),
            )
        )
        manager.last_progression_day = int(
            data.get("last_progression_day", market.day - 1)
        )
        manager.last_side_activity_day = int(
            data.get("last_side_activity_day", market.day - 1)
        )
        manager.last_upgrade_evaluations = {
            str(opponent_id): dict(evaluation)
            for opponent_id, evaluation in data.get(
                "last_upgrade_evaluations", {}
            ).items()
            if isinstance(evaluation, dict)
        }
        if "rng_state" in data:
            manager.rng.setstate(_lists_to_tuples(data["rng_state"]))
        if not manager.price_history:
            manager.observe(market)
        return manager

    @staticmethod
    def _casino_to_dict(casino: Casino) -> dict[str, Any]:
        return {
            "seed": casino.seed,
            "rng_state": casino.rng.getstate(),
            "games_played": casino.games_played,
            "total_wagered": casino.total_wagered,
            "total_returned": casino.total_returned,
            "biggest_win": casino.biggest_win,
            "history": casino.history,
            "blackjack_hand": casino.blackjack_hand,
            "pending_round": casino.pending_round,
            "wager_day": casino.wager_day,
            "wagered_today": casino.wagered_today,
            "games_today": casino.games_today,
        }

    @staticmethod
    def _casino_from_dict(data: Any, game_seed: int | None) -> Casino:
        derived_seed = None if game_seed is None else int(game_seed) ^ 0xC451A0
        if not isinstance(data, dict):
            return Casino(derived_seed)
        casino = Casino(data.get("seed", derived_seed))
        casino.games_played = max(0, int(data.get("games_played", 0)))
        casino.total_wagered = max(0.0, float(data.get("total_wagered", 0.0)))
        casino.total_returned = max(0.0, float(data.get("total_returned", 0.0)))
        casino.biggest_win = max(0.0, float(data.get("biggest_win", 0.0)))
        casino.wager_day = max(0, int(data.get("wager_day", 0)))
        casino.wagered_today = max(0.0, float(data.get("wagered_today", 0.0)))
        casino.games_today = min(
            Casino.MAX_DAILY_GAMES,
            max(0, int(data.get("games_today", 0))),
        )
        casino.history = [
            {
                "game": str(item["game"]),
                "choice": str(item["choice"]),
                "wager": float(item["wager"]),
                "payout": float(item["payout"]),
                "result": str(item["result"]),
                "details": dict(item.get("details", {})),
            }
            for item in data.get("history", [])[-30:]
            if isinstance(item, dict)
        ]
        hand = data.get("blackjack_hand")
        if isinstance(hand, dict):
            casino.blackjack_hand = {
                "wager": float(hand["wager"]),
                "player": [int(value) for value in hand["player"]],
                "dealer": [int(value) for value in hand["dealer"]],
                "deck": [int(value) for value in hand["deck"]],
                "doubled": bool(hand.get("doubled", False)),
            }
        pending = data.get("pending_round")
        if isinstance(pending, dict):
            casino.pending_round = {
                "game": str(pending["game"]),
                "choice": str(pending["choice"]),
                "wager": float(pending["wager"]),
                "payout": float(pending["payout"]),
                "result": str(pending["result"]),
                "details": dict(pending.get("details", {})),
            }
        if "rng_state" in data:
            casino.rng.setstate(_lists_to_tuples(data["rng_state"]))
        return casino

    @staticmethod
    def _recovery_to_dict(arcade: RecoveryArcade) -> dict[str, Any]:
        return {
            "seed": arcade.seed,
            "rng_state": arcade.rng.getstate(),
            "reward_day": arcade.reward_day,
            "rewarded_today": arcade.rewarded_today,
            "total_rewarded": arcade.total_rewarded,
            "history": arcade.history,
        }

    @staticmethod
    def _recovery_from_dict(data: Any, game_seed: int | None) -> RecoveryArcade:
        derived_seed = None if game_seed is None else int(game_seed) ^ 0xA8CADE
        if not isinstance(data, dict):
            return RecoveryArcade(derived_seed)
        arcade = RecoveryArcade(data.get("seed", derived_seed))
        arcade.reward_day = max(0, int(data.get("reward_day", 0)))
        arcade.rewarded_today = max(0.0, float(data.get("rewarded_today", 0.0)))
        arcade.total_rewarded = max(0.0, float(data.get("total_rewarded", 0.0)))
        arcade.history = [
            {
                "day": int(item["day"]),
                "game": str(item["game"]),
                "reward": float(item["reward"]),
                "detail": str(item.get("detail", "")),
            }
            for item in data.get("history", [])[-30:]
            if isinstance(item, dict)
        ]
        if "rng_state" in data:
            arcade.rng.setstate(_lists_to_tuples(data["rng_state"]))
        return arcade


def _lists_to_tuples(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_lists_to_tuples(item) for item in value)
    return value


def _migrate_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Upgrade presentation metadata written by earlier save implementations."""
    # Deadlines belonged to the retired race-to-one-million game mode. Older
    # saves remain compatible, but the obsolete rule is deliberately discarded.
    metadata.pop("deadline", None)
    news = metadata.get("all_news", [])
    if not isinstance(news, list):
        metadata["all_news"] = []
        return metadata
    for record in news:
        if not isinstance(record, dict):
            continue
        if record.get("symbol") in SYMBOL_ALIASES:
            record["symbol"] = SYMBOL_ALIASES[record["symbol"]]
        if "end_day" not in record:
            start_day = int(record.get("start_day", 0))
            remaining = max(0, int(record.get("days_remaining", 0)))
            record["end_day"] = start_day + remaining
    return metadata
