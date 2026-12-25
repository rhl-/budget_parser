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
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations
from pathlib import Path

import pymupdf

from .. import scans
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
SCANNED_ACCOUNT = re.compile(r"\W*(?:[A4/|lI1]{0,3}[\W_]*A?[\W_]*)?(?P<function>[\dilIOoSB]{4})[\W_]{0,3}(?P<object>[\dilIOoSB]{1,3})?(?![\w,])[\W_]*(?P<name>.*)$")
SCANNED_TOTAL = re.compile(r"\b(?:DEPT\W*)?TOTA\w?\b|TOTALS?\b", re.I)
JOINED = 15  # points between the parts of an amount whose comma was lost
SPECK = 100  # dollars; no line is this small, but a rule or a dash can be read as a digit
MOST_CHANGES = 3
MANY = 200  # so many figures can be combined in threes in too many ways to prove anything
CONFUSED = {"1": "47", "4": "1", "7": "1", "3": "8", "8": "36", "5": "69", "6": "50", "9": "5", "0": "6"}  # digits that a scan takes for one another
MOST_PAGES_AGAIN = 40
FUNCTIONS = """1010 1030 1130 1210 1315 1316 1317 1321 1355 1356 1364 1410 1411 1420 1421 1430 1431 1432 1440 1450 1490 1620 1640 1680
    1910 1911 1912 1913 1920 1930 1950 1964 1990 3120 3150 3410 3510 3613 3620 3640 4046 4540 5110 5120 5142 5182 5410 5650 6510 6610 6772
    6773 6774 6775 6776 7020 7110 7111 7140 7141 7180 7310 7311 7312 7319 7550 7620 8010 8020 8021 8040 8120 8160 8170 8560 8611 8620 8889
    9010 9015 9030 9040 9045 9050 9060 9950""".split()  # the departments the books with text have


@dataclass
class Seen:
    """One row of a scanned page: in one reading at first, then as all readings together have it."""
    kind: str
    codes: Counter
    names: Counter
    cells: list[Counter]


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
        amounts = {n: v for n, v in amounts.items() if not 0 < abs(v) < SPECK}
        account = SCANNED_ACCOUNT.match(label)
        total = SCANNED_TOTAL.search(label)
        if total and len(_key(label)) < 20:
            kind = "grand" if re.search(r"GRAND|TOTALS", label, re.I) else "total"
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
        return [r.kind if r.kind != "line" else _key(next(iter(r.names)))[:7] for r in rows]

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


def _options(cell: Counter) -> dict[Decimal, float]:
    """What a cell can hold: what the readings gave, nothing, or, less likely, a reading with one digit taken for another."""
    slips = {Decimal(f"{text[:i]}{digit}{text[i + 1:]}") for text in map(str, cell) for i, was in enumerate(text) for digit in CONFUSED.get(was, "")}
    return {v: -1 for v in slips} | {Decimal(0): 0} | cell


def _settle(cells: list[Counter], total: Counter) -> bool:
    """Puts the figures of one column that add up to its total first: the most common ones, with as few others as possible."""
    def ways(size):
        for goal in total or [Decimal(0)]:
            for change in combinations(others, size):
                if len({c[0] for c in change}) == size and goal - sum(first) == sum(c[1] for c in change):
                    yield sum(c[3] for c in change) - total[goal], goal, change

    first = [max(c, key=c.get, default=Decimal(0)) for c in cells]
    others = [(i, v - first[i], v, c[first[i]] - n) for i, c in enumerate(cells) for v, n in _options(c).items() if v != first[i]]
    for size in range(MOST_CHANGES + 1 if len(others) < MANY else 3):
        found = sorted(ways(size), key=lambda w: w[0])
        if found and (len(found) == 1 or found[0][0] < found[1][0]):
            _, goal, change = found[0]
            total[goal] += 1000
            for i, _, value, _ in change:
                cells[i][value] += 1000
            return True
        if found:
            return False  # there is more than one way, so none is proven
    return False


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
        elif any(r.kind == "grand" for rows in read for r in rows):
            break
    return out


def _summary(readings: list[list]) -> list[Row]:
    """What pays for the budget besides the revenue, from the summary page. Its white letters on black are often misread."""
    for number, pages in enumerate(readings, 1):
        cells = {name: [Counter() for _ in range(3)] for _, _, name, _ in SUMMARY}
        for rows in pages:
            labels = [" ".join(w[2] for w in r) for r in rows]
            if not any(_like("DEPARTMENTAL APPROPRIATIONS", t) for t in labels) or not (edges := _edges(rows, 3)):
                continue
            for row in rows:
                label, amounts = _cells(row, edges)
                for pattern, _, name, _ in SUMMARY:
                    if _like(pattern.pattern, label):
                        for n, amount in amounts.items():
                            cells[name][n].update([amount] if abs(amount) >= SPECK or not amount else [])
        if any(cells["Property tax levy"]):
            return [Row(number, "line", "revenue", code, group, name, {n: max(c, key=c.get) for n, c in enumerate(cells[name]) if c})
                    for _, code, name, group in SUMMARY]
    return []


def _like(printed: str, read: str) -> bool:
    """Whether a label is this one, give or take a few letters."""
    a, b = _key(printed), _key(read)
    return difflib.SequenceMatcher(None, a, b[:len(a) + 3], autojunk=False).ratio() > 0.75


def load_scan(readings: list[list]) -> Book:
    """readings holds, for every page, its rows in each way it was read."""
    book = Book()
    heads = [h for pages in readings if (h := _headings(pages[0]))]
    if not heads:
        return book
    years = Counter(tuple(y[:3]) for y, _ in heads).most_common(1)[0][0]
    actual = sum(kinds[2] == "ACTUAL" for _, kinds in heads) > 3
    book.years = [*years[:2], "" if actual else years[2]]
    waiting: list[Seen] = []
    made: list[tuple[int, str, Seen]] = []
    for number, side, read in _tables(readings, book.years):
        for r in _together(read):
            made.append((number, side, r))
            if r.kind == "line":
                waiting.append(r)
                continue
            if r.kind == "total":
                for column in range(3):
                    _settle([w.cells[column] for w in waiting], r.cells[column])
            waiting = []
    book.summary = _summary(readings)
    function = ""
    for number, side, r in made:
        code, name = max(r.codes, key=r.codes.get, default=("", "")), r.names.most_common(1)[0][0]
        if side == "expense" and r.kind == "line":
            found = _function(r.codes, function) if not OVERLAY.match(name) else ""
            function, code = found or function, (found, code[1])
        amounts = {n: max(c, key=c.get) for n, c in enumerate(r.cells[:3]) if c}
        if amounts or r.kind != "line":
            book.rows.append(Row(number, r.kind, side, *(code if r.kind == "line" else ("", "")), name, amounts))
    return _inherit(book)


def _again(path: Path, scan: Path, number: int, dpi: int, wipe_rules: bool) -> list:
    """The rows of one page of a scan, read in another way. What was read is kept beside the copy with text."""
    copy = scan.parent / "pages" / f"{path.stem}.{number}.{dpi}{'' if wipe_rules else '-ruled'}.pdf"
    if not copy.exists():
        copy.parent.mkdir(exist_ok=True)
        copy.write_bytes(scans._read_page((path, number - 1), dpi, wipe_rules))
    with pymupdf.open(copy) as doc:
        doc.set_metadata({"producer": scans.PRODUCER})
        return page_rows(doc[0])


def _bad_pages(budgets: list[MunicipalBudget]) -> set[int]:
    """The pages of the departments that do not add up. The grand total then fails because of them."""
    out = set()
    for b in budgets:
        failed = [t for t in b.totals if not t.matches and t.page]
        for t in failed if len(failed) == 1 else [t for t in failed if "GRAND" not in t.label.upper()]:
            out |= {t.page, *(x.page for x in t.lines)}
        if not b.totals[-1].matches and not failed:
            out.add(b.lines[-1].page)
    return out


def _budgets(book: Book, scanned: bool = False) -> list[MunicipalBudget]:
    out = [budget(book, n) for n, y in enumerate(book.years) if y]
    for b in out:
        b.scanned = scanned
    if book.proposed and out:
        out[0].remarks.append('The book heads this column "Proposed", though it is the budget that the city council adopted.')
    return out


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    with pymupdf.open(scan or path) as doc:
        pages = [page_rows(page) for page in doc]
    if scan:
        readings = [[rows] for rows in pages]
        found = _budgets(load_scan(readings), True)
        for way in scans.SECOND:
            bad = _bad_pages(found[:1]) | ({x.page for x in found[0].misread_codes()} if found and way == scans.SECOND[0] else set())
            if not bad or len(bad) > MOST_PAGES_AGAIN:
                break
            for number in bad:
                readings[number - 1].append(_again(path, scan, number, *way))
            found = _budgets(load_scan(readings), True)
            for b in found:
                b.looked_twice = True
    else:
        book = load(pages)
        found = _budgets(book)
    if not found:
        return None
    first, *first.earlier = found
    return first
