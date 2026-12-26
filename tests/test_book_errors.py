"""Books whose own figures do not agree: let through with a note, and only for the errors listed."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from westchester_budgets import book_errors
from westchester_budgets.municipal_pdf import Line, MunicipalBudget, Total

ROOT = Path(__file__).parent.parent
BOOKS = json.loads(book_errors.LISTING.read_text())["books"]


def budget(*wrong):
    lines = [Line(1, "A", "1010", "100", "Pay", Decimal(10), "", "expense")]
    return MunicipalBudget("", "2020", lines=lines, totals=[Total(1, name, Decimal(12), after=lines[0]) for name in wrong], remarks=["it is short", "it is a scan"])


BOOK = {"problems": ["page 1: TOTAL: printed 12 does not match the lines above it"], "explains": ["it is short"]}


def test_a_book_passes_only_with_the_errors_listed_for_it():
    passed = book_errors.excuse(budget("TOTAL"), BOOK)
    assert passed.problems() == [] and passed.remarks == ["it is a scan"]
    assert len(book_errors.excuse(budget("TOTAL", "GRAND TOTAL"), BOOK).problems()) == 2
    assert book_errors.excuse(budget("TOTAL"), None).problems()
    assert book_errors.excuse(None, BOOK) is None


def test_the_notes():
    assert book_errors.note({"page": 67, "what": "the clerk", "printed": 1200, "lines": 1000, "where": "on page 70"}) == (
        "Page 67 prints $1,200 for the clerk, but the amounts on page 70 add up to $1,000, which is $200 less.")
    assert book_errors.note({"page": 7, "what": "parks", "printed": 1000, "lines": 1200, "year": "2023-24"}) == (
        "Page 7 prints $1,000 for parks for FY2023-24, but the lines add up to $1,200, which is $200 more.")
    assert book_errors.note({"page": 5, "what": "fuel", "left_out": 4000, "total_page": 9}) == "The $4,000 for fuel on page 5 is not in the total on page 9."
    assert book_errors.note({"page": 5, "what": "fuel", "left_out": 4000, "total_page": 5}) == "The $4,000 for fuel on page 5 is not in the total on the same page."
    assert book_errors.note({"page": 55, "what": "from savings", "twice": 75000}) == "The total on page 55 counts the $75,000 from savings twice."


def test_one_switch_takes_them_all_off(tmp_path):
    listing = tmp_path / "errors.json"
    listing.write_text(json.dumps({"show": False, "books": BOOKS}))
    assert book_errors.listed(listing) == {}


@pytest.mark.parametrize("book", BOOKS, ids=lambda b: b["file"][:-13])
def test_every_book_listed_is_published_with_its_notes(book):
    if not book_errors.listed():
        pytest.skip("switched off")
    for folder in ("municipal", "budgets"):
        for r in json.loads((ROOT / "data" / folder / "report.json").read_text()):
            if r.get("file") == book["file"]:
                assert r["verified"] and r["book_errors"][:len(book["errors"])] == book_errors.notes(book["file"])
                assert (ROOT / "data" / folder / r["place"] / f"{r['budget_year']}.csv").exists()
                return
    pytest.fail("not in a report")
