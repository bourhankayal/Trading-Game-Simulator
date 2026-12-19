from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    """All filesystem locations used by the application."""

    root: Path

    @classmethod
    def discover(cls) -> "ProjectPaths":
        return cls(Path(__file__).resolve().parents[1])

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def asset_dir(self) -> Path:
        return self.root / "assets" / "images"

    @property
    def market_db(self) -> Path:
        return self.data_dir / "trading_game.db"

    @property
    def news_db(self) -> Path:
        return self.data_dir / "news.db"

    @property
    def save_file(self) -> Path:
        return self.data_dir / "savegame.json"


DEFAULT_PATHS = ProjectPaths.discover()
DEFAULT_START_CASH = 100_000.0
