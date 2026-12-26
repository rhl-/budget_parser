"""Somers describes every account in a sentence or more, and prints the amounts beside its first line.

    BUSINESS ADMINISTRATION (1310)                                   ACTUAL     ACTUAL     BUDGET   PROPOSED
    100   The Assistant Superintendent for Business and Operations  699,210    691,275    730,108    781,942
          of the District reports directly to the Superintendent of ...
          BUSINESS ADMINISTRATION                                   893,881  1,092,245    982,423  1,037,174
    AUDITING (1320)                                                  62,450     67,980     65,480     68,000

An account without parts has its amounts beside its own name, before any description.
"""
from __future__ import annotations

import re

from ..by_column import Table, label_and_amounts
from ..school_books import year_before
from ..school_pdf import SchoolBudget

HEADING = re.compile(r"APPROPRIATIONS ACTUAL ACTUAL BUDGET PROPOSED")
FUNCTION = re.compile(r"^(?:(?P<first>\d{3}) )?(?P<name>[A-Z].*?) ?\((?P<function>[1-9]\d{3})(?P<more>[/,-]\d{4})*\)")
PART = re.compile(r"^(?P<object>\d{3})\b ?(?P<name>.*)$")
END = re.compile(r"^TOTAL GENERAL FUND APPROPRIATIONS")


def read(readings, year: str) -> dict[str, SchoolBudget]:
    before = year_before(year)
    table = Table(year, before)
    function = name = ""
    filled: set[str] = set()  # accounts that have their amounts, so that another row of them is a total
    for number, rows in enumerate(readings[0], 1):
        texts = [" ".join(w[2] for w in r) for r in rows]
        if not any(HEADING.search(t) for t in texts):
            continue
        waiting = None  # amounts printed a row above their part
        for i, row in enumerate(rows):
            label, amounts = label_and_amounts(row)
            part, below = "", texts[i + 1] if i + 1 < len(rows) else ""
            heading = FUNCTION.match(texts[i])
            other = heading and heading["name"] != name
            if END.match(label):
                return table.result()
            if heading and amounts and amounts[0][1] == -int(heading["function"]):  # "(1040)" is no amount here
                amounts = amounts[1:]
            if len(amounts) == 5 and not label:  # a part without a description
                label, amounts = row[0][2], amounts[1:]
            if len(amounts) == 3 and i + 1 < len(rows) and len(rows[i + 1]) == 1:  # the last amount fell onto the next row
                amounts = amounts + label_and_amounts(rows[i + 1])[1]
            amounts = amounts[-4:] if len(amounts) >= 4 else []  # a description can end in a dash
            if heading:
                if function and function not in filled and heading["function"] not in function:
                    # "CURRICULUM DEVELOPMENT (2010)", then "STAFF DEVELOPMENT (2070)", with one set of parts
                    function, name = f"{function}+{heading['function']}", f"{name}; {heading['name']}"
                elif heading["function"] not in function or other:
                    function, name = heading["function"], heading["name"]
                part, text = heading["first"] or "", name
            elif label.startswith("TOTAL"):
                continue
            elif m := PART.match(label):
                part, text = m["object"], m["name"] or name
                amounts, waiting = amounts or waiting, None
            elif amounts and not label:
                waiting = amounts
                continue
            elif amounts and (label.endswith(",") or below.startswith("(")) and (m := re.search(r"\(([1-9]\d{3})\b", below)):
                function, name = m[1], label  # the name runs on, and its code stands on the next row
                text = name
            else:
                text = name
            if not amounts or not function or (function in filled and not part and not other):
                continue
            table.add(number, i, function, part, text, amounts, {before: amounts[2][0], year: amounts[3][0]}, f"{function}.{part}" if part else function)
            filled.add(function)
    return table.result()
