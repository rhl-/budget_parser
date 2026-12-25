"""The City of Peekskill's reader, on small made-up books."""
import pymupdf

from westchester_budgets.books import city_of_peekskill


def row(page, y, label, *amounts):
    """A row whose amounts end at the right edges of the last columns."""
    page.insert_text((30, y), label, fontsize=7)
    for right, text in zip((330, 390, 450, 510, 570, 630, 690)[7 - len(amounts):], amounts):
        page.insert_text((right - pymupdf.get_text_length(text, fontsize=7), y), text, fontsize=7)


def report_page(book, title, *rows, page_number=1):
    page = book.new_page(width=720, height=540)
    row(page, 20, f"Date Prepared: 11/19/2024 BUD4050 1.0 Page {page_number} of 12")
    row(page, 32, f"{title} Period From: 1 To: 12")
    row(page, 44, "", "2022", "2023", "2024", "2025", "2025", "2025", "2025")
    row(page, 56, "", "Actual", "Actual", "Budget", "REQUESTED", "RECOMMEND", "CITY COUNC", "ADOPTED")
    row(page, 68, "Account Description", *["Stage"] * 7)
    for i, (label, *amounts) in enumerate(rows):
        row(page, 80 + 12 * i, label, *amounts)


def test_marks_around_a_scanned_code_are_mended():
    def mended(*texts):
        return [" ".join(w[2] for w in r) for r in city_of_peekskill.mend([[(i, i + 1, w) for i, w in enumerate(t.split())] for t in texts])]

    assert mended("001.0001.2150 SALE", "001,0001.2151 SALE", "0071.0001.2303 FEES", "001.0001 2615 TAXI", "001.B340.0101 PAY", "001.7147.0803.0022 GRANT") == [
        "001.0001.2150 SALE", "001.0001.2151 SALE", "001.0001.2303 FEES", "001.0001.2615 TAXI", "001.8340.0101 PAY", "001.7147.0803.0022 GRANT"]
    assert mended("001.1430.0100 PAY", "Tota! Dept 1430", "TypeR Revenue", "5.00 0 7.00") == ["001.1430.0100 PAY", "Total Dept 1430", "Type R Revenue", "5.00 0.00 7.00"]
    assert mended("TAX 1,031 659.00 2,000,00", "Water Fund - Page 11 of 18") == ["TAX 1,031,659.00 2,000.00"]


def save(book, tmp_path):
    book.save(tmp_path / "book.pdf")
    return tmp_path / "book.pdf"


def a_report(book, title, adopted):
    """Revenue on one page, and a department on each of nine others."""
    report_page(book, title, ("Type R Revenue",), ("Fund 001 GENERAL FUND",), ("001.0001.1001 REAL PROPERTY TAXES..",), ("", *["900.00"] * 6, adopted and "900.00" or "0.00"),
                ("Total Type R",), ("Revenue", *["(900.00)"] * 6, adopted and "(900.00)" or "0.00"))
    for n in range(9):
        report_page(book, title, ("Type E Expense",), ("Fund 001 GENERAL FUND",), (f"Dept 10{n}0 OFFICE",),
                    (f"001.10{n}0.0100 PERSONNEL SERVICES..",), ("Rank Item Type Sub",), ("1 CLERK", *["60.00"] * 3, "60.00"), ("2 VACANT", *["____________"] * 4), ("3 MAYOR", *["40.00"] * 4),
                    ("", *["95.00"] * 3, *["100.00"] * 3, "100.00" if adopted else "0.00"), (f"001.10{n}0.0400 DRUG",),
                    (f"001.10{n}0.0402 POSTAGE..",), ("", *["5.00"] * 3, *["____________"] * 4), (f"Total Dept 10{n}0",), ("OFFICE", *["100.00"] * 6, "100.00" if adopted else "0.00"), page_number=n + 2)


def test_items_are_left_out_and_blanks_are_nothing(tmp_path):
    book = pymupdf.open()
    a_report(book, "2025 Adopted Budget", True)
    a_report(book, "Budget Preparation Publication", False)  # the departments' requests
    report_page(book, "Budget Preparation Publication", ("Type R Revenue",), ("Fund 018 SECTION 8",), ("018.0018.4915 RENT..",), ("", *["7.00"] * 6, "0.00"))
    budget = city_of_peekskill.read(save(book, tmp_path), "2025")
    assert budget.problems() == []
    assert sum(x.amount for x in budget.lines if x.side == "revenue") == sum(x.amount for x in budget.lines if x.side == "expense") == 900
    assert len(budget.lines) == 1 + 9 * 2 and len(budget.blank) == 9
    assert budget.remarks == ["Section 8: the book prints only the proposed budget of this fund, so it is not included here"]


def test_reports_without_a_title_count_only_in_an_adopted_book_and_once(tmp_path):
    for cover, lines in (("2025 PROPOSED BUDGET", None), ("2025 ADOPTED BUDGET", 19)):
        book = pymupdf.open()
        row(book.new_page(), 40, cover)
        a_report(book, "Budget Preparation Report", True)
        a_report(book, "Budget Preparation Report", True)  # the same pages again, by department
        budget = city_of_peekskill.read(save(book, tmp_path), "2025")
        assert (budget and len(budget.lines)) == lines


def test_spreadsheet_with_rounded_totals(tmp_path):
    book = pymupdf.open()
    for n in range(10):
        page = book.new_page(width=720, height=540)
        row(page, 20, "GENERAL FUND")
        row(page, 32, "2027 ADOPTED BUDGET")
        if n == 0:
            row(page, 44, "001.0001.1001 REAL PROPERTY TAX", "$", "80", "90", "33")
            row(page, 56, "TOTAL GENERAL FUND REVENUES", "80", "90", "33")
        else:  # each total is a dollar more than its lines, which are rounded
            row(page, 44, f"DEPT 10{n}0 OFFICE")
            row(page, 56, f"001.10{n}0.0100 PERSONNEL SERVICES", "900", "1,000", "2,000.40")
            row(page, 68, f"001.10{n}0.0400 OTHER", "-", "-", "5")
            row(page, 80, f"001.10{n}0.0812 TAX", "3", "-", "")  # blank in the last column
            row(page, 92, "OFFICE TOTALS", "900", "1,000", "2,006")
    row(page, 104, "TOTAL EXPENSES", "8,100", "9,000", "18,054")
    budget = city_of_peekskill.read(save(book, tmp_path), "2027")
    assert budget.problems() == []
    assert len(budget.lines) == 1 + 9 * 2 and len(budget.blank) == 9
    assert budget.names["1010"] == "OFFICE" and float(budget.lines[1].amount) == 2000.4


def test_line_items_take_fund_and_department_from_the_headings(tmp_path):
    for heading, found in (("ADOPTED", True), ("PROPOSED", False)):
        book = pymupdf.open()
        for fund in ("GENERAL FUND", "WATER FUND"):
            for n in range(5):
                page = book.new_page(width=720, height=540)
                row(page, 20, "", "2021", "2021", "2021", "2021", "2022")
                row(page, 32, "ACCT DESCRIPTION", "ACTUAL", "PERCENT", "BUDGET", "PROJECTION", heading)
                if n == 0:
                    row(page, 44, "1001 REAL PROPERTY TAXES", "300", "50.0%", "350", "360", "400")
                    row(page, 56, "TOTAL REVENUE", "300", "100.0%", "350", "360", "400")
                else:
                    row(page, 44, f"DEPT 10{n}0 OFFICE")
                    row(page, 56, "402 POSTAGE", "90", "90", "90", "90", "100")
                    row(page, 68, "OFFICE TOTALS", "90", "0.2%", "90", "90", "100")
                row(page, 500, f"BUDGET BY LINE ITEM {fund} - {n + 1}")
        budget = city_of_peekskill.read(save(book, tmp_path), "2022")
        assert (budget is not None) == found
        if found:
            assert budget.problems() == []
            assert [(x.fund, x.function, x.object, x.side) for x in budget.lines[5:7]] == [("002", "0002", "1001", "revenue"), ("002", "1010", "402", "expense")]
            assert sum(x.amount for x in budget.lines) == 4 * 400
