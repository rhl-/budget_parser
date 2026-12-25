from decimal import Decimal

from westchester_budgets.books import village_of_rye_brook as rye_brook


def words(top, *cells):
    """Words as the online books' pages give them: (middle, left, right, text), each cell ending at its right edge."""
    return [(top, x1 - 4 * len(t), x1, t) for x1, t in cells]


def name(top, text, left=80):
    out = []
    for word in text.split():
        out.append((top, left, left + 4 * len(word), word))
        left += 4 * len(word) + 3
    return out


ACCOUNT = 200  # where the account numbers start


def code(top, text):
    return [(top, ACCOUNT, ACCOUNT + 4 * len(text), text)]


def head(top=50, year="2026"):
    return [(top, 59, 76, "Name"), (top, ACCOUNT, 224, "Account"), (top, 226, 233, "ID"), *words(top, (300, "FY2025")),
            (top, 368, 376, "FY"), (top, 378, 394, year), (top, 396, 420, "Adopted"), *words(top, (500, "FY2025"))]


def line(top, label, number, *amounts):
    return [*name(top, label), *code(top, number), *(w for x, a in zip((300, 420, 500), amounts) if a for w in words(top, (x, a)))]


REVENUE = [*name(20, "Revenue by Fund", 200), *head(), *name(70, "Real Property Taxes", 60), *line(85, "Real Property Taxes - Current", "101-1120-101", "$70", "$90"),
           *name(100, "Total Real Property Taxes:", 60), *words(100, (300, "$70"), (420, "$90")),
           *name(115, "Other Financing Sources", 60), *name(125, "Debt Service"), *code(125, "approp-reserve-"), *words(130, (420, "$10")), *name(135, "Reserve"), *code(135, "debt"),
           *name(150, "Total General Fund:", 60), *words(150, (300, "$70"), (420, "$100"))]
# The first account is wrapped over three lines, ten points apart; the second has nothing in the year before.
SPENDING = [*name(20, "Expenditures by Function", 200), *head(), *code(70, "101-"), *name(80, "Village Clerk"), *code(80, "1410-"), *words(80, (300, "$5"), (420, "$60"), (500, "3%")), *code(90, "110"),
            *line(105, "Training", "101-1410-454", None, "$40"), *name(120, "Total Expenditures:", 60), *words(120, (300, "$5"), (420, "$100"))]


def test_an_online_book_is_read_by_the_edge_of_its_adopted_column():
    book = rye_brook.read_tables([REVENUE, SPENDING, SPENDING], "2025-26")
    assert [(x.side, x.function, x.object, x.description, x.amount, x.group) for x in book.lines] == [
        ("revenue", "1120", "101", "Real Property Taxes - Current", 90, "Property tax"), ("revenue", "0599", "", "Debt Service Reserve", 10, "Savings from earlier years"),
        ("expense", "1410", "110", "Village Clerk", 60, ""), ("expense", "1410", "454", "Training", 40, "")]
    assert not book.problems() and all(t.matches for t in book.totals)


def test_an_account_printed_with_two_amounts_is_a_problem():
    other = [(*w[:3], "$61") if w[3] == "$60" else w for w in SPENDING]
    assert any("also printed as 60" in p for p in rye_brook.read_tables([REVENUE, SPENDING, other], "2025-26").problems())


def test_a_table_of_another_year_is_not_read():
    assert rye_brook.adopted_edge(rye_brook.table_head(head(year="2025")), "2025-26") is None
    assert rye_brook.adopted_edge(rye_brook.table_head(head()), "2025-26") == 420


def row(label, *amounts):
    """A row of the older books: the label at the left, amounts in columns 60 apart; None leaves a cell out."""
    return [(x0, x1, t) for _, x0, x1, t in name(0, label, 40)] + [(x - 4 * len(t), x, t) for x, t in zip(range(300, 720, 60), amounts) if t is not None]


def table(year="2014-2015", called="ADOPTED"):
    return [row("", *["2010-2011"] * 6, year), row("", *["ACTUAL"] * 6, called)]


def same(label, amount):
    return row(label, *["1"] * 6, amount)


CLERK = [*table(), row("VILLAGE CLERK (1410.0)"), same(".1 PERSONAL SERVICES", "70"), same(".4 OTHER", "25"), same("TOTAL", "95"),
         same(".454 GASB 45 TRAINING", "5"), same("499 CONTRACTUAL", "20"), same("", "25"), row("SALARY AND WAGE SCHEDULE"),
         row(".110 Clerk", "1", "30", "30", "1", "30", "30", "30"), row(".160 Laborers", "4", "17", None, "4", "17", "18", None), same("", "40"),
         same("TOTAL PERSONAL SERVICES:", "70")]
LAST = [*table(), row("INTERFUND TRANSFER (9950.9)"), same("CAPITAL", "5"), same("TOTAL", "5"), same("TOTAL APPROPRIATIONS", "100")]
INCOME = [row("SCHEDULE 2 - REVENUES"), *table(), same("REVENUE CATEGORY", "ADOPTED"), same("Real Property Taxes - Current", "80"), same("Sales Tax", "16"), same("Total Revenue", "96"),
          same("Transfer of Fund Balance", "4"), same("", "100")]
SUMMARY = [row("GENERAL FUND SUMMARY"), row("Clerk's Office (1410.0)", "1", "95"), row("Capital (901)", "1", "5"), row("TOTAL APPROPRIATIONS", "1", "100")]
COVER = [row("ADOPTED BUDGET")]


def test_a_department_page_gives_its_accounts_and_its_salary_schedule():
    book = rye_brook.read_department_book([COVER, SUMMARY, CLERK, LAST, INCOME], "2014-15")
    assert [(x.function, x.object, x.description, x.amount) for x in book.lines if x.side == "expense"] == [
        ("1410", "110", "Clerk", 30), ("1410", "160", "Laborers", 40), ("1410", "454", "GASB 45 TRAINING", 5), ("1410", "499", "CONTRACTUAL", 20), ("9950", "900", "CAPITAL", 5)]
    assert not book.problems() and not book.remarks and book.names["1410"] == "VILLAGE CLERK"


def test_pay_is_one_line_when_the_salary_schedule_does_not_reach_it():
    short = [same("", "39") if r == same("", "40") else r for r in CLERK]
    book = rye_brook.read_department_book([COVER, SUMMARY, short, LAST, INCOME], "2014-15")
    assert [(x.object, x.amount) for x in book.lines if x.function == "1410"][0] == ("100", 70)
    assert not book.problems() and "adds up to 69" in book.remarks[0]


def test_accounts_that_do_not_reach_their_total_are_a_problem():
    wrong = [same(".454 GASB 45 TRAINING", "6") if r == CLERK[6] else r for r in CLERK]
    assert rye_brook.read_department_book([COVER, SUMMARY, wrong, LAST, INCOME], "2014-15").problems()


def test_a_page_with_the_headings_of_the_book_before_is_read_and_said():
    old = [*table("2013-2014"), *LAST[2:]]
    book = rye_brook.read_department_book([COVER, SUMMARY, CLERK, old, INCOME], "2014-15")
    assert not book.problems() and "headings of the book before" in book.remarks[0]


def test_savings_come_from_the_page_that_balances_the_budget():
    income = [*INCOME[:-2], same("Transfer of Fund Balance", "3"), same("", "99")]
    balance = [row("BUDGET SUMMARY AND FUND BALANCE ANALYSIS"), row("Revenues", "96"), row("Less Expenditures", "100"), row("Excess (Deficiency) of Revenues Over Expenditures", "-4")]
    assert rye_brook.read_department_book([COVER, SUMMARY, CLERK, LAST, income], "2014-15").problems()
    book = rye_brook.read_department_book([COVER, balance, SUMMARY, CLERK, LAST, income], "2014-15")
    assert not book.problems() and book.lines[-1].amount == 4 and "page 6 lists 3" in book.remarks[0]


def test_special_accounts_come_from_the_page_that_goes_with_the_total():
    special = [*table(), row("SPECIAL ACCOUNTS"), same("5182.402 STREET LIGHTING", "9"), same("", "9")]
    about = [row("SPECIAL MAINTENANCE"), row("Lighting Account Account #5182.402"), row("Total Levy: $10")]
    summary = [*SUMMARY[:-1], row("Lighting Account (5182.402)", "1", "10"), row("TOTAL APPROPRIATIONS", "1", "110")]
    income = [*INCOME[:4], same("Real Property Taxes - Current", "90"), INCOME[5], same("Total Revenue", "106"), INCOME[7], same("", "110")]
    book = rye_brook.read_department_book([COVER, summary, CLERK, LAST, about, special, income], "2014-15")
    assert not book.problems() and [x.amount for x in book.lines if x.function == "5182"] == [Decimal(10)] and "page 6 gives 9" in book.remarks[0]
