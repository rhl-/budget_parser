import csv
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

from westchester_budgets import municipal_pdf as m
from westchester_budgets import site
from westchester_budgets.model import Model

DATA = Path(__file__).parent.parent / "data"
HEAD = [("ACTUAL", "BUDGET", "ADOPTED"), ("2025", "2026", "2027")]
BOOK = [
    ("A1010 TOWN BOARD",),
    ("A1010.100 SALARIES", "900", "2,000", "2,000"),
    ("A1010.400 CONTRACTUAL", "50", "60", "-"),
    ("TOTAL TOWN BOARD", "950", "2,060", "2,000"),
    ("A1110 COURT",),
    ("A1110.100 SALARIES", "10", "20", "1,500"),
    ("TOTAL COURT", "10", "20", "1,500"),
    ("GRAND TOTAL", "960", "2,080", "3,500"),
]


def book(path, rows, head=HEAD, title="GENERAL FUND - EXPENDITURES", pages=5, rotate=0):
    """Style detection needs five pages, so the other pages list accounts under no adopted column."""
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page(width=600, height=700)
        page.insert_text((40, 30), title)
        for i, row in enumerate((("", *h) for h in head)) if number == 0 else ():
            _row(page, 50 + 12 * i, row)
        for i, row in enumerate(rows if number == 0 else [("A9999.100 NOTE",)]):
            _row(page, 90 + 14 * i, row)
        page.set_rotation(rotate)
    doc.save(path)
    return path


def _row(page, y, row):
    page.insert_text((40, y), row[0], fontsize=9)
    for edge, text in zip((340, 420, 500), row[1:]):
        page.insert_text((edge - pymupdf.get_text_length(text, fontsize=9), y), text, fontsize=9)


def test_reads_the_adopted_column_and_checks_every_total(tmp_path):
    budget = m.read(book(tmp_path / "a.pdf", BOOK), "2027")
    assert budget.problems() == []
    assert [x.amount for x in budget.lines] == [2000, 0, 1500]  # "2,000" is money, not a year
    assert {x.side for x in budget.lines} == {"expense"}
    assert budget.names == {"1010": "TOWN BOARD", "1110": "COURT"}


def test_a_wrong_total_is_a_problem(tmp_path):
    rows = [*BOOK[:-1], ("GRAND TOTAL", "960", "2,080", "3,600")]
    assert any("GRAND TOTAL" in p for p in m.read(book(tmp_path / "a.pdf", rows), "2027").problems())


def test_a_line_in_no_total_is_a_problem(tmp_path):
    rows = [*BOOK, ("A1620.400 REPAIRS", "1", "2", "700")]
    assert any("1620" in p for p in m.read(book(tmp_path / "a.pdf", rows), "2027").problems())


def test_small_rounding_is_reported_not_hidden(tmp_path):
    rows = [*BOOK[:-1], ("GRAND TOTAL", "960", "2,080", "3,501")]
    budget = m.read(book(tmp_path / "a.pdf", rows), "2027")
    assert budget.problems() == [] and budget.totals[-1].off_by == Decimal(1)


@pytest.mark.parametrize("stage", ["TENTATIVE", "PROPOSED", "REVISED", "ACTUAL"])
def test_a_column_not_called_adopted_is_never_used(tmp_path, stage):
    head = [("ACTUAL", "BUDGET", stage), HEAD[1]]
    assert m.read(book(tmp_path / "a.pdf", BOOK, head), "2027").lines == []


def test_the_year_must_match(tmp_path):
    assert m.read(book(tmp_path / "a.pdf", BOOK), "2028").lines == []


@pytest.mark.parametrize("year,text,expected", [
    ("2027", "ADOPTED 2027", True), ("2027", "BUDGET 2026", False),
    ("2026-27", "BUDGET 2026-2027", True), ("2026-27", "2026/27", True), ("2026-27", "2027 ADOPT", True),
    ("2026-27", "BUDGET 2025-2026", False), ("2026-27", "2027-2028", False),
])
def test_year_headings(year, text, expected):
    assert bool(m.year_pattern(year).search(text)) == expected


@pytest.mark.parametrize("text,value", [
    ("1,234.50", "1234.50"), ("$5", "5"), ("(5)", "-5"), ("-$5", "-5"), ("-", "0"), ("0.00", "0"),
    ("0423", None), ("12-34", None), ("(5", None), ("3%", None),
])
def test_amounts(text, value):
    assert m.parse_amount(text) == (None if value is None else Decimal(value))


def test_published_budgets_balance_or_say_why():
    """Spending equals revenue in each fund of a balanced book: a check the reader does not use itself."""
    # Funds whose revenue page, tax levy or use of savings is not among the lines read.
    known = {("city-of-mount-vernon", "A"), ("city-of-mount-vernon", "V"), ("village-of-pleasantville", "A"),
             ("village-of-tuckahoe", "L")}
    for path in (DATA / "municipal").glob("*/*.csv"):
        funds = defaultdict(lambda: {"expense": 0.0, "revenue": 0.0})
        with path.open() as handle:
            for row in csv.DictReader(handle):
                funds[row["fund"]][row["side"]] += float(row["amount"])
        for fund, sides in funds.items():
            if (path.parent.name, fund) in known or path.match("village-of-tuckahoe/2013.csv"):
                continue
            if path.parent.name == "city-of-new-rochelle" and fund != "A" and not sides["revenue"]:
                continue  # parking, railroad, marina and capital revenue pages are in a layout not read yet
            assert sides["expense"] == pytest.approx(sides["revenue"], abs=2), (path, fund)


def department_book(path, total="2,500"):
    """New Rochelle's layout: the fund and department are in the page title, not on the line."""
    doc = pymupdf.open()
    head = [("ACTUALS", "RVSD BUD", "ADOPTED"), ("2023", "2024", "2025")]
    lines = [("11000 SALARIES - FULL TIME", "1", "2", "2,000"), ("1 PERSONAL SERVICES", "1", "2", "2,000"),
             ("46ARP RECOVERY", "1", "2", "500"), ("4 CONTRACTUAL EXPENSES", "1", "2", "500"),
             ("TOTAL APPROPRIATIONS:", "2", "4", "2,500")]
    pages = [("SUMMARY TABLE III", [], [("TOTAL", "1", "2", total)])]
    pages += [("2025 BUDGET - APPROPRIATIONS - GENERAL FUND", ["1210 - MAYOR"], lines)]
    pages += [("2025 BUDGET - APPROPRIATIONS - HOME FUND", ["HM25 - HOME FUND"], lines)] * 4
    for title, account, rows in pages:
        page = doc.new_page(width=600, height=700)
        for y, text in enumerate([title, *account]):
            page.insert_text((40, 20 + 12 * y), text, fontsize=9)
        for i, row in enumerate([("", *h) for h in head] + rows):
            _row(page, 60 + 14 * i, row)
    doc.save(path)
    return path


def test_department_pages_take_the_fund_and_department_from_the_title(tmp_path):
    budget = m.read(department_book(tmp_path / "a.pdf"), "2024-25")
    assert budget.problems() == [] and budget.year == "2025"
    assert {(x.fund, x.function) for x in budget.lines} == {("A", "1210"), ("Home fund", "HM25")}
    assert [x.object for x in budget.lines[:2]] == ["11000", "46ARP"]


def test_department_pages_must_reach_the_total_at_the_front_of_the_book(tmp_path):
    assert any("summary" in p for p in m.read(department_book(tmp_path / "a.pdf", "2,600"), "2025").problems())


def test_site_keeps_the_general_fund_total():
    reports = json.loads((DATA / "municipal/report.json").read_text())
    model = Model(DATA, DATA.parent / "reference")
    for folder in (DATA / "municipal").iterdir():
        if folder.is_dir():
            budget = site.municipal_budget(model, DATA, folder.name, reports)
            with (folder / f"{max(p.stem for p in folder.glob('*.csv'))}.csv").open() as handle:
                total = sum(float(r["amount"]) for r in csv.DictReader(handle)
                            if r["side"] == "expense" and r["fund"] in m.GENERAL_FUNDS)
            assert budget["total"] == pytest.approx(total)
            assert sum(l["amount"] for g in budget["groups"] for s in g["sections"] for l in s["lines"]) == pytest.approx(total)
