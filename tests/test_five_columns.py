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


def scan(supplies="5,000", total="19,000", last="0"):
    return [page(row("1010 - BOARD OF EDUCATION"),
                 row("400 CONTRACTUAL EXPENSES", "10,000", "11,000", "12,000", "13,000", "14,000"),
                 row("501 SUPPLIES AND MATERIALS", "1,000", "2,000", "3,000", "4,000", supplies),
                 row("DUES", "0", "0", "0", "0", last),
                 row("TOTAL", "11,000", "13,000", "15,000", "17,000", total)),
            page(row("TOTAL BUDGET", "11,000", "13,000", "15,000", "17,000", "19,000"))]


@pytest.mark.parametrize("readings", [
    [scan("8,000"), scan("8,000"), scan()],  # most readings are wrong, but one makes the total come out
    [scan(total="10,000"), scan(total="10,000"), scan()],
    [scan(last="7"), scan(last="7"), scan()],  # a dash read as a digit
])
def test_a_scan_is_settled_by_its_totals(readings):
    book = five_columns.read_scan(readings)
    assert book.sums()[4] == 19_000 and not book.off


def test_a_figure_no_reading_got_right_stays_wrong():
    offs = five_columns.read_scan([scan("8,000"), scan("6,000")]).off
    assert offs and {x.column for x in offs} == {4}


def test_new_rochelle_2023_scan():
    """The scanned 2023-24 book against the 2024-25 book, which has text and prints 2023-24 beside its own year."""
    folder = ROOT / "data/budgets/new-rochelle-city-school-district"
    books = []
    for name in ("2023-24", "2024-25"):
        with (folder / f"{name}.csv").open() as handle:
            books.append(list(csv.DictReader(handle)))
    for function in ("2110", "2250", "5540", "9020", "9060"):
        a, b = (sum(Decimal(r["2023-24"] or 0) for r in rows if r["function"] == function) for rows in books)
        assert a == b, function
    assert abs(sum(Decimal(r["2022-23"] or 0) for r in books[0]) - 298_760_957) <= 3
