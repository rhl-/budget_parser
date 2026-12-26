"""Mount Vernon's superintendent's budget of 2023-24 prints every amount in brackets, positive or not.

                                                             ACTUAL        ADOPTED      ESTIMATED      PROPOSED     INCREASE
                                                            SPENDING        BUDGET         ACTUAL        BUDGET   (DECREASE)
    A91240 -1660-0  PER DIEM SALARIES  DISTRICT WIDE     ($   5,247)    ($     500)    ($       -)                ($ (500)

A decrease has a second pair of brackets. Empty cells are common, so the amounts go by their columns.
"""
from __future__ import annotations

import re

from ..by_column import Table, label_and_amounts
from ..school_books import year_before
from ..school_pdf import SchoolBudget

CODE = re.compile(r"^(?:A9?)?(?P<function>[1-9]\d{3}) ?[-.](?P<object>\d{3})\d-\w+ ?(?P<name>.*)$")
HEADING = re.compile(r"SPENDING BUDGET ACTUAL BUDGET")
END = re.compile(r"^TOTAL GENERAL FUND BUDGET")
IN_BRACKETS = re.compile(r"^([\d,]+|-\s*)\)$")


def _plain(row) -> list:
    """The row without the brackets that every amount has."""
    out = []
    for x0, x1, text in row:
        if text == ")" and out:  # "-   )", an empty cell in two pieces
            out[-1] = (out[-1][0], x1, out[-1][2])
        elif text != "($":
            out.append((x0, x1, m[1].strip() if (m := IN_BRACKETS.match(text)) else text))
    return out


def read(readings, year: str) -> dict[str, SchoolBudget]:
    before = year_before(year)
    table, edges, account = Table(year, before), None, None
    for number, rows in enumerate(readings[0], 1):
        if not any(HEADING.search(" ".join(w[2] for w in r)) for r in rows):
            continue
        read_rows = [label_and_amounts(_plain(r)) for r in rows]
        full = next((a for label, a in read_rows if len(a) == 5), None)  # the columns stand still through the book
        edges = {before: full[1][0], year: full[3][0]} if full else edges
        above = ""
        for i, (label, amounts) in enumerate(read_rows):
            if END.match(label):
                return table.result()
            above, wrapped = label, above
            if label.startswith("TOTAL") or (wrapped.startswith("TOTAL") and amounts and not CODE.match(label) and not read_rows[i - 1][1]):
                continue  # a total, whose name can run on to the row with the amounts
            if m := CODE.match(label):
                account = (m["function"], m["object"], m["name"])
            elif account and label and not re.match(r"\d{4}\b", label):  # rows without a code go on with the account above them
                account = (*account[:2], label)
            elif label:
                continue
            if account and edges and (len(amounts) >= 2 or label):
                table.add(number, i, *account, amounts, edges)
    return table.result()
