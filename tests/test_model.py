from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from westchester_budgets.model import Model, Period, Statement, comparable, read_csv

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def model():
    return Model(ROOT / "data", ROOT / "reference")


def test_a_period_keeps_its_dates():
    village, city = Period.ending(2025, 5), Period.ending(2025, 12)
    assert (village.start, village.end) == (date(2024, 6, 1), date(2025, 5, 31))
    assert (village.label, village.dates) == ("2024-25", "June 2024 to May 2025")
    assert (city.start, city.label, city.dates) == (date(2025, 1, 1), "2025", "January to December 2025")
    assert Period.ending(2024, 2).end == date(2024, 2, 29)
    assert village.follows(Period.ending(2024, 5)) and not city.follows(village)


def test_only_like_figures_are_compared():
    def statement(year, basis="actual", funds="all"):
        return Statement("x", Period.ending(year, 12), basis, funds, "s", 1.0)

    assert comparable(statement(2025), statement(2024))
    assert not comparable(statement(2025), statement(2023))
    assert not comparable(statement(2025, basis="adopted"), statement(2024))
    assert not comparable(statement(2025), statement(2024, funds="general"))


def test_no_figure_was_lost_or_changed(model):
    """Every amount in the state's tables is in the model once, under its own dates."""
    source, held = defaultdict(float), defaultdict(float)
    ends = {(r["muni_code"], r["year"]): r["fiscal_year_end"] for r in read_csv(ROOT / "data/filings.csv") if r["filed"] == "true"}
    for r in read_csv(ROOT / "data/finances.csv"):
        source[model.by_muni[r["muni_code"]], ends[r["muni_code"], r["year"]]] += float(r["amount"])
    for s in model.statements:
        if s.source == "State Comptroller":
            held[s.government, s.period.end.isoformat()] += sum(x["amount"] for x in model.lines[s.id])
    assert source.keys() == held.keys()
    assert all(abs(source[k] - held[k]) < 0.01 for k in source)
    assert len({s.id for s in model.statements}) == len(model.statements)


def test_links_come_from_the_sources(model):
    shared = {m.id for m in model.municipalities.values() if len(m.governments) > 1}
    assert shared == {"harrison", "mount-kisco", "scarsdale"}
    assert model.linked("lies in", "village-of-mamaroneck") == ["town-of-mamaroneck", "town-of-rye"]
    assert "town-of-rye" not in model.towns_with_land and "town-of-ossining" in model.towns_with_land
    assert sum(model.compare_group(g) == "special" for g in model.governments) == 6


def test_years_with_different_months_are_not_added(model):
    assert model.together(model.municipalities["harrison"])
    assert not model.together(model.municipalities["scarsdale"])


def test_a_rate_needs_a_count_of_the_people_paid_for(model):
    def rate(name):
        return model.per_head(model.history(name)[-1])

    assert round(rate("city-of-new-rochelle").value) == 3354
    assert "outside its villages" in rate("town-of-greenburgh").reason
    assert "older students" in rate("pocantico-hills-central-school-district").reason


def test_a_mistaken_levy_is_not_compared(model):
    suspect = {(t["raised_in"], t["year"]) for t in model.taxes if t["suspect"]}
    assert suspect == {("city-of-yonkers", 2024), ("town-of-north-salem", 2024)}
    assert all(t["before"] is None for t in model.bills("town-of-north-salem", "north-salem-central-school-district")
               if t["government"] != "north-salem-central-school-district")
