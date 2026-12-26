"""The village of Mamaroneck's budgets, which bind the "Budget Preparation Report" of its accounting software.

The report has a table for the spending and one for the revenue of every fund: general (A), water (F), sewer (G)
and debt service (V). An account can be followed by the items that make it up; its own amounts then stand below
them, on a row without a name. Its columns are evenly spaced: two years of actual figures, last year's budget as
adopted and as adjusted, the spending to date, and this year's budget as requested, tentative and adopted.

A second book, the "detailed supplement", prints the same report for the general fund's spending alone.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from itertools import combinations, groupby
from os.path import commonprefix
from pathlib import Path
from statistics import median

import pymupdf

from .. import scans
from ..municipal_pdf import Line, MunicipalBudget, Total, _trailing_amounts, page_rows, parse_amount

REPORT = re.compile(r"BUD ?4\w{2,3}1\b|Budget Prep[\w ]+Re ?port")  # a scan can break the words up
TABLE = re.compile(r"\b([A-Z])(EXP|REV)\b")
CODE = re.compile(r"(?:^|\s)([A-Z])[.,](\d{4})[.,](\d{3}[\d?](?:[.,]\d{4})?)(?=\s|$)")  # a scan can leave a digit unread
TOTAL = re.compile(r"\b(Grand )?Total\b(?: (Item|Group|Rev Div|Expdiv|Dept|Fund)\b)?(?: (\d+)\b)?")
# In a scan a code can lose or gain a point, its A can turn into a 4, and the rule after it can be read as one more digit.
SCANNED_CODE = re.compile(r"^(?:\W*\w\W? )?\W*([A-Z4])\d?[ .,:_-]*B?([\dB]{4})[ .,:_°'-]+(\d{3}[\dOC]|\d{3}[^\w\s.,]?(?= ?[.,]\d{4}))(?:[ _]*[.,]+[ _]*(\d{4}))?\S?(?=\s|$)")
ROUND = str.maketrans("OC", "00")
SCANNED_TOTAL = re.compile(r"^(?:\W*\w? )?\W*T?ota[l!tI1](?:\S* | ?)(?=\S?[tl]e(?:m|rn?)\b|Group|Dept|Rev|Expd|Fund)", re.I)
YEAR = re.compile(r"\bFiscal Year: (20\d\d)\b")
DEPARTMENT = re.compile(r"\bDept (\d{4}) (.+)$")
GROUP = re.compile(r"\bGroup (\d) ([A-Z].*)$")
DIVISION = re.compile(r"\b(?:Rev Div|Expdiv) \d{6} (.+)$")
NOISE = re.compile(r"^[0A]{3,4}([.,][0A]{3,4}){2,}$")
ORPHAN = "amounts that belong to no account"  # which can be on the page before
LEVELS = ("Item", "Group", "Dept", "Fund", "Grand")
SIDES = {"EXP": "expense", "REV": "revenue"}
MOST_PAGES_AGAIN = 60
MOST_WAYS = 40
FULL = 6  # a row with this many amounts shows where the columns are
GAP = 8  # points between the thousands and the rest of an amount, where a scan has lost the comma
WIDTH = 14  # letters that fit on one line of the report's column of names
FUNDS = {"GENERAL": "A", "WATER": "F", "SEWER": "G", "SERVICE": "V"}  # as the summary of all funds heads them
AMENDED = re.compile(r"^([A-Z])\.(\d{4})\.(\d{4}(?:\.\d{4})?)\b")

# One font in the 2025-26 book numbers its letters backwards: an A, 65, is stored as 223, and so on.
BACKWARDS = str.maketrans({chr(0x120 - n): chr(n) for n in range(0x21, 0x7F)} | {"-": "s"})
CONFUSED = {"0": "69", "1": "47", "4": "1", "6": "0", "7": "1", "9": "0"}  # digits that a scan takes for one another
FIGURES = CONFUSED | {"3": "8", "5": "6", "6": "05", "8": "3"}  # in amounts; in codes this would make too many of them possible
PERCENT = re.compile(r"^(\S*?)(\d+)[.,](\d\d?)%\S*$")
POINTS = re.compile(r"^-?\d{1,3}(?:[.,]\d{3})+\.\d\d$")
UNREADABLE = re.compile(r"^[^\s/]*\d[^\s/]*[.,][\dOC€]{2}$")  # an amount with something in it that is no digit
COMMA_CENTS = re.compile(r"^(-?\d{1,3}(?:[.,]\d{3})*)(?:,|[.,]{2})(\d\d)$")


def mend_figures(row: list[tuple]) -> list[tuple]:
    """Puts right the marks and spaces within the figures of a row. One that still cannot be read leaves its column empty."""
    out = []
    for x0, x1, text in row:
        if re.search(r"[.,]\S{2}%$", text) and not PERCENT.match(text):
            text = re.sub(r"[OC€](?=[\dOC€.,%])", "0", text)
            text = text if PERCENT.match(text) else "%"
        text = PERCENT.sub(r"\2.\3%", COMMA_CENTS.sub(r"\1.\2", text))
        if re.fullmatch(r"\d{3}\.\d\d", text) and out and re.fullmatch(r"\d{1,3}(,\d{3})*", out[-1][2]) and 0 <= x0 - out[-1][1] < GAP:
            x0, _, thousands = out.pop()
            text = f"{thousands},{text}"
        if UNREADABLE.match(text) and parse_amount(text) is None:
            text = re.sub(r"[OC€](?=[\dOC€.,]|$)", "0", text)
            if POINTS.match(text):
                text = f"{re.sub('[.,]', ',', text[:-3])}{text[-3:]}"
            text = text if parse_amount(text) is not None else "*"
        out.append((x0, x1, text))
    return out


@dataclass
class Row:
    page: int
    words: list[tuple]  # what stands before the amounts
    amounts: dict[int, Decimal]  # by column, counted from the right: the last one is 0
    change: Decimal | None = None  # the change from last year's budget in percent, without its sign

    @property
    def label(self) -> str:
        return " ".join(w[2] for w in self.words)


def mend(rows: list[list[tuple]]) -> list[list[tuple]]:
    """Puts right the codes, the word Total and the marks around figures where a scan has them slightly wrong. It never changes a figure."""
    out = []
    for row in rows:
        row = mend_figures(row)
        words, amounts = _trailing_amounts(row)
        label = " ".join(w[2] for w in words)
        if code := SCANNED_CODE.match(label):
            count = len(code[0].split())
            fixed = f"{code[1].replace('4', 'A')}.{code[2].replace('B', '8')}.{''.join(filter(str.isdigit, code[3].translate(ROUND))):?<4}" + (f".{code[4]}" if code[4] else "")
            row = [(row[0][0], row[count - 1][1], fixed), *row[count:]]
        elif total := SCANNED_TOTAL.search(label):
            count = len(label[:total.end()].split()) - (label[total.end() - 1] != " ")
            rest = [w[2] for w in words[count:]]
            if rest:
                kind = rest[0] = re.sub(r"^\W*Total(?=\w)", "", rest[0], flags=re.I)
                rest[0] = "Item" if re.fullmatch(r"\S?[tl]e(?:m|rn?)", kind, re.I) else "Expdiv" if kind.startswith("Expd") else kind
            row = [(row[0][0], row[max(count, 1) - 1][1], "Total"), *((*w[:2], text) for w, text in zip(words[count:], rest)), *row[len(words):]]
        out.append(row)
    return out


@dataclass
class Report(MunicipalBudget):
    by_group: set[str] = field(default_factory=set)  # funds whose accounts are listed by group, not by department

    def misread_codes(self) -> list[Line]:
        """In a fund listed by group, the departments start over with each group."""
        order = {id(x): (x.object[:2], x.function) if x.side == "expense" and x.fund in self.by_group else None for x in self.lines}
        following = {id(b): (order[id(a)], order[id(b)], order[id(c)]) for a, b, c in zip(self.lines, self.lines[1:], self.lines[2:])}
        return [x for x in super().misread_codes() if not order[id(x)] or None in following[id(x)] or list(following[id(x)]) != sorted(following[id(x)])]


@dataclass
class Reading:
    """What one way of reading the pages gives."""
    budget: Report
    given: dict[tuple, Decimal] = field(default_factory=dict)  # amounts to take in place of what this reading has, by key
    seen: dict[tuple, Decimal] = field(default_factory=dict)  # the amount of every line and total, by page and account
    options: dict[tuple, set[Decimal]] = field(default_factory=dict)  # what an amount can be instead, going by the change printed beside it
    vouched: dict[tuple, int] = field(default_factory=dict)  # how far that change vouches for the amount, from 0 to 2
    beside: dict[tuple, Decimal] = field(default_factory=dict)  # the tentative budget, or else the request
    keys: dict[int, tuple] = field(default_factory=dict)  # the key of each line
    groups: list[list[Line]] = field(default_factory=list)  # lines that stand in the order of their codes
    also: dict[int, str] = field(default_factory=dict)  # a line's code as the total below it prints it
    sums: list[tuple[tuple, list[tuple]]] = field(default_factory=list)  # the totals that fail, with the lines they should add up

    def amount(self, key: tuple, row: Row, columns: int) -> Decimal:
        amounts = {k: amount // 1 for k, amount in row.amounts.items()} if self.budget.scanned else row.amounts  # its budgets are in whole dollars
        self.seen[key] = self.given.get(key, amounts[0])
        self.beside[key] = amounts.get(1, amounts.get(2))
        before = amounts.get(columns - 3)
        self.vouched[key], self.options[key] = likely(amounts[0], before, row.change, self.beside[key])
        if not self.vouched[key] and None not in (before, self.beside[key]) and agrees(self.beside[key], before, row.change):
            self.options[key] = self.options[key] | {self.beside[key]}  # a first digit can be lost altogether, or become another
        return self.seen[key]

    def faults(self) -> int:
        """How much of the book does not add up or cannot be placed."""
        b = self.budget
        return len(b.unread) + sum(not t.matches for t in b.totals) + bool(b.uncovered) + len(b.misread_codes())

    def bad_pages(self) -> set[int]:
        b = self.budget
        return ({p - back for p, text in b.unread for back in range(1 + (text == ORPHAN)) if p > back} | {x.page for x in b.misread_codes()}
                | {t.page for t in b.totals if not t.matches and t.page}
                | {key[0] for _, lines in self.sums for key in lines} | {key[0] - 1 for key, lines in self.sums if not lines})


@dataclass
class Table:
    """The report of one side of one fund."""
    fund: str
    side: str
    lines: list[Line] = field(default_factory=list)
    adopted: bool = False  # else its last column is the tentative budget
    columns: int = 0
    years: Counter = field(default_factory=Counter)  # the fiscal year its pages name
    where: tuple[float, float] | None = None  # the right edge of the last column, and the distance between columns
    margin: float | None = None  # where its codes start
    department: str = ""
    division: str = ""
    naming: tuple | None = None  # the parts of the last account's name, and where they stand
    known: dict[tuple, Decimal] = field(default_factory=dict)  # the totals read so far
    early: Row | None = None  # amounts at the foot of a page whose name, that of a total, starts the next one
    late: Row | None = None  # a name with its amounts, whose code a scan may show just below
    open: dict[str, list[Line]] = field(default_factory=lambda: {level: [] for level in LEVELS})
    waiting: tuple | None = None  # an account or a total whose amounts are still to come


def words_of(page) -> list[list[tuple]]:
    """The rows of a page, in plain letters."""
    rows = page_rows(page)
    if sum("ð" in w[2] for r in rows for w in r) > 5:
        rows = [[(x0, x1, text.translate(BACKWARDS)) for x0, x1, text in r] for r in rows]
    rows = [r for row in rows if (r := [w for w in row if not NOISE.match(w[2])])]
    return mend(rows) if page.parent.metadata.get("producer") == scans.PRODUCER else rows


def columns_at(rows: list[list[tuple]]) -> tuple[float, float] | None:
    """The right edge of the last column and the distance between two columns, from the rows that have nearly all of them."""
    full = [a for r in rows if len(a := [x for x, _ in _trailing_amounts(r)[1]]) >= FULL]
    if not full:
        return None
    return median(a[-1] for a in full), median(b - a for r in full for a, b in zip(r, r[1:]))


def split_row(page: int, row: list[tuple], where: tuple[float, float], columns: int) -> Row:
    words, amounts = _trailing_amounts(row)
    last, step = where
    found = {}
    for x, value in amounts:
        k = round((last - x) / step)
        if 0 <= k < columns and abs((last - x) / step - k) < 0.3:
            found[k] = value
    percent = PERCENT.match(row[-1][2]) if row else None
    return Row(page, words, found, Decimal(f"{percent[2]}.{percent[3]}") if percent else None)


def agrees(now: Decimal, before: Decimal, change: Decimal) -> bool:
    """Whether the change that is printed beside two amounts is the one between them."""
    return abs(abs(now - before) / before * 100 - change) < Decimal("0.0051") if before else change == (100 if now else 0)


def as_printed(amount: Decimal) -> dict[Decimal, int]:
    """What an amount can have been before a scan misread one or two of its digits, or took the rule before it for one: with the number of slips."""
    digits = str(amount)
    slips = [(i, other) for i, c in enumerate(digits) for other in FIGURES.get(c, "")]
    out = {amount: 0}
    for count in (1, 2):
        for chosen in combinations(slips, count):
            changed = dict(chosen)
            out.setdefault(Decimal("".join(changed.get(i, c) for i, c in enumerate(digits))), count)
    if digits[0] in "14" and digits[1] not in "0.":
        out.setdefault(Decimal(digits[1:]), 1)
    return out


@lru_cache(None)
def likely(now: Decimal, before: Decimal | None, change: Decimal | None, tentative: Decimal | None = None) -> tuple[int, set[Decimal]]:
    """How far the change printed beside an amount vouches for it, and what else that amount can have been.

    2: it agrees; 1: it does if last year's budget, which it counts from, was misread; 0: it does not. Where it agrees, the slip
    can be too small to show in it, or in both; the tentative budget, or else the request, beside them then shows it.
    """
    close = {tentative} if tentative != now and as_printed(now).get(tentative) == 1 else set()
    if before is None or change is None:
        return 1, close
    if agrees(now, before, change):
        both = close and any(agrees(tentative, b, change) for b, n in as_printed(before).items() if n < 2 and (b or not before))
        near = {a for a, n in as_printed(now).items() if n == 1 and agrees(a, before, change)}
        if not before:  # any amount is 100% more than nothing
            near = {a for a in near if str(a).count("0") > str(now).count("0") and not close and now != tentative}
        return 2, near | (close if both else set())
    if now < 0 and agrees(-now, before, change):
        return 0, {-now}  # a speck before it, read as a minus
    fits = {a for a, m in as_printed(now).items() for b, n in as_printed(before).items() if m + n <= 2 and agrees(a, b, change)}
    return int(now in fits), fits - {now} | close


def is_whole(row: Row, columns: int) -> bool:
    """Whether a row has amounts for earlier years. The items within an account show only the budgets, though a name can end in a number."""
    return sum(k in row.amounts for k in (columns - 1, columns - 2, columns - 4, columns - 5)) > 1


def join_name(parts: list[str]) -> str:
    """A name printed on several lines. A word too long for the column is broken where the line ends."""
    out = last = ""
    for part in parts:
        broken = last and " " not in last and len(last) >= (WIDTH if last.isalpha() else WIDTH - 1)
        out += part if broken else f" {part}"
        last = part
    return out.strip()


def read_report(pages: list[tuple[int, list[list[tuple]]]], reading: Reading) -> dict[tuple[str, str], Table]:
    """Reads the pages of the report into the budget. Every total must equal the lines since the last total of its kind."""
    tables: dict[tuple[str, str], Table] = {}
    budget, year = reading.budget, reading.budget.year
    for number, rows in pages:
        text = [" ".join(w[2] for w in r) for r in rows]
        if not any(REPORT.search(t) for t in text[:6]):
            continue
        codes = [m for t in text if (m := CODE.search(t))]
        named = next(filter(None, map(TABLE.search, text[:6])), None)
        if codes:  # the codes show the fund, and only revenue has numbers under 1000 where a department would be
            key = Counter((m[1], "revenue" if m[2] < "1000" else "expense") for m in codes).most_common(1)[0][0]
        elif named:
            key = named[1], SIDES[named[2]]
        else:
            continue
        table = tables.setdefault(key, Table(*key))
        first = next((i for i, t in enumerate(text) if re.search(r"^\W*\w?\W*(Total|Dept|Rev Div|Expdiv|Group|Fund)\b", t) or CODE.search(t)), len(rows))
        table.years.update(m[1] for t in text[:first] if (m := YEAR.search(t)))
        table.adopted |= any("ADOPTED" in t for t in text[:first])
        table.columns = 8 if table.adopted else 7
        table.where = columns_at(rows) or table.where
        if table.where:
            for row in rows[first:]:
                read_row(split_row(number, row, table.where, table.columns), table, reading)
    for table in tables.values():
        budget.lines += table.lines
        if (printed := table.years.most_common(1)) and printed[0][0] != year[:2] + year[-2:]:
            budget.unread.append((table.lines[0].page if table.lines else 0, f"the table of fund {table.fund} is for {printed[0][0]}"))
        if table.side == "expense" and not any(level == "Dept" for level, *_ in table.known):
            budget.by_group.add(table.fund)
        if table.early:
            budget.unread.append((table.early.page, ORPHAN))
        if table.late:
            budget.unread.append((table.late.page, table.late.label))
        budget.uncovered += [x for x in table.open["Fund"] if x.amount]
    return tables


def read_row(row: Row, table: Table, reading: Reading) -> None:
    budget = reading.budget
    label, code, total = row.label, CODE.search(row.label), TOTAL.search(row.label)
    whole = is_whole(row, table.columns)
    if code:
        left = next((w[0] for w in row.words if CODE.search(w[2])), row.words[0][0])
        table.margin = left if table.margin is None else table.margin
        if left > table.margin + table.where[1] / 4:
            code = None  # a note within an account that names another one
    if whole and not code and not total and (named := re.search(r"\bFund [A-Z]\b.*", label)):
        total = TOTAL.search(label := f"Total {named[0]}")  # a scan can lose the word
    late, table.late = table.late, None
    if late and code and not row.amounts and len(row.words) == 1:
        add_line(late, code, [[late.label], late.words[0][0], late.page], table, reading)
        return
    if late:
        budget.unread.append((late.page, late.label))
    if budget.detail and table.early and not (row.amounts or total or code) and table.department and GROUP.search(label):
        row, table.early, whole = Row(table.early.page, row.words, table.early.amounts, table.early.change), None, True
    if (code or total) and table.waiting:
        budget.blank.append((row.page, table.waiting[1][0].strip()))
        table.waiting = None
    if code:
        start = next((i for i, w in enumerate(row.words) if CODE.search(w[2])), 0) + 1
        name = row.words[start:]
        table.waiting = "line", code, [" ".join(w[2] for w in name)] if name else [], name[0][0] if name else row.words[start - 1][1], row.page
    elif total:
        table.waiting = "total", total, label
        if table.early and not row.amounts:
            row, table.early, whole = table.early, None, True
    elif named := DEPARTMENT.search(label):
        table.department = named[1]
        budget.names.setdefault(named[1], named[2])
        return
    elif named := DIVISION.search(label):
        table.department = "" if table.side == "expense" else table.department
        table.division = named[1]
        return
    elif whole and not table.waiting and 0 in row.amounts and table.department and (named := GROUP.search(label)):
        # Two of the books print only a total for each group of a department's accounts: pay, equipment and so on.
        budget.detail = "department"
        parts, left = [named[2]], row.words[-len(named[2].split())][0]
        add_line(row, (None, table.fund, table.department, named[1]), [parts, left, row.page], table, reading)
        return
    elif not row.amounts:
        add_name(row, table)
        return
    elif not whole:
        if table.waiting and table.waiting[0] == "line":
            table.waiting = (*table.waiting[:3], None, table.waiting[4])  # an item within the account
        return
    if not whole:
        return
    if table.early:
        budget.unread.append((table.early.page, ORPHAN))
        table.early = None
    if not table.waiting:
        if label:
            table.late = row
        else:
            table.early = row
        return
    kind, match, *rest = table.waiting
    table.waiting = None
    if 0 not in row.amounts:
        budget.unread.append((row.page, f"{label}: no amount in the last column"))
        return
    if kind == "line":
        add_line(row, match, rest, table, reading)
    else:
        add_total(row, match, rest[0], table, reading)


def add_name(row: Row, table: Table) -> None:
    """A row without amounts goes on with the name of the account above it, if it stands in the column of names."""
    if table.waiting and table.waiting[0] == "line":
        parts, left = table.waiting[2], table.waiting[3]
    elif not table.waiting and table.lines and table.naming:
        parts, left = table.naming
    else:
        return
    if left is not None and row.words and row.words[0][0] >= left - 4 and row.words[-1][1] < table.where[0] - (table.columns - 1.4) * table.where[1]:
        parts.append(row.label)
        if not table.waiting:
            table.lines[-1].description = join_name(parts)


def add_line(row: Row, code: re.Match | tuple, rest: list, table: Table, reading: Reading) -> None:
    budget = reading.budget
    parts, left, page = rest
    fund, function, account = code[1], code[2], code[3].replace(",", ".")
    if fund != table.fund:
        budget.unread.append((page, f"{fund}.{function}.{account}: printed in the table of fund {table.fund}"))
    key = page, fund, function, account
    key = *key, sum(k[:4] == key for k in reading.seen)  # two codes can be misread as the same one
    line = Line(page, fund, function, account, join_name(parts), reading.amount(key, row, table.columns), "", table.side)
    reading.keys[id(line)] = key
    if table.division:
        budget.names.setdefault(function, table.division)
    table.lines.append(line)
    table.naming = (parts, left)
    for lines in table.open.values():
        lines.append(line)


def add_total(row: Row, match: re.Match, label: str, table: Table, reading: Reading) -> None:
    budget = reading.budget
    level = "Grand" if match[1] else {"Rev Div": "Group", "Expdiv": "Group"}.get(match[2], match[2])
    table.naming = None
    if not level:
        budget.unread.append((row.page, label))
        return
    account = level, table.department if level in ("Item", "Group", "Dept") else "", match[3] if level in ("Item", "Group") else ""
    key = row.page, table.fund, table.side, *account
    amount = reading.amount(key, row, table.columns)
    if not table.open[level] and account in table.known:  # the 2025-26 book prints all totals a second time
        if table.known[account] != amount:
            budget.unread.append((row.page, f"{label}: also printed as {table.known[account]:,}"))
        return
    table.known[account] = amount
    if level == "Dept" and table.open[level]:
        check_department(row, match[3], table, budget)
    lines, table.open[level] = table.open[level], []
    if level == "Item" and match[3] and lines:
        reading.also[id(lines[-1])] = match[3]
    if level == "Group":
        reading.groups.append(lines)
    total = Total(row.page, label, amount, sum((x.amount for x in lines), Decimal(0)) == amount, lines[-1] if lines else None, lines)
    budget.totals.append(total)
    if not total.matches and level in ("Item", "Group", "Dept"):
        reading.sums.append((key, [reading.keys[id(x)] for x in lines]))


def check_department(row: Row, number: str, table: Table, budget: MunicipalBudget) -> None:
    """The accounts of a department all have its number, which its heading and its total print too, so one that was misread shows."""
    lines = table.open["Dept"]
    (usual, count), *others = Counter([table.department, number, *(x.function for x in lines)]).most_common()
    if others and (count < 3 or others[0][1] > 1 or not budget.scanned):
        budget.unread.append((row.page, f"department {usual} is also printed as {', '.join(n for n, _ in others)}"))
    elif others:
        budget.names.setdefault(usual, budget.names.get(table.department, ""))
        for line in lines:
            line.function = usual


def mend_order(reading: Reading) -> None:
    """The accounts of a group stand in the order of their codes. A digit that was misread breaks it, and is put right if only one way fits.

    Of the ways that fit, the best is the one that agrees most with the code as read, with the total below the account and with the
    code that accounts of the same name have elsewhere in the book; then the one most like the codes beside it.
    """
    def name(line: Line) -> str:
        return line.description.rsplit(".", 1)[-1]  # some stand after the name of the department

    named: dict[str, Counter] = {}
    for line in reading.budget.lines:
        named.setdefault(name(line), Counter())[line.object[:4]] += 1

    def choices(line: Line, beside: list[Line]) -> dict[str, int]:
        read, rest = line.object[:4], line.object[4:]
        near = {read[:i] + other + read[i + 1:] for i, c in enumerate(read) for other in ("0123456789" if c == "?" else CONFUSED.get(c, ""))}
        witnesses = [read, reading.also.get(id(line), read)]
        common, count = named[name(line)].most_common(1)[0]
        if count >= 3 and common in near:
            witnesses += [common] * (3 if count >= 3 * named[name(line)][read] else 1)
        return {code + rest: 10 * sum(w != code for w in witnesses) + min((4 - len(commonprefix([code, x.object])) for x in beside), default=0) * (code != read)
                for code in near | set(witnesses) if "?" not in code}

    for line in reading.budget.lines:
        if len(line.object) == 1:  # a group of accounts, named the same in every department
            common, count = named[name(line)].most_common(1)[0]
            line.object = common if count >= 3 and common in CONFUSED.get(line.object, "") else line.object
    for group in reading.groups:
        for _, lines in groupby(group, key=lambda x: x.function):
            lines = list(lines)
            ways = {"": (0, 1, ())}  # by the last code: the least disagreement, in how many ways, and one of them
            for i, line in enumerate(lines):
                following = {}
                for code, cost in choices(line, lines[max(i - 1, 0):i] + lines[i + 1:i + 2]).items():
                    before = [w for last, w in ways.items() if last < code]
                    if before:
                        least = min(w[0] for w in before)
                        best = [w for w in before if w[0] == least]
                        following[code] = least + cost, sum(w[1] for w in best), (*best[0][2], code)
                ways = following
            least = min((w[0] for w in ways.values()), default=0)
            best = [w for w in ways.values() if w[0] == least]
            if sum(w[1] for w in best) != 1:
                reading.budget.unread.append((lines[0].page, f"department {lines[0].function}: the codes of the accounts are out of order"))
                continue
            for line, code in zip(lines, best[0][2]):
                line.object = code


def amend(pages: list[tuple[int, list[list[tuple]]]], table: Table, budget: MunicipalBudget) -> None:
    """Carries out the changes the board made to a tentative budget, where the book lists them by account."""
    start = next((i for i, (_, rows) in enumerate(pages) if any("TENTATIVE BUDGET AMENDMENTS" in " ".join(w[2] for w in r) for r in rows[:4])), None)
    for row in pages[start][1] if start is not None else ():
        words, amounts = _trailing_amounts(row)
        if (code := AMENDED.match(" ".join(w[2] for w in words))) and len(amounts) == 3 and amounts[0][1] + amounts[1][1] == amounts[2][1]:
            for line in table.lines:
                if (line.fund, line.function, line.object, line.amount) == (*code.groups(), amounts[0][1]):
                    line.amount = amounts[2][1]


def read_summary(pages: list[tuple[int, list[list[tuple]]]]) -> tuple[int, dict[str, dict[str, Decimal]]]:
    """The page that sums up the adopted budget by fund: its number, and for each fund its spending and where the money comes from."""
    wanted = {"spending": "APPROPRIATIONS", "revenue": "Other than Real Estate Taxes", "savings": "Appropriated Fund Balance", "tax": "Real Estate"}
    for number, rows in pages:
        heads = next((r for r in rows[:9] if [w[2] for w in r][-4:] == list(FUNDS)), None)
        found, places = {}, []
        for row in rows if heads else ():
            words, amounts = _trailing_amounts(row, heads[-4][0] - 30)
            label = " ".join(w[2] for w in words)
            places = places or [x for x, _ in amounts if len(amounts) == len(FUNDS)]
            for name, start in wanted.items():
                if places and name not in found and start in label and amounts and (name != "tax" or "Other" not in label):
                    found[name] = {fund: value for x, value in amounts for fund, place in zip(FUNDS.values(), places) if abs(x - place) < 20}
        if all(len(found.get(name, ())) == len(FUNDS) for name in ("spending", "revenue")):
            return number, found
    return 0, {}


def check_summary(page: int, summary: dict[str, dict[str, Decimal]], tables: dict[tuple[str, str], Table], budget: MunicipalBudget) -> None:
    """The reports must reach the totals of the adopted budget. What they leave out, the property tax and savings, is added from the summary."""
    for fund in FUNDS.values():
        for name, side in (("spending", "expense"), ("revenue", "revenue")):
            lines = tables[fund, side].lines if (fund, side) in tables else []
            stated = summary[name][fund]
            budget.totals.append(Total(page, f"fund {fund}, {name} in the summary of the adopted budget", stated,
                                       abs(sum((x.amount for x in lines), Decimal(0)) - stated) < 1))  # printed without cents
        added = [(name, *rest) for name, *rest in (("tax", "1001", "Real property taxes", ""), ("savings", "0599", "Appropriated fund balance", "Savings from earlier years"))
                 if summary.get(name, {}).get(fund)]
        for name, function, description, group in added:
            budget.lines.append(Line(page, fund, function, "", description, summary[name][fund], "", "revenue", group))
        money_in = sum((summary[name].get(fund, 0) for name in ("revenue", "savings", "tax") if name in summary), Decimal(0))
        budget.totals.append(Total(page, f"fund {fund}, all revenue in the summary of the adopted budget", summary["spending"][fund],
                                   money_in == summary["spending"][fund]))


def add_up(pages: dict[int, list[list[tuple]]], year: str, scanned: bool, given: dict[tuple, Decimal] | None = None) -> Reading:
    """Reads the rows of a whole book and checks them against its totals."""
    budget = Report("mamaroneck-report", year, scanned=scanned)
    reading = Reading(budget, given or {})
    listed = sorted(pages.items())
    tables = read_report(listed, reading)
    if scanned:
        mend_order(reading)
    page, summary = read_summary(listed)
    tentative = [t for t in tables.values() if not t.adopted]
    for table in tentative:
        amend(listed, table, budget)
    if summary:
        check_summary(page, summary, tables, budget)
    elif tentative or any(t.side == "revenue" for t in tables.values()):
        budget.totals.append(Total(0, "no summary of the adopted budget found", Decimal(-1)))
    if tentative and summary:
        budget.remarks.append("the book prints some of its tables as they stood in the tentative budget; the changes it lists were made to them, "
                              "and every fund then equals the book's summary of the adopted budget")
    return reading


def better_sum(pages: dict[int, list[list[tuple]]], year: str, given: dict[tuple, Decimal], best: Reading, seen: dict[tuple, set[Decimal]],
               total: tuple, lines: list[tuple]) -> tuple[dict, Reading] | None:
    """Makes one failing total hold by changing a few amounts to what they can also have been, if there is one best way to do so."""
    gap = best.seen[total] - sum((best.seen[key] for key in lines), Decimal(0))
    changes = [(key, amount, amount - best.seen[key] if key == total else best.seen[key] - amount)
               for key in [total, *lines] for amount in sorted(seen.get(key, ())) if amount != best.seen[key]]
    fits = [[c] for c in changes if c[2] == -gap] or [[a, b] for a, b in combinations(changes, 2) if a[0] != b[0] and a[2] + b[2] == -gap]
    if not fits:  # more than two only where the change printed beside each of them calls for it
        called = [c for c in changes if c[1] in best.options[c[0]]]
        fits = next(filter(None, ([f for f in combinations(called, n) if len({c[0] for c in f}) == n and sum(c[2] for c in f) == -gap] for n in (3, 4))), [])
    ways = []
    for fit in fits[:MOST_WAYS]:
        now = given | {key: amount for key, amount, _ in fit}
        # The total of a single account repeats its amount just below it, so a scan can misread both alike.
        now |= {key: now[line] for line in lines if line in now and now[line] != best.seen[line] for key in best.seen
                if key not in (total, *lines) and key[0] == line[0] and best.seen[key] == best.seen[line] and now[line] in best.options[key]}
        tried = add_up(pages, year, True, now)
        if tried.faults() < best.faults():
            against = sum(best.vouched[key] + (amount not in best.options[key]) + (best.seen[key] == best.beside[key]) for key, amount, _ in fit)
            slips = sum(as_printed(best.seen[key]).get(amount, 3) for key, amount, _ in fit)
            left = sum(abs(t.amount - sum((x.amount for x in t.lines), Decimal(0))) for t in tried.budget.totals if not t.matches and t.lines)
            ways.append((tried.faults(), against, slips, left, now, tried))
    ways.sort(key=lambda w: w[:4])
    return ways[0][4:] if ways and (len(ways) == 1 or ways[0][:4] != ways[1][:4]) else None


def settle(pages: dict[int, list[list[tuple]]], others: dict[int, list[list[list[tuple]]]], year: str, given: dict[tuple, Decimal]) -> tuple[dict, dict, Reading]:
    """Chooses among several readings of the pages that did not add up. Returns the pages and amounts to use, and what they give.

    A page is replaced as a whole where that leaves fewer faults. Where a total still fails, a few of its amounts can be
    replaced, but only by what another reading of the same line has or the change printed beside it calls for.
    """
    best = add_up(pages, year, True, given)
    seen = {key: set(options) for key, options in best.options.items()}
    before = None
    while best.faults() and best.faults() != before:  # an amount put right can make another reading of its page the better one
        before = best.faults()
        for number, variants in others.items():
            for rows in variants:
                tried = add_up({**pages, number: rows}, year, True, given)
                for key, amount in add_up({number: rows}, year, True).seen.items() | tried.seen.items():
                    if key[0] == number:
                        seen.setdefault(key, set()).add(amount)
                if (tried.faults(), -len(tried.budget.lines)) < (best.faults(), -len(best.budget.lines)):
                    pages, best = {**pages, number: rows}, tried
        while change := next(filter(None, (better_sum(pages, year, given, best, seen, *failed) for failed in best.sums)), None):
            given, best = change
    return pages, given, best


def look_again(path: Path, scan: Path, pages: dict[int, list[list[tuple]]], year: str) -> Reading:
    """Reads the pages of a scan that do not add up in up to four other ways. What was read is kept beside the copy with text."""
    others: dict[int, list[list[list[tuple]]]] = {}
    pages, given, best = settle(pages, others, year, {})
    if not best.faults() or len(best.bad_pages()) > MOST_PAGES_AGAIN:
        return best
    folder = scan.parent / "pages"
    folder.mkdir(exist_ok=True)
    for dpi, wipe_rules in scans.SECOND:
        for number in sorted(best.bad_pages()):
            copy = folder / f"{path.stem}.{number}.{dpi}{'' if wipe_rules else '-ruled'}.pdf"
            if not copy.exists():
                copy.write_bytes(scans._read_page((path, number - 1), dpi, wipe_rules))
            with pymupdf.open(copy) as doc:
                doc.set_metadata({"producer": scans.PRODUCER})
                others.setdefault(number, [pages[number]]).append(words_of(doc[0]))
        pages, given, best = settle(pages, others, year, given)
        if not best.faults():
            break
    best.budget.looked_twice = True
    return best


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    with pymupdf.open(scan or path) as doc:
        pages = {number: words_of(page) for number, page in enumerate(doc, 1)}
    reading = add_up(pages, year, scan is not None)
    if scan and reading.budget.lines and reading.faults():
        reading = look_again(path, scan, pages, year)
    return reading.budget if reading.budget.lines else None
