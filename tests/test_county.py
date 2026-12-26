import csv
from pathlib import Path

import pymupdf
import pytest

from westchester_budgets import county_pdf

DATA = Path(__file__).parent.parent / "data/municipal/county-of-westchester"
EDGES = (290, 369, 449, 528, 607)
EXPENSES = [("Health Services",), ("Health (27)", "9", "100", "", "110", "120"), ("Laboratories & Research (31)", "9", "50", "60", "60", "70"),
            ("Health Services", "18", "150", "60", "170", "190"), ("Misc & Fixed Expenditures",),
            ("(4990) Judgments", "", "", "36", "37", ""), ("Debt Service (51)", "1", "10", "10", "10", "10"),
            ("Misc & Fixed Expenditures", "1", "10", "46", "47", "10"), ("TOTAL", "19", "160", "106", "217", "200")]
REVENUES = [("State Aid", "1", "60", "60", "60", "80"), ("Real Property Taxes", "1", "100", "100", "100", "120"),
            ("Sub Total", "2", "160", "160", "160", "200"), ("TOTAL", "2", "160", "160", "160", "200")]


def book(path, expenses=EXPENSES):
    doc = pymupdf.open()
    for side, rows in (("Expenditures", expenses), ("Revenues", REVENUES)):
        page = doc.new_page(width=792, height=612)
        page.insert_text((212, 40), f"Operating Budget Comparative Analysis - {side}", fontsize=9)
        heads = [("", "Expended", "Budget", "Appropriated", "Projected", "Budget"), ("Lines", "2024", "2025", "2025", "2025", "2026")]
        for i, row in enumerate(heads + rows):
            page.insert_text((27, 60 + 14 * i), row[0], fontsize=9)
            for edge, text in zip(EDGES, row[1:]):
                page.insert_text((edge - pymupdf.get_text_length(text, fontsize=9), 60 + 14 * i), text, fontsize=9)
    doc.save(path)
    return pymupdf.open(path)


def test_reads_both_adopted_budgets_and_not_the_revised_one(tmp_path):
    new, old = county_pdf.read(book(tmp_path / "a.pdf"), "2026")
    assert new.problems() == [] and old.problems() == []
    assert [int(x.amount) for x in new.lines if x.side == "expense"] == [120, 70, 0, 10]
    assert [int(x.amount) for x in old.lines if x.side == "expense"] == [100, 50, 0, 10]
    assert {x.group for x in new.lines} == {"Health", "Other shared costs", "Debt service", "State aid", "Property tax"}


def test_a_line_it_does_not_know_is_a_problem(tmp_path):
    rows = [EXPENSES[0], ("New Office (99)", "1", "5", "5", "5", "5"), *EXPENSES[1:]]
    assert any("New Office" in p for p in county_pdf.read(book(tmp_path / "a.pdf", rows), "2026")[0].problems())


@pytest.mark.parametrize("path", sorted(DATA.glob("*.csv")), ids=lambda p: p.stem)
def test_the_published_county_budget_balances(path):
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    spent, raised = (sum(float(r["amount"]) for r in rows if r["side"] == s) for s in ("expense", "revenue"))
    assert spent == pytest.approx(raised, abs=2) and spent > 1.7e9


def test_the_year_before_is_left_out_where_the_book_does_not_print_its_revenue(tmp_path):
    expenses = [(name, *cells[:1], "999", *cells[2:]) if name == "Health (27)" else (name, *cells) for name, *cells in EXPENSES]
    assert len(county_pdf.read(book(tmp_path / "a.pdf", expenses), "2026")) == 1
