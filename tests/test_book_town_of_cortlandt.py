from decimal import Decimal

from westchester_budgets import books

READER = books.reader_for("town-of-cortlandt")
EDGES = (300, 360, 440, 500, 580, 640, 720)
MORE_EDGES = (340, 400, 460, 520, 580, 640)


def row(code, label, *figures, edges=EDGES):
    """A printed row: a code, a description, and one figure for each column."""
    left = [(50, 50 + 5 * len(code), code)] * bool(code) + [(100, 100 + 5 * len(label), label)] * bool(label)
    return left + [(x - 5 * len(t), x, t) for x, t in zip(edges, figures) if t]


def heading(fund, dept):
    return [[(20, 200, f"FUND - {fund}")], [(20, 200, f"DEPT - {dept}")], [(20, 90, "EXPENDITURE"), (100, 160, "DESCRIPTION"), (680, 720, "ADOPTED")]]


def steady(code, label, amount, adopted=None):
    """A row with the same amount in every column but, perhaps, the last."""
    return row(code, label, *[amount] * 6, adopted or amount)


BOARD = [*heading("10 GENERAL FUND", "1010 TOWN BOARD"), steady("110", "SALARIES", "$1,000"), steady("120", "LONGEVITY", "200"), steady("", "TOTAL 100'S", "$1,200"),
         steady("463", "EDUCATION", "$300"), steady("", "TOTAL 400'S", "$300"), steady("", "TOTAL: TOWN BOARD", "$1,500")]
TAXES = [*heading("10 GENERAL FUND", "980 REVENUES"), steady("1001", "REAL PROPERTY TAXES", "$1,400"), steady("9000", "UNEXPENDED BALANCE", "100"),
         steady("", "TOTAL REVENUES", "$1,500"), steady("", "TAX RATE PER $1,000", "$1.25")]


def tables(*pages, last=False):
    """The budget of some pages, each a list of readings."""
    return READER._tables({n: [READER._table_rows(rows, n)[0] for rows in readings] for n, readings in enumerate(pages, 1)}, "2025", last)


def test_the_adopted_column_adds_up_by_hundred_department_and_fund():
    budget = tables([BOARD], [TAXES])
    assert not budget.problems() and len(budget.totals) == 4
    assert [(x.side, x.fund, x.function, x.object, x.amount) for x in budget.lines] == [
        ("expense", "010", "1010", "110", 1000), ("expense", "010", "1010", "120", 200), ("expense", "010", "1010", "463", 300),
        ("revenue", "010", "1001", "", 1400), ("revenue", "010", "9000", "", 100)]
    assert budget.lines[-1].group == "Savings from earlier years"
    assert budget.names["1010"] == "TOWN BOARD"


def test_only_the_last_column_counts():
    rows = [*heading("10 GENERAL FUND", "1010 TOWN BOARD"), steady("110", "SALARIES", "$900", "$1,000"), steady("", "TOTAL 100'S", "$900", "$1,000")]
    assert [x.amount for x in tables([rows]).lines] == [1000]


def test_specks_do_not_become_lines_or_move_the_column():
    note = [*steady("480", "TAX", "$8,500"), (750, 765, "cee")]
    rows = [*heading("32 HIGHWAY", "1900 SPECIAL ITEMS"), [(50, 70, "9720"), (100, 200, "STATUTORY BONDS"), (712, 716, "7")], note, steady("", "TOTAL 400'S", "$8,500")]
    budget = tables([rows])
    assert not budget.problems() and [x.amount for x in budget.lines] == [8500]


def test_an_amount_read_in_two_pieces_is_put_together():
    assert READER._join([(10, 40, "TOTAL"), (100, 120, "$624"), (124, 140, "396"), (200, 220, "17")]) == [(10, 40, "TOTAL"), (100, 140, "$624,396"), (200, 220, "17")]
    assert [READER._amount(t) for t in ("$O", "7.350", "$7.491.696", "$92._000", "(1,500)", "~1,200", "$7.16", "SALARIES")] == [
        0, 7350, 7491696, 92000, -1500, 1200, Decimal("7.16"), None]


def test_a_total_picks_the_reading_that_reaches_it():
    page = [*BOARD[:3], steady("110", "SALARIES", "$4,000"), *BOARD[4:]]
    other = [*BOARD[:3], steady("110", "SALARIES", "$1,000"), *BOARD[4:]]
    assert tables([page]).problems()
    budget = tables([page, page, other])
    assert not budget.problems() and budget.lines[0].amount == 1000


def test_a_total_that_no_reading_reaches_stays_wrong():
    page = [*BOARD[:-1], steady("", "TOTAL: TOWN BOARD", "$1,700")]
    budget = tables([page, page], last=True)
    [wrong] = [t for t in budget.totals if not t.matches]
    assert wrong.amount == 1700 and budget.problems()


def test_the_proposed_amount_is_a_last_resort_for_a_4_read_for_a_1():
    page = [*heading("10 GENERAL FUND", "1345 PURCHASING"), steady("110", "SALARIES", "$5,000"), steady("120", "LONGEVITY", "11,710", "41,710"),
            steady("", "TOTAL 100'S", "$16,710")]
    assert tables([page]).problems()
    assert tables([page], last=True).lines[1].amount == Decimal(11710)
    page[4] = steady("120", "LONGEVITY", "11,710", "31,710")  # the town may have changed this one
    assert tables([page], last=True).problems()


def test_a_dollar_of_rounding_is_kept_and_noted():
    budget = tables([[*BOARD[:3], *BOARD[3:-1], steady("", "TOTAL: TOWN BOARD", "$1,501")]])
    assert not budget.problems() and [t.off_by for t in budget.totals if t.off_by] == [1]


def test_a_badly_read_code_takes_the_one_printed_beside_the_same_name():
    odd = [*heading("10 GENERAL FUND", "1110 TOWN JUSTICES"), steady("410", "SALARIES", "$700"), steady("$?", "LONGEVITY", "50"), steady("", "TOTAL 100'S", "$750")]
    assert [x.object for x in tables([BOARD], [BOARD], [odd]).lines[-2:]] == ["110", "120"]


def test_codes_are_cleaned():
    def code(text, side="expense", dept="9000"):
        return READER._code(READER.Row(1, "line", "10", dept, text, ""), side)
    assert [code(t) for t in ("190,434", "9010.805", "9550.91", "A472", "AT1", "4440", "zz")] == ["1900.434", "9010.805", "9550.910", "472", "471", "", ""]
    assert code("3089.01", "revenue") == "3089.01"


def test_a_page_with_both_sides_is_about_one_fund():
    page = [*heading("58 MILL COURT", "8130 SEWER"), steady("440", "CONTRACTS", "$3,200"), steady("", "TOTAL: APPROPRIATIONS", "$3,200"),
            *heading("61 MILL COURT", "980 REVENUES"), steady("1001", "REAL PROPERTY TAXES", "$3,200"), steady("", "TOTAL REVENUES", "$3,200")]
    assert {x.fund for x in tables([page]).lines} == {"058"}


def test_the_2026_book_gives_departments():
    def line(label, *figures):
        return [(50, 50 + 4 * len(label), label), *((x - 5 * len(t), x, t) for x, t in zip(MORE_EDGES, figures))]

    def same(label, amount):
        return line(label, *[amount] * 6)

    page = [[(50, 150, "General Fund")], [(50, 200, "Expenditures by Department")], same("Town Board", "150,000"), same("Legal", "250,000"),
            same("Total Expenditures", "400,000"), same("Something else", "900,000")]
    found, table = READER._overview_rows(page, 1)
    assert [(x.kind, x.fund, x.label, x.amounts) for x in found] == [
        ("line", "10", "Town Board", [150000]), ("line", "10", "Legal", [250000]), ("total", "10", "Total Expenditures", [400000])]
    assert table == ""
    assert not READER.add_up(READER._book({1: [found]}), "2026").problems()
