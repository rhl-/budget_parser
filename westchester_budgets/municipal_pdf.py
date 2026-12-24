"""Read adopted city, town and village budgets, whatever columns they print.

These books share no template, but they share habits: one account code per line,
amounts aligned on their right edge under a heading, and totals below the lines
they add up. So nothing here is a fixed position:

* the adopted column is the one whose own heading names the budget year and
  calls it adopted or final;
* every printed total must equal the lines above it. A budget whose lines are
  not all covered by a matching total is not verified.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf

GENERAL_FUNDS = ("A", "001", "010")
ROUNDING = 2  # dollars a printed total may miss its lines by; reported, not hidden
AMOUNT = re.compile(r"^(-?)\$?(\(?)(-?)\$?([1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d*)(\.\d\d)?(\)?)$")
FILLER = re.compile(r"^(\$|\*+|%|[\d,.()-]+%|#DIV/0!|#VALUE!)$")
STAGE = re.compile(r"\b(adopt|adopted|final|budget)\b", re.I)
OTHER_STAGE = re.compile(
    r"actual|revised|request|tentative|recommend|propos|manager|prelim|amended|adjusted|"
    r"original|projected|ytd|to date|varian|change|incr|decr|delta|%|\bvs\b|\bvar\b", re.I)
FURNITURE = re.compile(r"Prepared|Fiscal Year:|Alt\. Sort|Report Date|FYE |FINAL BUDGET -", re.I)
DEPARTMENT = re.compile(r"^(?:Dept |[A-Z]{1,2} ?)(?P<function>\d{4})(?: -)? (?P<name>[A-Z].*)$")
TOTAL = re.compile(r"\btotals?\b", re.I)


@dataclass(frozen=True)
class Style:
    name: str
    sign: str  # text that identifies the style, on any page
    code: str  # account code; groups fund, function and (optional) object
    skip_page: str = r"(?!)"  # pages that repeat lines in another arrangement
    skip_row: str = r"(?!)"  # rows that repeat lines printed elsewhere
    noise: str = r"(?!)"  # words to drop before reading a row
    wraps: bool = False  # amounts can print a row, or a page, below their account code
    uncoded: str = r"(?!)"  # lines printed with no account code
    inherit: bool = False  # ".110 Stipend" belongs to the account code printed above it


STYLES = (
    Style("kvs", r"BUD40\d\d", r"\b(?P<fund>[A-Z]{1,3}\d?|\d{3})\.(?P<function>\d{4})\.(?P<object>\d{4}(?:\.\d{4})?)\b",
          noise=r"^[0A]{3,4}(\.[0A]{3,4}){2,}$", skip_page=r"Account Table: 100'S", wraps=True),
    Style("munis", r"\bORG\s+OBJ\s+PROJ\b", r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{3,4}[A-Z]?) (?P<object>\d{3,6})\b"),
    Style("numbered-funds", r"\b0\d\d\.\d{4}\.\d{3}\b", r"\b(?P<fund>\d{3})\.(?P<function>\d{4})\.(?P<object>\d{3})\b"),
    Style("dotted-objects", r"\b[A-Z]{1,2}\d{4} \.\d{3}\b",
          r"^(?P<fund>[A-Z]{1,2})(?P<function>\d{4})(?: ?\.(?P<object>\d{3}))?\b", inherit=True),
    Style("lettered-funds", r"\b[A-Z]{1,2} ?\d{4}\.\d{3}\b",
          r"^(?:sal )?(?P<fund>[A-Z]{1,2})[ .]?(?P<function>\d{4})(?: ?\.(?P<object>\d{1,4}))?\b",
          skip_page=r"SALAR(Y|IES) (SCHEDULE|DETAIL)|PERSONNEL SCHEDULE",
          uncoded=r"^Provision for Uncollected",
          skip_row=r"^Total$|Included in Employee Benefits"),
)


def parse_amount(text: str) -> Decimal | None:
    if text in ("-", "$-", "$0"):
        return Decimal(0)
    m = AMOUNT.match(text)
    if not m or bool(m[2]) != bool(m[6]):
        return None
    value = Decimal(m[4].replace(",", "") + (m[5] or ""))
    return -value if m[1] or m[2] or m[3] else value


@dataclass
class Line:
    page: int
    fund: str
    function: str
    object: str
    description: str
    amount: Decimal
    heading: str
    side: str = ""
    group: str = ""  # what the line pays for, where the reader knows it


@dataclass
class Total:
    page: int
    label: str
    amount: Decimal
    matches: bool = False
    off_by: Decimal = Decimal(0)  # rounding in the book: its total less its lines


@dataclass
class MunicipalBudget:
    style: str
    year: str
    lines: list[Line] = field(default_factory=list)
    totals: list[Total] = field(default_factory=list)
    unread: list[tuple[int, str]] = field(default_factory=list)
    blank: list[tuple[int, str]] = field(default_factory=list)  # accounts printed with no amounts
    uncovered: list[Line] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)  # pages with accounts but no adopted column
    names: dict[str, str] = field(default_factory=dict)  # department names by function code
    columns: Counter = field(default_factory=Counter)

    def problems(self) -> list[str]:
        out = [f"page {p}: unread row: {t}" for p, t in self.unread]
        out += [f"page {t.page}: {t.label}: printed {t.amount:,} does not match the lines above it"
                for t in self.totals if not t.matches]
        out += [f"page {x.page}: {x.fund}{x.function}.{x.object} {x.amount:,} is in no total" for x in self.uncovered]
        return out


def page_rows(page) -> list[list[tuple]]:
    """Words as (x0, x1, text), grouped into printed rows, on turned pages too."""
    words = []
    for w in page.get_text("words"):
        box = pymupdf.Rect(w[:4]) * page.rotation_matrix
        words.append(((box.y0 + box.y1) / 2, box.x0, box.x1, w[4]))
    rows, middle = [], None
    for y, x0, x1, text in sorted(words):
        if middle is None or y - middle >= 4:
            rows.append([])
            middle = y
        rows[-1].append((x0, x1, text))
    return [sorted(r) for r in rows]


def year_pattern(year: str) -> re.Pattern:
    """'2027' matches 2027; '2026-27' matches 2026-2027, 2026/27 and FY 2027."""
    if "-" not in year:
        return re.compile(rf"\b{year}\b")
    start, end = year[:4], year[:2] + year[-2:]
    return re.compile(rf"\b{start}\s*[-/]\s*(?:{end}|{end[2:]})\b|(?<![-/\d]){end}\b(?!\s*[-/])")


def _trailing_amounts(row, start: float = 0):
    """The amounts at the right of a row, and the label words before them."""
    cut = len(row)
    while cut and row[cut - 1][1] >= start and (parse_amount(row[cut - 1][2]) is not None or FILLER.match(row[cut - 1][2])):
        cut -= 1
    amounts = [(x1, parse_amount(t)) for _, x1, t in row[cut:] if parse_amount(t) is not None]
    return row[:cut], amounts


def _is_heading(row, start: float = 0) -> bool:
    """True when what looks like amounts is a row of years: '2027 2026 2025'. ('2,000' is an amount.)"""
    numbers = [w[2] for w in row[len(_trailing_amounts(row, start)[0]):] if not FILLER.match(w[2])]
    return bool(numbers) and all(re.fullmatch(r"(19|20)\d\d", n) for n in numbers)


def _is_data(row, code: re.Pattern) -> bool:
    """True for a row of the table itself, not for a heading such as '2027 2026'."""
    words, amounts = _trailing_amounts(row)
    if code.search(" ".join(w[2] for w in words)):
        return True
    return len(amounts) >= 2 and not _is_heading(row)


def adopted_column(rows, year: re.Pattern, code: re.Pattern):
    """(left, right, heading, first amount) of the adopted column on this page, or None."""
    coded = [i for i, r in enumerate(rows) if code.search(" ".join(w[2] for w in r))]
    first = coded[0] if coded else next((i for i, r in enumerate(rows) if _is_data(r, code)), None)
    if first is None:
        return None
    table = [a for r in rows[first:] if len(a := _trailing_amounts(r)[1]) >= 2]
    edges = sorted(x for a in table for x, _ in a)
    if not edges:
        return None
    groups = [[edges[0]]]
    for x in edges[1:]:
        groups[-1].append(x) if x - groups[-1][-1] < 14 else groups.append([x])
    groups = [g for g in groups if len(g) >= max(1, len(table) // 8)]
    header = [w for r in rows[max(0, first - 9):first] for w in r
              if not FURNITURE.search(" ".join(w[2] for w in r))]
    found = []
    for i, g in enumerate(groups):
        right = max(g)
        left = max(groups[i - 1]) if i else right - 75
        text = " ".join(t for x0, x1, t in header if left - 2 < (x0 + x1) / 2 <= right + 8 and x1 - x0 < 120)
        if year.search(text) and STAGE.search(text) and not OTHER_STAGE.search(text):
            found.append((left, right + 5, text, min(groups[0]) - 25))
    return found[0] if len(found) == 1 else None


PAGE_TITLE = re.compile(r"(?P<year>20\d\d) BUDGET - (?P<kind>APPROPRIATIONS|REVENUES|DEPARTMENTAL REVENUES) - (?P<fund>.*)$")
PAGE_ACCOUNT = re.compile(r"^(?:[A-Z0-9]+ - )?(?P<function>[A-Z0-9]{2,8}) - (?P<name>[A-Z].*)$")
PAGE_LINE = re.compile(r"^(?:(?P<function>\d{4}) - (?P<object>\d{4})|(?P<long>\d{5}|\d{2}[A-Z]{3}|\d{4}(?= (?!BUDGET|ACTUAL|ADOPTED|REVISED|RVSD)[A-Z])))\b")
OBJECT_TOTAL = re.compile(r"^\d [A-Z]")  # "1 PERSONAL SERVICES" sums the 1xxxx lines above it


def read_department_pages(doc, year: str) -> MunicipalBudget:
    """New Rochelle's books: each page names its fund and department, and lines carry only an object code."""
    budget = MunicipalBudget("department-pages", year)
    pages = [page_rows(p) for p in doc]
    texts = [[" ".join(w[2] for w in r) for r in rows] for rows in pages]
    titles = [next(filter(None, map(PAGE_TITLE.search, t[:5])), None) for t in texts]
    if printed := {t["year"] for t in titles if t}:
        budget.year = max(printed)
    wanted = year_pattern(budget.year)
    stack: list[tuple[Decimal, list[Line]]] = []
    for number, (rows, text, title) in enumerate(zip(pages, texts, titles), 1):
        if title is None:
            continue
        fund = "A" if title["fund"].strip() == "GENERAL FUND" else title["fund"].strip().capitalize()
        if (title["kind"] == "DEPARTMENTAL REVENUES") == (fund == "A") and title["kind"] != "APPROPRIATIONS":
            continue  # the general fund's repeat its revenue report; the other funds' reports use another layout
        side = "expense" if title["kind"] == "APPROPRIATIONS" else "revenue"
        account = next(filter(None, map(PAGE_ACCOUNT.match, text[:6])), None)
        if account:
            budget.names.setdefault(account["function"], account["name"])
        column = adopted_column(rows, wanted, PAGE_LINE)
        if column is None or (side == "expense" and account is None):
            budget.skipped.append(number)
            continue
        left, right, name, start = column
        budget.columns[name] += 1
        for row, whole in zip(rows, text):
            words, amounts = _trailing_amounts(row, start)
            label = " ".join(w[2] for w in words)
            here = [v for x, v in amounts if left < x <= right]
            is_total = bool(TOTAL.match(label) or OBJECT_TOTAL.match(label))
            m = PAGE_LINE.match(label)
            if not amounts or not (is_total or m) or _is_heading(row, start):
                continue
            if len(here) != 1:
                budget.unread.append((number, whole))
            elif is_total:
                total = Total(number, label, here[0])
                budget.totals.append(total)
                _collapse(stack, total)
            else:
                line = Line(number, fund, m["function"] or account["function"], m["object"] or m["long"],
                            label[m.end():].strip(), here[0], "", side)
                budget.lines.append(line)
                stack.append((here[0], [line]))
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    # The front of the book states the general fund's total; the department pages must add up to it.
    front = [parse_amount(row[-1][2]) for rows, t in zip(pages, texts) if any("SUMMARY TABLE III" in x for x in t[:4])
             for row, x in zip(rows, t) if x.startswith("TOTAL ")]
    spent = sum((x.amount for x in budget.lines if x.side == "expense" and x.fund == "A"), Decimal(0))
    stated = Total(0, "general fund total in the book's summary", front[0] if front and front[0] else Decimal(-1))
    stated.matches = stated.amount == spent
    if not stated.matches and abs(stated.amount - spent) <= ROUNDING:
        stated.matches, stated.off_by = True, stated.amount - spent
    budget.totals.append(stated)
    return budget


def find_style(doc) -> Style | None:
    text = [" ".join(p.get_text().split()) for p in doc]
    counts = {s: sum(bool(re.search(s.sign, t)) for t in text) for s in STYLES}
    return next((s for s in STYLES if counts[s] >= 5), None)


def read(path: str | Path, year: str) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        if sum("BUDGET - APPROPRIATIONS - " in p.get_text() for p in doc) >= 5:
            return read_department_pages(doc, year)
        style = find_style(doc)
        if style is None:
            return None
        budget = MunicipalBudget(style.name, year)
        wanted, code = year_pattern(year), re.compile(style.code)
        stack: list[tuple[Decimal, list[Line]]] = []
        heading = side = department = account_table = ""
        last = waiting = None
        for number, page in enumerate(doc, 1):
            rows = [[w for w in r if not re.search(style.noise, w[2])] for r in page_rows(page)]
            rows = [r for r in rows if r]
            text = [" ".join(w[2] for w in r) for r in rows]
            if re.search(style.skip_page, " ".join(text[:6]), re.I) or not any(code.search(t) for t in text):
                continue
            column = adopted_column(rows, wanted, code)
            if column is None and last and number == last[0] + 1 and code.search(" ".join(text[:2])):
                column = last[1]  # a table that runs on without repeating its headings
            if column is None:
                budget.skipped.append(number)
                continue
            last = (number, column)
            left, right, name, start = column
            budget.columns[name] += 1
            title = " ".join(text[:6])
            if re.search(r"revenue|\bREV(ENU)?\b", title, re.I):
                side = "revenue"
            elif re.search(r"expen|appropriation|\bEXP\b", title, re.I):
                side = "expense"
            elif budget.style == "kvs" and (first := next(filter(None, map(code.search, text)), None)):
                now = re.search(r"Account Table: (.*?) Budget Prep", title)
                if now and now[1] != account_table:  # an unmarked table; revenue has no department in this software
                    side = "revenue" if first["function"] == "0000" else "expense"
            if now := re.search(r"Account Table: (.*?) Budget Prep", title):
                account_table = now[1]
            usual = Counter(len(_trailing_amounts(r, start)[1]) for r, t in zip(rows, text) if TOTAL.search(t) or code.search(t))
            usual = max((n for n in usual), default=1)
            if not style.wraps:
                waiting = None
            account = None
            memo = False
            for row, whole in zip(rows, text):
                words, amounts = _trailing_amounts(row, start)
                label = " ".join(w[2] for w in words).removesuffix("$").strip()
                if _is_heading(row, start):
                    continue
                if m := re.match(r"Type ([RE])\b", label):
                    side = {"R": "revenue", "E": "expense"}[m[1]]
                if re.search(style.skip_row, label):
                    waiting, memo = None, "Included" in label
                    continue
                if not amounts and (named := DEPARTMENT.match(label)) and named["name"]:
                    department = named["name"]
                    budget.names.setdefault(named["function"], named["name"].removesuffix("(cont.)").strip())
                m = code.search(label)
                if memo and TOTAL.search(label):  # adds the memo line back in
                    memo = False
                    continue
                if m:
                    account, memo = m, False
                elif style.inherit and account and (part := re.match(r"\.(\d{3}) ", label)):
                    label = f"{account['fund']}{account['function']}.{part[1]} {label[part.end():]}"
                    m = code.search(label)
                here = [v for x, v in amounts if left < x <= right]
                kind = "total" if TOTAL.search(label) else "line" if m else None
                if here and re.search(style.uncoded, label):
                    line = Line(number, budget.lines[-1].fund if budget.lines else "", "", "", label, here[0], heading, side)
                    budget.lines.append(line)
                    stack.append((here[0], [line]))
                    continue
                if kind is None and waiting is None and label in ("", department) and len(amounts) >= max(usual - 1, 2):
                    kind = "total"  # some totals carry no name, or only the department's
                if kind and not (kind == "line" and m["object"] is None and not here):
                    if waiting and waiting[0] == "line":
                        budget.blank.append((number, waiting[1]))
                    waiting = (kind, label, m, number)
                    if not amounts:
                        continue
                elif waiting is None or len(amounts) < usual - 1 or not amounts:
                    if waiting and not amounts and waiting[3] == number:
                        waiting = (waiting[0], f"{waiting[1]} {label}", *waiting[2:])
                    elif label and not amounts:
                        heading = label
                    continue
                elif label:
                    waiting = (waiting[0], f"{waiting[1]} {label}", *waiting[2:])
                kind, label, m, _ = waiting
                waiting = None
                if len(here) > 1:
                    budget.unread.append((number, whole))
                    continue
                if kind == "line":
                    mark = re.search(r"\b\d{4}\.\d{3} ([RE])\b", label)
                    if mark:
                        side = {"R": "revenue", "E": "expense"}[mark[1]]
                    if not here:  # a blank cell adds nothing
                        budget.blank.append((number, whole))
                        continue
                    line = Line(number, m["fund"], m["function"], m["object"] or "",
                                label[m.end():].strip() if m.end() < len(label) else "", here[0], heading, side)
                    budget.lines.append(line)
                    stack.append((here[0], [line]))
                elif not here:
                    budget.blank.append((number, whole))
                else:
                    total = Total(number, label, here[0])
                    budget.totals.append(total)
                    _collapse(stack, total)
            if waiting and waiting[0] == "line" and not style.wraps:
                budget.blank.append((number, waiting[1]))
        budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def _collapse(stack, total: Total) -> None:
    """Replace the longest run of items that adds up to the total by one item."""
    running, best, near = Decimal(0), None, None
    for i in range(len(stack) - 1, -1, -1):
        if stack[i][1][0].side != stack[-1][1][0].side:  # revenue and spending never add together
            break
        running += stack[i][0]
        gap = abs(total.amount) - abs(running)  # some revenue totals print as negatives
        if gap == 0:
            best = i
        elif abs(gap) <= ROUNDING and total.amount > 1000 and total.amount % 1 == 0 and near is None:
            near = (i, gap)
    if best is None and near:
        best, total.off_by = near
    if best is None:
        total.matches = total.amount == 0
        return
    total.matches = True
    lines = [x for _, group in stack[best:] for x in group if x]
    amount = sum((value for value, _ in stack[best:]), Decimal(0))
    stack[best:] = [(amount, lines + [None])]


def table(budget: MunicipalBudget):
    import polars as pl

    return pl.DataFrame([{
        "side": x.side, "fund": x.fund, "function": x.function, "object": x.object,
        "department": budget.names.get(x.function, ""), "description": re.sub(r"^(- |[RE] )", "", x.description),
        "amount": float(x.amount), "page": x.page, **({"group": x.group} if x.group else {}),
    } for x in budget.lines], infer_schema_length=None)
