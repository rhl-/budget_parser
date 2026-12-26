import json
from collections import Counter
from decimal import Decimal

from westchester_budgets import books, change_books, school_books
from westchester_budgets.school_pdf import Line, SchoolBudget, _mend


def words(*cells):
    return [(x1 - 5 * len(t), x1, t) for x1, t in cells]


def page(*rows):
    """Rows of (label, this budget, spent, next budget, change); None leaves a cell out."""
    return [words((60 + 5 * len(label), label), *((x, t) for x, t in zip((300, 400, 500, 600, 700), figures) if t is not None))
            for label, *figures in rows]


ROWS = [(f"A101{n}.400 SUPPLIES", "900.00", f"{n}00.00", "5.00", f"{n + 1}00.00", "100.00") for n in range(1, 7)]


def test_only_places_with_odd_books_have_a_reader():
    assert books.reader_for("lakeland-central-school-district")
    assert books.reader_for("village-of-nowhere") is None


def test_the_printed_change_settles_a_figure_the_readings_disagree_on():
    wrong = [("A1011.400 SUPPLIES", "900.00", "700.00", "5.00", "200.00", "100.00"), *ROWS[1:]]
    book = change_books.read([[page(*wrong)], [page(*wrong)], [page(*ROWS)]])
    assert (book.lines[0].before, book.lines[0].after) == (100, 200)
    assert change_books.is_change_book([page(*ROWS)] * 5)


def test_a_budget_that_cannot_be_read_follows_from_its_change():
    seen = lambda amount: Counter([Decimal(amount)])
    assert change_books._settle({0: seen(100), 2: seen(20)}, 0, 1, 2) == (100, 120, True)
    assert change_books._settle({1: seen(120), 2: seen(20)}, 0, 1, 2) == (100, 120, True)


def test_an_account_code_in_two_words_is_not_a_staff_count():
    assert [w[2] for w in _mend(words((20, "A"), (60, "1010.400"), (200, "34.514")))] == ["A", "1010.400", "*"]


def test_actual_spending_is_compared_with_the_st3_report():
    filed = school_books.st3_functions([
        {"beds_code": "660001030000", "year": "2025", "account": a, "amount": v}
        for a, v in (("A1010.0", "30"), ("A1010.16", "10"), ("A1010.4", "20"), ("A9060.0", "70"), ("AT9999.0", "100"))])
    assert filed == {"660001": {"2024-25": {"1010": 30, "9060": 70}}}
    budget = SchoolBudget("2024-25", lines=[Line(1, "1010", "400", "", "", Decimal(32)), Line(1, "9060", "800", "", "", Decimal(170))])
    result = school_books.against_st3(budget, filed["660001"]["2024-25"])
    assert result["share_matching"] == 0.3 and result["off"] == {"9060": 100}


def test_a_district_that_reports_no_budget_is_held_to_its_books_own_total():
    budget = SchoolBudget("2025-26", lines=[Line(1, "1010", "400", "", "", Decimal(100))], stated=Decimal(100))
    assert budget.problems(None) == []
    budget.stated = Decimal(150)
    assert "own total" in budget.problems(None)[0]


def test_a_scan_that_added_up_is_kept(tmp_path):
    from westchester_budgets.__main__ import SCANNED, _proven_scans

    assert _proven_scans(tmp_path) == {}
    report = [{"place": "x", "budget_year": "2020", "file": "a.pdf", "verified": True, "notes": [f"{SCANNED}; read by a program"]},
              {"place": "x", "budget_year": "2021", "file": "b.pdf", "verified": True, "notes": []}]
    (tmp_path / "report.json").write_text(json.dumps(report))
    (tmp_path / "x").mkdir()
    for name, year in (("a.pdf", 2020), ("b.pdf", 2021)):
        (tmp_path / "x" / f"{year}.csv").write_text(f"side,fund,amount,page,file\nexpense,A,5.0,1,{name}\n")
    kept = _proven_scans(tmp_path)
    assert list(kept) == ["a.pdf"] and list(kept["a.pdf"]["tables"]) == ["2020"]
    assert kept["a.pdf"]["tables"]["2020"]["amount"].to_list() == [5.0]


def test_a_scan_let_through_with_a_note_goes_when_it_is_no_longer_listed(tmp_path):
    from westchester_budgets.__main__ import SCANNED, _proven_scans

    report = [{"place": "x", "budget_year": "2020", "file": "a.pdf", "verified": True, "notes": [SCANNED], "book_errors": ["Page 1 is off."]}]
    (tmp_path / "report.json").write_text(json.dumps(report))
    (tmp_path / "x").mkdir()
    (tmp_path / "x/2020.csv").write_text("side,fund,amount,page,file\nexpense,A,5.0,1,a.pdf\n")
    assert _proven_scans(tmp_path) == {}


def test_only_a_place_that_changed_is_read_again():
    from westchester_budgets.__main__ import _reading_keys

    row = {"place": "village-of-tarrytown", "file": "a.pdf", "budget_year": "2024-25", "url": "https://example.org/a"}
    other = row | {"place": "village-of-tuckahoe"}
    keys = _reading_keys([row, other])
    assert _reading_keys([other, row]) == keys
    changed = _reading_keys([row, row | {"file": "b.pdf"}, other])
    assert changed["village-of-tarrytown"] != keys["village-of-tarrytown"] and changed["village-of-tuckahoe"] == keys["village-of-tuckahoe"]


def test_the_code_a_place_is_read_with():
    from westchester_budgets import books

    names = {p.name for p in books.code_for("village-of-tarrytown")}  # it borrows from two other places' readers
    assert {"municipal_pdf.py", "scans.py", "village_of_tarrytown.py", "village_of_pelham.py", "town_of_cortlandt.py"} <= names
    assert "village_of_pelham.py" not in {p.name for p in books.code_for("village-of-larchmont")}
    assert {p.name for p in books.code_for("county-of-westchester")} >= {"county_pdf.py", "county_budget_lines.csv"}
    assert "county_pdf.py" not in names  # a change to the county's reader leaves the other places as they are


def test_new_rochelles_older_books_list_some_accounts_by_school():
    from westchester_budgets.books import new_rochelle_city_school_district as new_rochelle

    def row(label, *figures):
        return words((60 + 5 * len(label), label), *((x, t) for x, t in zip((400, 480, 550), figures) if t is not None))

    pages = [[row("ACTUAL BUDGET BUDGET"), row("2110 - TEACHING"), row("164 AIDES SALARIES", "40,779", "42,021", "42,651"),
              row("480 TEXTBOOKS"), row("NRHS", "222,805", "200,000", "180,000"), row("PRIVATE SCHOOLS", "69,975", "892672", "89,672"),
              row("480 TOTAL", "292,780", "289,672", "269,672"), row("45E DURABLE SUPPLIES", "553", "tO,OOO", None), row("TOTAL", "293,333", "299,672", "269,672"),
              words((400, "2,724"), (480, "o"), (550, "5,000")), row("1964.400 REFUND ON PROPERTY"),
              row("Instruction, Supervision", "1,000", "1,000", "1,000")]]
    budgets = new_rochelle.read([pages], "2017-18")
    assert [(x.code, int(x.amount)) for x in budgets["2017-18"].lines] == [
        ("2110.164", 42651), ("2110.480", 180000), ("2110.480", 89672), ("1964.400", 5000)]
    assert [int(x.amount) for x in budgets["2016-17"].lines] == [42021, 200000, 89672, 10000, 0]
    assert new_rochelle.read([[[row("A1010.400 CONTRACTUAL", "1", "2", "3")]]], "2024-25") == {}
