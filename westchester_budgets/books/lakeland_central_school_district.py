"""Lakeland's scanned books print the change beside each account, and three years of budgets and actual spending."""
from __future__ import annotations

from .. import change_books
from ..school_pdf import SchoolBudget

USES_NEXT_BOOK = True  # the next year's book prints this budget again, which helps to tell a 1 from a 4 in a poor scan
# The columns before this year's budget, from left to right: a budget and what was really spent, for each year.
YEARS_OF_ACTUALS = (4, 3, 2)  # years before the book's own


def _year(book_year: str, before: int) -> str:
    first = int(book_year[:4]) - before
    return f"{first}-{(first + 1) % 100:02}"


def read(readings, year: str, next_book: dict | None = None) -> dict[str, SchoolBudget]:
    book = change_books.read(readings, after=next_book)
    if not book.lines:  # some years print only two budgets and the change
        book = change_books.read(readings, fewest=3)
    return {year: book.budget(year, after=True), (last := _year(year, 1)): book.budget(last, after=False)}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    book = change_books.read(readings)
    if not book.lines:
        return {}
    return {(y := _year(year, before)): book.column(y, 2 * i + 1) for i, before in enumerate(YEARS_OF_ACTUALS)}
