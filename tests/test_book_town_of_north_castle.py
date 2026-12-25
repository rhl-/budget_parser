from decimal import Decimal

from westchester_budgets import books

READER = books.reader_for("town-of-north-castle")
EDGES = (300, 400, 500, 600)


def row(label, *figures):
    """A printed row, as words with their left and right edges; None leaves a cell out."""
    words, x = [], 20
    for word in label.split():
        words.append((x, x + 5 * len(word), word))
        x += 5 * len(word) + 5
    return words + [(end - 5 * len(t), end, t) for end, t in zip(EDGES, figures) if t is not None]


def headings(*words):
    return [(end - 5 * len(w), end, w) for end, w in zip(EDGES, words)]


def numbered(number, side, *rows):
    """A page of the reports with long account numbers. The adopted column is the third."""
    top = row("Ledger Account Description") + [(270, 299, "2026"), (301, 330, "Budget"), (440, 469, "2027"), (471, 500, "Adopted")]
    return READER.Page(number, [row(f"General - {side}"), top, *rows], "2027")


def named(number, table, *rows, year="2020"):
    """A page of the older reports, in which an account has only a name."""
    return READER.Page(number, [row(f"Account Table: {table} NO H Budget Preparation Publication"), row(f"Fiscal Year: {year} Period From: 1 To: 12"),
                                row("Description") + headings("Actual", "PRELIM", "ADOPTED", "Stage"), *rows], year)


REVENUE = numbered(1, "Revenues", row("REVENUES (1000)"), row("A00-1000-1001-0000-0000 PROPERTY TAXES", "$90", "$1", "$100"),
                   row("Total:", "$90", "$1", "$100"), row("Total General Revenue", "$90", "$1", "$100"))


def expense(salaries="$60", total="$100", fund="$100"):
    return numbered(2, "Expenditures", row("TOWN BOARD (1010)"), row("A00-1010-0110-0000-0000 SALARIES", "$9", "$1", salaries), row("A00-1010-0411-0001-0000 SUPPLIES", "$9", "$1", "$40"),
                    row("Total:", "$90", "$1", total), row("Total General Expenditures", "$90", "$1", fund))


def test_a_report_with_account_numbers_gives_its_adopted_column():
    budget, wrong = READER.add_up([REVENUE, expense()], "2027")
    assert not budget.problems() and not wrong
    assert [(x.fund, x.function, x.object, x.amount) for x in budget.lines] == [("A", "1001", "", 100), ("A", "1010", "0110", 60), ("A", "1010", "0411.0001", 40)]
    assert budget.names["1010"] == "TOWN BOARD"


def test_a_line_that_is_misread_is_found_and_not_covered_up():
    budget, wrong = READER.add_up([REVENUE, expense(salaries="$75")], "2027")
    assert budget.problems() and 2 in wrong


def test_the_readings_of_a_page_help_each_other():
    """One reading has a wrong amount, and the other lacks a row. Only one of the amounts reaches the total."""
    short = numbered(2, "Expenditures", row("TOWN BOARD (1010)"), row("A00-1010-0110-0000-0000 SALARIES", "$9", "$1", "$60"),
                     row("Total:", "$90", "$1", "$100"), row("Total General Expenditures", "$90", "$1", "$100"))
    budget, _ = READER.add_up([REVENUE, READER.merged([expense(salaries="$75"), short])], "2027")
    assert not budget.problems()
    assert [x.amount for x in budget.lines] == [100, 60, 40]
    assert [x.object for x in READER.merged([short, expense()]).rows] == ["0110", "0411.0001", "", ""]


def test_a_row_only_one_reading_has_is_put_in_its_place():
    more = numbered(2, "Expenditures", row("A00-1010-0110-0000-0000 SALARIES", "$9", "$1", "$60"), row("A00-1010-0118-0000-0000 LONGEVITY", "$9", "$1", "$5"), row("A00-1010-0411-0000-0000 SUPPLIES", None, None, None))
    most = numbered(2, "Expenditures", row("A00-1010-0110-0000-0000 SALARIES", "$9", "$1", "$60"), row("A00-1010-0411-0000-0000 SUPPLIES", "$9", "$1", "$40"), row("Total:", "$9", "$1", "$105"))
    assert [x.object for x in READER.merged([most, more]).rows] == ["0110", "0118", "0411", ""]


def test_a_1_that_is_read_as_a_4_is_put_right_only_to_reach_every_total():
    budget, _ = READER.add_up([REVENUE, expense(salaries="$64", total="$101", fund="$100")], "2027")
    assert [x.amount for x in budget.lines][1:] == [61, 40]
    budget, _ = READER.add_up([REVENUE, expense(salaries="$64", total="$104", fund="$104")], "2027")
    assert [x.amount for x in budget.lines][1:] == [64, 40]


def test_the_percentage_of_a_row_says_which_4_is_a_1():
    def kinds(*lines):
        return [READER.Row(1, "line", "A", "expense", "1410", "", label, [Decimal(a)], grown=[(Decimal(before), Decimal(change))]) for label, a, before, change in lines]
    retirement, education = kinds(("RETIREMENT", 4806, 4806, 0), ("EDUCATION", 4000, 1000, 0))
    assert READER.cells(retirement)[0][1] == 4806 and READER.cells(education)[0][1] == 1000
    # An amount that was read and fits is kept, though 237,018.72 would nearly fit too.
    clerk, = kinds(("SALARIES", "237048.72", "304689.25", "-22.20"))
    assert READER.cells(clerk)[0][1] == Decimal("237048.72")
    assert READER.growth([*row("DUES"), *((40 * n, 40 * n + 30, "1,880.00") for n in range(5, 13)), (520, 550, "0.00%")], 510) == [(Decimal(1880), Decimal("0.00"))]


NAMED = (
    named(2, "EXP", row("Fund A GENERAL FUND"), row("Dept 1010 TOWN BOARD"), row("SALARIES....", "8.00", "60.00", "60.00", "0.00%"), row("MTA TAX", "1.00", "40.00", "40.00", "0.00%"), row("Total Dept 1010")),
    # The total is on the next page, with the name of the department in front.
    named(3, "EXP", row("Fund A GENERAL FUND"), row("Dept 1010 TOWN BOARD"), row("TOWN BOARD", "9.00", "100.00", "100.00", "0.00%"), row("Total Fund A"), row("GENERAL FUND", "9.00", "100.00", "100.00", "0.00%")))


def test_an_older_report_whose_revenue_has_no_departments():
    revenue = named(1, "ALL REV", row("A PROPERTY TAXES ..", "80.00", "95.00", "95.00", "0.00%"), row("A DOG LICENSES", "1.00", "5.00", "5.00", "0.00%"),
                    row("Total Fund A"), row("GENERAL FUND", "(81.00)", "(100.00)", "(100.00)", "0.00%"))
    budget, wrong = READER.add_up([revenue, *NAMED], "2020")
    assert not budget.problems() and not wrong
    assert [(x.side, x.function, x.description, x.amount) for x in budget.lines] == [
        ("revenue", "", "PROPERTY TAXES", 95), ("revenue", "", "DOG LICENSES", 5), ("expense", "1010", "SALARIES", 60), ("expense", "1010", "MTA TAX", 40)]


def test_revenue_without_departments_counts_as_checked_only_if_the_fund_agrees():
    revenue = named(1, "REV", row("Fund A GENERAL FUND"), row("PROPERTY TAXES", "80.00", "93.00", "93.00", "0.00%"), row("Total Fund A"), row("GENERAL FUND", "(81.00)", "(100.00)", "(100.00)", "0.00%"))
    budget, _ = READER.add_up([revenue, *NAMED], "2020")
    assert budget.problems() and budget.uncovered


def test_amounts_and_codes_as_text_recognition_gives_them():
    assert READER.money("479,00") == 479 and READER.money("$O") == 0 and READER.money("($1,303)") == -1303
    assert READER.money("5,829,264,00") == Decimal("5829264.00")
    assert [w[2] for w in READER.with_signs([row("X Y", "30", "8228", "$30", "300")])[0][2:]] == ["$0", "$228", "$30", "300"]
    assert READER.fund_of(["A00", "AQ0", "A00"]) == "A" and READER.fund_of(["DA0"]) == "DA"
    assert READER.district("SIB", "SEWER DIST 1") == "S1B" and READER.district("$$3", "SEWER 3") == "SS3"


def test_the_tilt_of_a_page():
    words = [(x, 100 * line + .01 * x, x + 20, 100 * line + .01 * x + 8, "w") for line in range(1, 6) for x in range(50, 700, 50)]
    assert abs(READER.tilt(words) - .01) < .0005


def test_a_dotted_rule_is_taken_out_and_letters_stay():
    class Picture:
        width, height, stride, xres = 200, 20, 200, 100
        samples = bytearray(b"\xff" * 4000)
    for x in range(200):
        if x % 5 < 3:
            Picture.samples[10 * 200 + x] = 0
    for y in range(2, 7):
        Picture.samples[y * 200 + 50] = 0
    out = READER.without_boxes(Picture)[-4000:]
    assert set(out[10 * 200:11 * 200]) == {255} and [out[y * 200 + 50] for y in range(2, 7)] == [0] * 5


def test_a_fund_whose_total_is_on_a_lost_page_is_left_out_and_named():
    page = numbered(3, "Expenditures", row("LIBRARY (7410)"), row("L00-7410-0110-0000-0000 SALARIES", "$9", "$1", "$30"), row("Total:", "$90", "$1", "$30"))
    budget = READER.without_lost_pages(READER.add_up([REVENUE, expense(), page], "2027")[0])
    assert {x.fund for x in budget.lines} == {"A"} and not budget.problems()
    assert len(budget.remarks) == 1 and "fund L is left out" in budget.remarks[0]
