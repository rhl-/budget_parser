"""Yonkers prints the city's own account numbers, and gives the function once, with its accounts below it.

    Function Code                 Acct #  Account                       Actuals    Adopted    Amended   Proposed    Adopted
      1240 Chief School Admin...  B1600   Non-Instructional Salaries    416,708    520,468    520,468    528,837    528,837
                                  B2520   Materials & Supplies            9,714     16,650     16,650          -          -
    1240 Chief School Administrator Total                               426,422    537,118    537,118    528,837    528,837

Books from 2020-21 have that table for the whole district. Older ones have it only for each department.
Books before 2018-19 are scans of the table by department. Every column of every department has its own total, so
where several readings of a page differ, the figures that add up to the printed total are the right ones.
The city votes on this budget, so the district reports none to the state; the book's own grand total stands in.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations, product

from ..municipal_pdf import ROUNDING, _trailing_amounts, parse_amount
from ..school_pdf import Line, SchoolBudget

WHOLE = re.compile(r"Consolidated Expense By Activity", re.I)
DEPARTMENT = re.compile(r"Dept # ?\d+\S* ?-? ?(?P<name>.+)$")
YEARS = re.compile(r"FY ?(?:20)?(\d\d)[-.](\d\d)\b")
KINDS = re.compile(r"Actuals?|Adopted|Amended|Current|Projected|Projection|Proposed")
ACCOUNT = re.compile(r"^(?:(?P<function>[1-9]\d{3}) (?:- )?(?P<title>.+?) )?B(?P<account>\d{4})\b ?(?P<name>.*)$")
TOTAL = re.compile(r"\btotal$", re.I)
ALL_FUNDS = "It counts money from grants too, so it is larger than the general fund, which is what the state's spending reports cover."

# The state's code for what the city's account buys; the longest beginning that fits counts.
OBJECTS = {"10": "100", "12": "120", "13": "130", "15": "150", "159": "140", "16": "160", "17": "160",
           "20": "200", "2044": "400", "23": "400", "2309": "600", "252": "450", "253": "460", "254": "460",
           "2550": "471", "2551": "471", "2552": "471", "256": "472", "257": "473", "258": "480", "259": "490",
           "26": "600", "27": "700", "28": "800", "295": "930", "296": "950", "297": "960"}
# The state's function where the city's number is its own, or, like 2870, means something else to the state.
FUNCTIONS = {"1622": "1621", "1625": "1621", "1672": "1670", "1675": "1670", "1681": "1680", "1951": "1950", "2021": "2020",
             "2019": "2020", "2027": "2010", "2116": "2110", "2117": "2110", "2118": "2110", "2119": "2110", "2122": "2110", "2130": "2110", "2131": "2110", "2132": "2110", "2133": "2110",
             "2134": "2110", "2135": "2110", "2140": "2110", "2141": "2110",
             "2150": "2110", "2180": "2259", "2181": "2259", "2183": "2110", "2184": "2110", "2251": "2250", "2252": "2250",
             "2281": "2620", "2331": "2330", "2340": "2330", "2510": "2110", "2618": "2610", "2631": "2630", "2635": "2630", "2705": "2805",
             "2830": "2815", "2870": "2820", "2880": "2825", "2900": "2855", "5511": "5510", "5512": "5510", "5513": "5510",
             "5514": "5510", "5541": "5540", "5542": "5540", "5551": "5550", "9080": "9089", "9720": "9710", "9750": "9788", "9792": "9785",
             "9903": "9901", "9904": "9901", "9907": "9789"}


@dataclass
class Row:
    page: int
    row: int
    function: str  # the city's number
    account: str
    name: str
    amounts: dict[tuple[str, str], Decimal]  # by year and column: ("2025-26", "adopted")


@dataclass
class Book:
    rows: list[Row] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)  # by the state's function
    totals: list[tuple[str, dict, list[Row]]] = field(default_factory=list)  # a printed total and the rows it adds up
    grand: dict = field(default_factory=dict)
    unread: list[int] = field(default_factory=list)  # pages of a scan with lines that no printed total proves

    def budget(self, year: str, kind: str = "adopted") -> SchoolBudget:
        column = year, kind
        out = Budget(year, names=self.names, stated=self.grand.get(column), remarks=[ALL_FUNDS])
        for x in self.rows:
            if column in x.amounts:
                out.lines.append(Line(x.page, FUNCTIONS.get(x.function, x.function), object_code(x.account), "", x.name,
                                      x.amounts[column], f"{x.function} B{x.account}", x.row))
        for name, printed, rows in self.totals:
            added = sum((x.amounts.get(column, Decimal(0)) for x in rows), Decimal(0))
            if abs(added - printed.get(column, Decimal(0))) > _rounding(len(rows)):
                out.misses.append(f"{name}: lines add up to {added:,.0f}, printed as {printed.get(column, 0):,.0f}")
        out.misses += [f"page {n} could not be read" for n in self.unread]
        return out


@dataclass
class Budget(SchoolBudget):
    misses: list[str] = field(default_factory=list)

    def notes(self) -> list[str]:
        return super().notes() + self.misses


def _rounding(lines: int) -> float:
    """How far a printed total may be from its lines, when every line is rounded to a dollar."""
    return max(ROUNDING, lines / 2)


def object_code(account: str) -> str:
    return next((OBJECTS[account[:n]] for n in (4, 3, 2) if account[:n] in OBJECTS), "")


def _columns(page) -> tuple[int, list[tuple[float, tuple[str, str]]]]:
    """(the first row below the headings, [(right edge of the heading, (year, kind))])."""
    years = []
    for i, row in enumerate(page):
        years += YEARS.findall(" ".join(w[2] for w in row))
        kinds = [w for w in row if KINDS.fullmatch(w[2])]
        if len(kinds) >= 4 and len(kinds) == len(years):
            return i + 1, [(x1, (f"20{a}-{b}", "actual" if t.startswith("Actual") else t.lower())) for (_, x1, t), (a, b) in zip(kinds, years)]
    return 0, []


def _cells(row, columns) -> tuple[str, dict]:
    """The label of a row, and its amounts, each under the nearest heading; a blank column has none."""
    start = columns[0][0] - 45
    cells = [w for w in row if w[1] > start and parse_amount(w[2]) is not None]
    label = " ".join(w[2] for w in row if w not in cells)
    return label, {min(columns, key=lambda c: abs(c[0] - x1))[1]: parse_amount(t) for _, x1, t in cells}


def load(pages) -> Book:
    book = Book()
    whole = any(WHOLE.search(" ".join(w[2] for r in p[:4] for w in r)) for p in pages)
    function = title = ""
    waiting: list[Row] = []  # rows whose total is still to come
    for number, page in enumerate(pages, 1):
        text = [" ".join(w[2] for w in r) for r in page]
        first, columns = _columns(page)
        if not columns:
            continue
        head = text[:first]
        department = next((m["name"] for t in head if (m := DEPARTMENT.search(t))), "")
        table = any(WHOLE.search(t) for t in head) if whole else department and any("Account Description" in t for t in head)
        for i, row in enumerate(page[first:], first) if table or not whole else ():
            label, amounts = _cells(row, columns)
            if label.casefold() == "grand total":
                book.grand = book.grand or amounts
            elif not table:
                continue
            elif TOTAL.search(label):
                book.totals.append((label if whole else department, amounts, waiting))
                waiting = []
            elif found := ACCOUNT.match(label):
                if found["function"]:
                    function, title = found["function"], found["title"]
                    state = FUNCTIONS.get(function, function)
                    if state == function:
                        book.names[state] = title
                    book.names.setdefault(state, title)
                about = ", ".join(t for t in (title if function in FUNCTIONS else "", department) if t)
                name = found["name"] or title  # one book leaves the name of a transfer blank
                line = Row(number, i, function, found["account"], f"{name} ({about})" if about and name != about else name, amounts)
                waiting.append(line)
                if any(amounts.values()):
                    book.rows.append(line)
    if waiting:
        book.totals.append(("the lines after the last total", {}, waiting))
    return book


# Scanned books

SCANNED_ACCOUNT = re.compile(r"^(?P<before>.*\s)?\W*[BE86]?(?P<account>[\dSOosil$]{4,5})(?=[\s_~=-])(?:[^\w(]|_)*s?(?=[A-Za-z(])(?P<name>.+)$")
SCANNED_FUNCTION = re.compile(r"(?:.*[\W_])?(?!5\d{3} ?-)(?P<function>[1-9]\d{3})(?:\.?0)?[\W_]+(?:[a-z][\W_]+)?(?P<title>[A-Za-z].*)$")  # "5505 - P. S. 5" is a school
SCANNED_TOTAL = re.compile(r"\W*\bTota\S(?!.*\w{4})")
DEPARTMENT_LINE = re.compile(r"^\W*(?:(?:BOE|COY) )?[05]\d{3}s? ?- ?\D+$")  # some totals are printed without the word
HEADINGS = {"staff": re.compile(r"Full Time Equiv|TABLE OF CONTENTS|SECTION I"), "details": re.compile(r"Expense.? Details?\b"),
            "accounts": re.compile(r"Expenses? By Account", re.I), "departments": re.compile(r"Expenses? By Department", re.I)}
MISREAD = str.maketrans("SsOoil$", "5500115")
COLUMNS = 6


@dataclass
class Seen:
    """One row of a scanned page: in one reading at first, then as all readings together have it."""
    row: int
    kind: str  # line or total
    function: Counter
    title: Counter
    account: Counter
    name: Counter
    cells: list[Counter]


def _mend(page) -> list:
    """These pages have no dollar signs, so what looks like one is a 5, and so is an S inside a figure. A word has no 5."""
    return [[(x0, x1, re.sub("[$S§]", "5", t) if re.fullmatch(r"\(?[\d$S§]{1,3}(,[\d$S§]{3})+\)?", t) else re.sub("5(?=[a-z]{2})", "S", t)) for x0, x1, t in row] for row in page]


def _parts(page) -> dict[str, list]:
    """A page by the headings on it: a small department has its staff and its spending on one page."""
    parts, kind = defaultdict(list), ""
    for row in page:
        text = " ".join(w[2] for w in row)
        kind = next((k for k, heading in HEADINGS.items() if heading.search(text)), kind)
        parts[kind].append(row)
    return parts


def _edges(page) -> list[float]:
    """The right edge of each column, from the rows that have all their amounts, or [] when no row has."""
    full = [[x for x, _ in cells] for row in page if len(cells := [c for c in _trailing_amounts(row)[1] if abs(c[1]) >= 100]) == COLUMNS]
    return _middles(full)


def _middles(rows: list[list[float]]) -> list[float]:
    return [sorted(column)[len(column) // 2] for column in zip(*rows)]


def _scanned_rows(rows, edges: list[float]) -> list[Seen]:
    """The rows of one reading of a page."""
    out = []
    for i, row in enumerate(rows):
        label = " ".join(t for _, x1, t in row if x1 < edges[0] - 20)
        cells = [(x1, v) for _, x1, t in row if x1 >= edges[0] - 20 and (v := parse_amount(t)) is not None]
        found, total = SCANNED_ACCOUNT.match(label), SCANNED_TOTAL.search(label)
        if not total and re.match(DEPARTMENT_LINE, label):
            total = re.search("$", label)
        if not cells or not (found or total):
            continue
        amounts = [Counter() for _ in edges]
        for x, v in cells:
            nearest = min(range(COLUMNS), key=lambda n: abs(edges[n] - x))
            if abs(edges[nearest] - x) < 20 and (v or not amounts[nearest]):
                amounts[nearest] = Counter([v])
        amounts = [a or Counter([Decimal(0)]) for a in amounts]
        if total:
            out.append(Seen(i, "total", Counter(), Counter(), Counter(), Counter([label[:total.start()]]), amounts))
            continue
        before = (found["before"] or "").strip()
        function = SCANNED_FUNCTION.match(before)
        title = function["title"] if function else before if len(_key(before)) > 5 else ""  # its number can be missing
        account = found["account"].translate(MISREAD)
        account = account[0] + account[-3:]  # "1S500", where a reading has the 5 twice
        if account[0] not in "12":  # every account that is spent from starts with these
            account = "1" + account[1:]
        out.append(Seen(i, "line", Counter([function["function"]] if function else []), Counter([title.strip("‘ ")] if title else []),
                        Counter([account]), Counter([found["name"].strip("‘ ")]), amounts))
    return out


def _together(readings: list[list[Seen]]) -> list[Seen]:
    """Every reading of a page counted into the fullest one."""
    def keys(rows):
        return [(_key(r.name.most_common(1)[0][0])[:16], _key("".join(r.title))[:14], r.kind) for r in rows]

    base = max(readings, key=len)
    for other in readings:
        if other is base:
            continue
        for kind, a, b, c, d in difflib.SequenceMatcher(None, keys(base), keys(other), autojunk=False).get_opcodes():
            if kind == "equal" or b - a == d - c:
                for mine, theirs in zip(base[a:b], other[c:d]):
                    if mine.kind == theirs.kind:
                        for one, two in ((mine.function, theirs.function), (mine.title, theirs.title), (mine.account, theirs.account),
                                         (mine.name, theirs.name), *zip(mine.cells, theirs.cells)):
                            one.update(two)
    return base


def _settle(cells: list[Counter], total: Counter) -> tuple[list[Decimal], Decimal]:
    """The figures of one column that add up to its total: the most common ones, with as few others as possible."""
    first = [c.most_common(1)[0][0] for c in cells]
    others = [(i, v - first[i], v) for i, c in enumerate(cells) for v in c if v != first[i]]
    for goal, _ in total.most_common():
        short = goal - sum(first)
        if abs(short) <= _rounding(len(cells)):
            return first, goal
        for changes in (n for size in range(1, 4) for n in combinations(others, size)):
            if abs(short - sum(c[1] for c in changes)) <= ROUNDING and len({c[0] for c in changes}) == len(changes):
                fixed = dict((i, v) for i, _, v in changes)
                return [fixed.get(i, v) for i, v in enumerate(first)], goal
    return first, total.most_common(1)[0][0]


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _usual(pairs: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """The code that each name nearly always has in the book, for the rows where it was misread."""
    codes = defaultdict(Counter)
    for name, code in pairs:
        codes[_key(name)][code] += 1
    out = {}
    for name, code in pairs:
        best, times = codes[_key(name)].most_common(1)[0]
        out[name, code] = best if times >= 5 * codes[_key(name)][code] else code
    return out


def _known(name: str, account: str, listed: dict[str, str]) -> str:
    """The account as the book's own list of accounts has it, when the name or else the number is on that list."""
    if exact := listed.get(_key(name)):
        return exact
    if account in listed.values():
        return account
    near = difflib.get_close_matches(_key(name), listed, 1, 0.8)
    return listed[near[0]] if near else account


def _known_function(function: str) -> str:
    """A number of a kind the city does not have turns into one it has when the digits a scan mixes up are changed back."""
    known = {*FUNCTIONS, *FUNCTIONS.values()}
    if function[:2] not in {f[:2] for f in known}:
        for wrong, right in (("4", "1"), ("8", "5")):
            if (likely := function.replace(wrong, right)) in known:
                return likely
    return function


def _name_functions(found: list[tuple[Row, str, str]]) -> None:
    """Give every row its function: the number printed with it, or the one that its title nearly always has, or that of the row above."""
    usual = _usual([(title, x.function) for x, title, _ in found if x.function])
    codes = Counter(usual[title, x.function] for x, title, _ in found if x.function)
    common = {_key(title): code for (title, _), code in usual.items() if codes[code] > 5}
    function = ""
    for x, title, _ in found:
        code = usual.get((title, x.function), "")
        if title and codes[code] <= 2:
            near = difflib.get_close_matches(_key(title), common, 1, 0.85)
            code = common[near[0]] if near else code
        function = _known_function(code) if code else function
        x.function = function


def _cross(departments: list, accounts: list, column) -> None:
    """Mend figures that every reading has wrong: a department and an account that miss their totals by the same amount
    meet in the row to blame. Where they meet in several rows, it is the one that came out blank or is a single digit away."""
    def misses(totals):
        return [(rows, short) for _, printed, rows in totals
                if abs(short := printed[column] - sum(x.amounts[column] for x in rows)) > _rounding(len(rows))]

    for across, short in misses(departments):
        for down, same in misses(accounts):
            if abs(short - same) > _rounding(len(across) + len(down)):
                continue
            both = [x for x in across if any(x is y for y in down)]
            near = [x for x in both if not x.amounts[column] or _one_digit(x.amounts[column], x.amounts[column] + short)] or both
            if len(near) == 1:
                near[0].amounts[column] += short
                break


def _one_digit(a, b) -> bool:
    """Whether the figures differ in one digit, give or take the dollar or two that rounding adds."""
    def differ(x, y):
        x, y = str(x), str(y)
        return len(x) == len(y) and sum(p != q for p, q in zip(x, y)) <= 1 or x.endswith(y) or y.endswith(x)

    return any(differ(a, b + n) for n in range(-3, 4))


def load_scan(readings, year: str) -> Book:
    last, spent = _year_before(year), _year_before(_year_before(year))
    columns = [(spent, "actual"), (last, "adopted"), (last, "amended"), (last, "projected"), (year, "proposed"), (year, "adopted")]
    book, found, by_account = Book(), [], defaultdict(list)
    department: list[Row] = []
    listed: dict[str, str] = {}  # the accounts by name
    readings = [[_mend(page) for page in reading] for reading in readings]
    usual = [_middles([e for page in reading if (e := _edges(page))]) for reading in readings]  # for pages with a blank column
    for number, pages in enumerate(zip(*readings), 1):
        parts = [_parts(page) for page in pages]
        kind = next((k for k in ("details", "accounts", "departments") if sum(k in p for p in parts) * 2 > len(parts)), None)
        if not kind:
            continue
        if not (read := [r for p, edges in zip(parts, usual) if (r := _scanned_rows(p[kind], _edges(p[kind]) or edges))]):
            book.unread += [number] if kind == "details" and max(len(p[kind]) for p in parts) > 5 else []  # not a divider
            continue
        rows = _together(read)
        if kind == "departments":
            if grand := [r for r in rows if r.kind == "total" and re.search("Grand", str(r.name))]:
                book.grand = {c: v.most_common(1)[0][0] for c, v in zip(columns, grand[-1].cells)}
        elif kind == "accounts":
            for r in rows:
                if r.kind == "line":
                    account = r.account.most_common(1)[0][0]
                    listed.setdefault(_key(r.name.most_common(1)[0][0]), account)
                    by_account[account].append(r.cells)  # the city's own departments have a table of their own
        else:
            waiting: list[Seen] = []
            for r in rows:
                if r.kind == "line":
                    waiting.append(r)
                    continue
                if not department and not waiting and re.search("Grand|Budget", r.name.most_common(1)[0][0]):  # adds up departments
                    if "Grand" in r.name.most_common(1)[0][0]:
                        book.grand = {c: v.most_common(1)[0][0] for c, v in zip(columns, r.cells)}
                    continue
                settled = [_settle([w.cells[n] for w in waiting], r.cells[n]) for n in range(COLUMNS)]
                name = re.sub(r"^\W*(?:(?:BOE|COY) )?\W*\w{4,5}\W+", "", r.name.most_common(1)[0][0])
                for i, w in enumerate(waiting):
                    function, title = (max(c, key=c.get, default="") for c in (w.function, w.title))
                    line = Row(number, w.row, function, w.account.most_common(1)[0][0], w.name.most_common(1)[0][0],
                               {c: settled[n][0][i] for n, c in enumerate(columns)})
                    found.append((line, title, name))
                    department.append(line)
                book.totals.append((name, {c: settled[n][1] for n, c in enumerate(columns)}, department))
                department, waiting = [], []
            if waiting:
                book.unread.append(number)
    accounts = _usual([(x.name, x.account) for x, _, _ in found])
    _name_functions(found)
    titles, names = defaultdict(Counter), defaultdict(Counter)
    for x, title, _ in found:
        x.account = _known(x.name, accounts[x.name, x.account], listed)
        titles[x.function].update([title] if title else [])
        names[x.account][x.name] += 1
    for x, _, name in found:
        title, state = max(titles[x.function], key=titles[x.function].get, default=""), FUNCTIONS.get(x.function, x.function)
        if state == x.function:
            book.names[state] = title
        book.names.setdefault(state, title)
        x.name = f"{names[x.account].most_common(1)[0][0]} ({', '.join(t for t in (title if x.function in FUNCTIONS else '', name) if t)})"
    checks = []
    for account, tables in by_account.items():
        rows = [x for x, _, _ in found if x.account == account]
        checks.append((f"account {account}", {c: _nearest([t[n] for t in tables], sum(x.amounts[c] for x in rows)) for n, c in enumerate(columns)}, rows))
    for column in columns:
        _cross(book.totals, checks, column)
    book.totals += checks
    book.rows = [x for x, _, _ in found if any(x.amounts.values())]
    return book


def _nearest(seen: list[Counter], amount) -> Decimal:
    """What the readings of a printed total, or of the parts it is printed in, come nearest to."""
    return min((sum(parts) for parts in product(*seen)), key=lambda v: abs(v - amount))


def _year_before(year: str) -> str:
    return f"{int(year[:4]) - 1}-{year[2:4]}"


def _load(readings, year: str) -> Book:
    book = load(readings[0]) if len(readings) == 1 else Book()
    return book if book.rows else load_scan(readings, year)


def read(readings, year: str) -> dict[str, SchoolBudget]:
    book = _load(readings, year)
    return {y: book.budget(y) for y in (year, _year_before(year)) if (y, "adopted") in book.grand}


def actuals(readings, year: str) -> dict[str, SchoolBudget]:
    spent = _year_before(_year_before(year))
    return {spent: _load(readings, year).budget(spent, "actual")}
