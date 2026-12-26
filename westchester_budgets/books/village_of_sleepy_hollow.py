"""The Village of Sleepy Hollow's budget books, which the village makes with a spreadsheet.

The shared reader reads their lines. What it cannot know is that

* the title and the number of a page can stand so close to its table that they are taken for a part of it;
* "Exhibit A" in front adds up both sides of every fund, and says how much of the village's savings is used. So it
  proves the lines a second time, also where a total at the end of the general fund was not brought up to date;
* "total expenditures" leaves out the transfers printed just above it.
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf

from .. import book_errors, municipal_pdf
from ..municipal_pdf import ROUNDING, Line, MunicipalBudget, Total, _trailing_amounts, page_rows

TITLE = re.compile(r"VILLAGE OF SLEEPY HOLLOW 20\d\d/20\d\d (FINAL )?BUDGET")
PAGE_NUMBER = re.compile(r"Page \d+")
EXHIBIT = "SUMMARY OF BUDGET - OPERATING FUNDS"
FUNDS = ("", "A", "C", "E", "F", "G")  # the columns of Exhibit A: all funds, general, sanitation, parking, water, sewer
ROWS = {
    "spending": re.compile(r"^TOTAL EXPENDITURES AND OTHER FINANCING USES"),
    "revenue": re.compile(r"^ESTIMATED REVENUE OTHER THAN REAL PROPERTY TAX LEVY"),
    "tax": re.compile(r"^BE RAISED BY REAL PROPERTY TAX LEVY"),
}
USED = re.compile(r"^APPROPRIATED (\w+ )?FUND BALANCE")  # savings, on a row for each kind
PROPERTY_TAX = "1001"
TRANSFERS = "9901"
SAVINGS = "0599"  # the state's code for savings a budget uses
MISPRINT = "page {} of this book gives {:,} as the general fund's {}, but the lines add up to {:,}, which is also what the summary on page {} says"
BESIDE = "this book also prints the {} budget as adopted, beside its own, but does not say how much of the village's savings that one used"


@book_errors.checked
def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        exhibit = next(((n, found) for n, page in enumerate(doc, 1) if EXHIBIT in page.get_text() and (found := read_exhibit(page_rows(page)))), None)
        titled = sum(bool(TITLE.search(" ".join(page.get_text().split()))) for page in doc)
        if not exhibit and scan:
            budget = municipal_pdf.read_scan(path, scan, year)
            return budget and sort_sides(budget)
        if not exhibit or titled < 20:
            return None
        for page in doc:
            clear(page)
        book = doc.tobytes()
    budget = municipal_pdf.read(book, year)
    if budget is None:
        return None
    compare(budget, *exhibit)
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    past = municipal_pdf.read(book, before)
    if past and past.lines:
        totals_without_transfers(past)
        if not past.problems() and in_order(past):
            budget.remarks.append(BESIDE.format(before))
            budget.earlier = [past]
    return budget


def sort_sides(budget: MunicipalBudget) -> MunicipalBudget:
    """The scanned book of 2011-12 has all revenue behind all spending, but not every page of it says so."""
    first = min((x.page for x in budget.lines if x.side == "revenue" and x.function == PROPERTY_TAX), default=None)
    for x in budget.lines if first else ():
        x.side = "revenue" if x.page >= first else "expense"
    general = {side: [x for x in budget.lines if (x.fund, x.side) == ("A", side)] for side in ("expense", "revenue")}
    whole = {
        "TOTAL EXPENDITURES": [x for x in general["expense"] if x.function != TRANSFERS],
        "TOTAL TRANSFERS": [x for x in general["expense"] if x.function == TRANSFERS],
        "TOTAL GENERAL FUND": general["expense"],
        "TOTAL GENERAL REVENUES": general["revenue"],
        "TOTAL GENERAL FUND REVENUES": general["revenue"],
    }
    budget.totals = [t if t.matches or t.label.upper() not in whole else compared(t.page, t.label, t.amount, whole[t.label.upper()]) for t in budget.totals]
    covered = {id(x) for t in budget.totals if t.matches for x in t.lines}
    budget.uncovered = [x for x in budget.uncovered if id(x) not in covered]
    budget.scanned = True
    return budget


def in_order(past: MunicipalBudget) -> bool:
    """Whether every fund of the year before balances. Only the general fund uses savings, which may leave its revenue short."""
    gaps = {f: sum(x.amount if x.side == "revenue" else -x.amount for x in past.lines if x.fund == f) for f in FUNDS[1:]}
    return all(gap <= ROUNDING if f == "A" else abs(gap) <= ROUNDING for f, gap in gaps.items())


def clear(page) -> None:
    """Takes the title and the page number off a page."""
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                text = " ".join(span["text"].split())
                if TITLE.fullmatch(text) or PAGE_NUMBER.fullmatch(text):
                    page.add_redact_annot(span["bbox"])
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)


def read_exhibit(rows) -> tuple[dict[str, dict[str, Decimal]], list[tuple[str, str, Decimal]]] | None:
    """The amounts of Exhibit A by row and fund, and the savings used as (fund, name, amount).

    None where a row that must be there cannot be read.
    """
    found, used = {}, []
    for row in rows:
        words, amounts = _trailing_amounts(row)
        label = " ".join(w[2] for w in words)
        if USED.match(label):
            used.append((label, amounts))
        for name, pattern in ROWS.items():
            if pattern.match(label):
                found[name] = amounts
    edges = [x for x, _ in found.get("spending", [])]
    if len(edges) != len(FUNDS) or set(found) != set(ROWS):
        return None

    def by_fund(amounts) -> dict[str, Decimal]:
        nearest = {FUNDS[min(range(len(edges)), key=lambda i: abs(edges[i] - x))]: amount for x, amount in amounts}
        return {f: nearest.get(f, Decimal(0)) for f in FUNDS[1:]}

    savings = [(fund, label.capitalize(), amount) for label, amounts in used for fund, amount in by_fund(amounts).items() if amount]
    return {name: by_fund(amounts) for name, amounts in found.items()}, savings


def compare(budget: MunicipalBudget, page: int, found: tuple) -> None:
    """Checks both sides of every fund against Exhibit A, and adds the savings the budget uses."""
    exhibit, savings = found
    totals_without_transfers(budget)
    wrong = [t for t in budget.totals if not t.matches]
    for fund in FUNDS[1:]:
        lines = [x for x in budget.lines if x.fund == fund]
        income = [x for x in lines if x.side == "revenue"]
        spent = [x for x in lines if x.side == "expense"]
        parts = [("spending", spent), ("revenue", [x for x in income if x.function != PROPERTY_TAX]), ("tax", [x for x in income if x.function == PROPERTY_TAX])]
        checks = [compared(page, f"Exhibit A, {name} of fund {fund}", exhibit[name][fund], found) for name, found in parts]
        budget.totals += checks
        used = [Line(page, f, SAVINGS, "", name, amount, "", "revenue") for f, name, amount in savings if f == fund]
        budget.lines += used
        gap = exhibit["revenue"][fund] + exhibit["tax"][fund] + sum(x.amount for x in used) - exhibit["spending"][fund]
        if abs(gap) > ROUNDING:
            budget.unread.append((page, f"revenue and savings of fund {fund} differ from its spending by {gap:,}"))
        if fund == "A" and all(c.matches for c in checks):
            for label, name, found in (("TOTAL GENERAL FUND REVENUES", "revenue", income), ("TOTAL GENERAL FUND", "spending", spent)):
                budget.remarks += [MISPRINT.format(t.page, t.amount, name, sum(x.amount for x in found), page) for t in wrong if t.label.upper() == label]
    covered = {id(x) for t in budget.totals if t.matches for x in t.lines}
    budget.uncovered = [x for x in budget.uncovered if id(x) not in covered]


def totals_without_transfers(budget: MunicipalBudget) -> None:
    """Compares "total expenditures", which stands below the transfers, with the lines before them."""
    for i, t in enumerate(budget.totals):
        if t.label.upper() == "TOTAL EXPENDITURES" and not t.matches:
            again = compared(t.page, t.label, t.amount, [x for x in budget.lines if (x.fund, x.side) == ("A", "expense") and x.function != TRANSFERS])
            if again.matches:
                budget.totals[i] = again


def compared(page: int, label: str, amount: Decimal, lines: list[Line]) -> Total:
    """A printed total beside its lines. The spreadsheet rounds what it prints, so it can miss them by a dollar or two."""
    gap = amount - sum(x.amount for x in lines)
    close = abs(gap) <= (ROUNDING if amount > 1000 else 0)
    return Total(page, label, amount, close, None if close or not lines else lines[-1], lines if close else [], gap if close else Decimal(0))
