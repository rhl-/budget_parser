"""Port Chester-Rye posts its line by line budget inside a slide deck. The shared reader makes out both budgets.

                                                   2023-24    2024-25  Budget to  Budget to
                              2022-23   2023-24  Projected   Proposed     Budget     Budget
    Account   Description  Expenditures  Budget Expenditures   Budget   Change $   Change %

This adds only the first column, what was really spent two years before the book's own year.
"""
from __future__ import annotations

from statistics import median

from .. import school_pdf
from ..municipal_pdf import _trailing_amounts
from ..school_pdf import Line, SchoolBudget

COLUMNS = 5  # actual, budget, projected, proposed and the change; the percentage after them is not always printed
NEAR = 15  # how far the right edge of an amount can be from the middle of its column's


def read(readings, year: str) -> dict[str, SchoolBudget]:
    return {}  # left to the shared reader


def _first_column(page) -> float | None:
    """The right edge of the actual spending, from the rows of a page that have every column."""
    edges = [amounts[0][0] for row in page if len(amounts := _trailing_amounts(row)[1]) >= COLUMNS]
    return median(edges) if edges else None


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    [pages, *_] = readings
    spent = SchoolBudget(f"{int(year[:4]) - 2}-{int(year[2:4]) - 1:02}")
    # Accounts with an object only: the revenue table and the summary by function have none.
    for x in (x for x in school_pdf.read(pages, year).lines if x.object):
        page = pages[x.page - 1]
        edge = _first_column(page)
        here = [v for right, v in _trailing_amounts(page[x.row])[1] if edge is not None and abs(right - edge) < NEAR]
        if here:  # an account that is new since then has nothing in this column
            spent.lines.append(Line(x.page, x.function, x.object, x.section, x.description, here[0], x.code, x.row))
    return {spent.year: spent}
