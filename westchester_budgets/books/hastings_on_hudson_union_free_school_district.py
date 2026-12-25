"""Hastings-on-Hudson's budget book: a scan, with this year's budget, the next, how it splits in three, and the change.

                                         2023-24             2023-24      2024-25                                              DOLLAR
    FUNCTION  CATEGORY                   BUDGET   STAFFING   END OF YEAR  BUDGET   STAFFING  2024-25    2024-25     2024-25    INCREASE
    1320.400  Auditing
                External Auditor         $39,500             $36,500      $39,500            $39,500                           $0
                Internal Auditor         $29,000             $30,000      $30,000            $30,000                           $1,000
                                         $68,500             $66,500      $69,500            $69,500    $0          $0

So a row proves itself twice: the change is the difference of the budgets, and the administrative, program and
capital parts add up to the next budget. Every reading of the scan is used, and the figures that fit together win.
Rows below a code belong to it, and a row without a name adds them up. The totals of the sections are printed on
dark bands that no program can read; the book repeats them in its expenditure summary, where they are read instead.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from ..five_columns import _align
from ..school_pdf import Line, SchoolBudget

BEFORE, STAFF, SPENT, AFTER, STAFF_AFTER, ADMIN, PROGRAM, CAPITAL, CHANGE = range(9)
HEADINGS = re.compile(r"BUDGET|STAFFING|\S*YEAR|20\d\d-\d\d|INCREASE", re.I)
MONEY = re.compile(r"^(?P<minus>[({]?)[$sS](?P<figure>\d{1,3}(?:[,.]\d{3})*|[oO])[\])}lI|]*$")
CODE = re.compile(r"^\W*(?P<function>[1-9]\d{3})[.,](?P<object>\d{3}|00(?=\s))\d?\b[\W_]*(?P<name>.*)$")
BROKEN = re.compile(r"^\W*(\d{3})[.,](\d{3})\b")  # a code that lost its first digit, and often the name with it
TOTAL = re.compile(r"^total\b", re.I)
BAND = re.compile(r"TOTA")  # what is left of the name on a dark band; the sums inside a section say "Total"
SLIP = re.compile(r"[^\w\s&.,'()/:-]")
NEAR = 14  # points between the right edge of a figure and that of its column's heading


@dataclass
class Row:
    page: int
    row: int  # on the page
    code: str  # function.object, for a row that starts an account
    name: str
    settled: tuple[Decimal, Decimal, bool] | None  # this budget, the next, and whether the rest of the row confirms them
    empty: bool = False  # no figures at all


def _money(text: str) -> Decimal | None:
    if not (m := MONEY.match(text)):
        return None
    amount = Decimal(0) if m["figure"] in "oO" else Decimal(re.sub("[,.]", "", m["figure"]))
    return -amount if m["minus"] else amount


def _table(page) -> list | None:
    """[row on the page, label, {column: amount}] for the rows below the heading, or None for a page of another kind."""
    for first, row in enumerate(page[:12]):
        edges = [x1 for _, x1, text in row if HEADINGS.fullmatch(text)]
        if len(edges) == 9:
            break
    else:
        return None
    left = edges[BEFORE] - 55  # the names end before the first column begins
    out = []
    for i, row in enumerate(page[first + 1:], first + 1):
        cells = {}
        for _, x1, text in row:
            column = min(range(9), key=lambda k: abs(edges[k] - x1))
            if (amount := _money(text)) is not None and abs(edges[column] - x1) < NEAR:
                cells[column] = amount
        out.append([i, " ".join(text for x0, _, text in row if x0 < left and _money(text) is None).strip(" |_—-="), cells])
    return out


def _settle(cells: dict[int, Counter]) -> tuple[Decimal, Decimal, bool] | None:
    """The best-supported pair of budgets, preferring one that the rest of the row confirms. An empty cell is zero."""
    if not cells.get(BEFORE) and not cells.get(AFTER):
        return None
    nothing = Counter({Decimal(0): 0})
    split = [cells.get(c, nothing) for c in (ADMIN, PROGRAM, CAPITAL)]
    parts = {a + b + c for a in split[0] for b in split[1] for c in split[2]} if any(s is not nothing for s in split) else set()
    proofs, _, before, after = max(((after - before in cells.get(CHANGE, ())) + (after in parts), n + m, before, after)
                                   for before, n in cells.get(BEFORE, nothing).items() for after, m in cells.get(AFTER, nothing).items())
    return before, after, proofs > 0


def _label(votes: Counter) -> tuple[str, str]:
    """(code, name) as most readings have them. A reading with a code beats those that lost it."""
    coded, names = Counter(), Counter()
    for text, n in votes.items():
        if m := CODE.match(text):
            coded[f"{m['function']}.{m['object'].ljust(3, '0')}"] += n
            names[m["name"].strip()] += n
    for text, n in votes.items():
        if m := BROKEN.match(text):
            for code in coded:  # it still speaks for the codes that end the same way
                coded[code] += n * code.endswith(f"{m[1]}.{m[2]}")
    names = names or votes
    name = max(names, key=lambda t: (bool(t), not SLIP.search(t), names[t]), default="")
    return (coded.most_common(1)[0][0] if coded else ""), name.replace("oo!", "ool")


def _rows(readings) -> list[Row]:
    out = []
    for number, versions in enumerate(zip(*readings), 1):
        tables = [t for page in versions if (t := _table(page))]
        if not tables:
            continue
        base = max(tables, key=lambda t: (sum(bool(CODE.match(label)) for _, label, _ in t), sum(len(cells) for *_, cells in t)))
        labels, votes = [Counter() for _ in base], [{} for _ in base]
        for table in tables:
            for i, j in _align(base, table):
                labels[i][table[j][1]] += 1
                for column, amount in table[j][2].items():
                    votes[i].setdefault(column, Counter())[amount] += 1
        out += [Row(number, i, *_label(label), _settle(cells), not cells) for (i, *_), label, cells in zip(base, labels, votes)]
    return out


def _lines(rows: list[Row]) -> list[Row]:
    """The rows that are neither sums nor bands, each with its code and full name.

    An account whose lines do not add up to the sum printed below them is left out, so that the budget falls short.
    """
    out: list[Row] = []
    group: list[Row] = []  # the lines since the last code
    code = heading = above = ""
    for row in rows:
        if BAND.search(row.name):
            code = heading = above = ""
            continue
        if row.code:
            code, heading, above, group = row.code, "" if row.settled else row.name, "", []
        elif row.empty:  # a name alone: of the account above it, or the first half of the name below it
            if code and not heading and not group:
                heading = row.name
            elif row.name != row.name.upper():
                above = row.name
            continue
        if BROKEN.match(row.name):
            code = ""  # an account that no reading has a code for must not pass as part of the one above it
        if not row.settled or not code:
            continue
        before, after, proven = row.settled
        if not row.name or TOTAL.match(row.name):
            same = [x for x in out if x.code == code and x.page == row.page]
            if (before or after) and not any(_sum(lines) == (before, after) for lines in (group, same)):
                out = [x for x in out if x not in group]
            continue
        if not row.code and not proven:
            continue
        name = ": ".join(t for t in (heading if not row.code else "", f"{above} {row.name}".strip()) if t)
        group.append(Row(row.page, row.row, code, name, row.settled))
        out.append(group[-1])
        above = ""
    return out


def _sum(lines: list[Row]) -> tuple[Decimal, Decimal]:
    return sum((x.settled[0] for x in lines), Decimal(0)), sum((x.settled[1] for x in lines), Decimal(0))


def read(readings, year: str) -> dict[str, SchoolBudget]:
    lines = _lines(_rows(readings))
    out = {}
    for column, y in enumerate((f"{int(year[:4]) - 1}-{year[2:4]}", year)) if lines else ():
        out[y] = SchoolBudget(y, [Line(x.page, x.code[:4], x.code[5:].replace("000", ""), "", x.name, x.settled[column], x.code, x.row) for x in lines])
    return out
