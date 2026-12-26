"""Read the county's operating budget book.

Its comparison tables list every department and fixed cost, then every source of revenue, in one row each. Columns
hold two years of actual or projected amounts and two adopted budgets: the book's own year and the year before.
"""

import csv
import re
from decimal import Decimal
from pathlib import Path

import pymupdf

from .municipal_pdf import Line, MunicipalBudget, Total, page_rows, parse_amount

TITLE = re.compile(r"Operating Budget Comparative Analysis - (Expenditures|Revenues)$")
GROUPS = Path(__file__).parent.parent / "reference/county_budget_lines.csv"
CODE = re.compile(r"\((\d{2}|\d{4})\)")
LABELS_END = 215  # names and codes start left of this, amounts right of it
MARGIN = 14  # how far, in points, an amount can end from the end of its column heading


def is_county_book(doc) -> bool:
    return any(TITLE.search(" ".join(w[2] for w in row)) for page in doc for row in page_rows(page)[:4])


def _columns(rows) -> dict[str, float] | None:
    """Where each adopted budget's column ends, by year. Headings are two rows: a kind above a year."""
    for i, row in enumerate(rows[1:], 1):
        years = [w for w in row if re.fullmatch(r"20\d\d", w[2])]
        if len(years) < 5:
            continue
        kinds = [w for near in rows[max(0, i - 2):i] for w in near if w[2] in ("Budget", "Adopted")]
        return {y[2]: y[1] for y in years[:5] if any(k[0] < y[1] and k[1] > y[0] for k in kinds)}
    return None


def read(doc, year: str) -> list[MunicipalBudget]:
    """The book's own budget and the one printed for the year before, the newest first."""
    with GROUPS.open() as handle:
        groups = {(r["side"], r["line"]): r["group"] for r in csv.DictReader(handle)}
    budgets = {y: MunicipalBudget("county-comparison", y) for y in (year, str(int(year) - 1))}
    section: dict[str, list[Line]] = {y: [] for y in budgets}
    parent = last = ""
    for number, page in enumerate(doc, 1):
        rows = page_rows(page)
        title = next(filter(None, (TITLE.search(" ".join(w[2] for w in r)) for r in rows[:4])), None)
        if not title:
            continue
        side = {"Expenditures": "expense", "Revenues": "revenue"}[title[1]]
        if side != last:
            last, section = side, {y: [] for y in budgets}
        columns = _columns(rows) or {}
        for y, budget in budgets.items():
            if y not in columns:
                budget.unread.append((number, f"no column for the {y} budget"))
                continue
            budget.columns[f"Budget {y}"] += 1
        for row in rows:
            text = " ".join(w[2] for w in row)
            cells = [(w[1], v) for w in row if (v := parse_amount(w[2])) is not None and w[0] > LABELS_END]
            label = " ".join(w[2] for w in row if w[0] <= LABELS_END)
            if TITLE.search(text) or text.startswith("Note") or re.search(r"\b20\d\d\b.*\b20\d\d\b", text):
                continue
            code = CODE.search(label)
            name = " ".join(CODE.sub("", label).split())
            if not cells:
                parent = code[1] if code else parent
                if code:
                    for budget in budgets.values():
                        budget.names[code[1]] = name
                continue
            if code:
                parent = ""
            for y, budget in budgets.items():
                here = [v for x, v in cells if y in columns and abs(x - columns[y]) <= MARGIN]
                if len(here) > 1:
                    budget.unread.append((number, text))
                    continue
                if (side, name) in groups:
                    line = Line(number, "A", code[1] if code else parent, "", name, here[0] if here else Decimal(0), "", side,
                                groups[side, name])
                    budget.lines.append(line)
                    if side == "expense" and not parent:
                        budget.names[line.function] = name
                    section[y].append(line)
                elif here:
                    total = Total(number, label, here[0])
                    everything = name.upper() == "TOTAL"
                    lines = [x for x in budget.lines if x.side == side] if everything else section[y]
                    gap = total.amount - sum(x.amount for x in lines)
                    # Every amount is rounded to a dollar, so a total can miss its lines by half a dollar for each.
                    total.matches = bool(lines) and abs(gap) <= Decimal(len(lines)) / 2
                    total.off_by = gap if total.matches else Decimal(0)
                    budget.totals.append(total)
                    section[y] = section[y] if everything else []
    for budget in budgets.values():
        if not any(t.label.upper() == "TOTAL" for t in budget.totals):
            budget.unread.append((0, "no total for the whole budget"))
    new, old = budgets.values()
    return [new] if old.problems() else [new, old]  # some books print no revenue for the year before
