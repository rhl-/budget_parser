"""Bedford Central prints no account codes: a small table for each department, and one page with the state's functions by name.

                                  2023-2024     2024-2025     2025-2026     Increase/
                                    Actual        Budget        Budget     (Decrease)
    Human Resources
    Salaries                       $448,697      $450,200      $526,320       $76,120
    ...
      Total Human Resources      $1,003,029    $1,185,230    $1,266,210       $80,980

The page required by the state ("Administrative, Program, Capital Budget") gives the budget of each function,
so a department is the functions that add up to its total. Human Resources is Legal, Personnel and Public Information:
its lines are given to functions 1420-1480, because the book does not say how they split.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations

from ..municipal_pdf import _trailing_amounts
from ..school_pdf import Line, SchoolBudget

YEARS = re.compile(r"\b20\d\d-20\d\d\b")
DETAIL = re.compile(r"^Function Detail$", re.I)  # the summaries before it, of revenue too, add up to the same budget
REVENUE = re.compile(r"^Revenue Detail$", re.I)
BY_FUNCTION = re.compile(r"Administrative, Program, Capital Budget", re.I)
TOTAL = re.compile(r"^total\b\s*", re.I)

# The state's functions, by the names the book gives them. Two numbers are a range.
FUNCTIONS = [(re.compile(pattern, re.I), function) for pattern, function in (
    (r"board of education", "1010"), (r"district clerk", "1040"), (r"district meeting", "1060"), (r"chief school admin", "1240"),
    (r"business admin", "1310"), (r"auditing", "1320"), (r"treasurer", "1325"), (r"tax collector", "1330"), (r"purchasing", "1345"),
    (r"legal", "1420"), (r"human resources|personnel$", "1430"), (r"records management", "1460"), (r"public information", "1480"),
    (r"operation of plant", "1620"), (r"maintenance of plant", "1621"), (r"security of plant", "1622"), (r"storeroom", "1660"),
    (r"printing", "1670"), (r"data processing", "1680"), (r"unallocated insurance", "1910"), (r"association dues", "1920"),
    (r"judge?ments", "1930"), (r"refunds? on real property", "1964"), (r"boces admin", "1981-1983"),  # 1983 is their buildings
    (r"curriculum", "2010"), (r"school supervision", "2020"), (r"inservice", "2070"), (r"teaching.* regular school", "2110"),
    (r"special education|students with disabilities", "2250"), (r"\besl\b|\bell\b|english language", "2259"), (r"occupational", "2280"),
    (r"library", "2610"), (r"educational television", "2620"), (r"computer assisted", "2630"), (r"attendance", "2805"),
    (r"guidance", "2810"), (r"health services", "2815"), (r"psychological", "2820"), (r"social work", "2825"),
    (r"co-?curricular", "2850"), (r"interscholastic", "2855"), (r"district transp", "5510"), (r"garage", "5530"),
    (r"contract transp", "5540"), (r"transp.* boces", "5581"), (r"employee benefits", "9010-9089"), (r"debt service", "9700-9799"),
    (r"transfers?\b", "9901-9950"))]

# Accounts that are printed one by one, inside the departments above.
ACCOUNTS = [(re.compile(department), re.compile(pattern, re.I), function, object_) for department, pattern, function, object_ in (
    ("9010", r"employee retirement", "9010", "800"), ("9010", r"teacher retirement", "9020", "800"), ("9010", r"social security", "9030", "800"),
    ("9010", r"workers", "9040", "800"), ("9010", r"life insurance", "9045", "800"), ("9010", r"unemployment", "9050", "800"),
    ("9010", r"disability", "9055", "800"), ("9010", r"health|medic|dental|vision", "9060", "800"), ("9010", r"", "9089", "800"),
    ("9700", r"principal", "", "600"), ("9700", r"interest", "", "700"),
    ("9901", r"special aid", "9901", "950"), ("9901", r"capital", "9950", "900"),
    # The book does not tell teachers' salaries from others, or BOCES and tuition from other contracts, so those have no object.
    ("", r"equipment", "", "200"), ("", r"materials", "", "450"))]
USUAL = ("Salaries", "Equipment", "Contractual", "Materials and Supplies")


@dataclass
class Department:
    years: list[str]
    name: str = ""
    rows: list[tuple[int, int, str, dict[str, Decimal]]] = field(default_factory=list)  # page, row, label, amount by year
    total: dict[str, Decimal] = field(default_factory=dict)


def _label(words) -> str:
    return " ".join(w[2] for w in words).strip()


def _sums(department: Department) -> dict[str, Decimal]:
    return {y: sum((cells.get(y, Decimal(0)) for *_, cells in department.rows), Decimal(0)) for y in department.years}


def _titled(pages, title: re.Pattern) -> int | None:
    """The first page with this title."""
    return next((i for i, rows in enumerate(pages) if any(title.search(_label(r)) for r in rows[:4])), None)


def _departments(pages, first: int, last: int) -> list[Department]:
    out: list[Department] = []
    for number, rows in enumerate(pages[first:last], first + 1):
        table = None
        edges: list[float] = []
        for i, row in enumerate(rows):
            words, amounts = _trailing_amounts(row)
            label = _label(words)
            if len(years := YEARS.findall(_label(row))) == 3 and "Increase" in _label(row):
                table, edges = Department([f"{y[:4]}-{y[-2:]}" for y in years]), []
            elif table is None:
                continue
            elif not amounts:
                if not table.rows and not label.startswith("Actual"):
                    table.name = label
            elif len(amounts) >= 3:  # a row without a figure for the first year still has two and the change
                if len(amounts) == 4:
                    edges = edges or [x for x, _ in amounts]
                if not edges:
                    continue
                cells = {min(range(4), key=lambda k: abs(edges[k] - x)): v for x, v in amounts}
                cells = {y: cells[k] for k, y in enumerate(table.years) if k in cells}
                newest = table.years[-1]
                if TOTAL.match(label) or not label and table.rows and cells.get(newest) == _sums(table)[newest]:
                    table.name, table.total = table.name or TOTAL.sub("", label), cells
                    out.append(table)
                    table = None
                    continue
                if not label and table.rows and table.rows[-1][2] in USUAL[:-1]:  # one table lost the name of a row
                    label = USUAL[USUAL.index(table.rows[-1][2]) + 1]
                table.rows.append((number, i, label, cells))
    return out


def _functions(page) -> list[tuple[str, Decimal]]:
    """(function, budget) in the order of the page required by the state. An unknown name has no function."""
    out = []
    for row in page:
        words, amounts = _trailing_amounts(row)
        label = _label(words)
        if label and len(amounts) >= 2 and not TOTAL.match(label):
            out.append((next((f for pattern, f in FUNCTIONS if pattern.search(label)), ""), amounts[0][1]))
    return out


def _section(function: str) -> str:
    """The state's section of the chart of accounts: 13 is finance; 21, 22 and 23 are all teaching."""
    return "21" if function[:2] in ("22", "23") else function[:2]


def _match(departments: list[Department], functions: list[tuple[str, Decimal]]) -> list[tuple[str, Department]]:
    """Each department with the functions it covers: the only ones of one section that add up to its total."""
    left = [(f, v) for f, v in functions if f and v]
    out = []
    for department in departments:
        wanted = department.total.get(department.years[-1])
        found = [rows for section in sorted({_section(f) for f, _ in left})
                 for n in range(1, sum(_section(f) == section for f, _ in left) + 1)
                 for rows in combinations([x for x in left if _section(x[0]) == section], n) if sum(v for _, v in rows) == wanted]
        if len(found) == 1:
            out.append((_together([f for f, _ in found[0]], [f for f, v in functions if v]), department))
            left = [x for x in left if x not in found[0]]
    return out


def _together(covered: list[str], order: list[str]) -> str:
    """1420, 1430 and 1480 are 1420-1480 where they follow each other on the state's page; 2110 and 2280 are 2110+2280."""
    first, last = covered[0], covered[-1]
    if order[order.index(first):order.index(last) + 1] == covered:
        return first if first == last else f"{first[:4]}-{last[-4:]}"
    return "+".join(covered)


def _read(readings) -> dict[str, SchoolBudget]:
    """Every year the tables print. A department that does not fit the state's page is left out, and then the budget falls short."""
    pages = readings[0]
    first, last, listed = (_titled(pages, title) for title in (DETAIL, REVENUE, BY_FUNCTION))
    if None in (first, last, listed):
        return {}
    out: dict[str, SchoolBudget] = {}
    for covered, department in _match(_departments(pages, first, last), _functions(pages[listed])):
        for page, row, label, cells in department.rows:
            function, object_ = next(((f or covered, o) for d, pattern, f, o in ACCOUNTS if d.match(covered) and pattern.search(label)), (covered, ""))
            for year, amount in cells.items():
                budget = out.setdefault(year, SchoolBudget(year))
                budget.names.setdefault(covered, department.name)
                budget.lines.append(Line(page, function, object_, department.name, label, amount, function, row))
        for year, amount in department.total.items():
            # Printed totals are compared with the lines of a function, so a table that spans several has none to compare.
            if covered in {x.function for x in out[year].lines}:
                out[year].printed.setdefault(covered, set()).add(amount)
    return out


def read(readings, year: str) -> dict[str, SchoolBudget]:
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    return {y: b for y, b in _read(readings).items() if y in (year, before)}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    spent = f"{int(year[:4]) - 2}-{int(year[2:4]) - 1:02}"
    return {y: b for y, b in _read(readings).items() if y == spent}
