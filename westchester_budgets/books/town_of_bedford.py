"""Bedford's drafts use its adopted budget's layout, with "Tentative" over the column and a watermark across the pages."""

import re
from dataclasses import replace

import pymupdf

from .. import municipal_pdf

STAGE = re.compile(r"^\d{4} (Tentative|Preliminary) Budget$", re.M | re.I)
# The watermark's words land inside the rows. The headings use small letters, so they stay.
WATERMARK = r"^(TENTATIVE|PRELIMINARY|BUDGET)$"


def read(path, year, scan=None):
    with pymupdf.open(path) as doc:
        stage = STAGE.search(doc[0].get_text())
    if not stage:
        return None  # the shared reader does the adopted ones
    style = next(s for s in municipal_pdf.STYLES if s.name == "org-object")
    # The years over the other columns stand so close to the amounts that they would join two columns into one.
    others = "|".join(str(int(year) - n) for n in (1, 2, 3))
    budget = municipal_pdf.read(path, year, replace(style, noise=rf"{WATERMARK}|^({others})$", called=(named := rf"(?i)\b{stage[1]}\b"), adopted=named))
    budget.tentative = 0  # marked so because it is one
    return budget
