"""The Tarrytowns print two budgets and the change between them, in one table for each part of the three-part budget.

                                                     2026-2027   2025-2026   Change
    1010-400-00-0000   Board of Education contracts     37,000      36,000    1,000
                                         Subtotal       84,500      82,000    2,500

One year's book gives every account; another only a row for each function ("1010 Board Of Education"), and the same
function can stand in more than one part. The booklet for 2026-27 that can be fetched is the district's Spanish one.
"""
from __future__ import annotations

import re
from statistics import median

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

YEARS = re.compile(r"(20\d\d)-(?:20)?(\d\d)$")
CODE = re.compile(r"(?P<function>[1-9]\d{3})(?:-(?P<object>\d{3})(?:-[\dA-Z]+)*)?$")
COLUMNS = 3  # this year's budget, last year's, and the change
NEAR = 25  # how far an amount may end from the others in its column
LEAST = 3  # rows that make a table
SPANISH = re.compile(r"\b(?:de|del|y|para)\b", re.I)  # words that most Spanish names of accounts have


def _amounts(row) -> list[float]:
    """The right edges of the amounts that end a row."""
    out = []
    for _, x1, text in reversed(row[1:]):
        if parse_amount(text) is None:
            break
        out.insert(0, x1)
    return out


def _years(page) -> list[str]:
    """The school years above the table, from left to right."""
    found = {}
    for row in page:
        if CODE.match(row[0][2]) and _amounts(row):
            break
        found |= {f"{m[1]}-{m[2][-2:]}": x0 for x0, _, text in row if (m := YEARS.match(text))}
    return sorted(found, key=found.get)


def _edges(page) -> list[float]:
    """Where the three columns of amounts end, or nothing on a page without such a table."""
    ends = [edges[-COLUMNS:] for row in page if CODE.match(row[0][2]) and len(edges := _amounts(row)) >= COLUMNS]
    return [median(column) for column in zip(*ends)] if len(ends) >= LEAST else []


def read(readings, year: str) -> dict[str, SchoolBudget]:
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    out = {year: SchoolBudget(year), before: SchoolBudget(before)}
    for number, page in enumerate(readings[0], 1):
        page = [row for row in page if row]
        years, edges = _years(page), _edges(page)
        if not edges or sorted(years) != [before, year]:
            continue
        above, start = [], None  # the lines of the row above, and where its name starts
        for i, row in enumerate(page):
            cells, name = {}, []
            for x0, x1, text in row:
                column = min(range(COLUMNS), key=lambda k: abs(edges[k] - x1))
                amount = parse_amount(text) if abs(edges[column] - x1) < NEAR else None
                if amount is None:
                    name.append((x0, text))
                else:
                    cells[column] = amount
            code = CODE.match(row[0][2])
            if code and cells:
                words = " ".join(text for _, text in name[1:])
                above, start = [], name[1][0] if len(name) > 1 else None
                for column, y in enumerate(years):
                    if column in cells:
                        above.append(Line(number, code["function"], code["object"] or "", "", words, cells[column], code[0], i))
                        out[y].lines.append(above[-1])
            elif above and start is not None and not cells and abs(row[0][0] - start) < 2:  # the rest of a long name
                for line in above:
                    line.description += " " + " ".join(text for _, text in name)
            else:
                above = []
    if sum(bool(SPANISH.search(x.description)) for x in out[year].lines) > len(out[year].lines) / 4:
        out[year].remarks.append("The names of the lines are in Spanish, because this is the district's Spanish booklet.")
    return out if out[year].lines else {}
