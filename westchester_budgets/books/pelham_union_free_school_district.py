"""Pelham's proposed budget prints staff counts and three shares of each amount among the budgets.

                                   Actual     Budget  Staff   Estimated    Budget  Staff  Admin.   Program  Capital
    2110.160. Clerical Assistants  147,929   151,118   2.50     151,066   153,426   2.50           153,426
    9901.960. Transfer to Debt Service Fund (DSF)
              Principal-Serial Bonds  4,500,000  4,700,000   4,700,000  4,900,000                        4,900,000

The grand total has a figure in every column, and the columns stand in the same place on every page.
"""
from __future__ import annotations

import re

from ..by_column import Table, label_and_amounts
from ..school_books import year_before
from ..school_pdf import SchoolBudget

CODE = re.compile(r"^(?P<function>[1-9]\d{3}) ?\.(?P<object>\d{3})(?:[./ ]+\d{2,3}\.?(?!\S))? ?\.? ?(?P<name>.*)$")
GRAND_TOTAL = re.compile(r"^GRAND TOTAL\b")
SHARES = re.compile(r"3 Component Category")
MONEY = 100_000  # a total above this is no staff count


def read(readings, year: str) -> dict[str, SchoolBudget]:
    pages = readings[0]
    if not any(SHARES.search(" ".join(w[2] for w in row)) for rows in pages for row in rows[:8]):
        return {}
    totals = [[x for x, v in amounts if v > MONEY] for rows in pages for row in rows
              if GRAND_TOTAL.match((read := label_and_amounts(row))[0]) and len(amounts := read[1]) > 6]
    if not totals:
        return {}
    before = year_before(year)
    edges = {before: totals[0][1], year: totals[0][3]}
    table, above = Table(year, before), None
    for number, rows in enumerate(pages, 1):
        for i, row in enumerate(rows):
            label, amounts = label_and_amounts(row)
            if m := CODE.match(label):
                account = (m["function"], m["object"], m["name"].strip())
                # An account without amounts is a heading for the parts below it.
                above = None if table.add(number, i, *account, amounts, edges) else account
            elif label.startswith("TOTAL") or GRAND_TOTAL.match(label):
                above = None
            elif above and label and len(amounts) > 3:
                table.add(number, i, *above[:2], f"{above[2]}: {label}", amounts, edges)
    return table.result()
