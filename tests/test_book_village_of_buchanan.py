"""The Village of Buchanan's reader, on small made-up books."""
from decimal import Decimal

import pymupdf

from westchester_budgets.books import village_of_buchanan as buchanan
from westchester_budgets.municipal_pdf import Line, Total

HEADING = [("Page 02 of 17", "EXPENDED", "CURRENT", "BUDGET", "FINAL"), ("", "PREVIOUS", "BUDGET AS", "OFFICER", "BUDGET"),
           ("", "YEAR", "MODIFIED", "RECOMMENDS", "ADOPTED"), ("", "2012 - 2013", "2013-2014", "2014-2015", "2014-2015")]


def same(label, adopted):
    return (label, "1", "2", "3", adopted)


def write(path, pages, edges=(320, 390, 460, 530)):
    """A book whose rows are a name and the amounts, which end at the given places."""
    book = pymupdf.open()
    for rows in pages:
        page = book.new_page()
        for y, (label, *amounts) in enumerate(rows):
            page.insert_text((36, 40 + 14 * y), label, fontsize=8)
            for right, text in zip(edges, amounts):
                page.insert_text((right - pymupdf.get_text_length(text, fontsize=8), 40 + 14 * y), text, fontsize=8)
    book.save(path)
    return path


def older(path, transfer="0", total="90"):
    return write(path, [
        [("SUMMARY OF BUDGET BY FUNDS 2014 - 2015",), ("APPROPRIATIONS", "$ 140.00", "$90.00", "$50.00"),
         ("THAN REAL PROPERTY TAXES", "$ 80.00", "$30.00", "$50.00"), ("PROPERTY TAX LEVY", "$ 60.00", "$60.00", "$0.00")],
        [*HEADING, ("Board of Trustees",), same("1010.100     PER SER-REG", "70"), same("1010.460     OTHER EXP", "20"), same("--TOTAL--", "90"),
         ("9961.900",), same("9950.900     CAPITAL FUND", transfer), same("TOTAL GENERAL FUND", total)],
        [("SCHEDULE 2-A",), ("ESTIMATED REVENUES OTHER THAN",), *HEADING, same("1081   PILOT PAYMENT", "30"), same("---TOTAL---", "$30.00")],
        [("A P P R O P R I A T I O N S - W A T E R  F U N D",), *HEADING, same("8320.460     Purchase", "50"), same("--TOTAL WATER FUND", "50")],
        [("ESTIMATED REVENUES-WATER FUND",), *HEADING, same("F.2140     METRD SALES", "50"), same("--TOTAL", "50")],
        [("SALARIES AND WAGES ALL FUNDS",), same("1010.100     TRUSTEE", "5000")],
    ])


def test_older_book_takes_the_property_tax_from_its_summary(tmp_path):
    budget = buchanan.read(older(tmp_path / "book.pdf"), "2014-15")
    assert budget.problems() == [] and budget.remarks == []
    assert [(x.fund, x.side, x.function, x.object, x.amount) for x in budget.lines] == [
        ("A", "expense", "1010", "100", 70), ("A", "expense", "1010", "460", 20), ("A", "expense", "9950", "900", 0),
        ("A", "revenue", "1081", "", 30), ("F", "expense", "8320", "460", 50), ("F", "revenue", "2140", "", 50), ("A", "revenue", "1001", "", 60)]
    assert budget.names["1010"] == "Board of Trustees"


def test_a_transfer_that_the_summary_leaves_out_is_told_to_the_reader(tmp_path):
    budget = buchanan.read(older(tmp_path / "book.pdf", "15", "105"), "2014-15")
    assert budget.problems() == []
    assert len(budget.remarks) == 1 and "$105" in budget.remarks[0] and "$90" in budget.remarks[0]


def test_spending_that_no_total_explains_is_a_problem(tmp_path):
    budget = buchanan.read(older(tmp_path / "book.pdf", "15"), "2014-15")
    assert any("spending in the summary by funds" in p for p in budget.problems())


def row(code, *rest):
    return [(20 * i, 20 * i + 15, word) for i, word in enumerate((code, *rest))]


def test_scanned_account_codes_are_mended_from_the_codes_around_them():
    rows = [row(c, "OTHER") for c in ("1325.100", "41325.410", "325,440", "1325460", "777.100")] + [row("1325", "200", "EQUIPMENT")]
    buchanan.mend_codes(rows, {"1110"})
    assert [r[0][2] for r in rows] == ["1325.100", "1325.410", "1325.440", "1325.460", "777.100", "1325.200"]


def stack_of(*amounts):
    return [(Decimal(a), [Line(1, "A", "5110", "440", "", Decimal(a), "", "expense")]) for a in amounts]


def test_a_misread_1_is_put_right_only_when_the_total_proves_it():
    stack = stack_of(413000, 6000)
    assert buchanan.mend_amounts(stack, Total(1, "TOTAL", Decimal(19000)), {}) == 1
    assert stack[0][0] == 19000 and stack[0][1][0].amount == 13000
    assert not buchanan.mend_amounts(stack_of(43000, 43000), Total(1, "TOTAL", Decimal(56000)), {})  # either of the two
    assert not buchanan.mend_amounts(stack_of(43000, 6000), Total(1, "TOTAL", Decimal(20000)), {})


def test_two_misread_amounts_need_the_column_beside_them():
    stack, total = stack_of(74500, 71500, 2000), Total(1, "TOTAL", Decimal(5000))
    assert not buchanan.mend_amounts(stack, total, {})
    assert buchanan.mend_amounts(stack, total, {id(group[0]): Decimal(1500) for _, group in stack}) == 2


NEWER = [("VILLAGE OF BUCHANAN 2022-2023 BUDGET",), ("", "Actual", "Tentative", "Adopted"), ("", "Actual", "Budget", "Budget"), ("", "2018/2019", "2022/2023", "2022/2023")]
UNNAMED = [("", "Actual", "Tentative", "Budget"), ("", "Actual", "Budget", "Adopted"), ("", "2018/2019", "2020/2021", "Budget")]


def test_newer_book_with_a_page_without_its_year_and_a_wrong_letter(tmp_path):
    many = [(f"A1010.{n}   Supplies", "1", "2", "5") for n in range(100, 125)]
    pages = [[*NEWER, *many, ("TOTAL TRUSTEES", "1", "2", "125")], [*UNNAMED, *[(a.replace("A1010", "A1640"), *b) for a, *b in many], ("TOTAL GARAGE", "1", "2", "125")],
             [*NEWER, ("W8320.400   Purchase", "1", "2", "30"), ("A9901.900   General Fund", "1", "2", "20"), ("TOTAL WATER FUND", "1", "2", "50")],
             *[[*NEWER, *[(f"W8320.4{n}   Other", "0", "0", "0") for n in range(10, 15)]]] * 2]
    budget = buchanan.read(write(tmp_path / "book.pdf", pages, (320, 420, 520)), "2022-23")
    assert budget.problems() == [] and not budget.skipped
    assert sum(x.amount for x in budget.lines if x.fund == "A") == 250
    assert [(x.fund, x.amount) for x in budget.lines if x.function == "9901"] == [("W", 20)]


def test_an_adopted_column_of_zeros_is_told(tmp_path):
    lines = [same(f"1010.{n}     OTHER EXP", "0") for n in range(100, 140)]
    pages = [[("SUMMARY OF BUDGET BY FUNDS 2014 - 2015",), ("APPROPRIATIONS", "$ 140.00", "$90.00", "$50.00")], *[[*HEADING, *lines]] * 2]
    budget = buchanan.read(write(tmp_path / "book.pdf", pages), "2014-15")
    assert budget.lines == [] and budget.problems() == [f"page 1: unread row: {buchanan.EMPTY}"]


def test_an_object_misread_the_same_way_is_known_by_its_name():
    def line(number, name):
        return Line(1, "A", "1110", number, name, Decimal(1), "", "expense")

    lines = [line("410", "INSURANCE") for _ in range(3)] + [line("440", "INSURANCE"), line("", "4740 INSURANCE"), line("440", "SUPPLIES"), line("460", "INSURANCE")]
    buchanan.mend_objects(lines)
    assert [x.object for x in lines[3:]] == ["410", "410", "440", "460"]
