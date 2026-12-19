from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from typing import Any


DIFFICULTY_REWARDS = {"easy": 0.01, "intermediate": 0.025, "difficult": 0.05}
DIFFICULTY_LABELS = {
    "easy": "Easy",
    "intermediate": "Intermediate",
    "difficult": "Difficult",
}


@dataclass(frozen=True, slots=True)
class BrainTeaser:
    id: str
    difficulty: str
    category: str
    prompt: str
    choices: tuple[str, str, str, str]
    correct_index: int
    explanation: str

    @property
    def answer(self) -> str:
        return self.choices[self.correct_index]


def _question(
    identifier: str,
    difficulty: str,
    category: str,
    prompt: str,
    answer: Any,
    distractors: list[Any] | tuple[Any, ...],
    explanation: str,
) -> BrainTeaser:
    correct = str(answer)
    wrong = []
    for value in distractors:
        text = str(value)
        if text != correct and text not in wrong:
            wrong.append(text)
    for fallback in ("None of the other answers", "Cannot be determined", "0", "1", "2"):
        if len(wrong) >= 3:
            break
        if fallback != correct and fallback not in wrong:
            wrong.append(fallback)
    if len(wrong) < 3:
        raise ValueError(f"Brain teaser {identifier} needs three unique distractors")
    choices = wrong[:3]
    correct_index = sum(ord(character) for character in identifier) % 4
    choices.insert(correct_index, correct)
    return BrainTeaser(
        identifier, difficulty, category, prompt,
        tuple(choices), correct_index, explanation,
    )


def _easy_questions() -> list[BrainTeaser]:
    deck: list[BrainTeaser] = []
    for index, (start, step) in enumerate(((2, 3), (5, 4), (11, 5), (7, 7), (20, 6)), 1):
        terms = [start + step * offset for offset in range(5)]
        answer = terms[-1] + step
        deck.append(_question(
            f"easy-sequence-{index}", "easy", "Sequences",
            f"What number comes next: {', '.join(map(str, terms))}, ?",
            answer, [answer - 1, answer + step, answer - step * 2],
            f"Each term increases by {step}, so the next number is {answer}.",
        ))
    for index, (machines, minutes, objects) in enumerate(((5, 5, 5), (4, 6, 12), (3, 8, 6), (6, 4, 18), (8, 10, 40)), 1):
        target_machines = machines * 2
        answer = objects * 2
        deck.append(_question(
            f"easy-machines-{index}", "easy", "Rates",
            f"If {machines} identical machines make {objects} parts in {minutes} minutes, "
            f"how many parts do {target_machines} machines make in the same time?",
            answer, [objects, answer * 2, answer + machines],
            f"Twice as many identical machines make twice as many parts: {answer}.",
        ))
    for index, colors in enumerate((2, 3, 4, 5, 6), 1):
        answer = colors + 1
        deck.append(_question(
            f"easy-socks-{index}", "easy", "Pigeonhole principle",
            f"A dark drawer contains socks in {colors} colors, with at least two of every color. "
            "What is the fewest socks you must take to guarantee a matching pair?",
            answer, [colors, colors * 2, colors * 2 + 1],
            f"The first {colors} socks could all have different colors; the next one guarantees a pair.",
        ))
    for index, people in enumerate((6, 8, 10, 12, 15), 1):
        answer = people * (people - 1) // 2
        deck.append(_question(
            f"easy-handshakes-{index}", "easy", "Counting",
            f"At a meeting of {people} people, everyone shakes hands with everyone else exactly once. "
            "How many handshakes occur?",
            answer, [people * 2, answer - people + 1, answer + people],
            f"There is one handshake per pair: {people} × {people - 1} ÷ 2 = {answer}.",
        ))
    for index, (price, discount, rise) in enumerate(((100, 20, 20), (200, 10, 10), (80, 25, 25), (500, 30, 30), (120, 50, 50)), 1):
        answer = price * (1 - discount / 100) * (1 + rise / 100)
        formatted = f"${answer:,.2f}"
        deck.append(_question(
            f"easy-percent-{index}", "easy", "Percentages",
            f"An item worth ${price} falls by {discount}% and then rises by {rise}%. What is its final price?",
            formatted, [f"${price:,.2f}", f"${price * (1 - discount / 100):,.2f}", f"${price * (1 + rise / 100):,.2f}"],
            f"The two percentages use different bases: {price} × {1-discount/100:.2f} × {1+rise/100:.2f} = {formatted}.",
        ))
    for index, (cheap, difference) in enumerate(((5, 40), (10, 80), (15, 70), (20, 110), (25, 150)), 1):
        expensive = cheap + difference
        total = cheap + expensive
        deck.append(_question(
            f"easy-price-gap-{index}", "easy", "Algebra",
            f"A notebook and a pen cost ${total} together. The notebook costs ${difference} more than the pen. "
            "How much does the pen cost?",
            f"${cheap}", [f"${total-difference}", f"${cheap+7}", f"${difference//2}"],
            f"If the pen costs x, the notebook costs x + {difference}; 2x + {difference} = {total}, so x = {cheap}.",
        ))
    for index, (start, doublings) in enumerate(((1, 8), (2, 7), (3, 6), (5, 5), (10, 4)), 1):
        answer = start * 2 ** doublings
        deck.append(_question(
            f"easy-doubling-{index}", "easy", "Exponential growth",
            f"A colony starts with {start} cells and doubles {doublings} times. How many cells are there?",
            answer, [start * doublings, answer // 2, answer + start],
            f"After {doublings} doublings the count is {start} × 2^{doublings} = {answer}.",
        ))
    for index, (chickens, rabbits) in enumerate(((6, 4), (9, 3), (5, 7), (12, 5), (8, 9)), 1):
        heads = chickens + rabbits
        legs = 2 * chickens + 4 * rabbits
        deck.append(_question(
            f"easy-animals-{index}", "easy", "Algebra",
            f"A pen contains chickens and rabbits: {heads} heads and {legs} legs. How many rabbits are there?",
            rabbits, [chickens, rabbits + 4, max(0, rabbits - 3)],
            f"If all {heads} animals were chickens there would be {2*heads} legs. The extra {legs-2*heads} legs come two per rabbit, giving {rabbits} rabbits.",
        ))
    for index, sides in enumerate((3, 4, 5, 6, 8), 1):
        diagonals = sides * (sides - 3) // 2
        deck.append(_question(
            f"easy-diagonals-{index}", "easy", "Geometry",
            f"How many diagonals does a polygon with {sides} sides have?",
            diagonals, [sides, sides - 2, sides * (sides - 1) // 2],
            f"Each vertex connects to {sides-3} non-neighboring vertices, and every diagonal is counted twice: {sides} × {sides-3} ÷ 2 = {diagonals}.",
        ))
    for index, (hours, daily) in enumerate(((7, 3), (8, 5), (10, 4), (12, 7), (15, 6)), 1):
        total = hours * daily
        deck.append(_question(
            f"easy-work-{index}", "easy", "Arithmetic",
            f"A project receives {daily} hours of work per day for {hours} days. How many work-hours is that in total?",
            total, [hours + daily, hours * (daily - 1), total + daily],
            f"Multiply the daily work by the number of days: {daily} × {hours} = {total}.",
        ))
    return deck


def _intermediate_questions() -> list[BrainTeaser]:
    deck: list[BrainTeaser] = []
    for index, (start, multiplier, addition) in enumerate(((1, 2, 1), (2, 3, 1), (4, 2, 3), (3, 3, 2), (5, 2, 5)), 1):
        terms = [start]
        for _ in range(4):
            terms.append(terms[-1] * multiplier + addition)
        answer = terms[-1] * multiplier + addition
        deck.append(_question(
            f"inter-sequence-{index}", "intermediate", "Sequences",
            f"What number comes next: {', '.join(map(str, terms))}, ?",
            answer, [answer - addition, answer + multiplier, terms[-1] + addition],
            f"Each term is multiplied by {multiplier} and then increased by {addition}; the next is {answer}.",
        ))
    dice_counts = {total: 6 - abs(7 - total) for total in range(2, 13)}
    for index, target in enumerate((4, 5, 8, 9, 10), 1):
        favorable = dice_counts[target]
        divisor = math.gcd(favorable, 36)
        answer = f"{favorable//divisor}/{36//divisor}"
        deck.append(_question(
            f"inter-dice-{index}", "intermediate", "Probability",
            f"Two fair six-sided dice are rolled. What is the probability that their sum is {target}?",
            answer, [f"1/{36//divisor}", f"{favorable+1}/36", f"{favorable}/12"],
            f"There are 36 ordered outcomes and {favorable} that sum to {target}, giving {answer}.",
        ))
    for index, (right, down) in enumerate(((3, 3), (4, 3), (5, 2), (4, 4), (6, 2)), 1):
        answer = math.comb(right + down, right)
        deck.append(_question(
            f"inter-grid-{index}", "intermediate", "Combinatorics",
            f"On a grid, a robot must move {right} steps right and {down} steps down. "
            "If it never moves backward, how many shortest routes exist?",
            answer, [right * down, math.comb(right + down - 1, right), answer + right + down],
            f"Choose which {right} of the {right+down} moves are right moves: C({right+down}, {right}) = {answer}.",
        ))
    for index, (people, selected) in enumerate(((7, 3), (8, 2), (9, 4), (10, 3), (11, 2)), 1):
        answer = math.comb(people, selected)
        deck.append(_question(
            f"inter-committee-{index}", "intermediate", "Combinatorics",
            f"How many different committees of {selected} people can be selected from {people} candidates?",
            answer, [people ** selected, math.factorial(selected), answer - people],
            f"Order does not matter, so the count is C({people}, {selected}) = {answer}.",
        ))
    for index, times in enumerate(((1, 2, 7, 10), (1, 3, 6, 8), (2, 3, 8, 12), (1, 4, 5, 11), (2, 5, 9, 13)), 1):
        a, b, c, d = times
        strategy_one = a + 3 * b + d
        strategy_two = 2 * a + b + c + d
        answer = min(strategy_one, strategy_two)
        deck.append(_question(
            f"inter-bridge-{index}", "intermediate", "Optimization",
            f"Four people take {a}, {b}, {c}, and {d} minutes to cross a bridge. At most two cross, "
            "they need one torch, and a pair moves at the slower person's speed. What is the minimum total time?",
            f"{answer} minutes", [f"{sum(times)} minutes", f"{answer+2} minutes", f"{d+b+a} minutes"],
            f"Compare the two standard ways to escort the two slowest: {strategy_one} versus {strategy_two} minutes. The minimum is {answer}.",
        ))
    box_items = (("coins", "stamps"), ("rubies", "pearls"), ("tea", "coffee"), ("red balls", "blue balls"), ("gold", "silver"))
    for index, (first, second) in enumerate(box_items, 1):
        deck.append(_question(
            f"inter-boxes-{index}", "intermediate", "Deduction",
            f"Three boxes are labeled '{first}', '{second}', and 'mixed'. Every label is wrong. "
            "From which box should you draw one item to determine all three contents?",
            "The box labeled 'mixed'", [f"The box labeled '{first}'", f"The box labeled '{second}'", "Any box; it makes no difference"],
            "Because every label is wrong, the 'mixed' box contains only one type. One draw identifies it, and the two remaining wrong labels then force the other assignments.",
        ))
    for index, doors in enumerate((3, 4, 5, 6, 8), 1):
        probability = (doors - 1) / doors
        answer = f"{probability*100:.2f}%"
        deck.append(_question(
            f"inter-monty-{index}", "intermediate", "Conditional probability",
            f"A prize is behind one of {doors} doors. You choose one. The host knows the answer and opens all but "
            "your door and one other door, always revealing losses. What is your chance of winning if you switch?",
            answer, [f"{100/doors:.2f}%", "50.00%", f"{100/(doors-1):.2f}%"],
            f"Your first choice is wrong with probability {doors-1}/{doors}; when it is wrong, the host's action directs the switch to the prize. That is {answer}.",
        ))
    for index, weighings in enumerate((2, 3, 4, 5, 6), 1):
        answer = 3 ** weighings
        deck.append(_question(
            f"inter-balance-{index}", "intermediate", "Information",
            f"One coin is known to be heavier than all the others. Using a balance scale {weighings} times, "
            "what is the largest number of coins among which it can always be found?",
            answer, [2 ** weighings, answer - 1, 3 * weighings],
            f"Each weighing has three outcomes, so {weighings} weighings distinguish up to 3^{weighings} = {answer} possibilities.",
        ))
    for index, (red, blue) in enumerate(((3, 2), (4, 3), (5, 2), (6, 4), (7, 3)), 1):
        favorable = math.comb(red, 2) + math.comb(blue, 2)
        total = math.comb(red + blue, 2)
        divisor = math.gcd(favorable, total)
        answer = f"{favorable//divisor}/{total//divisor}"
        deck.append(_question(
            f"inter-urn-{index}", "intermediate", "Probability",
            f"A bag contains {red} red and {blue} blue balls. Two are drawn without replacement. "
            "What is the probability that they have the same color?",
            answer, [f"{red}/{red+blue}", f"1/{red+blue}", f"{total-favorable}/{total}"],
            f"Same-color pairs: C({red},2)+C({blue},2)={favorable}; all pairs: C({red+blue},2)={total}. This simplifies to {answer}.",
        ))
    for index, (first, second) in enumerate(((6, 8), (8, 12), (9, 15), (10, 14), (12, 18)), 1):
        answer = math.lcm(first, second)
        deck.append(_question(
            f"inter-cycles-{index}", "intermediate", "Cycles",
            f"Two indicators return to their starting positions every {first} and {second} seconds. "
            "After how many seconds will they next return together?",
            answer, [first * second, first + second, math.gcd(first, second)],
            f"They coincide after the least common multiple: lcm({first}, {second}) = {answer}.",
        ))
    return deck


def _difficult_questions() -> list[BrainTeaser]:
    deck: list[BrainTeaser] = []
    bayes_cases = ((1, 90, 10), (2, 95, 8), (5, 90, 5), (10, 85, 10), (4, 92, 6))
    for index, (prevalence, sensitivity, false_positive) in enumerate(bayes_cases, 1):
        true_positive = prevalence / 100 * sensitivity / 100
        false_alarm = (1 - prevalence / 100) * false_positive / 100
        posterior = true_positive / (true_positive + false_alarm) * 100
        answer = f"{posterior:.2f}%"
        deck.append(_question(
            f"hard-bayes-{index}", "difficult", "Bayesian reasoning",
            f"A condition affects {prevalence}% of people. A test detects it {sensitivity}% of the time when present "
            f"and has a {false_positive}% false-positive rate. Given a positive test, what is the probability the person has it?",
            answer, [f"{sensitivity:.2f}%", f"{prevalence:.2f}%", f"{100-false_positive:.2f}%"],
            f"Bayes' rule compares true positives ({true_positive:.4f}) with all positives ({true_positive+false_alarm:.4f}), giving {answer}.",
        ))
    nim_cases = ((1, 4, 5), (2, 7, 9), (3, 4, 5), (4, 6, 10), (7, 8, 15))
    for index, piles in enumerate(nim_cases, 1):
        xor_value = piles[0] ^ piles[1] ^ piles[2]
        answer = "Winning position" if xor_value else "Losing position"
        deck.append(_question(
            f"hard-nim-{index}", "difficult", "Game strategy",
            f"In normal Nim, players remove any positive number of tokens from one pile. The piles contain "
            f"{piles[0]}, {piles[1]}, and {piles[2]} tokens. Is this a winning or losing position for the player to move?",
            answer, ["It depends on who played first", "Always a draw", "Cannot be determined"],
            f"The Nim-sum is {piles[0]} XOR {piles[1]} XOR {piles[2]} = {xor_value}. A zero Nim-sum is losing; a nonzero one is winning.",
        ))
    for index, n in enumerate((4, 5, 6, 7, 8), 1):
        derangements = round(math.factorial(n) * sum((-1) ** k / math.factorial(k) for k in range(n + 1)))
        deck.append(_question(
            f"hard-derangements-{index}", "difficult", "Combinatorics",
            f"{n} letters are placed randomly into {n} addressed envelopes. In how many arrangements does no letter enter its correct envelope?",
            derangements, [math.factorial(n), derangements + 1, math.factorial(n-1)],
            f"Inclusion-exclusion gives !{n} = {n}! × Σ(-1)^k/k! = {derangements}.",
        ))
    for index, weighings in enumerate((2, 3, 4, 5, 6), 1):
        answer = (3 ** weighings - 3) // 2
        deck.append(_question(
            f"hard-counterfeit-{index}", "difficult", "Information",
            f"Exactly one coin has a different weight, but it may be heavier or lighter. With no known genuine coin, "
            f"what is the standard maximum number of coins solvable in {weighings} balance-scale weighings?",
            answer, [3 ** weighings, (3 ** weighings - 1) // 2, 2 ** weighings],
            f"Accounting for heavy/light states and the need for a valid reference leaves (3^{weighings}−3)/2 = {answer} coins.",
        ))
    odd_counts = (0, 2, 4, 6, 8)
    for index, odd_vertices in enumerate(odd_counts, 1):
        answer = "Euler circuit" if odd_vertices == 0 else "Euler trail only" if odd_vertices == 2 else "Neither"
        deck.append(_question(
            f"hard-euler-{index}", "difficult", "Graph theory",
            f"A connected graph has {odd_vertices} vertices of odd degree. Which statement describes a walk that uses every edge exactly once?",
            answer, ["Both a circuit and a trail only", "Impossible to decide from degrees", "Hamiltonian circuit"],
            "A connected graph has an Euler circuit with zero odd-degree vertices, an open Euler trail with exactly two, and neither with more than two.",
        ))
    for index, sides in enumerate((4, 6, 8, 10, 12), 1):
        answer = sides
        deck.append(_question(
            f"hard-expected-rolls-{index}", "difficult", "Expected value",
            f"A fair {sides}-sided die is rolled repeatedly. What is the expected number of rolls until a particular chosen face first appears?",
            answer, [sides - 1, sides / 2, sides + 1],
            f"Each roll succeeds with probability 1/{sides}; a geometric waiting time has expectation 1/p = {sides}.",
        ))
    crt_cases = ((3, 5, 2, 3), (4, 7, 1, 3), (5, 7, 3, 4), (7, 9, 5, 2), (8, 11, 3, 7))
    for index, (first_mod, second_mod, first_rem, second_rem) in enumerate(crt_cases, 1):
        answer = next(value for value in range(math.lcm(first_mod, second_mod)) if value % first_mod == first_rem and value % second_mod == second_rem)
        modulus = math.lcm(first_mod, second_mod)
        deck.append(_question(
            f"hard-crt-{index}", "difficult", "Number theory",
            f"Find the smallest non-negative integer x such that x ≡ {first_rem} (mod {first_mod}) and "
            f"x ≡ {second_rem} (mod {second_mod}).",
            answer, [answer + first_mod, answer + second_mod, modulus - answer],
            f"Testing the residues, or applying the Chinese remainder theorem, gives x = {answer} modulo {modulus}.",
        ))
    inclusion_cases = ((100, 3, 5), (200, 4, 7), (250, 6, 8), (300, 7, 11), (500, 9, 13))
    for index, (limit, first, second) in enumerate(inclusion_cases, 1):
        answer = (limit - 1) // first + (limit - 1) // second - (limit - 1) // math.lcm(first, second)
        deck.append(_question(
            f"hard-inclusion-{index}", "difficult", "Inclusion-exclusion",
            f"How many positive integers below {limit} are divisible by {first} or {second}?",
            answer, [(limit-1)//first + (limit-1)//second, answer - 1, answer + math.gcd(first, second)],
            f"Count the multiples separately and subtract the overlap: ⌊{limit-1}/{first}⌋ + ⌊{limit-1}/{second}⌋ − ⌊{limit-1}/{math.lcm(first,second)}⌋ = {answer}.",
        ))
    recurrences = ((1, 1, 8), (2, 3, 7), (1, 2, 9), (3, 4, 8), (2, 5, 7))
    for index, (first, second, length) in enumerate(recurrences, 1):
        terms = [first, second]
        while len(terms) < length:
            terms.append(terms[-1] + terms[-2])
        answer = terms[-1]
        shown = terms[:4]
        deck.append(_question(
            f"hard-recurrence-{index}", "difficult", "Recurrences",
            f"A sequence begins {', '.join(map(str, shown))} and each later term is the sum of the previous two. "
            f"What is term number {length}?",
            answer, [terms[-2], answer + terms[-3], answer - first],
            f"Continuing the recurrence gives {', '.join(map(str, terms))}; term {length} is {answer}.",
        ))
    logic_cases = (
        ("A says: 'B is a liar.' B says: 'We are different types.'", "A lies; B tells the truth", "If A were truthful, B would lie but B's statement would then be true. Therefore A lies and B's true statement says they differ."),
        ("A says: 'Both of us tell the truth.' B says: 'A lies.'", "A lies; B tells the truth", "A cannot truthfully claim both are truthful while B calls A a liar. Taking A as a liar makes A's claim false and B's claim true."),
        ("A says: 'At least one of us lies.' B says nothing.", "A tells the truth; B lies", "If A lied, 'at least one lies' would be false, meaning neither lies—a contradiction. So A is truthful and the statement forces B to lie."),
        ("A says: 'B tells the truth.' B says: 'A tells the truth.'", "Both tell the truth or both lie", "The statements mirror each other: both can be true when both speakers are truthful, or both can be false when both speakers lie."),
        ("A says: 'Exactly one of us tells the truth.' B says: 'A lies.'", "A tells the truth; B lies", "If A tells the truth, exactly one is truthful and B's statement is false. The opposite assignment makes both statements true, which is impossible."),
    )
    for index, (prompt, answer, explanation) in enumerate(logic_cases, 1):
        deck.append(_question(
            f"hard-logic-{index}", "difficult", "Formal logic",
            "On an island, truth-tellers always speak truth and liars always lie. " + prompt + " What follows?",
            answer,
            ["Both tell the truth", "Both lie", "A tells the truth; B lies" if answer != "A tells the truth; B lies" else "A lies; B tells the truth", "No assignment is possible"],
            explanation,
        ))
    return deck


BRAIN_TEASERS = tuple(_easy_questions() + _intermediate_questions() + _difficult_questions())
_TEASERS_BY_ID = {teaser.id: teaser for teaser in BRAIN_TEASERS}

if len(BRAIN_TEASERS) != 150 or len(_TEASERS_BY_ID) != 150:
    raise RuntimeError("The brain-teaser deck must contain 150 unique questions")


class BrainTeaserManager:
    """Deterministic, save-safe milestone brain teasers."""

    INTERVAL_DAYS = 40
    MAX_HEARTS = 1

    def __init__(
        self,
        seed: int | None = None,
        next_due_day: int = INTERVAL_DAYS,
        used_ids: list[str] | None = None,
        active: dict | None = None,
        history: list[dict] | None = None,
    ):
        self.seed = seed
        self.rng = random.Random(seed)
        self.next_due_day = max(self.INTERVAL_DAYS, int(next_due_day))
        self.used_ids = [identifier for identifier in (used_ids or []) if identifier in _TEASERS_BY_ID]
        self.active = dict(active) if isinstance(active, dict) else None
        self.history = [dict(item) for item in (history or [])][-100:]

    def is_due(self, day: int) -> bool:
        return self.active is None and int(day) >= self.next_due_day

    def preview_rewards(self, capital: float) -> dict[str, float]:
        capital = max(0.0, float(capital))
        return {
            difficulty: round(capital * rate, 2)
            for difficulty, rate in DIFFICULTY_REWARDS.items()
        }

    def start(self, difficulty: str, capital: float, day: int) -> dict:
        difficulty = str(difficulty).lower()
        if difficulty not in DIFFICULTY_REWARDS:
            raise ValueError("Choose easy, intermediate or difficult")
        if self.active is not None:
            raise ValueError("Finish the current brain teaser first")
        if not self.is_due(day):
            raise ValueError("No brain teaser is due today")
        candidates = [
            teaser for teaser in BRAIN_TEASERS
            if teaser.difficulty == difficulty and teaser.id not in self.used_ids
        ]
        if not candidates:
            difficulty_ids = {
                teaser.id for teaser in BRAIN_TEASERS if teaser.difficulty == difficulty
            }
            self.used_ids = [identifier for identifier in self.used_ids if identifier not in difficulty_ids]
            candidates = [teaser for teaser in BRAIN_TEASERS if teaser.difficulty == difficulty]
        teaser = self.rng.choice(candidates)
        reward = round(max(0.0, float(capital)) * DIFFICULTY_REWARDS[difficulty], 2)
        self.active = {
            "teaser_id": teaser.id,
            "difficulty": difficulty,
            "event_day": int(day),
            "capital_snapshot": round(float(capital), 2),
            "reward": reward,
            "hearts": self.MAX_HEARTS,
            "attempted_indices": [],
        }
        return self.active_view()

    def active_view(self) -> dict:
        if self.active is None:
            raise ValueError("No active brain teaser")
        teaser = _TEASERS_BY_ID[str(self.active["teaser_id"])]
        return {
            **self.active,
            "category": teaser.category,
            "prompt": teaser.prompt,
            "choices": teaser.choices,
            "answer": teaser.answer,
            "correct_index": teaser.correct_index,
            "explanation": teaser.explanation,
        }

    def answer(self, choice_index: int) -> dict:
        view = self.active_view()
        choice_index = int(choice_index)
        if choice_index < 0 or choice_index >= len(view["choices"]):
            raise ValueError("Invalid answer")
        attempted = self.active["attempted_indices"]
        if choice_index in attempted:
            raise ValueError("You already tried that answer")
        if choice_index == view["correct_index"]:
            return self._finish("correct", reward=float(view["reward"]))
        attempted.append(choice_index)
        self.active["hearts"] = max(0, int(self.active["hearts"]) - 1)
        if self.active["hearts"] <= 0:
            return self._finish("failed", reward=0.0)
        return {**self.active_view(), "status": "wrong", "reward_paid": 0.0}

    def reveal(self) -> dict:
        self.active_view()
        return self._finish("revealed", reward=0.0)

    def skip_active(self) -> dict:
        self.active_view()
        return self._finish("skipped", reward=0.0)

    def skip_due(self, day: int) -> dict:
        if not self.is_due(day):
            raise ValueError("No brain teaser is due today")
        record = {
            "teaser_id": None, "difficulty": None, "event_day": int(day),
            "status": "skipped", "reward_paid": 0.0,
        }
        self.history.append(record)
        self.history = self.history[-100:]
        self._advance_due_day(day)
        return record

    def _finish(self, status: str, reward: float) -> dict:
        view = self.active_view()
        record = {
            **view,
            "status": status,
            "reward_paid": round(float(reward), 2),
        }
        teaser_id = str(view["teaser_id"])
        if teaser_id not in self.used_ids:
            self.used_ids.append(teaser_id)
        self.history.append(record)
        self.history = self.history[-100:]
        self.active = None
        self._advance_due_day(int(view["event_day"]))
        return record

    def _advance_due_day(self, event_day: int) -> None:
        self.next_due_day = self._milestone_after(event_day)

    @classmethod
    def _milestone_after(cls, day: int) -> int:
        return max(
            cls.INTERVAL_DAYS,
            (int(day) // cls.INTERVAL_DAYS + 1) * cls.INTERVAL_DAYS,
        )

    def to_dict(self) -> dict:
        return {
            "seed": self.seed,
            "rng_state": self.rng.getstate(),
            "interval_days": self.INTERVAL_DAYS,
            "next_due_day": self.next_due_day,
            "used_ids": self.used_ids,
            "active": self.active,
            "history": self.history,
        }

    @classmethod
    def from_dict(cls, data: Any, seed: int | None, current_day: int = 0) -> "BrainTeaserManager":
        derived_seed = None if seed is None else int(seed) ^ 0xB2A17E
        if not isinstance(data, dict):
            day = max(0, int(current_day))
            next_due = max(
                cls.INTERVAL_DAYS,
                ((day + cls.INTERVAL_DAYS - 1) // cls.INTERVAL_DAYS)
                * cls.INTERVAL_DAYS,
            )
            return cls(derived_seed, next_due_day=next_due)
        saved_interval = int(data.get("interval_days", 50))
        next_due_day = int(data.get("next_due_day", cls.INTERVAL_DAYS))
        if saved_interval != cls.INTERVAL_DAYS:
            active = data.get("active")
            history = data.get("history", [])
            if isinstance(active, dict):
                reference_day = int(active.get("event_day", current_day))
            elif history:
                reference_day = max(
                    int(record.get("event_day", 0))
                    for record in history if isinstance(record, dict)
                )
            else:
                reference_day = int(current_day)
            next_due_day = cls._milestone_after(reference_day)
        manager = cls(
            data.get("seed", derived_seed),
            next_due_day=next_due_day,
            used_ids=data.get("used_ids", []),
            active=data.get("active"),
            history=data.get("history", []),
        )
        if "rng_state" in data:
            manager.rng.setstate(_lists_to_tuples(data["rng_state"]))
        if manager.active is not None:
            teaser_id = str(manager.active.get("teaser_id", ""))
            if teaser_id not in _TEASERS_BY_ID:
                raise ValueError("Saved brain teaser does not exist")
            manager.active["hearts"] = min(
                cls.MAX_HEARTS, max(1, int(manager.active.get("hearts", cls.MAX_HEARTS)))
            )
            manager.active["attempted_indices"] = [
                int(value) for value in manager.active.get("attempted_indices", [])
                if 0 <= int(value) <= 3
            ]
        return manager


def _lists_to_tuples(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_lists_to_tuples(item) for item in value)
    return value
