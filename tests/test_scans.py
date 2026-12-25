import shutil

import pymupdf
import pytest
from test_municipal import BOOK, _row, book

from westchester_budgets import municipal_pdf as m
from westchester_budgets import scans

needs_tesseract = pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract is not installed")


def scan_of(path, out, dpi=200):
    """The same book as pictures of its pages, without text."""
    with pymupdf.open(path) as doc, pymupdf.open() as pictures:
        for page in doc:
            pictures.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, pixmap=page.get_pixmap(dpi=dpi))
        pictures.save(out)
    return out


def row(*words):
    return [(x, x + 6 * len(text), text) for x, text in words]


def texts(words):
    return [w[2] for w in words]


@needs_tesseract
def test_a_scanned_book_reads_like_the_original(tmp_path):
    scan = scan_of(book(tmp_path / "a.pdf", BOOK), tmp_path / "2027.pdf")
    assert m.read(scan, "2027") is None
    copies = scans.with_text([scan], tmp_path / "scans")
    budget = m.read(copies[scan], "2027")
    assert budget.scanned and budget.problems() == []
    assert [x.amount for x in budget.lines if x.amount] == [2000, 1500]


def test_books_with_text_are_not_treated_as_scans(tmp_path):
    assert scans.with_text([book(tmp_path / "a.pdf", BOOK, pages=1)], tmp_path / "scans") == {}


def test_ruled_lines_are_wiped_and_letters_kept():
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=100)
    page.insert_text((20, 40), "$1,234.00")
    before = page.get_pixmap(dpi=300, colorspace="gray")
    page.draw_line((10, 44), (290, 45), width=0.7)
    after = page.get_pixmap(dpi=300, colorspace="gray")
    dark = lambda samples: sum(level < 100 for level in samples)
    assert dark(after.samples) > dark(before.samples) + 1000
    header = len(b"P5 %d %d 255\n" % (after.width, after.height))
    assert dark(scans._without_rules(after)[header:]) == pytest.approx(dark(before.samples), rel=0.05)


def test_marks_around_amounts_are_removed_but_no_digit_changes():
    clean = lambda *words: texts(m._clean_scan(row(*words)))
    assert clean((10, "Supplies"), (200, "_1,500.00_")) == ["Supplies", "1,500.00"]
    assert clean((10, "Supplies"), (200, "1.500.00")) == ["Supplies", "1,500.00"]
    assert clean((10, "Fees"), (200, "__$33,125.00__—*$35,125.00_")) == ["Fees", "$33,125.00", "$35,125.00"]


def _lines(*codes):
    return [m.Line(1, "A", code, "100", "Pay", m.Decimal(5), "", "expense") for code in codes]


def test_a_department_code_out_of_order_is_a_problem_in_a_scan():
    budget = m.MunicipalBudget("x", "2027", _lines("9030", "9031", "8040", "9060"), scanned=True)
    assert [x.function for x in budget.misread_codes()] == ["8040"]
    budget.lines[2] = m.Line(1, "B", "9040", "100", "Pay", m.Decimal(5), "", "expense")
    assert [x.fund for x in budget.misread_codes()] == ["B"]
    budget.scanned = False
    assert budget.misread_codes() == []


def test_a_second_reading_that_loses_lines_is_refused(tmp_path, monkeypatch):
    path = book(tmp_path / "a.pdf", BOOK)
    copy = tmp_path / "copy.pdf"
    shutil.copy(path, copy)
    with pymupdf.open() as blank:
        blank.new_page()
        empty = blank.tobytes()
    monkeypatch.setattr(scans, "_read_page", lambda job, dpi, wipe: empty)

    def check(data):
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            lines = doc[0].get_text().count("A1")
        return (["does not add up"] if lines else []), lines

    scans.second_look(path, copy, lambda data: {1}, check)
    with pymupdf.open(copy) as doc:
        assert "A1010" in doc[0].get_text()
    assert scans.looked_twice(copy)


@pytest.mark.parametrize("read, meant", [
    ("‘Telephone", "Telephone"), ("—s_ Office Exp. and Adv.", "Office Exp. and Adv."), ("_—sReent", "Reent"),
    ("Tax Lien Advertising __f", "Tax Lien Advertising"), ("Printing; T&E", "Printing; T&E"), ("Supplies", "Supplies"),
    ("s— Plantings", "Plantings"), ("S—_ New Flycar", "New Flycar"), ("~—S—_ New Flycar", "New Flycar"), ("Worker's'‘Compensation", "Worker's' Compensation")])
def test_descriptions_lose_the_marks_of_a_scan(read, meant):
    assert m.clean_description(read) == meant


@pytest.mark.parametrize("read, meant", [
    ("AS5010.404", "A5010.404"), ("AS010.404", "A5010.404"), ("A1010.427,", "A1010.427"), ("A1330.102___—_", "A1330.102"),
    ("—_A1650-03", "A1650-03"), ("ASSESSOR", "ASSESSOR"),
])
def test_account_codes_lose_the_marks_of_a_scan(read, meant):
    assert texts(m._clean_scan(row((10, read), (90, "Supplies"), (200, "1,500")))) == [meant, "Supplies", "1,500"]


def test_an_object_code_on_its_own_line_keeps_its_point():
    assert texts(m._clean_scan(row((40, ".416"), (90, "Disposal"), (200, "62,500")))) == [".416", "Disposal", "62,500"]


def test_a_code_run_together_with_its_name_is_split():
    assert texts(m._clean_scan(row((10, "A2771DIAL-A-RIDE"), (200, "1,500")))) == ["A2771", "DIAL-A-RIDE", "1,500"]


def test_a_code_misread_under_its_own_heading_is_mended():
    rows = [row((10, code), (90, "X")) for code in ("A9030", "A5030.802", "A5142", "45142.404", "L9000", "19010.801", "A5010")]
    assert [r[0][2] for r in m._mend_codes(rows)] == ["A9030", "A9030.802", "A5142", "A5142.404", "L9000", "L9010.801", "A5010"]


def test_a_fund_misread_once_takes_that_of_its_own_account():
    codes = ("0011355", "0041355", "0011355", "0011355", "0107280")
    assert [r[0][2] for r in m._mend_codes([row((10, c), (90, "60100")) for c in codes])] == ["0011355"] * 4 + ["0107280"]


def test_words_that_already_stand_level_are_not_tilted():
    level = [(100 + 12.5 * line, 60 + 70 * place, 90 + 70 * place, "1,000") for line in range(20) for place in range(9)]
    assert m._straighten(level) == level
    tilted = [(y + 0.006 * x0, x0, *rest) for y, x0, *rest in level]
    assert all(abs(a[0] - b[0]) < 0.8 for a, b in zip(m._straighten(tilted), level))


def test_headings_match_despite_specks():
    one = row((300, "Adopted"), (400, "Tentative"))
    assert m._same_heading(one, [(300, 342, "Adopted"), (390, 454, "=—iTentative")])
    assert not m._same_heading(one, row((300, "Adopted"), (420, "Tentative")))


def test_the_last_column_is_used_only_when_the_others_name_their_years():
    def page(*heads):
        return [row((10, "CODE"), *zip((300, 400, 500), heads)),
                *(row((10, "SUPPLIES"), (200, f"A1410-0{n}"), (320, "1,000"), (420, "2,000"), (520, "3,000")) for n in range(1, 6))]
    code = m.re.compile(next(s.code for s in m.STYLES if s.name == "name-first"))
    find = lambda rows, last: m.adopted_column(rows, m.year_pattern("2025-26"), code, last=last)
    assert find(page("23/24", "24/25", "siete"), False) is None
    left, right, *_ = find(page("23/24", "24/25", "siete"), True)
    assert left < 550 <= right
    assert find(page("23/24", "bei", "siete"), True) is None
