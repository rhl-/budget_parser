"""Briarcliff Manor's budget books print four years for every account: two of actual spending and two budgets.

                                    2018-19     2019-20     2020-21     2021-22   Budget to            %
    Code       Description           Actual      Actual      Budget    Proposed      Budget   Difference
                Noninstructional
    A2250.16                        297,591     276,895     319,326     250,754     -68,571      -21.47%
                Salaries

A long name is set around its account, half of it above the row and half below. A table on another page prints
every purchase from BOCES a second time, by function. Where the two tables disagree, the lines take the second
amount if only that brings them to the total the book prints; a note then says that the function's lines do not
add up to its printed total.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from decimal import Decimal

from ..municipal_pdf import _trailing_amounts
from ..school_pdf import CLOSE, Line, SchoolBudget

ACCOUNT = re.compile(r"^(?:A ?)?(?P<function>[1-9]\d{3})\.(?P<object>\d{1,3})(?P<rest>[a-z]?(?:-[\d-]+)?)(?: (?P<name>.*))?$")
BOCES = re.compile(r"[1-9]\d{3}\.49$")  # "Special Education  2250.49", a word that also passes for an amount
TOTAL = re.compile(r"^TOTAL EXPENDITURES$")
YEAR = re.compile(r"20\d\d-\d\d$")
NEAR = 15  # how far the right edge of an amount can be from the right edge of its year


def _text(words) -> str:
    return unicodedata.normalize("NFKC", " ".join(w[2] for w in words))  # "ﬁ" is one letter in these books


def _cells(amounts, years: dict[str, float]) -> dict[str, Decimal]:
    """The amounts that stand under a year."""
    return {year: v for x, v in amounts for year, edge in years.items() if abs(x - edge) < NEAR}


def _tables(page):
    """The rows of a page with figures, each with the years printed above it: (row, label words, amounts by year)."""
    years: dict[str, float] = {}
    for i, row in enumerate(page):
        heading = {t: x1 for _, x1, t in row if YEAR.match(t)}
        words, amounts = _trailing_amounts(row)
        if len(heading) >= 2:
            years = heading
        elif years and words and amounts:
            yield i, words, _cells(amounts, years)


def _names(page, accounts: list[int]) -> dict[int, str]:
    """The name of each account: what is on its row, with as many rows below as it has above."""
    lefts = Counter(round(row[0][0]) for i in accounts for row in page[max(i - 1, 0):i + 2] if len(_trailing_amounts(row)[1]) < 2)
    lefts.update(round(words[0][0]) for i in accounts if (words := _described(page[i])))
    left = lefts.most_common(1)[0][0] if lefts else 0
    out, above, below, last = {}, [], 0, None
    for i, row in enumerate(page):
        if i in accounts:
            inside = _text(_described(row))
            out[i] = " ".join(filter(None, [*above, inside]))
            above, below, last = [], len(above), i
        elif len(_trailing_amounts(row)[1]) > 1:  # a total; a single one is the dash at the end of "SVCES -"
            above, below = [], 0
        elif abs(row[0][0] - left) < 3:
            if below:
                out[last] = f"{out[last]} {_text(row)}".strip()
                below -= 1
            else:
                above.append(_text(row))
        else:
            above = []
    return out


def _described(row) -> list:
    """The words between an account's code and its amounts."""
    words = _trailing_amounts(row)[0]
    codes = [i for i, w in enumerate(words[:2]) if ACCOUNT.match(w[2])]
    return words[codes[0] + 1:] if codes else []


def _read(pages) -> dict[str, SchoolBudget]:
    """Every year that the tables of accounts print."""
    out: dict[str, SchoolBudget] = {}
    boces: dict[tuple[str, str], Decimal] = {}  # by year and function
    for number, page in enumerate(pages, 1):
        found = []
        for i, words, cells in _tables(page):
            label = _text(words)
            if m := ACCOUNT.match(label):
                found.append((i, m, cells))
            elif code := next((t for _, _, t in page[i] if BOCES.match(t)), None):
                boces.update({(year, code[:4]): v for year, v in cells.items()})
            elif TOTAL.match(label):
                for year, v in cells.items():
                    out.setdefault(year, SchoolBudget(year)).stated = v
        names = _names(page, [i for i, _, _ in found])
        for i, m, cells in found:
            for year, v in cells.items():
                code = f"{m['function']}.{m['object']}{m['rest']}"
                line = Line(number, m["function"], m["object"].ljust(3, "0"), "", names[i], v, code, i)
                out.setdefault(year, SchoolBudget(year)).lines.append(line)
    for year, budget in out.items():
        _settle(budget, {f: v for (y, f), v in boces.items() if y == year})
    return out


def _settle(budget: SchoolBudget, boces: dict[str, Decimal]) -> None:
    """Take a purchase from BOCES from the second table if that alone makes the lines reach the book's total."""
    if budget.stated is None or abs(budget.total - budget.stated) <= budget.stated * CLOSE:
        return
    right = [x for x in budget.lines if x.object == "490" and x.function in boces
             and abs(budget.total - x.amount + boces[x.function] - budget.stated) <= budget.stated * CLOSE]
    if len(right) == 1:
        [line] = right
        budget.printed[line.function] = {sum((x.amount for x in budget.lines if x.function == line.function), Decimal(0))}
        line.amount = boces[line.function]


def _year(book_year: str, before: int) -> str:
    first = int(book_year[:4]) - before
    return f"{first}-{(first + 1) % 100:02}"


def _pick(readings, year: str, before: tuple[int, int]) -> dict[str, SchoolBudget]:
    years = _read(readings[0])
    return {y: years[y] for n in before if (y := _year(year, n)) in years and years[y].lines}


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return _pick(readings, year, (0, 1))


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    return _pick(readings, year, (3, 2))
