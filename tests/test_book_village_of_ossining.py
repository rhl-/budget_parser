"""The village of Ossining's reader, on small made-up tables."""
from decimal import Decimal

import pymupdf

from westchester_budgets.books import village_of_ossining as ossining
from westchester_budgets.municipal_pdf import Line, MunicipalBudget

COLUMNS = [300 + 60 * i for i in range(5)]  # the right edges of a table's columns


def row(label, *amounts):
    """Words as (x0, x1, text): the name from the left, the amounts under their columns. None leaves a column empty."""
    words, x = [], 20
    for text in label.split():
        words.append((x, x + 5 * len(text), text))
        x += 5 * len(text) + 3
    return words + [(edge - 40, edge, text) for edge, text in zip(COLUMNS, amounts) if text is not None]


def same(amount):
    return ["1.00", "2.00", "3.00", "4.00", amount]


HEADINGS = [row("", "2015", "2016", "2017", "2017", "2017"), row("Account", "Actual", "Budget", "REQUESTED", "RECOMMEND", "ADOPTED"),
            row("Description", "Actual", "Budget", "Stage", "Stage", "Stage")]


def test_code_and_total_whose_amounts_come_on_the_next_page():
    first = [*HEADINGS, row("Type E Expense"), row("Dept 9508 TRANSFER OUT TO SECTION 8"), row("001.9508.0400"), row("SUPPLIES", *same("70.00")),
             row("OF ALL KINDS"), row("001.9508.0938")]
    second = [*HEADINGS, row("Type E Expense"), row("001.9508.0938"), row("TRANSFER", *same("30.00")), row("Total Dept 9508")]
    third = [*HEADINGS, row("Type E Expense"), row("Dept 9508 TRANSFER OUT TO SECTION 8"), row("TRANSFER OUT TO SECTION 8", *same("100.00"))]
    budget = ossining.read_tables([(1, first), (2, second), (3, third)], "own-row", "2017")
    assert budget.problems() == [] and budget.skipped == []
    assert [(x.side, x.function, x.object, x.description, x.amount) for x in budget.lines] == [
        ("expense", "9508", "0400", "SUPPLIES", 70), ("expense", "9508", "0938", "TRANSFER", 30)]
    assert [(t.amount, t.matches) for t in budget.totals] == [(100, True)]
    assert budget.names == {"9508": "TRANSFER OUT TO SECTION 8"}


def test_short_names_mark_revenue_by_their_department():
    page = [*HEADINGS[:2], row("VILLAGE GENERAL FUND", "BUD", "BUD", "REQUESTED", "RECOMMEND", "ADOPTED"),
            row("0010266 2611 FINES", *same("5.00")), row("TOTAL FINES", *same("5.00")), row("0011010 100 REGULAR", *same("5.00")), row("TOTAL BOARD", *same("5.00"))]
    budget = ossining.read_tables([(1, page)], "short-names", "2017")
    assert [(x.side, x.fund, x.function, x.object) for x in budget.lines] == [("revenue", "001", "0266", "2611"), ("expense", "001", "1010", "100")]
    assert budget.problems() == []


def test_blank_cell_is_no_amount():
    page = [*HEADINGS, row("001-3122-101000-0000-10 OVERTIME", *same("5.00")), row("001-3122-102000-0000-10 LONGEVITY", "0.00", "0.00", "0.00", "0.00", None), row("Total: 3122 POLICE", *same("5.00"))]
    budget = ossining.read_tables([(1, page)], "long-numbers", "2017")
    assert len(budget.lines) == 1 and len(budget.blank) == 1 and budget.problems() == []


def test_leaves_out_reports_without_accounts_of_their_own():
    def page(printed, number, *codes):
        return [row(f"{printed} |P {number}"), *(row(f"{c} NAME") for c in codes)]
    tables = [(1, page("9:00", 1, "0011010 100")), (2, page("10:00", 1, "0011010 100", "0011010 400")), (3, page("10:00", 2)), (4, page("11:00", 1)), (5, page("11:00", 2))]
    assert [n for n, _ in ossining.with_accounts(tables, ossining.STYLES["short-names"][1])] == [2, 3]


def sheet(total, financed):
    return [row("SEWER FUND SUMMARY SHEET"), row("", *["ADOPTED"] * 3, "TENTATIVE", "ADOPTED"), row("", "2014", "2015", "2016", "2017", "2017"),
            row("TOTAL APPROPRIATIONS", *["$9"] * 4, total), row("ESTIMATED REVENUES", *["$9"] * 4, "$80"),
            row("APPROPRIATED FUND BALANCE:"), row("- CLOSED PROJECTS", *["$9"] * 4, "$20"),
            row("TOTAL ESTIMATED REVENUES"), row("AND OTHER FINANCING SOURCES", *["$9"] * 4, financed)]


def checked(spent, total="$100", financed="$100"):
    lines = [Line(1, "007", "8110", "400", "", Decimal(spent), "", "expense"), Line(1, "007", "0208", "2120", "", Decimal(80), "", "revenue")]
    budget = MunicipalBudget("long-numbers", "2017", lines=lines)
    ossining.check_sheet(budget, 5, sheet(total, financed))
    return budget


def test_summary_sheet_proves_spending_and_names_the_savings_used():
    budget = checked(100)
    assert [(t.amount, t.matches) for t in budget.totals] == [(100, True), (80, True)]
    assert "$20 of savings" in budget.remarks[0]
    assert [t.matches for t in checked(90).totals] == [False, True]


def test_summary_sheet_with_two_different_totals():
    budget = checked(100, total="$10")
    assert all(t.matches for t in budget.totals) and "prints total spending of $10" in budget.remarks[0]
    assert not checked(90, total="$10").totals[0].matches


def test_footer_printed_over_a_row_and_odd_hyphens():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 100), "TAXES")
    page.insert_text((300, 100), ".00")
    page.insert_text((150, 101), "FY 2017 ADOPTED BUDGET - 23")
    assert [[w[2] for w in r] for r in ossining.rows_of(page)] == [["TAXES", "0.00"]]
    assert "001Ͳ1010‐1".translate(ossining.HYPHENS) == "001-1010-1"
