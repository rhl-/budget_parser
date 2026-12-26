"""Read scanned budget books that print, for every account, what changes from this year's budget to the next.

    ACCOUNT      DESCRIPTION         ...  BUDGET     EXPENDED   PROPOSED   INCREASE   % INC
                                          2025-2026  2025-2026  2026-2027  (DECREASE)
    A 1010.434   NYSSBA DUES         ...  13,500.00  13,500.00  13,770.00  270.00     2.00%

That makes each row prove itself: this year's budget plus the change is the next budget. A scan is read in
several ways, and where the readings differ, the figures that fit together are the right ones.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from .five_columns import _align
from .municipal_pdf import _trailing_amounts
from .school_pdf import Line, SchoolBudget

ROUNDING = 1  # books that print whole dollars round each figure
CODE = re.compile(r"^\W*[A4]?[ .]{0,2}(?P<function>[1-9S$]\d{3})\s?[.,]\s?(?P<object>\d{3})(?P<rest>(?:[-.]{1,2}\w+)*)\s+(?P<name>.*)$")
GROUP = re.compile(r"^\W*(?P<function>[1-9]\d{3})[ .]+(?P<name>[A-Z].*)$")
MOST_COLUMNS = 11


@dataclass
class Row:
    page: int
    row: int
    code: str  # function.object, with the building after it
    name: str
    before: Decimal
    after: Decimal
    proven: bool  # the change printed beside them fits
    others: dict[int, Decimal] = field(default_factory=dict)  # every column as most readings have it


@dataclass
class Book:
    lines: list[Row] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    unread: list[tuple[int, str]] = field(default_factory=list)

    def _year(self, year: str, amount) -> SchoolBudget:
        out = SchoolBudget(year, names=self.names)
        for x in self.lines:
            function = x.code[:4]
            out.lines.append(Line(x.page, function, x.code[5:8], self.names.get(function, ""), x.name, amount(x), x.code, x.row))
        return out

    def budget(self, year: str, after: bool) -> SchoolBudget:
        """The next budget, or this year's."""
        return self._year(year, lambda x: x.after if after else x.before)

    def column(self, year: str, number: int) -> SchoolBudget:
        """Another column of the table, counted from the left. It has only the vote of the readings behind it."""
        return self._year(year, lambda x: x.others.get(number, Decimal(0)))


def _rows(page, fewest: int = 5) -> list:
    """[row on the page, label, {right edge: amount}] for the rows with figures."""
    out = []
    for i, row in enumerate(page):
        row = [(x0, x1, t) for x0, x1, t in row if not re.fullmatch(r"\W+", t) or t == "-"]
        words, amounts = _trailing_amounts([(x0, x1, _mend(t)) for x0, x1, t in row if not t.endswith("%")])
        cells = dict(amounts)
        if not words and out and cells and min(cells) > max(out[-1][2], default=0) + 9:
            out[-1][2].update(cells)  # on a warped page the right half of a row stands a little lower
        elif words and amounts:
            out.append([i, " ".join(w[2] for w in words), cells])
    return [r for r in out if len(r[2]) >= fewest]


def _mend(text: str) -> str:
    """Commas and points are the same speck in a small scan: "55,000,00" and "3,000,00" end in cents."""
    text = text.lstrip("—_~") or text
    return re.sub(r"(?<=\d)[,.](\d\d)(\)?)$", r".\1\2", text)


def _columns(tables: list) -> list[float]:
    """The right edges of a page's columns, from all of its readings."""
    edges = sorted(x for t in tables for _, _, cells in t for x in cells)
    groups: list[list[float]] = []
    for x in edges:
        groups[-1].append(x) if groups and x - groups[-1][-1] < 9 else groups.append([x])
    groups = sorted(sorted(groups, key=len)[-MOST_COLUMNS:])
    most = max(map(len, groups), default=0)
    return [sorted(g)[len(g) // 2] for g in groups if len(g) > most / 4]


def _find_change(rows: list[dict[int, Counter]], columns: int) -> tuple[int, int, int] | None:
    """The three columns (this budget, the next, the change) that fit together in the most rows."""
    fits = Counter()
    for cells in rows:
        first = {c: next(iter(cells[c]), None) for c in cells}
        for a in range(columns - 2):
            for b in range(a + 1, columns - 1):
                if first.get(a) and first.get(b) and first.get(b + 1) and first[a] != first[b] and abs(abs(first[b] - first[a]) - abs(first[b + 1])) <= ROUNDING:
                    fits[a, b, b + 1] += 1
    return fits.most_common(1)[0][0] if fits else None


def _settle(cells: dict[int, Counter], a: int, b: int, c: int) -> tuple[Decimal, Decimal, bool] | None:
    """The best-supported pair of budgets, preferring pairs that the printed change confirms."""
    options = []
    for before, n in cells.get(a, {}).items():
        for after, m in cells.get(b, {}).items():
            # A decrease is printed in red brackets, which a scan can lose.
            k = max((k for v, k in cells.get(c, {}).items() if abs(abs(after - before) - abs(v)) <= ROUNDING), default=0)
            options.append(((k > 0), n + m + k, before, after))
    if not options and cells.get(a) and cells.get(c):
        # The next budget itself is unreadable, but the row prints what it adds to this year's.
        before, change = cells[a].most_common(1)[0][0], cells[c].most_common(1)[0][0]
        return before, before + change, True
    if not options and cells.get(b) and cells.get(c):
        after, change = cells[b].most_common(1)[0][0], cells[c].most_common(1)[0][0]
        return after - change, after, True
    if not options:
        return None
    proven, _, before, after = max(options)
    return before, after, proven


def is_change_book(pages) -> bool:
    """Whether at least five pages have rows of accounts whose budget and change add up to the next budget."""
    found = 0
    for page in pages:
        rows = [r for r in _rows(page) if CODE.match(r[1])]
        if len(rows) >= 5 and (edges := _columns([rows])):
            cells = [{min(range(len(edges)), key=lambda k: abs(edges[k] - x)): Counter([v]) for x, v in r[2].items()} for r in rows]
            found += _find_change(cells, len(edges)) is not None
    return found >= 5


def read(readings: list, fewest: int = 5) -> Book:
    """The accounts of a book; `fewest` is how many figures a row has at least, and how many rows a page of them (five at most)."""
    book = Book()
    pages = []
    for number, versions in enumerate(zip(*readings), 1):
        tables = [_rows(rows, fewest) for rows in versions]
        base = max(tables, key=lambda t: sum(bool(CODE.match(r[1])) for r in t))
        if sum(bool(CODE.match(r[1])) for r in base) < min(fewest, 5):
            continue
        edges = _columns(tables)
        labels = [Counter() for _ in base]
        votes: list[dict[int, Counter]] = [{} for _ in base]
        for table in tables:
            for i, j in _align(base, table):
                labels[i][table[j][1]] += 1
                for x, v in table[j][2].items():
                    column = min(range(len(edges)), key=lambda k: abs(edges[k] - x))
                    if abs(edges[column] - x) < 9:
                        votes[i].setdefault(column, Counter())[v] += 1
        pages.append((number, base, labels, votes, _find_change(votes, len(edges))))
    for number, base, labels, votes, change in pages:
        if change is None:
            book.unread.append((number, "no column of changes"))
            continue
        for (i, _, _), label, cells in zip(base, labels, votes):
            code = Counter()
            for text, n in label.items():
                if m := CODE.match(text):
                    code[m["function"].replace("S", "5").replace("$", "5") + "." + m["object"] + m["rest"]] += n
            if not code:
                if m := GROUP.match(label.most_common(1)[0][0] if label else ""):
                    book.names.setdefault(m["function"], m["name"])
                continue
            settled = _settle(cells, *change)
            text = next(CODE.match(t)["name"] for t, _ in label.most_common() if CODE.match(t))
            if settled is None:
                book.unread.append((number, text))
                continue
            book.lines.append(Row(number, i, code.most_common(1)[0][0], text, *settled, {k: v.most_common(1)[0][0] for k, v in cells.items()}))
    return book
