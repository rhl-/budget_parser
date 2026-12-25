from decimal import Decimal

from westchester_budgets.books import town_of_mamaroneck as mamaroneck

SUMMARY = [
    "TOWN OF MAMARONECK", "2026 2026", "2026 Estimated Appropriated 2026", "Fund Fund Appropriations Revenues Fund Balance Tax Levy",
    "A General Fund-Townwide $ 1,600 $ 1,250 - $ 350", "SS Sewer District 700 550 150 -", "TOTAL $ 2,300 $ 1,900 $ 50 $ 350",
    "2025 Estimated Appropriated 2025", "A General Fund-Townwide $ 9 $ 9 - $ -",
]
HEAD = ["NEXT YEAR/ CURRENT YEAR BUDGET ANALYSIS", "ACCOUNTS FOR:", "2024 2025 2025 2025 2025 2026 PCT", "General Fund ACTUAL ORIG BUD REVISED BUD"]
SPENDING = [*HEAD,
    "Al620 TOWN CENTR",
    "Al620 1010 SALARIES 9.00 8.00 8.00 7.00 8.00 1, 100. 00 4.4%",
    "Al620 4005 HTING FL .00 1,000.00 1,000.00 .oo .oo .oo -100.0%",
    "Al620 42 92 207A RENT 172 .87 .00 .00 .00 .00 499. so 57 .1%",
    "Al620 4300 OTHER .00 .00 .00 .00 .00 ,50 .0%",
    "TOTAL TOWN CENTR 9.00 8.00 8.00 7.00 8.00 1,600.00 .1%",
    "GRAND TOTAL 9.00 8.00 8.00 7.00 8.00 1,600.00 .1%",
]
REVENUE = [*HEAD,
    "A9999 1001 RE TAXES -2.00 -3.00 -3.00 -3.00 -3.00 -1,600.00 .0%",
    "558120 2120 SEWER RENT -2.00 -3.00 -3.00 -3.00 -3.00 -550.00 .0%",
    "SS9999 5995 APP FB .00 .00 .00 .00 .00 -150.00 .0%",
    "GRAND TOTAL -4.00 -6.00 -6.00 -6.00 -6.00 -2,300.00 .0%",
]
SEWER = [*HEAD, "S58120 4035 CONS SVCES 1.00 1.00 1.00 1.00 1.00 700.00 .0%", "GRAND TOTAL 1.00 1.00 1.00 1.00 1.00 700.00 .0%"]
PROJECTS = [*HEAD, "H5110 4035 PAVING 1.00 1.00 1.00 1.00 1.00 80.00 .0%", "GRAND TOTAL 1.00 1.00 1.00 1.00 1.00 80.00 .0%"]


def lines(budget):
    return [(x.side, x.fund, x.function, x.object, int(x.amount * 100)) for x in budget.lines]


def test_reports_are_read_and_met_by_every_total():
    budget = mamaroneck.parse([SUMMARY, SPENDING, REVENUE, SEWER, SPENDING, PROJECTS], "2026")
    assert not budget.problems()
    assert lines(budget) == [
        ("expense", "A", "1620", "1010", 110000), ("expense", "A", "1620", "4005", 0), ("expense", "A", "1620", "4292", 49950),
        ("expense", "A", "1620", "4300", 50), ("revenue", "A", "9999", "1001", 160000), ("revenue", "SS", "8120", "2120", 55000),
        ("revenue", "SS", "9999", "5995", 15000), ("expense", "SS", "8120", "4035", 70000)]
    assert budget.names == {"1620": "TOWN CENTR"}
    assert budget.lines[6].group == "Savings from earlier years"


def test_a_missing_report_is_noticed():
    budget = mamaroneck.parse([SUMMARY, SPENDING, REVENUE, PROJECTS, PROJECTS, PROJECTS], "2026")
    assert budget.problems() == ["page 1: Budget summary: expense of fund SS: printed 700 does not match the lines above it"]


def test_other_books_are_left_alone():
    assert mamaroneck.parse([SUMMARY, SPENDING, REVENUE], "2026") is None


def figures(*amounts):
    return [Decimal(a) for a in amounts]


def test_a_department_table_ends_with_revenue_less_spending():
    table = [
        ("Account Table: AMBUL 2022 Adopted Budget", []),
        ("SM.0000.1640 AMBULANCE", figures(1, 1, 1, 1, 1, 90)), ("CHARGES..", []),
        ("Total Type R Revenue", figures(1, 1, 1, 1, 1, 90)),
        ("SM.4189.1015.8760.83 OVERTIME.STORM", figures(1, 1, 1, 1, 1, 40)),
        ("SM.4189.4002 SECTION", figures(8, 1, 1, 1, 1, 1, 60)), ("CONTRACTS", []),
        ("Total Dept 4189 PARAMEDIC", figures(1, 1, 1, 1, 1, 100)), ("SERVICE", []),
        ("Total Type E Expense", figures(1, 1, 1, 1, 1, 100)),
    ]
    funds = {"SM": (1, Decimal(100), Decimal(90))}
    budget = mamaroneck.parse_tables([table, [("Grand Total", figures(0, 0, 0, 0, 0, -10))]], funds, "2022")
    assert not budget.problems()
    assert [(x.side, x.object, x.description, int(x.amount)) for x in budget.lines] == [
        ("revenue", "1640", "AMBULANCE CHARGES", 90), ("expense", "1015.8760.83", "OVERTIME.STORM", 40), ("expense", "4002", "SECTION CONTRACTS", 60)]
    assert budget.names == {"4189": "PARAMEDIC SERVICE"}
    wrong = mamaroneck.parse_tables([table, [("Grand Total", figures(0, 0, 0, 0, 0, -11))]], funds, "2022")
    assert len(wrong.problems()) == 1


def test_the_budget_before_is_read_from_its_own_column():
    rows = [("A.0000.1001 TAXES", figures(1, 2, 30, 4, 5, 60)), ("A.1010.4009 PAPER", figures(1, 2, 30, 4, 5, 60)), ("Grand Total", figures(1, 2, 0, 0, 0, 0))]
    before = mamaroneck.parse_tables([rows], {"A": (1, Decimal(30), Decimal(30))}, "2021", mamaroneck.ADOPTED_BEFORE)
    assert not before.problems()
    assert [int(x.amount) for x in before.lines] == [30, 30]


def test_a_fund_the_table_leaves_out_must_balance():
    rows = [("V.0000.5031 TRANSFERS", figures(1, 2, 3, 4, 5, 60)), ("V.9710.6000 BONDS", figures(1, 2, 3, 4, 5, 50)), ("Grand Total", figures(1, 2, 0, 0, 0, 10))]
    assert "fund V" in mamaroneck.parse_tables([rows], {"A": (1, Decimal(0), Decimal(0))}, "2022").problems()[0]
