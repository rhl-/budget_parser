"""Briarcliff Manor's books of 2017-18 and 2020-21 to 2022-23, printed by its accounting software. The shared reader has the others.

The accounts of an office add up to its "TOTAL ORG", those to the total of a department, and those to the total
of the fund. The software adds amounts with cents and prints whole dollars, so the difference grows with the
number of lines. Every total is therefore compared with the totals right below it. The lines of an office can
miss its total by half a dollar each. An office that is further off is reported, and no larger total makes up for it.
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf

from ..municipal_pdf import ROUNDING, Line, MunicipalBudget, Total, page_rows, parse_amount

YEARS = ("2017-18", "2020-21", "2021-22", "2022-23")
TITLE = "CURRENT YEAR / NEXT YEAR BUDGET COMPARISON REPORT"
FUND = re.compile(r"^FUND (?P<code>[A-Z]) - (?P<name>.+)$")
ACCOUNT = re.compile(r"^(?P<fund>[A-Z])(?P<function>\d{4}) (?P<object>\d{3,4})\b ?(?P<name>.*)$")
OFFICE = re.compile(r"^[A-Z](?P<function>\d{4}) ?- ?(?P<name>[A-Z].*)$")
TOTAL = re.compile(r"^TOTAL (?:ORG (?P<office>[A-Z]\d{4})|FUND (?P<fund>[A-Z])|(?P<department>[A-Z].*))$")
COLUMN = re.compile(r"ACTUAL|ORIGINAL|REVISED|PROJECTED|ADOPTED|AUDITED|Detail|REV")
# Savings that a fund uses are not in the list of its revenue, but in the worksheet for the tax rate or in a chart.
WORKSHEET_SAVINGS = re.compile(r"General Fund \((?P<fund>[A-Z])\).*?(?P<name>Fund Balance Transfer) \$(?P<amount>[\d,]+)")
CHART_SAVINGS = re.compile(r"\b(?P<fund>[A-Z]+) FUND REVENUE BY SOURCE\b.*?(?P<name>Use of Fund Balance), (?P<amount>[\d,]+),")

def adopted_column(rows, year: str) -> tuple[int, float, float, float] | None:
    """(row of the headings, left edge of the first column, left and right edge of this year's adopted one), or None."""
    for i, row in enumerate(rows[1:], 1):
        heads = [w for w in row if COLUMN.match(w[2])]
        if len(heads) < 6:
            continue
        ends = [x1 for _, x1, text in rows[i - 1] if text == year[:2] + year[-2:]]
        mine = [n for n, (x0, x1, text) in enumerate(heads) if text == "ADOPTED" and any(x0 < end < x1 + 8 for end in ends)]
        if len(mine) == 1:
            n = mine[0]
            return i, heads[0][0], heads[n][0], heads[n + 1][0] if n + 1 < len(heads) else float("inf")
    return None


def _split(row, first: float) -> tuple[str, list[tuple[float, Decimal]]]:
    """The words left of the first column, and the amounts with their right edges. A closing bracket can stand apart: "(50 )"."""
    amounts = []
    for x0, x1, text in row:
        if x1 >= first and text != ")":
            value = parse_amount(text + ")" if text.startswith("(") and not text.endswith(")") else text)
            if value is not None:
                amounts.append((x1, value))
    return " ".join(w[2] for w in row if w[1] < first), amounts


def read_pages(pages, year: str, plain=()) -> MunicipalBudget:
    """pages: the rows of every page. plain: its text as the file has it, which keeps the labels of a chart together."""
    budget = MunicipalBudget("software-report", year)
    # What the next total can add up: (its amount, its lines). An office's lines wait in the first list.
    lines: list[Line] = []
    offices: list[tuple[Decimal, list[Line]]] = []
    departments: list[tuple[Decimal, list[Line]]] = []
    savings: list[Line] = []
    funds: dict[str, str] = {}  # names by code
    failed: set[int] = set()  # lines under an office's total that does not match them

    def close(total: Total, items) -> tuple[Decimal, list[Line]]:
        """Compares a total with the items right below it."""
        budget.totals.append(total)
        below = [x for _, group in items for x in group]
        rounded = sum(value != 0 for value, _ in items) if total.label.startswith("TOTAL ORG") else 0
        total.matches = bool(items) and abs(total.amount - sum(value for value, _ in items)) <= max(ROUNDING, Decimal(rounded) / 2)
        if total.matches:
            total.lines = [x for x in below if id(x) not in failed]
            total.off_by = total.amount - sum(x.amount for x in below)
        else:
            failed.update(map(id, below))
            total.after = below[-1] if below else None
        return total.amount, below

    for number, whole in enumerate(plain, 1):
        if m := WORKSHEET_SAVINGS.search(whole) or CHART_SAVINGS.search(whole):
            savings.append(Line(number, m["fund"], "0599", "", m["name"], parse_amount(m["amount"]), "", "revenue"))
    for number, rows in enumerate(pages, 1):
        text = [" ".join(w[2] for w in r) for r in rows]
        fund = next(filter(None, map(FUND.match, text[:9])), None)
        if TITLE not in text[:9] or not fund:
            continue
        funds.setdefault(fund["code"], fund["name"])
        column = adopted_column(rows, year)
        if column is None:
            budget.skipped.append(number)
            continue
        top, first, left, right = column
        budget.columns[f"{year} adopted"] += 1
        side = "revenue" if any("REVENUE" in t for t in text[:top]) else "expense"
        unnamed = None
        for row, whole in zip(rows[top + 1:], text[top + 1:]):
            label, amounts = _split(row, first)
            here = [value for x, value in amounts if left < x <= right]
            account, total = ACCOUNT.match(label), TOTAL.match(label)
            if not account and not total:
                if m := OFFICE.match(whole):
                    budget.names.setdefault(m["function"], m["name"])
                elif unnamed and label:
                    unnamed.description = label  # a long name can move to the row below
                unnamed = None
                continue
            unnamed = None
            if len(here) != 1:
                budget.unread.append((number, whole))
            elif account:
                line = Line(number, account["fund"], account["function"], account["object"], account["name"], here[0], "", side)
                budget.lines.append(line)
                lines.append(line)
                unnamed = None if line.description else line
            elif total["office"]:
                own = [x for x in lines if x.fund + x.function == total["office"]]
                lines = [x for x in lines if x.fund + x.function != total["office"]]
                offices += [(x.amount, [x]) for x in lines]  # an office before it that has no total of its own
                lines = []
                offices.append(close(Total(number, label, here[0]), [(x.amount, [x]) for x in own]))
            elif total["fund"]:
                close(Total(number, label, here[0]), departments + offices + [(x.amount, [x]) for x in lines])
                lines, offices, departments = [], [], []
            else:
                departments.append(close(Total(number, label, here[0]), offices + [(x.amount, [x]) for x in lines]))
                lines, offices = [], []
    budget.uncovered = [x for group in [lines, *(g for _, g in offices + departments)] for x in group if x.amount]
    for fund in {x.fund for x in budget.lines}:  # the later books print revenue as negative amounts
        money_in = [x for x in budget.lines if (x.fund, x.side) == (fund, "revenue")]
        if sum(x.amount for x in money_in) < 0:
            for x in money_in:
                x.amount = -x.amount
    _add_savings(budget, savings, funds)
    return budget


def _add_savings(budget: MunicipalBudget, savings: list[Line], funds: dict[str, str]) -> None:
    """Adds the savings a fund uses, where they are just what its revenue is short by. Says so of a fund that stays short."""
    for fund, name in funds.items():
        printed = {t.lines[0].side: abs(t.amount) for t in budget.totals if t.label == f"TOTAL FUND {fund}" and t.lines}
        if len(printed) < 2 or abs(short := printed["expense"] - printed["revenue"]) <= ROUNDING:
            continue
        used = next((x for x in savings if x.fund in (fund, name.upper().split()[0]) and abs(x.amount - short) <= ROUNDING), None)
        if used:
            used.fund = fund
            budget.lines.append(used)
        else:
            budget.remarks.append(f"{name}: the revenue listed is ${abs(short):,} {'less' if short > 0 else 'more'} than the spending, and the list does not say why")


def read(path: str | Path, year: str, scan=None) -> MunicipalBudget | None:
    if year not in YEARS:
        return None
    with pymupdf.open(path) as doc:
        plain = [" ".join(p.get_text().split()) for p in doc]
        return read_pages([page_rows(p) for p in doc], year, plain) if sum(TITLE in t for t in plain) >= 20 else None
