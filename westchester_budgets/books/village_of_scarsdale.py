"""Scarsdale's budget books, in the two layouts the village has used.

Up to 2020-21 every division of every department has a page: its costs by kind, then the accounts of each kind but
pay, which is given as one amount. Since 2021-22 the books list accounts one below another, pay included, and close
each kind, division and department with a total. In both, the adopted amounts are the last column, and each fund
ends with a total for all of it. That total, and the money the fund takes in, are checked as well: a line in the
wrong fund would pass the totals of its own department.

The capital projects are a list of purchases by year and not accounts, so that fund is not read.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf

from .. import book_errors, municipal_pdf
from ..municipal_pdf import ROUNDING, Line, MunicipalBudget, Total, page_rows, parse_amount, year_pattern

FUNDS = tuple((re.compile(words, re.I), fund) for words, fund in (
    (r"capital", ""), (r"^general", "A"), (r"pool", "Pool fund"), (r"water", "Water fund"), (r"library", "Library fund"), (r"garage", "Central garage fund")))
# The state's code for each department. The village's books print it from 2022-23 on; before that they only name the department.
CODES = tuple((re.compile(words, re.I), code) for words, code in (
    (r"court", "1110"), (r"manager", "1230"), (r"treasurer", "1325"), (r"assessor", "1355"), (r"clerk", "1410"), (r"attorney", "1420"),
    (r"human resources", "1430"), (r"public works", "1490"), (r"information technology", "1680"), (r"police", "3120"), (r"fire", "3410"),
    (r"building", "3620"), (r"recreation", "7020"), (r"planning", "8020"), (r"non.departmental", "9990")))
# The village keeps these under a department with another purpose. The names are the state comptroller's groups.
GROUPS = tuple((re.compile(code), re.compile(division, re.I), group) for code, division, group in (
    (r"1490", r"^Highway", "Transportation"), (r"1490", r"^Sanitation", "Sanitation"), (r"1230", r"^Parking", "Transportation"),
    (r"9990", r"^Human Services", "Community services"), (r"9990", "", "General government"), (r"95\d\d|99\d\d", "", "Transfers to other funds")))
SAVINGS = "Savings from earlier years"
ZERO = Decimal(0)

# The books since 2021-22
TITLE = re.compile(r"^(?P<fund>(?:General|Pool|Water|Library|Central Garage) Fund)\b(?P<rest>.*)")
DETAIL = re.compile(r"^ (?:- Account Detail|Detail|Detailed Budget Request|Summary for Fiscal Year)", re.I)
ALL_SPENDING = re.compile(r"^ - Expenses by Function")
SUMMARY = re.compile(r"^(?P<name>.+) - Summary by ")
DEPARTMENT = re.compile(r"^(?P<name>[A-Z].*?) - (?:Detail by Line Item\b.*?)?(?:A-(?P<code>\d{4}))?$")
SOURCE = re.compile(r"^(?:1000-\d{3} )?(?P<function>\d{3,4})(?:[-.](?P<object>[\d.]+))?(?: |$)")
ACCOUNT = re.compile(r"^(?:(?:(?P<of>\d{4})-)?(?P<center>[A-Z][A-Z&/]*(?:-[A-Z][A-Z&/]*)*)(?:[- ](?P<kind>\d{3})\b(?:[- ](?P<object>\d[\d.-]*))?| (?P<alone>\d{1,3}))|(?:(?P<kind_only>\d{3})-)?(?P<bare>\d{1,4}(?:[-.][\d.]+)?))(?: (?=\D)|$)")
WRAPPED = re.compile(r"^(?P<code>(?:\d{4}-)?[A-Z][A-Z&/-]*-\d{3}(?: \d{4}-)?)(?: (?P<name>.*))?$")  # a code too long for its column
WRAPPED_END = re.compile(r"^(?P<code>\.?\d+)(?: (?P<name>.*))?$")
OPEN_LINES = re.compile(r"^(?:(?:Personnel|Equipment|Contractual Expense)(?: Total)?|Personnel Equipment|Total Equipment)$")  # closes the lines since the last total, nothing older
PAGE_NUMBER = re.compile(r"^(?!Total)[A-Za-z&, -]*\b\d{1,3}(?: of \d{1,3}\b.*)?$")
UNLISTED = "In the book's total, but not in its list of accounts"
RESULT = re.compile(r"^Net Operating Results", re.I)
FUND_TOTAL = re.compile(r"^Total (?:.* Fund Expenses|Expenses)$", re.I)

# The books up to 2020-21
PAGE = re.compile(r"^(Fund|Department|Division|Revenue) Summary$")
KIND = re.compile(r"^\.(?P<kind>\d{3}) (?P<name>.+)$")
BREAKDOWN = re.compile(r"^\.(?P<kind>\d{3}) A/C Breakdown")
ITEM = re.compile(r"^\.(?P<object>\d{2,4}(?:-\.?\d+)?)\b ?(?P<name>.*)$")
CAPITAL_PLAN = re.compile(r"^\D*Capital (?:Financing Plan|Project Summary)$")


@dataclass
class Division:
    """A division's page: what it spends by kind, and the accounts of each kind."""
    page: int
    department: str
    name: str
    kinds: dict[str, tuple[str, Decimal]] = field(default_factory=dict)
    accounts: dict[str, list[tuple[int, str, str, Decimal]]] = field(default_factory=dict)
    total: Decimal | None = None
    lines: list[Line] = field(default_factory=list)


def fund_of(name: str) -> str:
    return next((fund for pattern, fund in FUNDS if pattern.search(name)), "")


def code_of(department: str) -> str:
    return next((code for pattern, code in CODES if pattern.search(department)), "")


def spending_line(page: int, fund: str, department: str, division: str, kind: str, item: str, name: str, amount: Decimal, center: str = "") -> Line:
    """Accounts with four digits, such as 9060, are the state's own codes, and stand for a department of their own."""
    function = (department if re.fullmatch(r"\d{4}", department) else code_of(department)) if fund == "A" else division
    if m := re.match(r"(\d{4})(.*)", item):
        function, object_ = m[1], (kind + m[2]) or item
    else:
        object_ = f"{center or division} {item or kind}".strip()
    line = Line(page, fund, function, object_, name, amount, division, "expense")
    if fund == "A":
        line.group = group_of(function, division)
    return line


def group_of(function: str, division: str) -> str:
    return next((group for code, of, group in GROUPS if code.fullmatch(function) and of.search(division)), "")


def source_line(page: int, fund: str, code: re.Match, name: str, amount: Decimal) -> Line:
    function = "9999" if code["function"] == "999" else code["function"]
    return Line(page, fund, function, code["object"] or "", name, amount, "", "revenue", SAVINGS if function == "9999" else "")


def split(row, column: tuple[float, float]) -> tuple[str, list[Decimal]]:
    """The words of a row, and its amounts in one column, which is given by where they can end."""
    left, right = column
    cut = len(row)
    while cut and (parse_amount(row[cut - 1][2]) is not None or municipal_pdf.FILLER.match(row[cut - 1][2])) and (cut > 1 or row[0][0] > left / 4):
        cut -= 1
        if cut and row[cut][0] - row[cut - 1][1] < 4 and re.search(r"[A-Za-z&/]", row[cut - 1][2]) and row[cut][1] < left:
            cut += 1  # a number that is part of the name or the code
            break
    return " ".join(w[2] for w in row[:cut]), [a for _, x1, t in row[cut:] if left < x1 < right and (a := parse_amount(t)) is not None]


def adopted_column(rows, year: str) -> tuple[float, float] | None:
    """The amounts under "Adopted" and this year. The books have the budget of the year before as well, further to the left.

    One book heads both with the same year on some pages. The one on the right is then for the year after it.
    """
    words = sorted(w for r in rows for w in r)
    found = []
    for i, (x0, x1, text) in enumerate(words):
        if text.lower() == "adopted":
            above = " ".join(w[2] for w in words if x0 - 8 < (w[0] + w[1]) / 2 < x1 + 8)
            found.append((next((m[0] for m in [re.search(r"\b20\d\d-\d+", above)] if m), ""), x0, min((w[0] for w in words[i:] if w[0] > x1), default=float("inf"))))
    if len(found) > 1 and found[-1][0] and found[-1][0].startswith(found[-2][0]):
        first = int(found[-1][0][:4])
        found[-2:] = [(f"{first}-{first + 1}", *found[-2][1:]), (f"{first + 1}-{first + 2}", *found[-1][1:])]
    return next(((left, right) for label, left, right in reversed(found) if year_pattern(year).search(label)), None)


def check(budget: MunicipalBudget, page: int, label: str, amount: Decimal, lines: list[Line], value: Decimal | None = None) -> None:
    """Notes a printed total and whether its lines add up to it."""
    gap = amount - (sum((x.amount for x in lines), ZERO) if value is None else value)
    budget.totals.append(Total(page, label, amount, abs(gap) <= ROUNDING, lines[-1] if lines else None, lines, gap if abs(gap) <= ROUNDING else ZERO))


def check_fund(budget: MunicipalBudget, fund: str, stated: tuple[int, Decimal] | None, result: tuple[int, Decimal] | None) -> None:
    """All of a fund's spending against the total in its summary, and its revenue against its spending, or against the surplus the book prints."""
    spending, revenue = ([x for x in budget.lines if (x.fund, x.side) == (fund, side)] for side in ("expense", "revenue"))
    name = "general fund" if fund == "A" else fund.lower()
    if stated:
        check(budget, stated[0], f"all spending of the {name}", stated[1], spending)
    else:
        budget.unread.append((spending[0].page if spending else 1, f"the {name} has no total for all of its spending"))
    gap = sum(x.amount for x in revenue) - sum(x.amount for x in spending)
    page, surplus = result or (0, ZERO)
    check(budget, page, f"the {name}'s revenue less its spending", surplus, spending, gap)
    budget.totals[-1].lines = []  # so that it cannot excuse a printed total that is wrong
    if abs(gap) > ROUNDING:
        budget.remarks.append(f"the {name} is budgeted to take in ${abs(gap):,} {'more' if gap > 0 else 'less'} than it spends")


def name_line(line: Line, division: str) -> None:
    line.description = f"{division}: {line.description}" if division and line.function in {c for _, c in CODES} else line.description


# ---- the books since 2021-22 ----

def columns(rows, column: tuple[float, float]) -> list[float]:
    """The right edges of a page's columns of amounts, the one that is read first."""
    left, right = column
    edges = sorted(x1 for r in rows if sum(parse_amount(w[2]) is not None for w in r) > 3 for _, x1, t in r if parse_amount(t) is not None and x1 > left / 4)
    groups = [[x] for x in edges[:1]]
    for x in edges[1:]:
        groups[-1].append(x) if x - groups[-1][-1] < 14 else groups.append([x])
    found = [max(g) for g in reversed(groups) if len(g) > len(edges) / 40]
    return sorted(found, key=lambda x: not left < x < right)


def in_columns(row, edges: list[float]) -> list[Decimal | None]:
    out = [None] * len(edges)
    for _, x1, text in row:
        if (amount := parse_amount(text)) is not None and edges and abs(x1 - (near := min(edges, key=lambda e: abs(e - x1)))) < 14:
            out[edges.index(near)] = amount
    return out


@dataclass
class Item:
    """A line, or lines already added up, with its amounts in every column of the page: the adopted one first."""
    amounts: list[Decimal | None]
    lines: list[Line]
    closed: bool = False


def add_up(stack: list[Item], total: Total, printed: list[Decimal | None], misprint: bool = False) -> Line | None:
    """Finds the lines a total is for: those that reach it in the most columns, as the books print other years beside the adopted amounts.

    Some rows are left out of the printed list, though its totals have their amounts. Where the other columns show which lines
    a total is for and the adopted ones fall short, this gives a line for the rest, unless the total is known to be a misprint.
    """
    sums, best = [ZERO] * len(printed), (0, 0, 0, None)
    for i in range(len(stack) - 1, -1, -1):
        if stack[i].lines[0].side != stack[-1].lines[0].side or stack[i].closed and OPEN_LINES.match(total.label):
            break
        sums = [a + (b or 0) for a, b in zip(sums, stack[i].amounts + [None] * len(sums))]
        near = [p is not None and abs(p - a) <= ROUNDING for p, a in zip(printed, sums)]
        found = sum(bool(p) and n for p, n in zip(printed, near)), near[0], -i, sums[0]
        best = max(best, found, key=lambda f: f[:3])
    if not best[1] and not misprint and (short := left_out(stack, printed)):
        best = short
    if not best[0]:
        total.matches = not total.amount
        total.after = stack[-1].lines[-1] if stack else None
        return None
    start, gap, extra = -best[2], total.amount - best[3], None
    lines = [x for item in stack[start:] for x in item.lines]
    if gap > ROUNDING and not misprint:
        last = lines[-1]
        extra = Line(total.page, last.fund, last.function, "", UNLISTED, gap, "", last.side)
        lines.append(extra)
        gap = ZERO
    if abs(gap) > ROUNDING:
        total.after = lines[-1]
        return None
    total.matches, total.off_by, total.lines = True, gap, lines
    stack[start:] = [Item([total.amount, *printed[1:]], lines, True)]
    return extra


def left_out(stack: list[Item], printed: list[Decimal | None]) -> tuple | None:
    """The lines since the last total, where a total is a little more than they are and never less, in any column: an account is left out that had money in most years."""
    open_items = list(itertools.takewhile(lambda x: not x.closed, reversed(stack)))
    sums = [sum((a or 0 for a in column), ZERO) for column in itertools.zip_longest(*(x.amounts for x in open_items))]
    gaps = [(p - a) / p for p, a in zip(printed, sums) if p]
    if len(open_items) > 2 and printed[0] and gaps[0] > 0 and sum(g > 0 for g in gaps) > 2 and all(0 <= g < Decimal("0.02") for g in gaps):
        return len(gaps), False, len(open_items) - len(stack), sums[0]
    return None


def read_accounts(pages, year: str) -> MunicipalBudget:
    """A total that is larger than its lines is either right, and an account is left out of the list, or a misprint. The totals above it tell."""
    misprints = set()
    budget, unlisted = _read_accounts(pages, year, misprints)
    left = list(unlisted)
    while left:
        wrong, new = set(misprints), {left.pop(0)}
        while new:  # a misprinted total can have been added into the ones above it
            wrong |= new
            without, rest = _read_accounts(pages, year, wrong)
            new = rest.keys() - unlisted.keys()
        if len(without.problems()) < len(budget.problems()):
            budget, unlisted, misprints, left = without, rest, wrong, list(rest)  # with one put right, another can show
    if unlisted:
        budget.remarks.append(f"the book leaves some accounts of the {year} budget out of its lists, though their amounts are in its totals; they are shown here as one line for each total: "
                              + "; ".join(f"page {page}, {label}, ${amount:,}" for (page, label), amount in unlisted.items()))
    return budget


def _read_accounts(pages, year: str, misprints: set[tuple[int, str]]) -> tuple[MunicipalBudget, dict[tuple[int, str], Decimal]]:
    """The book, and the totals that have more than the lines under them, by page and name."""
    budget = MunicipalBudget("account-lists", year)
    stack: list[Item] = []
    fund, department, side, summary = "", "", "", False
    stated, results, centers, unlisted = {}, {}, {}, {}
    for number, rows in enumerate(pages, 1):
        texts = [" ".join(w[2] for w in r) for r in rows]
        title = next(filter(None, map(TITLE.match, texts[:4])), None)
        spending = title and ALL_SPENDING.match(title["rest"])
        top = next((i for i, r in enumerate(rows) if parse_amount(r[-1][2]) is not None and len(r) > 3 and not re.fullmatch(r"(19|20)\d\d", r[-1][2])), len(rows))
        if not spending and not any("Account Description" in t for t in texts[:top]) or title and not spending and not DETAIL.match(title["rest"]):
            continue
        column = adopted_column(rows[:top], year)
        if title and not spending and fund_of(title["fund"]) != fund:
            fund, department, side = fund_of(title["fund"]), "", "revenue"
        if column is None:
            budget.skipped.append(number)
            continue
        rows = [r for i, r in enumerate(rows) if i < len(rows) - 3 or not PAGE_NUMBER.match(texts[i])]
        edges, split_rows = columns(rows[top:], column), [split(r, column) for r in rows]
        for i, (row, (label, amounts)) in enumerate(zip(rows, split_rows)):
            if spending:
                if amounts and FUND_TOTAL.match(label):
                    stated.setdefault(fund_of(title["fund"]), (number, amounts[-1]))
                continue
            if not amounts:
                if m := SUMMARY.match(label):
                    department, side, summary = m["name"], "expense", True
                    budget.names.setdefault(code_of(department), department)
                elif (m := DEPARTMENT.match(label)) and (m["code"] or "Detail by" in label):
                    department, side, summary = m["code"] or m["name"], "expense", False
                    budget.names.setdefault(m["code"] or code_of(m["name"]), m["name"])
                elif label == "Expenses":
                    side = "expense"
                continue
            label = whole_label(split_rows, i)
            code = (SOURCE if side == "revenue" else ACCOUNT).match(label)
            if code:
                name, summary = label[code.end():].strip(), False
                if side == "revenue":
                    line = source_line(number, fund, code, name, amounts[-1])
                else:
                    kind, item = code["kind"] or code["kind_only"] or "", code["object"] or code["alone"] or code["bare"] or ""
                    line = spending_line(number, fund, code["of"] or department, "", kind, item, name, amounts[-1], center := "-".join(filter(None, (code["center"], kind))))
                    centers[id(line)] = center
                budget.lines.append(line)
                stack.append(Item([amounts[-1], *in_columns(row, edges)[1:]], [line]))
            elif summary or not label:
                continue
            elif RESULT.match(label):
                results[fund] = number, amounts[-1]
            else:
                budget.totals.append(total := Total(number, label, amounts[-1]))
                if extra := add_up(stack, total, [amounts[-1], *in_columns(row, edges)[1:]], (number, label) in misprints):
                    budget.lines.append(extra)
                    unlisted[number, label] = extra.amount
    budget.uncovered = [x for item in stack if not item.closed for x in item.lines if x.amount]
    name_divisions(budget, centers)
    for fund in dict.fromkeys(x.fund for x in budget.lines):
        check_fund(budget, fund, stated.get(fund), results.get(fund))
    return budget, unlisted


def whole_label(split_rows, i: int) -> str:
    """The words of a row with amounts. A name or code too long for its column stands half above and half below them."""
    label = split_rows[i][0]
    above, below = (split_rows[j][0] if 0 <= j < len(split_rows) and not split_rows[j][1] else "" for j in (i - 1, i + 1))
    if (a := WRAPPED.match(above)) and (b := WRAPPED_END.match(below)):
        space = "" if a["code"].endswith("-") else " "
        return " ".join(filter(None, (a["code"] + space + b["code"], a["name"], label, b["name"])))
    code = ACCOUNT.match(label)
    return " ".join(filter(None, (label, above, below))) if not label or code and code.end() == len(label) else label


def name_divisions(budget: MunicipalBudget, centers: dict[int, str]) -> None:
    """The first total over a line that is not one for a kind of cost names the division the line belongs to."""
    named = set()
    for total in budget.totals:
        if OPEN_LINES.match(total.label) and (not total.lines or total.lines[0].fund != "Pool fund"):  # the pool has no divisions
            continue
        division = re.sub(r"^Total ?| Total$", "", total.label)
        for x in total.lines:
            if x.side == "revenue" or id(x) in named:
                continue
            named.add(id(x))
            x.heading = "" if x.fund == "A" and code_of(division) == x.function else division
            if x.fund != "A":
                x.function = x.function or division
            else:
                x.group = group_of(x.function, division)
            if not centers.get(id(x)) and not (x.function.isdigit() and x.function not in {c for _, c in CODES}):
                x.object = f"{x.heading} {x.object}".strip()
            name_line(x, x.heading)


# ---- the books up to 2020-21 ----

def read_divisions(pages, year: str) -> MunicipalBudget:
    budget = MunicipalBudget("division-pages", year)
    divisions: dict[str, list[Division]] = {}
    departments, stated, stack = [], {}, []
    fund = department = ""
    done = set()
    for number, rows in enumerate(pages, 1):
        texts = [" ".join(w[2] for w in r) for r in rows]
        at = next((i for i, t in enumerate(texts[:3]) if PAGE.match(t)), None)
        if at is None:
            continue
        what = PAGE.match(texts[at])[1]
        column = adopted_column(rows[at + 1:at + 3], year)
        names = [re.sub(r"\s*\(Continued\)", "", re.split(r"\s*(?:\b(?:19|20)\d\d-\d\d\b|\bACTUAL\b)", t)[0]).strip() for t in texts[at + 1:at + 3]]
        if any("Capital Projects" in n for n in names):
            fund = ""
            continue
        body = [(label, amounts) for r in rows[at + 3:] for label, amounts in [split(r, column or (0, 0))]]
        if column is None:
            budget.skipped.append(number)
            continue
        if what == "Fund":
            stated["A"] = next(((number, a[-1]) for label, a in body if a and label.startswith("Fund Total")), None)
        elif what == "Department":
            fund, department = fund_of(names[0]) or fund_of(names[1]), names[1]
            divisions.setdefault(fund, [])
            if total := next((a[-1] for label, a in body if a and label.startswith("Department Total")), None):
                departments.append((number, fund, department, total))
                if fund != "A":
                    stated[fund] = number, total
        elif what == "Division" and fund:
            read_division(budget, divisions[fund], number, department, names[1], body)
        elif what == "Revenue" and (source := fund_of(" ".join(names).strip())) and source not in done:
            for i, (label, amounts) in enumerate(body):
                if re.search(r"Revenue Summary$", label) and not amounts:
                    done.add(source)  # the same again, in three lines
                    break
                if CAPITAL_PLAN.match(label) and not amounts:
                    break  # below the fund's revenue: how its building projects are to be paid for
                if code := SOURCE.match(label):
                    if not amounts:
                        budget.blank.append((number, label))
                        continue
                    budget.lines.append(line := source_line(number, source, code, label[code.end():].strip(), amounts[-1]))
                    stack.append((line.amount, [line]))
                elif label and amounts:
                    budget.totals.append(total := Total(number, label, amounts[-1]))
                    if stack:
                        municipal_pdf._collapse(stack, total)
                    else:
                        total.matches = not total.amount
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    for fund, found in divisions.items():
        for d in found:
            add_division(budget, fund, d)
    for number, fund, department, total in departments:
        check(budget, number, f"{department}, Department Total", total, [x for d in divisions[fund] if d.department == department for x in d.lines])
    for fund in divisions:
        check_fund(budget, fund, stated.get(fund), None)
    return budget


def read_division(budget: MunicipalBudget, found: list[Division], number: int, department: str, name: str, body) -> None:
    """One page. A division can go on over the next one, which does not say so on every page."""
    if any(label == "Expenditure Categories" for label, _ in body) or not found:
        found.append(Division(number, department, name))
    division, kinds, kind = found[-1], False, ""
    for label, amounts in body:
        if m := BREAKDOWN.match(label):
            kinds, kind = False, m["kind"]
            division.accounts.setdefault(kind, [])
        elif label == "Expenditure Categories":
            kinds = True
        elif kinds and amounts and (m := KIND.match(label)):
            division.kinds[m["kind"]] = m["name"], amounts[-1]
        elif kinds and amounts and label.startswith("Division Total"):
            division.total, kinds = amounts[-1], False
        elif kind and (m := ITEM.match(label)):
            if amounts:
                division.accounts[kind].append((number, m["object"], m["name"], amounts[-1]))
            else:
                budget.blank.append((number, label))
        elif kind and amounts:
            kind = ""  # the total of the accounts; the division's kinds have it too
        elif kinds and amounts or kind and label and parse_amount(label.split()[-1]) is not None:
            budget.unread.append((number, label))


def add_division(budget: MunicipalBudget, fund: str, d: Division) -> None:
    lines = []
    where = f"{d.department}, {d.name}"
    for kind in sorted({*d.kinds, *d.accounts}):
        name, amount = d.kinds.get(kind, ("", ZERO))
        own = [spending_line(page, fund, d.department, d.name, kind, item, what, a) for page, item, what, a in d.accounts.get(kind, [])]
        if own:
            check(budget, d.page, f"{where}, .{kind} {name}", amount, own)
        elif amount:
            own = [spending_line(d.page, fund, d.department, d.name, kind, "", name, amount)]
        lines += own
    if fund == "A":
        budget.names.setdefault(code_of(d.department), d.department)
    if d.total is None:
        budget.unread.append((d.page, f"{where} has no total"))
    else:
        check(budget, d.page, f"{where}, Division Total", d.total, lines)
    for x in lines:
        name_line(x, "" if d.name == d.department else d.name)
    d.lines = lines
    budget.lines += lines


def year_before(year: str) -> str:
    return f"{int(year[:4]) - 1}-{year[2:4]}"


@book_errors.checked
def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        pages = [page_rows(page) for page in doc]
    texts = [" ".join(w[2] for r in rows[:10] for w in r) for rows in pages]
    if sum("Account Description" in t for t in texts) > 20:
        budget = read_accounts(pages, year)
        before = read_accounts(pages, year_before(year))
        if before.lines and not before.problems():
            budget.earlier.append(before)
            budget.remarks += [r for r in before.remarks if before.year in r]
        return budget
    if sum("Division Summary" in t for t in texts) > 20:
        return read_divisions(pages, year)
    return None
