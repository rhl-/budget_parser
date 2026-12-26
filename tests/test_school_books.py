"""School budget books: the reader on small made-up books, and the published tables against the state's totals."""
import csv
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

from westchester_budgets import school_books, school_pdf

ROOT = Path(__file__).parent.parent
REPORT = [r for r in json.loads((ROOT / "data/budgets/report.json").read_text()) if "url" in r]


def pages(tmp_path, *tables):
    """A PDF with one table on each page: a row is its label and right-aligned amounts."""
    doc = pymupdf.open()
    for rows in tables:
        page = doc.new_page(width=700)
        for i, (label, *amounts) in enumerate(rows):
            y = 60 + 16 * i
            page.insert_text((40, y), label, fontsize=9)
            for k, text in enumerate(amounts):
                right = 420 + 90 * k
                page.insert_text((right - pymupdf.get_text_length(text, fontsize=9), y), text, fontsize=9)
    path = tmp_path / "book.pdf"
    doc.save(path)
    return school_pdf.load(path)


HEAD = [("Expenditures", "2025-26", "2026-27", "Dollar"), ("Description", "Adopted Budget", "Proposed Budget", "Change")]


def test_reads_a_code_on_every_line(tmp_path):
    book = pages(tmp_path, [*HEAD, ("A2110.12 Teacher salaries", "9,000", "10,000", "1,000"), ("A2110.45 Supplies", "300", "-", "(300)"),
                            ("A5540.4 Contract busing", "2,000", "2,500", "500"), ("TOTAL", "11,300", "12,500", "1,200")])
    now, before = school_pdf.read(book, "2026-27", 12_500), school_pdf.read(book, "2025-26", 11_300)
    assert [(x.function, x.object, int(x.amount)) for x in now.lines] == [("2110", "120", 10_000), ("2110", "450", 0), ("5540", "400", 2_500)]
    assert now.problems(12_500) == before.problems(11_300) == []


def test_reads_objects_listed_under_their_function(tmp_path):
    book = pages(tmp_path, [*HEAD, ("2110 Teaching", "9,300", "10,400", "1,100"), ("150 Salaries", "9,000", "10,000", "1,000"),
                            ("450 Supplies", "300", "400", "100"), ("1010 Board of Education", "50", "60", "10"), ("400 Contracts", "50", "60", "10")])
    now = school_pdf.read(book, "2026-27", 10_460)
    assert [(x.function, x.object) for x in now.lines] == [("2110", "150"), ("2110", "450"), ("1010", "400")]
    assert now.total == 10_460 and now.notes() == []


def test_reads_codes_printed_after_the_name(tmp_path):
    book = pages(tmp_path, [*HEAD, ("Equipment A162X.2", "100", "200", "100"), ("Supplies 1010 450 36", "10", "20", "10"),
                            ("Construction Bonds A9711", "1,000", "900", "(100)"), ("TOTAL 1010", "10", "20", "10")])
    now = school_pdf.read(book, "2026-27", 1_120)
    assert [(x.function, x.object, int(x.amount)) for x in now.lines] == [("1620", "200", 200), ("1010", "450", 20), ("9711", "", 900)]


def test_a_book_that_misses_the_reported_total_is_not_accepted(tmp_path):
    book = pages(tmp_path, [*HEAD, ("A2110.12 Teacher salaries", "9,000", "10,000", "1,000"), ("A2110.45 Supplies", "300", "400", "100")])
    assert school_pdf.read(book, "2026-27", 10_900).problems(10_900)
    assert school_pdf.read(book, "2026-27", None).problems(None)


def test_mends_what_scans_split():
    row = [(0, 9, "Supplies"), (20, 30, "11"), (30, 40, ",300"), (50, 60, "11,Q30"), (70, 72, "("), (73, 80, "10,000"), (81, 83, ")")]
    assert [w[2] for w in school_pdf._mend(row)] == ["Supplies", "11,300", "11,030", "10,000"]


def test_a_function_the_state_does_not_list_is_named_after_its_neighbour():
    state = {"1620": "Operation of Plant"}
    assert school_books.function_title("1623", state, {}) == "Operation of Plant (account 1623)"
    assert school_books.function_title("2016", state, {"2016": "Community Engagement"}) == "Community Engagement"
    assert school_books.function_title("2016", state, {}) == "Account 2016"


@pytest.mark.parametrize("entry", [r for r in REPORT if r["verified"]], ids=lambda r: f"{r['place']}-{r['budget_year']}")
def test_published_lines_add_up_to_what_the_state_was_told(entry):
    with (ROOT / "data/places.csv").open() as handle:
        code = next(p["beds_code"][:6] for p in csv.DictReader(handle) if p["place"] == entry["place"])
    with (ROOT / "data/tax_cap.csv").open() as handle:
        reported = school_books.reported_budgets(list(csv.DictReader(handle)))
    sums = defaultdict(float)
    with (ROOT / f"data/budgets/{entry['place']}/{entry['budget_year']}.csv").open() as handle:
        for row in csv.DictReader(handle):
            for year in (entry["budget_year"], school_books.year_before(entry["budget_year"])):
                sums[year] += float(row[year] or 0)
    for year, total in sums.items():
        if entry["checked_against"] == "book":  # a district that reports no budget to the state; its own total was the check
            assert not reported.get((code, year))
            continue
        said = any(f"FY{year}: the lines add up to ${total:,.0f}" in note for note in entry.get("book_errors", []))  # the page then says so
        assert said or any(abs(total - amount) <= max(2, amount * 0.0001) for amount in reported[code, year].values()), (year, total)


def test_every_listed_book_is_published_or_says_why():
    with (ROOT / "reference/school_books.csv").open() as handle:
        listed = {(b["place"], b["budget_year"]) for b in csv.DictReader(handle)}
    assert listed == {(r["place"], r["budget_year"]) for r in REPORT}
    for r in REPORT:
        assert r["verified"] or r["errors"]
        assert (ROOT / f"data/budgets/{r['place']}/{r['budget_year']}.csv").exists() == r["verified"]


def test_a_budget_from_two_years_before_has_a_column_of_its_own():
    line = lambda amount: school_books.school_pdf.Line(19, "1010", "400", "", "CONTRACTUAL", Decimal(amount), "1010.400", 7)
    read = {"names": {}, "lines": {(19, 7): {"2021-22": line(3), "2020-21": line(2), "2019-20": line(1)}, (20, 1): {"2019-20": line(9)}}}
    rows = school_books.table(read, "2021-22", {"1010": "Board of Education"})
    assert school_books.year_columns(rows[0]) == ["2021-22", "2020-21", "2019-20"]
    assert [(r["2021-22"], r["2020-21"], r["2019-20"]) for r in rows] == [(3, 2, 1), ("", "", 9)]
