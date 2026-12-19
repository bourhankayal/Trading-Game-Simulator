import pytest

from trading_game.presentation.gui import _normalize_price_history


def test_price_history_is_aligned_by_day_and_normalized_to_percent():
    history = [(2, 110), (0, 100), (1, 105), (1, 106)]

    normalized = _normalize_price_history(history)

    assert [day for day, _, _ in normalized] == [0, 1, 2]
    assert normalized[0] == (0, 0.0, 100.0)
    assert normalized[1][1] == pytest.approx(6.0)
    assert normalized[2][1] == pytest.approx(10.0)


def test_price_history_ignores_non_positive_values():
    assert _normalize_price_history([(0, 0), (1, -2)]) == []
