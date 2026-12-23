from pathlib import Path

import pytest

from westchester_budgets.budget_pdf import parse_money, read_budget
from westchester_budgets.checks import check

ROOT = Path(__file__).parent.parent
BOOKS = {
    "Budget_Book_Approved-24.pdf": ("2024-25", "2023-24", 1022, (347_487_639, 316_135_242, 31_352_397)),
    "Board_Adopted_Budget_Book_3-21-25.pdf": ("2025-26", "2024-25", 1085, (359_468_597, 347_485_714, 11_982_883)),
}


@pytest.fixture(scope="module", params=BOOKS)
def book(request):
    return read_budget(ROOT / request.param), BOOKS[request.param]


def test_book_adds_up_to_its_printed_totals(book):
    budget, (year, before, lines, total) = book
    assert (budget.proposed_year, budget.adopted_year) == (year, before)
    assert budget.of("grand_total")[0].amounts == total
    assert len(budget.of("line")) == len({r.code for r in budget.of("line")}) == lines
    assert check(budget).errors == []


def test_a_wrong_amount_is_caught():
    budget = read_budget(ROOT / "Budget_Book_Approved-24.pdf")
    budget.of("line")[5].proposed += 1
    assert not check(budget).verified


def test_wrapped_descriptions_and_titles():
    rows = {r.code: r for r in read_budget(ROOT / "Board_Adopted_Budget_Book_3-21-25.pdf").of("line")}
    assert rows["A 2250.145-04-0000"].description == "IDEA 611 CARRYOVER PSYCHOLOGIST - BARN"
    assert rows["A 2250.145-05-0000"].section == "PROGRAMS-STUDENTS W/ DISABILITIES"
    assert rows["A 1964.400-39-0000"].section == "REFUND ON PROPERTY TAXES(CERTIORARI)"


@pytest.mark.parametrize("text, value", [
    ("1,234", 1234), ("$5", 5), ("(7,000)", -7000), ("-$40,460", -40460), ("($3)", -3),
    ("-", 0), ("1,23", None), ("(5", None), ("BOE", None),
])
def test_parse_money(text, value):
    assert parse_money(text) == value
