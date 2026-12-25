from decimal import Decimal

from westchester_budgets.books import village_of_scarsdale as scarsdale

ENDS = (300, 360, 420, 480, 540)


def row(label, *amounts):
    """The label at the left, amounts in columns 60 apart, the last of them adopted; None leaves a cell out."""
    x, out = 60, []
    for t in label.split():
        out.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 2
    return out + [(end - 5 * len(t), end, t) for end, t in zip(ENDS, amounts) if t is not None]


def head(first="2025-26", last="2026-27"):
    """Two columns say adopted: the budget of the year before, and at the right this one."""
    return [row("", "Actual", "Adopted", "Amended", "Projected", "Adopted"), row("Account Description", None, first, None, None, last)]


def fund(name="General Fund", department="Village Clerk", code="A-1410", spent="100", listed=True, clerk="60", heads=head()):
    """The pages of a small fund. Without `listed`, an account of 5 is missing from the list, but not from the totals."""
    return [
        [row(f"{name} - Expenses by Function"), *heads, row("Village Clerk", "5", "6", "7", "8", "60"), row(f"Total {name} Expenses", "10", "20", "30", "40", spent)],
        [row(f"{name} - Account Detail"), *heads, row("Revenue"), row("1001-0 Real Property Taxes", "9", "18", "27", "36", "90"),
         row("9999 Surplus Used", "1", "2", "3", "4", "10"), row("Total Revenue", "10", "20", "30", "40", "100")],
        [row(f"{department} - Detail by Line Item {code}"), *heads, row("Personnel"),
         row("ADMIN-ADMIN-100 1 Personal Services", "2", "4", "5", "6", "20"), row("ADMIN-ADMIN-100 12 Personal Services O/T", "2", "3", "4", "5", "10"),
         row("Personnel", "4", "7", "9", "11", "30"),
         *([row("ADMIN-ADMIN-400 411 Fuel", "1", "2", "3", "4", "5")] if listed else []),
         row("ADMIN-ADMIN-400 499 Contractual Expense", "1", "2", "4", "5", "25"),
         row("Contractual Expense", "2", "4", "7", "9", "30"), row("Total Administration", "6", "11", "16", "20", "60"),
         row("Total Village Clerk", "6", "11", "16", "20", clerk)],
        [row("Police - Detail by Line Item A-3120"), *heads, row("PTRL-ADMIN-100 1 Personal Services", "4", "9", "14", "20", "40"),
         row("Total Patrol", "4", "9", "14", "20", "40"), row("Total Police", "4", "9", "14", "20", "40"), row("Page 21 of 124")],
    ]


def test_the_adopted_accounts_are_read_and_every_total_agrees():
    book = scarsdale.read_accounts(fund(), "2026-27")
    assert not book.problems() and not book.remarks and not book.misprints()
    assert [(x.function, x.object, x.description, x.amount, x.side) for x in book.lines] == [
        ("1001", "0", "Real Property Taxes", 90, "revenue"), ("9999", "", "Surplus Used", 10, "revenue"),
        ("1410", "ADMIN-ADMIN-100 1", "Administration: Personal Services", 20, "expense"),
        ("1410", "ADMIN-ADMIN-100 12", "Administration: Personal Services O/T", 10, "expense"),
        ("1410", "ADMIN-ADMIN-400 411", "Administration: Fuel", 5, "expense"),
        ("1410", "ADMIN-ADMIN-400 499", "Administration: Contractual Expense", 25, "expense"),
        ("3120", "PTRL-ADMIN-100 1", "Patrol: Personal Services", 40, "expense")]


def test_the_budget_of_the_year_before_is_read_from_its_own_column():
    book = scarsdale.read_accounts(fund(), "2025-26")
    assert sum(x.amount for x in book.lines if x.side == "expense") == 20 and not book.problems()
    assert not scarsdale.read_accounts(fund(), "2024-25").lines


def test_an_account_left_out_of_the_list_is_shown_with_a_remark():
    book = scarsdale.read_accounts(fund(listed=False), "2026-27")
    assert not book.problems()
    assert [(x.description, x.amount) for x in book.lines if x.description.endswith(scarsdale.UNLISTED)] == [(f"Administration: {scarsdale.UNLISTED}", 5)]
    assert "page 3, Contractual Expense, $5" in book.remarks[0]


def test_a_misprinted_total_makes_no_line_when_the_fund_total_is_right():
    book = scarsdale.read_accounts(fund(clerk="65"), "2026-27")
    assert not book.problems() and not any(scarsdale.UNLISTED in x.description for x in book.lines)
    assert [t.amount for t in book.misprints()] == [65]


def test_a_fund_total_that_its_accounts_do_not_reach_is_a_problem():
    assert "all spending of the general fund: printed 103" in scarsdale.read_accounts(fund(spent="103"), "2026-27").problems()[0]


def test_two_adopted_columns_with_the_same_year_are_that_year_and_the_next():
    same = head("2025-202", "2025-2026")
    assert scarsdale.adopted_column(same, "2026-27")[1] == float("inf")
    assert scarsdale.adopted_column(same, "2025-26")[1] < float("inf")


def test_an_account_missing_from_every_column_is_found_since_the_last_total():
    amounts = [[Decimal(a) for a in r] for r in ((100, 200, 300), (110, 210, 310), (120, 220, 320))]
    stack = [scarsdale.Item(a, [scarsdale.Line(1, "Pool fund", "", "", "", a[0], "", "expense")]) for a in amounts]
    assert scarsdale.left_out(stack, [Decimal(a) for a in (332, 633, 934)])[2:] == (0, 330)
    assert scarsdale.left_out(stack, [Decimal(a) for a in (332, 620, 934)]) is None  # one column has more than the total
    assert scarsdale.left_out(stack, [Decimal(a) for a in (432, 733, 1034)]) is None  # far too much to be one small account


def test_a_code_too_long_for_its_column_is_put_together():
    rows = [("1490-ADMIN-ADMIN-200", []), ("DPW Equipment", [Decimal(5)]), ("20", [])]
    assert scarsdale.whole_label(rows, 1) == "1490-ADMIN-ADMIN-200 20 DPW Equipment"


# ---- the books up to 2020-21 ----

YEARS = ("2017-18", "2018-19", "2019-20", "2019-20", "2020-21")
KINDS = ("ACTUAL", "ACTUAL", "ADOPTED", "EST/MOD", "ADOPTED")


def page(what, first, second, *body):
    return [row(f"{what} Summary"), row(first, *YEARS), row(second, *KINDS), *body]


def old(other="30", revenue="80", plan=()):
    same = lambda label, amount: row(label, "1", "1", "1", "1", amount)
    return [
        page("Department", "General Fund", "Village Clerk", same("Department Total", "80")),
        page("Division", "Village Clerk", "Administration", row("Cost Center Summary"), same("Office", "80"), same("Division Total", "80"), row("Expenditure Categories"),
             same(".100 Personal Services", "50"), same(".400 Other", other), same("Division Total", "80"), row(".400 A/C Breakdown"),
             same(".412 Office Supplies", "10"), same(".499 Contractual Expense", "20"), same("Division Total", "30")),
        page("Fund", "", "General Fund", same("Village Clerk", "80"), same("Fund Total", "80")),
        page("Revenue", "", "General Fund", same("1001.0 Real Property Taxes", revenue), same("General Fund", revenue), *plan),
    ]


def test_an_old_division_page_gives_pay_as_one_amount_and_the_accounts_of_the_rest():
    book = scarsdale.read_divisions(old(), "2020-21")
    assert not book.problems()
    assert [(x.function, x.object, x.amount, x.side) for x in book.lines] == [
        ("1001", "0", 80, "revenue"), ("1410", "Administration 100", 50, "expense"), ("1410", "Administration 412", 10, "expense"), ("1410", "Administration 499", 20, "expense")]


def test_an_old_book_that_does_not_add_up_says_so():
    assert any(".400 Other: printed 25" in p for p in scarsdale.read_divisions(old(other="25"), "2020-21").problems())
    assert any("revenue less its spending" in p for p in scarsdale.read_divisions(old(revenue="70"), "2020-21").problems())


def test_a_plan_for_building_projects_below_the_revenue_is_not_read():
    plan = [row("Preliminary Capital Financing Plan"), row("Bonds", None, None, None, "-", "1,500"), row("Total Funding", None, None, None, "-", "1,500")]
    assert not scarsdale.read_divisions(old(plan=plan), "2020-21").problems()
