"""Mount Pleasant's budget is published as slides: the instructional budget presentation of each March.

    Expenditure Assumptions (as of March 19, 2025)          2025-2026 Budget Summary
                   2024-2025     2025-2026                                2025-2026     2024-2025
    Supervision   $ 1,886,946   $ 1,897,675                General Support  $ 8,226,463   $ 8,131,141

A few slides list teaching and busing by function, by name and without the state's codes. One slide sums up the whole
budget in five areas. The areas that these slides do not break down are read as one line each, from that summary.
"""
from __future__ import annotations

import re

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

YEARS = re.compile(r"(20\d\d)-20(\d\d)$")
DETAIL = re.compile(r"^Expenditure Assumptions")
SUMMARY = re.compile(r"^20\d\d-20\d\d Budget Summary$")
NEAR = 30  # how far an amount may end from the end of its column's heading

# The state's function for each name on the slides.
FUNCTIONS = {
    "curriculum development": "2010", "supervision": "2020", "regular education": "2110", "special education": "2250",
    "contractual services - special schools": "2330", "library and av": "2610", "computer assisted": "2630", "guidance": "2810",
    "health": "2815", "psychological/ social work": "2820", "psychological/social work": "2820", "co-curricular": "2850",
    "athletics": "2855", "district": "5510", "contract": "5540", "boces": "5581",
}
# The areas of the summary. The state has no function for a whole area, so these are the first numbers of each.
AREAS = {"general support": "1000", "instruction": "2000", "transportation": "5000", "benefits": "9000", "undistributed": "9900"}


def _columns(page) -> dict[str, float]:
    """Where the heading of each school year ends; the newer year can be on either side."""
    for row in page:
        found = {f"{m[1]}-{m[2]}": x1 for _, x1, text in row if (m := YEARS.match(text))}
        if len(found) == 2 and len(row) == 2:
            return found
    return {}


def _rows(page, columns: dict[str, float]):
    """Each row of amounts: its place on the page, its whole name, and its amounts by year."""
    parts = []
    for i, row in enumerate(page):
        cells, name = {}, []
        for x0, x1, text in row:
            year = min(columns, key=lambda y: abs(columns[y] - x1))
            if abs(columns[year] - x1) < NEAR and (amount := parse_amount(text)) is not None:
                cells[year] = amount
            elif not cells and text != "$":
                name.append(text)
        parts.append((i, name, cells))
    out = []
    for k, (i, name, cells) in enumerate(parts):
        if cells:
            # Without a name of its own, the row stands between the two halves of a long one.
            out.append((i, name or list(parts[k - 1][1] if k else []), cells))
        elif out and not (k + 1 < len(parts) and parts[k + 1][2] and not parts[k + 1][1]):
            out[-1][1].extend(name)
    return [(i, " ".join(name), cells) for i, name, cells in out]


def read(readings, year: str) -> dict[str, SchoolBudget]:
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    detail, areas = [], []
    for number, page in enumerate(readings[0], 1):
        page = [row for row in page if row]
        title = " ".join(text for _, _, text in page[0]) if page else ""
        kind = (detail, FUNCTIONS) if DETAIL.match(title) else (areas, AREAS) if SUMMARY.match(title) else None
        columns = _columns(page) if kind else {}
        if sorted(columns) != [before, year]:
            continue
        found, functions = kind
        for i, name, cells in _rows(page, columns):
            if function := functions.get(name.lower()):
                found += [(y, Line(number, function, "", "", name, amount, "", i)) for y, amount in cells.items()]
    if not detail or not areas:
        return {}
    out = {y: SchoolBudget(y, names={AREAS[x.description.lower()]: x.description for _, x in areas}) for y in (year, before)}
    listed = {x.function[0] for _, x in detail}
    for y, line in detail + [(y, x) for y, x in areas if x.function[0] not in listed]:
        out[y].lines.append(line)
    return out
