from westchester_budgets import books

READER = books.reader_for("hastings-on-hudson-union-free-school-district")
EDGES = (300, 340, 380, 420, 460, 500, 540, 580, 620)
HEADING = [(60, 100, "CATEGORY"), *((x - 20, x, t) for x, t in zip(EDGES, ("BUDGET", "STAFFING", "YEAR", "BUDGET", "STAFFING", "2024-25", "2024-26", "2024-25", "INCREASE")))]


def row(label, before=None, after=None, change=None, program=None):
    """A printed row; None leaves a cell out."""
    figures = zip((300, 420, 540, 620), (before, after, after if program is None else program, change))
    return [(30, 200, label)] * bool(label) + [(x - 20, x, t) for x, t in figures if t is not None]


def lines(*readings):
    budgets = READER.read([[[HEADING, *rows]] for rows in readings], "2024-25")
    before, after = (budgets[y].lines for y in ("2023-24", "2024-25")) if budgets else ((), ())
    return [(x.code, x.description, int(x.amount), int(y.amount)) for x, y in zip(before, after)]


def test_rows_below_a_code_belong_to_it_and_sums_are_not_lines():
    page = [
        row("AUDITING"),
        row("1320.400 Contract Services"), row("External", "$10", "$12", "$2"), row("High Schoo!"), row("Handbook", "$o", "$5]", "$5"), row("", "$10", "$17", "$7"),
        row("1320.450 _Supplies", "$2.000", "$1,500", "{$500)"), row("Paper", "$1,000", "$1,000", "$0"), row("Total Supplies", "$3,000", "$2,500", "($500)"),
        row("TOTAL AUDITING", "$9", "$8", "$7"),
        row("9711.600"), row("Principal"), row("2014", "$3", "$4", "$1")]
    assert lines(page) == [
        ("1320.400", "Contract Services: External", 10, 12), ("1320.400", "Contract Services: High School Handbook", 0, 5),
        ("1320.450", "Supplies", 2000, 1500), ("1320.450", "Paper", 1000, 1000), ("9711.600", "Principal: 2014", 3, 4)]


def test_the_figures_that_fit_together_win():
    wrong, right = [row("1010.450 Supplies", "$200", "$800", "$100", "$800")], [row("1010.450 Supplies", "$200", "$300", "$100")]
    assert lines(wrong, wrong, right) == [("1010.450", "Supplies", 200, 300)]


def test_an_account_that_misses_its_printed_sum_is_left_out():
    page = [row("1010.400 Contracts"), row("Dues", "$10", "$12", "$2"), row("", "$10", "$14", "$4"), row("1010.450 Supplies", "$1", "$1", "$0")]
    assert lines(page) == [("1010.450", "Supplies", 1, 1)]


def test_a_broken_code_is_mended_by_another_reading_or_the_row_is_left_out():
    above = row("5510.160 Salary", "$5", "$6", "$1")
    broken, wrong, right = (row(label, "$1", "$2", "$1") for label in ("540,400", "5840.400 Sports", "5540.400 Sports"))
    assert lines([above, wrong], [above, broken], [above, right])[1] == ("5540.400", "Sports", 1, 2)
    assert lines([above, broken]) == [("5510.160", "Salary", 5, 6)]


def test_another_kind_of_page_has_no_lines():
    assert READER.read([[[row("Glossary")]]], "2024-25") == {}
