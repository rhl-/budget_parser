from collections import Counter
from decimal import Decimal

from westchester_budgets.books import village_of_pelham_manor as pelham
from westchester_budgets.municipal_pdf import Line, MunicipalBudget, Total


def row(label, *amounts):
    """The label at the left and amounts at the right edges of the five columns; None leaves a cell out."""
    x, cells = 50, []
    for t in label.split():
        cells.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 5
    return cells + [(edge - 4 * len(t), edge, t) for edge, t in zip((300, 370, 450, 530, 600), amounts) if t is not None]


def page(*rows, first="Expended", fourth="Recommend"):
    return [row("SCHEDULE 1-A - GENERAL FUND"), row("", first, "Budget", "Modified", fourth, "Adopted"),
            row("", "2016-2017", "2017-2018", "2017-2018", "2018-2019", "2018-2019"), row("", *"$$$$$"), *rows]


def spending(equipment="1,000", total="211,000", code="A1230", grand="$211,000"):
    return page(row("Manager"), row(f"{code} .1 Personal Services", "9", "190,000", None, "200,000", "200,000"), row("A1230 .2 Equipment", None, None, None, None, equipment),
                row(".203 Office Equipment", None, "2,000", None, "1,000"), row("Ai230 4 Contractual Exp.", None, None, None, None, "10,000"),
                row("401 Vehicle Repair", None, "8,000", None, "10,000"), row("Total", "9", "200,000", None, "211,000", total),
                row("TOTAL GENERAL GOVT", "9", "200,000", None, "211,000", "211,000"), row("GRAND TOTAL GENERAL FUND APPROPRIATIONS"),
                row("$", "9", "$200,000", None, "$211,000", grand), row("", None, "13"))


def income(penalties="15,000"):
    return page(row("REAL PROPERTY TAX"), row("A1090 Penalties", "5", "15,000", None, "15,000", penalties), row("OTHER TAX ITEMS"),
                row("A1110 Sales Use Tax", "5", "70,000", None, "80,000", "80,000"), row("TOTAL", "5", "70,000", None, "80,000", "80,000"),
                row("GRAND TOTAL GENERAL FUND REVENUES"), row("WITHOUT REAL PROPERTY TAX", "10", "85,000", None, "95,000", "95,000"), first="Actual", fourth="Estimate")


def amounts(budget):
    return {(x.side, x.function, x.object): int(x.amount) for x in budget.lines}


def test_reads_the_adopted_budget_and_the_one_of_the_year_before():
    budget = pelham.read_scan({14: [spending()] * 3, 15: [income()] * 3}, "2018-19")
    assert budget.problems() == []
    assert amounts(budget) == {("expense", "1230", "1"): 200_000, ("expense", "1230", "2"): 1_000, ("expense", "1230", "4"): 10_000,
                               ("revenue", "1090", ""): 15_000, ("revenue", "1110", ""): 80_000}
    assert budget.names == {"1230": "Manager"}
    [before] = budget.earlier
    assert (before.year, before.problems()) == ("2017-18", [])
    assert amounts(before)["expense", "1230", "203"] == 2_000 and ("expense", "1230", "2") not in amounts(before)
    assert "2017-18" in budget.remarks[0]


def test_takes_a_misread_amount_or_code_from_the_other_readings():
    budget = pelham.read_scan({14: [spending("4,000"), spending("4,000", code="A7230"), spending()], 15: [income()] * 3}, "2018-19")
    assert budget.problems() == [] and amounts(budget)["expense", "1230", "2"] == 1_000


def test_a_1_that_every_reading_takes_for_a_4_shows_in_the_totals():
    budget = pelham.read_scan({14: [spending()] * 3, 15: [income("45,000")] * 3}, "2018-19")
    assert budget.problems() == [] and amounts(budget)["revenue", "1090", ""] == 15_000


def test_any_other_wrong_amount_stays_a_problem():
    assert pelham.read_scan({14: [spending("7,000")] * 3, 15: [income()] * 3}, "2018-19").problems()
    assert pelham.read_scan({14: [spending()] * 3}, "2018-19").problems()  # no revenue


def test_does_not_choose_between_two_ways_to_add_up():
    one, two = Counter({Decimal(4): 2, Decimal(1): 1}), Counter({Decimal(4): 2, Decimal(1): 1})
    wrong = [([4, 4], 5)]
    assert pelham.ways_to_add_up([one, two], Counter({Decimal(5): 3}), [None] * 3) == wrong
    assert pelham.ways_to_add_up([one, two], Counter({Decimal(5): 3}), [Decimal(1), Decimal(4), Decimal(5)])[0] == ([1, 4], 5)


def left_out(printed):
    """A clerk's 20 and data processing's 7, of which the larger total has only the first."""
    clerk, data = (Line(14, "A", f, "4", "Contractual", Decimal(a), "", "expense") for f, a in (("1410", 20_000), ("1680", 7_000)))
    clerks = Total(14, "Total", Decimal(20_000), True, None, [clerk])
    return MunicipalBudget("grouped-objects", "2024-25", [clerk, data], [clerks, Total(14, "GRAND TOTAL", Decimal(printed), False, data)], uncovered=[data], names={"1680": "Data Processing"})


PAGES = [[]] * 13 + [[row("Data Processing"), row("", None, None, None, "7,000", "7,000")]]


def test_says_that_a_department_is_missing_from_the_larger_totals():
    budget = left_out(20_000)
    assert pelham.own_total_only(budget, PAGES)
    assert budget.problems() == [] and "7,000 for Data Processing (A1680)" in budget.remarks[0] and "27,000" in budget.remarks[0]


def test_a_total_that_is_wrong_in_another_way_stays_a_problem():
    for budget, pages in ((left_out(21_000), PAGES), (left_out(20_000), [[]] * 14)):
        assert not pelham.own_total_only(budget, pages) and budget.problems()
