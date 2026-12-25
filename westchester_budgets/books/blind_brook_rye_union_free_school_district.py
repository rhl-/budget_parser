"""Blind Brook-Rye prints a page for each part of its budget, with the state's function above its lines and names for the objects.

    EXPENDITURES: Administrative Supervision & In-Service Training
                               2017-2018   2018-2019     2018-2019   2019-2020   Budget-to-      %
                                  Actual      Budget   Anticipated      Budget       Budget   Difference
    SUPERVISION
    2020
    Salary
      o  Administrative        1,642,584   1,639,232     1,626,549   1,729,705       90,473      5.5%
    Equipment -BMPRSS                  0       6,000         4,593       6,000            0      0.0%
              -BBMS                4,400       7,000         4,773       7,000            0      0.0%
    Total                      2,108,104   2,175,287     2,128,733   2,288,807      113,520      5.2%

Some lines have a function of their own after the name ("Liability 1910"). Two headings cover several functions
("2815/2820/2825", "9010-9060"), and there the name of the line tells which. A list of BOCES services that repeats
lines from the other pages has no function above it, and is left out.
"""
from __future__ import annotations

import re

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

TITLE = re.compile(r"^EXPENDITURES:")
YEAR = re.compile(r"20\d\d-20\d\d")
FUNCTION = re.compile(r"[1-9]\d{3}(?:[/-][1-9]\d{3})*")
OWN_FUNCTION = re.compile(r"(?P<name>.+) (?P<function>[1-9]\d{3})")
TOTAL = re.compile(r"^total\b", re.I)
SCHOOL = re.compile(r" ?-(?=[A-Z]+$)")  # "Equipment -BMPRSS", with the other schools below it
COLUMNS = 6  # five amounts and a percentage
INDENT = 5  # points

# Which function a line belongs to, under a heading that covers several.
WITHIN = {
    "2815/2820/2825": ((r"psychologist", "2820"), (r"social worker", "2825"), (r"", "2815")),
    "9010-9060": ((r"\bERS\b", "9010"), (r"\bTRS\b", "9020"), (r"social security", "9030"), (r"workers", "9040"), (r"unemployment", "9050"),
                  (r"incentive|waivers", "9089"), (r"welfare fund", "9070"), (r"health|dental", "9060"))}

# The book does not tell teachers' salaries from others the way the state does, so those have no object.
OBJECTS = ((r"^equipment\b(?!-)", "200"), (r"^contractual\b", "400"), (r"^supp(lies)? & mat", "450"), (r"^textbooks\b", "480"), (r"^BOCES\b", "490"),
           (r": principal$", "600"), (r": interest$", "700"))


def _first(rules, text: str) -> str:
    return next((value for pattern, value in rules if re.search(pattern, text, re.I)), "")


def _tidy(text: str) -> str:
    """A name without the mark in front of it ("o Overtime", "-BBMS") or the one after it ("Salaries:", "Insurance-")."""
    return re.sub(r"^(o |- ?)", "", text).rstrip(":- ")


def _years(rows) -> list[str]:
    """The years above the first four columns: two years ago, last year twice, and this year."""
    return next((found for row in rows if len(found := YEAR.findall(" ".join(w[2] for w in row))) == 4), [])


def _read(readings, year: str) -> dict[str, SchoolBudget]:
    start = int(year[:4])
    spent, before = (f"{y}-{(y + 1) % 100:02}" for y in (start - 2, start - 1))
    columns = {0: spent, 1: before, 3: year}  # the third is what last year was expected to come to
    out = {y: SchoolBudget(y) for y in columns.values()}
    for number, rows in enumerate(readings[0], 1):
        rows = [row for row in rows if row]
        if not any(TITLE.match(row[0][2]) for row in rows[:4]) or _years(rows) != [f"{y}-{y + 1}" for y in (start - 2, start - 1, start - 1, start)]:
            continue
        covers, margin = "", 0.0
        above: list[str] = []  # rows without amounts since the last one that had them
        group = ""  # what the indented rows are parts of
        block: list[Line] = []  # the lines since the function
        for i, row in enumerate(rows):
            text = " ".join(w[2] for w in row)
            if FUNCTION.fullmatch(text):
                covers, margin, group, block = text, row[0][0], "", []
                if len(text) == 4:
                    for budget in out.values():
                        budget.names.setdefault(text, " ".join(above[-1:]))
                above = []
                continue
            amounts = [parse_amount(w[2]) for w in row[-COLUMNS:-1]]
            if len(row) <= COLUMNS or None in amounts or not row[-1][2].endswith("%"):
                above.append(text)
                if TOTAL.match(text) and covers:
                    break  # the total of the page, with its name on the rows below
                continue
            if not covers:
                continue
            label = " ".join(w[2] for w in row[:-COLUMNS])
            if TOTAL.match(label):
                if label == "Total" and len({x.function for x in block}) == 1:  # not a part's subtotal, or the total of the page
                    for k, y in columns.items():
                        out[y].printed.setdefault(block[0].function, set()).add(amounts[k])
                above, group = [], ""
                continue
            own = OWN_FUNCTION.fullmatch(label)
            label = own["name"] if own else label
            if above:
                group = _tidy(above[-1])
            if row[0][0] - margin > INDENT:
                name = f"{group}: {_tidy(label)}" if group else _tidy(label)
            elif above:  # "Insurance-" and "Refund of Real" are the start of the name on the next row
                name = group + (": " if above[-1][-1] in ":-" else " ") + label
            else:
                name, group = SCHOOL.sub(": ", label), SCHOOL.split(label)[0]
            above = []
            function = own["function"] if own else _first(WITHIN[covers], name) if covers in WITHIN else covers
            object_ = "800" if function.startswith("90") else _first(OBJECTS, name)
            for k, y in columns.items():
                line = Line(number, function, object_, "", name, amounts[k], function, i)
                out[y].lines.append(line)
            block.append(line)
    return out


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return {y: b for y, b in _read(readings, year).items() if int(y[:4]) >= int(year[:4]) - 1 and b.lines}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    return {y: b for y, b in _read(readings, year).items() if int(y[:4]) == int(year[:4]) - 2 and b.lines}
