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


def book(path, rows, head=HEAD, title="GENERAL FUND - EXPENDITURES", pages=5, rotate=0, filler="A9999.100 NOTE"):
    """Style detection needs five pages, so the other pages list accounts under no adopted column."""
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page(width=600, height=700)
        page.insert_text((40, 30), title)
        for i, row in enumerate((("", *h) for h in head)) if number == 0 else ():
            _row(page, 50 + 12 * i, row)
        for i, row in enumerate(rows if number == 0 else [(filler,)]):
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


def test_a_subtotal_the_book_has_wrong_is_reported_when_the_larger_total_is_right(tmp_path):
    rows = [*BOOK[:3], ("TOTAL TOWN BOARD", "950", "2,060", "2,900"), *BOOK[4:]]
    budget = m.read(book(tmp_path / "a.pdf", rows), "2027")
    assert budget.problems() == [] and [t.label for t in budget.misprints()] == ["TOTAL TOWN BOARD"]


def test_a_department_printed_twice_is_counted_once(tmp_path):
    court = [(f"A1110.{n} ITEM {n}", "1", "2", f"{n}") for n in range(100, 105)]
    total = ("TOTAL COURT", "5", "10", "510")
    budget = m.read(book(tmp_path / "a.pdf", [*court, total, *court, total, ("GRAND TOTAL", "5", "10", "510")]), "2027")
    assert budget.problems() == [] and sum(x.amount for x in budget.lines) == 510 and len(budget.repeated) == 1


def test_a_book_without_totals_is_proved_by_its_balance(tmp_path):
    def rows(tax):
        return [("REVENUES",), ("A1-0000-1001-000-00 TAXES", "1", "2", tax), ("EXPENDITURES",),
                ("A1-1010-4010-000-00 SUPPLIES", "1", "2", "900"), ("A1-1010-4018 OTHER", "1", "2", "100")]

    def read(name, tax):
        path = book(tmp_path / name, rows(tax), title="GENERAL FUND")
        with pymupdf.open(path) as doc:  # the style is recognized by its codes on five pages
            for page in list(doc)[1:]:
                page.insert_text((40, 120), "A1-1010-4010-000-00 NOTE")
            doc.saveIncr()
        return m.read(path, "2027")

    assert read("a.pdf", "1,000").problems() == []
    assert read("b.pdf", "1,500").problems()


def test_only_one_fund_is_the_general_fund():
    assert m.general_fund(["001", "010"]) == "001" and m.general_fund(iter(["050", "010"])) == "010"


@pytest.mark.parametrize("stage", ["TENTATIVE", "PROPOSED", "REVISED", "ACTUAL"])
def test_a_column_not_called_adopted_is_never_used(tmp_path, stage):
    head = [("ACTUAL", "BUDGET", stage), HEAD[1]]
    assert m.read(book(tmp_path / "a.pdf", BOOK, head), "2027").lines == []


def test_the_year_must_match(tmp_path):
    assert m.read(book(tmp_path / "a.pdf", BOOK), "2028").lines == []


@pytest.mark.parametrize("year,text,expected", [
    ("2027", "ADOPTED 2027", True), ("2027", "BUDGET 2026", False), ("2027", "2026-27 BUDGET", True),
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
             ("village-of-tuckahoe", "L"), ("village-of-ossining", "011"), ("village-of-briarcliff-manor", "V"),
             ("town-of-north-salem", "063"),  # the 2026 book's own totals differ by $693
             ("town-of-pelham", "A"),  # before 2027 its files hold the spending only
             ("village-of-pelham-manor", "A"),  # the levy and the use of savings are only on the summary page
             *(("town-of-bedford", f) for f in ("120", "130", "800", "801", "802", "804", "810", "814"))}  # small special districts
    no_revenue = ("village-of-briarcliff-manor/2019-20.csv", "village-of-briarcliff-manor/2023-24.csv",
                  "village-of-tuckahoe/2013.csv")
    for path in (DATA / "municipal").glob("*/*.csv"):
        funds = defaultdict(lambda: {"expense": 0.0, "revenue": 0.0})
        with path.open() as handle:
            for row in csv.DictReader(handle):
                funds[row["fund"]][row["side"]] += float(row["amount"])
        for fund, sides in funds.items():
            if (path.parent.name, fund) in known or any(map(path.match, no_revenue)):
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
    pages += [("2025 BUDGET - APPROPRIATIONS - HOME FUND", [f"HM2{i} - HOME FUND"], lines) for i in range(5, 9)]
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
    assert {(x.fund, x.function) for x in budget.lines} == {("A", "1210"), *(("Home fund", f"HM2{i}") for i in range(5, 9))}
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
                rows = list(csv.DictReader(handle))
            general = m.general_fund(r["fund"] for r in rows)
            total = sum(float(r["amount"]) for r in rows if r["side"] == "expense" and r["fund"] == general)
            assert budget["total"] == pytest.approx(total)
            assert sum(l["amount"] for g in budget["groups"] for s in g["sections"] for l in s["lines"]) == pytest.approx(total)


def paged_book(path, pages):
    doc = pymupdf.open()
    for rows in pages:
        page = doc.new_page(width=700, height=700)
        for i, row in enumerate(rows):
            page.insert_text((30, 40 + 16 * i), row[0], fontsize=8)
            for x, cell in zip((330, 420, 510, 600), row[1:]):
                page.insert_text((x + 40 - pymupdf.get_text_length(cell, fontsize=8), 40 + 16 * i), cell, fontsize=8)
    doc.save(path)
    return path


GROUPED = [
    ("Schedule 1 - Appropriations", "Expended", "Budget", "Proposed", "Adopted"), ("", "2024-2025", "2025-2026", "2026-2027", "2026-2027"),
    ("Treasurer",), ("A1325 .1 Personal Services", "10", "20", "30", "3,000"), ("A1325 .4 Contractual Exp.", "", "", "", "700"),
    (".413 Pub Wks Contracts", "10", "20", "400"), (".418 Postage", "10", "20", "300"), ("Total", "30", "60", "3,700", "3,700"),
]


def test_amounts_adopted_by_group_leave_out_the_proposed_details(tmp_path):
    pages = [[(row[0].replace("1325", f"132{i}"), *row[1:]) for row in GROUPED] for i in range(5)]
    budget = m.read(paged_book(tmp_path / "a.pdf", pages), "2026-27")
    assert budget.problems() == [] and [(x.object, int(x.amount)) for x in budget.lines] == [("1", 3000), ("4", 700)] * 5
    assert budget.names["1320"] == "Treasurer"


HYPHENS = [
    ("HIGHWAY (5110.0)",),
    ("101-5110-160 LABORER", "100", "200", "300"),
    ("PERSONAL SERVICES", "100", "200", "300"),  # a subtotal by kind, not called a total
    ("101-5110-411 SUPPLIES", "10", "20", "30"),
    ("TOTAL DEPARTMENT 5110", "110", "220", "330"),
]


def test_a_hyphenated_book_without_titles_on_its_spending_pages(tmp_path):
    budget = m.read(book(tmp_path / "a.pdf", HYPHENS, title="PAGE", filler="101-9999-100 NOTE"), "2027")
    assert budget.style == "hyphens" and budget.problems() == []
    assert {x.side for x in budget.lines} == {"expense"}
    assert [x.amount for x in budget.lines[:2]] == [300, 30]


def online_book(path, fee="300"):
    doc = pymupdf.open()
    for title, rows in (
        ("Revenues by Source", [("Real Property Taxes", "101-1001-000", "700"), ("Police Fee - SRO", "101-1520-000", "300"), ("Total Revenues", "", "1,000")]),
        ("Expenditures by Department", [("Police Pay", "101-3120-100", "1,000"), ("Total Expenditures", "", "1,000")]),
        ("Revenues by Department", [("Police Fee - SRO", "101-1520-000", fee)]),
    ):
        page = doc.new_page(width=700, height=300)
        page.insert_text((30, 30), title, fontsize=8)
        for i, (name, code, amount) in enumerate(rows):
            for x, text in ((30, name), (180, code), *((280 + 70 * n, v) for n, v in enumerate(("1", "2", "3", "4", amount)))):
                page.insert_text((x, 60 + 20 * i), text, fontsize=8)
    doc.save(path)
    return pymupdf.open(path)


def test_an_online_book_counts_each_account_once(tmp_path):
    budget = m.read_online_book(online_book(tmp_path / "a.pdf"), "2026-27")
    assert budget.problems() == []
    assert [(x.side, x.description, int(x.amount)) for x in budget.lines] == [
        ("revenue", "Real Property Taxes", 700), ("revenue", "Police Fee - SRO", 300), ("expense", "Police Pay", 1000)]


def test_an_online_book_that_prints_two_amounts_for_an_account_is_a_problem(tmp_path):
    assert m.read_online_book(online_book(tmp_path / "a.pdf", "301"), "2026-27").problems()


def test_accounts_printed_on_far_apart_pages_are_not_trusted():
    lines = [m.Line(p, "A", "3120", "101", "Pay", m.Decimal(500), "", "expense") for p in (25, 39)]
    assert "counted twice" in m.MunicipalBudget("kvs", "2027", lines=lines).problems()[-1]


def test_a_book_that_marks_department_spending_as_revenue_is_not_trusted():
    lines = [m.Line(1, "A", str(f), "101", "Pay", m.Decimal(500), "", "revenue") for f in range(1010, 1080, 10)]
    assert m.MunicipalBudget("kvs", "2027", lines=lines).problems() == ["lists departments, but no line is marked as spending"]


def test_only_a_fund_other_than_the_general_fund_can_be_left_out():
    def book(broken):
        budget = m.MunicipalBudget("numbered-funds", "2027", lines=[
            m.Line(1, fund, "1010", "100", "Pay", m.Decimal(5), "", "expense") for fund in ("010", "061")])
        budget.uncovered = [x for x in budget.lines if x.fund == broken]
        return budget
    small, general = book("061"), book("010")
    assert list(small.drop_broken_funds()) == ["061"] and {x.fund for x in small.lines} == {"010"} and not small.problems()
    assert general.drop_broken_funds() == {} and general.problems()
