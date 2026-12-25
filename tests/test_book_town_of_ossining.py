"""The Town of Ossining's reader, on a small made-up book."""
import pymupdf

from westchester_budgets.books import town_of_ossining


def test_ruled_lines_are_skipped_and_revenue_is_positive(tmp_path):
    def row(page, y, label, *amounts):
        page.insert_text((36, y), label, fontsize=8)
        for right, text in zip((330, 410, 490), amounts):
            page.insert_text((right - pymupdf.get_text_length(text, fontsize=8), y), text, fontsize=8)

    book = pymupdf.open()
    for number in range(10):
        page = book.new_page()
        row(page, 40, f"12/14/2017 12:44 |OSSINING |P {number + 1}")
        row(page, 52, "DFERREIRA |NEXT YEAR BUDGET COMPARISON REPORT |bgnyrpts")
        row(page, 64, "PROJECTION: 20183 2018 TOWN OF OSSINING BUDGET")
        row(page, 76, "ACCOUNTS FOR:", "2017", "2018", "2018")
        row(page, 88, "TOWN GENERAL FUND", "ORIG BUD", "RECOMMEND", "ADOPTED")
        row(page, 100, "_" * 90)
        sign, account, name = ("-", f"100010 {1001 + number}", "TAX") if number < 2 else ("", f"100{1000 + number * 10} 100", "REGULAR")
        row(page, 112, f"{account} {name}", *[f"{sign}{x}.00 ____" if x == 9 else f"{sign}{x}.00" for x in (5, 7, 8)])
        row(page, 124, f"TOTAL {name}", *[f"{sign}{x}.00" for x in (5, 7, 8)])
    path = tmp_path / "book.pdf"
    book.save(path)
    budget = town_of_ossining.read(path, "2018")
    assert budget.problems() == []
    assert [(x.side, x.fund, x.amount) for x in budget.lines] == [("revenue", "100", 8)] * 2 + [("expense", "100", 8)] * 8
