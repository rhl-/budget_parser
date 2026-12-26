"""Budgets whose own printed figures do not agree, checked by hand against the page and shown with a note.

`reference/book_errors.json` lists them. Each entry has the exact problems that its reader reports, and the page and amounts
behind them. A book is let through only while its reader reports those problems and no others, so a line misread
later still keeps it off the site.

To take one off the site, delete its entry; to take all of them off, set "show" to false. Then run `municipal` and `school-books`.
"""
from __future__ import annotations

import functools
import json
from pathlib import Path

LISTING = Path(__file__).parent.parent / "reference/book_errors.json"


def listed(path: Path = LISTING) -> dict[str, dict]:
    """The entries by the name of the book's file."""
    listing = json.loads(path.read_text())
    return {book["file"]: book for book in listing["books"]} if listing["show"] else {}


def note(error: dict) -> str:
    """What does not agree, in a sentence."""
    if "twice" in error:
        return f"The total on page {error['page']} counts the ${error['twice']:,} {error['what']} twice."
    if "left_out" in error:
        where = "the same page" if error["total_page"] == error["page"] else f"page {error['total_page']}"
        return f"The ${error['left_out']:,} for {error['what']} on page {error['page']} is not in the total on {where}."
    year = f" for FY{error['year']}" if "year" in error else ""
    lines = f"the amounts {error['where']}" if "where" in error else "the lines"
    difference = abs(error["printed"] - error["lines"])
    return (f"Page {error['page']} prints ${error['printed']:,} for {error['what']}{year}, but {lines} add up to ${error['lines']:,}, "
            f"which is ${difference:,} {'less' if error['lines'] < error['printed'] else 'more'}.")


def notes(file: str) -> list[str]:
    return [note(e) for e in book["errors"]] if (book := listed().get(file)) else []


def excuse(budget, book: dict | None):
    """Clear the problems of a municipal budget that are the book's own, if they are exactly the ones listed."""
    if budget is None or book is None or sorted(budget.problems()) != sorted(book["problems"]):
        return budget
    misprints = {id(t) for t in budget.misprints()}  # these are said in a note already
    for total in budget.totals:
        total.matches = total.matches or id(total) not in misprints
    budget.unread, budget.uncovered = [], []
    budget.remarks = [r for r in budget.remarks if r not in book.get("explains", ())]
    return budget


def checked(read):
    """For a place's `read`: lets through the books listed here."""
    @functools.wraps(read)
    def wrapped(path, year, scan=None):
        budget = read(path, year, scan)
        return excuse(budget, listed().get(Path(path).name))
    return wrapped
