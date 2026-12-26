"""Chappaqua prints five columns, with cells left empty and sometimes a second code beside the name.

    Budget Codes                              Budget     Actual     Budget  Projection     Budget  Variance $
    Auto Allowance         1430-150-31 A       4,800                 4,800       4,800      4,800
    Textbooks - English    2110-480-26 225    11,500     14,492     10,925       9,000     12,000
    TOTAL 1430                              $ 730,200  $ 733,423  $ 757,855  $ 724,519  $ 798,549  $ 40,694
"""
from __future__ import annotations

import re

from ..by_column import Table, label_and_amounts
from ..school_books import year_before
from ..school_pdf import SchoolBudget

CODE = re.compile(r"(?P<code>(?P<function>[1-9]\d{3})-(?P<object>\d{3})-\d\d)\b")
HEADING = re.compile(r"Budget\W+Actual\W+Budget\W+Projection\W+Budget", re.I)
TOTAL = re.compile(r"\W*total\b", re.I)


def read(readings, year: str) -> dict[str, SchoolBudget]:
    table, last = Table(year, before := year_before(year)), None
    for number, rows in enumerate(readings[0], 1):
        if not any(HEADING.search(" ".join(w[2] for w in r)) for r in rows):
            continue
        full = [a[1:] if a[0][1] in range(1000, 10000) and len(a) > 6 else a for r in rows
                if TOTAL.match((x := label_and_amounts(r))[0]) and len(a := x[1]) >= 6]
        columns = [x for x, _ in full[0][:5]] if full else last
        if not columns:
            continue
        last = columns
        for i, row in enumerate(rows):
            label, amounts = label_and_amounts(row)
            if m := CODE.search(label):
                name = label[:m.start()].strip(" -") or label[m.end():].strip()
                table.add(number, i, m["function"], m["object"], name, amounts, {year: columns[4], before: columns[2]}, m["code"])
    return table.result()
