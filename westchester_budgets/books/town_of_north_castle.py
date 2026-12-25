"""The Town of North Castle's budget books, all scans, with reports of two accounting programs. Both name every fund.

Since 2024 an account is a long number, and the adopted amounts are the last column of a year's amounts:

    TOWN BOARD (1010)
    A00-1010-0110-0000-0000  SALARIES           $72,544  $72,544  $72,544  $64,174  $72,544  $72,544  $72,544
                             Total:             $87,555  $88,896  $87,862  $80,288  $89,016  $89,016  $89,020

From 2016 to 2023 accounts have only a name, and money coming in is totaled as a negative amount:

    Dept 7110      PARKS
    WORKERS COMPENSATION....   29,105.75  23,121.67  16,864.28  18,880.16  24,236.16  22,485.03  22,485.03  22,485.03  -7.23%
    Total Dept 7110
     PARKS
                              875,081.24  ...

Every department and both sides of every fund have a total, and a fund takes in what it spends. Pages that do not add up
are read again in other ways, so that a row has a few possible amounts. In this type a 1 often comes out as a 4 in every
reading, so a 4 may also be a 1. The amounts that reach the total of the department and the total of the fund are taken,
with as little change as possible to what most readings say. More than one row can often make up the difference, so the
percentage at the end of a row, which counts from the budget of the year before, tells which of them it is.
"""
from __future__ import annotations

import copy
import math
import os
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf

from .. import scans
from ..municipal_pdf import GROUPED, OTHER_REVENUE, ROUNDING, Line, MunicipalBudget, Total, _straighten, parse_amount

FIGURES = r"((?:[\dOoQCDIl] ?){4})"
NUMBER = re.compile(rf"^[^A-Za-z0-9$]{{0,3}}([\w$./]{{1,5}}) ?- ?{FIGURES}- ?{FIGURES}- ?{FIGURES}- ?[\dOoQCDIl ]{{3,5}}(?:\W+|$)(.*)$")
SECTION = re.compile(r"^(?P<fund>[A-Z].*\S) ?- ?(?P<side>Rev|Exp)\w*\W*$")
FUND_TOTAL = re.compile(r"\b(Revenue|Expenditur\w*)\W*$")
HEADING = re.compile(r"^\W*(?P<name>[A-Z].*?) *\((?P<function>\d{4})\)\W*$")
FUND = re.compile(r"^\W*Fund ?d?(?P<code>[A-Z$][A-Za-z0-9$]{0,3})(?!\S)(?P<name>.*)$")
TABLE = re.compile(r"Accoun\S Tab\w+\W{1,3}(?:ALL )?(REV|EXP)")
DEPARTMENT = re.compile(r"^\W*Dep[t1l] ?(?P<function>\S{4})(?!\S) ?(?P<name>.*)$")
TOTAL = re.compile(r"^\W*To[tl]a\S? ?(?P<what>Dep|Fund)(?:[t1l](?=\W|\d)|\b)")
DOLLARS, CENTS = re.compile(r"^\W*\$\W?(\d|[OoS]\W*$)"), re.compile(r"\d[.,]\d\d\W*$")  # what the amounts of the two kinds of report look like
DISTRICT = re.compile(r"S[SWLMF]\d|S1B|[A-R]{1,2}")  # sewer, water, light, ambulance and fire districts, or one of the town's own funds
KINDS = {"SEWER": "SS", "WATER": "SW", "STREET": "SL", "AMBULANCE": "SM", "FIRE": "SF"}
WHOLE = re.compile(r"\(?\$?\d{1,3}(,\d{3})+(\.\d\d)?\)?")
NEAR = 18  # a heading and its amounts end this close to the same place
BOX = 0.4  # inches; a dotted line this long is a rule
BOXED = ((300, "boxed"), (400, "boxed"), (240, "boxed"))  # ways of reading pages with a box around every row
MOST_WAYS = 400  # of adding up a department or a fund that are kept
SURE = 1  # what is changed more than this to reach a total is read again, for a closer look
BENEFITS = re.compile(r"RETIREMENT|SOCIAL SECURITY|MTA TAX|WORKERS COMP|(HEALTH|DISABILITY) INS|DENTAL|UNEMPLOYMENT|MEDICARE|LIFE INS")
SAVINGS = "Savings from earlier years"
SOURCES = (  # the older books give revenue no codes, so its name decides on the site's own group
    (r"FUND BALANCE", SAVINGS), (r"^PROPERTY TAX|^REAL PROPERTY TAX", "Property tax"),
    (r"LIEU OF TAX|TAX PENALT|SPEC.*ASSESS", "Other property charges"), (r"^SALES TAX|HOTEL", "Sales and use taxes"),
    (r"FRANCHISE", "Other taxes"), (r"STATE AID|MORTGAGE TAX|PER CAPITA", "State aid"), (r"FEDERAL AID", "Federal aid"),
    (r"INTERFUND|TRANSFER", "Transfers from other funds"), (r"INTEREST EARN|RENTAL|LEASE|SALE OF|SALES$|FINES|RECOVER|REFUND|DONATION|UNCLASS|MISC|GIFT|AIM", OTHER_REVENUE),
    (r"FEE|TAX ADJUST|PERMIT|LICEN|CHARGE|METER|WATER|REC |CONCESSION|INSPECTION|REIMBURSE|REPAYMENT|PENALT|SERVICE", "Fees and charges"))


def text_of(row) -> str:
    return " ".join(w[2] for w in row)


def rows_of(page) -> list[list[tuple]]:
    """The page's words as (x0, x1, text), straightened up and grouped into printed rows."""
    rows, height = [], None
    for y, x0, x1, text in sorted(_straighten([((w[1] + w[3]) / 2, w[0], w[2], w[4]) for w in page.get_text("words")])):
        if height is None or y - height >= 4:
            rows.append([])
            height = y
        rows[-1].append((x0, x1, text))
    out = []
    for row in map(sorted, rows):
        out.append([])
        for x0, x1, text in row:
            before = out[-1][-1] if out[-1] else (0, 0, "")
            whole = next((t for glue in ("", ",") if WHOLE.fullmatch(t := before[2] + glue + text)), None) if x0 - before[1] < 5 else None
            if whole and not WHOLE.fullmatch(text):  # $27 421
                out[-1][-1] = before[0], x1, whole
            else:
                out[-1].append((x0, x1, text))
    return out


def money(text: str) -> Decimal | None:
    """An amount, with the marks text recognition adds taken off. Only signs and stray marks are mended, never a digit."""
    text = re.sub(r"^[^\w$(]+|[^\w)]+$", "", text.replace("§", "5"))
    text = re.sub(r",(?=\d\d\)?$)", ".", text)  # 479,00
    if ("(" in text) != (")" in text):
        text = text.strip("()")  # a speck; the totals that are printed as negative are turned around in any case
    if re.fullmatch(r"\$?[$S]?[Oo0]", text):  # $0, in which the sign and the figure often come out as letters
        return Decimal(0)
    text = re.sub(r"^(\(?-?)S(?=\d)", r"\1$", text)
    if m := GROUPED.fullmatch(text):
        text = m[1] + m[2].replace(".", ",") + m[3]
    return parse_amount(text)


def with_signs(rows: list[list[tuple]]) -> list[list[tuple]]:
    """In a report that prints a dollar sign on every amount, the first figure of one without it is the sign, misread."""
    return [[(x0, x1, re.sub(r"^([-(]?)(?:[58§](?=\d[\d,.]*\)?$)|3(?=0$))", r"\1$", t) if i > 1 else t) for i, (x0, x1, t) in enumerate(r)] for r in rows]


def split(row, like: re.Pattern) -> tuple[str, list[tuple[float, Decimal]]]:
    """The words of a row, and the amounts after them by their right edge. A share ("4.22%") is no amount."""
    cut = next((i for i, w in enumerate(row) if like.search(w[2]) and money(w[2]) is not None), len(row))
    return text_of(row[:cut]).strip(" |~_—=-"), [(x1, a) for _, x1, t in row[cut:] if "%" not in t and (a := money(t)) is not None]


def growth(row, edge: float | None) -> list[tuple[Decimal, Decimal]]:
    """The budget of the year before and the change from it in percent, in the older reports: 4,200.00 4,200.00 4,200.00 4,200.00 0.00%."""
    amounts = split(row, CENTS)[1]
    printed = re.search(r"(-?)(\d[\d,]*\.\d\d) ?%\W*$", text_of(row))
    if not printed or not edge or len(amounts) != 8 or abs(amounts[-1][0] - edge) >= NEAR:
        return []
    return [(amounts[-4][1], Decimal(printed[1] + printed[2].replace(",", "")))]


def _figures(text: str) -> str:
    return text.replace(" ", "").translate(str.maketrans("OoQCDIl", "0000011"))


@dataclass
class Row:
    """A row of a report that matters: a line, or the total of a department or of one side of a fund."""
    page: int
    kind: str  # line, department or fund
    fund: str
    side: str
    function: str
    object: str
    label: str
    amounts: list[Decimal]  # what the readings of the page say, the usual one first; none where the amount is missing
    beside: list[Decimal] = field(default_factory=list)  # what the column to the left says, which is often the same
    codes: list[str] = field(default_factory=list)  # what the readings say the code of the account is, the usual one first
    grown: list[tuple[Decimal, Decimal]] = field(default_factory=list)  # the budget of the year before and the change in percent, as each reading has them


def adopted_edge(rows, year: str) -> float | None:
    """Where the amounts of the adopted column end. The last column of a year's amounts is the adopted one.

    One year's report heads it "Request", and says at the top of the page that these are the adopted amounts.
    """
    top = next((r for r in rows if text_of(r).startswith("Ledger")), None)
    if top is None:
        return None
    pairs = [(b[1], b[2]) for a, b in zip(top, top[1:]) if a[2] == year and re.match(r"Ad|Re\w{3}", b[2])]
    if not pairs:
        return None
    edge, called = pairs[-1]
    marked = any(re.fullmatch(r"Ad\w{3}[ea]d", w[2]) for r in rows[:4] for w in r)
    return edge if called.startswith("Ad") or marked else None


def fund_of(codes: list[str]) -> str:
    """The fund of a page, on which every account is in the same one. The general fund is printed as A00, the highway fund as DA0."""
    code = Counter(re.sub(r"[\W_]", "", c.replace("$", "S").replace("Q", "0")) for c in codes).most_common(1)[0][0]
    return re.sub(r"(?<=[A-Z])[0O]+$", "", code)


def district(code: str, name: str) -> str:
    """The code of a fund, with the letters that are read for digits and $ put right. A district has its kind and its number in its name too."""
    code = re.sub(r"^S{2,}|^S8(?=\d$)", "SS", code.replace("$", "S").upper()).replace("SIB", "S1B")
    code = re.sub(r"(?<=^S[A-Z])[ILS]$", lambda m: {"S": "5"}.get(m[0], "1"), code)
    kind, number = next((k for word, k in KINDS.items() if word in name.upper()), ""), re.search(r"\d", name)
    if kind and number and code != "S1B" and (not DISTRICT.fullmatch(code) or code.endswith("4")):
        return kind + number[0]
    return code


class Page:
    """What one reading of a page says: its rows, and the names of its departments."""

    def __init__(self, number: int, rows: list[list[tuple]], year: str, edge: float | None = None):
        self.number, self.year = number, year
        self.rows: list[Row] = []
        self.names: dict[str, str] = {}
        self.edge: float | None = None
        self.style = ""
        self.funds: list[tuple[str, str]] = []  # names and codes, as they are printed above the tables
        self.heading = ""  # the department whose total is still to come at the end of the page
        texts = [text_of(r) for r in rows]
        front = " ".join(texts[:9])
        if any(map(SECTION.match, texts[:12])) and any(map(NUMBER.match, texts)) or re.search(r"Line Item Report", front):
            self.style = "line-item-report"
            self._numbered(with_signs(rows), texts, edge)
        elif TABLE.search(front):
            self.style = "publication"
            self._named(rows, texts)

    def _add(self, kind: str, fund: str, side: str, function: str, object_: str, label: str, amounts: list[tuple[float, Decimal]]) -> None:
        here = [a for x, a in amounts if self.edge and abs(x - self.edge) < NEAR]
        if side == "revenue" and kind != "line":
            here = [abs(a) for a in here]  # the older reports total money coming in as a negative amount
        left = [a for x, a in amounts if self.edge and x < self.edge - NEAR][-1 if kind == "line" else -2:]
        self.rows.append(Row(self.number, kind, fund, side, function, object_, label, here if len(here) == 1 else [], [abs(a) for a in left] if side == "revenue" and kind != "line" else left))

    def _numbered(self, rows, texts, edge) -> None:
        """The reports with long account numbers, for 2024 and later. A heading that cannot be read is where another reading of the page has it."""
        title = next(filter(None, map(SECTION.match, texts[:12])), None)
        accounts = [m[1] for t in texts if (m := NUMBER.match(t))]
        side = "revenue" if title and title["side"] == "Rev" else "expense" if title else ""
        fund = fund_of(accounts) if accounts else ""
        self.edge = adopted_edge(rows, self.year) or edge
        for row in rows:
            label, amounts = split(row, DOLLARS)
            if m := NUMBER.match(label):
                function, object_, part = map(_figures, m.group(2, 3, 4))
                object_ += "." + part if part != "0000" else ""
                account = ("", object_) if side == "revenue" else (function, object_)
                self._add("line", fund, side, *account, m[5].strip(" ."), amounts)
            elif m := HEADING.match(text_of(row)):
                self.heading = m["function"]
                self.names[self.heading] = m["name"]
            elif amounts and (re.fullmatch(r"\W*Total\W*", label) or FUND_TOTAL.search(label)):
                self._add("fund" if FUND_TOTAL.search(label) else "department", fund, side, self.heading, "", label, amounts)
                self.heading = ""

    def _named(self, rows, texts) -> None:
        """The reports up to 2023, in which accounts have only a name. Every page repeats the fund and the department."""
        front = " ".join(texts[:9])
        side = "revenue" if TABLE.search(front)[1] == "REV" else "expense"
        top = next((i for i, t in enumerate(texts[:12]) if re.search(r"Description|(Actual ){3}", t)), 8)
        if (printed := re.search(r"Year: ?(20\d\d)", front)) is None or printed[1] == self.year:
            # The adopted amounts are the last ones on every page whose shaded headings can be read.
            ends = sorted(a[-1][0] for r in rows[top + 1:] if len(a := split(r, CENTS)[1]) > 5)
            self.edge = next((w[1] for r in rows[:top + 1] for w in r if w[2] == "ADOPTED"), ends[len(ends) // 2] if ends else None)
        fund, function, waiting, last = "", "", None, None
        alone = None  # the first row of a department
        front_words = Counter(t.split()[0] for r, t in zip(rows[top + 1:], texts[top + 1:]) if split(r, CENTS)[1] and DISTRICT.fullmatch(t.split()[0]))
        coded = "" if any(map(FUND.match, texts)) or not front_words else front_words.most_common(1)[0][0]  # one year has the fund only in front of every name
        fund = district(coded, "")
        for row, whole in zip(rows[top + 1:], texts[top + 1:]):
            label, amounts = split(row, CENTS)
            if alone and alone is self.rows[-1] and (DEPARTMENT.match(whole) or (ends := TOTAL.match(whole)) and ends["what"] == "Fund"):
                alone.kind = "department"  # the total of a department from the page before, with the department's name in front
            if m := FUND.match(whole):
                fund, function, waiting, last = district(m["code"], m["name"]), "", None, None
                self.funds.append((re.sub(r"[^A-Z0-9]", "", m["name"]), fund))
            elif m := DEPARTMENT.match(whole):
                function, waiting, last = m["function"], None, None
                if function.isdigit():
                    self.names[function] = _name(m["name"])
            elif m := TOTAL.match(whole):
                waiting, last = ("fund" if m["what"] == "Fund" else "department", m[0]), None
                if amounts:  # the row with its amounts, run together with this one
                    self._add(waiting[0], fund, side, function, "", waiting[1], amounts)
                    waiting = None
            elif not amounts:
                if last and not waiting:
                    last.label, last = f"{last.label} {label}", None  # a long name goes on in the next row
            elif re.match(r"\W*Grand", label):
                waiting = last = None
            elif waiting or not re.search(r"[A-Z]{3}", label):  # a page that begins with a total repeats only the headings above it
                self._add(*(waiting[:1] if waiting else ("department" if function else "fund",)), fund, side, function, "", waiting[1] if waiting else "Total", amounts)
                waiting = None
            else:
                label = re.sub(r"^\W*\d{4} (?=\W*[A-Z])", "", label)  # one year's report repeats the department before every name
                self._add("line", fund, side, function, "", label.removeprefix(coded + " ") if coded else label, amounts)
                self.rows[-1].grown = growth(row, self.edge)
                last = self.rows[-1]
                alone = last if (function and self.rows[-2:-1] and self.rows[-2].function != function or len(self.rows) == 1) and _name(label) == self.names.get(function) else None


def merged(readings: list[Page]) -> Page:
    """The page as the reading that made out the most of it has it, with the amounts and codes of the others beside its own."""
    best = max(readings, key=lambda p: sum(bool(x.amounts) for x in p.rows))
    if best.rows and any(p.rows and p.rows[0].kind == "department" and p.rows[0].amounts == best.rows[0].amounts != [] for p in readings):
        best.rows[0].kind = "department"  # the total of a department from the page before, which not every reading can tell from a line
    same = [[x] for x in best.rows]
    one = best.style == "line-item-report"  # the other reports can start a new fund in the middle of a page

    def key(x: Row) -> tuple:
        return x.kind, x.object, re.sub(r"[^A-Z]", "", x.label)[:5] if x.kind == "line" else ""

    for other in readings:
        if other is not best:
            grown = []
            for _, a, end, b, other_end in SequenceMatcher(None, [key(rows[0]) for rows in same], [key(x) for x in other.rows], autojunk=False).get_opcodes():
                grown += same[a:end]
                if end - a == other_end - b:  # the same rows, even where a name was read differently
                    for rows, x in zip(same[a:end], other.rows[b:other_end]):
                        if rows[0].kind == x.kind:
                            rows.append(x)
                elif one and a == end:  # rows that only this reading has
                    grown += [[x] for x in other.rows[b:other_end] if x.kind == "line" and x.amounts]
            same = grown

    def usual(values) -> list:
        return [v for v, _ in Counter(v for v in values if v).most_common()] or [""]

    out = copy.copy(best)
    for x in (x for rows in same for x in rows):
        x.function = x.function if x.function.isdigit() else ""  # one that cannot be made out still says that there is a department
    fund, side = (usual(getattr(p.rows[0], name) for p in readings if p.rows)[0] for name in ("fund", "side"))
    out.rows = [Row(rows[0].page, rows[0].kind, fund if one else usual(o.fund for o in rows)[0], side, *(usual(getattr(o, name) for o in rows)[0] for name in ("function", "object")),
                    rows[0].label, [a for a, _ in Counter(a for o in rows for a in o.amounts).most_common()],
                    [a for o in rows for a in o.beside], usual(o.object for o in rows), [g for o in rows for g in o.grown]) for rows in same]
    for before, x, after in zip(out.rows, out.rows[1:], out.rows[2:]):  # accounts are in the order of their codes
        if before.function == x.function == after.function and before.object <= after.object and not before.object <= x.object <= after.object:
            x.object = next((c for c in x.codes if before.object <= c <= after.object), x.object)
    return out


def with_ones(amount: Decimal) -> list[Decimal]:
    """What an amount is when one of its 4s is a 1."""
    text = str(amount)
    return [Decimal(text[:m.start()] + "1" + text[m.end():]) for m in re.finditer("4", text)]


def cells(row: Row) -> list[tuple[int, Decimal]]:
    """The amounts a row can have, each with how far it is from what most readings say, and from the percentage of its row."""
    out = {a: int(n > 0) for n, a in enumerate(row.amounts)}
    for a in row.amounts:
        for one in with_ones(a):
            if one in row.beside or row.kind == "line":  # a total must be what it seems, or it would prove nothing
                out.setdefault(one, 2 if one in row.beside else 5)

    def fits(a: Decimal, before: Decimal, change: Decimal) -> bool:
        return before != 0 and abs((a / before - 1) * 100 - change) <= Decimal("0.0051")

    # The year before can have the same misread 1, so it proves less when one has to be put back there too.
    plain = {a for a in out for before, change in row.grown if fits(a, before, change)}
    mended = {a for a in out for before, change in row.grown for one in with_ones(before) if fits(a, one, change)} - plain
    if plain or mended:
        read = plain & set(row.amounts)  # one that was read and fits needs no other in its place
        out = {a: 0 if a in plain and a not in row.amounts and not read else min(cost, 2) if a in mended else cost if a in plain else cost + 4 for a, cost in out.items()}
    return sorted((cost, a) for a, cost in out.items())


@dataclass
class Way:
    """One way to read some rows: what it changes, what the rows then add up to, and the amount of each."""
    cost: int
    spent: Decimal
    amounts: tuple
    printed: Decimal = Decimal(0)


def ways_to_reach(ways: list[Way], total: Row, rounded: bool) -> list[Way]:
    """The ways that reach a total, the one that changes the least first. A report in whole dollars rounds each total by itself, so it can be a dollar or two off."""
    out = [Way(w.cost + cost + int(3 * abs(printed - w.spent)), w.spent, w.amounts, printed) for w in ways for cost, printed in cells(total)
           if abs(printed - w.spent) <= (ROUNDING if rounded else 0)]
    return sorted(out, key=lambda w: w.cost)


def added(choices: list[list[Way]]) -> list[Way]:
    """Every way to add up one choice for each row or department, but only the cheapest for each sum, and not the far-fetched ones."""
    ways = [Way(0, Decimal(0), ())]
    for options in choices:
        best: dict[Decimal, Way] = {}
        for w in ways:
            for o in options:
                spent, cost = w.spent + o.spent, w.cost + o.cost
                if spent not in best or cost < best[spent].cost:
                    best[spent] = Way(cost, spent, (*w.amounts, o))
        ways = sorted(best.values(), key=lambda w: w.cost)[:MOST_WAYS]
    return ways


def add_up(pages: list[Page], year: str) -> tuple[MunicipalBudget, set[int]]:
    """The budget, and the pages on which something is wrong."""
    budget = MunicipalBudget(next(p.style for p in pages if p.style), year, scanned=True)
    names = Counter((function, name) for page in pages for function, name in page.names.items())
    for (function, name), _ in names.most_common():
        budget.names.setdefault(function, name)
    for page in pages:
        if page.style and not page.edge:
            budget.skipped.append(page.number)

    sides: dict[tuple, list[Row]] = {}  # the rows of one side of one fund, whose pages can be apart
    named: dict[str, Counter] = {}
    for name, code in (f for page in pages for f in page.funds):
        named.setdefault(name, Counter())[code] += 1
    for page in pages:  # a code that is misread on one page goes by the name beside it
        usual = {code: named[name].most_common(1)[0][0] for name, code in page.funds}
        for x in page.rows:
            x.fund = usual.get(x.fund, x.fund)
    for before, page in zip(pages, pages[1:]):  # a department that runs on has its number on the page before
        if (first := next((x for x in page.rows if x.kind == "department"), None)) and not first.function:
            first.function = before.heading
    before = None
    for x in (x for page in pages for x in page.rows):
        if before and not x.fund and x.side == before.side:
            x.fund = before.fund  # a page with nothing but totals names no account
        sides.setdefault((x.fund, x.side), []).append(x)
        before = x
    tables = [Side(rows, budget.style == "line-item-report") for rows in sides.values()]
    wrong = {x.page for t in tables for x in t.rows[:1] if not DISTRICT.fullmatch(x.fund)}
    for t in tables:
        t.agree(next((o for o in tables if o.rows[0].fund == t.rows[0].fund and o.rows[0].side != t.rows[0].side), None))
    for t in tables:
        wrong |= t.add_to(budget)
    return budget, wrong | {x.page for x in budget.misread_codes()} | {p for p, _ in budget.unread}


class Side:
    """What a fund takes in, or what it spends: its departments, and the ways to read them."""

    def __init__(self, rows: list[Row], numbered: bool):
        self.rows, self.numbered = rows, numbered
        self.departments: list[tuple[list[Row], Row | None]] = []
        block: list[Row] = []
        for x in rows:
            if x.kind == "line":
                block.append(x)
            elif x.kind == "department" or block:
                self.departments.append((block, x if x.kind == "department" else None))
                block = []
        if block:
            self.departments.append((block, None))
        self.last = next((x for x in reversed(rows) if x.kind == "fund"), None)
        choices = []
        for lines, total in self.departments:
            # A row without an amount has blank cells, if the total is reached without it.
            plain = [[Way(cost, a, ()) for cost, a in cells(x)] or [Way(0, Decimal(0), ())] for x in lines]
            found = ways_to_reach(added(plain), total, numbered)[:MOST_WAYS] if total else []
            if not total and len(self.departments) == 1:  # one year's funds have no departments for their revenue, only a total
                found = [Way(w.cost, w.spent, w.amounts, Decimal(-1)) for w in added(plain)]
            choices.append(found or [Way(0, sum((o[0].spent for o in plain), Decimal(0)), tuple(o[0] for o in plain), Decimal(-1))])
        self.ways = added(choices)
        self.reached = ways_to_reach(self.ways, self.last, numbered) if self.last else []
        self.best = (self.reached or self.ways)[0]
        self.balanced = False  # whether the other side is the same

    def agree(self, other: Side | None) -> None:
        """A fund takes in what it spends. Where the likeliest readings of the two sides differ, the likeliest that are the same are taken."""
        most = 2 * ROUNDING if self.numbered else 0
        if not other:
            return
        mine, others = self.reached or self.ways, other.reached or other.ways
        both = [(a.cost + b.cost, n, m) for n, a in enumerate(mine) for m, b in enumerate(others) if abs(a.spent - b.spent) <= most]
        self.balanced = other.balanced = bool(both) and bool(self.reached or other.reached)
        if self.balanced:
            _, n, m = min(both)
            self.best, other.best = mine[n], others[m]

    def add_to(self, budget: MunicipalBudget) -> set[int]:
        """Adds the lines and the totals to the budget. Returns the pages that need a closer look."""
        wrong: set[int] = set()
        side: list[Line] = []
        for (lines, total), way in zip(self.departments, self.best.amounts):
            proven = way.printed != -1 if total else len(self.departments) == 1 and self.balanced and bool(self.reached)
            if not proven or way.cost > SURE or not self.balanced and len(self.departments) < 20:
                wrong |= {x.page for x in lines} | ({total.page} if total else set())
            function = next((f for f, _ in Counter(x.function for x in (*([total] if total else []), *lines) if x.function).most_common(1)), "")
            made = []
            for x, cell in zip(lines, way.amounts):
                if not x.amounts:
                    (budget.blank if proven else budget.unread).append((x.page, f"{x.function} {x.object} {x.label}"))
                    continue
                account = (x.object[:4], x.object[5:]) if x.side == "revenue" and self.numbered else (function if x.side == "expense" else "", x.object)
                made.append(Line(x.page, x.fund, *account, _name(x.label), cell.spent, "", x.side, "" if self.numbered else _group(x)))
            side += made
            if not total:
                budget.uncovered += [x for x in made if x.amount and not proven]
                continue
            printed = way.printed if proven else total.amounts[0] if total.amounts else Decimal(-1)
            budget.totals.append(Total(total.page, f"department {function} of {total.fund}".replace("  ", " "), printed, proven, made[-1] if made else None, made,
                                       printed - sum((x.amount for x in made), Decimal(0)) if proven else Decimal(0)))
        budget.lines += side
        if not side:
            return wrong
        # A total of the fund that cannot be made out is no loss where the other side reaches its own with the same amount.
        # And two sides that differ must each be what most readings say.
        proven = self.balanced or self.reached and self.best.cost <= SURE
        printed = self.best.printed if self.reached and proven else self.best.spent if proven else self.last.amounts[0] if self.last and self.last.amounts else Decimal(-1)
        budget.totals.append(Total(self.last.page if self.last else side[-1].page, f"fund {self.rows[0].fund}, {self.rows[0].side}", printed, bool(proven), side[-1], side,
                                   printed - self.best.spent if proven else Decimal(0)))
        if not self.reached or self.best.cost > SURE + sum(w.cost for w in self.best.amounts):
            wrong.add(budget.totals[-1].page)
        return wrong


def _name(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\.{2,}", " ", text)).strip(" .:|-_~=\"'“”‘’*")


def _group(row: Row) -> str:
    """What a line without a code is for, in the site's own groups, by its name."""
    if row.side == "expense":
        return "Employee benefits" if BENEFITS.search(row.label) else ""
    return next((g for pattern, g in SOURCES if re.search(pattern, row.label)), OTHER_REVENUE)


def tilt(words: list[tuple]) -> float:
    """How far a page lies at an angle: the slope that puts the most words at the same height."""
    middles = [((w[1] + w[3]) / 2, w[0]) for w in words]

    def tightness(slope: float) -> float:
        heights = sorted(y - slope * x for y, x in middles)
        return sum(max(0, 1 - b + a) for a, b in zip(heights, heights[1:]))
    return max((n / 5000 for n in range(-125, 126)), key=lambda slope: (tightness(slope), -abs(slope)))


def without_boxes(picture: pymupdf.Pixmap) -> bytes:
    """The picture without the thin rules around every row, which come out of the scanner as dots and dashes."""
    dark = bytes(255 if level < 200 else 0 for level in range(256))
    width, stride, out = picture.width, picture.stride, bytearray(picture.samples)
    shades = bytes(out).translate(dark)
    rows = [int.from_bytes(shades[n * stride:n * stride + width], "big") for n in range(picture.height)]
    run, least = re.compile(rb"(?:\xff+\x00{0,3}){3,}"), int(BOX * picture.xres)
    for n in range(1, len(rows) - 1):
        two = (rows[n] | rows[n + 1]).to_bytes(width, "big")  # a rule can step from one row to the next
        for m in run.finditer(two) if two.count(255) > least / 2 else ():
            if m.end() - m.start() >= least:
                for near in range(max(n - 1, 0), min(n + 3, len(rows))):
                    out[near * stride + m.start():near * stride + m.end()] = b"\xff" * (m.end() - m.start())
    return b"P5 %d %d 255\n" % (width, picture.height) + bytes(out)


def read_boxed(path: Path, scan: Path, number: int, dpi: int) -> bytes:
    """One page as a PDF with its text, read from a picture that is turned upright and has no rules."""
    with pymupdf.open(path) as doc, pymupdf.open(scan) as text:
        turn = pymupdf.Matrix(dpi / 72, dpi / 72).prerotate(-math.degrees(math.atan(tilt(text[number].get_text("words")))))
        picture = doc[number].get_pixmap(matrix=turn, colorspace="gray")
        picture.set_dpi(dpi, dpi)
        return subprocess.run(["tesseract", "-", "-", "--psm", "6", "--dpi", str(dpi), "-c", "textonly_pdf=1", "pdf"], input=without_boxes(picture),
                              capture_output=True, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"}, timeout=300).stdout


def again(path: Path, scan: Path, beside: Path, numbers: set[int], way: tuple[int, bool | str]) -> dict[int, list[list[tuple]]]:
    """The rows of some pages in another way of reading them, which is kept in a file beside another one."""
    boxed = way in BOXED
    name = f"{way[0]}{'-boxed' if boxed else '' if way[1] else '-ruled'}"
    kept = beside.with_name(f"{beside.stem}.{name}-pages.pdf")
    with pymupdf.open(kept) if kept.exists() else pymupdf.open() as book:
        have = [int(n) for n in (book.metadata.get("keywords") or "").split()]
        if missing := sorted(numbers - set(have)):
            for n in missing:
                with pymupdf.open(stream=read_boxed(path, scan, n - 1, way[0]) if boxed else scans._read_page((path, n - 1), *way), filetype="pdf") as page:
                    book.insert_pdf(page)
            have += missing
            book.set_metadata({"producer": scans.PRODUCER, "keywords": " ".join(map(str, have))})
            partial = kept.with_suffix(".part")
            book.save(partial, garbage=3, deflate=True)
            partial.replace(kept)
    with pymupdf.open(kept) as book:
        return {n: rows_of(page) for n, page in zip(have, book) if n in numbers}


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    path = Path(path)
    scan = Path(scan or path)  # some scans came with text of their own
    folder = next((p / "scans" for p in path.parents if (p / "scans").is_dir()), None)
    kept = scan if scan != path or folder is None else folder / path.name  # beside this, pages that are read again are kept
    with pymupdf.open(scan) as doc:
        readings = {n: [Page(n, rows_of(p), year)] for n, p in enumerate(doc, 1)}
    tables = sum(bool(r[0].style) for r in readings.values())
    if tables < 20:
        return None
    budget, wrong = add_up([merged(r) for r in readings.values()], year)
    # Where most of the pages are wrong, boxes around the rows are the trouble, and the first reading of them is no help.
    boxed = len(wrong) > 0.8 * tables
    for way in BOXED if boxed else scans.SECOND:
        if not wrong or kept == path:
            break
        for n, rows in again(path, scan, kept, wrong, way).items():
            before = [] if way == BOXED[0] else readings[n]
            readings[n] = [*before, Page(n, rows, year, next((p.edge for p in before if p.edge), None))]
        budget, wrong = add_up([merged(r) for r in readings.values()], year)
    return without_lost_pages(budget)


def without_lost_pages(budget: MunicipalBudget) -> MunicipalBudget:
    """One scan lacks a few pages. A fund whose total is on one of them is left out, and the book says so."""
    for fund, why in budget.drop_broken_funds().items():
        budget.remarks.append(f"fund {fund} is left out, because its lines could not be matched to its totals ({'; '.join(why[:3])})")
    sides = {(x.fund, x.side) for x in budget.lines if x.amount}
    for fund in sorted({f for f, side in sides if side == "expense" and (f, "revenue") not in sides}):
        budget.remarks.append(f"fund {fund}: only its spending is in this copy of the book; no page with its revenue was found")
    return budget
