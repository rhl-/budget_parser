"""New Rochelle's older books print three years beside each part of an account, and list some parts by school.

                                      2015 - 2016    2016 - 2017    2017 - 2018
                                        ACTUAL          BUDGET         BUDGET
    2110 - TEACHING-REGULAR SCHOOL
       164 AIDES SALARIES                 40,779          42,021         42,651
       220 COMPUTER EQUIPMENT
             NRHS                         13,630               0          5,700
       220 TOTAL                          13,630               0         36,089

The books since 2020-21 have another layout, which the shared reader knows.

The 2017-18 book does not add up itself. Its pages for special education come to $212,780 more than its own summary has,
and those for attendance, guidance, health, psychologists and social workers to $73,498 less.
"""
from __future__ import annotations

import re
from statistics import median

from ..by_column import Table, label_and_amounts
from ..school_books import year_before
from ..school_pdf import SchoolBudget

HEADING = re.compile(r"^ACTUAL BUDGET BUDGET$")
ACCOUNT = re.compile(r"^(?P<function>[1-9]\d{3})\.(?P<object>\d{3}) (?:- )?(?P<name>[A-Z].*)$")  # "9905.910 - TRANSFER TO CAPITAL"
FUNCTION = re.compile(r"^(?P<function>[1-9]\d{3}) ?[-·] ?(?P<name>[A-Z].*)$")
PART = re.compile(r"^(?P<object>\d{3}(?:\.\d\d)?|45E)(?:[/1]1\d\d)? (?P<name>[A-Z0-9].*)$")
ZERO = {"o", "O", "°"}
LETTERS = re.compile(r"^[tlI\dO]{1,3}(,[\dO]{3})+$")  # "tO,OOO" is 10,000
COMMA_AS_DIGIT = re.compile(r"^(\d{2,3})\d(\d{3})$")  # "892672" is 89,672: the book has a comma in every amount


def _mend(row) -> list:
    """The row with the misread zeros and commas of its amounts put right. "1601161", first in a row, is a code."""
    def word(w):
        text = "0" if w[2] in ZERO else COMMA_AS_DIGIT.sub(r"\1,\2", w[2])
        if LETTERS.match(text):
            text = text.translate(str.maketrans("tlIO", "1110"))
        return (*w[:2], text, *w[3:])
    return [w if i == 0 and len(w[2]) > 1 else word(w) for i, w in enumerate(row)]


def read(readings, year: str) -> dict[str, SchoolBudget]:
    before = year_before(year)
    table = Table(year, before)
    function = part = name = ""
    for number, rows in enumerate(readings[0], 1):
        start = next((i for i, r in enumerate(rows) if HEADING.match(" ".join(w[2] for w in r))), None)
        if start is None:
            continue
        parsed = [(i, *label_and_amounts(_mend(row))) for i, row in enumerate(rows) if i > start]
        full = [a for _, _, a in parsed if len(a) == 3]
        if not full:
            continue
        edges = {y: median(a[k][0] for a in full) for y, k in ((before, 1), (year, 2))}
        waiting: list = []  # amounts printed a row above their account
        for k, (i, label, amounts) in enumerate(parsed):
            following = parsed[k + 1] if k + 1 < len(parsed) else (0, "end", [])
            if m := ACCOUNT.match(label):
                function, part, name = m["function"], m["object"], m["name"]
                amounts, waiting = amounts or waiting, []
            elif m := FUNCTION.match(label):
                function, part, name = m["function"], "", m["name"]
                for budget in table.budgets.values():
                    budget.names.setdefault(function, name)
                continue
            elif m := PART.match(re.sub(r"^(\d\d) (\d) ", r"\1\2 ", label)):
                part, name = m["object"], m["name"]
            elif "TOTAL" in label:
                part = ""
                continue
            elif part and label and amounts:  # one school's share of the part above
                table.add(number, i, function, part, f"{name}, {label}", amounts, edges)
                continue
            else:
                waiting = amounts if not label else []
                continue
            if "TOTAL" in name:
                part = ""
                continue
            if not following[1] and len(amounts) < 3:  # some of its amounts fell onto the next row
                amounts = amounts + following[2]
            if amounts:
                table.add(number, i, function, part, name, amounts, edges)
                part = ""  # it has its amounts, so that what follows is not a share of it
    return table.result()
