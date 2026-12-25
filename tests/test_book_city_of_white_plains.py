"""The adopted ordinances of White Plains, with small made-up rows as text recognition gives them."""
from collections import Counter
from decimal import Decimal

import pytest

from westchester_budgets.books import city_of_white_plains as book
from westchester_budgets.municipal_pdf import Line, MunicipalBudget


def page(*texts):
    """Rows of words, each a printed line. Words are ten points a letter wide, and columns stand far to the right."""
    rows = []
    for n, text in enumerate(texts):
        row, x = [], 0
        for part in text.split("  "):
            for word in part.split():
                row.append((x, x + 5 * len(word), word, 100 + 14 * n))
                x += 5 * len(word) + 4
            x += 60
        rows.append(row)
    return rows


GENERAL = ("BUDGET FOR GENERAL FUND FOR FISCAL YEAR", "effective on the first day of July 2025", "GENERAL GOVERNMENT",
           "Code 2200 - CITY CLERK", "1.000 - Salaries and Wages  1,000", "2.000 - Employee Benefits  300  1,300",
           "TOTAL GENERAL GOVERNMENT  1,300", "PUBLIC SAFETY",
           "Code 3100 - POLICE", "1.000 - Salaries and Wages  5,000", "3.000 - Materials and Supplies  700  5,700",
           "TOTAL PUBLIC SAFETY  5,700", "GROSS BUDGET  7,000",
           "Estimated Revenues", "Sales Tax  2,000", "TOTAL TAX LEVY  5,000", "TOTAL ESTIMATED REVENUES  7,000",
           "2. For purposes of this ordinance")
WATER = ("WATER FUND FOR FISCAL YEAR", "Code 8300 - WATER SUPPLY", "1.000 - Salaries and Wages  400", "4.000 - Direct Costs  100  500",
         "GROSS BUDGET  500", "Estimated Revenues", "Charges for Services  450", "TOTAL ESTIMATED REVENUES  450")


def test_every_line_of_a_fund_is_in_totals_that_match():
    budget = book.parse({1: page(*GENERAL)}, "")
    assert not budget.problems()
    assert (budget.year, budget.detail) == ("2025-26", "department")
    assert [(x.function, x.object, x.amount, x.group) for x in budget.lines if x.side == "expense"] == [
        ("2200", "1.000", 1000, "General government"), ("2200", "2.000", 300, "Employee benefits"),
        ("3100", "1.000", 5000, "Public safety"), ("3100", "3.000", 700, "Public safety")]
    assert [(x.description, x.amount, x.group) for x in budget.lines if x.side == "revenue"] == [
        ("Sales Tax", 2000, "Sales and use taxes"), ("Tax levy", 5000, "Property tax")]
    assert budget.names == {"2200": "CITY CLERK", "3100": "POLICE"}


def test_a_wrong_amount_does_not_pass():
    wrong = [text.replace("Wages  5,000", "Wages  6,000") for text in GENERAL]
    assert len(book.parse({1: page(*wrong)}, "").problems()) >= 3  # the department, its part of the government, and the fund


def test_a_fund_that_spends_more_than_it_raises_is_left_out_alone():
    budget = book.parse({1: page(*GENERAL), 2: page(*WATER)}, "")
    assert budget.problems()
    assert list(budget.drop_broken_funds()) == ["Water"]
    assert not budget.problems()
    assert {x.fund for x in budget.lines} == {"A"}


def test_an_amount_split_at_its_comma():
    row = [(0, 20, "1.000", 5), (25, 60, "Salaries", 5), (200, 210, "12", 5), (214, 230, "345", 5)]
    assert book._cells(row) == ("1.000 Salaries", [Decimal(12345)])


@pytest.mark.parametrize("department, section, description, group", [
    ("PARKING GARAGE", "", "Salaries and Wages", "Transportation"),
    ("BUILDING MAINTENANCE", "", "Equipment", "General government"),
    ("BUILDING", "", "Equipment", "Public safety"),
    ("ADMINISTRATION", "RECREATION AND PARKS", "Equipment", "Culture and recreation"),
    ("POLICE", "PUBLIC SAFETY", "Employee Benefits", "Employee benefits"),
    ("CITY CLERK", "", "Equipment", "General government")])
def test_groups_follow_from_names(department, section, description, group):
    assert book.spending_group(department, section, description) == group


def test_only_the_row_that_makes_the_totals_match_is_taken_from_another_reading():
    first = page(*(text.replace("Benefits  300", "Benefits  800") for text in GENERAL))
    second = page(*(text.replace("Sales Tax  2,000", "Sales Tax  9,000").replace("Wages  5,000", "Wages  6,000") for text in GENERAL))
    budget = book.settle({1: first}, lambda pages: book.parse(pages, ""), [lambda number: second])
    assert not budget.problems()
    assert [x.amount for x in budget.lines] == [1000, 300, 5000, 700, 2000, 5000]


def sources(*rows):
    """The table of sources: a name, last year's amount and the adopted one."""
    head = [(300, 330, "Actual", 50), (400, 440, "Adopted", 50)]
    out = [head]
    for n, (name, *amounts) in enumerate(rows):
        words = [(5 + 30 * i, 30 + 30 * i, word, 64 + 14 * n) for i, word in enumerate(name.split())]
        out.append(words + [(right - 5 * len(a), right, a, 64 + 14 * n) for a, right in zip(amounts, (330, 440))])
    return out


SOURCES = (("TAXES",), ("Property Tax Levy", "4,800", "5,000"), ("Sales Tax", "1,900", "1,500"), ("Total Taxes", "6,700", "6,500"),
           ("CHARGES FOR SERVICES",), ("Clerk Fees", "450", "500"), ("Total Charges", "450", "500"), ("Total Revenues", "7,150", "7,000"))


def test_sources_replace_the_kinds_only_when_they_add_up_to_what_is_adopted():
    budget = book.parse({1: page(*GENERAL)}, "")
    table = book.parse_schedule({1: sources(*SOURCES)}, "2025-26")
    assert not book._faults(table)
    book._add_sources(budget, table)
    assert [(x.description, x.amount, x.group) for x in budget.lines if x.side == "revenue"] == [
        ("Property Tax Levy", 5000, "Property tax"), ("Sales Tax", 1500, "Sales and use taxes"), ("Clerk Fees", 500, "Fees and charges")]

    budget = book.parse({1: page(*GENERAL)}, "")
    wrong = [tuple(x.replace("1,500", "1,600") for x in row) for row in SOURCES]
    book._add_sources(budget, book.parse_schedule({1: sources(*wrong)}, "2025-26"))
    assert [x.amount for x in budget.lines if x.side == "revenue"] == [2000, 5000]


def test_a_name_wrapped_around_its_amounts_is_joined():
    rows = [[(5, 90, "garbled", 100), (300, 330, "4,800", 100), (400, 440, "5,000", 100)]]
    names = [[(5, 40, "Payments", 94), (45, 60, "in", 94)], [(5, 30, "Lieu", 106)]]
    [row] = book.join_names(rows, 200, names)
    assert [w[2] for w in row] == ["Payments", "in", "Lieu", "4,800", "5,000"]


def test_a_misread_name_and_code_follow_the_common_ones():
    lines = [Line(1, "A", str(n), "3.000", "Materials and Supplies", Decimal(1), "", "expense") for n in range(4)]
    lines += [Line(1, "A", "9", "8.000", "Materials and Supplies", Decimal(1), "", "expense"),
              Line(1, "A", "10", "3.000", "Matenals and Supplies", Decimal(1), "", "expense")]
    book._tidy(lines, Counter())
    assert {(x.object, x.description) for x in lines} == {("3.000", "Materials and Supplies")}


def test_a_word_the_book_never_uses_becomes_the_one_it_uses():
    words = Counter(MATERIALS=60, REVISED=9, SHOP=5)
    assert book._spell("Matenals and Supplies", words) == "Materials and Supplies"
    assert book._spell("GARAGE AND SHOF", words) == "GARAGE AND SHOP"
    assert book._spell("REVIEW BOARD", words) == "REVIEW BOARD"


def test_a_book_without_the_ordinances_is_left_to_the_shared_reader(tmp_path):
    import pymupdf
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), "Some other book")
        doc.save(path := tmp_path / "a.pdf")
    assert book.read(path, "2025-26", None) is None
    assert MunicipalBudget("x", "2025-26").detail == ""
