import csv
import io
import urllib.error
from decimal import Decimal
from pathlib import Path

import pytest

from westchester_budgets import finder, five_columns

ROOT = Path(__file__).parents[1]
EDGES = (330, 380, 430, 500, 550)


def row(label, *amounts):
    words = [(40 + 30 * i, 65 + 30 * i, w) for i, w in enumerate(label.split())]
    return words + [(x - 20, x, a) for x, a in zip(EDGES, amounts) if a]


def page(*rows):
    return [row("CITY SCHOOL DISTRICT"), row("BUDGET ACTUAL BUDGET EXPENSES BUDGET"), *rows]


PAGES = [
    page(row("1010 - BOARD OF EDUCATION"),
         row("400 CONTRACTUAL EXPENSES", "10", "11", "12", "13", "14"),
         row("501 SUPPLIES AND MATERIALS", "1", "", "3", "4", "5"),
         [(360, 380, "2")],  # a cell printed a little below its row
         row("TOTAL", "11", "13", "15", "17", "19")),
    page(row("2110 - TEACHING"),
         row("120/121 INSTRUCTIONAL SALARIES"),
         row("NRHS", "100", "110", "120", "130", "140"),
         row("ALMS", "50", "60", "70", "80", "90"),
         row("INSTRUCTIONAL SALARIES", "150", "170", "190", "210", "230"),  # a total that is not called one
         row("9901.930 - TRANSFER TO SCHOOL LUNCH", "5", "5", "5", "5", "5"),
         row("TOTAL BUDGET", "166", "188", "210", "232", "254")),
]


def test_every_line_once_and_every_total_left_out():
    book = five_columns.read(PAGES)
    assert [(x.function, x.object, x.amounts[4]) for x in book.lines] == [
        ("1010", "400", 14), ("1010", "501", 5), ("2110", "120", 140), ("2110", "120", 90), ("9901", "930", 5)]
    assert book.sums() == book.total and not book.off and not book.unmatched
    assert book.lines[1].amounts[1] == 2


def test_a_misread_figure_is_pointed_out_by_its_total():
    pages = [page(*PAGES[0][2:4], row("501 SUPPLIES AND MATERIALS", "1", "2", "3", "4", "80"), PAGES[0][6]), PAGES[1]]
    [off] = five_columns.read(pages).off
    assert (off.column, off.printed, off.missing) == (4, 19, -75)


def test_new_rochelle_2021():
    with (ROOT / "data/budgets/new-rochelle-city-school-district/2021-22.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    for year, reported in (("2021-22", 290_659_689), ("2020-21", 283_930_535)):
        assert abs(sum(Decimal(r[year] or 0) for r in rows) - reported) <= 3
    health = sum(Decimal(r["2021-22"]) for r in rows if r["function"] == "9060")
    assert health == 33_585_479  # printed as that account's total


@pytest.mark.parametrize("server, body, allowed", [
    ("AmazonS3", b"<Error><Code>AccessDenied</Code></Error>", True),  # how that storage says "no such file"
    ("nginx", b"<Error><Code>AccessDenied</Code></Error>", False),
    ("AmazonS3", b"blocked", False),
])
def test_storage_without_robots_rules(monkeypatch, server, body, allowed):
    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {"Server": server}, io.BytesIO(body))

    monkeypatch.setattr(finder.urllib.request, "urlopen", refuse)
    browser = finder.Browser(wait=0)
    if allowed:
        assert browser.allowed("https://files.example.org/a.pdf")
    else:
        with pytest.raises(finder.Refused):
            browser.allowed("https://files.example.org/a.pdf")
