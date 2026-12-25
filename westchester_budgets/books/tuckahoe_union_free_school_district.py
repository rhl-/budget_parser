"""Tuckahoe prints its budget by program, without account codes, and the codes in a second table with one amount each.

                                       2021-22  2022-23       2023-24            2024-25
                                        Actual   Actual  Adopted Staff Projected  Proposed Staff  Increase / (Decrease)
                                       Expense  Expense   Budget Level  Expenses    Budget Level        $        %
    CHIEF SCHOOL ADMINISTRATOR
    Includes expenses for the office of the ...
    Salary: Certified                  278,720  278,720  278,720  1.00   278,720   278,720  1.00        0    0.00%
    Contractual                          4,676    4,952   10,000           7,622    10,000              0    0.00%
         Sub-total:                    ...
    TOTAL - GENERAL SUPPORT            ...

    1240....Chief School Administrator    $389,211   $389,211

The programs stand in the order of the codes. So a program has the next codes whose amounts add up to its total, and where that is
several codes, each has the lines, one after the other, that add up to it. Where no such lines exist (operation and maintenance of
plant are printed as one), the program's lines carry all of its codes: "1620+1621".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

CODE = re.compile(r"(?P<function>[1-9]\d{3})\.{2,}(?P<name>\S.*)$")
KINDS = {"Actual": "spent", "Adopted": "budget", "Projected": "projected", "Proposed": "budget"}
TOTAL = re.compile(r"(sub-?|grand )?total\b", re.I)
NEAR = 20  # how far the right edge of an amount can be from the right edge of its column's heading
WIDEST = 50  # an amount in the tens of millions; names end before it


@dataclass
class Row:
    page: int
    row: int  # on the page
    name: str
    amounts: dict[int, Decimal]  # by column


@dataclass
class Program:
    rows: list[Row] = field(default_factory=list)
    total: dict[int, Decimal] = field(default_factory=dict)


def _headings(page) -> tuple[list[float], list[str]] | None:
    """The right edges and kinds of the spending table's columns."""
    for row in page:
        texts = [t for _, _, t in row]
        if texts[:3] == ["Actual", "Actual", "Adopted"] and "Staff" in texts:
            found = [(x1, KINDS[t]) for _, x1, t in row if t in KINDS]
            return [x for x, _ in found], [k for _, k in found]
    return None


def _programs(pages) -> tuple[list[Program], dict[int, Decimal], list[str]]:
    """The programs, the grand total by column, and what each column holds. The summary after the grand total repeats them."""
    out, kinds, program = [], [], Program()
    for number, page in enumerate(pages, 1):
        if not (found := _headings(page)):
            continue
        edges, kinds = found
        for i, row in enumerate(page):
            cells = {k: amount for k, edge in enumerate(edges) for _, x1, t in row if abs(x1 - edge) < NEAR and (amount := parse_amount(t)) is not None}
            name = " ".join(t for _, x1, t in row if x1 < edges[0] - WIDEST).rstrip("*")
            if not cells:
                continue
            if not TOTAL.match(name):
                program.rows.append(Row(number, i, name, cells))
            elif name.upper().startswith("GRAND"):
                return out, cells, kinds
            elif program.rows:  # and not the total of programs that have their own
                program.total = cells
                out.append(program)
                program = Program()
    return out, {}, kinds


def _codes(pages) -> list[tuple[str, str, Decimal]]:
    """(function, name, amount) from the table of the three parts of the budget, whose first amount is the whole."""
    out = []
    for page in pages:
        for row in page:
            code = CODE.match(row[0][2])
            amounts = [(i, amount) for i, (_, _, t) in enumerate(row) if t.startswith("$") and (amount := parse_amount(t)) is not None]
            if code and amounts:
                first, amount = amounts[0]
                out.append((code["function"], " ".join([code["name"], *(t for _, _, t in row[1:first])]), amount))
    return out


def _words(text: str) -> set[str]:
    return {w[:4] for w in re.findall(r"[a-z]{3,}", text.casefold())}


def _split(rows: list[tuple[str, Decimal]], codes: list[tuple[str, str, Decimal]]) -> list[int] | None:
    """Which code each row belongs to, if every code has rows next to each other that add up to it. Rows of zeros fit anywhere, so names decide."""
    best = (-1, None)

    def place(start: int, left: list[int], chosen: list[int]):
        nonlocal best
        if start == len(rows) and not left:
            alike = sum(len(_words(rows[i][0]) & _words(codes[c][1])) for i, c in enumerate(chosen))
            best = max(best, (alike, chosen), key=lambda x: x[0])
        for c in left:
            total = Decimal(0)
            for end in range(start, len(rows)):
                total += rows[end][1]
                if total == codes[c][2]:
                    place(end + 1, [x for x in left if x != c], chosen + [c] * (end + 1 - start))

    place(0, list(range(len(codes))), [])
    return best[1]


def _assign(programs: list[Program], codes: list[tuple[str, str, Decimal]], column: int) -> list[tuple[Row, str, str]]:
    """(row, function, the function's name), or nothing when the two tables do not agree."""
    out, next_code = [], 0
    for program in programs:
        total, first = program.total.get(column), next_code
        while next_code < len(codes) and (next_code == first or sum(c[2] for c in codes[first:next_code]) != total or not codes[next_code][2]):
            next_code += 1
        own = codes[first:next_code]
        if sum(c[2] for c in own) != total:
            return []
        chosen = _split([(r.name, r.amounts.get(column, Decimal(0))) for r in program.rows], own)
        together = "+".join(dict.fromkeys(c[0] for c in own)), " and ".join(dict.fromkeys(c[1] for c in own))
        out += [(r, *(own[chosen[i]][:2] if chosen else together)) for i, r in enumerate(program.rows)]
    return out


def _columns(pages, year: str) -> list[tuple[str, SchoolBudget]]:
    """(kind, column), from left to right: the spending of two years, then the budget of one, what it will come to, and the new budget."""
    programs, grand, kinds = _programs(pages)
    codes = _codes(pages)
    if not codes or kinds != ["spent", "spent", "budget", "projected", "budget"]:
        return []
    rows = _assign(programs, codes, len(kinds) - 1)
    out = []
    for column, (kind, before) in enumerate(zip(kinds, (3, 2, 1, 1, 0))):
        first = int(year[:4]) - before
        budget = SchoolBudget(f"{first}-{(first + 1) % 100:02}", stated=grand.get(column))
        for r, function, name in rows:
            if column in r.amounts:
                object_ = "490" if "BOCES" in r.name else ""  # the state's object for every BOCES service
                budget.lines.append(Line(r.page, function, object_, "", r.name, r.amounts[column], "", r.row))
                budget.names.setdefault(function, name)
        for program in programs:
            functions = {f for r, f, _ in rows if any(r is x for x in program.rows)}
            if len(functions) == 1 and column in program.total:
                budget.printed.setdefault(functions.pop(), set()).add(program.total[column])
        out.append((kind, budget))
    return out


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return {b.year: b for kind, b in _columns(readings[0], year) if kind == "budget"}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    return {b.year: b for kind, b in _columns(readings[0], year) if kind == "spent"}
