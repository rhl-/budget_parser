"""Read scanned budget books that print, for every account, what changes from this year's budget to the next.

    ACCOUNT      DESCRIPTION         ...  BUDGET     EXPENDED   PROPOSED   INCREASE   % INC
                                          2025-2026  2025-2026  2026-2027  (DECREASE)
    A 1010.434   NYSSBA DUES         ...  13,500.00  13,500.00  13,770.00  270.00     2.00%

That makes each row prove itself: this year's budget plus the change is the next budget. A scan is read in
several ways, and where the readings differ, the figures that fit together are the right ones.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations, zip_longest

from .five_columns import _align
from .municipal_pdf import _trailing_amounts
from .school_pdf import Line, SchoolBudget

ROUNDING = 1  # books that print whole dollars round each figure
CODE = re.compile(r"^\W*[A4]?[ .]{0,2}(?P<function>[1-9S$]\d{3})(?:\s?[-.,]\s?)?(?P<object>\d{3})(?P<rest>(?:[-.]{1,2}\w+)*)[._]?\s+(?P<name>.*)$")
GROUP = re.compile(r"^\W*(?P<function>[1-9]\d{3})[ .]+(?P<name>[A-Z].*)$")
FIGURE = re.compile(r"-?\(?\d[\d,.]*\)?")
SMUDGE = re.compile(r"[A-Za-z]{1,2}\)?")
RATE_ROUNDING = Decimal("0.00006")  # percentages are printed to a hundredth
MISREAD_DIGITS = 2  # of an account, for a row whose amount is right
MOST_COLUMNS = 11
LEFT_OUT = 1000  # rows that only some readings have are numbered from here


@dataclass
class Row:
    page: int
    row: int
    code: str  # function.object, with the building after it
    name: str
    before: Decimal
    after: Decimal
    proven: bool  # the change printed beside them fits
    others: dict[int, Decimal] = field(default_factory=dict)  # every column as most readings have it


@dataclass
class Book:
    lines: list[Row] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    unread: list[tuple[int, str]] = field(default_factory=list)

    def _year(self, year: str, amount) -> SchoolBudget:
        out = SchoolBudget(year, names=self.names)
        for x in self.lines:
            function = x.code[:4]
            out.lines.append(Line(x.page, function, x.code[5:8], self.names.get(function, ""), x.name, amount(x), x.code, x.row))
        return out

    def budget(self, year: str, after: bool) -> SchoolBudget:
        """The next budget, or this year's."""
        return self._year(year, lambda x: x.after if after else x.before)

    def column(self, year: str, number: int) -> SchoolBudget:
        """Another column of the table, counted from the left. It has only the vote of the readings behind it."""
        return self._year(year, lambda x: x.others.get(number, Decimal(0)))


def _rows(page, fewest: int = 5) -> list:
    """[row on the page, label, {right edge: amount}] for the rows with figures."""
    out = []
    for i, row in enumerate(page):
        row = [(x0, x1, t) for x0, x1, t in row if not re.fullmatch(r"\W+", t) or t == "-"]
        row = [w for w in row if not w[2].endswith("%")]
        row = [w for k, w in enumerate(row) if not (0 < k < len(row) - 1 and len(w[2]) <= 3 and not FIGURE.fullmatch(w[2]) and FIGURE.fullmatch(row[k - 1][2]) and FIGURE.fullmatch(row[k + 1][2]))]
        while row and SMUDGE.fullmatch(row[-1][2]):
            row.pop()  # a lone 0 at the end of a row that came out as "a" or "rt)"
        words, amounts = _trailing_amounts([(x0, x1, _mend(t)) for x0, x1, t in row])
        cells = dict(amounts)
        if not words and out and cells and min(cells) > max(out[-1][2], default=0) + 9:
            out[-1][2].update(cells)  # on a warped page the right half of a row stands a little lower
        elif words and amounts:
            out.append([i, " ".join(w[2] for w in words), cells])
    return [r for r in out if len(r[2]) >= fewest]


def _mend(text: str) -> str:
    """Commas and points are the same speck in a small scan: "55,000,00" and "3,000,00" end in cents."""
    text = text.lstrip("—_~") or text
    return re.sub(r"(?<=\d)[,.](\d\d)(\)?)$", r".\1\2", text)


def _placed(cells: dict[float, Decimal], edges: list[float]) -> dict[int, Decimal]:
    """The amounts of a row by column. One that stands a little off counts where the row has no other for that column."""
    out, off = {}, []
    for x, v in cells.items():
        column = min(range(len(edges)), key=lambda k: abs(edges[k] - x))
        if abs(edges[column] - x) < 9:
            out[column] = v
        elif abs(edges[column] - x) < 18:
            off.append((column, v))
    for column, v in off:
        out.setdefault(column, v)
    return out


def _rates(row) -> list[Decimal]:
    """The percentage at the end of a row."""
    m = re.fullmatch(r"\(?(-?\d{1,3})[.,]?(\d\d)%\)?", row[-1][2]) if row else None
    return [Decimal(f"{m[1]}.{m[2]}")] if m else []


def _columns(tables: list) -> list[float]:
    """The right edges of a page's columns, from all of its readings."""
    edges = sorted(x for t in tables for _, _, cells in t for x in cells)
    groups: list[list[float]] = []
    for x in edges:
        groups[-1].append(x) if groups and x - groups[-1][-1] < 9 else groups.append([x])
    groups = sorted(sorted(groups, key=len)[-MOST_COLUMNS:])
    most = max(map(len, groups), default=0)
    return [sorted(g)[len(g) // 2] for g in groups if len(g) > most / 4]


def _find_change(rows: list[dict[int, Counter]], columns: int) -> tuple[int, int, int] | None:
    """The three columns (this budget, the next, the change) that fit together in the most rows."""
    fits = Counter()
    for cells in rows:
        first = {c: next(iter(cells[c]), None) for c in cells}
        for a in range(columns - 2):
            for b in range(a + 1, columns - 1):
                if first.get(a) and first.get(b) and first.get(b + 1) and first[a] != first[b] and abs(abs(first[b] - first[a]) - abs(first[b + 1])) <= ROUNDING:
                    fits[a, b, b + 1] += 1
    return fits.most_common(1)[0][0] if fits else None


def _settle(cells: dict[int, Counter], a: int, b: int, c: int) -> tuple[Decimal, Decimal, bool] | None:
    """The best-supported pair of budgets, preferring pairs that the printed change confirms."""
    return next(iter(_pairs(cells, a, b, c)), None)


def _pairs(cells: dict[int, Counter], a: int, b: int, c: int) -> list[tuple[Decimal, Decimal, bool]]:
    """Every pair of budgets the readings allow, the best supported first."""
    options = []
    for before, n in cells.get(a, {}).items():
        for after, m in cells.get(b, {}).items():
            # A decrease is printed in red brackets, which a scan can lose.
            k = max((k for v, k in cells.get(c, {}).items() if abs(abs(after - before) - abs(v)) <= ROUNDING), default=0)
            options.append(((k > 0), n + m + k, before, after))
    if not options and cells.get(a) and cells.get(c):
        # The next budget itself is unreadable, but the row prints what it adds to this year's.
        before, change = cells[a].most_common(1)[0][0], cells[c].most_common(1)[0][0]
        return [(before, before + change, True)]
    if not options and cells.get(b) and cells.get(c):
        after, change = cells[b].most_common(1)[0][0], cells[c].most_common(1)[0][0]
        return [(after - change, after, True)]
    return [(before, after, proven) for proven, _, before, after in sorted(options, reverse=True)]


def _ones_as_fours(printed, reading) -> bool:
    """Whether a scan of `printed` can come out as `reading`: small bold 1s are easily taken for 4s."""
    a, b = str(printed), str(reading)
    return len(a) == len(b) and all(x == y or (x, y) == ("1", "4") for x, y in zip(a, b))


def _fits_rate(before: Decimal, after: Decimal, rates: Counter) -> bool:
    """Whether a real change from one budget to the next is the percentage printed on the row, whose sign a scan can lose."""
    return bool(rates) and before > 0 and after != before and abs(abs(after - before) / before * 100 - abs(rates.most_common(1)[0][0])) < Decimal("0.006")


def _one_digit_off(a: Decimal, b: Decimal) -> bool:
    a, b = str(a), str(b)
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def _mended(readings) -> list[Decimal]:
    """Every amount that differs from a reading in one digit."""
    texts = [str(v) for v in readings]
    return [Decimal(t[:i] + d + t[i + 1:]) for t in texts for i in range(len(t)) if t[i].isdigit() for d in "0123456789" if d != t[i]]


def _with_known(cells: dict[int, Counter], change: tuple, side: int, known: Decimal, rates: Counter) -> tuple[Decimal, Decimal, bool] | None:
    """The pair of budgets when a neighbouring book has settled one of them (`side` 0 is this year's, 1 the next).

    A figure that no reading of this book has counts only if the printed change confirms it, or if a reading
    differs from it by nothing but a 4 for a 1.
    """
    own = _settle(cells, *change)
    if own and own[2] and _fits_rate(own[0], own[1], rates):
        return own  # the row's own figures, change and percentage all agree
    read = any(_ones_as_fours(known, v) for v in cells.get(change[side], {}))
    pairs = _pairs({**cells, change[side]: Counter({known: 1})}, *change)
    if pairs and pairs[0][2]:
        return pairs[0]
    if read and cells.get(change[2]) and cells[change[2]].most_common(1)[0][0] == 0:
        return known, known, True  # printed as unchanged, so the other year's figure is the same
    if rates:
        for v in cells.get(change[2], {}):
            for increase in (v, -v):
                this, following = (known, known + increase) if side == 0 else (known - increase, known)
                if _fits_rate(this, following, rates):
                    return this, following, True
    # The percentage printed on the row can also tell which digit of the other year's figure was misread.
    if read and rates:
        rate = 1 + rates.most_common(1)[0][0] / 100
        if rate > 0:
            target = known * rate if side == 0 else known / rate
            near = [v for v in cells.get(change[1 - side], {}) if abs(v - target) <= target * RATE_ROUNDING]
            mended = near or [m for m in _mended(cells.get(change[1 - side], {})) if abs(m - target) <= target * RATE_ROUNDING]
            if len(set(mended)) == 1:
                return (known, mended[0], True) if side == 0 else (mended[0], known, True)
    readings, changes = cells.get(change[1 - side], Counter()), cells.get(change[2], {})
    if read and any(_ones_as_fours(abs(x - known), abs(v)) for x, _ in readings.most_common(1) for v in changes):
        return pairs[0]  # the change fits but for a 4 read for a 1
    others = {known + sign * v for v in changes for sign in (1, -1)} if read else ()
    others = [v for v in others if any(_one_digit_off(v, x) for x in readings)]
    if rates:
        others = [v for v in others if _fits_rate(*((known, v) if side == 0 else (v, known)), rates)]
    if len(others) == 1:
        return (known, others[0], True) if side == 0 else (others[0], known, True)
    return pairs[0] if read and pairs else None


def _known_account(code: str, cells: dict[int, Counter], column: int, known: dict[str, Decimal], free: set[str]) -> str:
    """The account a neighbouring book has for this row, where the code of the row itself was misread.

    That is the only account not found on any row (`free`) with the row's amount and nearly its code.
    """
    amounts = cells.get(column, {})
    if known.get(code) in amounts:
        return code
    alike = sorted((_apart(c, code), c) for c in free if known[c] and any(_ones_as_fours(known[c], v) for v in amounts))
    if not alike or alike[0][0] > MISREAD_DIGITS or (len(alike) > 1 and alike[1][0] == alike[0][0]):
        return code
    return alike[0][1]


def _apart(a: str, b: str) -> int:
    """How many characters two accounts differ in; one with the same object and building may be in any function."""
    if a[4:] == b[4:]:
        return min(MISREAD_DIGITS, sum(x != y for x, y in zip(a, b)))
    return sum(x != y for x, y in zip_longest(a, b))


def _fit_totals(book: Book, choices: list[list], totals: dict[str, list]) -> None:
    """Where a function's lines miss its printed total, use the one other reading of a line (or of two) that meets it.

    A scan that takes 1,500 for 4,500 in both years leaves the change at nil, so only the total shows it.
    """
    for function, printed in totals.items():
        lines = [i for i, x in enumerate(book.lines) if x.code[:4] == function]
        sums = sum(book.lines[i].before for i in lines), sum(book.lines[i].after for i in lines)
        if not lines or any(_near(sums, total) for total in printed):
            continue
        swaps = [((i, pair),) for i in lines for pair in choices[i][1:] if pair[2] or not book.lines[i].proven]
        for tries in (swaps, [a + b for a, b in combinations(swaps, 2) if a[0][0] != b[0][0]]):
            fitting = []
            for swap in tries:
                now = tuple(s + sum(pair[k] - (book.lines[i].before, book.lines[i].after)[k] for i, pair in swap) for k, s in enumerate(sums))
                if any(_near(now, total) for total in printed):
                    fitting.append(swap)
            if len(fitting) == 1:
                for i, (before, after, proven) in fitting[0]:
                    book.lines[i].before, book.lines[i].after, book.lines[i].proven = before, after, proven
            if fitting:
                break


def _near(a: tuple, b: tuple) -> bool:
    return all(abs(x - y) <= ROUNDING for x, y in zip(a, b))


def _mend_functions(book: Book, sure: set[str]) -> None:
    """Accounts are printed in order, so one between two of the same function belongs to it too, unless another book has it."""
    for last, x, following in zip(book.lines, book.lines[1:], book.lines[2:]):
        if x.row < LEFT_OUT and x.code not in sure and last.code[:4] == following.code[:4] != x.code[:4]:
            x.code = last.code[:4] + x.code[4:]


def is_change_book(pages) -> bool:
    """Whether at least five pages have rows of accounts whose budget and change add up to the next budget."""
    found = 0
    for page in pages:
        rows = [r for r in _rows(page) if CODE.match(r[1])]
        if len(rows) >= 5 and (edges := _columns([rows])):
            cells = [{min(range(len(edges)), key=lambda k: abs(edges[k] - x)): Counter([v]) for x, v in r[2].items()} for r in rows]
            found += _find_change(cells, len(edges)) is not None
    return found >= 5


def _another(base: list, row: list) -> bool:
    """Whether a row matched to one of the fullest reading is plainly another: a total beside an account, or a far account."""
    a, b = _code(base[1]), _code(row[1])
    if a and b:
        apart = sum(x != y for x, y in zip_longest(a, b))
        return apart > 3 or (apart > 0 and not _same_amounts(list(base[2].values()), list(row[2].values())))
    return bool((a or b) and (GROUP.match(row[1]) or GROUP.match(base[1])))


def _same_amounts(a: list, b: list) -> bool:
    """Whether two rows of figures can be readings of the same one: nearly half of the larger figures are in both."""
    if max(a, default=0) < 100 or max(b, default=0) < 100:
        return a == b
    a, b = ({v for v in amounts if v >= 100} for amounts in (a, b))
    alike = sum(any(x == y or _ones_as_fours(x, y) or _ones_as_fours(y, x) for y in b) for x in a)
    return alike >= 0.4 * min(len(a), len(b))


def _left_out(voted: list, spare: list) -> list:
    """Rows with an account that the fullest reading of a page has lost, and at least two others have.

    `voted` has the account and amounts of the rows already there, `spare` the rows of other readings that match none
    of them. A row there already, but with a digit of its account misread, has the same amounts.
    """
    have = {code for code, _ in voted}
    found: dict[str, list] = {}
    for row in spare:
        code, amounts = _code(row[1]), list(row[2].values())
        if not code or code in have:
            continue
        filled = sum(v != 0 for v in amounts)
        if any(_apart(code, other) <= MISREAD_DIGITS and _same_amounts(amounts, there) and (filled >= 3 or code[4:] == other[4:]) for other, there in voted if other):
            continue
        found.setdefault(code, []).append(row)
    return [[LEFT_OUT + n, rows] for n, rows in enumerate(r for r in found.values() if len(r) > 1)]


def _code(text: str) -> str:
    m = CODE.match(text)
    return m["function"].replace("S", "5").replace("$", "5") + "." + m["object"] + m["rest"] if m else ""


def _voted(label: Counter) -> str:
    """The account that most readings of a row give it."""
    codes = Counter()
    for text, n in label.items():
        if c := _code(text):
            codes[c] += n
    return codes.most_common(1)[0][0] if codes else ""


def read(readings: list, fewest: int = 5, before: dict[str, Decimal] | None = None, after: dict[str, Decimal] | None = None) -> Book:
    """The accounts of a book; `fewest` is how many figures a row has at least, and how many rows a page of them (five at most).

    `before` and `after` are this year's or the next budget by account, where a neighbouring book has settled them:
    with one of the two certain, the printed change tells which reading of the other is right.
    """
    book = Book()
    pages = []
    heads: dict[str, Counter] = {}  # what the total of each function calls it, in every reading
    choices: list[list] = []  # for each line, every pair of budgets its readings allow
    totals: dict[str, list] = {}  # the pairs of budgets printed as each function's total
    for number, versions in enumerate(zip(*readings), 1):
        tables = [_rows(rows, fewest) for rows in versions]
        base = max(tables, key=lambda t: sum(bool(CODE.match(r[1])) for r in t))
        if sum(bool(CODE.match(r[1])) for r in base) < min(fewest, 5):
            continue
        edges = _columns(tables)
        labels = [Counter() for _ in base]
        votes: list[dict[int, Counter]] = [{} for _ in base]
        rates = [Counter() for _ in base]  # the percentages printed at the end of the rows
        spare = []
        for table, rows in zip(tables, versions):
            for _, label, _ in table:
                if (m := GROUP.match(label)) and not _code(label):
                    heads.setdefault(m["function"], Counter())[m["name"]] += 1
            pairs = [(i, j) for i, j in _align(base, table) if not _another(base[i], table[j])]
            spare += [[*table[j], _rates(rows[table[j][0]])] for j in sorted({*range(len(table))} - {j for _, j in pairs})]
            for i, j in pairs:
                labels[i][table[j][1]] += 1
                for column, v in _placed(table[j][2], edges).items():
                    votes[i].setdefault(column, Counter())[v] += 1
                rates[i].update(_rates(rows[table[j][0]]))
        for row, others in _left_out([(_voted(label), list(r[2].values())) for r, label in zip(base, labels)], spare):
            base = [*base, [row, others[0][1], others[0][2]]]
            labels.append(Counter(r[1] for r in others))
            votes.append({})
            rates.append(Counter(rate for r in others for rate in r[3]))
            for r in others:
                for column, v in _placed(r[2], edges).items():
                    votes[-1].setdefault(column, Counter())[v] += 1
        pages.append((number, base, labels, votes, rates, _find_change(votes, len(edges))))
    read_codes = {_voted(label) for _, _, labels, *_ in pages for label in labels}
    for number, base, labels, votes, rates, change in pages:
        if change is None:
            book.unread.append((number, "no column of changes"))
            continue
        for (i, _, _), label, cells, rate in zip(base, labels, votes, rates):
            code = _voted(label)
            if not code:
                if m := GROUP.match(label.most_common(1)[0][0] if label else ""):
                    book.names.setdefault(m["function"], m["name"])
                    totals.setdefault(m["function"], []).extend(_pairs(cells, *change))
                continue
            for side, known in enumerate((before, after)):
                if known:
                    code = _known_account(code, cells, change[side], known, set(known) - read_codes)
            settled = _settle(cells, *change)
            for side, known in enumerate((before, after)):
                if known and code in known:
                    settled = _with_known(cells, change, side, known[code], rate) or settled
            text = next(CODE.match(t)["name"] for t, _ in label.most_common() if CODE.match(t))
            if settled is None:
                book.unread.append((number, text))
                continue
            choices.append([settled, *(pair for pair in _pairs(cells, *change) if pair != settled)])
            book.lines.append(Row(number, i, code, text, *settled, {k: v.most_common(1)[0][0] for k, v in cells.items()}))
    for function, names in heads.items():
        book.names.setdefault(function, names.most_common(1)[0][0])
    _mend_functions(book, {*(before or ()), *(after or ())})
    _fit_totals(book, choices, totals)
    return book
