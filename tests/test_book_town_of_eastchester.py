from decimal import Decimal

from westchester_budgets.books import town_of_eastchester as eastchester

EDGES = (300, 360, 420, 480, 540, 600)


def row(text, *amounts):
    out, x = [], 20
    for t in text.split():
        out.append((x, x + 5 * len(t), t))
        x += 5 * len(t) + 4
    return out + [(e - 5 * len(a), e, a) for e, a in zip(EDGES, amounts)]


def line(text, amount):
    return row(text, "1", "2", "3", "4", "5", amount)


def page(title, *rows, year="2025", kind="EXPENDED"):
    return [row("TOWN OF EASTCHESTER"), row(title), row(f"DEPT 2022 2023 2024 2024 ORIG 2024 REV {year}"),
            row(f"CODE ACCOUNT NAME {kind} {kind} YTD BUDGET BUDGET BUDGET"), *rows]


def book(roads="300", taxes="400", recap="300"):
    spending, income = "2025 APPROPRIATION BUDGET", "2025 REVENUE BUDGET"
    return [
        page(f"{spending} RECAPITULATION", line("D5110 GENERAL REPAIRS", recap), line("DB1980 MTA TAX", "100"), line("TOTAL DB Highway", "400")),
        page("2025 BUDGET REVENUE RECAPITULATION", line("TOTAL DB HIGHWAY", "400"), kind="REVENUE"),
        page(spending, row("D5110 GENERAL REPAIRS"), line(".103 Overtime", "50"), line(".103G Overtime Grant", "150"), line("PERSONNEL SERVICES", "200"),
             line(".203 Small Equipment", "0"), line(".401 Materials & Supplies", "100")),
        page(spending, row("D5110 GENERAL REPAIRS"), line("CONTRACTUAL EXPENSES", "100"), line("TOTAL GENERAL REPAIRS", roads)),
        page(spending, row("DB1980 MTA TAX"), line(".400 MTA TAX", "100"), line("CONTRACTUAL EXPENSES", "100"), line("TOTAL MTA TAX", "100")),
        page(spending, line("TOTAL DB Highway", "400")),
        page(income, row("DB HIGHWAY"), line("00599 Appropriated Fund Balance", "0"), line("01001 Real Property Taxes", taxes), line("TOTAL HIGHWAY", "400"),
             row("DB2061 2019 RENOVATIONS"), line("05710 Serial Bond Proceeds", "0"), line("TOTAL 2019 RENOVATIONS", "0"), kind="REVENUE"),
    ]


def test_a_fund_is_known_from_the_total_after_its_departments():
    budget = eastchester.read_accounts(book(), "2025")
    eastchester._balance(budget)
    assert budget.problems() == []
    assert [(x.fund, x.function, x.object, x.amount) for x in budget.lines if x.side == "expense"] == [
        ("DB", "5110", "103", 50), ("DB", "5110", "103G", 150), ("DB", "5110", "203", 0), ("DB", "5110", "401", 100), ("DB", "1980", "400", 100)]
    assert [(x.fund, x.function, x.description) for x in budget.lines if x.side == "revenue"] == [
        ("DB", "0599", "Appropriated Fund Balance"), ("DB", "1001", "Real Property Taxes"), ("DB", "5710", "Serial Bond Proceeds")]
    assert budget.names == {"5110": "GENERAL REPAIRS", "1980": "MTA TAX"}


def test_every_printed_total_is_held_to_its_own_lines():
    wrong = [eastchester.read_accounts(b, "2025") for b in (book(taxes="500"), book(recap="310"))]
    assert "TOTAL HIGHWAY: printed 400" in wrong[0].problems()[0]
    assert "recapitulation, expense: D5110" in wrong[1].problems()[0]
    # A wrong total of one department shows in the totals, though the fund it is part of is right.
    assert [t.label for t in eastchester.read_accounts(book(roads="290"), "2025").misprints()] == ["TOTAL GENERAL REPAIRS"]


def test_a_row_without_all_its_columns_and_a_fund_without_a_total_are_not_passed_over():
    pages = book()
    pages[2][5] = row(".103 Overtime", "1", "2", "50")
    assert any("unread row" in p for p in eastchester.read_accounts(pages, "2025").problems())
    pages = book()
    del pages[5]
    assert any("in no total" in p for p in eastchester.read_accounts(pages, "2025").problems())


def test_a_page_for_another_year_is_not_read():
    pages = [page("2024 APPROPRIATION BUDGET", row("D5110 GENERAL REPAIRS"), line(".103 Overtime", "50"), year="2024")]
    budget = eastchester.read_accounts(pages, "2025")
    assert (budget.lines, budget.skipped) == ([], [1])


HEADINGS = ["Category\nFY 2023 Actuals\nFY 2024 Actuals\nFY 2025 Actuals\nFY 2025\nAdopted Budget\n", "FY 2026 Adopted\n", "Budget 1.0\n"]


def cell(name, *amounts):
    return "\n".join([name, *amounts]) + "\n"


def online(police="$90"):
    return [
        ["Table of Contents\nTown Outside Villages Fund\n", "Revenues by Revenue Source\n", *HEADINGS,
         cell("Real Property Taxes", "$1", "$2", "$3", "$4", "$90"), cell("State Aid", "-", "-", "-", "$5", "$60"),
         cell("Total Revenues", "$1", "$2", "$3", "$9", "$150")],
        ["Table of Contents\nTown Outside Villages Fund\n", "Expenditures by Department\n", *HEADINGS,
         cell("Police", "$30", "$30", "$30", "$30", "$90"), cell("Animal Control", "$5", "$5", "$5", "$5", "$10")],
        ["Table of Contents\nTown Outside Villages Fund\n", *HEADINGS,  # the table runs on
         cell("Cable\nTelevision", "$9", "$9", "$9", "$9", "$50"), cell("Total Expenditures", "$44", "$44", "$44", "$44", "$150"),
         "Expenditures by Object Summary 1\n", *HEADINGS, cell("Contractual Services", "$44", "$44", "$44", "$44", "$150")],
        ["Table of Contents\nPolice\n", "Expenditures by Function\n", *HEADINGS, cell("Salaries", "$10", "$20", "$30", "$20", police),
         "Telecommunicat\nions\nService\n", cell("", "$20", "$10", "-", "$10", "-"),
         cell("Supplies", "$5", "$5", "$5", "$5", "$10"), cell("Total Public Safety", "$35", "$35", "$35", "$35", "$100")],
    ]


def test_the_lines_of_a_department_add_up_to_it_in_every_year():
    budget = eastchester.read_online(online(), "2026")
    eastchester._balance(budget)
    assert budget.problems() == [] and budget.detail == "department"
    assert [(x.fund, x.function, x.description, x.amount, x.page) for x in budget.lines if x.side == "expense"] == [
        ("B", "3120", "Salaries", 90, 4), ("B", "3120", "Telecommunications Service", 0, 4), ("B", "3510", "Supplies", 10, 4),
        ("B", "6410", "Cable Television", 50, 3)]
    assert [(x.description, x.group) for x in budget.lines if x.side == "revenue"] == [("Real Property Taxes", "Property tax"), ("State Aid", "State aid")]


def test_a_department_whose_page_does_not_add_up_stays_one_line():
    budget = eastchester.read_online(online(police="$80"), "2026")
    assert [(x.description, x.amount) for x in budget.lines if x.function == "3120"] == [("Police", Decimal(90))]


def test_a_department_without_a_code_is_reported():
    pages = online()
    pages[1][-1] = cell("Harbor Patrol", "$5", "$5", "$5", "$5", "$10")
    assert "Harbor Patrol" in eastchester.read_online(pages, "2026").problems()[0]
