"""Pleasantville: a software report whose title names the year the budget ends in ("FYE 2023 ADOPTED BUDGET"), while the website
names it for the year before. It prints the last adopted budget beside the new one, so each book gives two."""
from __future__ import annotations

import re
from collections import Counter

import pymupdf

from .. import municipal_pdf

TITLE = re.compile(r"\bFYE (20\d\d) ADOPTED BUDGET\b")


def read(path, year, scan):
    with pymupdf.open(path) as doc:
        printed = Counter(TITLE.findall(" ".join(" ".join(page.get_text().split()) for page in doc)))
    if not printed:
        return None
    year = printed.most_common(1)[0][0]
    budget, before = municipal_pdf.read(path, year), municipal_pdf.read(path, str(int(year) - 1))
    if before and (budget is None or not budget.lines):
        return before  # a heading the shared reader cannot place
    if before:
        budget.earlier = [before]
    return budget
