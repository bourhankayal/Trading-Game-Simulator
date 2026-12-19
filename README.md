# Trading Game Simulator

**Market Rivals** is a Python desktop simulator for exploring how execution costs, position sizing and market shocks affect trading strategies. Trade 50 instruments across five asset groups, compete with three rule-based investors, or backtest a strategy against a buy-and-hold portfolio with the same starting allocation.

[Quick start](#quick-start) · [Research example](#research-example) · [Game guide](docs/GAME_GUIDE.md) · [Architecture](docs/ARCHITECTURE.md)

## Quick start

Use Python 3.11+ with Tkinter. From the repository root, create a virtual environment and activate it.

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS or Linux
# source .venv/bin/activate
```

```bash
python -m pip install -e ".[dev]"
python -m trading_game --seed 42
```

The bundled SQLite databases support offline play. Choose **New Game**, select a save slot and place an order. Advance one day with **NEXT** and compare your return with the prudent, momentum and contrarian portfolios in **RIVALS**.

For a terminal session, run `python -m trading_game --ui cli --seed 42`.

## Research example

**How does a moving-average strategy behave when a trend reverses?** A reproducible test uses 70 synthetic daily prices rising from 100 to 140 and falling to 111. The strategy goes long when the five-day average exceeds the twenty-day average and short when the relationship reverses. It allocates 10% of a $100,000 portfolio, with an 8% stop, a 20% profit target and a 20-day holding limit.

| Portfolio | Ending value | Return |
| --- | ---: | ---: |
| Long/short strategy, including fees and slippage | $102,670.70 | +2.67% |
| Buy and hold, $10,000 invested and $90,000 in cash | $101,100.00 | +1.10% |

The strategy closed four trades with a maximum portfolio drawdown of 0.60%. This single synthetic path illustrates the accounting mechanics. Signals and fills use the same day's price, and the benchmark excludes trading costs.

[Inspect the strategy and benchmark calculation](tests/test_trader.py#L133) or reproduce the scenario with

```bash
python -m pytest tests/test_trader.py::test_structured_backtest_has_benchmark_metrics_and_trade_log
```

## Market model

| Component | Implementation |
| --- | --- |
| Instruments | 10 each of equities, bond ETFs, broad and sector ETFs, real estate and commodity futures |
| Price formation | Daily stochastic returns with asset-specific drift and volatility, temporary news shocks and cross-asset spillovers |
| Liquidity | Volume-sensitive slippage, fees, trade impact and a shared supply limit across portfolios |
| Risk | Short collateral, borrowing costs, margin calls, trailing stops and paired exit orders |
| Strategy lab | Moving averages, RSI and momentum rules, paper trading, equity curves, drawdowns and transaction logs |

The supply model compares current quantity with a base of 100. A shortage raises the price target and a surplus lowers it. Commodity shocks receive a 1.6× multiplier on the log adjustment. This is a simulation parameter. Futures open interest serves as a proxy for available units.

## Development

The simulation engine runs independently of the Tkinter interface. The [domain](trading_game/domain) contains the market, portfolio, strategies and rivals. The [application layer](trading_game/application/game.py) coordinates trades and daily updates. [Infrastructure](trading_game/infrastructure) handles SQLite, optional Yahoo Finance refreshes and JSON saves.

Run the full suite with `python -m pytest`. Tests cover execution, portfolio accounting, strategy evaluation, rival decisions and save restoration.

## Credits

Original five-person project by Malek Ait-Mokhtar, Alexis Sdika, Matthieu Bardin, Bourhan Kayal and Alexandre Camps.
