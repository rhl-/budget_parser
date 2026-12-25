from westchester_budgets.books.briarcliff_manor_union_free_school_district import actuals, read

EDGES = (250, 300, 350, 400, 450, 500)


def _row(words, *amounts):
    """Label words, then amounts under the columns; None leaves a column empty."""
    return words + [(x - 30, x, a) for x, a in zip(EDGES, amounts) if a is not None]


def _account(code, name, *amounts):
    return _row([(20, 60, code)] + ([(100, 180, name)] if name else []), *amounts)


def _name(text):
    return [(100, 180, text)]


YEARS = [(x - 34, x - 1, y) for x, y in zip(EDGES, ("2018-19", "2019-20", "2020-21", "2021-22"))]
SUMMARY = [YEARS, _row([(20, 90, "TOTAL"), (92, 160, "EXPENDITURES")], "100,000", "101,000", "210,000", "220,000", "10,000", "4.76%")]
ACCOUNTS = [
    YEARS,
    _account("A2250.15", "Salaries", "60,000", "61,000", "150,000", "150,000", "0", "0.00%"),
    _name("SPECIAL"), _name("EVENTS -"),
    _account("A2250.16", "", "10,000", "10,000", "20,000", "20,000", "0", "0.00%"),
    _name("SUPERVISION"), _name("OFﬁCE"),
    _name("New"),
    _account("A2250.2", "", None, None, "5,000", "5,000", "0", "0.00%"),
    _name("Equipment"),
    _account("A2250.49", "BOCES", "30,000", "30,000", "35,000", "30,000", "-5,000", "-14.29%"),
    _row([(120, 200, "Programs")], "100,000", "101,000", "210,000", "205,000", "-5,000", "-2.38%")]


def _boces(amount):
    return [YEARS, _row([(20, 60, "Special"), (62, 110, "Education"), (150, 180, "2250.49")], None, None, "35,000", amount, "10,000", "28.57%")]


def test_two_budgets_and_two_years_of_spending():
    pages = [SUMMARY, ACCOUNTS, _boces("45,000")]
    assert {y: int(b.total) for y, b in read([pages], "2021-22").items()} == {"2021-22": 220000, "2020-21": 210000}
    assert {y: int(b.total) for y, b in actuals([pages], "2021-22").items()} == {"2018-19": 100000, "2019-20": 101000}


def test_a_name_has_as_many_rows_below_its_account_as_above():
    names = [x.description for x in read([[SUMMARY, ACCOUNTS]], "2021-22")["2021-22"].lines]
    assert names == ["Salaries", "SPECIAL EVENTS - SUPERVISION OFfiCE", "New Equipment", "BOCES"]


def test_the_second_table_settles_a_purchase_from_boces_and_a_note_says_so():
    budget = read([[SUMMARY, ACCOUNTS, _boces("45,000")]], "2021-22")["2021-22"]
    assert int(budget.lines[-1].amount) == 45000
    assert budget.notes() == ["function 2250: lines add up to 220,000, printed as 205,000"]


def test_a_second_amount_that_does_not_reach_the_total_changes_nothing():
    budget = read([[SUMMARY, ACCOUNTS, _boces("44,000")]], "2021-22")["2021-22"]
    assert int(budget.total) == 205000 and budget.problems(220000)
