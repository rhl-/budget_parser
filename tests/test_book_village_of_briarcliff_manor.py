"""Briarcliff Manor's books of 2020-21 to 2022-23, with made-up rows."""
from decimal import Decimal

from westchester_budgets.books import village_of_briarcliff_manor as briarcliff

HEADS = [(300, 330, "ACTUAL"), (360, 390, "ORIGINAL"), (420, 450, "REVISED"), (480, 510, "YTDActual"), (540, 570, "PROJECTED"), (640, 667, "ADOPTED"), (720, 742, "Detail")]
YEARS = [(310, 330, "2020"), (370, 390, "2021"), (430, 450, "2021"), (490, 510, "2021"), (550, 570, "2021"), (650, 667, "2022"), (725, 742, "2022")]


def words(text: str, x: float = 30) -> list[tuple]:
    out = []
    for word in text.split():
        out.append((x, x + 4 * len(word), word))
        x += 4 * len(word) + 3
    return out


def row(label: str, amount: str = "", before: str = "9") -> list[tuple]:
    """A line of the table: its amount this year stands in the sixth column, and another year's in the first."""
    return words(label) + ([(330, 351, before), (660, 687, amount)] if amount else [])


def page(*rows, fund: str = "A - General Fund", title: str = "DETAIL EXPENDITURES 04-30-2021") -> list:
    return [words(briarcliff.TITLE), words(title), words(f"FUND {fund}"), YEARS, HEADS, *rows]


def test_reads_the_adopted_column_and_not_the_remarks_beside_it():
    remark = [*words("2 vehicles leased March 2020"), (730, 756, "700")]
    budget = briarcliff.read_pages([page(row("A1010 - Board"), row("A1010 420 Supplies", "700"), remark, row("TOTAL ORG A1010", "700"),
                                         row("TOTAL FUND A", "700"))], "2021-22")
    assert [(x.function, x.object, x.description, x.amount, x.side) for x in budget.lines] == [("1010", "420", "Supplies", 700, "expense")]
    assert budget.names == {"1010": "Board"} and not budget.problems()


def test_a_name_on_the_row_below_and_an_office_without_a_total():
    budget = briarcliff.read_pages([page(row("A3410 201 Equipment", "50"), row("A4540 212", "10"), row("Radio Repair"), row("A4540 420 Supplies", "5"),
                                         row("TOTAL ORG A4540", "15"), row("TOTAL FIRE", "65"), row("TOTAL FUND A", "65"))], "2021-22")
    assert [x.description for x in budget.lines] == ["Equipment", "Radio Repair", "Supplies"]
    assert not budget.problems()


def test_rounding_is_allowed_from_one_total_to_the_next_and_reported_in_full():
    office = lambda n: [row(f"A{n} 100 Pay", "1,002"), row(f"TOTAL ORG A{n}", "1,000")]  # noqa: E731
    budget = briarcliff.read_pages([page(*office(1010), *office(1110), row("TOTAL EXECUTIVE", "2,000"), row("TOTAL FUND A", "2,000"))], "2021-22")
    assert not budget.problems()
    assert [t.off_by for t in budget.totals] == [-2, -2, -4, -4]


def test_a_larger_total_does_not_make_up_for_an_office_that_is_wrong():
    budget = briarcliff.read_pages([page(row("A1325 101 Pay", "1,003"), row("TOTAL ORG A1325", "1,000"), row("A1980 498 Tax", "5"), row("TOTAL ORG A1980", "5"),
                                         row("TOTAL TREASURER", "1,005"), row("TOTAL FUND A", "1,005"))], "2021-22")
    assert budget.problems() == ["page 1: TOTAL ORG A1325: printed 1,000 does not match the lines above it"]


def revenue(fund: str, amount: str) -> list:
    bracket = [(690, 692, ")")]
    code = fund[0]
    return page(row(f"{code}0102 1001 Tax", f"({amount}") + bracket, row(f"TOTAL ORG {code}0102", f"({amount}") + bracket,
                row(f"TOTAL FUND {code}", f"({amount}") + bracket, fund=fund, title="DETAIL REVENUE 04-30-21")


def spending(fund: str, amount: str) -> list:
    code = fund[0]
    return page(row(f"{code}1010 420 Supplies", amount), row(f"TOTAL ORG {code}1010", amount), row(f"TOTAL FUND {code}", amount), fund=fund)


def test_savings_are_added_only_where_they_are_what_revenue_is_short_by():
    pages = [revenue("A - General Fund", "600"), revenue("L - Library Fund", "50"), spending("A - General Fund", "1,600"), spending("L - Library Fund", "80")]
    plain = ["General Fund (A) Fund Balance Transfer $1,000 VALUE", "LIBRARY FUND REVENUE BY SOURCE Use of Fund Balance, 20, 7.51%"]
    budget = briarcliff.read_pages(pages, "2021-22", plain)
    assert not budget.problems()
    assert [(x.fund, x.function, x.amount) for x in budget.lines if x.side == "revenue"] == [("A", "0102", 600), ("L", "0102", 50), ("A", "0599", Decimal(1000))]
    assert budget.remarks == ["Library Fund: the revenue listed is $30 less than the spending, and the list does not say why"]


def test_leaves_other_years_to_the_shared_reader():
    assert briarcliff.read("not opened.pdf", "2023-24") is None


def test_the_lines_of_an_office_can_miss_its_total_by_half_a_dollar_each():
    lines = lambda n: [row(f"A1010 {100 + i} Item", "10") for i in range(n)]  # noqa: E731
    total = [row("TOTAL ORG A1010", "63"), row("TOTAL FUND A", "63")]
    assert not briarcliff.read_pages([page(*lines(6), *total)], "2021-22").problems()
    five = [*lines(5), row("A1010 200 None", "0")]
    assert briarcliff.read_pages([page(*five, row("TOTAL ORG A1010", "53"), row("TOTAL FUND A", "53"))], "2021-22").problems()
