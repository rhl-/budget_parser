"""The Town of Ossining's budget books to 2020, which come from the same accounting programs as the village's.

The books from 2021 on list long account numbers, and the shared reader reads them.
"""
from __future__ import annotations

import pymupdf

from ..municipal_pdf import MunicipalBudget
from . import village_of_ossining as village


def rows_of(page) -> list[list[tuple]]:
    """The page's rows without the ruled lines, which these books type as underscores."""
    rows = ([w for w in row if w[2].strip("_")] for row in village.rows_of(page))
    return [row for row in rows if row]


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        pages = [(n, rows) for n, p in enumerate(doc, 1) if (rows := rows_of(p))]
    for style in ("own-row", "short-names"):
        sign, code = village.STYLES[style]
        tables = village.with_accounts([(n, rows) for n, rows in pages if sign.search(" ".join(map(village._text, rows[:9])))], code)
        if len(tables) >= 10:
            budget = village.read_tables(tables, style, year)
            if style == "short-names":  # these reports print money coming in as negative
                for line in budget.lines:
                    if line.side == "revenue":
                        line.amount = -line.amount
            return budget
    return None
