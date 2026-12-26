"""Mount Pleasant's budget books: a spreadsheet with four columns of years, and many small districts after the main funds.

An account's first line carries its code ("A1315 .100 Regular Staff"), and the lines below it only an object (".195
Overtime"). The property tax, transfers and a few charges to other departments have no code at all. The front of the book
lists what every fund spends, collects and raises by tax, so each fund is compared with that list as well.
"""
from __future__ import annotations

import re
from decimal import Decimal

import pymupdf

from .. import book_errors
from ..municipal_pdf import ROUNDING, TOTAL, Line, MunicipalBudget, Total, _collapse, _trailing_amounts, page_rows

COLUMNS = ["ACTUAL", "ADOPTED", "ESTIMATED", "BUDGET"]  # this year's budget is the last; "ADOPTED" is last year's
CODE = re.compile(r"(?:(?P<fund>SPL|[A-Z]{1,2}(?:\d\d(?=[ .]))?)[ .]?(?P<group>\d{4})\b ?)?(?P<own>\d{4}\b ?)?"
                  r"(?:\.(?P<object>\d{3})\b|(?<=\d )(?P<bare>\d{3})(?= [A-Z]))? ?(?P<name>.*)$")
SUBTOTAL = re.compile(r"^Appropriat\w* before Debt Service", re.I)
UNCODED_REVENUE = re.compile(r"^(Real Property Tax Levy|Appropriated Fund Balance)$", re.I)
SUMMARY = re.compile(r"\b20\d\d BUDGET SUMMARY\b")
SUMMARY_CODE = re.compile(r"^(?:\d\d-(?P<fund>[A-Z]+)|(?P<district>[A-Z]{2}\d{1,2}))\b")
SUMMARY_AMOUNTS = 9  # the balance, last year's figures, then spending, revenue, savings used and property tax


def _column(rows: list[list[tuple]], i: int, year: str) -> tuple[float, float, float] | None:
    """(left, right, where the first column starts) when row i holds the years under the four headings."""
    if not i or [w[2] for w in rows[i - 1]] != COLUMNS or len(rows[i]) != len(COLUMNS) or rows[i][-1][2] != year:
        return None
    return rows[i][-1][0], rows[i][-1][1] + 45, rows[i][0][0] - 5


def _add(budget: MunicipalBudget, stack: list, wrong: set[int], total: Total) -> None:
    """Match a total to the totals and lines above it, each as printed: the book rounds every figure, so small gaps add up.

    How far a total is from its lines is always kept in off_by. A total that the book itself has wrong is a problem, reported
    once: the totals above it are built on the wrong figure, so they are compared with that figure.
    """
    budget.totals.append(total)
    _collapse(stack, total)
    if total.lines:
        group = stack[-1][1]
        total.off_by = total.amount - sum(x.amount for x in total.lines)
        if any(id(x) in wrong for x in total.lines):
            total.lines = []  # it does not prove the wrong total below it
    elif total.matches:
        return
    else:
        start = len(stack)
        while start and None not in stack[start - 1][1]:
            start -= 1
        if start == len(stack):
            return
        group = [x for _, lines in stack[start:] for x in lines]
        wrong |= {id(x) for x in group}
        group.append(None)
        stack[start:] = [(total.amount, group)]
    stack[-1] = total.amount, group


def read_pages(pages: list[list[list[tuple]]], year: str) -> MunicipalBudget:
    """The budget from the rows of every page."""
    budget = MunicipalBudget("four-years", year)
    stack: list[tuple[Decimal, list[Line]]] = []  # what no total has added up yet
    wrong: set[int] = set()  # lines under a total that the book itself has wrong
    done: dict[str, list] = {}  # the stack of every fund
    fund = function = side = heading = department = ""
    under: dict[tuple[str, str], list[str]] = {}  # the accounts first printed under each department's name
    seen: set[tuple[str, str]] = set()
    for number, rows in enumerate(pages, 1):
        column = None
        margin = min((r[0][0] for r in rows if (m := CODE.match(" ".join(w[2] for w in r))) and m["fund"]), default=0)
        for i, row in enumerate(rows):
            if found := _column(rows, i, year):
                column = found
                budget.columns[f"BUDGET {year}"] += 1
                continue
            if column is None:
                continue
            words, amounts = _trailing_amounts(row, column[2])
            label = re.sub(r"^[ .]+(?=\.\d{3} )|[ .$]+$", "", " ".join(w[2] for w in words))
            here = [v for x, v in amounts if column[0] < x <= column[1]]
            m = CODE.match(label)
            if m["fund"]:
                fund = m["fund"]
                stack = done.setdefault(fund, [])
            coded = bool(m["group"] or m["own"] or m["object"])
            if m["group"] or m["own"]:
                function = (m["own"] or m["group"]).strip()
            if not amounts:
                if re.fullmatch(r"APPROPRIATIONS|REVENUES?", label):
                    side = "expense" if label[0] == "A" else "revenue"
                if label and not coded and row[0][0] > margin + 10 and label != " ".join(COLUMNS):
                    department = label.rstrip(":")
                if label:
                    heading = label
                continue
            if len(here) > 1:
                budget.unread.append((number, " ".join(w[2] for w in row)))
            elif TOTAL.search(label) and not coded or SUBTOTAL.match(label) or not label:
                if here:
                    _add(budget, stack, wrong, Total(number, label, here[0]))
                elif label:
                    budget.unread.append((number, " ".join(w[2] for w in row)))
            elif not here:
                budget.blank.append((number, " ".join(w[2] for w in row)))
            else:
                if m["object"] or m["bare"]:
                    side = "expense"
                elif UNCODED_REVENUE.match(label):
                    side, function = "revenue", ""
                transfer = not coded and side == "expense" and re.match("transfer out", heading, re.I)
                group = "Transfers to other funds" if transfer else "Property tax" if not function and "tax" in label.lower() else ""
                if side == "revenue":
                    department = ""
                elif coded and (fund, function) not in seen:
                    seen.add((fund, function))
                    under.setdefault((fund, department), []).append(function)
                line = Line(number, fund, "" if transfer else function, m["object"] or m["bare"] or "", m["name"].strip() if coded else label,
                            here[0], heading, side, group)
                budget.lines.append(line)
                stack.append((here[0], [line]))
    for (_, name), functions in under.items():
        if len(functions) == 1 and name:  # "Special items" is the name of no single account
            budget.names.setdefault(functions[0], name)
    budget.uncovered = [x for stack in done.values() for _, lines in stack for x in lines if None not in lines and x.amount]
    _compare_with_summary(budget, pages, done)
    return budget


def summary(pages: list[list[list[tuple]]]) -> list[tuple[int, str, str, list[Decimal]]]:
    """(page, code of the fund or of its kind, name, [spending, revenue, savings used, property tax]) from the front of the book."""
    out, kind = [], ""
    for number, rows in enumerate(pages, 1):
        text = [" ".join(w[2] for w in r) for r in rows]
        if not any(SUMMARY.search(t) for t in text[:4]):
            continue
        start = next((r[0][0] for r, t in zip(rows, text) if t.startswith("FUND BALANCE")), 0)
        for row, label in zip(rows, text):
            money = [(x0, x1, t) for x0, x1, t in row if x0 >= start]
            amounts = [v for w in money for _, v in _trailing_amounts([w])[1]]
            m = SUMMARY_CODE.match(label)
            name = " ".join(w[2] for w in row if w[0] < start)
            if len(amounts) < SUMMARY_AMOUNTS:
                if not amounts:
                    kind = m["fund"] or "" if m else ""
                continue
            if not re.search(r"[A-Za-z]", name) or TOTAL.search(name):
                continue
            code = "" if m is None else m["fund"] or f"{m['district'][:2]}{int(m['district'][2:]):02}"
            out.append((number, code or f"{kind}*", name, amounts[5:9]))
    return out


def _compare_with_summary(budget: MunicipalBudget, pages, stacks: dict[str, list]) -> None:
    """Every fund must spend and collect what the front of the book says. There, districts of one kind stand in the order of their pages."""
    listed = summary(pages)
    funds = list(dict.fromkeys(x.fund for x in budget.lines))
    named = {code for _, code, _, _ in listed if not code.endswith("*")}
    stated: dict[str, tuple[int, list[Decimal]]] = {}
    for page, code, name, amounts in listed:
        if code.endswith("*"):
            code = next((f for f in funds if f.startswith(code[:-1]) and f not in named and f not in stated), code + name)
        before = stated.get(code, (page, [Decimal(0)] * 4))[1]
        stated[code] = page, [a + b for a, b in zip(before, amounts)]
    for fund in dict.fromkeys([*funds, *stated]):
        page, (spending, revenue, savings, tax) = stated.get(fund, (0, [Decimal(-1)] * 4))
        lines = [x for x in budget.lines if x.fund == fund]
        used = [x for x in lines if not x.function and "fund balance" in x.description.lower()]
        taxed = [x for x in lines if not x.function and "tax" in x.description.lower()]
        printed = {s: sum(v for v, group in stacks.get(fund, []) if group[0].side == s) for s in ("expense", "revenue")}
        other = sum(x.amount for x in used + taxed)
        for name, amount, part, found in (
            ("spending", spending, [x for x in lines if x.side == "expense"], printed["expense"]),
            ("revenue", revenue, [x for x in lines if x.side == "revenue" and x.function], printed["revenue"] - other),
            ("savings used", savings, used, sum(x.amount for x in used)),
            ("property tax", tax, taxed, sum(x.amount for x in taxed)),
        ):
            total = Total(page, f"{name} of fund {fund} in the summary", amount, matches=abs(amount - found) <= ROUNDING)
            total.off_by = amount - sum(x.amount for x in part)
            budget.totals.append(total)


@book_errors.checked
def read(path, year: str, scan) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        pages = [page_rows(p) for p in doc]
    if sum(any(_column(rows, i, year) for i in range(len(rows))) for rows in pages) < 5:
        return None
    return read_pages(pages, year)
