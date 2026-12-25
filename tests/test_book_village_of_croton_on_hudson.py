from decimal import Decimal

from westchester_budgets import municipal_pdf
from westchester_budgets.books import village_of_croton_on_hudson as croton
from westchester_budgets.municipal_pdf import Line, MunicipalBudget


def words(*cells):
    return [(x1 - 4 * len(t), x1, t) for x1, t in cells]


def row(label, *amounts):
    """The label at the left, amounts at the right, in columns 60 apart; None leaves a cell out."""
    x, cells = 60, []
    for t in label.split():
        x += 4 * len(t) + 3
        cells.append((x, t))
    return words(*cells, *((x, t) for x, t in zip((400, 460, 520), amounts) if t is not None))


def letters(text):
    """Printed as the forms do: a little space after every letter, three times as much between words."""
    x, out = 60, []
    for word in text.split():
        for c in word:
            out.append((x, x + 5, c))
            x += 7.5
        x += 5
    return out


HEAD = [row("Fund A - General Fund"), row("", "2026", "2027", "2027"), row("Org Obj Description", "Original", "Proposed", "Adopted")]
SPENDING = [*HEAD, row("A1010-Board of Trustees"), row("A1010 1000 Personnel Services", "10", "11", "12"), row("A1010 2020 Computer Equipment", "3", "4", None),
            row("Total Org", "13", "15", "12"), row("A1210-Mayor"), row("A1210 4000 Contractual", "$-", "5", "100"), row("Total Org", "0", "5", "100"),
            row("Page 1 of", None, None, None) + [(590, 594, "1")]]
REVENUE = [row("Revenues"), *HEAD, row("A1000 1001 Real Property Tax", "50", "60", "-"), row("A3120 1520 Police Fees", "7", "8", "30"), row("Total Org", "57", "68", "30"),
           row("A Fund Total:", "57", "68", "30"), row("A Fund Less Taxes:", "7", "8", "31")]
SUMMARY = [row("BUDGET SUMMARY"), row("", None, "PROPOSED", "ADOPTED"), row("", "2025-2026", "2026-2027", "2026-2027"), row("TOTAL APPROPRIATIONS", "13", "20", "$112"),
           row("NON-TAX REVENUES", "7", "8", "$30"), row("APPROPRIATED FUND BALANCE", "0", "0", "$20"), row("SUPPLEMENTAL TAX BILLS", "0", "0", "$2"),
           row("SUB-TOTAL", "7", "8", "$52"), row("TOTAL TAX LEVY", "6", "12", "$60")]


def year(revenue=REVENUE, spending=SPENDING):
    """The files of one year, put together without the PDFs."""
    parts = [croton.read_pages([page], "2026-27", name) for page, name in ((spending, "spending.pdf"), (revenue, "revenue.pdf"))]
    return MunicipalBudget("fund-files", "2026-27", lines=[x for p in parts for x in p.lines], totals=[t for p in parts for t in p.totals],
                           uncovered=[x for p in parts for x in p.uncovered])


def test_a_files_adopted_column_is_read_and_its_departments_add_up():
    book = croton.read_pages([SPENDING], "2026-27", "spending.pdf")
    assert [(x.fund, x.function, x.object, x.description, x.amount, x.side) for x in book.lines] == [
        ("A", "1010", "1000", "Personnel Services", 12, "expense"), ("A", "1210", "4000", "Contractual", 100, "expense")]
    assert book.names == {"1010": "Board of Trustees", "1210": "Mayor"} and len(book.blank) == 1
    assert not book.problems() and [t.amount for t in book.totals] == [12, 100]


def test_a_total_that_its_lines_do_not_reach_is_a_problem():
    wrong = [row("Total Org", "0", "5", "90") if r == row("Total Org", "0", "5", "100") else r for r in SPENDING]
    assert croton.read_pages([wrong], "2026-27").problems()


def test_another_years_adopted_column_is_not_read():
    assert croton.adopted_from(SPENDING, "2025-26") is None
    book = croton.read_pages([SPENDING], "2025-26")
    assert not book.lines and book.skipped == [1]


def test_the_summary_adds_taxes_and_savings_and_the_fund_then_balances():
    book, summary = year(), croton.read_summary(SUMMARY, "2026-27")
    assert [(kind, amount) for kind, _, amount in summary] == [("all", 112), ("other", 30), ("savings", 20), ("late", 2), ("levy", 60)]
    croton.add_taxes(book, summary, "summary.pdf")
    croton.check_funds(book)
    croton.check_summary(book, summary)
    assert not book.problems()
    assert [(x.function, x.object, x.amount) for x in book.lines if x.file == "summary.pdf"] == [("0599", "", 20), ("1000", "1001", 2), ("1000", "1001", 60)]
    assert sum(x.object == "1001" for x in book.lines) == 2  # the revenue file's empty line for the tax gives way


def test_a_tax_that_the_revenue_file_has_is_not_added_again():
    for printed, late in (("62", 0), ("60", 1)):  # with the late bills, or without
        rows = [row("A1000 1001 Real Property Tax", "50", "60", printed) if r[0][2] == "A1000" else r for r in REVENUE]
        book, summary = year(rows), croton.read_summary(SUMMARY, "2026-27")
        croton.add_taxes(book, summary, "summary.pdf")
        assert sum(x.amount for x in book.lines if x.side == "revenue") == 112
        assert sum(x.file == "summary.pdf" and x.object == "1001" for x in book.lines) == late


def test_a_summary_that_disagrees_is_a_problem():
    book = year()
    croton.check_summary(book, [("all", "TOTAL APPROPRIATIONS", Decimal(500)), ("other", "NON-TAX REVENUES", Decimal(30))])
    assert [t.matches for t in book.totals[-2:]] == [False, True] and any("total appropriations" in p for p in book.problems())


def test_a_small_fund_that_does_not_balance_is_left_out():
    book = year()
    croton.add_taxes(book, croton.read_summary(SUMMARY, "2026-27"))
    for amount, side in ((100, "expense"), (75, "revenue")):
        book.lines.append(Line(1, "V", "9710", "6000", "", Decimal(amount), "", side))
    croton.check_funds(book)
    assert list(book.drop_broken_funds()) == ["V"] and not book.problems() and {x.fund for x in book.lines} == {"A"}


def test_rounded_lines_are_compared_through_their_printed_totals():
    lines = [Line(1, "F", "8310", str(n), "", Decimal(10), "", "expense") for n in range(3)]
    totals = [municipal_pdf.Total(1, "Total Org", Decimal(19), True, None, lines[:2], Decimal(-1))]
    assert croton.printed(lines, totals) == 29


FORM = [letters("JUNE 2014 - MAY 2015"), words((100, "ADMINISTRATIVE"), (125, "UNIT:")) + [(x0 + 100, x1 + 100, c) for x0, x1, c in letters("DEBT SERVICE CODE:V9710")],
        row("ACCOUNT", "ADOPTED", "PROPOSED", "ADOPTED"), row("NUMBER", "6/1/2014", "6/1/2015", "6/1/2015"), row("", "5/31/2015", "5/31/2016", "5/31/2016")]


def test_the_older_forms_name_the_department_above_the_table():
    rows = [*FORM, row("6000 9785 LOAN PRINCIPAL", "$4", "$5", "$6"), row("1380.4000 FISCAL AGENT", "1", "1", "1"),
            words((60, "4200")) + [(x0 + 40, x1 + 40, c) for x0, x1, c in letters("SUPPLIES")] + words((400, "2"), (460, "3"), (520, "3")), row("TOTAL", "$7", "$9", "$10")]
    book = croton.read_pages([rows], "2015-16")  # the title is left over from the year before; the column has the dates
    assert [(x.fund, x.function, x.object, x.description, x.amount) for x in book.lines] == [
        ("V", "9785", "6000", "LOAN PRINCIPAL", 6), ("V", "1380", "4000", "FISCAL AGENT", 1), ("V", "9710", "4200", "SUPPLIES", 3)]
    assert not book.problems() and book.names == {"9710": "DEBT SERVICE"}


def test_a_page_that_still_says_requested_is_read_only_in_an_adopted_file():
    rows = [*FORM, row("6000 9785 LOAN PRINCIPAL", "$4", "$5", "$6"), row("TOTAL", "$4", "$5", "$6")]
    old = [row("ACCOUNT", "ADOPTED", "PROPOSED", "REQUESTED") if r[0][2] == "ACCOUNT" else r for r in rows]
    assert len(croton.read_pages([rows, old], "2015-16").lines) == 2 and croton.read_pages([old], "2015-16").skipped == [1]


def test_a_line_keeps_the_file_it_is_from():
    assert municipal_pdf.table(year())["file"].to_list() == ["spending.pdf"] * 2 + ["revenue.pdf"] * 2
