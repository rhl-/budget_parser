import csv
import re
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from westchester_budgets import bond_budgets, overspending
from westchester_budgets.model import Model, Period
from westchester_budgets.overspending import ASIDE, MOVES, PROGRAMS, Overspending, compare

from test_site import built  # noqa: F401

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def made():
    return Overspending(ROOT / "data", Model(ROOT / "data", ROOT / "reference"))


def years(*pairs):
    return [(Period.ending(2015 + i, 12), Counter(plan), Counter(spent)) for i, (plan, spent) in enumerate(pairs)]


def row(found, name):
    return next(r for r in found["rows"] if r["name"] == name)


def test_new_rochelle_matches_its_own_audits(made):
    """Original budget and actual, from the general fund statements in the city's 2024 (page 86) and 2025 (page 83) year-end financial reports."""
    found = made.page("city-of-new-rochelle")
    audited = {"Public safety": {2024: (60_903_420, 69_699_744), 2025: (65_458_236, 71_995_707)},
               "Employee benefits": {2024: (47_881_767, 54_904_643), 2025: (46_237_212, 58_557_450)},
               "Roads and transportation": {2024: (7_539_711, 5_706_295), 2025: (7_127_302, 5_990_606)}}
    for name, by_year in audited.items():
        for c in row(found, name)["years"]:
            if c["end"] in by_year:
                budget, spent = by_year[c["end"]]
                assert c["budget"] == pytest.approx(budget, rel=0.02) and c["spent"] == pytest.approx(spent, rel=0.01), (name, c["end"])


def test_accounts_go_to_the_headings_the_state_uses():
    assert overspending.municipal("3120", "1") == "Public safety"
    assert overspending.municipal("3120", "8") == overspending.municipal("9060", "8") == "Employee benefits"
    assert overspending.municipal("1990", "4") == ASIDE and overspending.municipal("1989", "4") == "General government"
    assert overspending.municipal("9710", "6") == overspending.municipal("9901", "9") == MOVES
    assert overspending.municipal("7410", "4") == overspending.municipal("8025", "4") == PROGRAMS
    assert overspending.school("A 2250.150-39-0000") == overspending.school("A2250.15") == "Special education"


def test_transfers_are_not_overspending():
    found = compare(years(({"Public safety": 100, MOVES: 10}, {"Public safety": 101, MOVES: 60})))
    assert found["total"]["last"]["over"] == 1 and found["total"]["times"] == 0


def test_one_cost_under_two_headings_is_joined_but_real_overspending_is_not():
    found = compare(years(*[({"Sanitation": 30, "Roads and transportation": 50, "Public safety": 400}, {"Sanitation": 45, "Roads and transportation": 36, "Public safety": 430})] * 4))
    assert found["joined"] == ["Roads and transportation; sanitation"]
    assert row(found, "Public safety")["times"] == 4
    assert row(found, "Roads and transportation; sanitation")["times"] == 0


def test_a_cost_that_moves_in_one_year_is_marked_and_not_counted():
    usual = ({"Sanitation": 30, "Public safety": 400, MOVES: 50}, {"Sanitation": 30, "Public safety": 400, MOVES: 50})
    found = compare(years(usual, usual, usual, (usual[0], {"Sanitation": 60, "Public safety": 400, MOVES: 22})))
    sanitation = row(found, "Sanitation")
    assert sanitation["last"]["moved"] and (sanitation["times"], sanitation["of"]) == (0, 3)
    assert found["total"]["last"]["moved"] and found["total"]["times"] == 0


def test_a_budget_is_only_compared_with_spending_for_the_same_dates(made):
    for place in made.model.governments:
        for period, *_ in [] if made.page(place)["why"] else made.years(place):
            assert period.end <= date.today() and period.end.month == made.model.governments[place].year_ends


def test_every_page_compares_or_says_why_not(built, made):
    assert not made.page("city-of-white-plains")["why"]
    for g in made.model.governments.values():
        text = (built / ("index.html" if g.kind == "county" else f"{g.id}.html")).read_text()
        section = re.search(r'<section[^>]* id="overspending">(.*?)</section>', text, re.S)[1]
        assert "There is no comparison here yet" in section or 'class="note cite">Sources: ' in section, g.id


def test_the_published_table_has_every_comparison(built, made):
    with (built / "data/overspending.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert {r["government"] for r in rows} == {g for g in made.model.governments if not made.page(g)["why"]}
    assert all(abs(int(r["spent"]) - int(r["adopted_budget"]) - int(r["over_budget"])) <= 1 for r in rows)


TABLE = """City General Fund
Summary of Operations and Changes in Fund Balance(1)
(000's Omitted)
   Adopted   Adopted   Actual   Actual
   Budget   Budget   (Unaudited)   (Audited)
   FY24-25   FY23-24   FY22-23   FY21-22
Expenditures:
  General Government Support   $ 50   $ 40   30   20
  Public Safety   50   40   30   20
  Transportation   -   1   1   1
  Culture and Recreation   1   1   1   1
  Home and Community Services   1   1   1   1
  Employee Benefits (3)   10   10   10   {benefits}
  Debt Service   5   5   5   5
Total Expenditures   117   98   78   58
"""


def test_a_bond_statement_gives_adopted_and_audited_years_only():
    found = bond_budgets.table(TABLE.format(benefits=10))
    assert [(c["year"], c["basis"], c["total"]) for c in found] == [(2025, "adopted", 117_000), (2024, "adopted", 98_000), (2022, "actual", 58_000)]
    assert found[0]["lines"]["Employee Benefits"] == 10_000 and found[0]["lines"]["Transportation"] == 0


def test_a_bond_statement_year_that_does_not_add_up_is_left_out():
    assert [c["year"] for c in bond_budgets.table(TABLE.format(benefits=90))] == [2025, 2024]


def test_the_school_table_in_a_bond_statement_is_not_the_citys():
    assert bond_budgets.table(TABLE.format(benefits=10).replace("City General Fund", "BOARD OF EDUCATION – GENERAL FUND")) == []


def test_yonkers_bond_statements_agree_with_its_reports_to_the_state(made):
    for period, _, spent in made.years("city-of-yonkers"):
        reported = made.spent["city-of-yonkers", f"{period.end:%Y-%m}"]
        assert spent["Employee benefits"] == pytest.approx(reported["Employee benefits"], abs=1000), period
        assert spent["Public safety"] == pytest.approx(reported["Public safety"], rel=0.02), period
