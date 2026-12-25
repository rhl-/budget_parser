from westchester_budgets import municipal_pdf
from westchester_budgets.books import katonah_lewisboro_union_free_school_district as katonah

EDGES = (500, 560, 620, 680, 740)


def row(prose, table, *figures, start=300):
    """Prose on the left, words of the table from `start` on, and the figures under the years."""
    out, x = [], start - 6 * len(prose) - 3
    for t in prose.split():
        out.append((x, x + 5 * len(t), t))
        x += 5 * len(t) + 5
    x = start
    for t in table.split():
        out.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 4
    return out + [(e - 5 * len(t), e, t) for e, t in zip(EDGES, figures) if t is not None]


YEARS = row("", "", "2022-2023", "2023-2024", "2024-2025", "2025-26")
PAGE = [
    YEARS,
    row("Funds in the 1345-400 budget code", "TOTAL", "9,999", "9,999", "9,999", "9,999", "0"),
    row("bids for the", "1345-160-10 CLERK", "100", "110", "120", "130", "10"),
    row("", "- Overtime", "1", "2", "3", "4", "1", start=330),
    row("", "TOTAL", "101", "112", "123", "134", "11"),
    row("", "PURCHASING", "101", "112", "123", "134", "11"),
    row("see 1345-430-10", "1345-430-10 TRAVEL", "-", "28", "50", "40", "(10)"),
]


def lines(*pages):
    return {year: [(x.code, x.description, int(x.amount)) for x in b.lines] for year, b in (katonah.actuals([pages], "") | katonah.read([pages], "")).items()}


def test_accounts_are_read_beside_the_prose():
    got = lines(PAGE)
    assert list(got) == ["2022-23", "2023-24", "2024-25", "2025-26"]
    assert got["2025-26"] == [("1345-160-10", "CLERK", 130), ("1345-160-10", "- Overtime", 4), ("1345-430-10", "TRAVEL", 40)]
    assert list(katonah.read([[PAGE]], "2025-26")) == ["2024-25", "2025-26"]


def test_a_page_printed_twice_counts_once():
    assert lines(PAGE, PAGE) == lines(PAGE)


def test_years_centered_over_the_amounts():
    centered = [(x0 - 32, x1 - 32, t) for x0, x1, t in YEARS]
    assert lines([centered, *PAGE[1:]]) == lines(PAGE)


def test_one_line_for_several_accounts():
    figures = ("1", "2", "3", "4", "1")
    page = [YEARS, row("", "1620 & 1621 & 1622 -200-10 EQUIPMENT", *figures), row("", "2110-112, 2110-120 & 2110-125-13", *figures),
            row("learning", "", start=290), row("", "SALARIES: GR K-5 TEACHER", start=330), row("", "1310-402&417 COPIERS", *figures)]
    assert [x[:2] for x in lines(page)["2025-26"]] == [("1620&1621&1622-200-10", "EQUIPMENT"),
                                                      ("2110-112, 2110-120 & 2110-125-13", "SALARIES: GR K-5 TEACHER"), ("1310-402&417", "COPIERS")]


def test_amounts_printed_a_little_above_their_account():
    page = [YEARS, row("", "9730-600-10 PRINCIPAL", None, None, None, "750", "750"), row("", "", None, None, None, "163", "163"), row("", "9730-700-10 INTEREST")]
    assert lines(page)["2025-26"] == [("9730-600-10", "PRINCIPAL", 750), ("9730-700-10", "INTEREST", 163)]


def test_a_function_without_a_page_comes_from_the_summary():
    summary = [YEARS, row("1. 1345 PURCHASING", "", "101", "140", "173", "174", "1", start=200), row("3. 7140 RECREATION", "", "0", "13", "26", "26", "0", start=200),
               row("4. 9000 BENEFITS", "", "5", "5", "5", "5", "0", start=200)]
    assert lines(summary, PAGE)["2025-26"][-1] == ("7140", "RECREATION", 26)
    assert len(lines(summary, PAGE)["2025-26"]) == 4


class Page:
    """A page whose font, like some of Arial's, says only the numbers of its letters."""
    def __init__(self, text, font="ArialMT"):
        self.text, self.font = "".join(chr(ord(c) - 29) for c in text), font

    def get_text(self, kind="text", flags=0):
        if kind == "words":
            return "as it is"
        chars = [{"bbox": (5 * i, 0, 5 * i + 5, 9), "c": c} for i, c in enumerate(self.text)]
        return self.text if kind == "text" else {"blocks": [{"lines": [{"spans": [{"font": self.font, "chars": chars}]}]}]}


def test_letters_given_only_by_their_number_in_the_font():
    assert municipal_pdf._words(Page("AID 1,250")) == [(0, 0, 15, 9, "AID"), (20, 0, 45, 9, "1,250")]
    assert municipal_pdf._words(Page("AID 1,250", "T3")) == "as it is"  # a font of the file's own can have any order
