"""Read New Rochelle's budget books up to 2023-24, which print five columns for every account.

    2021-2022  2021-2022  2022-2023  2022-2023  2023-2024
    BUDGET     ACTUAL     BUDGET     PROJECTED  BUDGET

So each book also holds what was really spent two years earlier. Totals are not always labeled, and
some repeat the name of the group above them, so a row counts as a total when every amount in it
equals the sum of the rows just above it. What remains are the lines.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from .municipal_pdf import _is_heading, _trailing_amounts
from .school_pdf import Line, SchoolBudget

ROUNDING = 3  # the books round every line
COLUMNS = ("budget two years before", "actual", "budget the year before", "projected", "budget")
HEADING = re.compile(r"BUDGET\W+ACTUAL\W+BUDGET\W+EXPENSES?\W+BUDGET", re.I)
FUNCTION = re.compile(r"^[^\w]*(?P<function>[1-9]\d{3})(?:[.,](?P<object>\d{3}))? ?[-~—–]* ?(?P<name>[A-Z(].*)$")
OBJECT = re.compile(r"^\W*(?P<object>\d{2}[\dE])(?:/\d{2,3})* (?P<name>\S.*)$")
TOTAL = re.compile(r"\btotals?\b", re.I)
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
        """The budget for the book's own year, or for the year before it."""
        column = 4 if year == book_year else 2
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


def read(pages) -> Book:
    book, stack = Book(), []
    function, section = "", ""
    for number, rows in enumerate(pages, 1):
        first = _heading(rows)
        if first is None:
            continue
        edges = _column_edges(rows[first + 1:])
        if len(edges) != 5:
            book.unread.append((number, "the page does not have five columns of amounts"))
            continue
        read_rows = []
        for i, row in enumerate(rows[first + 1:], first + 1):
            words, amounts = _trailing_amounts(row)
            label = " ".join(w[2] for w in words).strip()
            if not label and len(amounts) == 1 and amounts[0][1] < 200 and i == len(rows) - 1:
                continue  # the page number
            read_rows.append([i, label, _cells(amounts, edges)])
        obj, heading = "", ""
        for i, label, cells in _rejoin(read_rows):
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

    A labeled total, or a row without a name, may miss in some columns: one misread figure must not
    hide which rows it adds up. Those columns are listed in `book.off`.
    """
    total = bool(TOTAL.search(row.description)) or not row.description
    sums, best, matched = [Decimal(0)] * 5, None, 0
    for depth in range(1, len(stack) + 1):
        sums = [a + b for a, b in zip(sums, stack[-depth].amounts)]
        same = sum(abs(a - b) <= ROUNDING and b != 0 for a, b in zip(sums, row.amounts))
        wanted = sum(b != 0 for b in row.amounts)
        if same == wanted and (total or depth > 1) and all(b or not a for a, b in zip(sums, row.amounts)):
            best = depth
            break
        if total and same > matched and same >= 2:
            best, matched = depth, same
    if best and (any(row.amounts) or total):
        row.parts = stack[-best:]
        printed, row.amounts = row.amounts, tuple(sum((p.amounts[i] for p in stack[-best:]), Decimal(0)) for i in range(5))
        book.off += [Off(row, i, printed[i]) for i in range(5) if abs(printed[i] - row.amounts[i]) > ROUNDING]
        stack[-best:] = [row]
    elif total:
        book.unmatched.append(row)
    else:
        stack.append(row)
