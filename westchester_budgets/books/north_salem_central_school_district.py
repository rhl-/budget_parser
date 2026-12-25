"""North Salem prints its accounts from the bookkeeping system, some with notes below them on how the amount was reached.

                                              2024 - 25    2023 - 24   Dollar   Percent    2023 - 24     2022 - 23
    Account              Description           Proposed       Budget   Change    Change    Projected  Expenditures
                                                 Budget                                 Expenditures
    A 1010.404-90-0000   Conference/Travel     4,050.00     4,050.00     0.00    0.000%     3,719.00      1,040.00
         NYSSBA Conference            1.00      2,500.00
         1010            BOARD OF EDUCATION *  4,050.00     4,050.00     0.00    0.000%     3,719.00      1,040.00

A note's amount stands a little to the right of the column, so only amounts right under a year count, and only beside an account.
"""
from __future__ import annotations

import re

from ..municipal_pdf import parse_amount
from ..school_pdf import Line, SchoolBudget

CODE = re.compile(r"(?P<function>[1-9]\d{3})\.(?P<object>\d{3})-\w\w-\w{4}$")
WORDS = {"Account", "Description", "Proposed", "Budget", "Projected", "Expenditures", "Dollar", "Percent", "Change"}  # of the headings
YEAR = re.compile(r"(20\d\d) - (\d\d)$")
WIDEST = 45  # an amount in the millions; names end before it
NEAR = 4  # how far an amount's right edge can be from its heading's


def _headings(page) -> tuple[int, list[tuple[float, str, str]]]:
    """The first row below the headings, and (right edge, school year, kind) of the columns that have a year: a budget, projected spending, or real expenditures."""
    for i, row in enumerate(page):
        years = [(c[1], f"{m[1]}-{m[2]}") for a, b, c in zip(row, row[1:], row[2:]) if (m := YEAR.match(f"{a[2]} {b[2]} {c[2]}"))]
        if len(years) >= 2:
            end = next((k for k in range(i + 1, len(page)) if {t for _, _, t in page[k]} - WORDS), len(page))
            words = [(x, year, {t for r in page[i + 1:end] for _, x1, t in r if abs(x1 - x) < NEAR}) for x, year in years]
            return end, [(x, year, "projected" if "Projected" in t else "spent" if "Expenditures" in t else "budget") for x, year, t in words]
    return 0, []


def _columns(pages) -> dict[tuple[str, str], SchoolBudget]:
    """Every column with a year, by its kind and year."""
    out: dict[tuple[str, str], SchoolBudget] = {}
    account = None  # the lines of the account above, and where its name starts: a long name runs on below it, even on the next page
    for number, page in enumerate(pages, 1):
        first, headings = _headings(page)
        for i, row in enumerate(page[first:], first):
            cells = {(kind, year): amount for x, year, kind in headings for _, x1, t in row
                     if abs(x1 - x) < NEAR and (amount := parse_amount(t)) is not None}
            texts = [t for _, _, t in row]
            if "Page" in texts and re.fullmatch(r"\d+/\d+", texts[-1]):
                continue
            code = CODE.match(texts[1]) if texts[0] == "A" and len(row) > 2 else None
            if code:
                name = [w for w in row[2:] if headings and w[1] < headings[0][0] - WIDEST]
                lines = []
                for column, amount in cells.items():
                    budget = out.setdefault(column, SchoolBudget(column[1]))
                    lines.append(Line(number, code["function"], code["object"], "", " ".join(t for _, _, t in name), amount, f"A {code[0]}", i))
                    budget.lines.append(lines[-1])
                account = (lines, name[0][0]) if name else None
            elif account and abs(row[0][0] - account[1]) < 2 and not cells:
                for x in account[0]:
                    x.description += " " + " ".join(texts)
            else:
                account = None
                if "*" in texts and re.fullmatch(r"[1-9]\d{3}", texts[0]):
                    for column, amount in cells.items():
                        budget = out.setdefault(column, SchoolBudget(column[1]))
                        budget.names.setdefault(texts[0], " ".join(texts[1:texts.index("*")]))
                        budget.printed.setdefault(texts[0], set()).add(amount)
                elif texts[:2] == ["Grand", "Totals:"]:
                    for column, amount in cells.items():
                        out.setdefault(column, SchoolBudget(column[1])).stated = amount
    return out


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return {y: b for (kind, y), b in _columns(readings[0]).items() if kind == "budget"}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    return {y: b for (kind, y), b in _columns(readings[0]).items() if kind == "spent"}
