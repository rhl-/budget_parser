from westchester_budgets.books.blind_brook_rye_union_free_school_district import actuals, read

EDGES = (250, 300, 350, 400, 450, 500)


def _row(name, *amounts, x=70):
    """A row of the table: the actual, budget, anticipated, budget and change, and a percentage."""
    words = [(x + 20 * i, x + 20 * i + 15, w) for i, w in enumerate(name.split())]
    return words + [(e - 30, e, a) for e, a in zip(EDGES, (*amounts, "0.0%"))] if amounts else words


def _page(title, *rows):
    years = [(e - 40, e, y) for e, y in zip(EDGES, ("2017-2018", "2018-2019", "2018-2019", "2019-2020"))]
    return [_row("BLIND BROOK-RYE"), _row(f"EXPENDITURES: {title}"), years, *rows]


def _lines(page, year="2019-20"):
    return [(x.function, x.object, x.description, int(x.amount)) for x in read([[page]], "2019-20")[year].lines]


SUPERVISION = _page(
    "Supervision",
    _row("SUPERVISION"), _row("2020"), _row("Salary"),
    _row("o Overtime", "1", "2", "3", "4", "2", x=80),
    _row("Equipment -BMPRSS", "10", "20", "30", "40", "20"),
    _row("-BBMS", "100", "200", "300", "400", "200", x=120),
    _row("Total Salaries", "1", "2", "3", "4", "2"),
    _row("Total", "111", "222", "333", "444", "222"),
    _row("TOTAL"), _row("SUPERVISION &", "111", "222", "333", "444", "222"))


def test_each_year_has_its_column():
    assert _lines(SUPERVISION) == [("2020", "", "Salary: Overtime", 4), ("2020", "200", "Equipment: BMPRSS", 40), ("2020", "200", "Equipment: BBMS", 400)]
    assert [amount for *_, amount in _lines(SUPERVISION, "2018-19")] == [2, 20, 200]
    [(year, spent)] = actuals([[SUPERVISION]], "2019-20").items()
    assert (year, spent.total) == ("2017-18", 111)


def test_only_a_functions_own_total_is_compared_with_its_lines():
    budget = read([[SUPERVISION]], "2019-20")["2019-20"]
    assert budget.printed == {"2020": {444}} and budget.notes() == []
    assert budget.names == {"2020": "SUPERVISION"}


def test_a_line_can_have_a_function_of_its_own():
    page = _page("Central Services", _row("1670"), _row("Postage", "1", "1", "1", "1", "0"), _row("Total", "1", "1", "1", "1", "0"), _row("OTHER CHARGES"),
                 _row("Insurance-"), _row("Liability 1910", "2", "2", "2", "2", "0"),
                 _row("Refund of Real"), _row("Property Taxes 1964", "3", "3", "3", "3", "0"))
    assert _lines(page) == [("1670", "", "Postage", 1), ("1910", "", "Insurance: Liability", 2), ("1964", "", "Refund of Real Property Taxes", 3)]


def test_the_name_tells_the_function_under_a_heading_of_several():
    page = _page("Benefits", _row("9010-9060"), _row("Retirement Costs:"), _row("ERS - 14.60%", "1", "1", "1", "1", "0", x=80),
                 _row("Health/Dental Benefits:"), _row("Health Insurance", "2", "2", "2", "2", "0", x=80), _row("Health Waivers", "3", "3", "3", "3", "0", x=80))
    assert [(f, o, a) for f, o, _, a in _lines(page)] == [("9010", "800", 1), ("9060", "800", 2), ("9089", "800", 3)]


def test_pages_without_a_function_or_for_other_years_are_left_out():
    services = _page("BOCES SERVICES", _row("Administration 1981", "1", "1", "1", "1", "0"))
    assert read([[services]], "2019-20") == {}
    assert read([[SUPERVISION]], "2020-21") == {}
