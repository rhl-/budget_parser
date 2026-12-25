import re
from collections import Counter
from decimal import Decimal

import pymupdf

from westchester_budgets.books import village_of_larchmont as larchmont

EDGES = (260, 320, 380, 440, 500, 560, 620)


def row(label, *figures, start=30, edges=EDGES):
    out = []
    for text in label.split():
        out.append((start, start + 4 * len(text), text))
        start += 4 * len(text) + 2
    return out + [(e - 4 * len(t), e, t) for e, t in zip(edges, figures) if t]


def listing(kind, *rows):
    return [row("DATE 5/02/17 BUDGET LISTING"), row("", *[kind] * 5, "Adopted", "Adopted"), row("ACCOUNT", *["2011-12"] * 7), *rows]


def last(label, amount):
    return row(label, "1", "2", "3", "4", "5", "6", amount)


SPENDING = listing(
    "Expended", row("Fund A - GENERAL FUND"), row("EXPENSE"), row("Department 1110 - Village Justice"), row("PERSNL SVC"),
    last("1010.0 Salaries", "$,000"), last("1012 0 Emergency Compensation", "o"), last("PERSNL SVC TOTAL . . :", "5,000"),
    last("6000.661 Loan", "S00"), last("V/JUSTICE TOTAL . . :", "5,500"), last("EXPENSE TOTAL . . :", "5.500"))
INCOME = listing(
    "Actual", row("Fund A - GENERAL FUND"), row("REVENUE"), row("Department © Revenue"), last("1001.0 Real Property Taxes", "6,000"),
    last("2799.0 Unexpended Balance", "500-"), last("REVENUE TOTAL . . :", "5,500"))
SUMMARY = [row("ADOPTED BUDGET"), row("SUMMARY OF BUDGET BY FUNDS"), row("GENERAL FUND", "5,500", "3,000", "(500)", "-", "3,000")]


def book(*pages):
    return dict(enumerate([*pages, *[listing("Expended")] * 20], 1))


def test_listing():
    budget = larchmont.read_pages(book(SUMMARY, SPENDING, INCOME), "2017-18")
    assert not larchmont.faults(budget)
    assert [(x.side, x.fund, x.function, x.object, int(x.amount)) for x in budget.lines] == [
        ("expense", "A", "1110", "1010", 5000), ("expense", "A", "1110", "1012", 0), ("expense", "A", "1110", "6000.661", 500),
        ("revenue", "A", "0000", "1001", 6000), ("revenue", "A", "0000", "2799", -500)]
    assert budget.names == {"1110": "Village Justice"}


def test_a_misread_amount_is_a_problem():
    wrong = [last("6000.661 Loan", "800") if r == last("6000.661 Loan", "S00") else r for r in SPENDING]
    assert any("V/JUSTICE" in p for p in larchmont.read_pages(book(SUMMARY, wrong, INCOME), "2017-18").problems())


def test_a_fund_must_agree_with_the_summary():
    summary = [*SUMMARY[:2], row("GENERAL FUND", "5,600", "3,000", "(500)", "-", "3,000")]
    assert any("in the summary" in p for p in larchmont.read_pages(book(summary, SPENDING, INCOME), "2017-18").problems())


def test_codes_are_what_most_readings_say():
    def reading(number, account="1010.0"):
        return {2: larchmont._codes([f"“Department {number} - Village Justice", f"{account} Salaries", "1012.0 Emergency Compensation", "TOTAL", "6000.661 Loan"]),
                3: larchmont._codes(["1001.0 Real Property Taxes", "2799.0 Unexpended Balance"])}
    budget = larchmont.read_pages(book(SUMMARY, [row("Department #110 - Justice") if r[0][2] == "Department" else r for r in SPENDING], INCOME), "2017-18")
    larchmont.agree_on_codes(budget, [reading("1110"), reading("1119", "1019.0"), reading("1110"), reading("1110")])
    assert not budget.problems() and [(x.function, x.object) for x in budget.lines] == [
        ("1110", "1010"), ("1110", "1012"), ("1110", "6000.661"), ("0000", "1001"), ("0000", "2799")]
    assert budget.names == {"1110": "Village Justice"}
    larchmont.agree_on_codes(budget, [reading("1119"), reading("1119"), reading("1110"), reading("8110")])
    assert any("was read as 1110, 1119, 8110" in p for p in budget.problems())


def test_an_account_has_the_same_number_in_every_department():
    def spending(number):
        return listing("Expended", row("Fund A - GENERAL FUND"), row("Department 1110 - Village Justice"), last("4255.0 Tools & Supplies", "5,000"),
                       row("Department 3120 - Police"), last(f"{number}.0 Tools & Supplies", "500"), last("EXPENSE TOTAL", "5,500"))

    def reading(number):
        return {3: larchmont._codes(["Department 3120 - Police", f"{number}.0 Tools & Supplies"]),
                2: larchmont._codes(["Department 1110 - Village Justice", "4255.0 Tools & Supplies"])}
    budget = larchmont.read_pages(book(SUMMARY, spending("4285")[:6], [*spending("4285")[:4], *spending("4285")[6:]]), "2017-18")
    larchmont.agree_on_codes(budget, [reading("4285"), reading("4255"), reading("4255")])
    assert not budget.unread and [(x.function, x.object) for x in budget.lines] == [("1110", "4255"), ("3120", "4255")]


def test_names():
    seen = Counter({"Miscellaneous": 3, "M sce laneous": 1, "Tires": 5})
    assert larchmont._best_name("M sce laneous", seen) == "Miscellaneous"
    assert larchmont._name("Seminars’ /Conferences/ Dues . .") == "Seminars/Conferences/Dues"


def report(*rows):
    heads = ("Budget", "Requested", "Proposed", "Approved", "Adopted", "Year", "Year")
    return [row("Account Number Description", *heads), row("", "", "", "", "", "", "Prior", "Prior"), *rows]


def adopted(label, amount):
    return row(label, "0.00", "9.00", "9.00", "9.00", amount, "9.00", "9.00")


def test_report():
    budget = larchmont.read_report([larchmont.table(report(
        row("3120 POLICE"), adopted("A1l-3120-4072-000-00 Recruitment", "500.00"), adopted("AI-3120-407 3-000-00Investigations", "3,500.00"),
        adopted("CONTR. EXPENSE", "4,000.00"), adopted("3120 POLICE", "4,000.00"),
        adopted("$1-8120-4001-000-00 Telephone", "—70.00"), adopted("8140 SANITARY", "70.00")), 1)], "2018-19")
    assert [(x.fund, x.function, x.object, x.description, int(x.amount)) for x in budget.lines] == [
        ("A1", "3120", "4072", "Recruitment", 500), ("A1", "3120", "4073", "Investigations", 3500), ("S1", "8120", "4001", "Telephone", 70)]
    assert [t.matches for t in budget.totals] == [True, True, True]
    assert budget.unread == [(1, "8140 SANITARY: adds up lines of another department")]



def test_code_run_into_its_name():
    code = re.compile(larchmont.RUN_TOGETHER.code)
    assert code.match("A1-0000-1001-000-00Real Property Taxes").end() == len("A1-0000-1001-000-00")
    assert code.match("A1-1900-1911-000-003rd Party").end() == len("A1-1900-1911-000-00")
    assert code.match("A1-0000-1001-000-00 Real Property Taxes")["object"] == "1001"


def test_faint_minus():
    with pymupdf.open() as doc:
        page = doc.new_page()
        end = 50 + pymupdf.get_text_length("105,000", fontsize=8)
        for y in (50, 80):
            page.insert_text((50, y), "105,000", fontsize=8)
        page.draw_line((end + 2, 77), (end + 5, 77), width=0.4)
        picture = page.get_pixmap(matrix=pymupdf.Matrix(larchmont.SCALE, larchmont.SCALE), colorspace="gray")
    assert [larchmont.has_minus(picture, (50, y - 7, end, y + 1)) for y in (50, 80)] == [False, True]


def test_figure():
    def read(text, wide=20):
        return larchmont.figure([(0, wide, text)])
    assert [read("tt]", 4), read("—1,890.00"), read("-5,825.00"), read("250,000-"), read("Adopted")] == [
        0, 1890, Decimal(-5825), Decimal(-250000), None]
