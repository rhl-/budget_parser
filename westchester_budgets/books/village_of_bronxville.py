"""Bronxville posts its budget in pieces: for each fund a report of its spending and one of its revenue, and summaries.

So a year is read from all its files together, whichever of them is asked for, and every line keeps the file it is
from. The reports come from the village's bookkeeping software. An account's name stands on one row and its amounts on
a row below, after the items it is made up of, if any, whose amounts stand only under the newest columns.

The reports leave out the savings the general fund uses up; the summaries have those. The reports also print the
budget of the year before as it was adopted, so that year is read too, with its savings from the ten-year summary.
"""
from __future__ import annotations

import copy
import functools
import re
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pymupdf

from ..municipal_pdf import CENTS, ROUNDING, Line, MunicipalBudget, Total, page_rows, parse_amount

REPORT = re.compile(r"Account Table: (?P<fund>[A-Z]) (?P<side>EXP|REV)\b")
ACCOUNT = re.compile(r"^(?P<fund>[A-Z])\.(?P<function>\d{4})\.(?P<object>\d{4}(?:\.\d{4})?)\b ?(?P<name>.*)$")
DEPARTMENT = re.compile(r"^Dept (?P<function>\d{4}) (?P<name>.*[A-Za-z].*)$")
DEPARTMENT_TOTAL = re.compile(r"^Total Dept (?P<function>\d{4})$")
SHARE = re.compile(r".*%|\*+")  # stars stand for one that is too long
COLUMNS = 9  # a row that has an amount in all of these is an account or a total; an item has fewer
NEAR = 12  # a heading and its amounts end this close to the same place
SAVINGS = "0599"  # the state's code for savings from earlier years
PROPERTY_TAX = "1001"
FROM_ANOTHER_FUND = "5031"
SUMMARY = re.compile(r"Budget Summary|General Fund Summary")


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def _amounts(row) -> tuple[str, list[tuple[float, Decimal]]]:
    """The words of a row, and the amounts after them by their right edge. The share at the end of a row is no amount."""
    cut = len(row)
    while cut and (SHARE.fullmatch(row[cut - 1][2]) or parse_amount(row[cut - 1][2]) is not None):
        cut -= 1
    return _text(row[:cut]), [(x1, a) for _, x1, t in row[cut:] if (a := parse_amount(t)) is not None]


def _column(rows, *words: str) -> float | None:
    """The right edge of the column of a report whose heading, printed over three rows, is these words."""
    top = next((i for i, r in enumerate(rows) if _text(r).startswith("Account Description")), None)
    if top is None:
        return None
    heading = rows[top:top + 3]
    edges = [x1 for _, x1, t in heading[0] if t == words[0]]
    found = [x for x in edges if [next((t for _, x1, t in r if abs(x1 - x) < NEAR), "") for r in heading] == list(words)]
    return found[0] if len(found) == 1 else None


def read_report(pages, year: str, heading: tuple[str, str, str], file: str = "") -> MunicipalBudget:
    """One report: the spending or the revenue of one fund, from the column with this heading."""
    budget = MunicipalBudget("fund-reports", year)
    lines: dict[str, list[Line]] = defaultdict(list)
    totalled = set()
    for number, rows in enumerate(pages, 1):
        side = "revenue" if REPORT.search(" ".join(map(_text, rows[:6])))["side"] == "REV" else "expense"
        column = _column(rows, *heading)
        if column is None:
            budget.skipped.append(number)
            continue
        waiting = None  # the account or the total whose amounts come next
        for row in rows:
            label, amounts = _amounts(row)
            if len(amounts) < COLUMNS:
                whole = _text(row)
                now = ACCOUNT.match(whole) or DEPARTMENT_TOTAL.match(whole)
                if now and waiting and waiting.re is DEPARTMENT_TOTAL:
                    budget.unread.append((number, waiting[0]))
                waiting = now or waiting
                if named := DEPARTMENT.match(whole):
                    budget.names.setdefault(named["function"], named["name"])
                continue
            here = [a for x, a in amounts if abs(x - column) < NEAR]
            grand = label == "Grand"
            if len(here) != 1 or label and not grand or not grand and waiting is None:
                budget.unread.append((number, _text(row)))
            elif not grand and waiting.re is ACCOUNT:
                name = waiting["name"].rstrip(". ")  # a name that is cut off ends in dots
                line = Line(number, waiting["fund"], waiting["function"], waiting["object"], name, here[0], "", side, file=file)
                budget.lines.append(line)
                lines[line.function].append(line)
            else:
                under = budget.lines if grand else lines[waiting["function"]]
                total = Total(number, "Grand Total" if grand else f"{waiting[0]} {budget.names.get(waiting['function'], '')}".strip(), here[0])
                _compare(budget, total, under, -1 if side == "revenue" else 1)  # these reports print totals of revenue as negatives
                totalled.add("" if grand else waiting["function"])
            waiting = None
    budget.uncovered = [x for x in budget.lines if x.function not in totalled and x.amount]
    if "" not in totalled:
        budget.unread.append((len(pages), "no grand total found"))
    return budget


def _compare(budget: MunicipalBudget, total: Total, lines: list[Line], sign: int = 1, allowed: Decimal | int = CENTS) -> None:
    gap = total.amount * sign - sum(x.amount for x in lines)
    total.matches, total.after = abs(gap) <= allowed, lines[-1] if lines else None
    if total.matches:
        total.lines, total.off_by = list(lines), gap
    budget.totals.append(total)


def read_summary(rows, heading: str) -> list[tuple[str, Decimal]]:
    """The names and amounts in one column of a summary. A name can start on the rows above its amount."""
    headings = next((r for r in rows if any(w[2] == heading for w in r) and not re.match("Fiscal", _text(r))), None)
    if headings is None:
        return []
    middles = [((x0 + x1) / 2, t) for x0, x1, t in headings]
    found, words = [], []
    for row in rows[rows.index(headings) + 1:]:
        label, amounts = _amounts(row)
        words.append(label)
        if not amounts:
            continue
        cells = row[len(row) - len(amounts):]
        for (x0, x1, _), (_, amount) in zip(cells, amounts):
            if min(middles, key=lambda m: abs(m[0] - (x0 + x1) / 2))[1] == heading:
                found.append((" ".join(words), amount))
        words = []
    return found


def summarized(found: list[tuple[str, Decimal]]) -> dict | None:
    """What a summary says of a fund: its spending, its revenue but for the property tax, the tax, and the savings used."""
    part = lambda words: next((i for i, (name, _) in enumerate(found) if re.search(words, name)), None)  # noqa: E731
    spent, other, together, tax, everything = map(part, (r"Appropriations$", r"^(?=.*Estimated Revenues).*Property Taxes$", r"^(Subtotal|Total Revenues)$", r"Raised by Real Property Taxes$", r"Revenue Grand Total$"))
    if None in (spent, other, together, tax, everything) or not spent < other < together < tax < everything:
        return None
    return {"spent": found[spent][1], "other": found[other][1], "tax": found[tax][1], "all": found[everything][1],
            "savings": [(re.sub(r"^(Fund )+", "", name), amount) for name, amount in found[other + 1:together] if amount]}


def add_summary(budget: MunicipalBudget, summary: dict, page: int = 1, file: str = "") -> None:
    """Adds the savings to the general fund's revenue. The summary must agree with the reports on everything else."""
    side = lambda name: [x for x in budget.lines if (x.fund, x.side) == ("A", name)]  # noqa: E731
    tax = [x for x in side("revenue") if x.object == PROPERTY_TAX]
    other = [x for x in side("revenue") if x.object != PROPERTY_TAX]
    budget.lines += [Line(page, "A", SAVINGS, "", name, amount, "", "revenue", file=file) for name, amount in summary["savings"]]
    for name, amount, lines in (("total appropriations", summary["spent"], side("expense")), ("revenue other than the property tax", summary["other"], other),
                                ("property tax", summary["tax"], tax), ("total revenue", summary["all"], side("revenue"))):
        _compare(budget, Total(page, f"the general fund's {name} in the summary", amount), lines, allowed=ROUNDING)  # it prints whole dollars


def put_together(parts: list[MunicipalBudget], year: str) -> MunicipalBudget:
    """One budget from the reports of a year."""
    budget = MunicipalBudget("fund-reports", year)
    for part in parts:
        first = part.lines[0]
        for total in part.totals:
            total.label = f"fund {first.fund} {first.side}, {total.label}"  # page numbers alone do not say which file
        for field in ("lines", "totals", "unread", "uncovered", "skipped"):
            getattr(budget, field).extend(getattr(part, field))
        budget.names = part.names | budget.names
    return budget


def check_funds(budget: MunicipalBudget) -> None:
    """A fund's revenue must pay for its spending. This is a check across files, so no single file prints it."""
    for fund in sorted({x.fund for x in budget.lines}):
        spending, revenue = ([x for x in budget.lines if (x.fund, x.side) == (fund, side)] for side in ("expense", "revenue"))
        if spending and revenue:
            _compare(budget, Total(1, f"fund {fund}: its spending, against its revenue", sum((x.amount for x in spending), Decimal(0))), revenue)
        else:
            budget.unread.append((1, f"fund {fund}: only its {'spending' if spending else 'revenue'} was found"))


@functools.lru_cache(maxsize=4)
def read_year(files: tuple[Path, ...], year: str) -> MunicipalBudget | None:
    end = int(year[:4]) + 1
    before = f"{end - 2}-{(end - 1) % 100:02d}"
    reports, summaries = {}, []
    for path in files:
        with pymupdf.open(path) as doc:
            pages = [page_rows(page) for page in doc]
        top = " ".join(map(_text, pages[0][:6])) if pages else ""
        if found := REPORT.search(top):
            reports[found["fund"], found["side"]] = pages, path.name
        elif len(pages) == 1 and SUMMARY.search(top):
            summaries.append((pages[0], path.name))
    if ("A", "EXP") not in reports:
        return None

    def book(name: str, heading: tuple[str, str, str], columns: tuple[str, ...]) -> MunicipalBudget:
        parts = [read_report(pages, name, heading, file) for _, (pages, file) in sorted(reports.items())]
        budget = put_together([p for p in parts if p.lines], name)
        budget.unread += [(1, "a report without lines under this year's heading") for p in parts if not p.lines]
        said = ((summary, file) for column in columns for rows, file in summaries if (summary := summarized(read_summary(rows, column))))
        if summary := next(said, None):
            add_summary(budget, summary[0], file=summary[1])
        else:
            budget.unread.append((1, "no summary of the general fund found"))
        check_funds(budget)
        return budget

    budget = book(year, (str(end), "ADOPTED", "Stage"), ("General", str(end)))
    passed_on = sum(x.amount for x in budget.lines if (x.fund, x.object) == ("L", FROM_ANOTHER_FUND))
    if passed_on:
        budget.remarks.append(f"the general fund pays the library fund ${passed_on:,.0f}, so that money is counted in both funds")
    earlier = book(before, ("Original", str(end - 1), "Budget"), (str(end - 1),))
    return replace(budget, earlier=[earlier])


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    path = Path(path)
    place = path.name.split("_")[0]
    files = {path, *path.parent.glob(f"{place}_{year}_adopted_*.pdf")}
    return copy.deepcopy(read_year(tuple(sorted(files)), year))  # whoever reads it can change it
