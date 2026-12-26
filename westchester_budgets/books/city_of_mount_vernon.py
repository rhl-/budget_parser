"""Mount Vernon's budget books. Every page prints the new budget beside the ones adopted in the years before it:

    Account                                 PROPOSED      ADOPTED      ADOPTED      ADOPTED
    Number                                      2024         2023         2022         2021
    A 1010      CITY COUNCIL
    A 1010.101  Salaries and wages           258,501      258,501      258,501      258,501
                CERT                                                                  5,000
                DEPT. TOTAL                  526,501      526,501      490,501      490,501

The revenue comes first and ends with one total. The departments follow, each with a total, up to the grand total. A salary
list after that repeats what the departments have printed. Every column is read, so each book also gives the budgets of
the years before it. The property tax is only in the summary in front, which lists what pays for the grand total.

Books that print a year in two columns, such as 2024 as adopted and as revised, go to the shared reader.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pymupdf

from .. import book_errors, scans
from ..municipal_pdf import OTHER_REVENUE, ROUNDING, Line, MunicipalBudget, Total, _is_heading, clean_description, page_rows, parse_amount

YEAR = re.compile(r"20[012]\d")
KIND = re.compile(r"(?P<adopted>ADOPTED|PROPOSED)|(?P<other>ACTUAL|REVISED)", re.I)
ACCOUNT = re.compile(r"^(?:\w+: )?(?:A[ .]?){0,2}(?P<function>\d{4})(?:\.(?P<object>\w{1,6}))?\b\.? ?(?P<name>.*)$")
TOTAL = re.compile(r"(?P<grand>GRAND )?(?:DEPT\W*)?TOTALS?\W*$", re.I)
OVERLAY = re.compile(r"Provision for Uncol", re.I)  # stands between the last department and the grand total
SUMMARY = (  # what pays for the budget besides the estimated revenue: its row in the summary, code and group
    (re.compile(r"NET PROPERTY TAXES TO BE"), "1001", "Property tax levy", "Property tax"),
    (re.compile(r"PRIOR YEAR TAX ON FORMER"), "1001", "Prior year tax on former exempt property", "Property tax"),
    (re.compile(r"APPROPRIATED FUND BALANCE"), "0599", "Appropriated fund balance", "Savings from earlier years"),
    (re.compile(r"CASH IN RESERVE FOR"), "0511", "Cash in reserve for taxes", "Savings from earlier years"),
    (re.compile(r"ARPA FUND OFFSET"), "4089", "ARPA fund offset", "Federal aid"),
)
GROUPS = (  # revenue printed without a code
    (re.compile(r"franchise", re.I), "Other taxes"), (re.compile(r"ARPA|grant", re.I), "Federal aid"),
    (re.compile(r"fee", re.I), "Fees and charges"), (re.compile(""), OTHER_REVENUE),
)


@dataclass
class Row:
    page: int
    kind: str  # line, total or grand
    side: str
    function: str
    object: str
    name: str
    amounts: dict[int, Decimal]  # by column


@dataclass
class Book:
    years: list[str] = field(default_factory=list)  # of the columns; "" for one that is not an adopted budget
    proposed: bool = False
    rows: list[Row] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    summary: list[Row] = field(default_factory=list)
    ones: Counter = field(default_factory=Counter)  # by column: how many figures had a 1 that was read as a 4


def _headings(rows) -> tuple[list[str], list[str]] | None:
    """The years and the kinds of the columns, from the row of years and the row above it."""
    for above, row in zip(rows, rows[1:]):
        years = [w[2] for w in row if YEAR.fullmatch(w[2])]
        kinds = [KIND.search(w[2]) for w in above if KIND.search(w[2])]
        if len(years) >= 3 and len(kinds) == len(years):
            return years, [k[0].upper() for k in kinds]
    return None


def _edges(rows, count: int) -> list[float]:
    """The right edge of every column, from the rows that fill them all."""
    full = []
    for row in rows:
        amounts = [w[1] for w in row if parse_amount(w[2]) is not None][-count:]
        if len(amounts) == count and row[-1][1] == amounts[-1] and not _is_heading(row):
            full.append(amounts)
    return [sorted(column)[len(column) // 2] for column in zip(*full)] if full else []


def _cells(row, edges) -> tuple[str, dict[int, Decimal]]:
    """The label of a row, and its amounts by column. An empty column has none."""
    gap = min(b - a for a, b in zip(edges, edges[1:]))
    amounts, label = {}, []
    for x0, x1, text in row:
        nearest = min(range(len(edges)), key=lambda n: abs(edges[n] - x1))
        value = parse_amount(text)
        if value is not None and abs(edges[nearest] - x1) < gap / 3:
            amounts[nearest] = value
        elif x1 < edges[0]:
            label.append(text)
    return " ".join(label), amounts


def load(pages) -> Book:
    book = Book()
    side, edges = "revenue", []
    for number, rows in enumerate(pages, 1):
        found = _headings(rows)
        if not found:
            continue
        years, kinds = found
        text = [" ".join(w[2] for w in r) for r in rows]
        summary = any("NET PROPERTY TAX" in t for t in text)
        if summary and len(set(years)) < len(years):
            return Book()
        if not summary and not any(t.startswith("A ") or ACCOUNT.match(t) and t.startswith("A") for t in text):
            continue  # a summary of salaries
        if not book.years:
            book.years = [y if KIND.fullmatch(k)["adopted"] else "" for y, k in zip(years, kinds)]
            book.proposed = kinds[0] == "PROPOSED"
        if len(years) != len(book.years):
            continue
        edges = _edges(rows, len(years)) or edges
        for row, whole in zip(rows, text):
            if _is_heading(row) or not edges:
                continue
            label, amounts = _cells(row, edges)
            if summary:
                book.summary += [Row(number, "line", "revenue", code, group, name, amounts)
                                 for pattern, code, name, group in SUMMARY if amounts and pattern.search(label)]
                continue
            total = TOTAL.search(label)
            account = ACCOUNT.match(label)
            if total:
                book.rows.append(Row(number, "grand" if total["grand"] else "total", side, "", "", label, amounts))
                if total["grand"]:
                    return _inherit(book)
                side = "expense"
            elif account and not account["object"] and not amounts:
                book.names.setdefault(account["function"], account["name"])
            elif amounts:
                name = account["name"] if account else re.sub(r"^A (to assign )?", "", label)
                code = (account["function"], account["object"] or "") if account else ("", "")
                book.rows.append(Row(number, "line", side, *code, name, amounts))
    return _inherit(book)


def _inherit(book: Book) -> Book:
    """Gives a line of spending without a code the department of the lines around it, if they are all of one."""
    block: list[Row] = []
    for row in book.rows:
        if row.kind == "line":
            block.append(row)
            continue
        departments = {x.function for x in block if x.function}
        for x in block:
            if x.side == "expense" and not x.function and len(departments) == 1 and not OVERLAY.match(x.name):
                [x.function] = departments
        block = []
    return book


def budget(book: Book, column: int) -> MunicipalBudget:
    """One column of the book as the budget of its year."""
    out = MunicipalBudget("mount-vernon", book.years[column], names=book.names)
    waiting: list[Line] = []

    def check(page, label, amount, lines):
        total = Total(page, label, amount, abs(amount - sum(x.amount for x in lines)) <= ROUNDING, lines[-1] if lines else None, lines)
        total.off_by = amount - sum(x.amount for x in lines) if total.matches else Decimal(0)
        out.totals.append(total)

    for r in book.rows:
        amount = r.amounts.get(column)
        if r.kind == "line":
            if amount is None:
                continue
            group = next(g for pattern, g in GROUPS if pattern.search(r.name)) if r.side == "revenue" and not r.function else ""
            waiting.append(Line(r.page, "A", r.function, r.object, r.name, amount, "", r.side, group))
            out.lines.append(waiting[-1])
        elif r.kind == "total":
            check(r.page, r.name, amount or Decimal(0), waiting)
            waiting = []
        else:
            check(r.page, r.name, amount or Decimal(0), [x for x in out.lines if x.side == "expense"])
            waiting = []
    out.uncovered = [x for x in waiting if x.amount]
    for r in book.summary:
        if amount := r.amounts.get(column):
            out.lines.append(Line(r.page, "A", r.function, "", r.name, abs(amount), "", "revenue", r.object))
    spent = sum(x.amount for x in out.lines if x.side == "expense")
    check(0, "spending, which the revenue must pay for", spent, [x for x in out.lines if x.side == "revenue"])
    return out


# Scanned books

TABLE_HEAD = 14  # rows from the top of a page within which its headings stand
ADOPTED = re.compile(r"[A-Z]*[DB]?OP.{0,2}ED|PROPOSED", re.I)
ACTUAL = re.compile(r"A[CG]T?UAL", re.I)
LIKE_DIGITS = str.maketrans("ilIOoSB$", "11100585")
SCANNED_ACCOUNT = re.compile(r"\W*(?:[A4/|lI1JjLi]{0,3}[\W_]*A?[\W_]*)?(?P<function>[\dilIOoSB]{4})[\W_]{0,3}(?P<object>[\dilIOoSB]{1,3})?(?![\w,])[\W_]*(?P<name>.*)$")
SCANNED_TOTAL = re.compile(r"\b(?:DEPT\W*)?TOTA\w?\b|TOTALS?\b", re.I)
JOINED = 15  # points between the parts of an amount whose comma was lost
MOST_TILT = 45  # thousandths; some pages lie further askew than most scans do
SPECK = 100  # dollars; no line is this small, but a rule or a dash can be read as a digit
MOST_CHANGES = 3
WAYS = (*scans.SECOND, (220, False))  # to read a page again: dpi, and whether to wipe its rules. A small picture keeps a 1 from looking like a 4
MANY = 200  # so many figures can be combined in threes in too many ways to prove anything
LONG = 60  # in a table of so many lines, a figure that was read only once can fit the total by chance
MOST_PAGES_AGAIN = 40
SETTLED = 10000  # more than all the readings of a figure
FUNCTIONS = """1010 1030 1130 1210 1315 1316 1317 1321 1355 1356 1364 1410 1411 1420 1421 1430 1431 1432 1440 1450 1490 1620 1640 1680
    1910 1911 1912 1913 1920 1930 1950 1964 1990 3120 3150 3410 3510 3613 3620 3640 4046 4540 5110 5120 5142 5182 5410 5650 6295 6296 6510 6610 6772
    6773 6774 6775 6776 7020 7110 7111 7140 7141 7180 7310 7311 7312 7314 7315 7316 7317 7318 7319 7321 7326 7329 7330 7334 7335 7336 7337 7550 7620 8010 8020 8021 8040 8120 8160 8170 8560 8611 8620 8889
    9010 9015 9030 9040 9045 9050 9060 9710 9730 9740 9750 9950 9961""".split()  # the departments the books with text have


@dataclass
class Seen:
    """One row of a scanned page: in one reading at first, then as all readings together have it."""
    kind: str
    codes: Counter
    names: Counter
    cells: list[Counter]
    page: int = 0
    side: str = ""
    name: str = ""
    function: str = ""
    object: str = ""
    own: list[Counter] = field(default_factory=list)  # the cells before those of later books were counted in


@dataclass
class Scanned:
    years: list[str]  # of the columns, as in Book
    rows: list[Seen]
    summary: list[Seen]
    proposed: bool = False


def _key(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def _table(rows) -> tuple[int, bool, bool] | None:
    """(columns, whether the last holds actual spending, whether accounts are listed by CODE) of a scanned page with a table."""
    head = rows[:TABLE_HEAD]
    years = max((sum(bool(re.fullmatch(r"\W*20\d\d\W*", w[2])) for w in r) for r in head), default=0)
    kinds = max((sum(bool(ADOPTED.search(w[2]) or ACTUAL.search(w[2])) for w in r) for r in head), default=0)
    if max(years, kinds) < 3 and min(years, kinds) < 2:
        return None
    return max(years, kinds), any(ACTUAL.search(w[2]) for r in head for w in r), any(re.search(r"C[O0]DE", w[2], re.I) for r in head for w in r)


def _joined(row) -> list[tuple]:
    """Puts back together an amount, such as 100 190,009, that was read as two words."""
    out = []
    for word in row:
        if out and word[0] - out[-1][1] < JOINED and re.fullmatch(r"\d{1,3}(,\d{3})?", out[-1][2]) and re.fullmatch(r"\d{3}(,?\d{3})*", word[2]):
            word = (out[-1][0], word[1], f"{out.pop()[2]},{word[2]}".replace(",", ""))
        out.append(word)
    return out


def _seen(rows, count: int, edges) -> list[Seen]:
    """The rows of one reading of a page."""
    out = []
    for row in rows:
        if _is_heading(row):
            continue
        label, amounts = _cells(_joined(row), edges)
        amounts = {n: abs(v) for n, v in amounts.items() if not 0 < abs(v) < SPECK}  # a dash before a figure is a speck
        if len(_key(label)) < 6 and sum(2000 < v < 2030 for v in amounts.values()) > 1:
            continue  # the years above the columns
        account = SCANNED_ACCOUNT.match(label)
        total = SCANNED_TOTAL.search(label)
        if total and len(_key(label)) < 20:
            kind = "grand" if re.search(r"GRAND|^\W*TOTALS", label, re.I) else "total"
        elif amounts and (len(_key(label)) > 3 or account) or account and account["object"]:
            kind = "line"
        else:
            continue
        name = account["name"] if account else label
        code = [(account["function"].translate(LIKE_DIGITS), (account["object"] or "").translate(LIKE_DIGITS))] if account and kind == "line" else []
        out.append(Seen(kind, Counter(code), Counter([clean_description(name)]), [Counter([amounts[n]] if n in amounts else []) for n in range(count)]))
    return out


def _together(readings: list[list[Seen]]) -> list[Seen]:
    """Every reading of a page counted into the fullest one."""
    def keys(rows):
        return [r.kind if r.kind != "line" else _key(next(iter(r.names)))[:7] + next(iter(r.codes), ("", ""))[1] for r in rows]

    base = max(readings, key=lambda rows: sum(any(r.cells) for r in rows))
    for other in readings:
        if other is not base:
            for kind, a, b, c, d in difflib.SequenceMatcher(None, keys(base), keys(other), autojunk=False).get_opcodes():
                if b - a == d - c:
                    for mine, theirs in zip(base[a:b], other[c:d]):
                        if (mine.kind == "line") == (theirs.kind == "line"):
                            mine.codes.update(theirs.codes)
                            mine.names.update(theirs.names)
                            for one, two in zip(mine.cells, theirs.cells):
                                one.update(two)
    return base


def _commonest(cell: Counter) -> Decimal:
    """The figure most readings give. Of 1,000 and 4,000 with as many readings each, it is 1,000: see _settle."""
    return max(cell, key=lambda v: (cell[v], -v), default=Decimal(0))


def _settle(cells: list[Counter], total: Counter, ones: bool = False, dearest: float = float("inf")) -> int | None:
    """Puts the figures of one column that add up to its total first: the most common ones, with a few others where that needs
    the fewest readings to be wrong. The type of the older books has a 1 that is often read as a 4 in every reading of the page,
    so with ones a 4 may also be a 1. An amount is seldom read where nothing is printed, so to leave one out costs more. Returns how many such 1s it put back, or None if no way, or more than one, is the best."""
    first = [_commonest(c) for c in cells]
    others = []  # (figure, how much it changes the sum, its value, what it costs, whether it is such a 1)
    for i, c in enumerate(cells):
        cost = {v: (1 if v else 3) + c[first[i]] - n for v, n in [(Decimal(0), 0), *c.items()] if v != first[i]}
        text = str(first[i])
        put_back = {Decimal(f"{text[:m.start()]}1{text[m.end():]}") for m in re.finditer("4", text)} if ones else set()
        cost |= {v: min(cost.get(v, 9), 2 - c[v] / (c[v] + 1) + c[first[i]] / 100) for v in put_back}
        others += [(i, v - first[i], v, n, v in put_back and v not in c) for v, n in cost.items()
                   if len(cells) < LONG or c[v] > 1 or v in put_back]
    by_change = defaultdict(list)
    for n, other in enumerate(others):
        by_change[other[1]].append((n, other))

    def ways(need, size, start=0):
        if size == 0:
            if not need:
                yield ()
        elif size == 1:
            yield from ((other,) for n, other in by_change.get(need, ()) if n >= start)
        else:
            for n in range(start, len(others)):
                yield from ((others[n], *rest) for rest in ways(need - others[n][1], size - 1, n + 1))

    best = max(total.values(), default=0)
    found = []
    for goal in total or [Decimal(0)]:
        for size in range(MOST_CHANGES + 1 if len(others) < MANY else 3):
            found += [(best - total[goal] + sum(c[3] for c in change), goal, change) for change in ways(goal - sum(first), size)
                      if len({c[0] for c in change}) == size]
    found.sort(key=lambda w: w[0])
    if not found or found[0][0] > dearest or len(found) > 1 and found[0][0] == found[1][0]:
        return None
    _, goal, change = found[0]
    total[goal] += SETTLED
    for i, _, value, *_ in change:
        cells[i][value] += SETTLED
    return sum(c[4] for c in change)


def _function(codes: Counter, near: str) -> str:
    """The department that a code names, or the one before it when the scan has lost the number."""
    for (function, _), _ in codes.most_common():
        if function in FUNCTIONS:
            return function
    for (function, _), _ in codes.most_common():
        if close := [f for f in FUNCTIONS if sum(a != b for a, b in zip(f, function)) == 1]:
            return near if near in close else close[0] if len(close) == 1 else near
    return near if codes else ""


def _tables(readings: list[list], years: list[str]) -> list[tuple[int, str, list[list[Seen]]]]:
    """(page, side, its rows in each reading) of the pages that list revenue and spending."""
    out, side = [], "revenue"
    for number, pages in enumerate(readings, 1):
        found = _table(pages[0])
        if not found:
            continue
        count, _, code = found
        read = []
        for rows in pages:
            if edges := _edges(rows, count):
                read.append(_seen(rows, count, edges))
        if not read or max(sum(bool(r.codes) + 2 * (r.kind != "line") for r in rows) for rows in read) < 3:
            continue
        if side == "expense" and code:
            break  # the salary list
        out.append((number, side, read))
        if side == "revenue" and any(r.kind != "line" for r in read[0]):
            side = "expense"
        elif 2 * sum(any(r.kind == "grand" for r in rows) for rows in read) > len(read):
            break
    return out


def _summary(readings: list[list]) -> list[Seen]:
    """What pays for the budget besides the revenue, from the summary page. Its white letters on black are often misread."""
    for number, pages in enumerate(readings, 1):
        cells = {name: [Counter() for _ in range(3)] for _, _, name, _ in SUMMARY}
        if not any(_like("DEPARTMENTAL APPROPRIATIONS", " ".join(w[2] for w in r)) for rows in pages for r in rows):
            continue
        usual = next(filter(None, (_edges(rows, 3) for rows in pages)), None)
        for rows in pages:
            if not (edges := _edges(rows, 3) or usual):
                continue
            for row in rows:
                label, amounts = _cells(row, edges)
                for pattern, _, name, _ in SUMMARY:
                    if _like(pattern.pattern, label):
                        for n, amount in amounts.items():
                            cells[name][n].update([abs(amount)] if abs(amount) >= SPECK or not amount else [])
        if any(c for columns in cells.values() for c in columns):
            return [Seen("line", Counter(), Counter(), cells[name], number, "revenue", name, code, group)
                    for _, code, name, group in SUMMARY]
    return []


def _like(printed: str, read: str) -> bool:
    """Whether a label is this one, give or take a few letters."""
    a, b = _key(printed), _key(read)
    return difflib.SequenceMatcher(None, a, b[:len(a) + 3], autojunk=False).ratio() > 0.75


def _name(names: Counter) -> str:
    """The name most readings give, or the one most like the others."""
    def likeness(name):
        return sum(difflib.SequenceMatcher(None, _key(name), _key(other), autojunk=False).ratio() for other in names)

    most = max(names.values())
    common = [n for n in names if names[n] == most]
    return max(common, key=lambda n: (likeness(n), -len(n))) if len(common) > 1 else common[0]


def _scanned(readings: list[list]) -> Scanned:
    """readings holds, for every page, its rows in each way it was read."""
    heads = [h for pages in readings if (h := _headings(pages[0]))]
    if not heads:
        return Scanned([], [], [])
    years = Counter(tuple(y[:3]) for y, _ in heads).most_common(1)[0][0]
    actual = sum(kinds[2] == "ACTUAL" for _, kinds in heads) > 3
    out = Scanned([*years[:2], "" if actual else years[2]], [], _summary(readings), any(k[0] == "PROPOSED" for _, k in heads))
    near = ""
    for number, side, read in _tables(readings, out.years):
        for r in _together(read):
            r.page, r.side, r.name = number, side, _name(r.names)
            r.function, r.object = max(r.codes, key=r.codes.get, default=("", ""))
            if side == "expense" and r.kind == "line":
                r.function = _function(r.codes, near) if not OVERLAY.match(r.name) else ""
                near = r.function or near
            out.rows.append(r)
    return out


def _pool(own: Scanned, later: list[Scanned]) -> None:
    """Counts what later books print for the same years into the cells of this one.
    They may print a budget as it was changed during the year, so what this book prints is kept too."""
    for r in own.rows + own.summary:
        r.own = [c.copy() for c in r.cells]

    def by_code(rows):
        out = []
        for block in _blocks(rows):
            functions = Counter(r.function for r in block if r.function)
            total = (block[-1].side, "total", functions.most_common(1)[0][0] if functions else "")
            out += [((r.side, r.function, r.object) if r.kind == "line" else total, r) for r in block]
        return out

    following = {}  # the department of the line after a line whose own code could not be read
    for a, b in zip(own.rows, own.rows[1:]):
        if a.kind == b.kind == "line" and a.side == "expense" and not a.codes:
            following[id(a)] = b.function
    printed = {code for code, _ in by_code(own.rows)}
    known = {r.function for other in later for r in other.rows}
    for other in later:
        theirs = dict(by_code(other.rows))
        pairs = [(n, other.years.index(y)) for n, y in enumerate(own.years) if y and y in other.years]
        for r, same in zip(own.summary, other.summary):
            for n, m in pairs:
                r.cells[n].update(same.cells[m])
        for code, r in by_code(own.rows):
            same = theirs.get(code)
            if r.kind == "line" and (not same or not _like(same.name, r.name) and (len(_key(r.name)) > 4 or not r.function)):
                anywhere = r.side == "revenue" and not same  # its code may be misread
                department = code[1] or following.get(id(r))
                near = [t for k, t in theirs.items() if t.kind == "line" and k[0] == r.side and (anywhere or k[1] == department)
                        and (r.function and not anywhere or k not in printed) and _like(t.name, r.name)]
                same = near[0] if len(near) == 1 else None
                if same and sum(same.codes.values()) >= sum(r.codes.values()) and not (anywhere and len(r.codes) == 1 and r.function in known):
                    r.function, r.object = same.function, same.object
            if same:
                if max(r.names.values()) == 1 < max(same.names.values()) and (_like(same.name, r.name) or sum(r.names.values()) > 2):
                    r.name = same.name  # every reading of this book had other specks in it
                for n, m in pairs:
                    if m < len(same.cells) and n < len(r.cells):
                        r.cells[n].update(same.cells[m])


def _blocks(rows: list[Seen]) -> list[list[Seen]]:
    """The lines of every total, with the total at their end."""
    out = [[]]
    for r in rows:
        out[-1].append(r)
        if r.kind != "line":
            out.append([])
    return [b for b in out if b]


def load_scan(readings: list[list], later: list[list[list]] = (), ones: bool = False) -> Book:
    """The book from every reading of its pages. Later books print some of the same years, which settles what was misread.
    With ones, a 4 may be a 1 that was misread, as _settle explains."""
    scanned = _scanned(readings)
    book = Book(scanned.years, scanned.proposed)
    _pool(scanned, [_scanned(other) for other in later])
    spent: Counter = Counter()  # by column, by the departments
    unpaid: Counter = Counter()  # by column, what the revenue leaves for the summary to pay
    for *lines, total in _blocks(scanned.rows):
        for column in range(len(book.years)):
            cells, own = [r.cells[column] for r in lines], [r.own[column] for r in lines]
            before = spent[column] if total.kind == "grand" else 0
            printed, pooled = (Counter({v - before: n for v, n in c.items()}) for c in (total.own[column], total.cells[column]))
            # A later book may have moved money between two lines, so this book by itself comes first if it is as good as right.
            for figures, goal, dearest in ((own, printed or pooled, 1), (cells, printed or pooled, 99), (own, printed or pooled, 99), (cells, pooled, 99)):
                if (changed := _settle(figures, goal, ones, dearest)) is not None:
                    for c, settled in [*zip(cells, figures), (total.cells[column], Counter({v + before: n for v, n in goal.items()}))]:
                        if settled:
                            c[_commonest(settled)] += 2 * SETTLED
                        else:
                            c.clear()
                    book.ones[column] += changed
                    break
            if total.kind == "total" and total.side == "expense":
                spent[column] += sum(_commonest(c) for c in cells if c)
            elif total.cells[column]:
                unpaid[column] += _commonest(total.cells[column]) * (1 if total.kind == "grand" else -1)
    for column in range(len(book.years)):
        for figures in ([r.cells[column] for r in scanned.summary], [r.own[column] for r in scanned.summary]):
            if _settle(figures, Counter([unpaid[column]])) is not None:
                for r, c in zip(scanned.summary, figures):
                    r.cells[column].update({_commonest(c): SETTLED} if c else {})
                break
    book.summary = [Row(r.page, "line", r.side, r.function, r.object, r.name, {n: _commonest(c) for n, c in enumerate(r.cells) if c}) for r in scanned.summary]
    for r in scanned.rows:
        amounts = {n: _commonest(c) for n, c in enumerate(r.cells[:3]) if c}
        if amounts or r.kind != "line":
            book.rows.append(Row(r.page, r.kind, r.side, *((r.function, r.object) if r.kind == "line" else ("", "")), r.name, amounts))
    return _inherit(book)


def _copy(path: Path, scan: Path, number: int, dpi: int, wipe_rules: bool) -> Path:
    return scan.parent / "pages" / f"{path.stem}.{number}.{dpi}{'' if wipe_rules else '-ruled'}.pdf"


def _again(path: Path, scan: Path, number: int, dpi: int, wipe_rules: bool) -> list:
    """The rows of one page of a scan, read in another way. What was read is kept beside the copy with text."""
    copy = _copy(path, scan, number, dpi, wipe_rules)
    if not copy.exists():
        copy.parent.mkdir(exist_ok=True)
        copy.write_bytes(scans._read_page((path, number - 1), dpi, wipe_rules))
    with pymupdf.open(copy) as doc:
        doc.set_metadata({"producer": scans.PRODUCER})
        return page_rows(doc[0], MOST_TILT)


def _bad_pages(budgets: list[MunicipalBudget]) -> set[int]:
    """The pages of the departments that do not add up. The grand total then fails because of them."""
    out = set()
    for b in budgets:
        failed = [t for t in b.totals if not t.matches and t.page]
        for t in failed if len(failed) == 1 else [t for t in failed if "GRAND" not in t.label.upper()]:
            out |= {t.page, *(x.page for x in t.lines)}
        if not b.totals[-1].matches and not failed:
            out.add(b.lines[-1].page)  # the summary
    return out


def _budgets(book: Book, scanned: bool = False) -> list[MunicipalBudget]:
    out = [budget(book, n) for n, y in enumerate(book.years) if y]
    for b in out:
        b.scanned = scanned
    for b in out:
        if changed := book.ones[book.years.index(b.year)]:
            b.remarks.append(f"The scan shows {changed} figure{'s' * (changed > 1)} where a 1 was read as a 4. The totals showed which.")
    if book.proposed and out:
        out[0].remarks.append('The book heads this column "Proposed", though it is the budget that the city council adopted.')
    return out


def _rows_of(path: Path) -> list:
    with pymupdf.open(path) as doc:
        return [page_rows(page, MOST_TILT) for page in doc]


def _later(path: Path, scan: Path, year: str) -> list[tuple[Path, Path]]:
    """The scans of the next two books, which print this year again."""
    place, *_ = path.name.partition("_")
    return [(p, copy) for n in (1, 2) for p in sorted(path.parent.glob(f"{place}_{int(year) + n}_adopted_*.pdf")) if (copy := scan.with_name(p.name)).exists()]


def _read_before(path: Path, scan: Path) -> list[list]:
    """A scanned book with every other reading of its pages that is already there."""
    readings = [[rows] for rows in _rows_of(scan)]
    for number, ways in enumerate(readings, 1):
        ways += [_again(path, scan, number, *way) for way in WAYS if _copy(path, scan, number, *way).exists()]
    return readings


@book_errors.checked
def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    if scan:
        readings, later = _read_before(path, scan), []
        found = _budgets(load_scan(readings), True)
        if found and _bad_pages(found[:1]):
            later = [_read_before(*book) for book in _later(path, scan, year)]
            found = _budgets(load_scan(readings, later), True)
        done = {(n, way) for n in range(1, len(readings) + 1) for way in WAYS if _copy(path, scan, n, *way).exists()}
        for ones in (False, True):
            if ones and found:
                found = _budgets(load_scan(readings, later, ones), True)
            for way in WAYS:
                bad = _bad_pages(found[:1]) | ({x.page for x in found[0].misread_codes()} if found and way == WAYS[0] else set())
                if not bad or len(bad) > MOST_PAGES_AGAIN:
                    break
                for number in bad:
                    if (number, way) not in done:
                        readings[number - 1].append(_again(path, scan, number, *way))
                        done.add((number, way))
                found = _budgets(load_scan(readings, later, ones), True)
        for b in found:
            b.looked_twice = bool(done)
    else:
        found = _budgets(load(_rows_of(path)))
    if not found:
        return None
    first, *first.earlier = found
    return first
