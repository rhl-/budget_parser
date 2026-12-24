import csv
from pathlib import Path

import pytest

from westchester_budgets import report_cards, trends

ROOT = Path(__file__).parent.parent


def test_headings_spread_over_rows_and_headings_on_one_row():
    spread = [["", "", "Part II - Tax Levy", ""], ["Code", "", "2012-2013", "2012-2013"], ["", "", "School Tax", "Permissible"],
              ["", "", "Levy Limit", "Exclusions"], ["010100", "ALBANY", 5.0, 1.0]]
    assert report_cards.headings(spread, "2012-13") == {("limit", "2012-13"): 2, ("exclusions", "2012-13"): 3}
    single = [["BEDS Code", "Tax Levy Limit w/o Exclusions 2024-25", "44774 Total Proposed Tax Levy 2025-26"], ["010100", 1, 2]]
    assert report_cards.headings(single, "2025-26") == {("limit", "2024-25"): 1, ("levy", "2025-26"): 2}


@pytest.mark.parametrize("limit, counted, words", [(100, 101, "at the cap"), (5_000_000, 2_000_000, "$3.0 million under the cap"),
                                                   (2_000_000, 5_000_000, "$3.0 million over the cap")])
def test_where_a_levy_stands(limit, counted, words):
    assert trends.stands({"limit": limit, "levy_counted": counted}) == words


def test_reported_budgets_equal_the_budget_books():
    with (ROOT / "data/tax_cap.csv").open() as handle:
        budgets = {r["school_year"]: int(r["budget"]) for r in csv.DictReader(handle) if r["beds_code"] == "661100"}
    assert budgets["2024-25"] == 347_487_639 and budgets["2025-26"] == 359_468_597


def test_every_district_and_year_is_there_once_or_twice():
    with (ROOT / "data/tax_cap.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    years = {}
    for r in rows:
        years.setdefault(r["beds_code"], set()).add(r["school_year"])
    assert len(years) == 39 and len({frozenset(v) for v in years.values()}) == 1  # Yonkers' voters do not vote on its school budget
