"""Readers of single districts' tables, on small made-up pages in the layouts that their books print."""
from westchester_budgets import change_books, school_pdf
from westchester_budgets.books import (chappaqua_central_school_district as chappaqua, mount_vernon_school_district as mount_vernon,
                                       pelham_union_free_school_district as pelham, somers_central_school_district as somers)


def row(label, *cells, edges=(300, 360, 420, 480, 540, 600, 660)):
    """A row of the page: the words of its label, and its amounts by the column they end in. None is an empty cell."""
    words, x = [], 10
    for word in label.split():
        words.append((x, x + 5 * len(word), word))
        x += 5 * len(word) + 3
    return words + [(edge - 5 * len(text), edge, text) for edge, text in zip(edges, cells) if text is not None]


def lines(budget):
    return [(x.function, x.object, x.description, int(x.amount)) for x in budget.lines]


def test_chappaqua_keeps_empty_cells_and_second_codes_apart_from_the_amounts():
    page = [row("Budget Actual Budget Projection Budget Variance"),
            row("Auto Allowance 1430-150-31 A", "4,800", None, "4,900", "4,800", "5,000"),
            row("Textbooks 2110-480-26 225", "11,500", "14,492", "10,925", "9,000", "12,000"),
            row("TOTAL 2110", "16,300", "14,492", "15,825", "13,800", "17,000", "1,175")]
    read = chappaqua.read([[page]], "2025-26")
    assert lines(read["2025-26"]) == [("1430", "150", "Auto Allowance", 5_000), ("2110", "480", "Textbooks", 12_000)]
    assert int(read["2024-25"].total) == 15_825


def test_somers_reads_amounts_beside_descriptions():
    page = [row("GENERAL FUND APPROPRIATIONS ACTUAL ACTUAL BUDGET PROPOSED"),
            row("BUSINESS ADMINISTRATION (1310)"),
            row("100 The Assistant Superintendent for Business -", "1", "2", "3", "4"),
            row("of the District reports to the Superintendent."),
            row("", "5", "6", "7", "8"),
            row("450 Supplies."),
            row("BUSINESS ADMINISTRATION", "6", "8", "10", "12"),
            row("AUDITING (1320)", "20", "21", "22", "23"),
            row("400 The annual audit ($37,500)."),
            row("UNEMPLOYMENT INSURANCE (9050)"),
            row("This account covers unemployment", "0", "0", "30", "40"),
            row("LIFE, DENTAL, WELFARE,", "50", "51", "52", "53"),
            row("INCENTIVE (9070, 9089)"),
            row("TRANSFER TO SCHOOL LUNCH FUND (9901)", "0", "0", "60", "61"),
            row("TRANSFER TO SPECIAL AID FUND (9901)", "0", "0", "70", "71"),
            row("TOTAL GENERAL FUND APPROPRIATIONS", "0", "0", "247", "260")]
    read = somers.read([[page]], "2025-26")
    assert [x[:2] + x[3:] for x in lines(read["2025-26"])] == [
        ("1310", "100", 4), ("1310", "450", 8), ("1320", "", 23), ("9050", "", 40), ("9070", "", 53), ("9901", "", 61), ("9901", "", 71)]
    assert (int(read["2025-26"].total), int(read["2024-25"].total)) == (260, 244)


def test_mount_vernon_sees_through_the_brackets_around_every_amount():
    def bracketed(label, *cells):
        return row(label, *(None if c is None else f"{c})" for c in cells))

    page = [row("SPENDING BUDGET ACTUAL BUDGET"),
            bracketed("A91310 -1500-0 ASSOCIATE SUPERINTENDENT", "10", "20", "30", "40", "(20"),
            bracketed("DIRECTOR OF ARTS", None, None, None, "150"),  # no code: it goes on with the account above
            bracketed("A91310 -1900-0 OVERTIME", "5", "6", None, "-", "(6"),
            row("TOTAL TOTALS"),
            bracketed("BUSINESS ADMINISTRATION", "15", "26", "30", "190", "164"),
            bracketed("TOTAL GENERAL FUND BUDGET", "15", "26", "30", "190", "164")]
    read = mount_vernon.read([[page]], "2023-24")
    assert [x[:2] + x[3:] for x in lines(read["2023-24"])] == [("1310", "150", 40), ("1310", "150", 150), ("1310", "190", 0)]
    assert int(read["2022-23"].total) == 26


def test_pelham_skips_staff_counts_and_shares():
    page = [row("3 Component Category"),
            row("2110.160. Clerical Assistants", "147,929", "151,118", "2.50", "151,066", "153,426", "2.50", "153,426"),
            row("9901.960. Transfer to Debt Service Fund"),
            row("Principal", "4,500,000", "4,700,000", None, "4,700,000", "4,900,000", None, "4,900,000"),
            row("GRAND TOTAL", "4,647,929", "4,851,118", "2.50", "4,851,066", "5,053,426", "2.50", "5,053,426", edges=(300, 360, 420, 480, 540, 600, 660))]
    read = pelham.read([[page]], "2025-26")
    assert lines(read["2025-26"]) == [("2110", "160", "Clerical Assistants", 153_426), ("9901", "960", "Transfer to Debt Service Fund: Principal", 4_900_000)]
    assert int(read["2024-25"].total) == 4_851_118


def test_another_layout_is_left_to_the_shared_reader():
    page = [row("2110.120 Teachers", "10", "20")]
    assert not any(r.read([[page]], "2025-26") for r in (chappaqua, somers, mount_vernon, pelham))


def test_a_change_book_can_print_two_budgets_only():
    page = [row(f"A 1010.4{i}0 SUPPLIES", f"{i},000", f"{i},500", "500", "5.00%") for i in range(1, 4)]
    assert not change_books.read([[page]]).lines
    book = change_books.read([[page]], fewest=3)
    assert int(book.budget("2017-18", after=True).total) == 7_500 and int(book.budget("2016-17", after=False).total) == 6_000


def test_the_dash_of_an_empty_cell_is_no_column_of_its_own():
    rows = [row("2025-2026 2024-2025"), [(250, 300, "2025-2026"), (400, 450, "2024-2025")], [(270, 300, "Budget"), (420, 450, "Budget")],
            row("9010-810 Retirement", "203,784", "192,495", edges=(300, 450)), row("9020-820 Teachers", "175,032", "-", edges=(300, 437)),
            row("9030-830 Social Security", "241,137", "234,101", edges=(300, 450))]
    left, right, _ = school_pdf.budget_column(rows, 3, school_pdf.year_pattern("2024-25"))
    assert left < 437 < 450 <= right
