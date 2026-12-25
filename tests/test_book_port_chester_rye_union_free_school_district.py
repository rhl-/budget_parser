from westchester_budgets.books.port_chester_rye_union_free_school_district import actuals, read


def _row(code, name, *amounts):
    """A row of the line by line table; None leaves a column empty."""
    edges = (300, 350, 400, 450, 500, 550)
    return [(10, 20, "A"), (25, 80, code), (90, 150, name)] + [(x - 30, x, a) for x, a in zip(edges, amounts) if a is not None]


HEADINGS = [
    [(330, 350, "2023-24"), (430, 450, "2024-25")],
    [(270, 300, "2022-23"), (320, 350, "2023-24"), (370, 400, "Projected"), (420, 450, "Proposed"), (480, 500, "Budget"), (530, 550, "Budget")],
    [(25, 80, "Account"), (90, 150, "Description"), (260, 300, "Expenditures"), (320, 350, "Budget"), (360, 400, "Expenditures"),
     (420, 450, "Budget"), (470, 500, "Change $"), (520, 550, "Change %")]]
PAGE = HEADINGS + [
    _row("1010.400-00-0000", "SUPPLIES", "1,000", "2,000", "1,500", "3,000", "1,000", "50.00%"),
    _row("1010.450-00-0000", "TRAVEL", "4,000", "5,000", "4,500", "5,000", "0", "0.00%"),
    _row("1010.490-00-0000", "NEW PROGRAM", None, "6,000", "5,500", "6,000", "0", "0.00%"),
    [(10, 40, "1010"), (90, 150, "BOARD"), (270, 300, "5,000"), (320, 350, "13,000"), (370, 400, "11,500"), (420, 450, "14,000"), (470, 500, "1,000")]]


def test_actual_spending_is_the_first_column():
    [(year, spent)] = actuals([[PAGE]], "2024-25").items()
    assert year == "2022-23"
    assert [(x.function, x.object, int(x.amount)) for x in spent.lines] == [("1010", "400", 1000), ("1010", "450", 4000)]


def test_revenue_is_not_spending():
    revenue = HEADINGS + [[(10, 20, "A"), (25, 60, "1001"), (90, 150, "TAXES")] + _row("", "", "10", "20,000", "30,000", "40,000", "20,000", "50.00%")[3:]]
    assert {x.function for x in actuals([[revenue, PAGE]], "2024-25")["2022-23"].lines} == {"1010"}


def test_the_budgets_are_left_to_the_shared_reader():
    assert read([[PAGE]], "2024-25") == {}
