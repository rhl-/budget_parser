"""The Town of Rye's budget books. (The City of Rye is another government.)

Two kinds are read here, and all have only a general fund:

* books made with a budget website, for 2024 and later. A long name is wrapped above and below the row its amounts stand on,
  and in some books so is the account number. Every department has its own table, with a total for each kind of
  spending and one for the department, and the front of the book adds them all up again;
* spreadsheets, before that: one page for each department, a code such as 1110.0502 on each line, and a schedule
  in front that lists every department's total.

Every total printed for the budget year is checked, and revenue with the savings used must equal spending.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf

from .. import book_errors
from ..municipal_pdf import (
    ROUNDING,
    Line,
    MunicipalBudget,
    Total,
    _collapse,
    _trailing_amounts,
    balanced,
    page_rows,
    parse_amount,
)

FUND = "A"
SAVINGS = "0599"  # the state's code for savings a budget uses
WRAPPED = 11.6  # points; lines of one cell stand closer than this, and rows stand further apart
MONEY = re.compile(r"-?\$[\d,]+|-")
SHARE = re.compile(r"-?[\d,.]+%|N/A")

# The books made with the budget website list revenue without account numbers, and the 2027 book prints none at all.
# These are the numbers the town's other books print for the same departments, lines and sources. (They give "Other
# Income" no number of its own, so it goes with other revenue.)
DEPARTMENTS = {
    "Legislative": "1010", "Judicial": "1110", "Executive": "1220", "Finance": "1315", "Auditor": "1320", "Tax": "1330", "Assessment": "1355",
    "Clerk": "1410", "Law": "1420", "Elections": "1450", "Operation of Buildings": "1620", "Central Communications": "1650", "Special Items": "1910",
    "Public Information": "1966", "Community Outreach Programs": "1968", "Veterans Services": "6510", "Parks": "7110",
    "Special Recreational Facilities": "7180", "Celebrations": "7550", "Highway Department": "7600", "Employee Benefits": "9000",
    "Transfer to Debt Service": "9710",
}
LINES = {  # these departments hold lines with numbers of their own
    "Special Items": {
        "Cyber Security Review": "1920", "Municipal Dues": "1920", "WMOA Meeting Host": "1920", "Judgements & Claims": "1930",
        "Taxes and Town Property": "1950", "Training": "1965", "Contingency": "1990", "Miscellaneous": "9070"},
    "Public Information": {"Administrator Professional Expenses": "1220", "Website Support Costs": "1967"},
    "Employee Benefits": {
        "Social Security": "9030", "Workers' Compensation": "9040", "Life Insurance": "9045", "Unemployment Insurance": "9050",
        "Disability Insurance": "9055", "Medical and Dental": "9060"},
    "Transfer to Debt Service": {"Interest/Principal on TOWN /RTP BAN": "9730", "Transfer to Capital Fund": "9950"},
}
SOURCES = {
    "Real Estate Taxes": "1001", "Payments in Lieu of Taxes (PILOT)": "1081", "Interest and Penalties": "1090", "Tax Collection Fees": "1232",
    "Town Clerk Fees": "1255", "Crawford Park Fees": "2001", "Earnings on Investments": "2401", "Rents-Government": "2412",
    "Fines and Forfeitures": "2610", "Sale of Property and recovery": "2660", "Other Revenue": "2770", "Other Income": "2770", "State Aid": "3001",
    "Mortgage Tax": "3005", "Mortagage tax": "3005", "Premium on Bonds": "5791",
}
NO_NUMBERS = "this book prints no account numbers; its departments are listed here under the numbers that the town's earlier books give them"
STATED_GAP = "the page of this book that says how much of the town's savings is used is a picture, so the amount is taken from its fund summary, as spending less revenue"
CALLED = 'the pages of this book head the budget column "{}", though the town publishes the book as its adopted budget'


@book_errors.checked
def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        front = " ".join(doc[n].get_text() for n in range(min(2, len(doc))))
        if "Rye Town Park" in front and "Commission" in front or "Rye Town Park Budget" in front:
            return None  # the park has a commission of its own, which the town and the city of Rye share, and a budget of its own
        if any(re.search(r"Expenditures? Summary", p.get_text()) for p in doc):
            budget = read_website_book(doc, year)
            budget.earlier = _earlier(doc, year)
            return budget
        return read_spreadsheet(doc, year) if any("Schedule of Appropriations" in p.get_text() for p in doc) else None


def _earlier(doc, year: str) -> list[MunicipalBudget]:
    """The budgets of the two years before, where this book prints them in full beside its own.

    The 2025 book leaves out the pages of two departments, the auditor and the special recreational facilities, and the
    2026 book prints that budget whole. A year that does not add up is not given.
    """
    past = [str(int(year) - back) for back in (1, 2)]
    printed = [y for y in past if any(re.search(rf"FY ?{y}\s+Budgeted", p.get_text()) for p in doc)]
    return [b for y in printed if len((b := read_website_book(doc, y)).lines) > 40 and not b.problems()]


# ---- books made with the budget website


@dataclass
class Row:
    page: int
    kind: str  # "row", "department" (a new one starts here) or "revenue" (the department's income follows)
    name: str
    code: str = ""
    amount: Decimal = Decimal(0)


def read_website_book(doc, year: str) -> MunicipalBudget:
    budget = MunicipalBudget("website-book", year)
    pages = [[(*w[:4], w[4]) for w in page.get_text("words")] for page in doc]
    events = [e for number, words in enumerate(pages, 1) for e in page_events(words, number, year)]
    add_up(budget, events)
    used = next(filter(None, (savings_used(words, number, year) for number, words in enumerate(pages, 1))), None)
    difference = next((e for e in events if e.name.startswith("Total Revenues Less Expenditures")), None)
    if used is None and difference:
        used = [Line(difference.page, FUND, SAVINGS, "", "Fund balance used", -difference.amount, "", "revenue")]
        budget.remarks.append(STATED_GAP)
    budget.lines += used or []
    if difference:
        gap = Total(difference.page, difference.name, difference.amount, lines=used or [])
        gap.matches = -gap.amount == sum(x.amount for x in gap.lines)
        budget.totals.append(gap)
    check_balance(budget)
    if not any(x.object for x in budget.lines):
        budget.remarks.append(NO_NUMBERS)
    return budget


def page_events(words: list[tuple], page: int, year: str) -> list[Row]:
    """The headings and the table rows of a page, from the top, with the amounts budgeted for the year."""
    printed = visual_lines(words)
    events = []
    for (*_, above), (y, _, text) in zip([(0, 0, ""), *printed], printed):
        if re.fullmatch(r"Expenditures? Summary", text):
            events.append((y, Row(page, "department", above)))
        elif re.fullmatch(r"Revenues (Summary|by Source)", text):
            events.append((y, Row(page, "revenue", "")))
    heads = sorted((w for w in words if w[4] in ("Category", "Name") and w[0] < 90), key=lambda w: w[1])
    for head, following in zip(heads, [*heads[1:], None]):
        region = [w for w in words if head[1] - 30 < w[1] and (following is None or w[1] < following[1] - 30)]
        events += table_rows(region, head, page, year)
    return [e for _, e in sorted(events, key=lambda e: e[0])]


def visual_lines(words: list[tuple]) -> list[tuple[float, float, str]]:
    """The printed lines among these words, as (middle, left edge, text), from the top."""
    rows: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        middle = (w[1] + w[3]) / 2
        if not rows or middle - rows[-1][0][0] > 3:
            rows.append([])
        rows[-1].append((middle, w[0], w[4]))
    return [(r[0][0], min(x for _, x, _ in r), " ".join(t for _, _, t in sorted(r, key=lambda w: w[1]))) for r in rows]


def table_rows(words: list[tuple], head: tuple, page: int, year: str) -> list[tuple[float, Row]]:
    """The rows of one table that have an amount in the column headed 'FY 2027 Budgeted'."""
    by_line: dict[int, list[tuple]] = {}
    values = [w for w in words if w[1] > head[1] and (MONEY.fullmatch(w[4]) or SHARE.fullmatch(w[4]))]
    for w in values:
        near = next((y for y in by_line if abs(y - w[1]) < 3), w[1])
        by_line.setdefault(near, []).append(w)
    full = {y: row for y, row in by_line.items() if len(row) >= 3 and any("$" in w[4] for w in row)}
    if not full:
        return []
    left = min(w[0] for row in full.values() for w in row if "$" in w[4]) - 1  # names and account numbers stand before this
    first = min(full)
    edges: list[float] = []
    for x in sorted(w[2] for row in full.values() for w in row if w[0] >= left):
        if not edges or x - edges[-1] > 4:
            edges.append(x)
    headings: dict[float, list[tuple]] = {}
    for w in words:
        if w[1] < first - 3 and w[0] >= left - 20 and (edge := next((e for e in edges if e >= w[2] - 3), None)):
            headings.setdefault(edge, []).append(w)
    titles = {e: " ".join(t for *_, t in visual_lines(ws)) for e, ws in headings.items()}
    column = [e for e, t in titles.items() if re.fullmatch(rf"FY ?{year} Budgeted", t)]
    if len(column) != 1:
        return []
    numbers = next((w[0] - 2 for w in words if w[4] == "Account" and abs(w[1] - head[1]) < 12), left)
    names = cells([w for w in words if w[1] > head[1] + 5 and w[0] < numbers and w[2] < left + 1])
    codes = cells([w for w in words if w[1] > head[1] + 5 and numbers <= w[0] and w[2] < left + 1])
    out = []
    for row in full.values():
        amount = [w for w in row if abs(w[2] - column[0]) <= 4]
        middle = (row[0][1] + row[0][3]) / 2
        name, code = (next((t for y, t in found if abs(y - middle) < 4), "") for found in (names, codes))
        if len(amount) == 1:
            out.append((middle, Row(page, "row", name, code.replace(" ", ""),
                                    parse_amount(amount[0][4]) or Decimal(0))))
    return out


def cells(words: list[tuple]) -> list[tuple[float, str]]:
    """The cells of one column, as (middle, text). A cell can hold several lines, and its row's amounts stand at its middle."""
    out: list[list[tuple[float, float, str]]] = []
    for y, x, text in visual_lines(words):
        if not out or y - out[-1][-1][0] > WRAPPED or abs(x - out[-1][-1][1]) > 5:  # a line set in further is another row
            out.append([])
        out[-1].append((y, x, text))
    return [((cell[0][0] + cell[-1][0]) / 2, " ".join(t for *_, t in cell)) for cell in out]


def add_up(budget: MunicipalBudget, events: list[Row]) -> None:
    """Files every line under its department, and compares every printed total with its lines."""
    start = next((i for i, e in enumerate(events) if e.kind == "department"), len(events))
    front, rest = events[:start], events[start:]
    names = [e.name for e in front]
    after = names.index("Total Revenues") + 1 if "Total Revenues" in names else 0
    # In the newer books the total of each kind of spending stands above its lines, not below. The fund summary names the kinds.
    kinds = set(names[after:names.index("Total Expenditures")]) if "Total Expenditures" in names[after:] else set()

    def total(row: Row, lines: list[Line]) -> None:
        budget.totals.append(compared(row.page, row.name.removesuffix(":"), row.amount, lines))

    department, income = "", False
    lines: list[Line] = []  # the department's
    kind: list[Line] = []  # those since the last total of a kind of spending
    opened: Row | None = None
    by_kind: dict[str, list[Line]] = {}
    sections: list[tuple[str, Decimal, list[Line]]] = []

    def close():
        nonlocal opened, kind
        if opened:
            total(opened, kind)
            by_kind.setdefault(opened.name, []).extend(kind)
        opened, kind = None, []

    for e in rest:
        if e.kind == "department":
            if e.name != department:
                department, lines = e.name, []
                kind = []
            income = False
        elif e.kind == "revenue":
            income = True
        elif income:
            continue  # the front of the book lists all revenue
        elif re.match(r"Total (Expenditures|Expense Objects)", e.name):
            close()
            total(e, lines)
            sections.append((department, e.amount, lines))
            lines = []
        elif m := re.fullmatch(r"Total (.*?):?", e.name):
            total(e, kind)
            by_kind.setdefault(m[1], []).extend(kind)
            kind = []
        elif e.name in kinds and not e.code:
            close()
            opened = e
        else:
            line = Line(e.page, FUND, *account(e, department), e.name, e.amount, "", "expense")
            if department == "Special Items" and line.function.startswith("90"):
                line.group = "General government"  # the town numbers these like its employee benefits
            if not e.name:
                budget.unread.append((e.page, f"no name found for {e.amount:,}"))
            lines.append(line)
            kind.append(line)
            budget.lines.append(line)
    for name, _, found in sections:
        codes = {x.function for x in found}
        if len(codes) == 1:
            budget.names.setdefault(codes.pop(), name)

    listed = set()
    for e in front:
        if e.name.startswith("Total Expenditures"):
            total(e, budget.lines)
        elif e.name in by_kind and e.name not in listed:
            listed.add(e.name)
            total(e, by_kind[e.name])
    departments = front[max((i for i, e in enumerate(front) if e.name == "Legislative"), default=len(front)):]
    left = [(name, compared(0, "", printed, found)) for name, printed, found in sections]
    for e in departments:  # their names differ a little from those over the tables, such as "Veteran Services"
        if e.name.startswith("Total"):
            break
        same = next((s for s in left if s[0][:3] == e.name[:3] and s[1].amount == e.amount), None)
        total(e, same[1].lines if same else [])
        if same:
            left.remove(same)
    revenue(budget, front, total)


def compared(page: int, name: str, amount: Decimal, lines: list[Line]) -> Total:
    """A printed total beside its lines. The town's software rounds each line, so a total can miss them by a dollar or two."""
    gap = amount - sum(x.amount for x in lines)
    near = abs(gap) <= ROUNDING and amount > 1000
    return Total(page, name, amount, not gap or near, lines[-1] if lines else None, list(lines), gap if near else Decimal(0))


def revenue(budget: MunicipalBudget, front: list[Row], total) -> None:
    """The last list of revenue by source in the front of the book that ends in a total."""
    ends = [i for i, e in enumerate(front) if re.match(r"Total Revenue(s|(s? Source)):?$", e.name)]
    if not ends:
        budget.unread.append((0, "no list of revenue found"))
        return
    end, begin = ends[-1], ends[-1]
    while begin and not front[begin - 1].name.startswith(("Total", "Beginning", "Ending")) and front[begin - 1].name in SOURCES:
        begin -= 1
    lines = [Line(e.page, FUND, SOURCES[e.name], "", e.name, e.amount, "", "revenue") for e in front[begin:end]]
    budget.lines += lines
    for i in ends:
        total(front[i], lines)


def account(row: Row, department: str) -> tuple[str, str]:
    """(function, object) of a line, from its account number or, where the book prints none, from its name and department."""
    if m := re.fullmatch(r"A-(\d{4})-(\d{4}[a-z]?)", row.code):
        return m[1], m[2]
    return LINES.get(department, {}).get(row.name) or DEPARTMENTS.get(department, ""), ""


def savings_used(words: list[tuple], page: int, year: str) -> list[Line] | None:
    """The savings that balance the budget, from the statement of revenue and expenditures."""
    text = visual_lines(words)
    if not any(t.startswith("Appropriated Fund Balance") for *_, t in text):
        return None
    amounts = [w for w in words if re.fullmatch(r"[\d,]{5,}|-", w[4])]
    years = [w for w in words if re.fullmatch(rf"FY ?{year}", w[4])]
    total = next(y for y, _, t in text if t.startswith("Total Appropriations"))
    # The year also stands in the heading of the change from the year before, to the right of its own column.
    totals = sorted((w for w in amounts if abs((w[1] + w[3]) / 2 - total) < 3), key=lambda w: w[2])
    if not years or not totals:
        return None
    column = min(totals, key=lambda w: abs((w[0] + w[2]) / 2 - (years[0][0] + years[0][2]) / 2))[2]
    out = []
    for y, name in cells([w for w in words if w[2] < totals[0][0]]):
        found = [w for w in amounts if abs(w[2] - column) < 8 and abs((w[1] + w[3]) / 2 - y) < 5]
        if name.startswith("Appropriated") and len(found) == 1:
            out.append(Line(page, FUND, SAVINGS, "", name, parse_amount(found[0][4]) or Decimal(0), "", "revenue"))
    return out


def check_balance(budget: MunicipalBudget) -> None:
    """A budget must balance, and every line must be in a total. The savings are proven by the balance itself."""
    if not (even := FUND in balanced(budget.lines)):
        sides = [sum(x.amount for x in budget.lines if x.side == side) for side in ("revenue", "expense")]
        budget.unread.append((0, f"revenue and savings of {sides[0]:,} do not equal spending of {sides[1]:,}"))
    covered = {id(x) for t in budget.totals if t.matches for x in t.lines}
    budget.uncovered = [x for x in budget.lines if id(x) not in covered and x.amount and not (even and x.function == SAVINGS)]


# ---- spreadsheets

CODE = re.compile(r"\b(?P<function>\d{4})[.-](?P<object>\d{3,4})\b")
NUMBERS = re.compile(r"(?P<name>.*?)(?: Page ?(?P<page>\d+)| (?P<source>[1-5]\d{3}))")  # these stand before the amounts and are none


@dataclass
class Department:
    """One row of the schedule of appropriations, and the lines found on the department's own page."""

    page: int
    name: str
    amount: Decimal
    lines: list[Line] = field(default_factory=list)

    def headed(self, text: str) -> bool:
        """Whether this is the heading of its page. The schedule says 'Highway Department' and 'Veterans Service' for some."""
        return bool(text) and (self.name.startswith(text) or text.startswith(self.name) or text.endswith(f" {self.name}"))


def read_spreadsheet(doc, year: str) -> MunicipalBudget:
    budget = MunicipalBudget("department-schedules", year)
    scheduled: list[Department] = []
    here: Department | None = None
    following = 0  # the place in the schedule after this department
    stack: list[tuple[Decimal, list[Line]]] = []
    everything = None
    called = Counter()
    for number, page in enumerate(doc, 1):
        rows = page_rows(page)
        text = [" ".join(w[2] for w in r) for r in rows]
        column = budget_column(rows, year)
        if column is None:
            continue
        left, right, title = column
        called[title] += 1
        income = any(t == "Schedule of Revenues" for t in text)
        heading = ""
        for row, whole in zip(rows, text):
            before = next((n for n in range(1, len(row)) if NUMBERS.fullmatch(" ".join(w[2] for w in row[:n + 1]))), 0)
            words, amounts = _trailing_amounts(row[before + 1:]) if before else _trailing_amounts(row)
            words = row[:before + 1] + words if before else words
            label = " ".join(w[2] for w in words).removesuffix("$").strip()
            value = [v for x, v in amounts if left < x <= right]
            if not amounts:
                if (begun := next((i for i, d in enumerate(scheduled) if i >= following and d.headed(label)), None)) is not None:
                    here, following = scheduled[begun], begun + 1  # the pages keep the order of the schedule
                heading = label
                continue
            if heading.startswith("Total "):
                label = f"{heading} {label}"  # a long name, wrapped above its amounts
            heading = ""
            if not value or not label:
                continue
            if len(value) > 1:
                budget.unread.append((number, whole))
            elif (m := NUMBERS.fullmatch(label)) and m["page"]:
                if not label.startswith("Total"):
                    scheduled.append(Department(number, m["name"], value[0]))
            elif label.startswith("Appropriated"):
                budget.lines.append(Line(number, FUND, SAVINGS, "", label, value[0], "", "revenue"))
            elif label == "Total Appropriations":
                everything = Total(number, label, value[0])
            elif income and m:
                budget.lines.append(Line(number, FUND, m["source"], "", m["name"], value[0], "", "revenue"))
            elif income and label.startswith("Total"):
                budget.totals.append(compared(number, label, value[0], [x for x in budget.lines if x.side == "revenue" and x.function != SAVINGS]))
            elif (m := CODE.search(label)) or value[0] and here and here.lines and not re.match("Total|Page", label):
                # A line printed without its number belongs with the ones above it.
                line = Line(number, FUND, *((m["function"], m["object"], label[:m.start()].strip()) if m else (here.lines[-1].function, "", label)), value[0], "", "expense")
                if here and here.name == "Special Items" and line.function.startswith("90"):
                    line.group = "General government"  # the town numbers these like its employee benefits
                budget.lines.append(line)
                stack.append((line.amount, [line]))
                if here:
                    here.lines.append(line)
            elif label.startswith("Total") and stack:
                total = Total(number, label, value[0])
                budget.totals.append(total)
                _collapse(stack, total)
            elif value[0] and stack:  # an amount that belongs to no account
                budget.unread.append((number, whole))
    for d in scheduled:
        budget.totals.append(compared(d.page, d.name, d.amount, d.lines))
        if len(codes := {x.function for x in d.lines}) == 1:
            budget.names[codes.pop()] = d.name
    spent = [x for x in budget.lines if x.side == "expense"]
    budget.totals.append(compared(everything.page, everything.label, everything.amount, spent) if everything else Total(0, "no total appropriations found", Decimal(-1)))
    check_balance(budget)
    title = called.most_common(1)[0][0] if called else "Adopted"
    if title != "Adopted":
        budget.remarks.append(CALLED.format(f"{year} {title} Budget"))
    return budget


def budget_column(rows: list[list[tuple]], year: str) -> tuple[float, float, str] | None:
    """(left, right, title) of the budget year's column. The last one, where a book prints several stages of its year."""
    for n, row in enumerate(rows):
        years = [w for w in row if re.fullmatch(r"20\d\d", w[2])]
        if len(years) < 3 or not (own := [w for w in years if w[2] == year]):
            continue
        middle = (own[-1][0] + own[-1][1]) / 2
        edges: list[float] = []
        for x in sorted(x for r in rows[n + 1:] if len(a := _trailing_amounts(r)[1]) >= 3 for x, _ in a):
            if not edges or x - edges[-1] > 14:
                edges.append(x)
            else:
                edges[-1] = x
        after = [i for i, e in enumerate(edges) if e >= middle]
        if not after:
            return None
        right = edges[after[0]]
        left = edges[after[0] - 1] if after[0] else right - 70
        near = [r for r in rows[max(0, n - 2):n + 3] if r is not row]
        titles = [w[2] for r in near for w in r if w[2] in ("Adopted", "Proposed", "Preliminary", "Tentative") and abs((w[0] + w[1]) / 2 - middle) < 20]
        return left + 1, right + 1, titles[0] if titles else "Adopted"
    return None
