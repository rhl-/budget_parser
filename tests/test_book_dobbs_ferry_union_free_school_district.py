from westchester_budgets.books.dobbs_ferry_union_free_school_district import read


def _row(code, name, *amounts):
    return [(10, 80, code), (90, 200, name)] + [(x - 40, x, a) for x, a in zip((300, 370, 440, 500), amounts)]


PAGE = [
    [(260, 300, "2022-2023"), (330, 370, "2023-2024")],
    [(260, 300, "Adopted"), (330, 370, "Proposed"), (400, 440, "Dollar"), (460, 500, "Percent")],
    [(10, 80, "Budget Account"), (90, 200, "Description"), (260, 300, "Budget"), (330, 370, "Budget"), (400, 440, "Change"), (460, 500, "Change")],
    _row("1010-400-00-0000", "MEMBERSHIPS", "1,000.00", "1,500.00", "500.00", "50.00%"),
    _row("1010-450-00-0000", "SUPPLIES", "2,000.00", "2,000.00", "-", "0.00%"),
    _row("2110-200-04-5300", "EQUIPMENT", "-", "5,000.00", "5,000.00", "****.**%"),
    _row("9730-600-00-0000", "PRINCIPAL", "7,000.00", "-", "-7,000.00", "-100.00%")]


def _amounts(budget):
    return {f"{x.function}-{x.object}": int(x.amount) for x in budget.lines if x.amount}


def test_an_account_that_is_new_is_read_beside_its_stars():
    budgets = read([[PAGE]], "2023-24")
    assert _amounts(budgets["2023-24"]) == {"1010-400": 1500, "1010-450": 2000, "2110-200": 5000}
    assert _amounts(budgets["2022-23"]) == {"1010-400": 1000, "1010-450": 2000, "9730-600": 7000}
