"""Read school budget books, whatever columns they print, and prove the reading against the state.

Every district prints its own table, but all of them use the state's account codes:
a four-digit function (2110, teaching) and an object (150, instructional salaries).
Some print both on each line; others print the function once, with its objects below.

The proof is outside the book. Before the vote every district reports its budget total
to the state, so a book is read correctly only when its lines add up to that total.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path

import pymupdf

from .municipal_pdf import ROUNDING, _is_heading, _trailing_amounts, page_rows, year_pattern

CODED = re.compile(r"^(?:A ?)?(?P<function>[1-9]\d{3}) ?[.-](?P<object>\d{1,3})[a-z]?\b(?P<rest>[\d.-]*)\s*(?P<name>.*)$")
FUNCTION = re.compile(r"^(?:A ?)?(?P<function>[1-9]\d{3}) ?-? (?P<name>[A-Za-z(].*)$")
OBJECT = re.compile(r"^(?P<object>\d{1,3})(?:\.\d\d)?(?:[/-]\d{2,3})? (?P<name>[A-Z].*)$")
# Some books print the code after the name: "Supplies 1010 450 36", "Equipment A162X.2", "Construction Bonds A9711".
CODE_AFTER = re.compile(r"^(?P<name>[A-Za-z(].*?) (?!20\d\d-\d\d\b)(?:A ?(?P<a>[1-9]\d[\dX]{2})(?:\.(?P<ao>\d{1,3})[a-z]?)?"
                        r"|(?P<b>[1-9]\d{3})[ .-](?P<bo>\d{3})(?:[ -]\d\d)?(?: [\dA-Z][\dA-Za-z]{0,6})?)$")
TOTAL = re.compile(r"\b(sub)?-?totals?\b", re.I)
REVENUE = re.compile(r"\brevenues?\b", re.I)
SPENDING = re.compile(r"expenditure|expense|appropriation|proposed budget|program", re.I)
WANTED = re.compile(r"\b(budget|proposed|adopted|approved)\b", re.I)
UNWANTED = re.compile(r"actual|projected|estimated|expend|change|diff|\bfte\b|\bvs\b|varian|push|consider|modified|staff|incr|decr|%", re.I)

# A book can round every line, or leave one out of a table of hundreds, and miss its own total by a few dollars.
# This much of the total is accepted, and the difference is always reported.
CLOSE = Decimal("0.0001")
DASH_OFF = 25  # points between the right edge of a dash and that of its column, at most


@dataclass
class Line:
    page: int
    function: str
    object: str  # three digits, or "" where the book gives only the function
    section: str
    description: str
    amount: Decimal
    code: str = ""  # as printed
    row: int = 0  # on the page


@dataclass
class SchoolBudget:
    year: str
    lines: list[Line] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    printed: dict[str, set] = field(default_factory=dict)  # amounts the book prints beside a function's name
    skipped: list[int] = field(default_factory=list)
    columns: Counter = field(default_factory=Counter)
    stated: Decimal | None = None  # the total printed in the book, for a district that reports no budget to the state
    remarks: list[str] = field(default_factory=list)  # what a reader of the page should know about this book

    @property
    def total(self) -> Decimal:
        return sum((x.amount for x in self.lines), Decimal(0))

    def problems(self, reported: int | None) -> list[str]:
        out = []
        if reported is None and self.stated is not None:
            if abs(self.total - self.stated) > max(ROUNDING, self.stated * CLOSE):
                out.append(f"the lines add up to ${self.total:,.0f}, but the book's own total is ${self.stated:,.0f}")
        elif reported is None:
            out.append("the state has no budget total for this district and year")
        elif not self.lines:
            out.append(f"no table of accounts found that adds up to the ${reported:,} the district reported to the state")
        elif abs(self.total - reported) > max(ROUNDING, reported * CLOSE):
            out.append(f"the lines add up to ${self.total:,.0f}, but the district reported ${reported:,} to the state")
        return out

    def notes(self) -> list[str]:
        """Functions whose lines do not add up to any amount printed beside the function's name."""
        sums: dict[str, Decimal] = {}
        for x in self.lines:
            sums[x.function] = sums.get(x.function, Decimal(0)) + x.amount
        return [f"function {f}: lines add up to {sums[f]:,.0f}, printed as {', '.join(f'{v:,.0f}' for v in sorted(amounts))}"
                for f, amounts in sorted(self.printed.items())
                if f in sums and any(x.object for x in self.lines if x.function == f) and all(abs(v - sums[f]) > ROUNDING for v in amounts)]


def _mend(row):
    """Join numbers that a scan split ('11 ,300' is 11,300), and blank out staff counts such as 34.514."""
    out = []
    row = [(x0, x1, text.strip()) for x0, x1, text in row if text.strip()]  # figure spaces pad some dashes
    texts = [w[2] for w in row]
    skip = 0
    for i, (x0, x1, text) in enumerate(row):
        if skip:
            skip -= 1
            continue
        # An account code in three pieces, "1010 400 36", would pass for amounts.
        if i and re.fullmatch(r"[1-9]\d{3} \d{3} \d\d", " ".join(texts[i:i + 3])):
            out.append((x0, row[i + 2][1], "-".join(texts[i:i + 3])))
            skip = 2
            continue
        # "( $ 10,000 )", with every amount in spaced brackets, is an accounting style and not a minus.
        if text == "(" and ")" in texts[i + 1:i + 4]:
            inside = texts[i + 1:texts.index(")", i)]
            if inside and all(re.fullmatch(r"\$|-|[\d,.]+", w) for w in inside) and inside[-1] != "$":
                skip = len(inside) + 1
                out.append((x0, row[i + len(inside)][1], inside[-1]))
                continue
        if re.fullmatch(r"\d[\dQO]*(,[\dQO]{3})+", text):  # a scan's zeros
            text = re.sub("[QO]", "0", text)
        text = text.replace("\u00ad", "-").replace("\u2010", "-").replace("\u2013", "-").replace("\u2014", "-")
        account = len(out) == 1 and re.fullmatch(r"\W*[A4]\W*", out[0][2])  # "A 1010.400" is a code
        if out and not account and re.fullmatch(r"\d+\.\d{3}|[nN]/[aA]|[1-9](?:/[1-9])+|\u221e", text):
            text = "*"
        if out and re.fullmatch(r",\d{3}(,\d{3})*\)?", text) and re.fullmatch(r"\(?\$?\d{1,3}(,\d{3})*", out[-1][2]):
            out[-1] = (out[-1][0], x1, out[-1][2] + text)
        elif out and re.fullmatch(r"\.\d\d", text) and re.fullmatch(r"\d{1,3}", out[-1][2]):
            out[-1] = (out[-1][0], x1, out[-1][2] + text)
        elif text == "%" and out and re.fullmatch(r"-?[\d.]+", out[-1][2]):
            out[-1] = (out[-1][0], x1, out[-1][2] + text)
        else:
            out.append((x0, x1, text))
    return out


def budget_column(rows, first: int, year: re.Pattern, edge: float | None = None):
    """(left, right, heading) of this year's budget column in the table that starts at row `first`, or None.

    With an edge, the column is the one that lines up with it, whatever its heading says.
    """
    table = []
    for row in rows[first:]:
        amounts = _trailing_amounts(row)[1]
        if len(amounts) >= 2 and not _is_heading(row):
            table.append(amounts)
        elif table and _is_table_heading(" ".join(w[2] for w in row)):
            break
    # The dash of an empty cell can stand a little off the figures above it, and is not a column of its own.
    figures = sorted(x for a in table for x, v in a if v)
    edges = sorted(figures + [x for a in table for x, v in a if not v and not any(12 <= abs(x - f) < DASH_OFF for f in figures)])
    if not edges:
        return None
    groups = [[edges[0]]]
    for x in edges[1:]:
        groups[-1].append(x) if x - groups[-1][-1] < 12 else groups.append([x])
    groups = [g for g in groups if len(g) >= max(1, len(table) // 8)]
    top = first
    while top and first - top < 8 and not re.match(r"\W*total", " ".join(w[2] for w in rows[top - 1]), re.I):
        top -= 1
    header = [w for r in rows[top:first] if not _is_sentence(r) for w in r]
    found = []
    for i, g in enumerate(groups):
        right, left = max(g), (max(groups[i - 1]) if i else min(g) - 75)
        text = " ".join(t for x0, x1, t in header if left - 2 < (x0 + x1) / 2 <= right + 10)
        if edge is not None:
            if abs(right - edge) < 7:
                return left, right + 5, "lines up with the total"
        elif year.search(text) and WANTED.search(text) and not UNWANTED.search(text):
            found.append((left, right + 5, text))
    return found[0] if len(found) == 1 else None


def _is_sentence(row) -> bool:
    """A title or a line of prose: wide, with no gaps between columns."""
    return row[-1][1] - row[0][0] > 130 and all(b[0] - a[1] < 10 for a, b in zip(row, row[1:]))


def _is_table_heading(text: str) -> bool:
    return bool(re.search(r"\bBudget\b|\bActual\b", text, re.I) and not re.search(r"\d,\d{3}", text) and len(text) < 170)


def load(path: str | Path) -> list:
    """The rows of every page, ready to be read once for each year the book prints."""
    with pymupdf.open(path) as doc:
        return [[_mend(r) for r in page_rows(page)] for page in doc]


def read(pages: list, year: str, reported: int | None = None, beside: SchoolBudget | None = None) -> SchoolBudget:
    """Read one year. The total reported to the state decides between the few ways a book can be laid out.

    With `beside`, another year already read from the book, readings that use the same rows come first.
    """
    first, right, near = None, [], []
    for edge in (None, *(_edges_of(pages, reported) if reported else ())):
        table = _read_pages(pages, year, edge)
        for budget in table.arrangements():
            if reported is not None and abs(budget.total - reported) <= ROUNDING:
                right.append(budget)
            elif reported is not None and abs(budget.total - reported) <= reported * CLOSE:
                near.append(budget)
            first = first or budget
    # A summary by function adds up too; the most detailed reading is the useful one.
    rows = {(x.page, x.row) for x in beside.lines} if beside else set()
    return max(right or near, key=lambda b: (sum((x.page, x.row) in rows for x in b.lines), len(b.lines)), default=first)


def _edges_of(pages, reported: int) -> list[float]:
    """Where on the page the reported total is printed as part of a table row."""
    edges = Counter()
    for rows in pages:
        for row in rows:
            amounts = _trailing_amounts(row)[1]
            if len(amounts) >= 3 and TOTAL.search(" ".join(w[2] for w in row)):
                edges.update(round(x) for x, v in amounts if v == reported)
    return [x for x, _ in edges.most_common(4)]


@dataclass
class _Tables:
    """Everything read, before deciding which of the repeated tables to add up."""
    budget: SchoolBudget
    alone: dict[str, list[Line]] = field(default_factory=dict)  # functions printed with an amount and no object

    def arrangements(self):
        coded = list(self.budget.lines)
        detailed = {x.function for x in coded}
        # A line whose object the book left out: with it, the function's lines reach the total printed for the function.
        for f in detailed & set(self.alone):
            lines, printed = sum(x.amount for x in coded if x.function == f), self.budget.printed[f]
            coded += [x for x in self.alone[f] if x.amount and lines not in printed
                      and any(abs(lines + x.amount - v) <= ROUNDING for v in printed - {x.amount})][:1]
        single = {f for f in self.alone if f not in detailed and not (
            f.endswith("00") and any(g.startswith(f.rstrip("0")) for g in detailed | set(self.alone) - {f}))}
        chosen = []
        for f in single:
            named = {}
            for x in self.alone[f]:
                named.setdefault(x.description.casefold(), x)
            described = any(n > 1 for n in Counter(x.page for x in named.values()).values())
            chosen += named.values() if described else self.alone[f][:1]
        yield self._with(coded + chosen)
        run = _longest_run({x.page for f in single for x in self.alone[f]})
        yield self._with(coded + [x for f in single for x in self.alone[f] if x.page in run])
        yield self._with(coded + [self.alone[f][0] for f in self.alone if f not in detailed])  # even 9000 beside 9711
        yield self._with(coded)  # every function without an object is only a total
        # A book can also add its functions up in other tables, under other codes: keep the fullest table.
        for page, _ in Counter(x.page for x in chosen).most_common(1):
            yield self._with(coded + [x for x in chosen if x.page == page])

    def _with(self, lines):
        return replace(self.budget, lines=sorted(lines, key=lambda x: x.page))


def _longest_run(pages: set[int]) -> set[int]:
    """The most consecutive pages: a book's main table, not the parts of it that later sections repeat."""
    runs = []
    for page in sorted(pages):
        if runs and page - max(runs[-1]) <= 1:
            runs[-1].add(page)
        else:
            runs.append({page})
    return max(runs, key=len, default=set())


def _read_pages(pages, year: str, edge: float | None) -> _Tables:
    budget = SchoolBudget(year)
    tables = _Tables(budget)
    wanted = year_pattern(year)
    last = None  # a table can run on to the next page without repeating its headings
    side = "expense"
    for number, rows in enumerate(pages, 1):
        text = [" ".join(w[2] for w in r) for r in rows]
        title = " ".join(text[:5])
        if REVENUE.search(title) and not SPENDING.search(title):
            side = "revenue"
        elif SPENDING.search(title):
            side = "expense"
        if side == "revenue":
            continue
        function = section = ""
        waiting = None  # a label whose amounts print on the next row
        previous = None  # an object's line, whose parts can follow it without a code
        column = None
        for i, row in enumerate(rows):
            words, amounts = _trailing_amounts(row)
            if len(amounts) == 1 and 0 < amounts[0][1] < 10:  # a footnote's number
                amounts = []
            label = " ".join(w[2] for w in words).removesuffix("$").strip()
            if _is_table_heading(text[i]):
                column = budget_column(rows, i + 1, wanted, edge) or column
                if column:
                    budget.columns[column[2]] += 1
                waiting = previous = None
                continue
            if _is_heading(row):
                continue
            if after := CODE_AFTER.match(label):
                code, part = (after["a"] or after["b"]).replace("X", "0"), after["ao"] or after["bo"]
                label = f"{code}{'.' + part if part else ''} {after['name']}"
            if TOTAL.search(label) and not after:
                waiting, previous = None if amounts else ("total",), None
                continue
            if row and row[0][2] == function and not label and column:  # a function's total, its name wrapped onto another row
                budget.printed.setdefault(function, set()).update(v for x, v in amounts if column[0] < x <= column[1])
                continue
            coded, named, part = CODED.match(label), FUNCTION.match(label), OBJECT.match(label)
            if coded:
                function, previous = coded["function"], None
                entry = (function, coded["object"].ljust(3, "0"), coded["name"], label[:coded.end("rest")])
            elif named:
                function, previous = named["function"], None
                budget.names.setdefault(function, named["name"])
                entry = (function, "", named["name"], function)
            elif part and function:
                entry = previous = (function, part["object"].ljust(3, "0"), part["name"], f"{function}.{part['object']}")
            elif label and not amounts:
                if waiting is None:
                    section, previous = label, None
                continue
            elif waiting:
                entry = waiting
                if entry[0] == "total":
                    waiting = None
                    continue
                if label:  # a named part of the account above it
                    entry = (*entry[:2], f"{entry[2]}: {label}", entry[3])
            elif previous and label:
                entry = (*previous[:2], label, previous[3])
            else:
                continue
            if not amounts:
                waiting = entry
                continue
            if not label or coded or named or part:
                waiting = None
            column = column or (last[1] if last and last[0] >= number - 1 else None)
            if column is None:
                if number not in budget.skipped:
                    budget.skipped.append(number)
                continue
            last = (number, column)
            left, right, _ = column
            here = [v for x, v in amounts if left < x <= right]
            if not here:
                continue
            # A narrow neighbour, such as a zero, can sit inside the column's left edge.
            line = Line(number, entry[0], entry[1], section, entry[2], here[-1], entry[3], i)
            if entry[1]:
                budget.lines.append(line)
            else:
                budget.printed.setdefault(entry[0], set()).add(here[-1])
                tables.alone.setdefault(entry[0], []).append(line)
    return tables
