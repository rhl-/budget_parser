import pymupdf

from westchester_budgets.books.town_of_rye import read


def _write(path, *pages):
    """A PDF from pages of (y, x, text). A negative x is a right edge, as amounts have."""
    doc = pymupdf.open()
    for rows in pages:
        page = doc.new_page()
        for y, x, text in rows:
            left = x if x >= 0 else -x - pymupdf.get_text_length(text, fontsize=8)
            page.insert_text((left, y), text, fontsize=8)
    doc.save(path)
    return path


def _table(y, *rows, columns=("FY 2026 Budget", "FY 2027 Budgeted")):
    """A table of a website book. A name with a slash is wrapped, above and below its amounts."""
    out = [(y, 48, "Category")] + [(y - 5 + 10 * i, -x, part) for x, c in zip((400, 480), columns) for i, part in enumerate((c[:7], c[8:]))] + [(y, -560, "Change")]
    y += 24
    for name, *amounts in rows:
        left = 48 if not name.startswith(" ") else 58
        parts = name.strip().split("/")
        y += 5 * (len(parts) - 1)
        out += [(y + 10 * i - 5 * (len(parts) - 1), left, part) for i, part in enumerate(parts)]
        out += [(y, -x, a) for x, a in zip((400, 480, 560), (*amounts, "0.00%"))]
        y += 13.5 + 5 * (len(parts) - 1)
    return out


REVENUE = [("Real Estate Taxes", "$90", "$100"), ("State Aid", "$10", "$20"), ("Total Revenues", "$100", "$120")]
SUMMARY = [("Beginning Fund Balance", "$50", "$50"), *REVENUE, ("Contractual Services", "$60", "$70"), ("Personal Services", "$45", "$60"),
           ("Total Expenditures", "$105", "$130"), ("Total Revenues Less Expenditures", "-$5", "-$10")]
CLERK = [("Contractual Services", "$60", "$70"), (" Postage", "$60", "$50"), (" Office/Supplies", "$0", "$20"),
         ("Personal Services", "$45", "$60"), (" Clerk", "$45", "$60"), ("Total Expenditures", "$105", "$130")]


def _website_book(tmp_path, clerk=CLERK):
    title = [(50, 48, "Clerk"), (70, 48, "Expenditure Summary")]
    return _write(tmp_path / "book.pdf", _table(80, *SUMMARY), _table(80, *REVENUE), title + _table(120, *clerk))


def test_a_website_book_is_read_by_department_and_must_match_its_summary(tmp_path):
    book = read(_website_book(tmp_path), "2027", None)
    assert book.problems() == []
    assert [(x.side, x.function, x.description, int(x.amount)) for x in book.lines] == [
        ("expense", "1410", "Postage", 50), ("expense", "1410", "Office Supplies", 20), ("expense", "1410", "Clerk", 60),
        ("revenue", "1001", "Real Estate Taxes", 100), ("revenue", "3001", "State Aid", 20), ("revenue", "0599", "Fund balance used", 10)]
    assert book.names == {"1410": "Clerk"}
    assert any("no account numbers" in n for n in book.remarks) and any("is a picture" in n for n in book.remarks)


def test_a_line_misread_in_a_website_book_is_a_problem(tmp_path):
    wrong = [(" Postage", "$60", "$55") if r[0] == " Postage" else r for r in CLERK]
    problems = " ".join(read(_website_book(tmp_path, wrong), "2027", None).problems())
    assert "Contractual Services: printed 70 does not match" in problems and "do not equal spending" in problems


def test_only_the_column_headed_budgeted_for_the_year_is_read(tmp_path):
    book = _website_book(tmp_path)
    assert not read(book, "2026", None).lines  # headed "Budget", which this town's books also use for amended figures
    assert read(book, "2027", None).earlier == []


HEADINGS = [(60, -300, "2021"), (60, -380, "2020"), (60, -460, "2019"), (70, -305, "Preliminary"), (70, -380, "Adopted"), (70, -460, "Adopted")]


def _sheet(title, *rows):
    out = [(40, 200, title), *HEADINGS]
    for i, (name, *amounts) in enumerate(rows):
        out += [(90 + 12 * i, 40, name)] + [(90 + 12 * i, -x, a) for x, a in zip((300, 380, 460), amounts)]
    return out


def _spreadsheet(tmp_path, postage="500"):
    return _write(
        tmp_path / "sheets.pdf",
        _sheet("Statement of Revenues and Expenditures", ("Total Revenue", "1,100", "900", "800"), ("Appropriated Fund Balance", "400", "-", "-")),
        _sheet("Schedule of Revenues", ("Real Estate Taxes 1001", "1,000", "800", "700"), ("State Aid 3001", "100", "100", "100"), ("Total Revenue", "1,100", "900", "800")),
        _sheet("Schedule of Appropriations", ("Clerk Page 5", "1,200", "700", "600"), ("Highway Department Page 6", "300", "200", "200"),
               ("Total Appropriations", "1,500", "900", "800")),
        _sheet("General Fund Appropriations", ("Clerk",), ("Clerk 1410.0521", "600", "500", "400"), ("Contractual Expenses",),
               ("Postage 1410.0425", postage, "200", "200"), ("Maps", "100", "-", "-"), ("Total Contractual Expenses", "600", "200", "200"),
               ("Total Clerk", "1,200", "700", "600"), ("Highway",), ("Bridges 7600.0449", "300", "200", "200")))


def test_a_spreadsheet_book_must_match_its_schedule_of_departments(tmp_path):
    book = read(_spreadsheet(tmp_path), "2021", None)
    assert book.problems() == []
    assert [(x.function, x.object, x.description, int(x.amount)) for x in book.lines] == [
        ("0599", "", "Appropriated Fund Balance", 400), ("1001", "", "Real Estate Taxes", 1000), ("3001", "", "State Aid", 100),
        ("1410", "0521", "Clerk", 600), ("1410", "0425", "Postage", 500), ("1410", "", "Maps", 100), ("7600", "0449", "Bridges", 300)]
    assert book.names == {"1410": "Clerk", "7600": "Highway Department"}
    assert "2021 Preliminary Budget" in book.remarks[0]


def test_a_line_misread_in_a_spreadsheet_book_is_a_problem(tmp_path):
    problems = " ".join(read(_spreadsheet(tmp_path, postage="800"), "2021", None).problems())
    assert "Total Contractual Expenses" in problems and "Clerk: printed 1,200" in problems


def test_the_park_commissions_budget_is_not_the_towns(tmp_path):
    book = _write(tmp_path / "park.pdf", [(50, 48, "Rye Town Park Commission"), (70, 48, "Expenditure Summary")])
    assert read(book, "2027", None) is None
