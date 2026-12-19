# Trading Game Simulator user guide

A continuous financial confrontation game. The player trades a predefined asset universe, reacts to market news, develops a specialist organization and competes against rival portfolios for market dominance.

## Architecture

The project follows explicit dependency boundaries:

```text
trading_game/
  application/      # use cases and command orchestration
  domain/           # market, portfolio and business entities
  infrastructure/   # SQLite and Yahoo Finance adapters
  presentation/     # Tkinter and terminal interfaces
  bootstrap.py      # dependency assembly
  config.py         # filesystem locations
```

The `game/` package only contains backward-compatible imports for the original module names. New code should import from `trading_game`.

Data, visual resources and documentation are kept outside the Python packages:

```text
assets/images/      # application images
data/               # SQLite databases
docs/               # project brief and supporting material
tests/              # isolated automated tests
```

See [Architecture](ARCHITECTURE.md) for the design rules.

## Installation

```bash
python -m venv .venv
```

Windows:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

macOS/Linux:

```bash
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

No `PYTHONPATH` modification is required.

## Run

Tkinter interface:

```bash
python -m trading_game
```

The start screen asks for a player name. The reserved tester names `BK` and
`Freeze` enable administrator test mode: the progression tree is revealed and
all upgrades are activated without deducting cash. The identity and test mode
survive save/load. To resume a tester save in the desktop app, put your own
access code on one line in `data/admin_code.local`. Git ignores this local file.

Terminal interface:

```bash
python -m trading_game --ui cli --seed 42
```

Refreshing Yahoo Finance news is an explicit operation:

```bash
python -m trading_game --refresh-news
```

Refreshing cached daily volumes and total market quantities is also explicit:

```bash
python -m trading_game --refresh-market-data
```

The assets screen shows Yahoo's current-session volume and the cached total
quantity. For equities and REITs, total quantity means outstanding shares; for
funds and bond ETFs, fund units; for commodity futures, open interest. The
positions screen derives the player's ownership percentage from that quantity.
Missing Yahoo fields are displayed as `N/A`.

Each run records that total quantity as a base-100 supply reference. Ordinary
trades only transfer existing units and do not change the index. When a future
production or consumption system changes total quantity, the Brownian market
progressively applies only the unapplied scarcity effect: more supply pressures
the price down and less supply pressures it up. The unbounded target uses a
convex log curve (`0.5x + 0.25x|x|`) so extreme shortages and surpluses accelerate
instead of flattening. Commodities receive a `1.6x` King-law gameplay multiplier.
Transmission starts over five days and is limited to approximately `10%` per day;
large shocks therefore take longer but are eventually applied in full. The ASSETS
table displays total quantity and the live supply index together.

The ASSETS page can filter by search text and asset type. Every displayed field
can be sorted directly from its column heading. Double-clicking an asset returns
to the dashboard with that type and ticker selected in both the order bar and
market chart.

Normal imports and test runs never perform network calls or rewrite databases.

## Saving a game

The graphical interface provides three local save slots and automatically saves
the active session after every important action and when the window closes. New
games must be assigned to a slot; replacing or deleting an occupied slot requires
confirmation. On the next launch, select **CONTINUE GAME** and choose a slot.
Files are stored as `data/savegame_slot_1.json` through
`data/savegame_slot_3.json` and are intentionally excluded from Git. A legacy
`data/savegame.json` is copied into Slot 1 automatically when possible.

The terminal interface also supports `SAVE` and `LOAD` commands. Mutating CLI
commands are autosaved after they complete successfully.

## Achievements

The graphical dashboard includes an **ACHIEVEMENTS** page with 45 optional milestones
across Trading, Diversification, Performance, Progression and Finance. Each
achievement shows its current progress, point value and unlock day. Unlocks are
stored with the saved game and never disappear if a portfolio metric later
falls below its target.

## Order assistance

The order bar shows the maximum quantity currently available to buy and sell,
with 25%, 50% and maximum shortcuts for both sides. Orders representing at
least 5% of total portfolio value require confirmation and display estimated
execution price, fees, slippage, total cost or proceeds, and resulting
ownership before execution.

## AI rivals

Every game includes three transparent computer-controlled competitors with the
same starting cash and trading conditions as the player. Ariane follows a
prudent bond-and-ETF allocation, Milo trades short-term momentum, and Sofia
buys dips and takes profit on rebounds. Each rival can make up to three trades
per market day using only visible price history. They receive one opportunity
after the daily market update and may also react after a player order, without
automatically copying it. Buy signals are checked against a shortlist of up to
five opportunities so an unaffordable favorite does not block a valid trade.
The **RIVALS** page shows the live ranking, returns, cash, positions, daily trade
count, recent decisions and a compact view of each competitor's progression tree.
Ariane develops Market Maker, Milo develops Trader Pro and Sofia develops
Business. They follow the same fixed prices, days, market-activity requirements
and cooldowns as the player, pay every upgrade from their own cash and can buy at
most one upgrade per day. Before buying, they estimate fees, slippage, financing,
savings, challenge rewards and decision-quality benefits over a strategy-specific
horizon, then require projected value equal to at least 125% of the price. The
Risk Office has a real behavioural effect: it expands the opportunity shortlist
and rejects trend signals that do not cover estimated execution costs. Each
strategy also protects a different cash reserve for risk and future progression;
valuations, purchases and specialization choices are visible on the RIVALS page.
Rivals also have independent seeded casino and Recovery Arcade states. They use
the same 105% payouts and wealth-based limits as the player. Casino stakes are
limited to 0.2%/1% of capital below $50k, 0.1%/0.5% from $50k to $200k and
0.05%/0.25% above $200k (per game/per day, rounded to $100). Arcade rewards use
the same tiers at one quarter of those casino caps. Ariane gambles rarely, Milo more often and Sofia
becomes more willing when behind; none may spend its protected trading reserve.
Arcade performance is generated from visible profile-specific click, reaction
and memory skills, never from the player's result. Every gain or loss is shown
in recent rival activity. Rival portfolios
and observations are included in automatic saves; older saves create a fresh,
fair rival field when first loaded.

The main dashboard also keeps a compact live ranking below the market charts.
The **POSITIONS** page combines performance metrics, allocation charts,
the ten most recent trades and the filterable positions table. Runtime output
remains available on a separate **TERMINAL** page for development diagnostics.

## Market flashes

New market events open an explanatory flash showing the affected asset,
directional pressure, signal strength, drift adjustment, volatility multiplier
and duration. The game waits for the player to close the flash before continuing,
including during Auto-Next. The **NEWS FLASH** switch on the dashboard disables
these popups without removing events from the NEWS history, and the preference is
stored with the saved game.
Double-clicking an active or archived news row returns to the dashboard with its
affected asset selected in the order bar and market chart.

## Brain teasers

Every 40 market days, starting on day 40, the dashboard pauses for an optional milestone brain
teaser. The player chooses Easy, Intermediate or Difficult for a cash reward
equal to 1%, 2.5% or 5% of total portfolio value at the start of the challenge.
The built-in deck contains 150 original or reworked questions—50 per level—on
patterns, arithmetic, probability, deduction, optimization, combinatorics,
strategy, graph theory and number theory. Each multiple-choice question allows
one attempt, shown as a single heart. Skipping or revealing the explained
solution forfeits the reward. Active questions, attempted answers, used questions and the
next milestone are saved, preventing reloads from rerolling a challenge.

Rivals resolve their own independent challenge at the same milestones. Prudent
chooses Easy/Intermediate/Difficult with 25%/45%/30% weights and succeeds with
95%/90%/85% chances. Momentum uses 20%/40%/40% and 90%/85%/75%; Contrarian uses
15%/35%/50% and 85%/75%/65%. These profiles produce expected milestone bonuses
of 2.53%, 2.53% and 2.41% of their respective portfolio values. Every result is
shown in that rival's recent activity and persisted in the save.

## Organization progression

The progression tab stays hidden for the first 55 market days so a new player
can discover the simulation without upgrade assistance. The player then starts
at the center with the $2,000 First Ledger. Buying it independently reveals a
universal General branch and a specialization portal for Market Maker, Trader
Pro, Business or Journalist; General upgrades never gate the chosen specialist
path. Only an acquired node and its immediately reachable successor reveal their
details, while later upgrades remain hidden behind `???`. Bought upgrades spend
portfolio cash and apply saved improvements to fees, slippage, credit, savings
or analysis rewards.

The simulation has no deadline and does not stop at $1,000,000. Long-term play is
centered on developing the organization and confronting rival portfolios; an
explicit acquisition and takeover system is the next confrontation layer.

Trader Pro now begins with a real Technical Analysis Station. It stores market
price history in the save and calculates moving averages, RSI, Bollinger bands,
short- and medium-horizon momentum, annualized volatility, recent support and
resistance. The interface separates a fast explanation from detailed bullish,
bearish and contradictory signals, risk sizing references and an overlay chart.
Its scanner ranks readable setups but never uses future prices or presents the
result as certainty. A Momentum rival owning the same tool must confirm recent
momentum with aligned 5- and 15-day averages; the upgrade is valued from its
observable reduction in selection error rather than from a hidden information
advantage.

The remaining Trader Pro tiers are operational rather than cosmetic. The
**TRADING TOOLS** window provides long and short stop-loss/take-profit pairs,
OCO cancellation, limit entries/exits, trailing stops, expiry and orders split
across successive market days. Open orders and short positions also appear on
the Positions page. Short proceeds remain locked as collateral, aggregate short
exposure is capped at 50% of equity, borrowed units count against global supply
and cost 3% annually until covered. Margin purchases are capped at 1.5x gross
exposure, cost 8% annually and face a 25% maintenance ratio with forced partial
liquidation.

The Algorithm Laboratory accepts a sandboxed market rule language, never Python.
Its visual builder produces readable multiline strategies with distinct long and
short entry/exit rules, up to five MA, RSI or momentum conditions per section,
position sizing, stop-loss, target, trailing stop and maximum holding period. A
monospaced editor adds line numbers, syntax colours and precise validation errors.
The backtest uses only history already seen by the player and displays the equity
curve against buy-and-hold, return, drawdown, win rate, long/short contribution
and the complete transaction log, optionally including current fees and slippage.
Backtests are launched from a selected, named saved strategy rather than from an
unattached editor draft. Up to twelve reports remain on that strategy's sheet,
including its code and execution log, while the latest named strategy curves are
normalized to an index of 100 and overlaid for direct comparison.
Saved strategies support explicit revisions, paused duplicates and reversible
archiving. Editing preserves earlier backtests with their original code snapshot.
Active/paused and archived strategies have separate lists, and the comparison
table ranks their latest reports with the documented score `alpha - 0.5 ×
drawdown + 0.05 × win rate`. The global emergency control only pauses active
strategies after confirmation; it never deletes code or results.
Each strategy has its own budget, daily order limit, loss limit, paper/live mode
and log. Quantitative Infrastructure raises the active-strategy limit from one
to three. A global daily-loss limit, exposure ceiling and kill switch supervise
all live algorithms. Legacy one-line rules remain loadable for save compatibility.
Orders, shorts, margin balances, algorithms, paper portfolios and risk settings
are all persisted. In the interface, opening a borrowed position is labelled
`SELL SHORT`; closing it is explicitly `BUY BACK / CLOSE`.

The **Journalist** specialization is also operational rather than a collection
of unrelated fee or challenge bonuses. Public news remains available to every
player, but exact drift, volatility, duration and cumulative impact require the
News Analysis Desk. Later tiers unlock fallible one-day-ahead source leads,
five-day verification, and $3,000 investigations that take three or four days
and inspect the following seven-day rolling news schedule. The schedule and all
private results are fixed by the seeded simulation and saved before they can be
used, so reloads cannot reroll intelligence.

The Editorial Desk adds reputation, disclosed or concealed conflicts of
interest, temporary sentiment articles and economically motivated rival
commissions priced at 30–40% of their estimated benefit. Published articles can
be a Flop, Regular, Hit or Viral result; they earn reputation-sensitive editorial
revenue and track both each article's reads and the newspaper's persistent reader base,
plus aggregate newspaper statistics. The reader base is currently a tracking metric only:
it does not grant an additional market or cash bonus.
Unsupported articles can backfire and concealed self-promotion can trigger a
fixed penalty. Sector Intelligence reveals smaller scheduled spillovers—indirect
reactions caused by a primary event—on related assets. The Global News Agency
lets the player keep a report exclusive, negotiate a private sale through
acceptance, counter-offer or refusal, or release it publicly. A buyer queues the
information for a later constrained decision instead of trading instantly.
Normal market events
now generally last three to eight days and separate a first-day shock from a
smaller persistent drift; the primary announcement targets only a 50–70%
probability of moving in its announced direction on day one, never certainty.

## Casino

The graphical dashboard includes a dark-themed **CASINO** lounge using only
fictional portfolio cash. It currently offers European roulette, slots, an
over/under dice table, coin flips, high card and interactive blackjack with
hit, stand and double-down decisions. Every game shows its payout rules, shares
one configurable wager and records recent plays plus session statistics. Slow,
visual reveals can be switched between Cinematic, Normal, Fast and Turbo speed,
or accelerated while they run. Cards, dice, coins and slot reels are drawn on
the table instead of being reduced to text. Roulette has a complete animated
European wheel, cumulative chips, inside bets (straight, split, street, corner,
six line, trio and first four) and every standard outside bet. Casino history,
statistics, active blackjack hands, pending animated rounds and random-generator
state are included in automatic saves, so reloading cannot reroll a result or
cancel a reserved wager. Payouts target a player-friendly 105% theoretical
return, balanced by wealth-based per-game and daily wagering limits plus a
maximum of 20 games per market day. The limits are respectively 0.2%/1% below
$50k, 0.1%/0.5% from $50k to $200k and 0.05%/0.25% above $200k; both amounts are
rounded to the nearest $100 with a $100 minimum. Roulette combinations and
blackjack doubles consume the cash allowance, but a double is not a new game.

The separate **RECOVERY ARCADE** offers three no-wager skill games: a timed
clicker, a reaction test and a nine-figure memory sequence. Rewards are deliberately small
and subject to wealth-sensitive limits. The arcade remains available at every
wealth level: its per-game and daily reward caps are exactly one quarter of the
current casino limits. The clicker pays $0.25 per click, capped at a $12.50 base
reward per round before the arcade cap is applied.

## Tests

```bash
python -m pytest
```

## Game rules

- Start with $100,000 by default (still editable); the confrontation has no final day or fixed wealth target.
- Buy and sell stocks, bonds, real estate, ETFs and commodities.
- Prices evolve daily according to each asset's drift and volatility.
- News can temporarily affect returns and volatility.
- Trading includes fees, slippage and permanent market impact.
- Savings earn interest; loans accrue interest and have a fixed limit.
- Compete against three AI portfolios in a live local ranking.
- Solve an optional one-chance brain teaser every 40 market days, starting on day 40.
- Optionally risk portfolio cash in six transparent casino mini-games.
- Earn limited recovery cash through three no-wager skill games.
- Develop a specialization and outgrow the rival portfolios over a continuous run.

## Original team

- Malek AIT-MOKHTAR
- Alexis SDIKA
- Matthieu BARDIN
- Bourhan KAYAL
- Alexandre CAMPS
