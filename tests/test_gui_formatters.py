import pytest

from trading_game.presentation.gui import (
    TkDashboard,
    _admin_save_code_is_valid,
    _admin_save_requires_code,
    _annualized_trend_percent,
    _annualized_volatility_percent,
    _format_supply_quantity,
)
from trading_game.domain.models import Asset


def test_market_metrics_are_annualized_with_the_correct_formulas():
    assert _annualized_trend_percent(0.001) == pytest.approx(44.0251, rel=1e-4)
    assert _annualized_volatility_percent(0.01) == pytest.approx(19.1049, rel=1e-4)


def test_only_admin_saves_require_the_exact_access_code(tmp_path, monkeypatch):
    path = tmp_path / "code"
    monkeypatch.setattr("trading_game.presentation.gui.ADMIN_CODE_FILE", path)
    assert not _admin_save_code_is_valid("sample")
    path.write_text("sample\n", encoding="utf-8")
    assert _admin_save_requires_code("BK")
    assert _admin_save_requires_code(" freeze ")
    assert not _admin_save_requires_code("Player")
    assert _admin_save_code_is_valid("sample")
    assert _admin_save_code_is_valid(" sample ")
    assert not _admin_save_code_is_valid("incorrect")
    assert not _admin_save_code_is_valid(None)


def test_supply_quantity_formatter_shows_a_base_100_index():
    asset = Asset(1, "Stock", "Example", "AAA", 0, 0, 10, 1_000, 900)
    asset.initial_total_units = 1_000
    assert _format_supply_quantity(asset) == "900  |  90.0"


def test_fast_auto_next_disables_news_flash_once(monkeypatch):
    class Speed:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

    dashboard = TkDashboard.__new__(TkDashboard)
    dashboard.speed_var = Speed(301)
    dashboard.news_flash_enabled = True
    dashboard.root = object()
    events = []
    dashboard._update_news_flash_button = lambda: events.append("button")
    dashboard._print_to_log = lambda message: events.append(message)
    dashboard._autosave = lambda: events.append("save")
    monkeypatch.setattr(
        "trading_game.presentation.gui.messagebox.showinfo",
        lambda title, message, **kwargs: events.append((title, message)),
    )

    dashboard._disable_news_flash_for_fast_auto_next()
    assert dashboard.news_flash_enabled is True
    assert events == []

    dashboard.speed_var.value = 300
    dashboard._disable_news_flash_for_fast_auto_next()
    assert dashboard.news_flash_enabled is False
    assert events == [
        "button",
        "News Flash automatically disabled for high-speed Auto-Next",
        (
            "News Flash disabled",
            "News Flash disabled automatically because Auto-Next speed is 300 ms or faster.",
        ),
        "save",
    ]

    dashboard._disable_news_flash_for_fast_auto_next()
    assert len(events) == 4
