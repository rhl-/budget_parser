from decimal import Decimal

from westchester_budgets import books, school_books
from westchester_budgets.school_pdf import Line, SchoolBudget

READER = books.reader_for("bedford-central-school-district")
EDGES = (300, 400, 500, 600)


def row(label, *figures, edges=EDGES):
    """A printed row; None leaves a cell out."""
    return [(60, 60 + 5 * len(label), label)] * bool(label) + [(x - 5 * len(t), x, t) for x, t in zip(edges, figures) if t is not None]


def department(name, *rows, total):
    return [row("2022-2023 2023-2024 2024-2025 Increase/"), row("Actual Budget Budget (Decrease)"), *([row(name)] if name else []), *rows, total]


SUMMARY = [row("Revenues"), *department("Revenue", row("Property Tax", "80", "95", "105", "10"), total=row("Total", "80", "95", "105", "10"))]
DETAIL = [
    row("Function Detail"),
    *department("Personnel Office", row("Salaries", "$10", "$20", "$30", "$10"), row("Equipment", "$0", "$0", "$0", "$0"), row("Contractual", "$1", "$2", "$3", "$1"),
                row("", "$1", "$1", "$1", "$0"), total=row("Total Personnel Office", "$12", "$23", "$34", "$11")),
    row("TOTAL GENERAL SUPPORT", "$12", "$23", "$34", "$11"),
    # A row without a figure for the first year, and a total without a name.
    *department("Teaching", row("Salaries", "$40", "$50", "$55", "$5"), row("Materials and Supplies", None, "$2", "$1", "($1)"), total=row("", "$40", "$52", "$56", "$4")),
    *department("", row("Salaries", "$7", "$8", "$5", "($3)"), total=row("Total Guidance", "$7", "$8", "$5", "($3)")),
    *department("Employee Benefits", row("Dental", "$5", "$6", "$7", "$1"), row("Rewards", "$1", "$2", "$3", "$1"), total=row("Total Employee Benefits", "$6", "$8", "$10", "$2")),
]
BY_FUNCTION = [row("Administrative, Program, Capital Budget (APC)"), *(row(name, amount, amount) for name, amount in (
    ("Legal", "14"), ("Human Resources", "20"), ("", "34"), ("Teaching in Regular School", "46"), ("Special Education", "9"),
    ("Occupational Education", "10"), ("Guidance", "5"), ("Employee Benefits", "10"), ("Total Budget", "105")))]
PAGES = [SUMMARY, DETAIL, [row("REVENUE DETAIL")], BY_FUNCTION]


def test_departments_become_the_functions_that_add_up_to_them():
    budgets = READER.read([PAGES], "2024-25")
    assert {y: b.total for y, b in budgets.items()} == {"2024-25": 105, "2023-24": 91}
    lines = [(x.function, x.object, x.description, x.amount) for x in budgets["2023-24"].lines if x.amount]
    assert lines == [
        ("1420-1430", "", "Salaries", 20), ("1420-1430", "", "Contractual", 2), ("1420-1430", "450", "Materials and Supplies", 1),
        ("2110+2280", "", "Salaries", 50), ("2110+2280", "450", "Materials and Supplies", 2), ("2810", "", "Salaries", 8),
        ("9060", "800", "Dental", 6), ("9089", "800", "Rewards", 2)]
    assert budgets["2024-25"].names["2110+2280"] == "Teaching" and budgets["2024-25"].names["2810"] == "Guidance"
    assert budgets["2024-25"].notes() == []


def test_the_first_column_is_what_was_spent():
    [(year, spent)] = READER.actuals([PAGES], "2024-25").items()
    assert year == "2022-23" and spent.total == 65


def test_a_department_the_states_page_does_not_explain_is_left_out():
    unknown = [PAGES[0], PAGES[1], PAGES[2], [r for r in BY_FUNCTION if "Legal" not in r[0][2]]]
    assert READER.read([unknown], "2024-25")["2024-25"].total == 71
    assert READER.read([[SUMMARY, DETAIL]], "2024-25") == {}


def test_a_report_is_added_up_where_a_book_prints_functions_together():
    filed = {"1420": 1, "1430": 2, "1480": 3, "2110": 10, "2250": 20, "2280": 5, "9711": 7}
    assert school_books._as_printed(filed, ["1420-1480", "2110+2280", "2250"]) == {"1420-1480": 6, "2110+2280": 15, "2250": 20, "9711": 7}
    spent = SchoolBudget("2022-23", lines=[Line(1, "2110+2280", "", "", "", Decimal(15)), Line(1, "2250", "", "", "", Decimal(20))])
    assert school_books.against_st3(spent, {"2110": 10, "2250": 20, "2280": 5})["off"] == {}
