from decimal import Decimal

from westchester_budgets.books import village_of_bronxville as bronxville

EDGES = (128, 191, 258, 321, 388, 451, 518, 582, 651)
ADOPTED, BEFORE = ("2027", "ADOPTED", "Stage"), ("Original", "2026", "Budget")


def words(label, amounts=(), edges=EDGES):
    x, out = 20, []
    for t in label.split():
        out.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 3
    return out + [(e - 4 * len(t), e, t) for e, t in zip(edges, amounts) if t]


def amounts(before, now, share="5.00%"):
    return [*words("", ("1.00", "2.00", before, "77.00", "0.00", "3.00", now, now, now)), (740, 762, share)]


def heading(table):
    return [words(f"Account Table: {table} Budget Preparation Report"), words("Account Description", ("", "", "Original", "Adjusted", "Final", "2026", "2027", "2027", "2027")),
            words("", ("2024", "2025", "2026", "2026", "Current", "Actual", "REQUESTED", "TENTATIVE", "ADOPTED")),
            words("", ("Actual", "Actual", "Budget", "Budget", "Projection", "1-12", "Stage", "Stage", "Stage"))]


SPENDING = [[*heading("A EXP"), words("Dept 1110 COURT"), words("A.1110.0100 JUSTICE - PART TI.."), words("Rank Item Type Sub"),
             words("1 CLERK", ("", "", "", "", "", "", "30.00", "30.00", "30.00")), amounts("40.00", "60.00")],
            [*heading("A EXP"), words("A.1110.0403.0001 SUPPLIES"), amounts("5.00", "10.00"), words("Total Dept 1110"), words("COURT"), amounts("45.00", "70.00", "*****"),
             words("Grand") + amounts("45.00", "70.00")]]
REVENUE = [[*heading("A REV"), words("Dept 0100 TAXES"), words("A.0100.1001 REAL ESTATE TAXES"), amounts("30.00", "40.00"), words("A.0100.1090 PENALTIES"), amounts("8.00", "9.00"),
            words("Total Dept 0100"), words("TAXES"), amounts("(38.00)", "(49.00)"), words("Grand") + amounts("(38.00)", "(49.00)")]]
YEARS = (400, 460)
SUMMARY = [words("General Fund Summary"), words("Fiscal Year Ended May 31, 2027"), words("Description", ("2026", "2027"), YEARS), words("Appropriations", ("45", "70"), YEARS), words("Less:"),
           words("Estimated Revenues Other"), words("Than Real Property Taxes", ("8", "9"), YEARS), words("Debt Service Reserve", ("-", "11"), YEARS), words("Assigned Fund Balance for"),
           words("Capital Improvements", ("7", ""), YEARS), words("Appropriated Fund Balance", ("", "10"), YEARS), words("Subtotal", ("15", "30"), YEARS), words("Balance of Appropriation"),
           words("to be Raised by Real Property Taxes", ("30", "40"), YEARS), words("Revenue Grand Total", ("45", "70"), YEARS)]


def year(column, named, summary=SUMMARY):
    book = bronxville.put_together([bronxville.read_report(p, "2026-27", column, f) for p, f in ((SPENDING, "spending.pdf"), (REVENUE, "revenue.pdf"))], "2026-27")
    bronxville.add_summary(book, bronxville.summarized(bronxville.read_summary(summary, named)), file="summary.pdf")
    bronxville.check_funds(book)
    return book


def test_an_accounts_amounts_are_below_its_items_and_a_page_break():
    book = bronxville.read_report(SPENDING, "2026-27", ADOPTED, "spending.pdf")
    assert [(x.page, x.fund, x.function, x.object, x.description, x.amount, x.side, x.file) for x in book.lines] == [
        (1, "A", "1110", "0100", "JUSTICE - PART TI", 60, "expense", "spending.pdf"), (2, "A", "1110", "0403.0001", "SUPPLIES", 10, "expense", "spending.pdf")]
    assert not book.problems() and [(t.label, t.amount) for t in book.totals] == [("Total Dept 1110 COURT", 70), ("Grand Total", 70)]


def test_the_general_fund_balances_with_the_savings_of_the_summary():
    book = year(ADOPTED, "2027")
    assert not book.problems()
    assert [(x.description, x.amount) for x in book.lines if x.file == "summary.pdf"] == [("Debt Service Reserve", 11), ("Appropriated Fund Balance", 10)]


def test_the_year_before_is_read_from_its_own_column():
    book = year(BEFORE, "2026")
    assert not book.problems() and [x.amount for x in book.lines] == [40, 5, 30, 8, 7]
    assert book.lines[-1].description == "Assigned Fund Balance for Capital Improvements"


def test_a_department_total_that_is_wrong_is_noticed_though_the_grand_total_is_right():
    wrong = [SPENDING[0], [amounts("45.00", "69.00") if r == amounts("45.00", "70.00", "*****") else r for r in SPENDING[1]]]
    book = bronxville.read_report(wrong, "2026-27", ADOPTED)
    assert [t.matches for t in book.totals] == [False, True] and book.misprints() == book.totals[:1]


def test_a_department_without_a_total_is_a_problem():
    without = [SPENDING[0], [r for r in SPENDING[1] if r != words("Total Dept 1110") and r != amounts("45.00", "70.00", "*****")]]
    assert len(bronxville.read_report(without, "2026-27", ADOPTED).uncovered) == 2


def test_another_years_column_is_not_read():
    book = bronxville.read_report(SPENDING, "2027-28", ("2028", "ADOPTED", "Stage"))
    assert not book.lines and book.skipped == [1, 2]


def test_a_summary_that_disagrees_is_a_problem():
    other = [words("Appropriations", ("45", "79"), YEARS) if r[0][2] == "Appropriations" else r for r in SUMMARY]
    assert any("total appropriations" in p for p in year(ADOPTED, "2027", other).problems())


def test_a_fund_with_one_side_only_is_a_problem():
    book = bronxville.read_report(SPENDING, "2026-27", ADOPTED)
    bronxville.check_funds(book)
    assert book.unread == [(1, "fund A: only its spending was found")] and sum(x.amount for x in book.lines) == Decimal(70)
