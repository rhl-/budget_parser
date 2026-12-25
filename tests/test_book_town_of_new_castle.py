"""The Town of New Castle's reader, on small made-up pages."""
from decimal import Decimal

from westchester_budgets.books import town_of_new_castle as castle
from westchester_budgets.municipal_pdf import MunicipalBudget

COLUMNS = [250 + 64 * i for i in range(8)]  # the right edges of the report's columns
SUMMARY = [260 + 62 * i for i in range(7)]


def row(label, *amounts, edges=COLUMNS):
    """Words as (x0, x1, text): the name from the left, the amounts under their columns."""
    words, x = [], 20
    for text in label.split():
        words.append((x, x + 5 * len(text), text))
        x += 5 * len(text) + 3
    return words + [(edge - 40, edge, text) for edge, text in zip(edges, amounts) if text is not None]


def same(amount, adopted=None):
    return [amount] * 7 + [adopted or amount]


def page(side, dept, *rows, year="2026"):
    return [row("TOWN OF NEW CASTLE"), row("", "2024", "Original", "Adjusted", "2025", "Final", year, year, year),
            row("Account", "Actual", "2025", "2025", "Actual", "Current", "DEPT", "ADMIN", "TOWNBD"), row("Description"),
            row("Fund A GENERAL FUND"), row(f"Type {side}"), row("Budget"), *([row(f"Dept {dept}")] if dept else []), *rows]


def total(name, amount):
    return [row(f"Total {name}"), row("ITS NAME"), row("", *same(amount))]


REPORT = [
    (1, page("R Revenue", "", row("Sort1 400005 PROPERTY TAXES"), row("A.0000.1001"), row("PROPERTY TAXES", *same("800.00", "900.00")), *total("Sort1 400005", "(900.00)"),
             row("Sort1 400075 OTHER"), row("A.0000.6000"), row("FUND BALANCE -", *same("100.00")))),
    (2, page("R Revenue", "", row("Sort1 400075 OTHER"), row("A.0000.6000"), row("FUND BALANCE -"), row("DEBT SERVICE"), *total("Sort1 400075", "(100.00)"),
             row("Total Type R"))),
    (3, page("R Revenue", "", row("", *same("(1,000.00)")), row("3"))),
    (4, page("E Expense", "1010 TOWN BOARD", row("Sort1 600005 PERSONNEL"), row("A.1010.0101"), row("SALARIES", *same("700.00", "600.00")), row("OF THE BOARD"),
             row("A.1010.0110"), row("PART TIME", "0.00", "0.00", "0.00", "0.00", "0.00", *["____________"] * 3), *total("Dept 1010", "600.00"), row("A.9000.0810.0001.0001"))),
    (5, page("E Expense", "9000 BENEFITS", row("A.9000.0810.0001.0001"), row("PENSIONS NO. 1", *same("400.00")), *total("Type E", "1,000.00"),
             row("Total Fund A"), [*row("GENERAL FUND", *["1.00"] * 5, *["____________"] * 3), (720, 735, "5")])),
]
HEAD = [row("BUDGET SUMMARY - FISCAL YEAR 2026"), row("A - GENERAL FUND"), row("REVENUE", "ACTUAL", "BUDGET", "BUDGET", "REVENUE", "REQUESTED", "RECOMMEND", "BOARD", edges=SUMMARY)]
SPENDING = [row("2024 2025 2026"), row("1010 TOWN BOARD", *["1"] * 6, "600", edges=SUMMARY), row("9000 BENEFITS", *["1"] * 6, "401", edges=SUMMARY),
            row("TOTAL EXPENSE:", *["1"] * 6, "1,000", edges=SUMMARY)]


def front(tax, other):
    return [(1, [*HEAD, row("400005 TAXES", *["1"] * 6, tax, edges=SUMMARY), row("400075 OTHER", *["1"] * 6, other, edges=SUMMARY),
                 row("TOTAL REVENUE:", *["1"] * 6, "1,000", edges=SUMMARY), *SPENDING])]


def read(report, summary):
    budget = MunicipalBudget("publication", "2026")
    castle.add_summary(budget, summary, castle.add_report(budget, report))
    return budget


def test_accounts_and_their_names():
    budget = read(REPORT, front("900", "100"))
    assert [(x.page, x.side, x.function, x.object, x.description, x.amount) for x in budget.lines] == [
        (1, "revenue", "0000", "1001", "PROPERTY TAXES", 900), (1, "revenue", "0000", "6000", "FUND BALANCE - DEBT SERVICE", 100),
        (4, "expense", "1010", "0101", "SALARIES OF THE BOARD", 600), (4, "expense", "1010", "0110", "PART TIME", 0),
        (5, "expense", "9000", "0810.0001.0001", "PENSIONS NO. 1", 400)]
    assert budget.names == {"1010": "TOWN BOARD", "9000": "BENEFITS"}
    assert not budget.problems() and not budget.remarks
    assert len(budget.totals) == 12 and all(t.matches for t in budget.totals)
    assert [t.off_by for t in budget.totals if t.off_by] == [Decimal(1)]  # the summary's rounding


def test_a_summary_that_sorts_revenue_differently():
    budget = read(REPORT, front("0", "1,000"))
    assert not budget.problems() and "General Fund" in budget.remarks[0]


def test_a_wrong_amount_is_found():
    wrong = [(n, [[(a, b, "590.00" if t == "600.00" and any(w[2] == "SALARIES" for w in r) else t) for a, b, t in r] for r in rows]) for n, rows in REPORT]
    budget = read(wrong, front("900", "100"))
    assert {t.label for t in budget.totals if not t.matches} >= {"Total Dept 1010", "Total Type E", "summary: A 1010", "summary: A TOTAL EXPENSE:"}
    assert budget.problems()


def test_pages_of_another_year_are_not_read():
    budget = MunicipalBudget("publication", "2026")
    castle.add_report(budget, [(1, page("E Expense", "1010 TOWN BOARD", row("A.1010.0101"), row("SALARIES", *same("700.00")), year="2025"))])
    assert budget.skipped == [1] and not budget.lines


def test_a_scan_leaves_out_the_blanks():
    budget = MunicipalBudget("publication", "2026", scanned=True)
    castle.add_report(budget, [(1, page("E Expense", "1010 TOWN BOARD", row("A.1010.0101"), row("SALARIES", *["700.00"] * 5, None, None, None)))])
    assert [(x.description, x.amount) for x in budget.lines] == [("SALARIES", 0)] and not budget.unread


def test_a_scan_as_printed():
    assert [castle._mend(t) for t in ("$1.8130.1001", "- $W4.8310.2140.0016", "A.7310.0106.001 1", "A.7310.0450 i", "Fund $3 SEWERS", "FundA GENERAL FUND",
                                      "Sorti 600015 CONTRACTUAL", "Total Sort 400045", "E Expense", "SPECIAL PROJECTS")] == [
        "S1.8130.1001", "SW4.8310.2140.0016", "A.7310.0106.0011", "A.7310.0450", "Fund S3 SEWERS", "Fund A GENERAL FUND",
        "Sort1 600015 CONTRACTUAL", "Total Sort1 400045", "Type E Expense", "SPECIAL PROJECTS"]
    rows = castle._mend_rows([[(20, 40, "Dept"), (42, 60, "8310")], [(20, 40, "Total")], [(20, 60, "INSURANCE"), (640, 660, "3,323"), (662, 690, "168.00")]])
    assert [castle._text(r) for r in rows] == ["Total Dept 8310", "INSURANCE 3,323,168.00"]
