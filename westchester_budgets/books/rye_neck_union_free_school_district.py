"""Rye Neck posts its line by line budget near the middle of a long slide deck.

    2021-22 and 2022-23                                                     2026-27, where the years sit under "ACTUAL", "BUDGET" ...
       Expenditure              FY 2021-2022  FY 2022-2023  Notes           Function Object  Expenditure Description  2023-2024  2024-2025 ...
              High School
    2110  150 Teacher Salaries    $4,173,712    $4,461,694  Reallocation
    ...
    GRAND TOTAL: TEACHING HIGH SCHOOL  $4,574,073  $4,884,246

Many totals have no name, and a few lines are printed only as a total ("SUBTOTAL: BOCES PLACEMENTS"), so a total is
told by its figures: it repeats the sum of the rows above it. One that adds up nothing is a line without a code, and
gets the function of the lines printed around it. Notes to the right of the columns are left out.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

YEAR = re.compile(r"^(20\d\d)-20(\d\d)$")
KINDS = {"ACTUAL": "actual", "BUDGET": "budget", "PROPOSED": "budget", "ESTIMATED": "estimated"}
CODE = re.compile(r"^(?P<functions>[1-9]\d{3}(?:[/-][1-9]\d{3})*)?(?:\.(?P<part>\d{1,2})\b)?[\s-]*(?P<object>\d{3})?(?P<more>[\d\s/-]*)$")
SUMMED = re.compile(r"total", re.I)
TOTAL_WORDS = re.compile(r"^(?:grand |sub)?tot(?:als?\b)?[:\s]*|\s*\*$", re.I)
GLUED = re.compile(r"^(?P<before>.*?)(?P<amount>\(?\$[\d,]+\)?)(?P<after>[A-Za-z].*)?$")  # "Technology$110,670", "$2,233,870Two"
NEAR = 8  # how far the right edge of an amount can be from the right edge of its column's year
ROUNDING = 3  # the books round every line


@dataclass
class Row:
    page: int
    row: int  # on the page
    code: str
    function: str
    object: str
    description: str
    amounts: dict[int, Decimal]  # by column
    section: int = 0  # counts the headings at the left edge of the page
    parts: list[Row] = field(default_factory=list)  # the rows a total adds up

    def lines(self) -> list[Row]:
        return [x for p in self.parts for x in p.lines()] if self.parts else [self]


@dataclass
class Book:
    columns: list[tuple[str, str]] = field(default_factory=list)  # (budget, actual or estimated; school year)
    lines: list[Row] = field(default_factory=list)
    off: list[tuple[Row, dict[int, Decimal]]] = field(default_factory=list)  # totals with what they lack, by column

    def column(self, kind: str, year: str) -> SchoolBudget:
        i = self.columns.index((kind, year))
        out = SchoolBudget(year)
        out.lines = [Line(x.page, x.function, x.object, "", x.description, x.amounts[i], x.code, x.row) for x in self.lines if i in x.amounts]
        return out

    def years(self, kind: str) -> dict[str, SchoolBudget]:
        return {year: self.column(k, year) for k, year in self.columns if k == kind}


@dataclass
class Columns:
    names: list[tuple[str, str]]
    edges: list[float]  # the right edge of each
    label: float  # where the descriptions start

    def split(self, row) -> tuple[str, str, dict[int, Decimal]]:
        """(code, description, {column: amount})"""
        code, label, cells = [], [], {}
        for x0, x1, text in row:
            if x0 > self.edges[-1]:
                break
            left = not cells  # of the first amount
            if found := GLUED.match(text):
                column = next((i for i, edge in enumerate(self.edges) if abs(edge - x1) < NEAR or found["after"] and x0 < edge < x1), None)
                if column is not None:
                    cells[column] = parse_amount(found["amount"])
                    text = found["before"]
            if text and left:
                (code if x0 < self.label - 1 else label).append(text)
        return " ".join(code), " ".join(label), cells


def _columns(rows, i: int) -> Columns | None:
    """The columns of a table whose headings end in row i: the years, and above them what each one holds."""
    label = next((x0 for x0, _, text in rows[i] if text == "Expenditure"), None)
    years = [(x1, f"{m[1]}-{m[2]}") for _, x1, text in rows[i] if (m := YEAR.match(text))]
    if label is None or len(years) < 2 or not i:
        return None
    kinds = [(x1, KINDS[text.upper()]) for _, x1, text in rows[i - 1] if text.upper() in KINDS]
    if not kinds:
        return None
    return Columns([(min(kinds, key=lambda k: abs(k[0] - x))[1], year) for x, year in years], [x for x, _ in years], label)


def read_book(pages) -> Book:
    columns, rows, book = None, [], Book()
    for number, page in enumerate(pages, 1):
        for i, row in enumerate(page):
            if found := _columns(page, i):
                if columns and found.names != columns.names:
                    continue
                columns = found
                continue
            if columns is None:
                continue
            code, label, cells = columns.split(row)
            rows.append((number, i, code, label, cells))
            if cells and not label and re.fullmatch(r"GRAND TOTAL:?", code):
                book.columns = columns.names
                _add_up(_whole_rows(rows), book)
                return book
    return book


def _whole_rows(printed) -> list[tuple[bool, Row]]:
    """(is it a total?, row) for each row with amounts, with its code and description where those stand on other rows."""
    out, above = [], []  # above: descriptions printed since the last amounts, without any
    function, group, section = "", "", 0
    waiting = None  # a code whose amounts come on the next row
    for number, i, code, label, cells in printed:
        if named := re.match(r"([1-9]\d{3}) (?=[A-Z])", code):  # "2280 GRAND TOTAL ...", a line of its own in spite of its name
            code, label = named[1], f"{code[named.end():]} {label}".strip()
        found = CODE.match(code) if code else None
        if found:
            function = _function(found["functions"]) if found["functions"] else function
            object_ = found["object"] or (found["part"] or "").ljust(3, "0").replace("000", "")
            if any(x[0] != object_[:1] for x in re.findall(r"\d{3}", found["more"])):  # "600/700", principal and interest together
                object_ = ""
            entry = (code, function, object_)
            if not cells:
                if not label and out and not out[-1][0] and not out[-1][1].code and out[-1][1].page == number:  # the code stands below its amounts
                    row = out[-1][1]
                    row.code, row.function, row.object = entry
                    continue
                waiting = (entry, label)
                continue
        elif code:  # the name of a section, or of a total, starts at the left edge
            label, group, waiting = f"{code} {label}".strip(), "", None
            section += not cells and code[0].isupper()  # and not "*estimates"
        if not cells:
            if label:
                above.append(label)
                if not found and not code and re.match(r"[a-z]?[A-Z]", label):
                    group = label
            continue
        if found and waiting:  # a code without amounts was the heading of the ones after it
            group = waiting[1]
        total = not found and not waiting and (not label or bool(SUMMED.search(label)))
        if waiting and not found:
            entry, start = waiting
            label = ": ".join(x for x in (start, label.rstrip(" ,")) if x)
        elif not found:
            entry = ("", "", "")
        elif not label or label.startswith("(") or ")" in label and "(" not in label:
            label, group = _name_above(label, above), ""
        name = TOTAL_WORDS.sub("", TOTAL_WORDS.sub("", label))
        if group and not total and group.casefold() != name.casefold():
            name = f"{group}: {name}"
        out.append((total, Row(number, i, *entry, name, cells, section)))
        above, waiting = [], None
        if total:
            group = ""
    return out


def _function(printed: str) -> str:
    """A line shared by several functions belongs to the first, unless the book gives a range: "2110/2070", "2240-2250"."""
    return printed.split("/")[0]


def _name_above(label: str, above: list[str]) -> str:
    """The name of a line whose own row holds only the end of a remark in brackets, or nothing."""
    names = list(above)
    if label and not label.startswith("("):  # the remark began on an earlier row
        while names and not names[-1].startswith("("):
            names.pop()
    while names and names[-1].startswith("("):
        names.pop()
    return names[-1] if names else label


def _sum(rows: list[Row]) -> dict[int, Decimal]:
    return {i: sum((x.amounts.get(i, Decimal(0)) for x in rows), Decimal(0)) for i in {i for x in rows for i in x.amounts}}


def _missing(total: Row, rows: list[Row]) -> dict[int, Decimal]:
    """By how much a total differs from its rows, in the columns where rounding does not explain it."""
    sums = _sum(rows)
    return {i: v - sums.get(i, 0) for i, v in total.amounts.items() if abs(v - sums.get(i, 0)) > ROUNDING}


def _add_up(rows: list[tuple[bool, Row]], book: Book) -> None:
    *rows, (_, end) = rows
    stack: list[Row] = []
    for total, row in _without_repeats(rows):
        if not total:
            stack.append(row)
            continue
        # The fewest rows that explain most of its columns; a book can have a slip in one.
        tries = [(len(_missing(row, stack[-n:])), n) for n in range(1, len(stack) + 1)]
        wrong, n = min(tries, default=(len(row.amounts), 0))
        if wrong <= len(row.amounts) / 2 and any(row.amounts.values()):
            row.parts = stack[-n:]
            if wrong:
                book.off.append((row, _missing(row, row.parts)))
            row.amounts = _sum(row.parts)
            stack[-n:] = [row]
        elif stack and stack[-1].code:  # it stands under lines, so it should be their total
            book.off.append((row, {}))
        else:
            stack.append(row)
    book.lines = [x for r in stack for x in r.lines()]
    if missing := _missing(end, book.lines):
        book.off.append((end, missing))
    for i, x in enumerate(book.lines):
        if not x.function:
            near = [y for y in reversed(book.lines[:i]) if y.function and y.section == x.section] + [y for y in book.lines[i:] if y.function]
            x.function = near[0].function if near else ""
        if not x.object and "BOCES" in x.description:
            x.object = "490"  # the state's object for every BOCES service


def _without_repeats(rows: list[tuple[bool, Row]]) -> list[tuple[bool, Row]]:
    """Debt service is printed as "600/700" and again as 600 and as 700, which do not always add up to it. The first is kept then."""
    out, skip = [], 0
    for i, (total, row) in enumerate(rows):
        if skip:
            skip -= 1
            continue
        objects = re.findall(r"\b\d{3}\b", row.code)
        parts = [r for _, r in rows[i + 1:i + 1 + len(objects)]]
        if "/" in row.code and len(objects) > 1 and [(r.function, r.object) for r in parts] == [(row.function, o) for o in objects]:
            if not _missing(row, parts):
                continue
            skip = len(objects)
        out.append((total, row))
    return out


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return read_book(readings[0]).years("budget")


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    return read_book(readings[0]).years("actual")
