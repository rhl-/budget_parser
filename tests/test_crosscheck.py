import csv
from pathlib import Path

from westchester_budgets import crosscheck as c

CHECKS = Path(__file__).parent.parent / "data/checks"


def line(number, amount, file="new.pdf", **more):
    return {"side": "expense", "fund": "A", "function": str(1000 + number), "object": "400", "department": "", "description": f"Item {number}",
            "amount": str(amount), "page": "1", "file": file} | more


def test_a_row_must_agree_with_its_printed_change():
    rows = [((100.0 * n, 100.0 * n + 7 * n, 7.0 * n), 1) for n in range(1, 31)]
    assert c.differences(rows) == {(3, 1): (0, 2)}
    assert c._holds((100.0, 107.0, 7.0), 1, 0, 2) and not c._holds((100.0, 407.0, 7.0), 1, 0, 2)  # a 1 read as a 4
    assert c.differences(rows[:5]) == {}  # too few to learn from


def test_the_percentage_counts_from_the_column_that_fits_best():
    rows = [((100.0 * n, 100.0 * n + (5 if n == 3 else 0), 110.0 * n), 2, 10.0) for n in range(1, 31)]
    assert c.growths(rows) == {(3, 2): 0}  # the second column, an adjusted budget, fits all rows but one
    assert c.percent([(0, 1, "Paper"), (2, 3, "5,000"), (4, 5, "-2.94%")]) == -2.94
    assert c.numbers([(0, 1, "Paper"), (2, 3, "5,000"), (4, 5, "-2.94%")]) == (5000.0,)


def test_amounts_can_stand_below_the_name():
    rows = c._named([[(0, 1, "001.1410.0444"), (2, 3, "LEGAL"), (4, 5, "ADS")], [(6, 7, "2,325.00"), (8, 9, "4,300.00")]])
    assert c.locate(line(410, 4300, description="LEGAL ADS"), rows) == ((2325.0, 4300.0), 1, None)


def test_the_next_book_repeats_a_budget_and_a_change_is_listed():
    old = [line(n, 100 * n, "old.pdf") for n in range(1, 31)]
    new = [line(n, 100 * n + n) for n in range(1, 31)]
    # each row of the new book: last year's budget, spent so far, the new budget
    located = [((100.0 * n if n != 9 else 950.0, 13.0 * n, 100.0 * n + n), 2, None) for n in range(1, 31)]
    books, differ = c.check_place("x", {"2025": old, "2026": new}, {"2025": [None] * 30, "2026": located})
    assert (books[0]["lines"], books[0]["next"], books[0]["confirmed"], books[0]["differs"]) == (30, 29, 29, 1)
    assert [(d["function"], d["amount"], d["other_book_says"]) for d in differ] == [("1009", "900", 950.0)]
    assert books[1]["confirmed"] == 0  # nothing newer to compare with


def test_why_the_other_book_differs():
    assert c.one_digit(1200, 4200) and not c.one_digit(1200, 4300) and not c.one_digit(200, 1200)
    assert c.reason(1200, None, True, 4200, (90.0, 1200.0), True) == c.OTHER_COLUMN
    assert c.reason(1200, ((1200.0, 1200.0), 1, None), True, 4200, (90.0,), True) == c.OWN_ROW
    assert c.reason(1200, None, False, 4200, (90.0,), True) == c.OTHER_DIGIT
    assert c.reason(1200, None, False, 1500, (90.0,), False) == c.TYPED
    assert c.reason(1200, None, True, 4200, (90.0,), True) == c.OPEN  # ours may be the misread one


def test_a_book_does_not_confirm_itself():
    old, new = [line(1, 100, "both.pdf")], [line(1, 120, "both.pdf")]
    assert c.pairs_of(old, new) == []
    assert c.pairs_of([line(1, 100, "old.pdf")], new) == [(0, 0)]


def test_a_school_code_on_several_lines_is_compared_as_a_whole():
    this = [{"code": "2110.130", "2024-25": "60", "2023-24": "50", "printed_change": "10", "page": "1", "function": "2110", "object": "130", "description": "x"},
            {"code": "2110.130", "2024-25": "40", "2023-24": "50", "printed_change": "", "page": "1", "function": "2110", "object": "130", "description": "y"}]
    later = [{"code": "2110.130", "2025-26": "110", "2024-25": "100"}]
    books, differ = c.check_school("s", {"2024-25": this, "2025-26": later})
    assert books[0] | {"place": ""} == {"place": "", "budget_year": "2024-25", "lines": 2, "row": 1, "next": 2, "confirmed": 2, "differs": 0} and not differ


def test_published_checks_add_up():
    with (CHECKS / "books.csv").open() as handle:
        rows = [{k: v if k in ("place", "budget_year") else int(v) for k, v in r.items()} for r in csv.DictReader(handle)]
    for r in rows:
        assert max(r["row"], r["next"]) <= r["confirmed"] <= min(r["lines"], r["row"] + r["next"]), r
        assert r["confirmed"] + r["differs"] <= r["lines"], r
    assert sum(r["confirmed"] for r in rows) > sum(r["lines"] for r in rows) / 2
