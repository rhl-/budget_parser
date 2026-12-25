from decimal import Decimal

import pymupdf

from westchester_budgets import municipal_pdf
from westchester_budgets.books import town_of_yorktown as book
from westchester_budgets.books.town_of_yorktown import Row, add_up, dollars, fewest_changes, mend_accounts, mend_codes, misreadings, money, most_read, parse_page, settle


def line(code, amount, label="SUPPLIES", y=100.0, **more):
    return Row(1, y, y, 380, label, None if amount is None else Decimal(amount), code, **more)


def total(label, amount):
    return Row(1, 200, 200, 380, label, Decimal(amount))


def words(text, x, *amounts, y=100.0):
    """A printed row: the words from the left, and amounts that end at their column's edge."""
    row = [(x + 30 * i, x + 30 * i + 25, w, y) for i, w in enumerate(text.split())]
    return row + [(edge - 30, edge, amount, y) for edge, amount in amounts]


def kvs_page(doc, original, final):
    page = doc.new_page(width=792, height=612)
    def put(y, x, text):
        page.insert_text((x - pymupdf.get_text_length(text, fontsize=6), y), text, fontsize=6)
    page.insert_text((30, 20), "BUD4011 1.0", fontsize=6)
    page.insert_text((30, 30), "Account Table: A EXPENSE", fontsize=6)
    page.insert_text((300, 30), "Budget Preparation Report", fontsize=6)
    page.insert_text((300, 40), "Fiscal Year: 2031", fontsize=6)
    for x, *heading in ((400, "Original", "2030", "Budget"), (500, "", "2031", "PRELIMINA"), (600, "", "2031", "FINAL")):
        for y, text in zip((50, 58, 66), heading):
            put(y, x, text)
    for n, (a, b) in enumerate(zip(original, final)):
        label = f"A.1010.040{n}" if n < len(original) - 1 else "Total Dept 1010"
        page.insert_text((30, 90 + 12 * n), label, fontsize=6)
        for x, amount in ((400, a), (500, a), (600, b)):
            if amount:
                put(90 + 12 * n, x, amount)


def test_a_preliminary_book_gives_the_budget_of_the_year_before(tmp_path):
    doc = pymupdf.open()
    for _ in range(5):
        kvs_page(doc, ("100.00", "250.00", "350.00"), ("", "", ""))
    doc.save(tmp_path / "book.pdf")
    budget = book.read(tmp_path / "book.pdf", "2031", None)
    assert budget.year == "2030"
    assert [x.amount for x in budget.lines[:2]] == [100, 250]
    assert "preliminary" in budget.remarks[0]


def test_an_adopted_book_keeps_its_own_year(tmp_path):
    doc = pymupdf.open()
    for _ in range(5):
        kvs_page(doc, ("100.00", "250.00", "350.00"), ("150.00", "250.00", "400.00"))
    doc.save(tmp_path / "book.pdf")
    budget = book.read(tmp_path / "book.pdf", "2031", None)
    assert budget.year == "2031" and not budget.earlier
    assert budget.lines == municipal_pdf.read(tmp_path / "book.pdf", "2031").lines
    assert [x.amount for x in budget.lines[:2]] == [150, 250]


def test_amounts_with_dirt_around_them():
    assert money("1,234.00") == 1234
    assert money("*1.234:00°") == 1234
    assert money("(1,234.00)") == -1234
    assert money("25000") == 250  # the point is lost
    assert money("2031") is None
    assert dollars(Decimal("7000.59")) == 7000


def test_rows_of_a_scanned_page():
    page = [words("Account Table: A EXPENSE", 20), words("2028 2029 2030 2031", 180, (380, "FINAL")),
            words("Dept 1010 BOARD", 20), words("_ A:1010.0401.0001 SUPPLIES", 20, (320, "90.00"), (380, "100.00")),
            words("Total Dept 1010 BOARD", 20, (320, "90.00"), (380, "100.00"))]
    page[4][-2:] = [(290, 320, "90.00", 100.0), (350, 380, "100.00", 100.0)]
    rows = [r for r in parse_page(page, 7, 380) if r.code or r.amount]
    assert [(r.code, r.amount) for r in rows] == [(("Dept", "1010", "BOARD"), None), (("A", "1010", "0401.0001"), 100), (None, 100)]


def test_another_reading_counts_only_where_the_total_then_matches():
    rows = [line(("A", "1010", "0401"), 4500, y=100), line(("A", "1010", "0402"), 200, y=110), total("Total Dept 1010", 1700)]
    settle(rows, lambda row: [Decimal(1500)] if row.y == 100 else [Decimal(900)] if row.y == 110 else [])
    assert [r.amount for r in rows] == [1500, 200, 1700]
    rows = [line(("A", "1010", "0401"), 4600), total("Total Dept 1010", 1700)]
    settle(rows, lambda row: [Decimal(1500)] if row.code else [])
    assert [r.amount for r in rows] == [4600, 1700]


def test_an_amount_its_percentage_bears_out_is_not_changed_to_reach_a_total():
    # 9,500 is right, and the 500 below it has a speck before it that reads as a 1.
    same = {"change": Decimal("0.00")}
    rows = [line(("A", "6772", "0402"), 9500, y=100, others=[Decimal(9500)], **same), line(("A", "6772", "0406"), 1500, y=110, others=[Decimal(500)], **same), total("Total Dept 6772", 10000)]
    settle(rows, lambda row: [Decimal(8500)] if row.y == 100 else [])
    assert [r.amount for r in rows] == [9500, 500, 10000]


def test_a_total_that_two_changes_could_explain_is_left_alone():
    cells, choices = [Decimal(4000), Decimal(4000), Decimal(5000)], {0: {Decimal(1000)}, 1: {Decimal(1000)}, 2: set()}
    assert fewest_changes(cells, choices) is None
    assert fewest_changes(cells, choices, fits=lambda i, amount: i == 1) == {1: 1000}


def test_a_percentage_speaks_for_an_amount():
    row = line(("A", "1010", "0401"), 4000, others=[Decimal(1500)], change=Decimal("50.00"))
    assert row.fits(Decimal(1000)) and not row.fits(Decimal(4000))


def test_codes_are_mended_from_the_page_and_the_department():
    rows = [line(("A", "1010", "0401"), 1), line(("4", "1040", "0402"), 1), line(("A", "1010", "0403"), 1), total("Total Dept 1010 BOARD", 3)]
    mend_codes(rows)
    assert {r.code[:2] for r in rows[:3]} == {("A", "1010")}
    assert most_read(("1010", "0404"), [("1010", "0401"), ("1010", "0401")]) == ("1010", "0401")


def test_an_account_out_of_order_takes_the_number_its_name_has_elsewhere():
    rows = [line(("A", f, "0811"), 1, "DENTAL INSURANCE") for f in ("1010", "1020")]
    rows += [line(("A", "1030", "0810"), 1, "MEDICAL"), line(("A", "1030", "08114"), 1, "DENTAL INSURANCE"), line(("A", "1030", "0812"), 1, "VISION")]
    mend_accounts(rows)
    assert rows[3].code == ("A", "1030", "0811")


def test_specks_before_an_amount_are_no_digit():
    assert Decimal("1750") in misreadings(Decimal("24750"), 2)
    assert misreadings(Decimal("250"), 1) == {Decimal("250")}
    rows = [line(("A", "1010", "0401"), 24750, others=[Decimal(1750)] * 3, change=Decimal(0)), total("Total Dept 1010", 1750)]
    settle(rows, lambda row: [])
    assert rows[0].amount == 1750


def test_a_department_that_does_not_add_up_is_not_hidden_by_the_grand_total():
    rows = [line(("A", "1010", "0401"), 300), total("Total Dept 1010", 200), total("Grand Total", 200),
            line(("A", "0000", "1001"), 200), total("Total Dept 0000", -200), total("Grand Total", -200)]
    budget = municipal_pdf.MunicipalBudget("kvs-scan", "2031", scanned=True)
    add_up(budget, rows)
    assert [t.matches for t in budget.totals] == [False, False, True, True, False]
    assert budget.problems()


def test_a_department_whose_total_was_not_read_waits_for_the_grand_total():
    rows = [line(("A", "1010", "0401"), 300), line(("A", "1020", "0401"), 200), total("Total Dept 1020", 200), total("Grand Total", 500)]
    budget = municipal_pdf.MunicipalBudget("kvs-scan", "2031", scanned=True)
    add_up(budget, rows)
    assert [(len(t.lines), t.matches) for t in budget.totals[:2]] == [(1, True), (2, True)]
