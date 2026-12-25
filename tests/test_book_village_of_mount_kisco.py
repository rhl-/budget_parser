import numpy as np
import pymupdf

from westchester_budgets import municipal_pdf
from westchester_budgets.books import village_of_mount_kisco as kisco


def ink(*lines, gap=None):
    """A page of a scan, 8 point Helvetica. Each line is (x, y, text); gap wipes out one row of dots, as a scanner can."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=100)
        for x, y, text in lines:
            page.insert_text((x, y), text, fontsize=8, fontname="helv")
        out = kisco._ink(page.get_pixmap(dpi=kisco.DPI, colorspace="gray")).copy()
    if gap:
        out[gap] = False
    return out


def read(picture):
    out = []
    for group in kisco.figures(picture):
        found = kisco.nearest(np.stack([kisco._model(b, picture) for b in group]), kisco._printed_digits())
        out.append(kisco.punctuate(kisco.agreed(found, ""), kisco._middles(group)))
    return out


def test_amounts_and_account_codes_are_read_from_their_picture():
    lines = [(20, 20, "001.1230.0151"), (20, 40, "14,567.89"), (120, 40, "(2,300.00)"), (220, 40, "0.00")]
    assert sorted(read(ink(*lines))) == sorted(text for _, _, text in lines)


def test_digits_cut_in_two_by_the_scanner_are_whole_again():
    picture = ink((20, 40, "14,567.89"))
    rows = np.nonzero(picture.any(axis=1))[0]
    assert read(ink((20, 40, "14,567.89"), gap=rows[0] + 7)) == ["14,567.89"]


def test_points_and_commas_come_from_the_distances():
    assert kisco.punctuate("123456", [0, 18, 30, 42, 60, 72]) == "1,234.56"
    assert kisco.punctuate("00112300100", [0, 12, 24, 42, 54, 66, 78, 96, 108, 120, 132]) == "001.1230.0100"
    assert kisco.punctuate("2018", [0, 12, 24, 36]) == "2018"


def test_a_doubtful_digit_follows_the_text_recognition_only_between_the_two_nearest():
    found = [("1", 0.1, ")", 0.3), ("6", 0.2, "8", 0.01), ("0", 0.2, "9", 0.05)]
    assert kisco.agreed(found, "180") == "180"
    assert kisco.agreed(found, "150") == "160"
    assert kisco.agreed(found, "489") == "180"  # its other digits were clear
    assert kisco.agreed(found, "1,80") == "180" and kisco.agreed(found, "18") == "160"
    assert kisco.agreed([("4", 0.4, "1", 0.0), *found], "") == "?160"


def test_dirt_goes_and_the_rest_of_the_recognized_words_stay():
    amounts = [(x, 60, x + 30, 66, "1,500.00") for x in range(200, 680, 60)]
    again = [(620, 10, 636, 16, "2018"), (35, 50, 80, 56, "001.1230.0100"), *amounts]
    words = [(620, 9, 636, 17, "2048"), (35, 49, 80, 57, "004.1230.0100"), (35, 59, 80, 67, "SUPPLIES"), (85, 59, 90, 67, "&"), (300, 70, 330, 78, "eee"),
             (20, 59, 25, 67, "7"), (560, 59, 590, 67, "4,500.00"), (35, 40, 50, 48, "Dept"), (55, 40, 70, 48, "1230"), (200, 40, 300, 48, "MANAGER"), (787, 59, 790, 67, "E")]
    texts = [w[4] for w in kisco.merged(words, again)]
    assert sorted(texts) == sorted(["ADOPT", "SUPPLIES", "&", "Dept", "1230", "MANAGER", "2018", "001.1230.0100", *["1,500.00"] * 8])


def test_a_page_that_lies_at_an_angle_is_put_straight():
    figures = [(200, 60, 230, 66, "1.00"), (400, 62, 430, 68, "2.00"), (600, 64, 630, 70, "3.00")]
    moved = kisco.straightened(figures, [(0, 58, 50, 64, "SUPPLIES")])
    assert {round(w[1], 6) for w in moved} == {58}


def test_a_shape_is_the_letter_it_looks_like():
    assert kisco.letter(b"1 0 .06836 0 .21289 .71582 d1\n.06836 0 .14453 .71582 re\nf\n") in "Il"
    assert kisco.letter(b"1 0 .03 .21 .3 .3 d1\n.045 .234 .243 .075 re\nf\n") == "-"
    assert kisco.letter(b"1 0 0 0 0 0 d1\n") == " "


def test_letters_become_words():
    letters = [("V", 0, 10), ("l", 5.3, 10), ("L", 7.5, 10), (" ", 12, 10), ("1", 14.2, 10), ("0", 40, 10), ("2", 40, 20)]
    assert [w[2] for w in kisco.words(letters, 8)] == ["VIL", "1", "0", "2"]


def test_a_total_a_hair_to_the_right_of_its_lines_is_read(tmp_path):
    doc = pymupdf.open()
    for n in range(5):
        page = doc.new_page()

        def row(y, label, *amounts, shift=0.0):
            page.insert_text((40, y), label, fontsize=8)
            for x, text in zip((260, 340, 420, 500), amounts):
                page.insert_text((x + shift - pymupdf.get_text_length(text, fontsize=8), y), text, fontsize=8)

        row(30, "BUD4050 1.0 Account Table: 001 Budget Prep")
        row(60, "", "2022", "2023", "2024", "2024")
        row(70, "", "Actual", "Budget", "MANAGER", "ADOPT")
        if n:
            row(90, f"Total Dept {n}000", "1.00", "2.00", "300.00", "300.00", shift=0.3)
        row(110, f"001.{n + 1}000.0100 PAY", "1.00", "2.00", "100.00", "100.00")
        row(130, f"001.{n + 1}000.0200 SUPPLIES", "1.00", "2.00", "200.00", "200.00")
    doc.save(tmp_path / "book.pdf")
    budget = municipal_pdf.read(tmp_path / "book.pdf", "2023-24")
    assert not budget.unread and len(budget.lines) == 10
    assert [(t.amount, t.matches) for t in budget.totals] == [(300, True)] * 4


def test_letters_without_names_on_a_turned_page_make_whole_words():
    class Page:
        def get_text(self, kind="text", flags=0):
            text = "AID 1,250"  # each letter stands above the one before
            letters = [{"bbox": (10, 100 - 5 * i, 19, 105 - 5 * i), "c": chr(ord(c) - 29)} for i, c in enumerate(text)]
            return {"text": "".join(x["c"] for x in letters), "rawdict": {"blocks": [{"lines": [{"spans": [{"font": "ArialMT", "chars": letters}]}]}]}}[kind]

    assert municipal_pdf._words(Page()) == [(10, 90, 19, 105, "AID"), (10, 60, 19, 85, "1,250")]


def test_a_book_without_a_copy_goes_to_the_shared_reader(tmp_path):
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(tmp_path / "book.pdf")
    assert kisco.read(tmp_path / "book.pdf", "2023-24", None) is None
