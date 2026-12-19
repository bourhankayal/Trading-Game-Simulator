# Architecture

## Dependency direction

```text
presentation -> application -> domain
                     ^
                     |
              infrastructure
```

The domain contains no Tkinter, SQLite, Yahoo Finance or project-path knowledge. Infrastructure implements persistence and external-data concerns. `bootstrap.py` is the only place that assembles concrete dependencies.

## Packages

### `trading_game.domain`

- `models.py`: `Asset`, `Trade` and `NewsEffect` data structures.
- `market.py`: deterministic market simulation and price queries.
- `portfolio.py`: positions, trading costs, bank operations and valuation.
- `opponents.py`: AI profiles, public-price observations, bounded daily decisions and ranking data.

### `trading_game.application`

- `game.py`: commands, player/rival progression and coordination. It accepts a market and a market factory rather than opening databases itself.

### `trading_game.infrastructure`

- `sqlite_repositories.py`: explicit SQLite reads and news cooldown persistence.
- `yahoo_news.py`: optional network refresh. This module never runs a refresh on import.

### `trading_game.presentation`

- `gui.py`: Tkinter dashboard.
- `dashboard.py`: curses terminal dashboard.
- `Tutorial.py`: tutorial overlay.

The existing GUI is kept functionally intact in this first structural refactor. Its dependencies and resource paths now point inward through the new package and central configuration.

## Filesystem policy

- Code resolves paths through `ProjectPaths`; it does not depend on the process working directory.
- Canonical databases live in `data/`.
- Images live in `assets/images/`.
- Generated Python caches and SQLite journal files are ignored.

## Compatibility

Imports such as `game.models.game_player.Portfolio` remain valid through small adapters. They are deprecated for new development but prevent an immediate breaking change for existing consumers.

## Further decomposition

The Tkinter dashboard is still large. Future UI work can split individual pages into view classes without touching domain or infrastructure code. This is now possible because business behavior has been removed from UI and persistence modules.

