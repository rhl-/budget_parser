"""The rollover estimate: how each cost is priced, how the parts add up, and how it compares with what districts said."""
import csv
import re
from datetime import date

import pytest

from westchester_budgets import objects, prices, rollover, steps

from test_site import ROOT, built  # noqa: F401

HERE = "new-rochelle-city-school-district"


@pytest.fixture(scope="module")
def model():
    return rollover.Rollover(ROOT / "data", ROOT / "reference", prices.load(ROOT / "data/prices.csv"))


def test_accounts_are_split_by_how_they_are_priced():
    expected = {"A2110.12": "pay", "A9010.8": "pensions", "A9020.8": "teacher_pensions", "A9060.8": "health", "A2250.473": "charter",
                "A2250.49": "boces", "A1910.4": "insurance", "A1620.4": "plant", "A9901.96": "debt"}
    assert {a: rollover.school_part(a) for a in expected} == expected
    assert objects.part("A31201", "Personal Services") == "protection_pay" and objects.part("A90608", "Employee Benefits") == "health"
    assert objects.part("H51102", "Equipment and Capital Outlay") is None  # a building project


def test_errors_that_are_independent_partly_cancel():
    parts = [{"part": p, "next": 100, "low": 97, "high": 103} for p in ("pay", "social_security")]
    assert rollover.together(parts, 1) == pytest.approx((194, 200, 206))
    parts[1]["part"] = "health"
    assert rollover.together(parts, 1)[2] == pytest.approx(200 + 18**0.5)


def test_the_parts_add_up_to_last_years_budget(model):
    for place in model.cards:
        for year in (2016, 2026, 2027):
            estimate = model.school(place, year)
            if estimate:
                assert sum(p["base"] for p in estimate.parts) == pytest.approx(model.cards[place][year - 1]["budget"], abs=1)
                assert estimate.low <= estimate.middle <= estimate.high


def test_a_premium_is_not_used_before_it_was_out(model):
    # The state plan's January rate comes out in the autumn before, so half of a school year is still unknown in April.
    assert model.premium(date(2025, 7, 1), 12, date(2025, 4, 15))[1] == 0.5
    assert model.premium(date(2025, 1, 1), 12, date(2024, 12, 1)) == (pytest.approx(1.18), 0)


def test_savings_do_not_count_as_money_available(model):
    gap = model.gap(model.school(HERE, 2026))
    assert gap["savings"] == 7_594_662 and gap["allowed"] == 232_356_332  # the limit filed before the vote
    assert gap["low"] < 20_216_317 < gap["high"]  # what the district said its gap was


def test_estimates_are_close_to_the_rollovers_districts_published(model):
    test = model.stated_test()
    assert test["all"]["count"] >= 20 and test["all"]["miss"] < 1.2
    assert test["test"]["inside"] / test["test"]["count"] >= 0.7


def test_steps_are_worth_what_the_next_band_is_paid():
    # Three bands $10,000 apart: $2,000 more a year for each teacher, except in the last band, where most are at the top.
    assert steps.worth({"1-5": (10, 60_000), "6-10": (10, 70_000), "11-15": (10, 80_000)}) == pytest.approx(100 * 40_000 / 2_100_000)
    assert steps.worth({"1-5": (5, 60_000), "6-10": (5, 70_000), "11-15": (5, 80_000)}) is None  # too few people
    assert steps.rising([60, 80, 70], [1, 1, 1]) == [60, 75, 75]


def test_pay_runs_from_the_raise_alone_to_the_raise_with_every_step(model):
    pay = model.school_pay(HERE, 2026)
    assert pay.low == 2.75 and pay.high == pytest.approx(2.75 + model.step("661100", 2026)) and 1.5 < model.step("661100", 2026) < 2.5


def test_municipal_benefits_beat_assuming_inflation(model):
    test = model.municipal_test()
    assert test["benefits"] < test["benefits, inflation"]


def test_every_government_has_an_estimate_or_a_reason(built):
    with (ROOT / "data/places.csv").open() as handle:
        kinds = {r["place"]: r["kind"] for r in csv.DictReader(handle)}
    without = []
    for place, kind in kinds.items():
        text = (built / ("index.html" if kind == "county" else f"{place}.html")).read_text()
        section = re.search(r'id="rollover">(.*?)</section>', text, re.S)[1]
        if "There is no estimate for this" in section or "There is no estimate for the" in section:
            without.append(place)
        else:
            assert re.search(r'class="note cite">Sources: <a href="https://', section), place
    assert len(without) < 12


def test_rates_name_their_source():
    for path in (ROOT / "reference/rates").glob("*.csv"):
        with path.open(newline="") as handle:
            assert all(r["source"].startswith("http") for r in csv.DictReader(handle) if path.stem != "health_plans" or r["plan"] not in ("", "unknown")), path.name


def test_a_districts_own_rollover_is_used_in_place_of_our_estimate(model):
    years = {y["end"]: y for y in model.school_page("new-rochelle-city-school-district")["years"]}
    for end, cost, gap in ((2026, 379_684_914, 31_351_914), (2027, 391_624_081, 25_240_274)):
        own = years[end]["own"]
        assert (own["cost"], own["gap"], own["against"]) == (cost, gap, "above")
        assert years[end]["shown"]["middle"] == own["rise"]
    assert years[2025]["own"] is None and years[2025]["shown"] == years[2025]["rise"]


def test_a_published_cost_agrees_with_its_percentage(model):
    for r in model.stated:
        if r["cost"] and r["place"]:
            end = int(r["budget_year"][:4]) + 1
            assert (float(r["cost"]) / model.cards[r["place"]][end - 1]["budget"] - 1) * 100 == pytest.approx(float(r["rollover_percent"]), abs=0.06)


def test_every_bus_contract_names_a_real_place_and_its_source(model):
    assert set(model.bus_contracts) <= set(model.by_code.values())
    assert all(r["source"].startswith("https://") and r["said"] for r in model.bus_contracts.values())


def test_a_one_time_transfer_is_not_called_overspending(model):
    # New Rochelle moved $10.5 million to its capital fund in 2024-25, against $250,000 in the budget.
    assert model.school_page("new-rochelle-city-school-district")["over"] is None
    assert model.school_page("mount-vernon-school-district")["over"]["more"] > 5_000_000
