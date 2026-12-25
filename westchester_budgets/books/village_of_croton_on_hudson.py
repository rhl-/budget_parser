"""Croton-on-Hudson posts each year's budget in pieces: one file for a fund's spending, another for its revenue.

So a year is read from all its files together, whichever of them is asked for, and every line keeps the file it
is from. The general fund's revenue file leaves out what taxes and savings pay for in most years. The one-page
summary of the same budget has those, and what it says of the rest must agree with the other files.

The adopted amounts are always the last column, right after the proposed ones.
"""
from __future__ import annotations

import copy
import functools
import re
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pymupdf

from .. import municipal_pdf
from ..municipal_pdf import Line, MunicipalBudget, Total, page_rows, parse_amount, year_pattern

LINE = re.compile(r"(?:^|\s)(?P<fund>[A-Z])(?P<function>\d{4}) (?P<object>\d{4})(?: -)?(?: (?P<name>.*))?$")
DEPARTMENT = re.compile(r"^[A-Z]?(?P<function>[1-9]\d{3}) ?-? ?(?P<name>[A-Z][A-Za-z].*)$")
TOTAL = re.compile(r"\btotal\b", re.I)
SAME_AGAIN = re.compile(r"less taxes", re.I)  # the fund's total once more, without the property tax
PROPOSED = re.compile(r"proposed|tentative|budget", re.I)  # the heading before the last: "BUDGET OFFICER" is another name for it
FOOTER = re.compile(r"^page\b", re.I)
SAVINGS = "0599"  # the state's code for savings from earlier years
PROPERTY_TAX = "1001"
# Books up to 2015-16 are forms: the department stands above the table, and the table lists only kinds of costs.
FORM = re.compile(r"CODE:(?P<fund>[A-Z])(?P<function>\d{4})")
FORM_NAME = re.compile(r"^ADMINISTRATIVE UNIT: (?P<name>.+?) ?CODE ?:(?!.*(?:-|TO))")
FORM_LINE = re.compile(r"(?P<first>\d{3,4})[ .](?P<second>(?:\d ?){4}(?!\d))?(?P<name>.*)")
FORM_TITLE = re.compile(r"JUNE(20\d\d)-?MAY20(\d\d)")
FORM_YEAR = re.compile(r"\b6/1/(20\d\d)\b.*\b5/31/20(\d\d)\b")  # over the column; a title can be left over from the year before
SUMMARY = re.compile(r"BUDGETSUMMARY")
SUMMARY_ROW = re.compile(r"^(?:(?P<all>TOTAL APPROPRIATIONS)|(?P<other>NON ?-? ?TAX REVENUES)|(?P<savings>APPROPRIATED .*)"
                         r"|(?P<late>SUPPLEMENTAL TAX BILLS)|(?P<levy>TOTAL TAX LEVY))$", re.I)
MOST_PAGES = 90  # a longer file lists every purchase behind the lines


def _rows(page) -> list[list[tuple]]:
    return [[(x0, x1, text.replace("\u2010", "-")) for x0, x1, text in row] for row in page_rows(page)]


def _close_up(row) -> list[tuple]:
    """A form's row with "S U P P L I E S" put back together. There the space between words is three times that between letters."""
    gaps = [b[0] - a[1] for a, b in zip(row, row[1:]) if len(a[2]) == len(b[2]) == 1 and (a[2] + b[2]).isalpha()]
    out, last = [], ""
    for x0, x1, text in row:
        near = out and gaps and x0 - out[-1][1] <= 1.2 * min(gaps)
        if near and 1 in (len(text), len(last)) and "&" not in (text, last) and re.search("[A-Za-z]", last + text):
            out[-1] = (out[-1][0], x1, out[-1][2] + text)
        else:
            out.append((x0, x1, text))
        last = text
    return out


def _squeezed(rows) -> str:
    """The text without its spaces. The forms print their titles as "G E N E R A L"."""
    return "".join(w[2] for r in rows for w in r).upper()


def _split(row) -> tuple[str, list[tuple[float, Decimal]]]:
    """The words of a row and the amounts after them, by their right edge. A dollar sign can stand apart from its amount."""
    cut = len(row)
    while cut and (row[cut - 1][2] == "$" or parse_amount(row[cut - 1][2]) is not None):
        cut -= 1
    return " ".join(w[2] for w in row[:cut]), [(x1, a) for _, x1, t in row[cut:] if (a := parse_amount(t)) is not None]


def adopted_from(rows, year: str, called: str = "adopted") -> float | None:
    """Amounts that end to the right of this are adopted. None for a page whose last column is not this year's adopted one."""
    at = next((i for i, r in enumerate(rows) if len(r) > 1 and r[-1][2].lower() == called and any(PROPOSED.fullmatch(w[2]) for w in r[:-1])), None)
    if at is None:
        return None
    middle = (rows[at][-1][0] + rows[at][-1][1]) / 2
    before = max((x0 + x1) / 2 for x0, x1, text in rows[at] if PROPOSED.fullmatch(text))
    heading = " ".join(w[2] for r in rows[max(0, at - 2):at + 6] for w in r if (w[0] + w[1]) / 2 > (before + middle) / 2)
    form = FORM_YEAR.search(heading) or FORM_TITLE.search(_squeezed(rows[:at]))
    if not (f"{form[1]}-{form[2]}" == year if form else year_pattern(year).search(heading)):
        return None
    edge = max([middle, *(x for r in rows[at + 1:] if not FOOTER.match(r[0][2]) for x, _ in _split(r)[1])])  # amounts are aligned on their right, under the heading
    return edge - (middle - before) / 2


def _account(whole: str, form) -> dict | None:
    """The parts of the account a row begins with, or None."""
    if m := LINE.search(whole):
        return m.groupdict()
    if not form or not (m := FORM_LINE.fullmatch(whole)):
        return None
    first, second, department = m["first"], (m["second"] or "").replace(" ", ""), form["function"]
    # A form for several departments prints both numbers: "1910.4000 INSURANCE", but "6000 9710 SERIAL BOND".
    if second and (whole[len(first)] == "." or first == department):
        first, department = second, first
    elif second:
        department = second
    return {"fund": form["fund"], "function": department, "object": first, "name": m["name"]}


def read_pages(pages, year: str, file: str = "") -> MunicipalBudget:
    """One file: the revenue or the spending of one fund."""
    budget = MunicipalBudget("fund-files", year)
    stack: list[tuple[Decimal, list[Line]]] = []
    revenue = any("REVENUE" in _squeezed(rows[:8]) for rows in pages)
    columns = [adopted_from(rows, year) for rows in pages]
    for number, (rows, left) in enumerate(zip(pages, columns), 1):
        form = FORM.search(_squeezed(rows[:9]))
        if left is None and form and any(columns):  # one page of an adopted form can still head this column "Requested"
            left = adopted_from(rows, year, "requested")
        if left is None:
            if any(_account(_split(r)[0], form) for r in rows):
                budget.skipped.append(number)
            continue
        for row in rows:
            label, amounts = _split(_close_up(row) if form else row)
            here = [a for x, a in amounts if x > left]
            if form and (m := FORM_NAME.match(" ".join(w[2] for w in _close_up(row)))):
                budget.names.setdefault(form["function"], m["name"])
            elif account := _account(label, form):
                if len(here) > 1:
                    budget.unread.append((number, label))
                elif not here:
                    budget.blank.append((number, label))
                else:
                    if revenue and form:
                        account["function"] = "1000"
                    line = Line(number, account["fund"], account["function"], account["object"], (account["name"] or "").strip(), here[0], "", file=file)
                    budget.lines.append(line)
                    stack.append((line.amount, [line]))
            elif amounts and TOTAL.search(label) and not SAME_AGAIN.search(label):
                total = Total(number, label, here[-1] if here else Decimal(0))  # an empty cell: nothing this year
                if all(x.amount % 1 == 0 for x in budget.lines):
                    total.amount = total.amount.quantize(Decimal(1), ROUND_HALF_UP)  # lines in dollars under a total with cents
                budget.totals.append(total)
                if stack:
                    municipal_pdf._collapse(stack, total)
                else:
                    total.matches = not total.amount
            elif not amounts and (m := DEPARTMENT.match(label)):
                budget.names.setdefault(m["function"], m["name"])
    revenue = revenue or any(x.function == "1000" for x in budget.lines)
    for x in budget.lines:
        x.side = "revenue" if revenue else "expense"
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def read_summary(rows, year: str) -> list[tuple[str, str, Decimal]]:
    """The adopted column of the general fund's one-page summary, as (what it is, name, amount)."""
    left = adopted_from(rows, year)
    if left is None:
        return []
    found = []
    for row in rows:
        label, amounts = _split(row)
        here = [a for x, a in amounts if x > left]
        if here and (m := SUMMARY_ROW.match(label.strip())):
            found.append((m.lastgroup, label.strip(), here[0]))
    return found


def add_taxes(budget: MunicipalBudget, summary, file: str = "") -> None:
    """Adds what the revenue file leaves out: the property tax, late tax bills and savings that are used up."""
    stated = Counter()
    for kind, _, amount in summary:
        stated[kind] += amount
    taxes = [x for x in budget.lines if (x.fund, x.side, x.object) == ("A", "revenue", PROPERTY_TAX)]
    already = sum(x.amount for x in taxes)  # some years' files have the tax, with or without the late bills
    if not already:
        budget.lines = [x for x in budget.lines if not any(x is t for t in taxes)]
    if not any((x.fund, x.side) == ("A", "revenue") for x in budget.lines):
        return
    for kind, name, amount in summary:
        code = {"levy": ("1000", PROPERTY_TAX), "late": ("1000", PROPERTY_TAX), "savings": (SAVINGS, "")}.get(kind)
        if code and amount and not (kind == "levy" and already or kind == "late" and abs(already - stated["levy"] - stated["late"]) <= 1):
            budget.lines.append(Line(1, "A", *code, name.capitalize(), amount, "", "revenue", file=file))


def check_summary(budget: MunicipalBudget, summary) -> None:
    """The one-page summary must say the same as the files of accounts."""
    spending = [x for x in budget.lines if (x.fund, x.side) == ("A", "expense")]
    earned = [x for x in budget.lines if (x.fund, x.side) == ("A", "revenue") and x.object != PROPERTY_TAX and x.function != SAVINGS]
    revenue = [x for x in budget.lines if (x.fund, x.side) == ("A", "revenue")]  # it reaches the same total, for a year whose spending is not posted
    for kind, label, lines in (("all", "the summary's total appropriations", spending or revenue), ("other", "the summary's non-tax revenue", earned)):
        amount = sum(a for k, _, a in summary if k == kind)
        gap = amount - sum(x.amount for x in lines)
        if lines:
            budget.totals.append(Total(1, label, amount, abs(gap) <= municipal_pdf.ROUNDING, lines[-1], lines, gap))


def printed(lines: list[Line], totals: list[Total]) -> Decimal:
    """What a fund's file says it adds up to: its largest totals that hold, and the lines under none. They can differ from the lines by rounding."""
    left, amount = {id(x) for x in lines}, Decimal(0)
    for total in reversed(totals):
        under = {id(x) for x in total.lines}
        if total.matches and under and under <= left:
            left -= under
            amount += total.amount
    return amount + sum(x.amount for x in lines if id(x) in left)


def check_funds(budget: MunicipalBudget) -> None:
    """A fund's revenue must pay for its spending. This is a check across files, so no single file prints it."""
    totals = list(budget.totals)
    for fund in sorted({x.fund for x in budget.lines}):
        spending, revenue = ([x for x in budget.lines if (x.fund, x.side) == (fund, side)] for side in ("expense", "revenue"))
        if spending and revenue:
            spent, raised = printed(spending, totals), printed(revenue, totals)
            gap = raised - spent
            budget.totals.append(Total(1, f"fund {fund}, with spending of {spent:,}: its revenue", raised, abs(gap) <= municipal_pdf.ROUNDING,
                                       spending[-1], revenue + spending, gap))
        elif fund != "A":  # half of another fund says little; the general fund's spending is worth having alone
            one = spending or revenue
            budget.totals.append(Total(1, f"fund {fund}: only its {'spending' if spending else 'revenue'} could be read", printed(one, totals), False, one[-1]))


@functools.lru_cache(maxsize=4)
def read_year(files: tuple[Path, ...], year: str) -> MunicipalBudget | None:
    parts, summary = {}, None
    for path in files:
        with pymupdf.open(path) as doc:
            first = _rows(doc[0]) if len(doc) < MOST_PAGES else []
            if SUMMARY.search(_squeezed(first[:6])):
                summary = summary or (read_summary(first, year), path.name)
                continue
            part = read_pages([_rows(page) for page in doc], year, path.name) if first else None
        if part and part.lines:
            key = (part.lines[0].side, part.lines[0].fund)
            if key not in parts or len(part.lines) > len(parts[key].lines):
                parts[key] = part
    if not parts:
        return None
    budget = MunicipalBudget("fund-files", year)
    for _, part in sorted(parts.items()):
        for total in part.totals:
            total.label = f"fund {part.lines[0].fund} {part.lines[0].side}, {total.label}"  # page numbers alone do not say which file
        for field in ("lines", "totals", "unread", "blank", "uncovered", "skipped"):
            getattr(budget, field).extend(getattr(part, field))
        budget.names = part.names | budget.names
    budget.names.pop("1000", None)  # not a department: the code on revenue that belongs to none
    if summary:
        add_taxes(budget, *summary)
    revenue = [x for x in budget.lines if (x.fund, x.side) == ("A", "revenue")]
    if revenue and not any(x.object == PROPERTY_TAX and x.amount for x in revenue):
        budget.unread.append((1, "the general fund's property tax is in none of the year's files"))
    check_funds(budget)
    if summary:
        check_summary(budget, summary[0])
    return budget


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    path = Path(path)
    place = path.name.split("_")[0]
    files = {path, *path.parent.glob(f"{place}_{year}_adopted_*.pdf")}
    return copy.deepcopy(read_year(tuple(sorted(files)), year))  # whoever reads it can change it
