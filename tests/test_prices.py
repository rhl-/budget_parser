from datetime import date

import pytest

from westchester_budgets import prices


def test_reading_an_answer():
    data = [{"year": "2025", "period": p, "value": v} for p, v in (("M11", "350.1"), ("M10", "-"), ("M13", "345.0"), ("M09", "349.5"))]
    assert prices.read({"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [{"data": data}]}}) == {
        (2025, 11): 350.1, (2025, 9): 349.5}
    with pytest.raises(prices.Refused, match="threshold"):
        prices.read({"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold"], "Results": {}})


def test_average_covers_the_figures_own_months():
    months = {(y, m): float(y) for y in (2024, 2025) for m in range(1, 13)}
    assert prices.average(months, date(2024, 7, 1), date(2025, 6, 30)) == 2024.5
    for m in (7, 8):
        del months[2024, m]
    assert prices.average(months, date(2024, 7, 1), date(2025, 6, 30)) == pytest.approx((4 * 2024 + 6 * 2025) / 10)
    del months[2024, 9]
    assert prices.average(months, date(2024, 7, 1), date(2025, 6, 30)) is None
