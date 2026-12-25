"""Katonah-Lewisboro prints a page for each program: prose on the left, and its accounts on the right of the same rows.

                                            2022-2023  2023-2024  2024-2025  2025-2026  CHANGE IN
    PURCHASING       RESOURCES REQUIRED       ACTUAL     ACTUAL     BUDGET     BUDGET     BUDGET
    prose ...        1345-430-10 TRAVEL             -         28         50         50          -

So a row's account starts at the last code printed on it, and its amounts belong to the years above them.
"""
from __future__ import annotations

import re
from statistics import median

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

YEARS = re.compile(r"(20\d\d)-(?:20)?(\d\d)$")
CODE = re.compile(r"(?P<function>[1-9]\d{3})(?:&\d{4})*[-.](?P<object>\d{3})(?:&\d{3})?(?:-\S+)*,?$")  # "1310-402&417" is two accounts
SPLIT_CODE = re.compile(r"[1-9]\d{3}(?: & \d{4})+ -\d{3}-\d\d\b")  # "1620 & 1621 & 1622 -200-10"
MORE_CODES = re.compile(r"^(?:&|,|\d{3}(?:-\d\d)?\b|[1-9]\d{3}-[\d-]+|\s)+")  # and "2110-112, 2110-120 & 2110-125-15" three
SUMMARY = re.compile(r"\d+\. (?P<function>[1-9]\d{3}) (?P<name>[A-Z].*?)(?= -?\(?\$?\d[\d,]*\)? | - )")
INDENT = 25  # some codes start this much further left than the others
YEARS_OF_ACTUALS = 2  # the first columns; the other two are budgets


def _headings(page) -> list[tuple[float, str]]:
    """(right edge, school year) of the four columns of amounts, or nothing on a page without such a table."""
    for row in page:
        found = [(x1, f"{m[1]}-{m[2]}") for _, x1, t in row if (m := YEARS.match(t))][-4:]
        if len(found) == 4 and all(int(b[1][:4]) == int(a[1][:4]) + 1 for a, b in zip(found, found[1:])):
            # Some books center the years, so that the amounts end further right than they do.
            full = [r[-5:] for r in page if len(r) > 5 and all(parse_amount(t) is not None for _, _, t in r[-5:])]
            shift = median(r[k][1] - found[k][0] for r in full for k in range(4)) if full else 0
            return [(x + shift, year) for x, year in found]
    return []


def _cells(row, headings) -> dict[int, object]:
    """The amounts under the years, by column."""
    wide = headings[1][0] - headings[0][0]
    out = {}
    for _, x1, text in row:
        column = min(range(len(headings)), key=lambda k: abs(headings[k][0] - x1))
        if abs(headings[column][0] - x1) < wide / 2 and (amount := parse_amount(text)) is not None:
            out[column] = amount
    return out


def _join_code(row) -> list[tuple]:
    """Puts back together a code for several functions that was read as several words."""
    texts = [t for _, _, t in row]
    for i in range(len(row)):
        if m := SPLIT_CODE.match(" ".join(texts[i:])):
            end = i + m[0].count(" ") + 1
            return [*row[:i], (row[i][0], row[end - 1][1], "".join(texts[i:end])), *row[end:]]
    return row


def _left_edge(page) -> float | None:
    """Where the codes of the table begin. The prose mentions codes too, but only the table's own stand in line."""
    starts = [x0 for row in page for x0, _, t in row if CODE.match(t)]
    return max(starts, key=lambda x: (sum(abs(x - y) < 5 for y in starts), x), default=None)


def _accounts(page, headings):
    """(row, code, code as printed, name, amounts by column) of every line of a page's table."""
    if (edge := _left_edge(page)) is None:
        return
    names_end = headings[0][0] - (headings[1][0] - headings[0][0]) / 2
    rows = []
    for row in page:
        table = [w for w in row if w[0] >= edge - INDENT]
        start = next((k for k, w in enumerate(table) if CODE.match(w[2])), None)
        code = CODE.match(table[start][2]) if start is not None else None
        table = table[start + 1:] if code else [w for w in table if w[0] >= edge]
        name = " ".join(t for _, x1, t in table if x1 < names_end or parse_amount(t) is None)
        if not code and any(t.endswith("TOTAL") for _, _, t in row):
            name = "TOTAL"  # which can stand to the left of the codes
        more = MORE_CODES.match(name)
        printed = f"{code[0]} {more[0] if more else ''}".rstrip(" ,:") if code else ""
        rows.append((code, printed, name[more.end():] if more else name, _cells(table, headings)))
    above = None  # the account that a named line without a code is a part of
    for i, (code, printed, name, cells) in enumerate(rows):
        following = rows[i + 1] if i + 1 < len(rows) else (None, "", "", {})
        if name == "TOTAL":
            above = None
        elif code:
            above = code, printed
            if cells:
                # A line for several accounts can have its name, or a list of names, below it.
                below = next((r for r in rows[i + 1:] if any(r)), following)
                yield i, code, printed, name or ("" if below[0] or below[3] else below[2]), cells
        elif cells and following[0] and not following[3]:
            yield i, *following[:3], cells  # amounts that stand a little above their account
        elif cells and above and re.search("[A-Za-z]", name):
            yield i, *above, name, cells


def _columns(pages) -> list[SchoolBudget]:
    """Every column of the program pages, from left to right."""
    out: list[SchoolBudget] = []
    before = None
    for number, page in enumerate(pages, 1):
        if not (headings := _headings(page)):
            continue
        page = [_join_code(row) for row in page]
        accounts = list(_accounts(page, headings))
        amounts = [(code, cells) for _, _, code, _, cells in accounts]
        if amounts == before:  # one book holds the same page twice
            continue
        before = amounts or before
        for i, code, printed, name, cells in accounts:
            out = out or [SchoolBudget(year) for _, year in headings]
            for column, amount in cells.items():
                out[column].lines.append(Line(number, code["function"], code["object"], "", name, amount, printed, i))
    detailed = {x.function for b in out for x in b.lines}
    for number, i, function, name, cells in _summary(pages, [b.year for b in out]):
        if function not in detailed:  # its own page was left out of the book
            for column, amount in cells.items():
                out[column].lines.append(Line(number, function, "", "", name, amount, function, i))
    return out


def _summary(pages, years):
    """The rows for a single function in the summary: "3. 7140 RECREATION 0 13,150 26,000 26,000 0"."""
    for number, page in enumerate(pages, 1):
        headings = _headings(page)
        if [year for _, year in headings] != years:
            continue
        for i, row in enumerate(page):
            m = SUMMARY.match(" ".join(t for _, _, t in row))
            cells = _cells(row[2:], headings)
            if m and not m["function"].endswith("00") and any(cells.values()):
                yield number, i, m["function"], m["name"], cells


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return {b.year: b for b in _columns(readings[0])[YEARS_OF_ACTUALS:]}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    return {b.year: b for b in _columns(readings[0])[:YEARS_OF_ACTUALS]}
