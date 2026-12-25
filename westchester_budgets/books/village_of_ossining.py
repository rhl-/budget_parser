"""The Village of Ossining's budget books, from three accounting programs.

2013 to 2017   an account code (001.1230.0411) stands on a row of its own, its name and amounts on the next row
2018 to 2020   a fund and department (0011230), then an object (411), a shortened name and the amounts
2021 on        a long account number (001-1230-411000-0000-40), a name and the amounts

The books tell these tables apart from the same accounts sorted by department, and from summaries, by their headings.
The village's own footer is printed over the last row of many pages. Some fonts give the hyphen of an account number
as another character. A book of the newest kind without such a font, 2027's, is left to the shared reader.
The book of 2012 is a scan in which too many account codes were lost.
"""
from __future__ import annotations

import re
from decimal import Decimal

import pymupdf

from .. import municipal_pdf as shared
from ..municipal_pdf import Line, MunicipalBudget, Total

HYPHENS = str.maketrans("Ͳ‐‑", "---") | shared.MISMAPPED
FOOTER = re.compile(r"VILLAGE OF OSSINING, NY|(FY ?)?20\d\d ADOPTED BUDGET -.*|FY ?20\d\d|VILLAGE OF OSSINING, NY FY ?20\d\d ADOPTED BUDGET -.*")
STYLES = {  # which pages hold the table, and its account codes
    "own-row": (re.compile(r"BUD4050.* Account Table: "), re.compile(r"^(?P<fund>\d{3})\.(?P<function>\d{4})\.(?P<object>\d{4}(?:\.\d{4})?)\b")),
    "short-names": (re.compile(r"NEXT YEAR BUDGET (COMPARISON|LEVELS) REPORT.* PROJECTION: "), re.compile(r"^(?P<fund>\d{3})(?P<function>\d{0,6}) (?P<object>\d{3,6})\b(?=.*[A-Z])")),
    "long-numbers": (re.compile(r"VILLAGE OF OSSINING .*FUND (REVENUES|APPROPRIATIONS)\b"), re.compile(r"^(?P<fund>\d{3})-(?P<function>\d{4})-(?P<object>\d{6})-\d{4}-\d\d\b")),
}
DEPARTMENT = re.compile(r"^(?:Dept |0\d\d)?(?P<function>[1-9]\d{3}) (?P<name>[A-Z].*)$")
TITLE = re.compile(r"^(Type|Fund|Division|Dept|Group) \S+ ")
SIDE = re.compile(r"^Type ([RE]) ")
LAST_HEADING = re.compile(r"^(Description|Accounts Description|VILLAGE .* (ADOPTED|CHANGE)$)")
REPORT_PAGE = re.compile(r"(?:Page|\|P) (\d+)\b")
SHEET = re.compile(r"^(?P<fund>GENERAL|WATER|SEWER|SECTION 8|DEBT SERVICE)( FUND)? SUMMARY SHEET$")
SHEET_FUNDS = {"GENERAL": "001", "WATER": "002", "SEWER": "007", "SECTION 8": "008", "DEBT SERVICE": "011"}  # the same in every book
NEAR = 20  # points an amount may stand from the right edge of its column


def rows_of(page) -> list[list[tuple]]:
    """The page's rows as (x0, x1, text), without the village's footer."""
    lines: dict[tuple, list] = {}
    for w in page.get_text("words"):
        lines.setdefault(w[5:7], []).append(w)
    words = []
    for line in lines.values():
        if not FOOTER.fullmatch(" ".join(w[4] for w in line).translate(HYPHENS)):
            words += line
    placed = []
    for w in words:
        box = pymupdf.Rect(w[:4]) * page.rotation_matrix
        placed.append(((box.y0 + box.y1) / 2, box.x0, box.x1, re.sub(r"^(-?)\.(?=\d\d$)", r"\g<1>0.", w[4].translate(HYPHENS))))
    rows, middle = [], None
    for y, *word in sorted(placed):
        if middle is None or y - middle >= 4:
            rows.append([])
            middle = y
        rows[-1].append(tuple(word))
    return [sorted(r) for r in rows]


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def with_accounts(tables: list[tuple[int, list]], code: re.Pattern) -> list[tuple[int, list]]:
    """Leaves out the reports that sum up or repeat a part of another one: they list no account, or only accounts that the other lists."""
    reports, before = [], ("", 0)  # when the report was printed, and its page
    for number, rows in tables:
        m = REPORT_PAGE.search(" ".join(map(_text, rows[:5])))
        now = (REPORT_PAGE.sub("", _text(rows[0])), int(m[1])) if m else before
        if not reports or m and now != (before[0], before[1] + 1):
            reports.append([])
        before = now
        reports[-1].append((number, rows))
    accounts = [{m[0] for _, rows in report for r in rows if (m := code.match(_text(r)))} for report in reports]
    return [page for report, own in zip(reports, accounts) if own and not any(own < other for other in accounts) for page in report]


def _same_place(headings: list, before: list) -> bool:
    """The same words above the table as on the page before, but for one that a font garbles."""
    return len(headings) == len(before) and all(abs(a[0] - b[0]) <= 1 for a, b in zip(headings, before)) and sum(a[1] != b[1] for a, b in zip(headings, before)) <= 1


def _sheet_amounts(row: list[tuple]) -> list[tuple]:
    return [(w[1], v) for w in row if "$" in w[2] and (v := shared.parse_amount(w[2])) is not None]


def check_sheet(budget: MunicipalBudget, number: int, rows: list) -> None:
    """Compares a fund's lines with its summary sheet, whose last amounts are the adopted budget's.

    A fund can also spend savings from earlier years. Some books list them among the accounts, others only on this sheet.
    """
    title = next((_text(r).removesuffix(" SHEET") for r in rows[:3] if SHEET.match(_text(r))), None)
    if title is None and _text(rows[0]).startswith("ADOPTED ADOPTED") and any(_text(r).startswith("TAX RATE") for r in rows):
        title = "GENERAL FUND SUMMARY"  # in some books its title is a picture
    first = next((i for i, r in enumerate(rows) if _text(r).startswith("TOTAL APPROPRIATIONS") and _sheet_amounts(r)), None)
    if not title or first is None:
        return
    right, total = _sheet_amounts(rows[first])[-1]
    above = [w[2] for r in rows[:first] for w in r if right - 45 < w[1] <= right + 5]
    if "ADOPTED" not in above or [y for y in above if re.fullmatch(r"20\d\d", y)][:1] != [budget.year]:
        return
    savings, saving, financed = Decimal(0), False, total
    for row in rows[first + 1:]:
        label, here = _text(row), [v for x, v in _sheet_amounts(row) if abs(x - right) < NEAR]
        if label.startswith("APPROPRIATED"):
            saving = True
        elif re.match("SUBTOTAL|TOTAL|BALANCE OF|ESTIMATED", label):
            saving = False
        if saving:
            savings += sum(here)
        if label.startswith("AND OTHER FINANCING SOURCES") and here:
            financed = here[0]
            break
    fund, name = SHEET_FUNDS[SHEET.match(f"{title} SHEET")["fund"]], title.removesuffix(" SUMMARY").removesuffix(" FUND").capitalize() + " fund"
    spent, raised = ([x for x in budget.lines if (x.fund, x.side) == (fund, side)] for side in ("expense", "revenue"))
    spending, got = (sum(x.amount for x in lines) for lines in (spent, raised))
    if total != financed == spending:
        budget.remarks.append(f"{name}: page {number}, a summary, prints total spending of ${total:,.0f}, but lower down, and in the accounts, it is ${financed:,.0f}")
        total = financed
    budget.totals.append(Total(number, f"{name}: spending on its summary sheet", total, spending == total, lines=spent))
    revenue = financed if got == financed else financed - savings
    budget.totals.append(Total(number, f"{name}: revenue on its summary sheet", revenue, got == revenue, lines=raised))
    if got == revenue != financed:
        budget.remarks.append(f"{name}: the budget also uses ${savings:,.0f} of savings from earlier years, which the book does not list among its revenue accounts")


def read_tables(pages: list[tuple[int, list]], style: str, year: str) -> MunicipalBudget:
    """Reads the rows of the book's own tables, given with their page numbers."""
    code = STYLES[style][1]
    budget = MunicipalBudget(style, year)
    stack: list[tuple[Decimal, list]] = []
    side, waiting = "", None  # an account or a total whose amounts are still to come, on a later row or page
    last = None  # the headings and the column of the page before
    for number, rows in pages:
        first = max((i for i, r in enumerate(rows[:14]) if LAST_HEADING.match(_text(r))), default=-1) + 1
        headings = [(round(w[1]), w[2]) for r in rows[max(0, first - 3):first] for w in r]
        column = shared.adopted_column(rows, shared.year_pattern(year), code)
        if column is None and last and _same_place(headings, last[0]):
            column = last[1]  # too few amounts here to find the columns, or a garbled heading, but the headings have not moved
        if column is None:
            budget.skipped.append(number)
            continue
        last = headings, column
        _, right, heading, start = column
        budget.columns[heading] += 1
        for r in rows[:first]:
            if style == "own-row" and (m := SIDE.match(_text(r))):
                side = m[1]
        for row in rows[first:]:
            words, amounts = shared._trailing_amounts(row, start)
            if not any("." in w[2] for w in row[len(words):]):  # every amount has cents, so "SECTION 8" is a name
                words, amounts = row, []
            label = _text(words)
            if not amounts and (m := SIDE.match(label)):
                side = m[1]
            if not amounts and (m := DEPARTMENT.match(label)):
                budget.names.setdefault(m["function"], m["name"])
            total, m = re.match(r"totals?\b|grand total", label, re.I), code.match(label)
            if total or m:
                if waiting and not (m and waiting[1] and m[0] == waiting[1][0]):  # a new page can print a waiting code again
                    budget.unread.append((number, waiting[0]))
                waiting = (label, m)
            elif waiting and not TITLE.match(label) and not label.startswith("_"):
                waiting = (f"{waiting[0]} {label}".strip(), waiting[1])
            if not amounts:
                continue
            near = [v for x, v in amounts if abs(x - right + 5) < NEAR]
            if waiting and not near:  # a blank cell adds nothing
                budget.blank.append((number, _text(row)))
                waiting = None
                continue
            if len(near) != 1 or not waiting:
                budget.unread.append((number, _text(row)))
                waiting = None
                continue
            (label, m), waiting = waiting, None
            if m is None:
                budget.totals.append(Total(number, label, near[0]))
                shared._collapse(stack, budget.totals[-1])
                continue
            function = m["function"][:4].ljust(4, "0")
            money_in = side == "R" if style == "own-row" else function.startswith("0")
            line = Line(number, m["fund"], function, m["object"], label[m.end():].strip(), near[0], "", "revenue" if money_in else "expense")
            budget.lines.append(line)
            stack.append((line.amount, [line]))
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        pages = [(n, rows_of(p)) for n, p in enumerate(doc, 1)]
        pages = [(n, rows) for n, rows in pages if rows]
        for style, (sign, code) in STYLES.items():
            tables = [(n, rows) for n, rows in pages if sign.search(" ".join(map(_text, rows[:9])))]
            tables = with_accounts(tables, code)
            if len(tables) >= 10:
                if style == "long-numbers" and not any(set("Ͳ‐‑") & set(doc[n - 1].get_text()) for n, _ in tables):
                    return None
                budget = read_tables(tables, style, year)
                for number, rows in pages:
                    check_sheet(budget, number, rows)
                return budget
    return None
