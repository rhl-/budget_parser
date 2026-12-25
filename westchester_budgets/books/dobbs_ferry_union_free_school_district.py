"""Dobbs Ferry's detailed budget report fills the percentage with stars where it cannot be worked out.

    Budget Account    Description         Adopted   Proposed     Change     Percent
    1480-490-04-0000  PUBLIC INFO-BOCES         -   7,975.00   7,975.00   ****.**%

The stars, on accounts that had no money the year before, hide the amounts beside them from the shared
reader. Without them it makes out both budgets.
"""
from __future__ import annotations

import re

from .. import school_pdf
from ..school_pdf import SchoolBudget

STARS = re.compile(r"^\*+\.\*+%$")


def read(readings, year: str) -> dict[str, SchoolBudget]:
    pages = [[[w for w in row if not STARS.match(w[2])] for row in page] for page in readings[0]]
    own = school_pdf.read(pages, year)
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    return {year: own, before: school_pdf.read(pages, before, beside=own)}
