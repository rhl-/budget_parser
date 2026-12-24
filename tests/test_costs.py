import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

from westchester_budgets import prices

ROOT = Path(__file__).parent.parent


def test_the_statewide_file_agrees_with_the_detailed_one():
    detailed, wide = defaultdict(int), defaultdict(int)
    with (ROOT / "data/accounts/spending.csv").open() as handle:
        for r in csv.DictReader(handle):
            detailed[r["beds_code"][:6], r["year"]] += int(r["amount"])
    with (ROOT / "data/accounts/statewide.csv").open() as handle:
        for r in csv.DictReader(handle):
            wide[r["beds_code"], r["year"]] += int(r["amount"])
    assert len({d for d, _ in wide}) > 650
    assert all(wide[key] == amount for key, amount in detailed.items())


def test_a_school_year_needs_all_four_quarters():
    quarters = {(2024, 9): 6.0, (2024, 12): 7.0, (2025, 3): 8.0, (2025, 6): 9.0}
    year = date(2024, 7, 1), date(2025, 6, 30)
    assert prices.average(quarters, *year, quarters=True) == 7.5
    del quarters[2025, 6]
    assert prices.average(quarters, *year, quarters=True) is None


def test_quarters_are_read_by_their_last_month():
    answer = {"status": "REQUEST_SUCCEEDED", "message": [], "Results": {"series": [{"data": [{"year": "2025", "period": "Q03", "value": "7.26"}]}]}}
    assert prices.read(answer) == {(2025, 9): 7.26}
