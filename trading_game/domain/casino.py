from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from functools import lru_cache


ROULETTE_RED_NUMBERS = {
    1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36,
}
CARD_NAMES = {11: "Jack", 12: "Queen", 13: "King", 14: "Ace"}
CARD_SHORT_NAMES = {11: "J", 12: "Q", 13: "K", 14: "A"}


@dataclass(frozen=True, slots=True)
class CasinoOutcome:
    game: str
    choice: str
    wager: float
    payout: float
    result: str
    details: dict = field(default_factory=dict)

    @property
    def net(self) -> float:
        return round(self.payout - self.wager, 2)

    @property
    def won(self) -> bool:
        return self.net > 0

    def to_dict(self) -> dict:
        return asdict(self)


class Casino:
    """Deterministic in-game casino using fictional portfolio cash only."""

    GAMES = ("roulette", "slots", "dice", "coin", "high_card")
    DEFAULT_CAPITAL = 100_000.0
    MAX_SINGLE_WAGER = 100.0  # Compatibility value at DEFAULT_CAPITAL.
    MAX_DAILY_WAGER = 500.0  # Compatibility value at DEFAULT_CAPITAL.
    MAX_DAILY_GAMES = 20
    TARGET_RTP = 1.05

    def __init__(self, seed: int | None = None):
        self.seed = seed
        self.rng = random.Random(seed)
        self.games_played = 0
        self.total_wagered = 0.0
        self.total_returned = 0.0
        self.biggest_win = 0.0
        self.history: list[dict] = []
        self.blackjack_hand: dict | None = None
        self.pending_round: dict | None = None
        self.wager_day = 0
        self.wagered_today = 0.0
        self.games_today = 0

    @staticmethod
    def _rounded_hundred(amount: float) -> float:
        """Round conventionally to $100, while keeping the casino usable."""
        return max(100.0, math.floor(max(0.0, amount) / 100.0 + 0.5) * 100.0)

    @classmethod
    def wager_limits(cls, total_value: float) -> tuple[float, float]:
        """Return the per-game and daily limits for the current wealth tier."""
        capital = max(0.0, float(total_value))
        if capital < 50_000.0:
            single_rate, daily_rate = .002, .01
        elif capital <= 200_000.0:
            single_rate, daily_rate = .001, .005
        else:
            single_rate, daily_rate = .0005, .0025
        return (
            cls._rounded_hundred(capital * single_rate),
            cls._rounded_hundred(capital * daily_rate),
        )

    def daily_wager_remaining(
        self, day: int, total_value: float = DEFAULT_CAPITAL
    ) -> float:
        _single_limit, daily_limit = self.wager_limits(total_value)
        if int(day) != self.wager_day:
            return daily_limit
        return max(0.0, round(daily_limit - self.wagered_today, 2))

    def daily_games_remaining(self, day: int) -> int:
        if int(day) != self.wager_day:
            return self.MAX_DAILY_GAMES
        return max(0, self.MAX_DAILY_GAMES - self.games_today)

    def validate_daily_wager(
        self, day: int, wager: float, new_game: bool = True,
        total_value: float = DEFAULT_CAPITAL,
    ) -> float:
        wager = self._valid_wager(wager)
        single_limit, _daily_limit = self.wager_limits(total_value)
        if wager > single_limit + 1e-9:
            raise ValueError(f"Maximum wager per game is ${single_limit:,.0f}")
        remaining = self.daily_wager_remaining(day, total_value)
        if wager > remaining + 1e-9:
            raise ValueError(f"Daily casino allowance remaining: ${remaining:,.2f}")
        if new_game and self.daily_games_remaining(day) <= 0:
            raise ValueError(f"Maximum {self.MAX_DAILY_GAMES} casino games per day reached")
        return wager

    def reserve_daily_wager(
        self, day: int, wager: float, new_game: bool = True,
        total_value: float = DEFAULT_CAPITAL,
    ) -> None:
        wager = self.validate_daily_wager(
            day, wager, new_game=new_game, total_value=total_value
        )
        if int(day) != self.wager_day:
            self.wager_day = int(day)
            self.wagered_today = 0.0
            self.games_today = 0
        self.wagered_today = round(self.wagered_today + wager, 2)
        if new_game:
            self.games_today += 1

    def play(self, game: str, wager: float, choice: str = "") -> CasinoOutcome:
        self.prepare(game, wager, choice)
        return self.resolve_pending()

    def prepare(self, game: str, wager: float, choice: str = "") -> CasinoOutcome:
        """Fix a round's result before its UI animation starts."""
        if self.pending_round is not None:
            raise ValueError("Finish the current casino round first")
        game = str(game).strip().lower()
        choice = str(choice).strip().lower()
        if game not in self.GAMES:
            raise ValueError(f"Unknown casino game: {game}")
        wager = round(float(wager), 2)
        if not math.isfinite(wager):
            raise ValueError("Casino wager must be a finite amount")
        if wager < 1.0:
            raise ValueError("Minimum casino wager is $1.00")

        outcome = getattr(self, f"_play_{game}")(wager, choice)
        self.pending_round = outcome.to_dict()
        return outcome

    def prepare_roulette(self, bets: list[dict]) -> CasinoOutcome:
        if self.pending_round is not None:
            raise ValueError("Finish the current casino round first")
        normalized = [self._normalize_roulette_bet(bet) for bet in bets]
        if not normalized:
            raise ValueError("Place at least one roulette bet")
        wager = self._valid_wager(sum(bet["amount"] for bet in normalized))
        number = self.rng.randrange(37)
        color = self._roulette_color(number)
        payout = round(sum(
            bet["amount"] * self._roulette_multiplier(bet)
            for bet in normalized if number in bet["numbers"]
        ), 2)
        summary = ", ".join(bet["label"] for bet in normalized)
        outcome = CasinoOutcome(
            "Roulette", summary, wager, payout,
            f"The ball landed on {number} {color.upper()}.",
            {"number": number, "color": color, "bets": normalized},
        )
        self.pending_round = outcome.to_dict()
        return outcome

    def resolve_pending(self) -> CasinoOutcome:
        if self.pending_round is None:
            raise ValueError("No casino round is waiting to be revealed")
        outcome = CasinoOutcome(**self.pending_round)
        self.pending_round = None
        self._record(outcome)
        return outcome

    @staticmethod
    def _roulette_color(number: int) -> str:
        if number == 0:
            return "green"
        return "red" if number in ROULETTE_RED_NUMBERS else "black"

    @classmethod
    def _normalize_roulette_bet(cls, bet: dict) -> dict:
        kind = str(bet.get("kind", "")).strip().lower()
        amount = cls._valid_wager(bet.get("amount", 0))
        numbers = sorted({int(value) for value in bet.get("numbers", [])})
        if any(value < 0 or value > 36 for value in numbers):
            raise ValueError("Roulette numbers must be between 0 and 36")
        expected = {
            "straight": 1, "split": 2, "street": 3, "corner": 4,
            "six line": 6, "trio": 3, "first four": 4,
            "red": 18, "black": 18, "even": 18, "odd": 18,
            "low": 18, "high": 18, "dozen": 12, "column": 12,
        }
        if kind not in expected or len(numbers) != expected[kind]:
            raise ValueError(f"Invalid {kind or 'roulette'} bet")
        number_set = set(numbers)
        if kind == "split":
            first, second = numbers
            valid = abs(first - second) == 3 or (
                first > 0 and (first - 1) // 3 == (second - 1) // 3
                and abs(first - second) == 1
            )
            if not valid:
                raise ValueError("A split needs two adjacent numbers")
        elif kind == "street" and not any(
            number_set == set(range(start, start + 3)) for start in range(1, 35, 3)
        ):
            raise ValueError("A street needs one complete row")
        elif kind == "six line" and not any(
            number_set == set(range(start, start + 6)) for start in range(1, 32, 3)
        ):
            raise ValueError("A six-line bet needs two adjacent rows")
        elif kind == "corner":
            coordinates = {((value - 1) // 3, (value - 1) % 3) for value in numbers if value}
            rows = {value[0] for value in coordinates}
            columns = {value[1] for value in coordinates}
            if len(coordinates) != 4 or len(rows) != 2 or len(columns) != 2 or max(rows) - min(rows) != 1 or max(columns) - min(columns) != 1:
                raise ValueError("A corner needs a 2 x 2 block")
        elif kind == "trio" and number_set not in ({0, 1, 2}, {0, 2, 3}):
            raise ValueError("A trio must be 0-1-2 or 0-2-3")
        elif kind == "first four" and number_set != {0, 1, 2, 3}:
            raise ValueError("The first-four bet is 0-1-2-3")
        elif kind == "red" and number_set != ROULETTE_RED_NUMBERS:
            raise ValueError("Invalid red bet")
        elif kind == "black" and number_set != set(range(1, 37)) - ROULETTE_RED_NUMBERS:
            raise ValueError("Invalid black bet")
        elif kind in {"even", "odd", "low", "high"}:
            outside = {
                "even": set(range(2, 37, 2)), "odd": set(range(1, 37, 2)),
                "low": set(range(1, 19)), "high": set(range(19, 37)),
            }[kind]
            if number_set != outside:
                raise ValueError(f"Invalid {kind} bet")
        elif kind == "dozen" and number_set not in (
            set(range(1, 13)), set(range(13, 25)), set(range(25, 37)),
        ):
            raise ValueError("Invalid dozen bet")
        elif kind == "column" and number_set not in (
            set(range(1, 37, 3)), set(range(2, 37, 3)), set(range(3, 37, 3)),
        ):
            raise ValueError("Invalid column bet")
        label = str(bet.get("label") or f"{kind.title()} {'/'.join(map(str, numbers))}")
        return {"kind": kind, "amount": amount, "numbers": numbers, "label": label}

    @staticmethod
    def _roulette_multiplier(bet: dict) -> float:
        standard = {
            "straight": 36.0, "split": 18.0, "street": 12.0,
            "corner": 9.0, "six line": 6.0, "trio": 12.0,
            "first four": 9.0, "red": 2.0, "black": 2.0,
            "even": 2.0, "odd": 2.0, "low": 2.0, "high": 2.0,
            "dozen": 3.0, "column": 3.0,
        }[bet["kind"]]
        return standard * (Casino.TARGET_RTP / (36.0 / 37.0))

    def start_blackjack(self, wager: float) -> dict:
        wager = self._valid_wager(wager)
        if self.blackjack_hand is not None:
            raise ValueError("Finish the current blackjack hand first")
        deck = [value for value in range(2, 15) for _ in range(4)]
        self.rng.shuffle(deck)
        self.blackjack_hand = {
            "wager": wager,
            "player": [deck.pop(), deck.pop()],
            "dealer": [deck.pop(), deck.pop()],
            "deck": deck,
            "doubled": False,
        }
        player_value = self._blackjack_value(self.blackjack_hand["player"])
        dealer_value = self._blackjack_value(self.blackjack_hand["dealer"])
        if player_value == 21 or dealer_value == 21:
            if player_value == dealer_value:
                return self._resolve_blackjack(wager, "Both have blackjack — push.")
            if player_value == 21:
                return self._resolve_blackjack(wager * 2.6, "BLACKJACK! Player-friendly 8:5 payout.")
            return self._resolve_blackjack(0.0, "Dealer has blackjack.")
        return self.blackjack_view("Choose HIT, STAND or DOUBLE.")

    def blackjack_hit(self) -> dict:
        hand = self._require_blackjack_hand()
        hand["player"].append(hand["deck"].pop())
        value = self._blackjack_value(hand["player"])
        if value > 21:
            return self._resolve_blackjack(0.0, f"Bust with {value}.")
        if value == 21:
            return self._finish_blackjack_dealer()
        return self.blackjack_view("Card drawn. HIT again or STAND.")

    def blackjack_stand(self) -> dict:
        self._require_blackjack_hand()
        return self._finish_blackjack_dealer()

    def blackjack_double(self) -> dict:
        hand = self._require_blackjack_hand()
        if len(hand["player"]) != 2 or hand["doubled"]:
            raise ValueError("DOUBLE is only available on the first two cards")
        hand["wager"] = round(float(hand["wager"]) * 2.0, 2)
        hand["doubled"] = True
        hand["player"].append(hand["deck"].pop())
        value = self._blackjack_value(hand["player"])
        if value > 21:
            return self._resolve_blackjack(0.0, f"Double down bust with {value}.")
        return self._finish_blackjack_dealer()

    def blackjack_view(self, message: str = "") -> dict:
        hand = self._require_blackjack_hand()
        odds = self._blackjack_odds(hand)
        return {
            "active": True,
            "wager": float(hand["wager"]),
            "player_cards": [self._blackjack_card(value) for value in hand["player"]],
            "dealer_cards": [self._blackjack_card(hand["dealer"][0]), "?"],
            "player_value": self._blackjack_value(hand["player"]),
            "dealer_value": None,
            "can_double": len(hand["player"]) == 2 and not hand["doubled"],
            "message": message,
            "payout": 0.0,
            "net": 0.0,
            **odds,
        }

    def _finish_blackjack_dealer(self) -> dict:
        hand = self._require_blackjack_hand()
        while self._blackjack_value(hand["dealer"]) < 17:
            hand["dealer"].append(hand["deck"].pop())
        player_value = self._blackjack_value(hand["player"])
        dealer_value = self._blackjack_value(hand["dealer"])
        wager = float(hand["wager"])
        if dealer_value > 21:
            return self._resolve_blackjack(wager * 2.1, f"Dealer busts with {dealer_value}.")
        if player_value > dealer_value:
            return self._resolve_blackjack(wager * 2.1, f"{player_value} beats {dealer_value}.")
        if player_value == dealer_value:
            return self._resolve_blackjack(wager, f"Push at {player_value}.")
        return self._resolve_blackjack(0.0, f"Dealer wins {dealer_value} to {player_value}.")

    def _resolve_blackjack(self, payout: float, message: str) -> dict:
        hand = self._require_blackjack_hand()
        wager = float(hand["wager"])
        player_cards = [self._blackjack_card(value) for value in hand["player"]]
        dealer_cards = [self._blackjack_card(value) for value in hand["dealer"]]
        player_value = self._blackjack_value(hand["player"])
        dealer_value = self._blackjack_value(hand["dealer"])
        outcome = CasinoOutcome(
            "Blackjack", "Hand", wager, round(float(payout), 2), message
        )
        self._record(outcome)
        self.blackjack_hand = None
        return {
            "active": False,
            "wager": wager,
            "player_cards": player_cards,
            "dealer_cards": dealer_cards,
            "player_value": player_value,
            "dealer_value": dealer_value,
            "can_double": False,
            "message": message,
            "payout": outcome.payout,
            "net": outcome.net,
            "stand_win_probability": None,
            "stand_push_probability": None,
            "hit_bust_probability": None,
        }

    def _record(self, outcome: CasinoOutcome) -> None:
        self.games_played += 1
        self.total_wagered = round(self.total_wagered + outcome.wager, 2)
        self.total_returned = round(self.total_returned + outcome.payout, 2)
        self.biggest_win = max(self.biggest_win, outcome.net)
        self.history.append(outcome.to_dict())
        self.history = self.history[-30:]

    @staticmethod
    def _blackjack_value(cards: list[int]) -> int:
        value = sum(11 if card == 14 else min(card, 10) for card in cards)
        aces = sum(card == 14 for card in cards)
        while value > 21 and aces:
            value -= 10
            aces -= 1
        return value

    @staticmethod
    def _blackjack_card(value: int) -> str:
        return CARD_SHORT_NAMES.get(value, str(value))

    def _require_blackjack_hand(self) -> dict:
        if self.blackjack_hand is None:
            raise ValueError("Deal a blackjack hand first")
        return self.blackjack_hand

    @classmethod
    def _blackjack_odds(cls, hand: dict) -> dict[str, float]:
        """Return player-information odds without exposing the dealer's hole card."""
        unseen = list(hand["deck"]) + [hand["dealer"][1]]
        player_cards = list(hand["player"])
        player_value = cls._blackjack_value(player_cards)
        total_unseen = len(unseen)
        busting_cards = sum(
            cls._blackjack_value(player_cards + [card]) > 21 for card in unseen
        )

        counts = tuple(unseen.count(value) for value in range(2, 15))
        upcard = hand["dealer"][0]
        raw_total = 1 if upcard == 14 else min(upcard, 10)
        aces = int(upcard == 14)

        @lru_cache(maxsize=None)
        def dealer_distribution(raw: int, ace_count: int, remaining: tuple[int, ...]):
            value = raw + (10 if ace_count and raw + 10 <= 21 else 0)
            if value >= 17:
                outcome = 22 if value > 21 else value
                return tuple(1.0 if index == outcome - 17 else 0.0 for index in range(6))
            cards_left = sum(remaining)
            totals = [0.0] * 6  # 17, 18, 19, 20, 21, bust
            for offset, count in enumerate(remaining):
                if count <= 0:
                    continue
                card = offset + 2
                next_counts = list(remaining)
                next_counts[offset] -= 1
                next_raw = raw + (1 if card == 14 else min(card, 10))
                next_aces = ace_count + int(card == 14)
                branch = dealer_distribution(
                    next_raw, next_aces, tuple(next_counts)
                )
                probability = count / cards_left
                for index, branch_probability in enumerate(branch):
                    totals[index] += probability * branch_probability
            return tuple(totals)

        distribution = dealer_distribution(raw_total, aces, counts)
        stand_win = distribution[5]
        stand_push = 0.0
        for dealer_total in range(17, 22):
            probability = distribution[dealer_total - 17]
            if player_value > dealer_total:
                stand_win += probability
            elif player_value == dealer_total:
                stand_push += probability
        return {
            "stand_win_probability": round(stand_win * 100.0, 2),
            "stand_push_probability": round(stand_push * 100.0, 2),
            "hit_bust_probability": round(
                100.0 * busting_cards / total_unseen if total_unseen else 0.0,
                2,
            ),
        }

    @staticmethod
    def _valid_wager(wager: float) -> float:
        wager = round(float(wager), 2)
        if not math.isfinite(wager):
            raise ValueError("Casino wager must be a finite amount")
        if wager < 1.0:
            raise ValueError("Minimum casino wager is $1.00")
        return wager

    def _play_roulette(self, wager: float, choice: str) -> CasinoOutcome:
        valid = {"red", "black", "even", "odd", "low", "high", "zero", "lucky 7"}
        if choice not in valid:
            raise ValueError("Choose red, black, even, odd, low, high, zero or lucky 7")
        number = self.rng.randrange(37)
        color = self._roulette_color(number)
        wins = {
            "red": color == "red",
            "black": color == "black",
            "even": number != 0 and number % 2 == 0,
            "odd": number % 2 == 1,
            "low": 1 <= number <= 18,
            "high": 19 <= number <= 36,
            "zero": number == 0,
            "lucky 7": number == 7,
        }[choice]
        standard = 36.0 if choice in {"zero", "lucky 7"} else 2.0
        multiplier = standard * (self.TARGET_RTP / (36.0 / 37.0))
        payout = round(wager * multiplier, 2) if wins else 0.0
        return CasinoOutcome(
            "Roulette", choice.title(), wager, payout,
            f"The ball landed on {number} {color.upper()}.",
            {"number": number, "color": color},
        )

    def _play_slots(self, wager: float, _choice: str) -> CasinoOutcome:
        weighted_symbols = (
            "CHERRY", "CHERRY", "CHERRY", "LEMON", "LEMON", "BELL", "BELL",
            "DIAMOND", "SEVEN",
        )
        reels = tuple(self.rng.choice(weighted_symbols) for _ in range(3))
        unique = len(set(reels))
        if reels == ("DIAMOND",) * 3:
            multiplier = 15.0
        elif reels == ("SEVEN",) * 3:
            multiplier = 10.0
        elif unique == 1:
            multiplier = 4.0
        elif unique == 2:
            multiplier = 1.25
        else:
            multiplier = 0.0
        # The legacy pay table returned 91.84% on average. This scale preserves
        # its jackpots and frequent pairs while moving the complete table to 105%.
        payout = round(wager * multiplier * 1.1433159074, 2)
        return CasinoOutcome(
            "Slots", "Spin", wager, payout, "  |  ".join(reels),
            {"reels": list(reels)},
        )

    def _play_dice(self, wager: float, choice: str) -> CasinoOutcome:
        if choice not in {"under 7", "over 7", "exactly 7"}:
            raise ValueError("Choose under 7, over 7 or exactly 7")
        first, second = self.rng.randint(1, 6), self.rng.randint(1, 6)
        total = first + second
        wins = {
            "under 7": total < 7,
            "over 7": total > 7,
            "exactly 7": total == 7,
        }[choice]
        multiplier = 6.3 if choice == "exactly 7" else 2.52
        payout = round(wager * multiplier, 2) if wins else 0.0
        return CasinoOutcome(
            "Dice", choice.title(), wager, payout,
            f"Rolled {first} + {second} = {total}.",
            {"dice": [first, second], "total": total},
        )

    def _play_coin(self, wager: float, choice: str) -> CasinoOutcome:
        if choice not in {"heads", "tails"}:
            raise ValueError("Choose heads or tails")
        result = self.rng.choice(("heads", "tails"))
        payout = round(wager * 2.10, 2) if result == choice else 0.0
        return CasinoOutcome(
            "Coin Flip", choice.title(), wager, payout,
            f"The coin shows {result.upper()}.",
            {"side": result},
        )

    def _play_high_card(self, wager: float, _choice: str) -> CasinoOutcome:
        player = self.rng.randint(2, 14)
        dealer = self.rng.randint(2, 14)
        suits = ("♠", "♥", "♦", "♣")
        player_suit = self.rng.choice(suits)
        dealer_suit = self.rng.choice(suits)
        payout = wager * (2.108333333 if player > dealer else 1.0 if player == dealer else 0.0)
        player_name = CARD_NAMES.get(player, str(player))
        dealer_name = CARD_NAMES.get(dealer, str(dealer))
        return CasinoOutcome(
            "High Card", "Draw", wager, round(payout, 2),
            f"You drew {player_name}; the house drew {dealer_name}.",
            {
                "player": CARD_SHORT_NAMES.get(player, str(player)),
                "dealer": CARD_SHORT_NAMES.get(dealer, str(dealer)),
                "player_suit": player_suit,
                "dealer_suit": dealer_suit,
            },
        )
