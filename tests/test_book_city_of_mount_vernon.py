from collections import Counter
from decimal import Decimal

from westchester_budgets.books import city_of_mount_vernon as mount_vernon

D = Decimal
EDGES = (400, 500, 600)


def row(label, *amounts):
    """A printed row: words from the left, amounts that end at the right edges of the columns; "" leaves a column empty."""
    words, x = [], 50
    for word in label.split():
        words.append((x, x + 6 * len(word), word))
        x += 6 * len(word) + 4
    return words + [(edge - 5 * len(a), edge, a) for edge, a in zip(EDGES, amounts) if a]


def headings(first, years=("2023", "2022", "2021"), kinds=("PROPOSED", "ADOPTED", "ADOPTED")):
    return [row("" if first == "CODE" else "Account", *kinds), row(first, *years)]


def book(more=()):
    summary = headings("", years=("2023", "2022", "2021")) + [
        row("TOTAL ESTIMATED REVENUE", "(3,000)", "(2,000)", "(2,000)"),
        row("NET PROPERTY TAXES TO BE LEVIED", "7,000", "6,000", "5,000"),
        row("PRIOR YEAR TAX ON FORMER EXEMPT PROPERTY", "(500)", "(500)", "(500)")]
    revenue = headings("CODE") + [
        row("A 1081 Payment in Lieu of Taxes", "1,000", "1,500", "2,000"), row("A 1091 Interest on Special Assessment"),
        row("Zombie Home Program (500k ARPA)", "2,000", "500"), row("TOTAL", "3,000", "2,000", "2,000")]
    spending = headings("Number") + [
        row("A 3640 EMERGENCY MANAGEMENT"), row("A 3640.101 Salaries and wages", "8,000", "6,000", "5,000"),
        row("A 3640.402 Travel Expense", "1,500", "1,500", "1,000"), row("CERT", "", "", "500"),
        row("DEPT. TOTAL", "9,500", "7,500", "6,500"),
        row("Provision for Uncollected Taxes", "1,000", "1,000", "1,000"), row("GRAND TOTALS", "10,500", "8,500", "7,500")]
    salaries = headings("CODE") + [row("A 3640.101 Salaries and wages"), row("Director", "8,000", "6,000", "5,000")]
    return [summary, revenue, spending, salaries, *more]


def test_every_column_is_a_budget_that_balances():
    read = mount_vernon.load(book())
    budgets = [mount_vernon.budget(read, n) for n in range(3)]
    assert [b.year for b in budgets] == ["2023", "2022", "2021"]
    assert [b.problems() for b in budgets] == [[], [], []]
    assert [sum(x.amount for x in b.lines if x.side == "expense") for b in budgets] == [10500, 8500, 7500]
    assert read.proposed and read.names["3640"] == "EMERGENCY MANAGEMENT"


def test_a_line_without_a_code_gets_its_department_or_its_source():
    lines = {x.description: x for x in mount_vernon.budget(mount_vernon.load(book()), 2).lines}
    assert lines["CERT"].function == "3640" and lines["Provision for Uncollected Taxes"].function == ""
    assert lines["Property tax levy"].group == "Property tax"
    first = {x.description: x for x in mount_vernon.budget(mount_vernon.load(book()), 0).lines}
    assert first["Zombie Home Program (500k ARPA)"].group == "Federal aid"


def test_a_total_that_the_book_has_wrong_is_reported():
    pages = book()
    pages[2][-1] = row("GRAND TOTALS", "9,500", "8,500", "7,500")
    wrong, right, _ = (mount_vernon.budget(mount_vernon.load(pages), n) for n in range(3))
    assert any("GRAND TOTALS" in p for p in wrong.problems()) and not right.problems()


def test_books_with_a_year_in_two_columns_are_left_to_the_shared_reader():
    pages = book()
    pages[0][1] = row("", "2023", "2022", "2022")
    assert mount_vernon.load(pages).years == []


def test_misread_figures_are_settled_only_when_one_way_fits():
    cells = [Counter({D(4000): 2, D(1000): 1}), Counter({D(500): 3})]
    assert mount_vernon._settle(cells, Counter({D(1500): 3})) == 0
    assert max(cells[0], key=cells[0].get) == 1000
    unsure = [Counter({D(4000): 2, D(1000): 1}), Counter({D(4000): 2, D(1000): 1})]
    assert mount_vernon._settle(unsure, Counter({D(5000): 3})) is None


def test_scanned_codes():
    assert mount_vernon._function(Counter({("3420", "451"): 1}), "3120") == "3120"
    assert mount_vernon._function(Counter({("1411", "101"): 1}), "1410") == "1411"
    assert mount_vernon._function(Counter(), "1410") == ""
    m = mount_vernon.SCANNED_ACCOUNT.match("A[3120.110 | [Overtime Pay")
    assert (m["function"], m["object"], m["name"]) == ("3120", "110", "Overtime Pay")


def test_an_amount_read_as_two_words_is_joined():
    assert [w[2] for w in mount_vernon._joined([(50, 80, "TOTAL"), (360, 375, "14,849"), (380, 400, "863")])] == ["TOTAL", "14849863"]


def test_a_later_book_outvotes_a_misreading():
    def seen(amounts, total):
        lines = [mount_vernon.Seen("line", Counter([("3150", o)]), Counter([n]), [Counter([Decimal(a)])], 1, "expense", n, "3150", o)
                 for o, n, a in amounts]
        return [*lines, mount_vernon.Seen("total", Counter(), Counter(["TOTAL"]), [Counter([Decimal(total)])], 1, "expense", "TOTAL")]

    own = mount_vernon.Scanned(["2013"], seen([("101", "Salaries", 40000), ("110", "Overtime Pay", 2500)], 12500), [])
    later = mount_vernon.Scanned(["2013"], seen([("101", "Salaries", 10000), ("110", "Overtime Pay", 2500)], 12500), [])
    mount_vernon._pool(own, [later])
    mount_vernon._settle([r.cells[0] for r in own.rows[:2]], own.rows[2].cells[0])
    assert [mount_vernon._commonest(r.cells[0]) for r in own.rows] == [10000, 2500, 12500]


def test_a_1_that_every_reading_has_as_a_4_is_put_back():
    cells = [Counter({D(75000): 5}), Counter({D(4000): 5}), Counter({D(2500): 5})]
    assert mount_vernon._settle(cells, Counter({D(78500): 5})) is None
    assert mount_vernon._settle(cells, Counter({D(78500): 5}), ones=True) == 1
    assert [mount_vernon._commonest(c) for c in cells] == [75000, 1000, 2500]
    twice = [Counter({D(4000): 5}), Counter({D(4000): 5})]
    assert mount_vernon._settle(twice, Counter({D(5000): 5}), ones=True) is None  # which of the two is it?


def test_the_years_above_the_columns_are_not_a_line():
    row = [(40, 60, "cove"), (500, 520, "2012"), (600, 625, "20114"), (700, 720, "2010")]
    assert mount_vernon._seen([row], 3, [520, 625, 720]) == []
