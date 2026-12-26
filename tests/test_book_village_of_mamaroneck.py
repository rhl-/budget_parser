"""The village of Mamaroneck's reader, on small made-up reports."""
from decimal import Decimal

from westchester_budgets.books import village_of_mamaroneck as mamaroneck
from westchester_budgets.municipal_pdf import Line, MunicipalBudget

COLUMNS = [270 + 63 * i for i in range(8)]  # the right edges of the report's columns


def row(label, *amounts, change="0.00%", at=60):
    """Words as (x0, x1, text): the name from the left, the amounts under their columns. None leaves a column empty."""
    words, x = [], at
    for text in label.split():
        words.append((x, x + 5 * len(text), text))
        x += 5 * len(text) + 3
    words += [(edge - 40, edge, text) for edge, text in zip(COLUMNS, amounts) if text is not None]
    return [*words, (740, 770, change)] if len(amounts) == 8 and amounts[0] is not None else words


def same(amount, before=None):
    return [before or amount] * 5 + [amount] * 3


def page(table, *rows):
    head = [row("Date Prepared: BUD4011 1.0"), row(f"Account Table: {table} Budget Preparation Report"), row("Actual REQUESTED TENTATIVE ADOPTED ADOPTED")]
    return head + list(rows)


def items(amount):
    return row("10 BOOTS", None, None, amount, None, None, amount, amount, amount)


BOOK = {
    1: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), row("Group 1 PERSONAL SERVICES"),
            row("A.1010.0120 PART-TIME", *same("1,000.00")), row("SALARIES", at=118),
            row("Total Group 1 PERSONAL", *same("1,000.00")), row("SERVICES", at=118),
            row("Group 4 CONTRACTUAL EXPENSE"), row("A.1010.0403 TRAINING&CONFE"), row("RENCE", at=118), items("150.00"),
            row("", *same("300.00"))),
    2: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), row("A.1010.0421 CONTRACT"), items("500.00")),
    3: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), items("0.00"), row("", *same("500.00")), row("", *same("800.00"))),
    4: page("AEXP", row("Total Group 4 CONTRACTUAL"), row("Total Dept 1010 BOARD OF", *same("1,800.00")),
            row("Total Fund A GENERAL FUND", *same("1,800.00"))),
}


def test_accounts_with_and_without_items():
    reading = mamaroneck.add_up(BOOK, "2025-26", scanned=False)
    assert [(x.page, x.function, x.object, x.description, x.amount) for x in reading.budget.lines] == [
        (1, "1010", "0120", "PART-TIME SALARIES", 1000), (1, "1010", "0403", "TRAINING&CONFERENCE", 300), (2, "1010", "0421", "CONTRACT", 500)]
    assert reading.budget.names == {"1010": "BOARD OF TRUSTEES"}
    assert not reading.budget.problems() and not reading.faults()
    assert len(reading.budget.totals) == 4  # one of them has its amounts on the page before its name


def test_a_missing_line_breaks_every_total_above_it():
    without = {**BOOK, 1: [r for r in BOOK[1] if "A.1010.0120" not in {w[2] for w in r}]}
    reading = mamaroneck.add_up(without, "2025-26", scanned=False)
    assert not all(t.matches for t in reading.budget.totals) and reading.budget.problems()


def test_letters_stored_backwards():
    assert "ßòïðïð".translate(mamaroneck.BACKWARDS) == "A.1010"


def test_slips_of_a_scan():
    fixed = [" ".join(w[2] for w in r) for r in mamaroneck.mend([
        row("4.1490,0220 OFFICE"), row("A.0200.200% .0185 FARMERS"), row("Total ltem 0410 SUPPLIES"), row("Tota! Group 2 EQUIPMENT"), row("A.2 of 5", "2,000,00")])]
    assert fixed == ["A.1490.0220 OFFICE", "A.0200.200?.0185 FARMERS", "Total Item 0410 SUPPLIES", "Total Group 2 EQUIPMENT", "A.2 of 5 2,000.00"]


def test_marks_and_spaces_within_the_figures_of_a_scan():
    def mended(*words):
        return [w[2] for w in mamaroneck.mend_figures(list(words))]

    assert mended((60, 80, "SUPPLIES"), (590, 596, "14"), (598, 630, "000.00"), (680, 720, "2.000.C0"), (740, 770, "C.00%")) == ["SUPPLIES", "14,000.00", "2,000.00", "0.00%"]
    assert mended((60, 80, "ITEM"), (90, 96, "14"), (598, 630, "000.00"), (680, 720, "£000.00")) == ["ITEM", "14", "*", "*"]


def test_the_change_printed_beside_an_amount_shows_a_misread_digit():
    def likely(now, before, change):
        return mamaroneck.likely(Decimal(now), Decimal(before), Decimal(change))

    assert likely("2300", "2000", "15.00") == (2, set())
    assert likely("42350", "12000", "2.92") == (0, {Decimal(12350)})  # the 1 was read as a 4
    assert likely("560", "500", "10.00") == (0, {Decimal(550), Decimal(660)})
    assert Decimal(500) in likely("560", "500", "0.00")[1]
    assert likely("41251", "1236", "1.21") == (0, {Decimal(1251)})  # the 4 was a ruled line
    assert likely("12350", "42000", "2.92")[0] == 1  # last year's budget was misread
    assert mamaroneck.likely(*map(Decimal, ("4000", "4000", "0.00", "1000"))) == (2, {Decimal(1000)})
    assert likely("-2300", "2000", "15.00") == (0, {Decimal(2300)})


def test_another_reading_is_taken_only_where_the_total_then_holds():
    wrong = {**BOOK, 1: [[(x0, x1, "7,000.00" if text == "1,000.00" and "A.1010.0120" in {w[2] for w in r} else text) for x0, x1, text in r] for r in BOOK[1]]}
    pages, given, best = mamaroneck.settle(wrong, {}, "2025-26", {})
    assert best.faults()
    pages, given, best = mamaroneck.settle(wrong, {1: [BOOK[1]]}, "2025-26", {})
    assert not best.faults() and sum(x.amount for x in best.budget.lines) == 1800


def test_a_code_out_of_order_is_put_right_where_only_one_fits():
    def codes(*objects):
        lines = [Line(1, "A", "0170", code, f"NAME {i}", Decimal(1), "", "revenue") for i, code in enumerate(objects)]
        reading = mamaroneck.Reading(MunicipalBudget("", "", lines=lines), groups=[lines])
        mamaroneck.mend_order(reading)
        return [x.object for x in lines], len(reading.budget.unread)

    assert codes("1724", "1722", "1723") == (["1721", "1722", "1723"], 0)
    assert codes("2001.0070", "2007.0075", "200?.0090", "2001.0100") == (["2001.0070", "2001.0075", "2001.0090", "2001.0100"], 0)
    assert codes("0424", "0422", "0421")[1] == 1


def test_departments_misread_once():
    pages = {n: [[(x0, x1, "A.1040.0403" if text == "A.1010.0403" else text) for x0, x1, text in r] for r in rows] for n, rows in BOOK.items()}
    assert {x.function for x in mamaroneck.add_up(pages, "2025-26", scanned=True).budget.lines} == {"1010"}
    assert mamaroneck.add_up(pages, "2025-26", scanned=False).budget.unread


SUMMARY = [row("Adopted Budget Summary By Fund"), [(250, 300, "GENERAL"), (330, 370, "WATER"), (400, 440, "SEWER"), (470, 520, "SERVICE")]] + [
    [*row(label), *((edge - 30, edge, text) for edge, text in zip((300, 370, 440, 520), amounts) if text)] for label, amounts in (
        ("APPROPRIATIONS", ("1,800", "0", "0", "0")), ("Other than Real Estate Taxes", ("500", "0", "0", "0")),
        ("Appropriated Fund Balance", ("100", "", "", "")), ("Real Estate Tax Levy", ("1,200", "-", "-", "-")))]


def test_a_tentative_table_is_amended_and_checked_against_the_adopted_summary():
    revenue = [row("Date Prepared: BUD4011 1.0"), row("Actual REQUESTED TENTATIVE TENTATIVE"), row("Rev Div 000200 CULTURE"),
               *(row(label, *[amount] * 7) + [(720, 740, "0.00%")] for label, amount in (
                   ("A.0200.2045 STORAGE", "50.00"), ("A.0200.2050 DOCKS", "500.00"), ("Total Rev Div 000200 CULTURE", "550.00"), ("Total Fund A", "550.00")))]
    changes = [row("2025-26 TENTATIVE BUDGET AMENDMENTS"), [*row("A.0200.2045 Storage Reduce"), (300, 330, "50"), (360, 390, "(50)"), (420, 430, "-")]]
    reading = mamaroneck.add_up({**BOOK, 5: revenue, 6: changes, 7: SUMMARY}, "2025-26", scanned=False)
    money_in = [(x.function, x.object, x.amount) for x in reading.budget.lines if x.side == "revenue"]
    assert money_in == [("0200", "2045", 0), ("0200", "2050", 500), ("1001", "", 1200), ("0599", "", 100)]
    assert not reading.faults() and reading.budget.remarks
    assert mamaroneck.add_up({**BOOK, 5: revenue, 7: SUMMARY}, "2025-26", scanned=False).faults()  # without the change the summary is not reached


def test_books_that_print_only_groups():
    pages = {1: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), row("Group 1 PERSONAL", *same("900.00")), row("SERVICES", at=101),
                     row("Group 4 CONTRACTUAL", *same("100.00")), row("Total Dept 1010 BOARD OF", *same("1,000.00")), row("Total Fund A", *same("1,000.00")))}
    budget = mamaroneck.add_up(pages, "2019-20", scanned=False).budget
    assert [(x.function, x.object, x.description, x.amount) for x in budget.lines] == [("1010", "1", "PERSONAL SERVICES", 900), ("1010", "4", "CONTRACTUAL", 100)]
    assert budget.detail == "department" and not budget.problems()


def test_a_group_split_between_two_pages():
    pages = {1: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), row("Group 1 PERSONAL", *same("900.00")), row("", *same("100.00"))),
             2: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), row("Group 4 CONTRACTUAL"), row("Total Dept 1010 BOARD OF", *same("1,000.00")), row("Total Fund A", *same("1,000.00")))}
    budget = mamaroneck.add_up(pages, "2020-21", scanned=False).budget
    assert [(x.page, x.object, x.amount) for x in budget.lines] == [(1, "1", 900), (1, "4", 100)] and not budget.problems()


def test_a_code_below_its_amounts_and_a_code_in_a_note():
    pages = {1: page("AEXP", row("Dept 1010 BOARD OF TRUSTEES"), row("A.1010.0120 PART-TIME", *same("50.00")),
                     row("UTILITIES", *same("900.00"), at=118), row("A.1010.0403"), row("WATER", at=118),
                     row("A.1010.0421 CONTRACT"), row("G.8120.0110)", at=85), items("50.00"), row("", *same("50.00")),
                     row("Total Dept 1010 BOARD OF", *same("1,000.00")), row("Total Fund A", *same("1,000.00")))}
    budget = mamaroneck.add_up(pages, "2022-23", scanned=False).budget
    assert [(x.object, x.description, x.amount) for x in budget.lines][1:] == [("0403", "UTILITIES WATER", 900), ("0421", "CONTRACT", 50)]
    assert not budget.problems()


def test_funds_listed_by_group_start_their_departments_over():
    def misread(*codes, by_group=True):
        lines = [Line(1, "G", code[:4], code[5:], "NAME", Decimal(1), "", "expense") for code in codes]
        return [x.function for x in mamaroneck.Report("", "", lines=lines, scanned=True, by_group={"G"} if by_group else set()).misread_codes()]

    order = "9710.0600", "9730.0600", "9710.0700", "9730.0700"
    assert misread(*order) == [] and misread(*order, by_group=False) == ["9730", "9710"]
    assert misread("8120.0410", "8720.0411", "8120.0421") == ["8720"]


def misread(text, *rows):
    """The book with the adopted amount of $1,000 read as something else, in the first page's rows with these words."""
    return {**BOOK, 1: [[*r[:-2], (*r[-2][:2], text), r[-1]] if {w[2] for w in r} & set(rows) and len(r) > 8 else r for r in BOOK[1]]}


def test_the_tentative_budget_is_a_choice_where_the_change_belongs_to_it():
    best = mamaroneck.settle(misread("7,300.00", "A.1010.0120"), {}, "2025-26", {})[2]
    assert not best.faults() and best.budget.lines[0].amount == 1000


def test_the_total_of_a_single_account_can_be_misread_like_the_account():
    best = mamaroneck.settle(misread("7,300.00", "A.1010.0120", "PERSONAL"), {}, "2025-26", {})[2]
    assert not best.faults() and best.budget.lines[0].amount == 1000
