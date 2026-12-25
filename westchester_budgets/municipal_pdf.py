"""Read adopted city, town and village budgets, whatever columns they print.

These books share no template, but they share habits: one account code per line,
amounts aligned on their right edge under a heading, and totals below the lines
they add up. So nothing here is a fixed position:

* the adopted column is the one whose own heading names the budget year and
  calls it adopted or final;
* every printed total must equal the lines above it. A budget whose lines are
  not all covered by a matching total is not verified.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf

from . import scans

OTHER_REVENUE = "Fines, interest, rent and other"
GENERAL_FUNDS = ("A", "001", "010", "A1", "101", "100")


def general_fund(funds) -> str | None:
    """The code of the general fund among a book's funds. Where 001 is the general fund, 010 is another fund."""
    present = set(funds)
    return next((f for f in GENERAL_FUNDS if f in present), None)


MOST_PAGES_AGAIN = 25  # a scan with more bad pages than this is too poor, or in a layout not known
CENTS = Decimal("0.05")  # the same for books that print cents
ROUNDING = 2  # dollars a printed total may miss its lines by; reported, not hidden
AMOUNT = re.compile(r"^(-?)\$?(\(?)(-?)\$?([1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d*)(\.\d\d)?(\)?)$")
FILLER = re.compile(r"^(\$|#N/A|\*+|%|[\d,.()-]+%|#DIV/0!|#VALUE!)$")
STAGE = re.compile(r"\b(adopt|dopted|adpt|adopted|final|budget)\b", re.I)
OTHER_STAGE = re.compile(
    r"actual|revised|request|tentative|recommend|propos|manager|prelim|amended|adjusted|"
    r"original|projected|ytd|to date|varian|change|incr|decr|delta|%|\bvs\b|\bvar\b", re.I)
FURNITURE = re.compile(r"Prepared|Fiscal Year:|Alt\. Sort|Report Date|FYE |FINAL BUDGET -|^VILLAGE OF [A-Z ]+ 20\d\d-20\d\d BUDGET$", re.I)
DEPARTMENT = re.compile(r"^(?:Dept |[A-Z]{1,2} ?)(?P<function>\d{4})(?: -)? (?P<name>[A-Z].*)$")
TOTAL = re.compile(r"\btotals?\b", re.I)
COLUMN_NAME = re.compile(r"\b(?:actuals?|budget|adopted|revised|original)\b", re.I)
FLAGS = re.compile(r"^([a-z]{1,2} )+(?=[A-Z])")  # small letters some books print beside the account code
MARK = re.compile(r"\b\d{4}\.\d{3} ([RE])\b")  # revenue or expense, after the account code
SIDE_TOTAL = re.compile(r"\b(Revenue|Expense) Total\b")
PRELIMINARY = re.compile(r"\bpreliminary\b", re.I)
ANY_YEAR = re.compile("")
ADOPTED = re.compile(r"\badopted\b", re.I)
SIDE = re.compile(r"(REVENUES?|EXPENDITURES?|APPROPRIATIONS?)$")  # a heading of its own, in the middle of a page


@dataclass(frozen=True)
class Style:
    name: str
    sign: str  # text that identifies the style, on any page
    code: str  # account code; groups fund, function and (optional) object
    skip_page: str = r"(?!)"  # pages that repeat lines in another arrangement
    skip_row: str = r"(?!)"  # rows that repeat lines printed elsewhere
    noise: str = r"(?!)"  # words to drop before reading a row
    wraps: bool = False  # amounts can print a row, or a page, below their account code
    uncoded: str = r"(?!)"  # lines printed with no account code
    inherit: str = r"(?!)"  # an object, such as ".110 Stipend", that belongs to the account code printed above it
    adopted: str = r"(?!)"  # the heading of the adopted column on pages where it does not name the budget year; it stands where it did on the page before
    called: str = ""  # what stands over the adopted column beside its year, where that is not "adopted", "final" or "budget" alone


STYLES = (
    Style("kvs", r"BUD40\d\d", r"\b(?P<fund>[A-Z]{1,3}\d?|\d{3})\.(?P<function>\d{4})\.(?P<object>\d{4}(?:\.\d{4})?)\b",
          noise=r"^[0A]{3,4}(\.[0A]{3,4}){2,}$", skip_page=r"Account Table: 100'S", wraps=True),
    Style("munis", r"\bORG\s+OBJ\s+PROJ\b", r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{3,4}[A-Z]?) (?P<object>\d{3,6})\b", inherit=r"(?P<object>\d{3}) (?=[A-Z])"),
    Style("long-numbers", r"\b\d{3}-\d{4}-\d{6}-\d{4}-\d\d\b", r"^(?P<fund>\d{3})-(?P<function>\d{4})-(?P<object>\d{6})\d?-\d{4}-\d\d\b"),  # one book prints a digit too many
    Style("grouped-objects", r"\b[A-Z]\d{4} \.\d ", r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{4})(?: ?\.(?P<object>\d{1,3}))?\b",
          inherit=r"\.(?P<object>\d{3}) "),
    Style("long-objects", r"\b[A-Z]{1,2}\d{4}\.(\d[\dA-Z]{3}|\d{3}[A-Z]) ", r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{4})\.(?P<object>\d[\dA-Z]{3}|\d{3}[A-Z]?)\b",
          uncoded=r"^Fund Balance Allocation"),
    Style("name-first", r"[A-Za-z)] [A-Z]\d{4}-\d\d [\d-]", r"\b(?P<fund>[A-Z]{1,2})(?P<function>\d{4})\d?-(?P<object>\d{2,3})\b"),
    Style("dashed", r"\b[A-Z]\d?-\d{4}-\d{4}-\d{3}-\d\d\b", r"^(?P<fund>[A-Z]\d?)-(?P<function>\d{4})-(?P<object>\d{4})(?:-\d{3}-\d\d)?\b"),
    Style("org-object", r"\b0\d{6} [4-6]\d{4} ", r"^(?P<fund>\d{3})(?P<function>\d{4}) (?P<object>\d{5})\b"),
    Style("org-numbers", r"TOTAL ORG [A-Z]\d{4}", r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{4}) (?P<object>\d{3})\b"),
    Style("hyphens", r"\b\d{3}-\d{4}-\d{3} [A-Z]", r"^(?P<fund>\d{3})-(?P<function>\d{4})-(?P<object>\d{3})[_.,]*(?![\d-])",
          uncoded=r"^(?!Total).*(Reserve\b|Fund Balance-|Designated)"),
    Style("numbered-funds", r"\b0\d\d\.\d{4}\.\d{3}\b", r"\b(?P<fund>\d{3})\.(?P<function>\d{4})\.(?P<object>\d{3}|xxx)\b"),
    Style("dotted-objects", r"\b[A-Z]{1,2}\d{4} \.\d{3}\b",
          r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{4})(?: ?\.(?P<object>\d{3}))?\b", inherit=r"\.(?P<object>\d{3}) "),
    Style("lettered-funds", r"\b[A-Z]{1,2} ?\d{4}\.\d{3}\b",
          r"^(?:sal )?(?P<fund>[A-Z]{1,2})[ .]?(?P<function>\d{4})(?: ?\.(?P<object>\d{1,4}))?\b",
          skip_page=r"SALAR(Y|IES) (SCHEDULE|DETAIL)|PERSONNEL SCHEDULE",
          uncoded=r"^Provision for Uncollected",
          skip_row=r"^Total$|Included in Employee Benefits"),
)


def parse_amount(text: str) -> Decimal | None:
    if text in ("-", "$-", "$0"):
        return Decimal(0)
    m = AMOUNT.match(text)
    if not m or bool(m[2]) != bool(m[6]):
        return None
    value = Decimal(m[4].replace(",", "") + (m[5] or ""))
    return -value if m[1] or m[2] or m[3] else value


@dataclass
class Line:
    page: int
    fund: str
    function: str
    object: str
    description: str
    amount: Decimal
    heading: str
    side: str = ""
    group: str = ""  # what the line pays for, where the reader knows it
    file: str = ""  # the file it is from, where a year's budget is spread over several


@dataclass
class Total:
    page: int
    label: str
    amount: Decimal
    matches: bool = False
    after: Line | None = None  # for one that does not match, the last line above it
    lines: list[Line] = field(default_factory=list)  # for one that matches, the lines it adds up
    off_by: Decimal = Decimal(0)  # rounding in the book: its total less its lines


@dataclass
class MunicipalBudget:
    style: str
    year: str
    lines: list[Line] = field(default_factory=list)
    totals: list[Total] = field(default_factory=list)
    unread: list[tuple[int, str]] = field(default_factory=list)
    blank: list[tuple[int, str]] = field(default_factory=list)  # accounts printed with no amounts
    uncovered: list[Line] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)  # pages with accounts but no adopted column
    tentative: int = 0  # pages with accounts whose footer still calls the budget tentative
    preliminary: int = 0  # pages whose adopted amounts are headed "Preliminary"
    repeated: list[Total] = field(default_factory=list)  # totals whose lines the book prints a second time
    names: dict[str, str] = field(default_factory=dict)  # department names by function code
    scanned: bool = False
    looked_twice: bool = False  # a scan whose odd pages were read again, so an odd code that is left is printed that way
    columns: Counter = field(default_factory=Counter)
    detail: str = ""  # "department" for a book that does not list the accounts of every department
    remarks: list[str] = field(default_factory=list)  # what a reader of the page should know about this book
    earlier: list[MunicipalBudget] = field(default_factory=list)  # budgets of the years before that the book prints too

    def misprints(self) -> list[Total]:
        """Subtotals the book itself has wrong: their lines are part of a later total that does match."""
        return [t for i, t in enumerate(self.totals) if not t.matches and t.after
                and any(u.matches and any(x is t.after for x in u.lines) and any(x.page < t.after.page or x.function != t.after.function for x in u.lines)
                        for u in self.totals[i + 1:])]

    def drop_broken_funds(self) -> dict[str, list[str]]:
        """Leave out a fund other than the general fund that does not add up in the book itself. Returns why, by fund."""
        failed = [t for t in self.totals if not t.matches and not any(t is m for m in self.misprints())]
        unmarked = {x.fund for x in self.lines if not x.side}
        if not unmarked and not self.problems():
            return {}
        broken = {t.after.fund for t in failed if t.after} | {x.fund for x in self.uncovered} | unmarked
        if (self.unread or not broken or general_fund(x.fund for x in self.lines) in broken or any(not t.after or "GRAND" in t.label.upper() for t in failed)):
            return {}
        why = {f: [f"page {t.page}: {t.label}: printed {t.amount:,}" for t in failed if t.after.fund == f]
                  or ["the book does not say which lines are revenue" if f in unmarked else "some lines are in no total"] for f in broken}
        self.lines = [x for x in self.lines if x.fund not in broken]
        self.uncovered = [x for x in self.uncovered if x.fund not in broken]
        self.totals = [t for t in self.totals if not any(t is f for f in failed)]
        return why

    def problems(self) -> list[str]:
        misprints = {id(t) for t in self.misprints()}
        out = [f"page {p}: unread row: {t}" for p, t in self.unread]
        out += [f"page {t.page}: {t.label}: printed {t.amount:,} does not match the lines above it"
                for t in self.totals if not t.matches and id(t) not in misprints]
        out += [f"page {x.page}: {x.fund}{x.function}.{x.object} {x.amount:,} is in no total" for x in self.uncovered]
        departments = {x.function for x in self.lines if x.object and re.fullmatch(r"[1-9]\d{3}", x.function)}
        if len(departments) > 5 and not any(x.side == "expense" for x in self.lines):
            out.append("lists departments, but no line is marked as spending")
        return out + self._printed_twice() + [f"page {x.page}: account code {x.fund}{x.function} is out of order, so it may be misread"
                                              for x in self.misread_codes() if not self.looked_twice]

    def misread_codes(self) -> list[Line]:
        """In a scan, one line whose fund or department code falls out of an order that the lines around it keep.

        Totals prove the amounts, but a misread code would file the money under another department unnoticed.
        """
        if not self.scanned:
            return []
        return [b for a, b, c in zip(self.lines, self.lines[1:], self.lines[2:])
                if (a.fund, a.side) == (c.fund, c.side) and a.function <= c.function
                and (a.fund != b.fund or a.side == b.side and not a.function <= b.function <= c.function)]

    def bad_pages(self) -> set[int]:
        """The pages on which something does not add up."""
        return ({p for p, _ in self.unread} | {x.page for x in self.uncovered}
                | {t.page for t in self.totals if not t.matches or t.off_by} | {x.page for x in self.misread_codes()})

    def _printed_twice(self) -> list[str]:
        """Books that print accounts once by department and again in a salary list would count that pay twice."""
        pages, amounts = {}, {}
        for x in self.lines:
            if x.object and x.amount:
                account = (x.side, x.fund, x.function, x.object)
                pages.setdefault(account, []).append(x.page)
                amounts[account] = amounts.get(account, 0) + abs(x.amount)
        far = [a for a, seen in pages.items() if max(seen) - min(seen) > 1]
        if sum(amounts[a] for a in far) > sum(amounts.values()) / 20:
            return [f"{len(far)} accounts are printed on pages far apart, so they may be counted twice"]
        return []


# Some PDFs map these letters of their font to the wrong characters, so "Adopted" reads "ĚŽƉƚĞĚ", without its A.
MISMAPPED = str.maketrans("ĐŽŵĞŶĚƉƚƌ", "comendptr")


# Other PDFs do not say which letters they show, only the numbers of the letters in the font. Arial numbers them
# in the usual order from 3, the space, so a digit reads as one of these control characters.
UNNAMED_DIGIT = re.compile("[\x13-\x1c]")


def _words(page) -> list[tuple]:
    """(x0, y0, x1, y1, text) of every word."""
    if not UNNAMED_DIGIT.search(page.get_text()):
        return page.get_text("words")
    lines = [line for block in page.get_text("rawdict", flags=pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)["blocks"] for line in block["lines"]]
    spans = [(s["font"], [(c["bbox"], c["c"]) for c in s["chars"]]) for line in lines for s in line["spans"]]
    text = {font: "".join(c for f, chars in spans if f == font for _, c in chars) for font, _ in spans if font.startswith("Arial")}
    unnamed = {font for font, t in text.items() if "\x03" in t and UNNAMED_DIGIT.search(t) and sum(c < " " for c in t) > len(t) / 10}
    if not unnamed:
        return page.get_text("words")
    words = []
    for font, chars in spans:
        words.append(None)
        for box, c in chars:
            if font in unnamed and ord(c) < 98:
                c = "&" if c == " " else chr(ord(c) + 29)  # its number is that of a tab, which arrives as a space
            if c.isspace():
                words.append(None)
            elif words[-1] is None:
                words[-1] = (*box, c)
            else:
                x0, y0, x1, y1, text = words[-1]  # on a turned page the letters follow each other up or down
                words[-1] = (min(x0, box[0]), min(y0, box[1]), max(x1, box[2]), max(y1, box[3]), text + c)
    return [w for w in words if w]


def page_rows(page, most_tilt: int = 25) -> list[list[tuple]]:
    """Words as (x0, x1, text), grouped into printed rows, on turned pages too. A scan is straightened up to most_tilt thousandths."""
    words = []
    for w in _words(page):
        box = pymupdf.Rect(w[:4]) * page.rotation_matrix
        words.append(((box.y0 + box.y1) / 2, box.x0, box.x1, w[4].translate(MISMAPPED)))
    scanned = page.parent.metadata.get("producer") == scans.PRODUCER
    if scanned:
        words = _straighten(words, most_tilt)
    rows, middle = [], None
    for y, x0, x1, text in sorted(words):
        if middle is None or y - middle >= 4:
            rows.append([])
            middle = y
        rows[-1].append((x0, x1, text))
    rows = [sorted(r) for r in rows]
    if not scanned:
        return rows
    money = [text for r in rows for _, _, text in r if CENTS_PRINTED.search(text)]
    if sum("$" in text for text in money) > 0.7 * len(money) and len(money) > 20:
        # Every amount here has a dollar sign, so where one is missing, its first "digit" is the sign, misread.
        rows = [[(x0, x1, MISREAD_SIGN.sub(r"\1$", text)) for x0, x1, text in r] for r in rows]
    if any(HYPHENED.match("".join(w[2] for w in r[:2])) for r in rows):
        # These books print no dollar signs, so what looks like one is a 5.
        rows = [[(x0, x1, re.sub(r"^\$(?=\d)", "5", text)) for x0, x1, text in _join_code(r)] for r in rows]
        # A code at the edge of the page can lose its first digit; the fund of the codes around it gives it back.
        funds = {r[0][2][:3] for r in rows if HYPHENED.match(r[0][2])}
        for r in rows:
            if re.match(r"\d{2}-\d{4}-\d{3}$", code := r[0][2]) and len(whole := [f for f in funds if f[1:] == code[:2]]) == 1:
                r[0] = (*r[0][:2], whole[0] + code[2:])
    return _mend_codes([clean for r in rows if (clean := _clean_scan(r))])


HYPHENED = re.compile(r"\d{3}-\d{4}-?\d{3}")


def _join_code(row: list[tuple]) -> list[tuple]:
    """Puts back together an account code, such as 101-3120-444, that was read as two words."""
    for between in ("", "-"):
        if len(row) > 2 and re.fullmatch(r"\d{3}-\d{4}-\d{3}", code := row[0][2] + between + row[1][2]):
            return [(row[0][0], row[1][1], code), *row[2:]]
    return row


SCANNED_CODE = re.compile(r"([A-Z])(\d)(\d{3})(\.\d{3})?")


def _mend_codes(rows: list[list[tuple]]) -> list[list[tuple]]:
    """A9030 is often read as A5030. Where the code above is A9030, that is what it was. The letters can turn into 4 and 1."""
    above = None
    for row in rows:
        if (m := re.fullmatch(r"([41])(\d{4}\.\d{3})", row[0][2])) and above and above[1] == {"4": "A", "1": "L"}[m[1]]:
            row[0] = (*row[0][:2], above[1] + m[2])
        code = SCANNED_CODE.fullmatch(row[0][2])
        if code and above and code[2] == "5" and above[2] == "9" and (code[1], code[3]) == (above[1], above[3]):
            code = SCANNED_CODE.fullmatch(f"{code[1]}9{code[3]}{code[4] or ''}")
            row[0] = (*row[0][:2], code[0])
        above = code or above
    # 0041355 among the lines of 0011355 is the same account: a page's own fund is the one nearly all its codes have.
    joined = [(r, m) for r in rows if (m := re.fullmatch(r"(\d{3})(\d{4})", r[0][2]))]
    funds = Counter(m[1] for _, m in joined)
    for row, m in joined:
        same = Counter(o[1] for _, o in joined if o[2] == m[2] and o[1] != m[1])
        if funds[m[1]] == 1 and same and (other := same.most_common(1)[0])[1] >= 2:
            row[0] = (*row[0][:2], other[0] + m[2])
    return rows


CENTS_PRINTED = re.compile(r"\d\.\d\d\W?$")
MISREAD_SIGN = re.compile(r"^(\(?)[S589](?=\d[\d,]*\.\d\d\)?$)")


def _straighten(words: list[tuple], most: int = 25) -> list[tuple]:
    """A page can lie at an angle on the scanner. The right tilt is the one that puts the most words at the same height."""
    def tightness(tilt):
        heights = sorted(y - tilt * x0 for y, x0, *_ in words)
        return sum(max(0, 1 - b + a) for a, b in zip(heights, heights[1:]))
    tilt = max(((tightness(n / 1000), -abs(n), n / 1000) for n in range(-most, most + 1)), default=(0, 0, 0))[2] if len(words) > 30 else 0
    return [(y - tilt * x0, x0, *rest) for y, x0, *rest in words]


SPECKS = re.compile(r"^[^A-Za-z0-9$(-]+|[^A-Za-z0-9)%]+$")  # dirt and table rules around a number, read as punctuation
SPLIT = re.compile(r",\d{3}(?:,\d{3})*(?:\.\d\d)?")
GROUPED = re.compile(r"(\$?\d{1,3})((?:[.,]\d{3})+)((?:\.\d\d)?)")


def _apart(row: list[tuple]):
    """Splits words that were run together, such as amounts with a line of dots or a rule between them."""
    if row and (m := re.fullmatch(r"([A-Z]\d{4})_*([A-Z][A-Z-]+)", row[0][2])):  # a code and the name after it
        (x0, x1, text), *rest = row
        middle = x0 + (x1 - x0) * 5 / len(text)
        row = [(x0, middle, m[1]), (middle, x1, m[2]), *rest]
    for x0, x1, text in row:
        amounts = list(WHOLE_AMOUNT.finditer(text))
        if len(amounts) < 2:
            yield x0, x1, text
            continue
        wide = (x1 - x0) / len(text)
        for m in amounts:
            yield x0 + m.start() * wide, x0 + m.end() * wide, m[0]


WHOLE_AMOUNT = re.compile(r"\(?\$\d{1,3}(?:,\d{3})*\.\d\d\)?")


def _clean_scan(row: list[tuple]) -> list[tuple]:
    """Removes the marks that text recognition adds to amounts. It never changes a digit; the totals prove the result."""
    out = []
    for x0, x1, text in _apart(row):
        if not out and text == "-" and len(row) > 4:
            continue  # a speck in the margin
        if text not in ("-", "$", "$-") and not re.search(r"[A-Za-z0-9]", text):
            continue
        if not out and (m := re.fullmatch(r"\W*([A-Za-z]{1,2}\d{4}\.\d\w*?|\d{7})_*", text)):
            text = m[1].upper()  # an account code
        if not out and (m := re.fullmatch(r"([A-Z])S?(\d{4}|(?<=S)\d{3})(\.\d{3})?[\W_]*", text)):
            text = m[1] + m[2].rjust(4, "5") + (m[3] or "")  # AS5010.404, and AS010.404: both are A5010.404
        if re.fullmatch(r"[.,]\d{1,3}", text) and (not out or len(out) == 1 and SCANNED_CODE.fullmatch(out[0][2])):
            out.append((x0, x1, "." + text[1:]))  # an object, such as .416
            continue
        text = re.sub(r"^Ad[ao]pted\b", "Adopted", text)
        text = re.sub(r"^[\W_]+(?=[A-Z][\dilIO]{4}-\d\d)|(?<=\d-\d\d)[\W_]+$", "", text)
        if re.fullmatch(r"[A-Z][\dilIO]{4}-\d\d", text):
            text = text[0] + text[1:].translate(str.maketrans("ilIO", "1110"))
        elif len(out) == 1 and re.fullmatch(r"\d{4}S", text):
            text = text[:4] + "5"  # an object code
        bare = SPECKS.sub("", text)
        if re.fullmatch(r"0?[.,]0+", bare):
            bare = "0"
        bare = re.sub(r"(?<=\d{4})\.000$", ".00", bare)
        if m := GROUPED.fullmatch(bare):
            bare = m[1] + m[2].replace(".", ",") + m[3]
        if out and out[-1][2] == "-" and bare == "0" and x0 - out[-1][1] < 60:
            out.pop()  # a speck before a zero, not an amount of its own
        if out and SPLIT.fullmatch(bare) and re.fullmatch(r"\$?\d{1,3}", out[-1][2]) and x0 - out[-1][1] < 6:
            before = out.pop()
            out.append((before[0], x1, before[2] + bare))
        elif out and re.fullmatch(r"\d\d", bare) and re.fullmatch(r"\$?\d{3,}|\$?\d{1,3}(,\d{3})+", out[-1][2]) and x0 - out[-1][1] < 9:
            before = out.pop()
            out.append((before[0], x1, f"{before[2]}.{bare}"))  # the point before the cents was too faint to see
        else:
            out.append((x0, x1, bare if parse_amount(bare) is not None else text))
    # The rule under a column of figures is often read as letters between them, or as the same figure twice.
    amounts = [parse_amount(w[2]) is not None for w in out]
    kept = []
    for i, word in enumerate(out):
        between = kept and re.fullmatch(r"-?\$?\(?-?\$?(0|[\d,]+\.\d\d|\d{1,3}(,\d{3})+)\)?", kept[-1][2]) and any(amounts[i + 1:])
        if between and (not amounts[i] or word[0] < kept[-1][1] - 3):
            continue
        kept.append(word)
    return kept


def year_pattern(year: str) -> re.Pattern:
    """'2027' matches 2027 and 2026-27; '2026-27' matches 2026-2027, 2026/27 and FY 2027."""
    if "-" not in year:
        return re.compile(rf"\b{year}\b|(?<![\d-]){int(year) - 1}-{year[2:]}\b(?!-)")
    start, end = year[:4], year[:2] + year[-2:]
    return re.compile(rf"(?<![\d-])(?:{start}|{start[2:]})\s*[-/]\s*(?:{end}|{end[2:]})\b(?!\s*[-/])|(?<![-/\d]){end}\b(?!\s*[-/])")


def _trailing_amounts(row, start: float = 0):
    """The amounts at the right of a row, and the label words before them."""
    cut = len(row)
    while cut and row[cut - 1][1] >= start and (parse_amount(row[cut - 1][2]) is not None or FILLER.match(row[cut - 1][2])):
        cut -= 1
    amounts = [(x1, parse_amount(t)) for _, x1, t in row[cut:] if parse_amount(t) is not None]
    return row[:cut], amounts


def _is_heading(row, start: float = 0) -> bool:
    """True when what looks like amounts is a row of years: '2027 2026 2025'. ('2,000' is an amount.)"""
    numbers = [w[2] for w in row[len(_trailing_amounts(row, start)[0]):] if not FILLER.match(w[2])]
    return bool(numbers) and all(re.fullmatch(r"(19|20)\d\d", n) for n in numbers)


def _is_data(row, code: re.Pattern) -> bool:
    """True for a row of the table itself, not for a heading such as '2027 2026'."""
    words, amounts = _trailing_amounts(row)
    if code.search(" ".join(w[2] for w in words)):
        return True
    return len(amounts) >= 2 and not _is_heading(row)


def adopted_column(rows, year: re.Pattern, code: re.Pattern, called: re.Pattern | None = None, last: bool = False):
    """(left, right, heading, first amount) of the adopted column on this page, or None.

    With last, the last column, provided that the columns before it name other years.
    """
    coded = [i for i, r in enumerate(rows) if code.search(" ".join(w[2] for w in r))]
    first = coded[0] if coded else next((i for i, r in enumerate(rows) if _is_data(r, code)), None)
    if first is None:
        return None
    table = [a for r in rows[first:] if len(a := _trailing_amounts(r)[1]) >= 2]
    edges = sorted(x for a in table for x, _ in a)
    if not edges:
        return None
    groups = [[edges[0]]]
    for x in edges[1:]:
        groups[-1].append(x) if x - groups[-1][-1] < 14 else groups.append([x])
    groups = [g for g in groups if len(g) >= max(1, len(table) // 8)]
    header = [w for r in rows[max(0, first - 9):first] for w in r
              if not FURNITURE.search(" ".join(w[2] for w in r))]
    found, headings = [], []
    for i, g in enumerate(groups):
        right = max(g)
        left = max(groups[i - 1]) if i else right - 75
        text = " ".join(t for x0, x1, t in header if left - 2 < (x0 + x1) / 2 <= right + 8 and x1 - x0 < 120)
        headings.append((left, right + 5, text, min(groups[0]) - 25))
        if year.search(text) and (called.search(text) if called else STAGE.search(text) and not OTHER_STAGE.search(text)):
            found.append(headings[-1])
    if last and len(headings) > 2 and all(re.search(r"\d\d/(20)?\d\d", h[2]) for h in headings[:-1]):
        left, right, *rest = headings[-1]
        return max(left, right - 75), right, *rest
    return found[0] if len(found) == 1 else None


PAGE_TITLE = re.compile(r"(?P<year>20\d\d) BUDGET - (?P<kind>APPROPRIATIONS|REVENUES|DEPARTMENTAL REVENUES) - (?P<fund>.*)$")
PAGE_ACCOUNT = re.compile(r"^(?:[A-Z0-9]+ - )?(?P<function>[A-Z0-9]{2,8}) - (?P<name>[A-Z].*)$")
PAGE_LINE = re.compile(r"^(?:(?P<function>\d{4}) - (?P<object>\d{4})|(?P<long>\d{5}|\d{2}[A-Z]{3}|\d{4}(?= (?!BUDGET|ACTUAL|ADOPTED|REVISED|RVSD)[A-Z])))\b")
OBJECT_TOTAL = re.compile(r"^\d [A-Z]")  # "1 PERSONAL SERVICES" sums the 1xxxx lines above it


def read_department_pages(doc, year: str, pages: list[list[list[tuple]]] | None = None) -> MunicipalBudget:
    """New Rochelle's books: each page names its fund and department, and lines carry only an object code."""
    budget = MunicipalBudget("department-pages", year)
    pages = pages or [page_rows(p) for p in doc]
    texts = [[" ".join(w[2] for w in r) for r in rows] for rows in pages]
    titles = [next(filter(None, map(PAGE_TITLE.search, t[:5])), None) for t in texts]
    if printed := Counter(t["year"] for t in titles if t):
        budget.year = printed.most_common(1)[0][0]  # one page can carry the wrong year
    wanted = year_pattern(budget.year)
    stack: list[tuple[Decimal, list[Line]]] = []
    for number, (rows, text, title) in enumerate(zip(pages, texts, titles), 1):
        if title is None:
            continue
        fund = "A" if title["fund"].strip() == "GENERAL FUND" else title["fund"].strip().capitalize()
        if (title["kind"] == "DEPARTMENTAL REVENUES") == (fund == "A") and title["kind"] != "APPROPRIATIONS":
            continue  # the general fund's repeat its revenue report; the other funds' reports use another layout
        side = "expense" if title["kind"] == "APPROPRIATIONS" else "revenue"
        account = next(filter(None, map(PAGE_ACCOUNT.match, text[:6])), None)
        if account:
            budget.names.setdefault(account["function"], account["name"])
        column = adopted_column(rows, wanted, PAGE_LINE)
        if column is None or (side == "expense" and account is None):
            budget.skipped.append(number)
            continue
        left, right, name, start = column
        budget.columns[name] += 1
        for row, whole in zip(rows, text):
            words, amounts = _trailing_amounts(row, start)
            label = " ".join(w[2] for w in words)
            here = [v for x, v in amounts if left < x <= right]
            is_total = bool(TOTAL.match(label) or OBJECT_TOTAL.match(label))
            m = PAGE_LINE.match(label)
            if not amounts or not (is_total or m) or _is_heading(row, start):
                continue
            if len(here) != 1:
                budget.unread.append((number, whole))
            elif is_total:
                total = Total(number, label, here[0])
                budget.totals.append(total)
                _collapse(stack, total)
            else:
                line = Line(number, fund, m["function"] or account["function"], m["object"] or m["long"],
                            label[m.end():].strip(), here[0], "", side)
                budget.lines.append(line)
                stack.append((here[0], [line]))
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    # The front of the book states the general fund's total; the department pages must add up to it.
    front = [parse_amount(row[-1][2]) for rows, t in zip(pages, texts) if any("SUMMARY TABLE III" in x for x in t[:4])
             for row, x in zip(rows, t) if x.startswith("TOTAL ")]
    spent = sum((x.amount for x in budget.lines if x.side == "expense" and x.fund == "A"), Decimal(0))
    stated = Total(0, "general fund total in the book's summary", front[0] if front and front[0] else Decimal(-1))
    stated.matches = stated.amount == spent
    if not stated.matches and abs(stated.amount - spent) <= ROUNDING:
        stated.matches, stated.off_by = True, stated.amount - spent
    budget.totals.append(stated)
    return budget


def _printed_before(lines: list[Line], total: Total) -> list[Line]:
    """The lines of a total when the book has already printed every one of them, as when a department appears twice."""
    if len(total.lines) < 5:
        return []
    key = lambda x: (x.side, x.fund, x.function, x.object, x.description, x.amount)  # noqa: E731
    own = {id(x) for x in total.lines}
    before = Counter(key(x) for x in lines if id(x) not in own)
    return total.lines if all(before[k] >= n for k, n in Counter(map(key, total.lines)).items()) else []


def _same_heading(one, other) -> bool:
    """The same words in the same places. In a scan, specks can stick to the front of a word."""
    return len(one) == len(other) and all(
        (a[2].endswith(b[2]) or b[2].endswith(a[2])) and abs(a[1] - b[1]) < 6 for a, b in zip(one, other))


def balanced(lines: list[Line]) -> dict[str, Decimal]:
    """Funds whose revenue equals their spending, by fund, with the difference: a budget must balance."""
    sums = {(f, s): sum((x.amount for x in lines if x.fund == f and x.side == s), Decimal(0))
            for f in {x.fund for x in lines} for s in ("revenue", "expense")}
    return {f: gap for f in {f for f, _ in sums} if min(sums[f, "revenue"], sums[f, "expense"]) > 0
            and abs(gap := sums[f, "revenue"] - sums[f, "expense"]) <= ROUNDING}


ONLINE_CODE = re.compile(r"(?<![\d-])(?P<fund>\d{3})-(?P<function>\d{4})-(?P<object>\d{3})(?![\d-])")
ONLINE_SAVINGS = re.compile(r"approp-[a-z-]+")  # savings the budget uses have no account number
ONLINE_ROW_GAP = 7  # points between the middles of two rows
ONLINE_COLUMNS = 5  # two years of actuals, last year's budget and forecast, the adopted budget; then the change
ONLINE_SOURCES = {  # what the headings of these books' revenue by source hold, in the site's own groups
    "Real Property Taxes": "Property tax", "Other Tax Items": "Other property charges", "Non-Property Taxes": "Sales and use taxes",
    "Departmental Income": "Fees and charges", "Intergovernmental Charges": "Fees and charges",
    "Licenses & Permits": "Fees and charges", "Use of Money & Property": OTHER_REVENUE, "Fines & Forfeitures": OTHER_REVENUE,
    "Sale of Property & Compensation": OTHER_REVENUE, "Miscellaneous Income": OTHER_REVENUE,
    "State Aid": "State aid", "Federal Aid": "Federal aid", "Other Financing Sources": "Transfers from other funds",
}


def _online_rows(page) -> list[tuple[str, str, list[Decimal]]]:
    """Each table row as (name, account code, amounts). A long name or code is wrapped, but its lines stand closer than rows do."""
    words = sorted(((w[1] + w[3]) / 2, w[0], w[4]) for w in page.get_text("words"))
    rows, last = [], None
    for middle, x, word in words:
        if last is None or middle - last >= ONLINE_ROW_GAP:
            rows.append([])
        rows[-1].append((middle, x, word))
        last = middle
    out = []
    for row in rows:
        code = next(((x, word) for _, x, word in row if ONLINE_CODE.fullmatch(word) or ONLINE_SAVINGS.fullmatch(word)), None)
        lines: dict[int, list[tuple[float, str]]] = {}  # words of one printed line can differ by a fraction of a point
        for middle, x, word in row:
            named = word == "-" and code is not None or parse_amount(word) is None and not FILLER.match(word)
            if named and (code is None or x < code[0]):
                lines.setdefault(round((middle - row[0][0]) / 3), []).append((x, word))
        name = " ".join(word for _, line in sorted(lines.items()) for _, word in sorted(line))
        amounts = [a for x, word in sorted((x, word) for _, x, word in row) if (code is None or x > code[0]) and (a := parse_amount(word)) is not None]
        out.append((name, code[1] if code else "", amounts))
    return out


def read_online_book(doc, year: str) -> MunicipalBudget:
    """Books made with an online budget tool. They print every account several times, by department and by type.

    Each account is taken once. It must show the same amount everywhere, and together they must reach the book's totals.
    """
    budget = MunicipalBudget("online-book", year)
    side = group = ""
    found: dict[tuple[str, str], Line] = {}
    stated: dict[str, Total] = {}
    for number, page in enumerate(doc, 1):
        for name, code, amounts in _online_rows(page):
            if named := re.match(r"(Revenues?|Expenditures?) (by|Summary)\b", name):
                side = "revenue" if named[1].startswith("Rev") else "expense"
            group = ONLINE_SOURCES.get(name, group)
            if named := re.fullmatch(r"Total (Revenues|Expenditures)", name):
                kind = "revenue" if named[1] == "Revenues" else "expense"
                if len(amounts) >= ONLINE_COLUMNS and (kind not in stated or amounts[ONLINE_COLUMNS - 1] > stated[kind].amount):
                    stated[kind] = Total(number, name, amounts[ONLINE_COLUMNS - 1])
            m = ONLINE_CODE.fullmatch(code)
            if not code or m and m["fund"] not in GENERAL_FUNDS:
                continue  # the capital fund's tables have other columns
            if len(amounts) < ONLINE_COLUMNS or not side:
                budget.unread.append((number, f"{name} {code}"))
                continue
            amount = amounts[ONLINE_COLUMNS - 1]
            key = (side, code if m else "-".join(code.split("-")[:2]))
            if key not in found:
                account = (m["fund"], m["function"], m["object"]) if m else (budget.lines[0].fund, "0599", "")
                source = "" if side == "expense" else group if m else "Savings from earlier years"
                found[key] = Line(number, *account, name, amount, "", side, source)
                budget.lines.append(found[key])
            if found[key].amount != amount:
                budget.unread.append((number, f"{name} {code}: also printed as {found[key].amount:,}"))
    for kind in ("revenue", "expense"):
        total = stated.get(kind) or Total(0, f"no total {kind} found", Decimal(-1))
        total.lines = [x for x in budget.lines if x.side == kind]
        total.matches = total.amount == sum(x.amount for x in total.lines)
        budget.totals.append(total)
    return budget


def find_style(doc) -> Style | None:
    text = [" ".join(p.get_text().split()) for p in doc]
    counts = {s: sum(bool(re.search(s.sign, t)) for t in text) for s in STYLES}
    return next((s for s in STYLES if counts[s] >= 5), None)


def read(path: str | Path | bytes, year: str, style: Style | None = None) -> MunicipalBudget | None:
    """The budget in a book. A place's own module can give the style, for a book that none of STYLES fits."""
    with pymupdf.open(stream=path, filetype="pdf") if isinstance(path, bytes) else pymupdf.open(path) as doc:
        if sum("BUDGET - APPROPRIATIONS - " in p.get_text() for p in doc) >= 5:
            return read_department_pages(doc, year)
        if sum(len(ONLINE_CODE.findall(p.get_text())) for p in doc) >= 500:
            return read_online_book(doc, year)
        style = style or find_style(doc)
        if style is None:
            return None
        budget = MunicipalBudget(style.name, year, scanned=doc.metadata.get("producer") == scans.PRODUCER,
                                 looked_twice=doc.metadata.get("subject") == scans.TWICE)
        wanted, code = year_pattern(year), re.compile(style.code)
        called = re.compile(style.called) if style.called else None
        stack: list[tuple[Decimal, list[Line]]] = []
        heading = side = department = account_table = ""
        last = waiting = None
        after_repeat: list[Line] = []
        # In a book with these totals, they say which side the lines above them are on.
        named_totals = style.name == "numbered-funds" and any(SIDE_TOTAL.search(p.get_text()) for p in doc)
        for number, page in enumerate(doc, 1):
            rows = [[w for w in r if not re.search(style.noise, w[2])] for r in page_rows(page)]
            rows = [r for r in rows if r]
            text = [" ".join(w[2] for w in r) for r in rows]
            if re.search(style.skip_page, " ".join(text[:6]), re.I) or not any(code.search(t) for t in text):
                continue
            titled = re.search(r"\bFiscal Year (20\d\d)\b", " ".join(text[:12])) or next(
                filter(None, (re.fullmatch(r"(20\d\d)( BUDGET)?", t) for t in text[:6])), None)
            column = adopted_column(rows, wanted, code, called)
            if column is None and any(re.search(r"\badopted budget\b", t, re.I) for t in text[-2:]):
                column = adopted_column(rows, wanted, code, PRELIMINARY)  # adopted unchanged, with the old heading left in
                budget.preliminary += column is not None
            if column is None and titled and titled[1][2:] == year[-2:]:
                column = adopted_column(rows, ADOPTED, code)  # the year stands above the table instead
            if column is None and budget.scanned and any(ADOPTED.search(t) and re.search(rf"\b{int(year[2:4])}/{year[-2:]}\b", t) for t in text[:3]):
                column = adopted_column(rows, wanted, code, last=True)  # the title names the year, and its shaded heading cannot be read
            if column is None and last and number == last[0] + 1:
                above = text[:next(i for i, t in enumerate(text) if code.search(t))]
                if code.search(" ".join(text[:2])) or not any(len(COLUMN_NAME.findall(t)) >= 2 for t in above):
                    left, *rest = last[1]  # a table that runs on without repeating its headings
                    column = (left + 3, *rest)
                elif (same := adopted_column(rows, ANY_YEAR, code)) and abs(same[1] - last[1][1]) < 8:
                    column = same  # the year is only in the title of the page before
            if column is None and last and adopted_column(rows, ANY_YEAR, code, re.compile(style.adopted)):
                left, *rest = last[1]
                column = (left + 3, *rest)
            first = next(i for i, t in enumerate(text) if code.search(t))
            above = [w for t, w in zip(text[:first], rows) if len(COLUMN_NAME.findall(t)) >= 2][-1:]  # the row nearest the table, not the title
            if column is None and last and above and last[2] and _same_heading(above[0], last[2][0]):
                column = last[1]  # too few amounts here to find the columns, but the headings have not moved
            elif column and last and above and last[2] and _same_heading(above[0], last[2][0]) and column[1] - column[0] > last[1][1] - last[1][0] + 6 and any(
                    sum(column[0] < x <= column[1] for x, _ in _trailing_amounts(r, column[3])[1]) > 1 for r in rows):
                # A neighboring column was left out here for want of amounts, so this one came out holding both.
                column = (last[1][0] + 4, *last[1][1:])
            if column is None:
                budget.skipped.append(number)
                continue
            last = (number, column, above)
            budget.tentative += any(re.search("tentative budget", t, re.I) for t in text[-3:])
            left, right, name, start = column
            budget.columns[name] += 1
            title = " ".join(text[:6])
            if re.search(r"revenue|\bREV(ENU)?\b", title, re.I):
                side = "revenue"
            elif re.search(r"expen|appropriation|\bEXP\b", title, re.I):
                side = "expense"
            elif budget.style == "hyphens":  # only its revenue pages have a title
                side = "expense"
            elif budget.style == "kvs" and (first := next(filter(None, map(code.search, text)), None)):
                now = re.search(r"Account Table: (.*?) Budget Prep", title)
                if now and now[1] != account_table:  # an unmarked table; revenue has no department in this software
                    side = "revenue" if first["function"] == "0000" else "expense"
            if now := re.search(r"Account Table: (.*?) Budget Prep", title):
                account_table = now[1]
            usual = Counter(len(_trailing_amounts(r, start)[1]) for r, t in zip(rows, text) if TOTAL.search(t) or code.search(t))
            usual = max((n for n in usual), default=1)
            if not style.wraps:
                waiting = None
            account = None
            memo = False
            # A remark may stand to the right of the amounts.
            rows = [[w for w in r if w[0] <= right or parse_amount(w[2]) is not None or FILLER.match(w[2])] for r in rows]
            for row, whole in zip(rows, text):
                words, amounts = _trailing_amounts(row, start)
                label = " ".join(w[2] for w in words).removesuffix("$").strip()
                if _is_heading(row, start):
                    continue
                if m := re.match(r"Type ([RE])\b", label):
                    side = {"R": "revenue", "E": "expense"}[m[1]]
                if named_totals:
                    side = ""
                elif not amounts and (named_side := SIDE.match(label)):
                    side = "revenue" if named_side[1].upper().startswith("REV") else "expense"
                if re.search(style.skip_row, label):
                    waiting, memo = None, "Included" in label
                    continue
                if not amounts and (named := DEPARTMENT.match(label)) and named["name"]:
                    department = named["name"]
                    budget.names.setdefault(named["function"], named["name"].removesuffix("(cont.)").strip())
                m = code.search(label)
                if memo and TOTAL.search(label):  # adds the memo line back in
                    memo = False
                    continue
                if m:
                    account, memo = m, False
                elif account and (part := re.match(style.inherit, label)) and (label[0] == "." or len(amounts) >= max(usual - 1, 3)):
                    label = f"{account['fund']}{account['function']}{'.' if label[0] == '.' else ' '}{part['object']} {label[part.end():]}"
                    m = code.search(label)
                here = [v for x, v in amounts if left < x <= right]
                if len(here) > 1:  # a total can stand a hair to the right of the lines, so its amount before this one just crosses over
                    here = [v for x, v in amounts if left + 0.5 < x <= right]
                if budget.scanned and len(here) > 1:
                    here = [v for v in here if not 0 < abs(v) < 10] or here  # a speck beside the amount, read as a digit
                coded = style.name == "numbered-funds" and m and m.start() == 0  # its lines can be named "SALARY-TOTAL"
                kind = "total" if TOTAL.search(label) and not coded else "line" if m else None
                if here and re.search(style.uncoded, label):
                    line = Line(number, budget.lines[-1].fund if budget.lines else "", "", "", label, here[0], heading, side)
                    budget.lines.append(line)
                    stack.append((here[0], [line]))
                    continue
                if kind is None and waiting is None and not named_totals and label in ("", department) and len(amounts) >= max(usual - 1, 2) and len(
                        {w[2] for w in row if re.fullmatch(r"20\d\d", w[2])}) < 2:  # not the years above the columns
                    kind = "total"  # some totals carry no name, or only the department's
                if kind and not (kind == "line" and m["object"] is None and not here):
                    if waiting and waiting[0] == "line":
                        budget.blank.append((number, waiting[1]))
                    waiting = (kind, label, m, number)
                    if not amounts:
                        continue
                elif waiting is None or len(amounts) < usual - 1 or not amounts:
                    if waiting and not amounts and waiting[3] == number:
                        waiting = (waiting[0], f"{waiting[1]} {label}", *waiting[2:])
                    elif label and not amounts:
                        heading = label
                    continue
                elif label:
                    waiting = (waiting[0], f"{waiting[1]} {label}", *waiting[2:])
                kind, label, m, _ = waiting
                waiting = None
                if len(here) > 1:
                    budget.unread.append((number, whole))
                    continue
                if kind == "line":
                    if (mark := MARK.search(label)) and not named_totals:
                        side = {"R": "revenue", "E": "expense"}[mark[1]]
                    if style.name == "dashed":  # only revenue has no department
                        side = "revenue" if m["function"] == "0000" else "expense"
                    if not here:  # a blank cell adds nothing
                        budget.blank.append((number, whole))
                        continue
                    if style.name == "grouped-objects" and heading and m["object"]:  # the department is the heading above
                        budget.names.setdefault(m["function"], heading)
                    if coded and not here[0] and re.search(r"[A-Z]\d{4}(\.\d)? ·", label):
                        continue  # the heading of an account, not an amount
                    line = Line(number, m["fund"], m["function"], m["object"] or "",
                                label[m.end():].strip() or label[:m.start()].strip(), here[0], heading, side)
                    budget.lines.append(line)
                    stack.append((here[0], [line]))
                elif not here:
                    budget.blank.append((number, whole))
                else:
                    total = Total(number, label, here[0])
                    if budget.repeated and budget.lines[-1:] == after_repeat and total.amount == budget.repeated[-1].amount:
                        continue  # a larger total of the same repeated lines
                    budget.totals.append(total)
                    _collapse(stack, total)
                    if named_totals and total.matches and (named := SIDE_TOTAL.search(label)):
                        for x in total.lines:
                            x.side = {"Revenue": "revenue", "Expense": "expense"}[named[1]]
                    if repeated := _printed_before(budget.lines, total):
                        budget.lines = [x for x in budget.lines if not any(x is y for y in repeated)]
                        budget.repeated.append(total)
                        after_repeat = budget.lines[-1:]
                        stack.pop()
            if waiting and waiting[0] == "line" and not style.wraps:
                budget.blank.append((number, waiting[1]))
        for fund in {x.fund for x in budget.lines}:  # some books print revenue as negative amounts
            money_in = [x for x in budget.lines if x.fund == fund and x.side == "revenue"]
            if sum(x.amount for x in money_in) < 0:
                for x in money_in:
                    x.amount = -x.amount
        even = balanced(budget.lines)
        budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount and x.fund not in even]
    return budget


def _collapse(stack, total: Total) -> None:
    """Replace the longest run of items that adds up to the total by one item."""
    running, best, near = Decimal(0), None, None
    for i in range(len(stack) - 1, -1, -1):
        if stack[i][1][0].side != stack[-1][1][0].side:  # revenue and spending never add together
            break
        running += stack[i][0]
        gap = abs(total.amount) - abs(running)  # some revenue totals print as negatives
        if gap == 0:
            best = i
        elif near is None and (abs(gap) <= ROUNDING and total.amount > 1000 and total.amount % 1 == 0 or abs(gap) <= CENTS):
            near = (i, gap)
    if best is None and near:
        best, total.off_by = near
    if best is None:
        total.matches = total.amount == 0
        total.after = next((x for x in reversed(stack[-1][1]) if x), None) if stack else None
        return
    total.matches = True
    lines = [x for _, group in stack[best:] for x in group if x]
    amount = sum((value for value, _ in stack[best:]), Decimal(0))
    total.lines = lines
    stack[best:] = [(amount, lines + [None])]


def read_scan(path: Path, copy: Path, year: str) -> MunicipalBudget | None:
    """A scanned book, from its copy with text. Pages that do not add up are read a second time."""
    budget = read(copy, year)
    if budget is None or len(budget.lines) < 50 or not budget.problems() or scans.looked_twice(copy) or len(budget.bad_pages()) > MOST_PAGES_AGAIN:
        return budget

    def check(book):
        now = read(book, year)
        return (now.problems(), len(now.lines)) if now else (["cannot be read"] * 10_000, 0)

    scans.second_look(path, copy, lambda book: read(book, year).bad_pages(), check)
    return read(copy, year)


def clean_description(text: str) -> str:
    """Without the marks that text recognition makes of dots and rules around a scanned description."""
    text = re.sub(r"^[—_~-]*[Ss]_?—_?\s*", "", re.sub(r"\s*[‘“”]+", " ", text).strip())
    start = re.match(r"[^A-Za-z0-9(#$]*", text)[0]
    text = text[len(start):]
    if re.search(r"[—_~-]", start):
        text = re.sub(r"^[Ss]{1,2}(?:[_\s]+|(?=[A-Z]))", "", text)  # "—s_ Office" is a dotted line, then "Office"
    text = re.sub(r"\s*(?:_+\S{0,2}|§.*)$", "", text)
    return re.sub(r"[^\w.)%#']+$", "", text).strip()


def table(budget: MunicipalBudget):
    import polars as pl

    tidy = clean_description if budget.scanned else str
    return pl.DataFrame([{
        "side": x.side, "fund": x.fund, "function": x.function, "object": x.object,
        "department": tidy(budget.names.get(x.function, "")), "description": tidy(re.sub(r"^(- |[RE] )", "", re.sub(FLAGS, "", x.description) if budget.style == "numbered-funds" else x.description)),
        "amount": float(x.amount), "page": x.page, **({"group": x.group} if x.group else {}), **({"file": x.file} if x.file else {}),
    } for x in budget.lines], infer_schema_length=None)
