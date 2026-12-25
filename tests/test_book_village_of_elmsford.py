from collections import Counter
from decimal import Decimal

from westchester_budgets.books import village_of_elmsford as elmsford


def cells(label, *amounts, ends=(330, 430, 530)):
    """The label at the left, each amount with its right side at its column's edge; None leaves a cell out."""
    x, out = 40, []
    for t in label.split():
        out.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 3
    return out + [(end - 5 * len(t), end, t) for end, t in zip(ends, amounts) if t]


def page(*rows):
    """A reading of a scanned page: one row every 11 points."""
    return [(40 + 11 * i, r) for i, r in enumerate(rows)]


TITLE = (cells("Village of Elmsford 25/26"), cells("GENERAL APPROPRIATIONS:"))
COURT = (cells("MUNICIPAL COURT:"), cells("PERSONNEL - CLERK Ai110-01", "9", "8,000", "9,000"), cells("PRINTING & SUPPLIES A11104", "5", "7", "4,500"),
         cells("AUTOS LEASE", "0", "0", "300"), cells("SHARED SERV. A1110-07", "-50", "-50", "~100"), cells("BODY CAMS A1110- 20", "0", "0", ")"))


def fund(*readings):
    return elmsford.add_up(elmsford.merge(6, list(readings)), "2025-26")


def test_the_adopted_column_of_a_worksheet_is_read_and_adds_up():
    budget = fund(page(*TITLE, *COURT, cells("TOTALS:", "1", "2", "__13,700")))
    assert [(x.fund, x.function, x.object, x.description, x.amount) for x in budget.lines] == [
        ("A", "1110", "01", "PERSONNEL - CLERK", 9000), ("A", "1110", "04", "PRINTING & SUPPLIES", 4500), ("A", "1110", "", "AUTOS LEASE", 300),
        ("A", "1110", "07", "SHARED SERV.", -100), ("A", "1110", "20", "BODY CAMS", 0)]
    assert budget.names == {"1110": "MUNICIPAL COURT"}
    assert [t.matches for t in budget.totals] == [True] and not budget.problems()


def test_a_less_usual_reading_is_taken_only_where_it_reaches_the_printed_total():
    first = page(*TITLE, *COURT, cells("TOTALS:", "1", "2", "10,700"))
    other = page(*TITLE, COURT[0], COURT[1], cells("PRINTING & SUPPLIES A11104", "5", "7", "1,500"), *COURT[3:], cells("TOTALS:", "1", "2", "10,700"))
    assert "does not match" in fund(first).problems()[0]  # no reading of the page has the missing amount
    budget = fund(first, first, other)
    assert [x.amount for x in budget.lines] == [9000, 1500, 300, -100, 0]
    assert not budget.problems()


def test_an_empty_cell_is_blank_and_one_that_no_reading_makes_out_is_a_problem():
    empty = page(*TITLE, *COURT, cells("PEST CONTROL A1110-10", "2,775"), cells("TOTALS:", "1", "2", "13,700"))
    unclear = page(*TITLE, *COURT, cells("PEST CONTROL A1110-10", "2,775", "0", "a©b"), cells("TOTALS:", "1", "2", "13,700"))
    assert fund(empty).blank and not fund(empty).problems()
    assert "PEST CONTROL" in fund(unclear).problems()[0]


def test_revenue_codes_are_not_taken_for_departments():
    rows = [cells("Estimated Revenues General Fund"), cells("GROSS UTILITY TAXES A1130", "1", "2", "3"), *(cells(f"FEES A25{n}1", "1", "2", "3") for n in range(10, 14)),
            cells("TRANSFER (Water Surplus) A3700", "0", "0", "100"), cells("Appropriation Of Surplus", "0", "0", "5"), cells("Total:", "1", "2", "120")]
    budget = fund(page(*rows))
    assert [(x.function, x.object) for x in budget.lines][:2] == [("1000", "1130"), ("1000", "2510-1")]
    assert [(x.function, x.object) for x in budget.lines][-2:] == [("1000", "3700"), ("0599", "")]
    assert {x.side for x in budget.lines} == {"revenue"} and not budget.names and not budget.problems()


def test_a_number_beside_a_rule_can_come_apart():
    assert elmsford.figures(["1", "60,000"], total=True)[0] == 160000
    assert elmsford.figures(["_—", "130,000,"], total=True) == [130000]
    assert elmsford.figures(["-25,000"]) == [-25000]
    assert elmsford.figures(["S500"], total=True) == elmsford.figures(["5500"], total=True) == [5500]
    assert elmsford.figures(["AC", "0,000"]) == []


def test_the_summary_pays_for_what_the_worksheets_leave_open():
    budget = fund(page(*TITLE, *COURT, cells("TOTALS:", "1", "2", "13,700")))
    ends = (300, 380, 460, 540)
    rows = page(cells("A General", "$13,700", "$0", "$700", "$13,900", ends=ends), cells("Total Tax Levy", "$13,000", ends=ends[-1:]))
    number, summary = elmsford.read_summary([(4, rows)])
    assert (number, summary["A"][3]) == (4, Counter({Decimal(13900): 1, Decimal(13000): 1}))
    elmsford.add_summary(budget, number, summary)
    assert [(x.function, x.object, x.amount) for x in budget.lines if x.side == "revenue"] == [("1000", "1001", 13000), ("0599", "", 700)]
    assert not budget.problems()
    wrong = fund(page(*TITLE, *COURT, cells("TOTALS:", "1", "2", "13,700")))
    elmsford.add_summary(wrong, 4, {"A": [Counter({Decimal(13800): 1}), *summary["A"][1:]]})
    assert "appropriations: printed 13,800" in wrong.problems()[0]


def line(label, *amounts):
    return cells(label, *amounts, ends=(270, 310, 350))


HEAD = [(x, x + 4 * len(t), t) for x, t in ((240, "FY27"), (253, "Dept"), (262, "Req"), (274, "FY27"), (283, "Amd"), (292, "Budget"), (315, "26"), (320, "Adopted"))]
TABLE = [HEAD, line("A-1110-00 COURT", "-", "-", "-"), line("A-1110-100 Court, Pers", None, "90.00", "80.00"), line("A-1110-400 Court, Contr", None, "10.00", "5.00"),
         line("", None, "100.00", "85.00"), line("A-1110-01 Clerk", "-", "95.00", "80.00"), line("A-1110-08 From Fire", "-", "(5.00)", "(5.00)"),
         line("A-1110-0A Training", "-", "10.00", "10.00"), line("Totals", None, "100.00", "85.00"), line("GENERAL FUND TOTAL EXPENDIT", None, "100.00", "85.00"),
         line("F-9950-99 TRANSFERS", "-", "7.00", "-"), line("Totals", None, "7.00", "-"), line("WATER FUND EXPENDITURES", None, "7.00", "-"),
         line("H-3000- Capital", "-", "-", "-"), line("Totals", "-", "-", "-")]
MEMO = ["The Board adopted an adopted budget amount of $100 and", "Property Tax Levy: $60", "Miscellaneous Income and Fees: $40",
        "Total General Fund Revenues: $100", "to an adopted budget amount of $7."]


def test_the_new_table_is_read_by_account_and_checked_by_kind_of_cost():
    budget = elmsford.read_table([(6, TABLE)], "2026-27")
    assert [(x.fund, x.object, x.amount) for x in budget.lines] == [("A", "01", 95), ("A", "08", -5), ("A", "0A", 10), ("F", "99", 7)]
    assert budget.names == {"1110": "COURT", "9950": "TRANSFERS", "3000": "Capital"}
    assert not budget.problems()
    wrong = [line("A-1110-400 Court, Contr", None, "11.00", "5.00") if r is TABLE[3] else r for r in TABLE]
    assert ["by kind of cost" in p for p in elmsford.read_table([(6, wrong)], "2026-27").problems()] == [True]


def test_the_memorandum_gives_the_general_funds_revenue():
    budget = elmsford.read_table([(6, TABLE)], "2026-27")
    elmsford.add_memorandum(budget, 2, MEMO)
    assert [(x.object, x.amount, x.group) for x in budget.lines if x.side == "revenue"] == [("1001", 60, ""), ("", 40, elmsford.OTHER_REVENUE)]
    assert not budget.problems()
    short = elmsford.read_table([(6, TABLE)], "2026-27")
    elmsford.add_memorandum(short, 2, [t.replace("$40", "$39") for t in MEMO])
    assert "Total General Fund Revenues" in short.problems()[0]


def test_a_total_that_cannot_be_made_out_is_a_problem_until_a_larger_one_covers_it():
    rows = (*TITLE, *COURT, cells("POSTAGE A1110-09", "1", "2", "0"), cells("TOTALS:", "1", "2", "A©,"))
    assert "does not match" in fund(page(*rows)).problems()[0]
    whole = fund(page(*rows, cells("MAYOR:"), cells("PERSONNEL A1210-01", "1", "2", "300"), cells("TOTALS:", "1", "2", "300"), cells("GRAND TOTALS:", "1", "2", "14,000")))
    assert not whole.problems() and [t.after.description for t in whole.misprints()] == ["POSTAGE"]
