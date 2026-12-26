"""Read tables of accounts by the place of their columns on the page.

Some books leave cells empty, or print a second code or a staff count between the name and the amounts,
so counting the amounts of a row says nothing about their years. Their columns do stand in the same place
all down the page, and each book shows where in a row that has them all, usually a total.
"""
from __future__ import annotations

from decimal import Decimal

from .municipal_pdf import _trailing_amounts
from .school_pdf import Line, SchoolBudget

NEAR = 14  # a dash stands up to 8 points off the figures of its column


def label_and_amounts(row) -> tuple[str, list]:
    words, amounts = _trailing_amounts(row)
    return " ".join(w[2] for w in words).removesuffix("$").strip(), amounts


def cell(amounts: list, edge: float) -> Decimal | None:
    """The amount that ends at a column's right edge, or None where the cell is empty."""
    distance, value = min(((abs(x - edge), v) for x, v in amounts), default=(NEAR, None))
    return value if distance < NEAR else None


class Table:
    """The lines of a book for each of its years, whose columns are told apart by their right edges."""

    def __init__(self, *years: str):
        self.budgets = {y: SchoolBudget(y) for y in years}

    def add(self, page: int, row: int, function: str, part: str, name: str, amounts: list, edges: dict[str, float], code: str = "") -> bool:
        """Add a row's line to every year in which it has an amount. False where it has none."""
        found = False
        for year, edge in edges.items():
            if (amount := cell(amounts, edge)) is not None:
                self.budgets[year].lines.append(Line(page, function, part, "", name, amount, code or f"{function}.{part}", row))
                found = True
        return found

    def result(self) -> dict[str, SchoolBudget]:
        """The years, or nothing when the book has another layout."""
        return self.budgets if all(b.lines for b in self.budgets.values()) else {}
