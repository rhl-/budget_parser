from decimal import Decimal

from westchester_budgets.books import village_of_sleepy_hollow as sleepy
from westchester_budgets.municipal_pdf import Line, MunicipalBudget, Total


def row(label, *amounts):
    """The label at the left, then the columns of Exhibit A: all funds and the five funds. None leaves a cell out."""
    x, cells = 60, []
    for t in label.split():
        x += 4 * len(t) + 3
        cells.append((x - 4 * len(t), x, t))
    return cells + [(400 + 60 * i - 4 * len(a), 400 + 60 * i, a) for i, a in enumerate(amounts) if a is not None]


EXHIBIT = [
    row("SUMMARY OF BUDGET - OPERATING FUNDS"),
    row("TOTAL EXPENDITURES AND OTHER FINANCING USES", "$90,000", "$50,000", "$10,000", "$10,000", "$10,000", "$10,000"),
    row("ESTIMATED REVENUE OTHER THAN REAL PROPERTY TAX LEVY", "$55,000", "$15,000", "$10,000", "$10,000", "$10,000", "$10,000"),
    row("APPROPRIATED RESTRICTED FUND BALANCE (DEBT SERVICE)", "$3,000", "$3,000"),
    row("APPROPRIATED UNASSIGNED FUND BALANCE", "$2,000", "$2,000"),
    row("BE RAISED BY REAL PROPERTY TAX LEVY", "$30,000", "$30,000", "$0", "$0", "$0", "$0"),
]


def line(fund, function, amount, side, page=20):
    return Line(page, fund, function, "", "", Decimal(amount), "", side)


def book(tax=30000):
    lines = [line("A", "1110", 40000, "expense"), line("A", "9901", 10000, "expense", 21), line("A", "1001", tax, "revenue", 30), line("A", "1120", 10000, "revenue", 30), line("A", "1230", 5000, "revenue", 31)]
    lines += [line(f, n, 10000, side, 40) for f in "CEFG" for n, side in (("8160", "expense"), ("2130", "revenue"))]
    return MunicipalBudget("lettered-funds", "2025-26", lines=lines)


def test_exhibit_a_is_read_by_fund_with_every_kind_of_savings():
    amounts, savings = sleepy.read_exhibit(EXHIBIT)
    assert amounts["tax"] == {"A": 30000, "C": 0, "E": 0, "F": 0, "G": 0}
    assert amounts["spending"]["G"] == 10000
    assert [(f, a) for f, _, a in savings] == [("A", 3000), ("A", 2000)]
    assert sleepy.read_exhibit(EXHIBIT[:-1]) is None


def test_an_old_total_is_a_misprint_when_exhibit_a_proves_the_lines():
    budget = book()
    budget.totals = [Total(31, "TOTAL GENERAL FUND REVENUES", Decimal(45500), after=budget.lines[4])]
    sleepy.compare(budget, 8, sleepy.read_exhibit(EXHIBIT))
    assert budget.problems() == []
    assert [t.amount for t in budget.misprints()] == [45500]
    assert "45,500" in budget.remarks[0] and "45,000" in budget.remarks[0]
    assert sum(x.amount for x in budget.lines if x.fund == "A" and x.side == "revenue") == 50000


def test_a_wrong_line_is_still_a_problem():
    budget = book(tax=29500)
    budget.totals = [Total(31, "TOTAL GENERAL FUND REVENUES", Decimal(45000), after=budget.lines[2])]
    sleepy.compare(budget, 8, sleepy.read_exhibit(EXHIBIT))
    assert any("Exhibit A, tax of fund A" in p for p in budget.problems())
    assert budget.remarks == []


def test_total_expenditures_leaves_out_the_transfers_above_it():
    budget = book()
    budget.totals = [Total(21, "TOTAL EXPENDITURES", Decimal(40000), after=budget.lines[1])]
    sleepy.totals_without_transfers(budget)
    assert budget.totals[0].matches


def test_the_year_before_must_balance_except_for_savings():
    assert sleepy.in_order(book())  # its general fund is short by the savings used
    assert not sleepy.in_order(book(tax=36000))
    short = book()
    short.lines[-1].amount -= 500
    assert not sleepy.in_order(short)


def test_a_scan_has_its_revenue_behind_its_spending():
    from decimal import Decimal

    from westchester_budgets.books.village_of_sleepy_hollow import sort_sides
    from westchester_budgets.municipal_pdf import Line, MunicipalBudget, Total

    def line(page, function, amount, side):
        return Line(page, "A", function, "", "", Decimal(amount), "", side)

    lines = [line(5, "1010", 700, "expense"), line(6, "9901", 300, "expense"), line(8, "1001", 900, "revenue"), line(9, "3001", 100, "expense")]
    totals = [Total(6, name, Decimal(n)) for name, n in (("TOTAL EXPENDITURES", 700), ("TOTAL TRANSFERS", 300), ("TOTAL GENERAL FUND", 1000))]
    budget = sort_sides(MunicipalBudget("", "2011-12", lines=lines, totals=[*totals, Total(9, "TOTAL GENERAL REVENUES", Decimal(1000))], uncovered=lines[:]))
    assert [x.side for x in budget.lines] == ["expense", "expense", "revenue", "revenue"] and budget.problems() == []
