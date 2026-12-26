"""Read New Rochelle's budget books up to 2023-24, which print five columns for every account.

    2021-2022  2021-2022  2022-2023  2022-2023  2023-2024
    BUDGET     ACTUAL     BUDGET     PROJECTED  BUDGET

So each book also holds what was really spent two years earlier. Totals are not always labeled, and
some repeat the name of the group above them, so a row counts as a total when every amount in it
equals the sum of the rows just above it. What remains are the lines.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from .municipal_pdf import _is_heading, _trailing_amounts
from .school_pdf import Line, SchoolBudget

ROUNDING = 3  # the books round every line
COLUMNS = ("budget two years before", "actual", "budget the year before", "projected", "budget")
HEADING = re.compile(r"BUDGET\W+ACTUAL\W+BUDGET\W+EXPENSES?\W+BUDGET", re.I)
FUNCTION = re.compile(r"^[^\w]*(?P<function>[1-9]\d{3})(?:[.,](?P<object>\d{3}))? ?[-~—–]* ?(?P<name>[A-Z(].*)$")
OBJECT = re.compile(r"^\W*(?P<object>\d{2}[\dE])(?:/\d{2,3})* (?P<name>\S.*)$")
TOTAL = re.compile(r"total|\b[1-9]\d{3} ?[-–—] ?[1-9]\d{3}\b", re.I)  # "Maintenance & Operation 1620-1621" adds up accounts too
THOUSANDS = re.compile(r"\d,[\d\]|Il§]{3}$")
END = re.compile(r"\btotal budget\b", re.I)


@dataclass
class Row:
    page: int
    row: int  # on the page
    function: str
    object: str
    section: str
    description: str
    amounts: tuple[Decimal, ...]
    parts: list[Row] = field(default_factory=list)  # the rows a total adds up

    def lines(self):
        return [x for p in self.parts for x in p.lines()] if self.parts else [self]


@dataclass
class Off:
    """A printed total whose rows add up to something else in one column."""
    row: Row
    column: int
    printed: Decimal

    @property
    def missing(self) -> Decimal:
        return self.printed - self.row.amounts[self.column]


@dataclass
class Book:
    lines: list[Row] = field(default_factory=list)
    total: tuple[Decimal, ...] | None = None  # as printed
    unmatched: list[Row] = field(default_factory=list)  # labeled totals that no run of rows adds up to
    off: list[Off] = field(default_factory=list)
    unread: list[tuple[int, str]] = field(default_factory=list)

    def sums(self) -> tuple[Decimal, ...]:
        return tuple(sum((x.amounts[i] for x in self.lines), Decimal(0)) for i in range(5))

    def budget(self, year: str, book_year: str) -> SchoolBudget:
        """The budget for the book's own year, or for one of the two years before it."""
        column = 4 - 2 * (int(book_year[:4]) - int(year[:4]))
        out = SchoolBudget(year, names={x.function: x.section for x in reversed(self.lines)})
        out.lines = [Line(x.page, x.function, x.object, x.section, x.description, x.amounts[column],
                          f"{x.function}.{x.object}" if x.object else x.function, x.row) for x in self.lines]
        return out


def is_five_columns(pages) -> bool:
    return sum(_heading(rows) is not None for rows in pages) > 20


def _heading(rows) -> int | None:
    return next((i for i, r in enumerate(rows[:9]) if HEADING.search(" ".join(w[2] for w in r))), None)


def _column_edges(rows) -> list[float]:
    """The right edge of each of the five columns."""
    edges = sorted(x for r in rows if not _is_heading(r) for x, _ in _trailing_amounts(r)[1] if len(_trailing_amounts(r)[1]) >= 4)
    groups: list[list[float]] = []
    for x in edges:
        groups[-1].append(x) if groups and x - groups[-1][-1] < 20 else groups.append([x])
    groups = sorted(sorted(groups, key=len)[-5:])
    return [max(g) for g in groups]


def _cells(amounts, edges) -> dict[int, Decimal]:
    out = {}
    for x, v in amounts:
        column = min(range(5), key=lambda i: abs(edges[i] - x))
        if column not in out and abs(edges[column] - x) < 24:
            out[column] = v
    return out


def _mend_figure(text: str) -> str:
    """A scan's usual slips inside a figure: "$01,862" is 501,862 and "63,76]" is 63,761."""
    if not THOUSANDS.search(text):
        return text
    return re.sub(r"^\$(?=0\d,)", "5", re.sub(r"[\]|Il](?=[\d,]*$)", "1", text)).replace("§", "5")


def page_table(rows) -> list | None:
    """[row on the page, label, {column: amount}] for one page, [] if its columns cannot be told apart, None for a page of text."""
    first = _heading(rows)
    if first is None:
        return None
    edges = _column_edges(rows[first + 1:])
    if len(edges) != 5:
        return []
    out = []
    for i, row in enumerate(rows[first + 1:], first + 1):
        words, amounts = _trailing_amounts(row)
        if len(amounts) < 3 and sum(bool(THOUSANDS.search(w[2])) for w in words) + len(amounts) >= 3:
            words, amounts = _trailing_amounts([(x0, x1, _mend_figure(text)) for x0, x1, text in row])
        label = " ".join(w[2] for w in words).strip()
        if not label and len(amounts) == 1 and amounts[0][1] < 200 and i == len(rows) - 1:
            continue  # the page number
        out.append([i, label, _cells(amounts, edges)])
    return _rejoin(out)


def read(pages) -> Book:
    return add_up([page_table(rows) for rows in pages])


def add_up(tables: list) -> Book:
    """Tell the lines from the totals in the tables of a whole book."""
    book, stack = Book(), []
    function, section = "", ""
    for number, table in enumerate(tables, 1):
        if table is None:
            continue
        if not table:
            book.unread.append((number, "the page does not have five columns of amounts"))
        obj, heading = "", ""
        for i, label, cells in table:
            if found := FUNCTION.match(label):
                function, obj, heading = found["function"], found["object"] or "", ""
                section = found["name"]
                if not cells:
                    continue
                label = found["name"]
            elif found := OBJECT.match(label):
                if not TOTAL.search(label):
                    obj, heading = found["object"].replace("E", "0"), found["name"]
                    label = heading
                if not cells:
                    continue
            elif not cells:
                if heading and label and not label.startswith("("):
                    heading = f"{heading} {label}"
                continue
            elif heading and label and not TOTAL.search(label):
                label = f"{heading}: {label}"
            row = Row(number, i, function, obj, section, label, tuple(cells.get(c, Decimal(0)) for c in range(5)))
            if END.search(label):
                book.total = row.amounts
                break
            _place(row, stack, book)
        if book.total:
            break
    book.lines = [x for r in stack for x in r.lines()]
    return book


def read_scan(readings: list) -> Book:
    """A scanned book, from several readings of its pages.

    Each figure is the one most readings agree on. Where a printed total then does not match its rows, another
    reading of one figure is used if it makes that total come out exactly. No figure is made up: every one was
    read from the page at least once.
    """
    tables, others = _vote([[_dashes(page_table(rows)) for rows in pages] for pages in readings])
    cells = {(number, row[0]): row[2] for number, table in enumerate(tables, 1) for row in table or []}
    used = set()
    while True:
        book = add_up(tables)
        fix = next((x for off in book.off for x in _fixes(off, others) if x not in used), None)
        if fix is None:
            return book
        used.add(fix)
        (page, row, column), amount = fix
        cells[page, row][column] = amount


def _dashes(table):
    """The book prints zero as a dash, which a scan can turn into a single digit."""
    for _, _, cells in table or []:
        for column, amount in cells.items():
            if abs(amount) < 10:
                cells[column] = Decimal(0)
    return table


def _fixes(off: Off, others: dict):
    """Other readings of a figure, in the total or in its rows, that make the total come out."""
    for x in off.row.lines():
        for amount in others.get((x.page, x.row, off.column), ()):
            if amount != x.amounts[off.column] and abs(amount - x.amounts[off.column] - off.missing) <= ROUNDING:
                yield (x.page, x.row, off.column), amount
    for amount in others.get((off.row.page, off.row.row, off.column), ()):
        if amount != off.printed and abs(off.printed - off.missing - amount) <= ROUNDING:
            yield (off.row.page, off.row.row, off.column), amount


def _vote(books: list[list]) -> tuple[list, dict]:
    """One table for each page, and every amount read for each of its cells, the most frequent first."""
    out, others = [], {}
    for number, tables in enumerate(zip(*books), 1):
        tables = [t for t in tables if t]
        if not tables:
            out.append(None)
            continue
        # the reading with the most named rows of figures, and the fewest rows broken in two
        base = max(tables, key=lambda t: (sum(len(cells) >= 3 and bool(label) for _, label, cells in t), -len(t)))
        votes = [[Counter() for _ in range(5)] for _ in base]
        for table in tables:
            for i, j in _align(base, table):
                for column in range(5):
                    votes[i][column][table[j][2].get(column)] += 1
        page = []
        for (row, label, _), columns in zip(base, votes):
            cells = {}
            for column, seen in enumerate(columns):
                order = sorted(seen, key=lambda v: (-seen[v], v is None))
                if order[0] is None and len(order) > 1 and seen[order[1]] > 1:
                    order[:2] = order[1], order[0]  # a figure read twice is not a speck
                if order[0] is not None:
                    cells[column] = order[0]
                others[number, row, column] = [v or Decimal(0) for v in order]
            page.append([row, label, cells])
        out.append(page)
    return out, others


def _align(base, table):
    """Pairs of rows with the same label, and rows between them where both readings have as many."""
    def key(row):
        return re.sub(r"[^a-z0-9]", "", row[1].lower())[:12]

    for kind, a, b, c, d in difflib.SequenceMatcher(None, [key(r) for r in base], [key(r) for r in table], autojunk=False).get_opcodes():
        if kind == "equal" or b - a == d - c:
            yield from zip(range(a, b), range(c, d))


def _rejoin(rows):
    """A cell can print a little above or below its row: it has no label, and its row lacks exactly that column."""
    out = []
    waiting = None
    for i, label, cells in rows:
        if waiting:
            if label and not set(cells) & set(waiting[2]) and len(cells) >= 3:
                cells = {**cells, **waiting[2]}
            else:
                out.append(waiting)
            waiting = None
        if not label and 0 < len(cells) < 5:
            if out and out[-1][1] and out[-1][2] and not set(cells) & set(out[-1][2]) and (len(cells) + len(out[-1][2]) == 5 or 1 < len(cells) < 5 - len(out[-1][2])):
                out[-1][2] = {**out[-1][2], **cells}
            else:
                waiting = [i, label, cells]
            continue
        out.append([i, label, cells])
    return out + ([waiting] if waiting else [])


def _place(row: Row, stack: list[Row], book: Book) -> None:
    """Put a row on the stack; a total replaces the rows it adds up.

    A total may miss in some columns: one misread figure must not hide which rows it adds up. Those
    columns are listed in `book.off`. A row that is not called a total, such as one that repeats the
    name of its group, has to match in three.
    """
    total = bool(TOTAL.search(row.description)) or not row.description
    sums, best, matched = [Decimal(0)] * 5, None, 0
    for depth in range(1, len(stack) + 1):
        sums = [a + b for a, b in zip(sums, stack[-depth].amounts)]
        same = sum(abs(a - b) <= ROUNDING and b != 0 for a, b in zip(sums, row.amounts))
        wanted = sum(b != 0 for b in row.amounts)
        parts = sum(any(r.amounts) for r in stack[-depth:])
        if same == wanted and (total or parts > 1 and wanted > 2) and all(b or not a for a, b in zip(sums, row.amounts)):
            best = depth
            break
        if same > matched and (same >= 2 if total else same >= 3 and parts > 1):
            best, matched = depth, same
    if best and (any(row.amounts) or total):
        row.parts = stack[-best:]
        printed, row.amounts = row.amounts, tuple(sum((p.amounts[i] for p in stack[-best:]), Decimal(0)) for i in range(5))
        book.off += [Off(row, i, printed[i]) for i in range(5) if abs(printed[i] - row.amounts[i]) > ROUNDING]
        stack[-best:] = [row]
    elif total and not (not row.description and sum(map(bool, row.amounts)) >= 3 and stack):
        book.unmatched.append(row)
    else:
        row.description = row.description or stack[-1].description  # a second line of the account above it, without a name
        stack.append(row)
