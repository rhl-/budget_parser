"""Repairs to scanned books that print the change beside each account."""
from collections import Counter
from decimal import Decimal

from westchester_budgets import change_books, school_books

THIS, NEXT, CHANGE = COLUMNS = (0, 1, 2)
RIGHT = (300, 350, 400)


def _cells(this, following, change):
    return {column: Counter({Decimal(v): 2 for v in values}) for column, values in zip(COLUMNS, (this, following, change)) if values}


def _with_next(cells, known, *rates):
    return change_books._with_known(cells, COLUMNS, 1, Decimal(known), Counter(Decimal(r) for r in rates))


def _page(*rows):
    """A page of a reading: every row a label and its figures, set right in three columns."""
    return [[(50 + 40 * k, 80 + 40 * k, w) for k, w in enumerate(label.split())] + [(x - 20, x, f) for x, f in zip(RIGHT, figures.split())] for label, figures in rows]


BOOK = [("A 1010.400 CONTRACTS", "100 200 100"), ("A 1010.430 TRAVEL", "300 350 50"), ("A 1010.450 SUPPLIES", "700 900 200"),
        ("A 1040.160 CLERK", "5,000 5,600 600"), ("A 1040.450 PAPER", "250 280 30"), ("A 1060.160 MEETING", "2,000 2,500 500")]


def _read(*readings, **known):
    return {x.code: (int(x.before), int(x.after)) for x in change_books.read([[_page(*r)] for r in readings], fewest=3, **known).lines}


def test_an_unchanged_amount_is_put_right_by_the_next_book():
    assert _with_next(_cells([4500], [4500], [0]), 1500)[:2] == (1500, 1500)


def test_a_figure_far_from_any_reading_is_not_taken_from_the_next_book():
    assert _with_next(_cells([4500], [4500], [0]), 9800) is None


def test_the_percentage_tells_which_digit_was_misread():
    cells = _cells([6188872], [8434538], [245686])
    assert _with_next(cells, 8434538, "3.00")[0] in (8188852, 8188872)


def test_a_row_that_proves_itself_outweighs_the_next_book():
    cells = _cells([600000], [627000], [27000])
    assert _with_next(cells, 625000, "4.50")[:2] == (600000, 627000)


def test_a_row_lost_by_the_fullest_reading_comes_from_the_others():
    short = [r for r in BOOK if "1040.450" not in r[0]]
    fullest = [*short, ("A 1060.400 HALL", "50 60 10")]
    book = _read(fullest, BOOK, BOOK)
    assert book["1040.450"] == (250, 280) and book["1060.400"] == (50, 60)


def test_a_misread_account_is_named_by_the_next_book():
    wrong = [(label.replace("1060.160", "1960.160"), figures) for label, figures in BOOK]
    assert "1060.160" in _read(wrong, wrong, after={"1060.160": Decimal(2500), "1040.160": Decimal(5600)})


def test_books_are_read_newest_first_and_only_help_when_they_add_up(monkeypatch):
    seen = {}

    def read(book, reported, st3=None, next_book=None):
        seen[book["budget_year"]] = next_book
        before = school_books.year_before(book["budget_year"])
        line = change_books.Line(1, "1010", "400", "", "", Decimal(5), "1010.400", 1)
        return {"verified": book["budget_year"] != "2022-23"}, {"lines": {(1, 1): {before: line}}}

    monkeypatch.setattr(school_books, "read", read)
    school_books.read_in_turn([({"budget_year": y}, {}) for y in ("2021-22", "2023-24", "2022-23")])
    assert list(seen) == ["2023-24", "2022-23", "2021-22"]
    assert seen == {"2023-24": None, "2022-23": {"1010.400": 5}, "2021-22": None}
