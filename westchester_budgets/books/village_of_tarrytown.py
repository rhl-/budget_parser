"""The Village of Tarrytown's budget books, which list every account of its general, library, water and sewer funds.

To 2023-24  the village's own worksheets: a table for every department, with its fund and number in the heading (A-1010), an
            object on every row and three columns, each under its year: what was spent, last year's budget and this one.
            The revenue follows in tables of its own, and a summary gives the total of every fund. Older books are scans
2024-25 on  an online budget tool (see village_of_pelham). A book has several tables with the same accounts: by fund, by
            source and by department. An account is taken once and must be the same everywhere. No amount shows its cents,
            so a total can miss the sum of its parts by a dollar or two; every total is held against the totals it is made of
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import product
from math import prod
from pathlib import Path

import pymupdf

from .. import book_errors
from ..municipal_pdf import MOST_PAGES_AGAIN, ROUNDING, Line, MunicipalBudget, Total, clean_description, page_rows, parse_amount
from .town_of_cortlandt import _again
from .village_of_pelham import CODE, NEAR, _name, _text, online_rows, voted

FUNDS = {"general": "A", "water": "F", "library": "L", "sewer": "G"}  # in the order of the budget summary
FUND_HEADING = re.compile(r"(General|Library|Water|Sewer) Fund\b", re.I)
SUMMED = 5  # columns of the budget summary: all funds, and each fund
WAYS = (((400, True), (240, True)), ((350, True), (270, True)))  # how the odd pages of a scan are read again

DEPARTMENT = re.compile(r"([AFGL])[-. ]{0,2}(\d{4})(?![\d.])")
ACCOUNT = re.compile(r"([AFGL])[-.](\d{4})(?:\.(\d))?\.(\d{3})")
OBJECT = re.compile(r"\d{3}(?:\.\d{1,2}|[A-Z]{2})?")  # 122DC and 122TC are those of the two camps
SOURCE = re.compile(r"(\d),?(\d{3})(?:[.-](\d{1,2}))?")  # one is printed as 2,412
YEARS = re.compile(r"[\d§$]{4}-[\d§$]{2,4}")  # 2021-2022 and 2021-22; a digit of a scan can be misread
FOOT = re.compile(r"(Page )?\d{1,3}|(Page \d+ )?(Expenditure|Estimated Revenue|Revenue) (Detail|Summary)", re.I)
ABOVE = re.compile(r"Total\b[^\d]*:? \$[\d,]+$")  # what a department comes to, printed in the title of each of its pages
SUBTOTAL = re.compile(r"(sub-?)?tota(?:[li1]\b|[)\]!](?= [A-Z]))|use of various fund balances", re.I)


@book_errors.checked
def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(scan or path) as doc:
        texts = [p.get_text() for p in doc]
        if sum("Account" in t and re.search(r"FY20\d\d", t) is not None for t in texts) >= 10:
            if not re.search(r"\badopted\b", texts[0], re.I):  # the same book is printed before as a tentative budget
                return None
            return read_online([(n, online_rows(p.get_text("words"))) for n, p in enumerate(doc, 1)], year)
        pages = [(n, page_rows(p)) for n, p in enumerate(doc, 1)]
    if sum(bool(sheet_columns(rows, year)) for _, rows in pages) < 20:
        return None
    if scan:
        return read_scan(path, scan, pages, year)
    budget = read_sheets(pages, year)
    if budget.problems() and (later := next_book(Path(path), year)):
        budget = read_sheets(pages, year, later=later[0])
    return budget


def next_book(path: Path, year: str, scans: Path | None = None, known: Known | None = None) -> list[MunicipalBudget]:
    """This year's budget as the next year's book prints it, if that book is in the same folder. The copies of scans are in another.

    For a scan the vote of its readings comes first, and then every reading.
    """
    after = f"{int(year[:4]) + 1}-{int(year[-2:]) + 1:02}"
    for file in sorted(path.parent.glob(path.name.replace(year, after).rsplit("_", 1)[0] + "_*.pdf")):
        if scans and (scans / file.name).exists():
            file = scans / file.name
        with pymupdf.open(file) as doc:
            pages = [(n, page_rows(p)) for n, p in enumerate(doc, 1)]
        if file.parent == scans:
            readings = with_other_readings(file, pages)
            pages, *more = [vote(readings), *each(readings)]
        else:
            more = []
        if sum(bool(sheet_columns(rows, after)) for _, rows in pages) >= 20:
            return [read_sheets(p, after, 1, known=known if file.parent == scans else None) for p in (pages, *more)]
    return []


def close(stack: list, total: Total) -> None:
    """Replaces the longest run of items that comes to the total by the total itself, as printed.

    With the cents left out, a total can miss its parts by a dollar or two; the total above it is the sum of these totals, not of the lines.
    """
    running, found, near = 0, None, None
    for i in range(len(stack) - 1, -1, -1):
        if stack[i][1][-1].side != stack[-1][1][-1].side:
            break
        running += stack[i][0]
        if running == total.amount:
            found = i
        elif near is None and abs(running - total.amount) <= ROUNDING and total.amount > 1000:
            near = i
    found = near if found is None else found
    if found is None:
        total.matches = not total.amount
        total.after = stack[-1][1][-1] if stack else None
        return
    total.matches = True
    total.lines = [x for _, lines in stack[found:] for x in lines]
    total.off_by = total.amount - sum(x.amount for x in total.lines)
    stack[found:] = [(total.amount, total.lines)]


def finish(budget: MunicipalBudget, parts: dict[tuple, list], stated: list[tuple[int, str, dict]]) -> MunicipalBudget:
    """Holds the lines of each fund against the total of the fund, and says which lines are in no total."""
    covered = {id(x) for t in budget.totals if t.matches for x in t.lines}
    budget.uncovered = [x for x in budget.lines if x.amount and id(x) not in covered]
    leave_out(budget, stated)
    for fund, side in dict.fromkeys((x.fund, x.side) for x in budget.lines):
        found = next(((page, label, amounts[fund]) for page, label, amounts in stated if fund in amounts), None)
        lines = [x for x in budget.lines if (x.fund, x.side) == (fund, side)]
        total = Total(found[0], f"{found[1]}, fund {fund} {side}", found[2]) if found else Total(0, f"no total of fund {fund} found", parse_amount("-1"))
        total.after, total.lines = lines[-1], lines
        total.off_by = total.amount - sum(x.amount for x in lines)
        total.matches = abs(total.off_by) <= ROUNDING or abs(total.amount - sum(parts.get((fund, side), [0]))) <= ROUNDING
        for t in budget.totals:
            if not t.matches and t.after and (t.after.fund, t.after.side) == (fund, side) and t.amount == sum(x.amount for x in lines):
                t.matches, t.after, t.lines = True, None, lines  # the total of the whole fund, without what was left out
        budget.totals.append(total)
    return budget


def leave_out(budget: MunicipalBudget, stated) -> None:
    """A line that the book lists but adds into neither its total nor that of its fund is not part of the budget."""
    for fund, side in {(x.fund, x.side) for x in budget.uncovered}:
        extra = [x for x in budget.uncovered if (x.fund, x.side) == (fund, side)]
        rest = sum(x.amount for x in budget.lines if (x.fund, x.side) == (fund, side)) - sum(x.amount for x in extra)
        if any(amounts.get(fund) == rest for *_, amounts in stated):
            budget.lines = [x for x in budget.lines if not any(x is e for e in extra)]
            budget.uncovered = [x for x in budget.uncovered if not any(x is e for e in extra)]
            budget.remarks += [f"page {x.page} lists {x.description}, ${x.amount:,}, but counts it in none of its totals, so it is left out" for x in extra]


def budget_summary(pages) -> tuple[int, str, dict] | None:
    """What is appropriated in each fund, from the page that works out the tax rate."""
    for number, rows in pages:
        for row in rows:
            amounts = [a for w in row if (a := parse_amount(w[2])) is not None]
            if re.match(r"\W*appropriations\b", _text(row), re.I) and len(amounts) == SUMMED and abs(amounts[0] - sum(amounts[1:])) <= ROUNDING:
                return number, "Appropriations", dict(zip(FUNDS.values(), amounts[1:]))
    return None


def levy_summary(pages) -> list[tuple[int, str, dict]]:
    """Revenue, savings and spending of each fund, from the last page of the tables."""
    found = {}
    at = 0
    for number, rows in pages:
        if rows and re.match("levy summary", _text(rows[0]), re.I):
            for row in rows:
                amounts = [a for w in row if (a := parse_amount(w[2])) is not None]
                if (m := FUND_HEADING.match(_text(row))) and len(amounts) >= 3 and amounts[0] + amounts[1] == amounts[2]:
                    found[FUNDS[m[1].lower()]], at = amounts[2], number
    return [(at, "Levy summary", found)] if found else []


# The village's worksheets


def add_levy(budget: MunicipalBudget, pages) -> None:
    """Some books print no amount for the property tax among the revenue, and only their levy summary has it."""
    for number, rows in pages:
        if not rows or not re.match("levy summary", _text(rows[0]), re.I):
            continue
        for row in rows:
            amounts = [a for w in row if (a := parse_amount(w[2])) is not None]
            fund = (m := FUND_HEADING.match(_text(row))) and FUNDS[m[1].lower()]
            if not fund or len(amounts) != 4 or not amounts[3] or amounts[0] + amounts[1] + amounts[3] != amounts[2]:
                continue
            listed = [x for x in budget.lines if (x.fund, x.side) == (fund, "revenue")]
            tax = [x for x in listed if x.function == "1001"]
            if len(tax) == 1 and not tax[0].amount and sum(x.amount for x in listed) == amounts[0] + amounts[1]:
                budget.remarks.append(f"the list of revenue on page {tax[0].page} has no amount for property taxes; the ${amounts[3]:,} is from the levy summary on page {number}")
                tax[0].amount, tax[0].page = amounts[3], number


def sheet_columns(rows: list[list[tuple]], year: str) -> list[tuple[float, float]] | None:
    """Where the three columns of a page stand, by their years. The last must be the budget year."""
    for row in rows[:14]:
        years = [w for w in row if YEARS.fullmatch(w[2])]
        if len(years) == 3:
            start = int(year[:4])
            wanted = [{f"{y}-{y + 1}", f"{y}-{(y + 1) % 100:02}"} for y in range(start - 2, start + 1)]
            right = [w[2] in names for w, names in zip(years, wanted)]
            return [(w[0], w[1]) for w in years] if right[2] or right[:2] == [True, True] else None
    return None


def _cells(row: list[tuple], columns: list[tuple[float, float]]) -> tuple[list, list[tuple]]:
    """The amount in each of the three columns, or None, and the words before them."""
    wide = columns[1][1] - columns[0][1]
    cells, words = [None] * 3, []
    for x0, x1, text in row:
        place = min(range(3), key=lambda i: abs(columns[i][1] - x1))
        amount = Decimal(round(float(text))) if re.fullmatch(r"\d+\.\d{3,}", text) else parse_amount(text)  # 41514.3766 is printed once
        if amount is not None and abs(columns[place][1] - x1) < wide / 2 and x0 > columns[0][0] - wide / 4 and cells[place] is None:
            cells[place] = amount
        elif x1 < columns[0][1] and not (words and x0 - words[-1][1] > wide):
            words.append((x0, x1, text))
    return cells, words


def by_change(row: list[tuple], amount: Decimal) -> Decimal:
    """The total of a fund in a scanned summary, with one digit put right if the total of the year before and the change printed beside it call for it."""
    amounts = [a for w in row if (a := parse_amount(w[2])) is not None]
    i = amounts.index(amount) if amount in amounts else 0
    if not 0 < i < len(amounts) - 1 or abs((due := amounts[i - 1] + amounts[i + 1]) - amount) <= ROUNDING:
        return amount
    digits = str(int(amount))
    fits = {fixed for n in range(len(digits)) for d in "0123456789" if abs((fixed := Decimal(digits[:n] + d + digits[n + 1:])) - due) <= ROUNDING}
    # The last digit can be off by the rounding. Of the readings that fit, the one that keeps it is meant.
    kept = [a for a in fits if str(a)[-1] == digits[-1]]
    return kept[0] if len(kept) == 1 else amount


class Sheets:
    """The tables, read row by row. An account can stand above its amounts, and an amount below the others of its row."""

    def __init__(self, year: str, column: int, known: Known | None = None):
        self.budget = MunicipalBudget("tarrytown-worksheets", year)
        self.column = column  # 2 for the book's own year, 1 for the year before
        self.known = known  # for a scan
        self.lone = None  # a department number alone on its row: the heading of a table, or an account whose object is not printed
        self.fund = self.function = ""
        self.stack: list = []
        self.codes: list[tuple] = []  # accounts whose names and amounts are still to come
        self.above = None  # the last row, as (account or None for a total, name, its three cells)
        self.parts: dict[tuple, list] = {}
        self.stated: dict = {}
        self.mended: dict = {}  # the same totals, as the change printed beside them has them
        self.at = 0

    def page(self, number: int, rows, columns) -> None:
        top = " ".join(map(_text, rows[:14])).lower()
        while rows and FOOT.fullmatch(_text(rows[-1])):
            rows = rows[:-1]
        if "expenditure summary" in top:
            return self.summary(number, rows, columns)
        if "summary" in top or re.search(r"\bpercent\b", top) or "salaries and wages" in top:
            return None
        self.budget.columns["ADOPTED"] += 1
        self.revenue = "revenue detail" in top
        for row in rows:
            if not ABOVE.match(_text(row)):
                self.row(number, row, columns)
        return None

    def summary(self, number: int, rows, columns) -> None:
        for row in rows:
            cells, words = _cells(row, columns)
            name = _text(words)
            if (m := re.search(r"total (\w+) fund", name, re.I)) and cells[self.column] is not None and m[1].lower() in FUNDS:
                self.stated[fund := FUNDS[m[1].lower()]] = cells[self.column]
                self.mended[fund] = by_change(row, cells[self.column]) if self.known else cells[self.column]
                self.at = self.at or number
            elif (m := re.match(r"(\d),?(\d{3}) (.+)", name)) and cells[self.column] is not None:
                self.budget.names.setdefault(m[1] + m[2], m[3])

    def code(self, words: list[tuple]) -> tuple[tuple, str] | None:
        """The account a row starts with, as (fund, function, object), and the name after it."""
        text = re.sub(r"^[afgl](?=[-.]\d{4}\.)", lambda m: m[0].upper(), _text(words))  # an account can be printed with a small letter
        if self.known:
            text = re.sub(r"(?<=\d)[({[](?=[A-Z])", " ", text)  # what is left of a zero before the name
        first, _, name = text.partition(" ")
        if self.known and (found := self.known.account(self.fund, self.function, first, name, self.revenue)):
            return found, name
        if self.revenue:
            m = SOURCE.fullmatch(first)
            return m and ((self.fund, m[1] + m[2], m[3] or ""), name)
        if m := ACCOUNT.match(text):
            return (m[1], m[2], f"{m[4]}.{m[3]}" if m[3] else m[4]), text[m.end():].strip()
        if (m := DEPARTMENT.match(text)) and text[m.end():].strip():
            return (m[1], m[2], ""), text[m.end():].strip()
        if m := re.fullmatch(r"(\d{4})\.(\d)", first):
            return (self.fund, m[1], m[2]), name
        return ((self.fund, self.function, first), name) if OBJECT.fullmatch(first) else None

    def row(self, number: int, row, columns) -> None:
        cells, words = _cells(row, columns)
        text = _text(words)
        some = any(c is not None for c in cells)
        if self.known and not self.revenue and "ACTUAL" in text.upper().split() and not self.lone:
            self.function = ""  # a table starts whose number is still to come
        if self.known and not self.revenue and not some and (found := self.known.department(text)):
            text = "-".join(found)
        if self.revenue and (m := FUND_HEADING.match(text)) and not some and self.fund != FUNDS[m[1].lower()]:
            self.fund, self.stack, self.codes = FUNDS[m[1].lower()], [], []
        if not some:
            if not self.revenue and (m := DEPARTMENT.match(text)) and not ACCOUNT.match(text):
                self.fund, self.function = m[1], m[2]
                self.nothing(number)
                self.codes, self.lone = [], (m[1], m[2], "")
            elif found := self.code(words):
                self.codes.append(found[0])
            elif SUBTOTAL.match(text) and cells[self.column] is None:
                self.above = (None, text, cells)
            return
        found, total = self.code(words), SUBTOTAL.match(text)
        if not found and not total and not text and self.above and not any(a is not None and b is not None for a, b in zip(self.above[2], cells)):
            code, name, above = self.above  # an amount that stands a little lower than the others of its row
            self.above = (code, name, [b if a is None else a for a, b in zip(above, cells)])
            if cells[self.column] is not None:
                self.keep(number, code, name, cells[self.column])
            return
        self.nothing(number)
        if found:
            code, name = found
            if self.codes and not self.revenue:  # a row can hold the name and amounts of the account above it
                self.codes.append(code)
                code = self.codes.pop(0)
        elif total or not re.search(r"[A-Za-z]{2}", text):
            code, name = None, text or "Subtotal"
        elif self.codes or self.lone:
            code, name = self.codes.pop(0) if self.codes else self.lone, text
            self.lone = None
        else:
            self.budget.unread.append((number, _text(row)))
            return
        self.above = (code, name, cells)
        if cells[self.column] is not None:
            self.keep(number, code, name, cells[self.column])

    def nothing(self, number: int) -> None:
        """Notes an account that turns out to have nothing in its column."""
        if self.above and self.above[0] and self.above[2][self.column] is None:
            self.budget.blank.append((number, self.above[1]))
        self.above = None

    def keep(self, number: int, code, name: str, amount) -> None:
        if code and not code[1]:
            self.budget.unread.append((number, f"{name}: the number of its department cannot be read"))
            return
        self.lone = None if code else self.lone
        if code:
            line = Line(number, *code, clean_description(name), amount, "", "revenue" if self.revenue else "expense")
            self.budget.lines.append(line)
            self.stack.append((amount, [line]))
            return
        total = Total(number, name, amount)
        close(self.stack, total)
        self.budget.totals.append(total)

    def result(self, pages, later: MunicipalBudget | None = None, others=()) -> MunicipalBudget:
        budget = self.budget
        taken: set[int] = set()
        for t in reversed(budget.totals):  # the largest totals: of what they hold, the last one printed comes first
            if t.matches and t.lines and not taken & {id(x) for x in t.lines}:
                taken |= {id(x) for x in t.lines}
                self.parts.setdefault((t.lines[0].fund, t.lines[0].side), []).append(t.amount)
        for fund, amount in self.mended.items():
            if abs(amount - sum(x.amount for x in budget.lines if (x.fund, x.side) == (fund, "expense"))) <= ROUNDING:
                self.stated[fund] = amount
        stated = [(self.at, "Expenditure summary", self.stated)] if self.stated else []
        if summary := budget_summary(pages):
            stated.append(summary)
        stated += levy_summary(pages)
        if later and stated:
            budget.scanned = bool(self.known)
            take_changes(budget, later, {fund: amount for *_, amounts in reversed(stated) for fund, amount in amounts.items()}, others, budget.scanned)
        add_levy(budget, pages)
        return finish(budget, self.parts, stated)


def take_changes(budget: MunicipalBudget, later: MunicipalBudget, funds: dict, others: list[MunicipalBudget], scanned: bool) -> None:
    """Changes made at the adoption can be in the total of a table, or of a fund, but not in its lines.

    The next year's book prints the adopted budget of the year before beside its own. Where a table there comes to the very
    total that this book prints, its lines are the ones the total was made of. A table that was not changed at all is told
    by its fund: with the table of the next year's book, and only then, the fund comes to its total.
    In a scan the same puts right what was misread, and one misread digit of the total itself; the total of the fund proves it.
    """
    exact = [t for t in later.totals if t.matches and t.lines and abs(t.amount - sum(x.amount for x in t.lines)) <= ROUNDING]
    for total in (t for t in budget.totals if not t.matches and t.after):
        after, held = _account(total.after)[:3], {_account(x)[:3] for x in budget.lines}
        if same := next((t for t in exact if same_amount(t.amount, total.amount, scanned) and (after in (whose := {_account(x)[:3] for x in t.lines})
                         or scanned and alike(t.label, total.label) >= ALIKE and not whose & held and {a[:2] for a in whose} == {after[:2]})), None):  # or its number could not be read
            _exchange(budget, total, same)
        elif scanned and (same := many_readings(budget, [later, *others], total)):
            _exchange(budget, total, same)
    for fund, side, amount in ((f, side, amount) for f, amount in funds.items() for side in ("expense", "revenue")):
        gap = amount - sum(x.amount for x in budget.lines if (x.fund, x.side) == (fund, side))
        if abs(gap) <= ROUNDING:
            continue
        fits = [(ours, theirs) for ours in budget.totals for theirs in exact if ours.matches and ours.lines and abs(theirs.amount - ours.amount - gap) <= ROUNDING
                and {_account(x) for x in ours.lines} == {_account(x) for x in theirs.lines} and (ours.lines[0].fund, ours.lines[0].side) == (fund, side)]
        if len(fits) == 1:
            _exchange(budget, *fits[0])


def many_readings(budget: MunicipalBudget, others: list[MunicipalBudget], total: Total) -> Total | None:
    """A table that adds up in no reading: for every line one of the amounts that were read, if they come to a printed total.

    The others are this book read in other ways, and the next year's. Of several choices that come to the total, the one
    that most readings have is taken; where two have as many, none is.
    """
    end = next((i for i, x in enumerate(budget.lines) if x is total.after), None)
    if end is None:  # already exchanged
        return None
    # The table starts below the one before, whether that one adds up or not.
    covered = {id(x) for t in budget.totals if t.matches for x in t.lines} | {id(t.after) for t in budget.totals if t is not total}
    start = end
    while start and id(budget.lines[start - 1]) not in covered and _account(budget.lines[start - 1])[:2] == _account(total.after)[:2]:
        start -= 1
    whose = {_account(x)[:3] for x in budget.lines[start:end + 1]}
    readings = [{_account(x): x for x in lines if _account(x)[:3] in whose} for lines in (budget.lines[start:end + 1], *(b.lines for b in others))]
    if len(readings[0]) != end + 1 - start:
        return None
    choices = []
    for a in dict.fromkeys(a for r in (*readings[1:], readings[0]) for a in r):
        read_ = [r.get(a) for r in readings if r]
        if None in read_ and any(x and not x.amount for x in read_):
            read_ = [x for x in read_ if x]  # a line that has nothing makes no difference
        votes = Counter(x and x.amount for x in read_)
        if a in readings[0] and len(votes) > 1:
            votes.update({amount: 0 for amount in mixtures([v for v in votes if v]) if amount not in votes})
        choices.append([(next((x for x in read_ if (x and x.amount) == amount), None) or amount and replace(next(x for x in read_ if x), amount=amount), n) for amount, n in votes.items()])
    if prod(map(len, choices)) > MOST_CHOICES:
        return None
    printed = [t.amount for b in others for t in b.totals if t.amount and alike(t.label, total.label) >= ALIKE and {_account(x)[:3] for x in t.lines or [t.after] if x} & whose]
    for amount, _ in Counter([total.amount, *printed]).most_common():
        fits = sorted(((sum(n for _, n in c), i, [x for x, _ in c if x]) for i, c in enumerate(product(*choices)) if sum(x.amount for x, _ in c if x) == amount), reverse=True)
        if fits and (len(fits) == 1 or fits[0][0] > fits[1][0]):
            return Total(total.page, total.label, amount, True, None, fits[0][2])
    return None


def mixtures(amounts: list) -> list:
    """134,832 can be read as 184,832 and as 134,882: with digits that are taken for each other, each may have another one right."""
    digits = [str(int(a)) for a in amounts]
    places = [set(p) for p in zip(*digits)]
    if len({len(d) for d in digits}) > 1 or any(len(p) > 1 and frozenset(p) not in CONFUSED for p in places):
        return []
    return [parse_amount("".join(p)) for p in product(*places)]


def same_amount(one, other, scanned: bool) -> bool:
    a, b = f"{one:,.0f}", f"{other:,.0f}"
    return one == other or scanned and (abs(one - other) <= ROUNDING or len(a) == len(b) and [frozenset(p) for p in zip(a, b) if p[0] != p[1]] in [[c] for c in CONFUSED])


def _account(x: Line) -> tuple:
    return x.fund, x.side, x.function, x.object


def _exchange(budget: MunicipalBudget, total: Total, same: Total) -> None:
    """Puts the lines of the next year's book in the place of a table's own."""
    whose = {_account(x)[:3] for x in same.lines}
    old = {_account(x): x for x in budget.lines if _account(x)[:3] in whose}
    first = next((i for i, x in enumerate(budget.lines) if _account(x)[:3] in whose), None)
    if first is None:
        first = next(i for i, x in enumerate(budget.lines) if _account(x)[:3] == _account(total.after)[:3]) + 1
        first += sum(_account(x)[:3] == _account(total.after)[:3] for x in budget.lines[first:])
    lines, changed = [], []
    for x in same.lines:
        own = old.get(_account(x))
        if own and own.amount == x.amount:
            lines.append(own)
            continue
        lines.append(replace(x, page=own.page if own else total.page))
        changed.append(f"{x.fund}{x.function}.{x.object} {x.description}, ${x.amount:,}" + (f" and not ${own.amount:,}" if own else ""))
    rest = [x for x in budget.lines if _account(x)[:3] not in whose]
    budget.lines = rest[:first] + lines + rest[first:]
    total.amount, total.matches, total.after, total.lines, total.off_by = same.amount, True, None, lines, same.amount - sum(x.amount for x in lines)
    page = [t for p, t in budget.unread if p == total.page]
    budget.unread = [(p, t) for p, t in budget.unread if not (t in page and any(x.description and x.description in t and _account(x) not in old for x in lines))]
    if budget.scanned:
        budget.remarks += [f"{EXCHANGED}{total.page}"] if changed else []
        return
    budget.remarks.append(f"page {total.page}: this table does not show a change that the book's totals include; the next year's book, which prints this budget too, has {'; '.join(changed)}")


def read_sheets(pages, year: str, column: int = 2, later: MunicipalBudget | None = None, known: Known | None = None, others=()) -> MunicipalBudget:
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    sheets = Sheets(year if column == 2 else before, column, known)
    last = (0, None)
    for number, rows in pages:
        columns = sheet_columns(rows, year)
        if not columns and last[0] == number - 1 and re.search(r"\b(adopted|tentative) budget\b", " ".join(map(_text, rows[:4])), re.I):
            columns = last[1]  # a table that goes on from the page before, without its headings
        if columns:
            sheets.page(number, rows, columns)
            last = (number, columns)
    return sheets.result(pages, later, others) if column == 2 else sheets.result([])


EXCHANGED = "taken from the next book: page "
DRAWN_ALIKE = str.maketrans("AT", "47")
LOOKALIKES = str.maketrans("iIlLoOQsSBzZ§$", "11110005582255")


class Known:
    """The accounts of the books with text. A scan's account that is one sign away from one of them, with its name, is that one."""

    def __init__(self, lines: list[Line]):
        self.names = {_account(x): x.description for x in lines}
        self.departments = {(f, function) for f, side, function, _ in self.names if side == "expense"}

    @staticmethod
    def bare(text: str) -> str:
        """The digits of a number, without points and with the letters that look like digits as digits."""
        return re.sub(r"\D", "", text.translate(LOOKALIKES))

    def account(self, fund: str, function: str, first: str, name: str, revenue: bool) -> tuple[str, str, str] | None:
        side = "revenue" if revenue else "expense"
        if not revenue and re.fullmatch(r"[A-Z]{3}", first):  # 447 read as AAT: then only the name printed beside it can tell
            named = [a for a, known in self.names.items() if a[:3] == (fund, side, function) and known and name.startswith(known)]
            return (fund, function, named[0][3]) if len(named) == 1 and first.translate(DRAWN_ALIKE) == named[0][3] else None
        if not re.search(r"\d", first) or len(first) > 14 or parse_amount(first) is not None and "," in first and not revenue:
            return None
        mine = [a for a in self.names if a[1] == side]
        ending = re.search(r"[A-Z]{2}$", first)  # 122DC
        if not revenue and re.match(r"\W?[A-Z14]\W{0,2}[\d$§]{4}", first) and len(self.bare(first)) >= 6:  # a whole account, such as A-9010.800
            read_ = self.bare(first[1:])
            options = {a[2] + self.printed(a[3]): a for a in mine if a[3] and a[0] == self.letters(first[0])}
        elif revenue:
            read_ = self.bare(first)
            options = {a[2] + a[3]: a for a in mine if a[0] == fund}
        else:
            read_ = self.bare(first[:ending.start()] if ending else first)
            options = {self.bare(a[3]): a for a in mine if (a[0], a[2]) == (fund, function) and (a[3].endswith(ending[0]) if ending else not a[3][-1:].isalpha())}
        likeness, near = max(((alike(name, self.names[a]), a) for number, a in options.items() if one_apart(read_, number)), default=(0, None))
        own = options.get(read_)
        found = own if own and (likeness < ALIKE or alike(name, self.names[own]) > UNLIKE) else near if likeness >= ALIKE else None
        return found and (found[0], *found[2:])

    @staticmethod
    def printed(object_: str) -> str:
        """The object as it stands in a whole account: A.9089.1.800 is object 800.1 of department 9089."""
        whole, _, part = object_.partition(".")
        return part + whole

    @staticmethod
    def letters(first: str) -> str:
        return {"4": "A", "1": "L"}.get(first, first)

    def department(self, text: str) -> tuple[str, str] | None:
        """The fund and number in the heading of a table, such as A-1010."""
        m = re.match(r"\W?([A-Z41])[-. ]{0,2}([\dilO]{3,5})(?= |$)", text)
        if not m:
            return None
        fund, number = self.letters(m[1]), self.bare(m[2])
        if (fund, number) in self.departments:
            return fund, number
        near = [(f, n) for f, n in self.departments if f == fund and one_apart(number, n)]
        if len(near) > 1:
            near = [(f, n) for f, n in near if len(n) == len(number) and {frozenset(pair) for pair in zip(n, number) if pair[0] != pair[1]} <= CONFUSED]
        return near[0] if len(near) == 1 else (fund, number) if len(number) == 4 and fund in FUNDS.values() and not near else None


MOST_CHOICES = 50_000  # ways to choose among the readings of a table; more is a poor scan
ALIKE, UNLIKE = 0.75, 0.5  # how much two names of an account have in common, from 0 to 1
CONFUSED = {frozenset(pair) for pair in ("38", "56", "68", "17", "14")}  # digits that are taken for each other


def alike(one: str, other: str) -> float:
    return SequenceMatcher(None, *(re.sub(r"[^a-z]", "", x.lower()) for x in (one, other))).ratio()


def one_apart(one: str, other: str) -> bool:
    """Whether one sign was changed, lost or added."""
    if len(one) == len(other):
        return sum(a != b for a, b in zip(one, other)) == 1
    short, long = sorted((one, other), key=len)
    return len(long) - len(short) == 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long)))


@lru_cache
def known_accounts(folder: Path, place: str) -> Known:
    """From the worksheets in the folder that have text."""
    lines = []
    for file in sorted(folder.glob(f"{place}_*_adopted_*.pdf")):
        with pymupdf.open(file) as doc:
            if sum(bool(p.get_text().strip()) for p in doc) > len(doc) / 2:
                year = file.name.split("_")[1]
                pages = [(n, page_rows(p)) for n, p in enumerate(doc, 1)]
                lines += [x for x in read_sheets(pages, year).lines] if any(sheet_columns(r, year) for _, r in pages) else []
    return Known(lines)


def with_other_readings(scan: Path, pages: list) -> dict[int, list]:
    """Every reading there is of each page of a scan."""
    readings = {n: [rows] for n, rows in pages}
    for dpi, _ in (way for ways in WAYS for way in ways):
        kept = scan.with_name(f"{scan.stem}.{dpi}-pages.pdf")  # as _again names them
        if kept.exists():
            with pymupdf.open(kept) as book:
                for n, page in zip(map(int, book.metadata["keywords"].split()), book):
                    readings[n].append(page_rows(page))
    return readings


def vote(readings: dict[int, list]) -> list:
    return [(n, voted(r) if len(r) > 1 else r[0]) for n, r in readings.items()]


def each(readings: dict[int, list]) -> list[list]:
    """The whole book once for every way of reading, where there is more than one."""
    most = max(map(len, readings.values()))
    return [[(n, r[min(i, len(r) - 1)]) for n, r in readings.items()] for i in range(most)] if most > 1 else []


def read_scan(path, scan, pages, year: str) -> MunicipalBudget:
    """A scanned book. Pages with something odd are read again in other ways, and the readings vote."""
    path, scan = Path(path), Path(scan)
    known = known_accounts(path.parent, path.name.split("_")[0])
    later = next_book(path, year, scan.parent, known)
    readings = {n: [rows] for n, rows in pages}
    budget = None
    for ways in ((), *WAYS):
        if budget:
            bad = {n for n in budget.bad_pages() | {t.after.page for t in budget.totals if not t.matches and t.after} if n}
            if not bad or len(bad) > MOST_PAGES_AGAIN:
                break
            for n, more in _again(path, scan, bad, ways).items():
                readings[n] += more
            pages = vote(readings)
        others = [read_sheets(p, year, known=known) for p in each(readings)] + later[1:]
        budget = read_sheets(pages, year, later=later[0] if later else None, known=known, others=others)
        budget.scanned = True
        # An account that a book with text has too was not misread; these books do not list all their revenue in order.
        budget.looked_twice = all(_account(x) in known.names for x in budget.misread_codes())
        if not budget.problems():
            break
    for x in budget.lines:  # a name spelled as the books with text spell it
        name = known.names.get(_account(x))
        if name and (not x.description or alike(x.description, name) >= ALIKE):
            x.description = name
    if taken := [r.removeprefix(EXCHANGED) for r in budget.remarks if r.startswith(EXCHANGED)]:
        budget.remarks = [r for r in budget.remarks if not r.startswith(EXCHANGED)]
        budget.remarks.append(f"pages {', '.join(dict.fromkeys(taken))}: some amounts could not be made out in one reading of the scan, or do not show a change that the totals include; they are taken "
                              "from other readings of it and from the next year's book, which prints this budget too, and come to the printed totals")
    return budget


# The online tool's books


def online_cells(rows: list[list[tuple]], year: str):
    """The rows of a page's tables that hold an account or a total, as (code or None, name, amount of the budget year or None)."""
    edge, stop = None, 0
    for i, row in enumerate(rows):
        if i == stop:
            edge = None  # what follows is a chart or the balance of the fund
        if _name(row).startswith("Name ") and "Account" in _name(row):
            below = rows[i + 1:]
            end = next((j for j, r in enumerate(below) if re.match(r"(Name|Financial Summary|Fund Balance)\b", _name(r))), len(below))
            stop = i + 1 + end
            edges = [w[1] for r in below[:end] for w in r if w[2].lstrip("-(").startswith("$")]
            last = max(edges, default=0)
            before = max((x for x in edges if last - x > 2 * NEAR), default=0)
            head = _name([w for w in row if w[0] > before and w[1] < last + NEAR])
            edge = last if re.match(rf"FY20{year[-2:]}\b", head) else None
            continue
        code = next((m for w in row if (m := CODE.fullmatch(w[2]))), None)
        money = [w for w in row if w[2].lstrip("-(").startswith("$")]
        name = _name([w for w in row if w not in money and not CODE.fullmatch(w[2]) and not w[2].endswith("%") and w[2] != "N/A"])
        if edge and money and (code or name.startswith("Total ")):
            here = [parse_amount(w[2]) for w in money if abs(w[1] - edge) < 2 * NEAR]
            yield code, name.rstrip(":"), here[0] if len(here) == 1 else None


def read_online(pages, year: str) -> MunicipalBudget:
    budget = MunicipalBudget("tarrytown-online", year)
    found: dict[tuple, Line] = {}
    stack: list = []
    parts: dict[tuple, list] = {}
    failed = []
    for number, rows in pages:
        for code, name, amount in online_cells(rows, year):
            if amount is None:
                budget.unread.append((number, f"{name} {code[0] if code else ''}"))
            elif code:
                key = (code["fund"], code["function"], code["object"] or "")
                line = Line(number, *key, re.sub(r"\.+$", "", name), amount, "", "expense" if re.match(r"\d{3}", key[2]) else "revenue")
                if found.setdefault(key, line).amount != amount:
                    budget.unread.append((number, f"{name} {code[0]}: {amount:,}, also printed as {found[key].amount:,}"))
                stack.append((amount, [found[key]]))
            else:
                total = Total(number, name, amount)
                close(stack, total)
                (budget.totals if total.matches else failed).append(total)
                if total.matches and total.lines and len({(x.fund, x.side) for x in total.lines}) == 1:
                    parts.setdefault((total.lines[0].fund, total.lines[0].side), []).append(total)
    budget.lines = list(found.values())
    budget.totals += failed
    listed_elsewhere(budget, failed)
    summary = budget_summary(pages_of(pages))
    return finish(budget, {k: [max(t.amount for t in v)] for k, v in parts.items()}, [summary] if summary else [])


def listed_elsewhere(budget: MunicipalBudget, failed: list[Total]) -> None:
    """The table of a fund can leave out lines that a later table lists. Its totals count them all the same."""
    for fund, side in {(t.after.fund, t.after.side) for t in failed if t.after}:
        totals = [t for t in failed if t.after and (t.after.fund, t.after.side) == (fund, side)]
        lines = [x for x in budget.lines if (x.fund, x.side) == (fund, side)]
        later = [x for x in lines if x.page > max(t.page for t in totals)]
        for t in totals:
            here = lines[:next(i for i, x in enumerate(lines) if x is t.after) + 1]
            run = next((i for i in range(len(here)) if sum(x.amount for x in here[i:] + later) == t.amount), None)
            if later and run is not None:
                t.matches, t.after, t.lines = True, None, here[run:] + later
        if later and all(t.matches for t in totals):
            budget.remarks.append(f"the table of the whole fund on page {totals[0].page} leaves out {len(later)} lines that come to ${sum(x.amount for x in later):,}, though its "
                                  f"totals count them; they are taken from page {min(x.page for x in later)} on")


def pages_of(pages):
    return [(n, [[w[:3] for w in sorted(r)] for r in rows]) for n, rows in pages]
