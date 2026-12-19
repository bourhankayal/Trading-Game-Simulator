from __future__ import annotations

import argparse

from trading_game.bootstrap import create_game
from trading_game.config import DEFAULT_START_CASH


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Turn-based trading game")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--cash", type=float, default=DEFAULT_START_CASH)
    parser.add_argument("--name", default="Player")
    parser.add_argument("--ui", choices=("tk", "cli"), default="tk")
    parser.add_argument("--refresh-news", action="store_true")
    parser.add_argument("--refresh-market-data", action="store_true")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    game = create_game(
        args.seed,
        args.cash,
        update_news=args.refresh_news,
        update_market_data=args.refresh_market_data,
        player_name=args.name,
    )
    if args.ui == "cli":
        game.loop()
        return
    from trading_game.presentation.gui import TkDashboard
    TkDashboard(game).run()


if __name__ == "__main__":
    main()
