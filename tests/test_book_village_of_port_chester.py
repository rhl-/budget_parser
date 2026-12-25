"""The Village of Port Chester's reader, on small made-up books."""
import pymupdf

from westchester_budgets import scans
from westchester_budgets.books import village_of_port_chester as port_chester

EDGES = (300, 380, 460, 540)


def row(page, y, label, *amounts, edges=EDGES):
    page.insert_text((36, y), label, fontsize=8)
    for right, text in zip(edges, amounts):
        page.insert_text((right - pymupdf.get_text_length(text, fontsize=8), y), text, fontsize=8)


def sheet(book, side, rows, title=True):
    page = book.new_page()
    if title:
        row(page, 40, "VILLAGE OF PORT CHESTER")
        row(page, 52, f"FY 2017-18 GENERAL FUND {side}")
        row(page, 64, "ADOPTED BUDGET")
        row(page, 76, "", "FY 2016-17", "FY 2017-18", "FY 2017-18", "ADOPTED")
        row(page, 88, "", "ADOPTED", "RECOMMEND", "ADOPTED", "TO ADOPTED")
        row(page, 100, "GENERAL FUND -001", "BUDGET", "BUDGET", "BUDGET", "% I (D)")
    for n, r in enumerate(rows):
        row(page, 124 + 12 * n, *r)
    return page


def test_spreadsheet_pages(tmp_path):
    book = pymupdf.open()
    sheet(book, "REVENUES", [("1001 - REAL PROPERTY TAX", "5", "70", "100", "1.00%"), ("4995- FUND BALANCE", "-", "-", "-", "0.00%"), ("TOTAL REVENUES", "5", "70", "100", "1.00%")])
    for number in range(10):
        sheet(book, "APPROPRIATIONS", [("DEPARTMENT",), (f"{1010 + number} - OFFICE {number}",), ("100 - PAY", "1", "2", "3", "0.00%"), ("1.97 - 4TH OF JULY", "1", "6", "7", "0.00%"),
                                       ("TOTAL EXPENDITURES", "2", "8", "10", "0.00%"), *([("TOTAL GEN FUND EXP", "20", "80", "100", "0.00%")] if number == 9 else [])])
    path = tmp_path / "book.pdf"
    book.save(path)
    budget = port_chester.read(path, "2017-18")
    assert budget.problems() == []
    assert [(x.side, x.fund, x.function, x.object, x.amount) for x in budget.lines[:4]] == [
        ("revenue", "001", "1001", "", 100), ("revenue", "001", "4995", "", 0), ("expense", "001", "1010", "100", 3), ("expense", "001", "1010", "197", 7)]
    assert budget.lines[3].description == "4TH OF JULY"
    assert budget.names["1019"] == "OFFICE 9"


def test_a_page_without_headings_continues_the_one_before():
    book = pymupdf.open()
    edges = (150, 200, 250, 300, 380, 460, 540)
    sheet(book, "APPROPRIATIONS", [("1010 - BOARD",), ("100 - PAY", "1", "2", "3", "0.00%")])
    row(book.new_page(), 60, "400 - OTHER", "1", "1", "1", "1", "1", "4", "2", edges=edges)
    row(book.new_page(), 60, "SALARY SCHEDULE", "1", "2", "4")
    assert [number for number, *_ in port_chester.find_sheets(book)] == [1, 2]
    assert [x.amount for x in port_chester.read_sheets(port_chester.find_sheets(book), "2017-18").lines] == [3, 4]


def test_numbered_accounts(tmp_path):
    book = pymupdf.open()
    for number in range(6):
        page = book.new_page()
        row(page, 40, "Village of Port Chester - General Fund Adopted Budget")
        row(page, 52, "****Anticipated Revenues" if number == 0 else "****Appropriations / Expenditures")
        row(page, 76, "", "", "Adopted", "Adopted")
        row(page, 88, "Account Number Account Description", "% vs 25-26", "26-27 Budget", "25-26 Budget")
        if number == 0:
            row(page, 100, "A -1001- - TAXES", "4.24%", "50", "9")
        else:
            row(page, 100, f"A -10{number}0-0000- - OFFICE {number}")
            row(page, 112, f"A -10{number}0-0403- - TRAINING", "-0.50%", "10", "8")
            row(page, 124, "Totals", "-0.50%", "10", "8")
        if number in (0, 5):
            row(page, 136, "Grand Totals", "1.00%", "50", "9")
    path = tmp_path / "book.pdf"
    book.save(path)
    budget = port_chester.read(path, "2026-27")
    assert budget.problems() == []
    assert [(x.side, x.function, x.object, x.description, x.amount) for x in budget.lines[:2]] == [("revenue", "1001", "", "TAXES", 50), ("expense", "1010", "0403", "TRAINING", 10)]
    assert budget.names["1050"] == "OFFICE 5" and budget.blank == []


def test_scanned_reports(tmp_path):
    book = pymupdf.open()
    for number in range(10):
        page = book.new_page()
        row(page, 40, "Date Prepared: 07/06/2023 BUD4050 1.0")
        row(page, 52, f"Report Date: 06/01/2023 Page {number + 1} of 10")
        row(page, 64, "", "2022", "2023", "Var/Orig To")
        row(page, 76, "Account", "Original", "ADOPTED", "ADOPTED")
        row(page, 88, "Description", "Budget", "Stage", "Stage")
        account = "001.0001 1001" if number == 0 else f"001,1{number}00,0400"  # points lost, or read as commas
        if number != 9:
            row(page, 112, account)
            row(page, 124, "NAME", "5.00", "80.00" if number == 0 else "10.00", "“1.00%")
        else:
            row(page, 112, "Total Type E", "5.00", "80.00", "1.00%")  # a page with nothing but a total
        if number == 0:
            row(page, 136, "Total Type R", "5.00", "80.00", "1.00%")
    book.set_metadata({"producer": scans.PRODUCER})
    path = tmp_path / "copy.pdf"
    book.save(path)
    budget = port_chester.read_copy(path, "2023-24")
    assert budget.problems() == [] and budget.year == "2023-24" and budget.scanned
    assert [(x.side, x.function, x.object, x.amount) for x in budget.lines[:2]] == [("revenue", "1001", "", 80), ("expense", "1100", "0400", 10)]
