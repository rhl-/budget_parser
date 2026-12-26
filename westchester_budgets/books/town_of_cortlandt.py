"""The Town of Cortlandt's budgets, which are scans.

Through 2025 every table names its fund and its department in two rows above it ("FUND - 10 GENERAL FUND TOWN WIDE",
"DEPT - 1110 TOWN JUSTICES"), and its lines carry an object code, or, in the revenue tables, the state's revenue code.
The adopted amount is the last of six or seven. Objects are added up by hundred, then by department, then by fund.

The 2026 book was made with an online tool. For each fund it prints what comes in by source and what goes out by
department, without account codes, so these are its lines.

A page that does not add up is read again in other ways. Every line then has a few possible amounts, and the ones that
reach the printed total are taken. No amount is ever made up: each was read from its line on the page at least once.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher, get_close_matches
from itertools import combinations
from pathlib import Path

import pymupdf

from .. import book_errors, scans
from ..municipal_pdf import OTHER_REVENUE, ROUNDING, Line, MunicipalBudget, Total, page_rows, parse_amount

HEADING = re.compile(r"^[\W_]*(?P<kind>FUND|DEPT)\W+(?P<code>\d{2,4})(?!\d)\W*(?P<name>.*)")
COLUMNS = re.compile(r"DESCRIPTION\b")
TOTAL = re.compile(r"^\W*(?:\w{1,2}\W+)?(?:SUB\W*)?[TFJ]OTA[LI!\\]", re.I)
RATES = re.compile(r"ASSESS\w+ (VAL|UNIT)|\b(TAX|SEWER) RATE|PER \$?1,000")  # what a district bills on, below its revenue
HUNDRED = re.compile(r"TOTA\S+ (\d)00\W", re.I)
SKIP = re.compile(r"^\W*(TOWN OF|FISCAL|PAGE\b)|ACTUAL ?(EXPENSES|REVENUES)")
SAVINGS, SALES, TRANSFERS = "Savings from earlier years", "Sales and use taxes", "Transfers from other funds"  # the site's groups
REVENUES = "980"  # the "department" of a fund's revenue table
SPLIT, WIDE_SPLIT = 9, 14  # points within which two pieces of digits belong to one amount; the 2026 book spaces its digits out
NEAR = 25  # points between the right edges of two amounts in one column, at most
OWN_SIZE = ((200, True), (200, False), (150, True), (150, False), (100, False))  # the town scanned at 200; enlarged, its 1 can look like a 4
CHANGES = 3  # lines of one total that may take another reading's amount


@dataclass
class Row:
    """A line or a total as printed, with every amount that a reading of the page gave for it, the most frequent first."""
    page: int
    kind: str  # line or total
    fund: str
    dept: str
    code: str
    label: str
    amounts: list[Decimal] = field(default_factory=list)
    title: str = ""  # the fund's name
    department: str = ""  # the department's name
    votes: int = 1  # readings that agree on the code
    beside: list[Decimal] = field(default_factory=list)  # what the amount may be, by the proposed one beside it or without its minus


def _join(row: list[tuple], split: float = SPLIT) -> list[tuple]:
    """Puts amounts back together that were read as two words, such as "$624 396", whose comma was too faint."""
    out = []
    for x0, x1, text in row:
        if len(out) > 1 and x0 - out[-1][1] < split and re.fullmatch(r",?\d{3}(,\d{3})*", text) and re.fullmatch(r"-?\$?\d{1,3}(,\d{3})*", out[-1][2]):
            out[-1] = (out[-1][0], x1, f"{out[-1][2]},{text.lstrip(',')}")
        else:
            out.append((x0, x1, text))
    return out


def _amount(text: str) -> Decimal | None:
    """An amount, without the specks around it. What has no digit but looks like a lone character is a badly read zero."""
    text = re.sub(r"^[^\d$(-]+(?=[\d$(-])|(?<=\d)[^\d)]+$", "", text)
    if "(" not in text:
        text = text.rstrip(")")
    if re.fullmatch(r"\d\$[\d.,]+", text):
        text = text[1:]
    text = re.sub(r"(?<=\d)[.,:_]+(?=\d{3}(\D|$))", ",", text)  # a comma that came out as something else
    value = parse_amount(text)
    return Decimal(0) if value is None and re.fullmatch(r"\W*[a-zA-Z]{0,2}\W*", text) else value


def _table_rows(rows: list[list[tuple]], page: int, fund: str = "") -> tuple[list[Row], str]:
    """The lines and totals of the tables on a page, and the fund they end in. A table runs on without naming its fund again."""
    out, dept, names, table, named, title, department = [], "", 0, [], False, "", ""

    def close():
        found = list(_adopted(table, names, page, fund, dept))
        for x in found:
            x.title, x.department = title, department
        out.extend(found)
        table.clear()

    for row in rows:
        text = " ".join(w[2] for w in row)
        if "POSITION LISTING" in text:
            return [], fund
        if m := HEADING.match(text):
            close()
            if m["kind"] == "FUND":
                fund, dept, named, title = m["code"], "", True, re.sub(r"[^A-Z]", "", m["name"].upper())
            else:
                dept, department = m["code"], m["name"].strip()
        elif COLUMNS.search(text):
            x0, x1, heads = next(w for w in row if COLUMNS.search(w[2]))
            names = x0 + (x1 - x0) * COLUMNS.search(heads).start() / len(heads)  # it may be run together with "EXPENDITURE"
        elif (dept or named) and not SKIP.search(text):
            table.append(_join(row))
    close()
    return out, fund


def _adopted(table: list[list[tuple]], names: float, page: int, fund: str, dept: str):
    """The rows of one table, with the amount in its last column.

    Where the proposed amount beside it differs only by a 4 for a 1, which these scans confuse, that is a last resort. So is
    the amount without its minus, which may be a speck.
    """
    ends = [max(w[1] for w in r if parse_amount(w[2]) is not None) for r in table if sum(parse_amount(w[2]) is not None and w[0] > names for w in r) >= 4]
    if not ends:
        return
    right = sorted(ends)[len(ends) // 2]
    start = min((w[0] for r in table for w in r if parse_amount(w[2]) is not None and w[0] > names + 60), default=0)
    for row in table:
        here = [a for x0, x1, text in row if abs(x1 - right) < NEAR and x0 > start - 5 and (a := _amount(text)) is not None]
        words = [w for w in row if w[1] < start or _amount(w[2]) is None]
        before = [a for x0, x1, text in row if start - 5 < x0 and x1 < right - NEAR and (a := _amount(text)) is not None][-1:]  # the proposed amount
        here = here[-1:]
        beside = [-a for a in here if a < 0] + [b for a in here for b in before if b != a and str(b).replace("4", "1") == str(a).replace("4", "1")]
        label = " ".join(w[2] for w in words)
        others = sum(_amount(w[2]) is not None for w in row if w[0] >= start - 5)
        if others < 3 and (not here or abs(here[0]) < 10):
            continue  # a heading, or one with a speck that was read as a digit
        if RATES.search(label):
            return
        if TOTAL.match(label) or not words:
            yield Row(page, "total", fund, dept, "", label, here, beside=beside)
            continue
        code = [w for w in words if w[0] < names - 8]
        code = next((w for w in code if re.search(r"\d", w[2])), code[-1] if code else None)
        name = " ".join(w[2] for w in words if w is not code and (code is None or w[0] > code[0]))
        yield Row(page, "line", fund, dept, code[2] if code else "", name, here or [Decimal(0)], beside=beside)


@dataclass
class Budget(MunicipalBudget):
    """These books do not keep their revenue codes in order, so only a code that no two readings agree on is doubtful."""
    unsure: list[Line] = field(default_factory=list)

    def misread_codes(self) -> list[Line]:
        return [x for x in super().misread_codes() if any(x is y for y in self.unsure)]


@dataclass
class Item:
    """A line, or lines that have reached a total, with the amounts it may have and what each means for its lines."""
    lines: list[Line]
    choices: list[tuple[Decimal, list[tuple[Line, Decimal]]]]  # the likeliest first
    added: bool = False


def _reach(stack: list[Item], total: Decimal, changes: int, starts=None) -> tuple[int, list[tuple[Line, Decimal]]] | None:
    """Where the longest run of items that adds up to a total starts, when so many of them take another reading's amount."""
    for start in range(len(stack)) if starts is None else starts:
        items = stack[start:]
        gap = total - sum(x.choices[0][0] for x in items)
        others = [(i, amount - x.choices[0][0], means) for i, x in enumerate(items) for amount, means in x.choices[1:]]
        for chosen in combinations(others, changes):
            if sum(by for _, by, _ in chosen) == gap and len({i for i, _, _ in chosen}) == changes:
                return start, [m for _, _, means in chosen for m in means]
    return None


def _match(stack: list[Item], wanted: list[Decimal]) -> tuple[int, int] | None:
    """The run that a total adds up, with the fewest amounts taken from other readings, as (start, which reading of the total)."""
    for changes in range(CHANGES + 1):
        for which, total in enumerate(wanted):
            if (changes or not which) and (total > 99 or not which) and (found := _reach(stack, total, changes - bool(which))):
                return found[0], which
    return None


def add_up(rows: list[Row], year: str) -> MunicipalBudget:
    """Checks every printed total against the lines above it, within the fund and the side they are on."""
    budget = Budget("cortlandt-tables", year, scanned=True)
    stacks: dict[tuple[str, str], list[Item]] = {}
    for row in rows:
        side = "revenue" if row.dept == REVENUES else "expense"
        stack = stacks.setdefault((row.fund, side), [])
        if row.kind == "line":
            function, object_ = _account(row, side)
            if side == "expense" and row.department:
                budget.names.setdefault(row.dept, row.department)
            line = Line(row.page, row.fund.zfill(3), function, object_, row.label, row.amounts[0], "", side, _group(row, side))
            budget.lines.append(line)
            if row.votes < 2:
                budget.unsure.append(line)
            stack.append(Item([line], [(a, [(line, a)]) for a in row.amounts]))
            continue
        if not row.amounts:
            budget.blank.append((row.page, row.label))
            continue
        total = Total(row.page, row.label, row.amounts[0])
        budget.totals.append(total)
        if found := _match(stack, row.amounts):
            start, which = found
            wanted = [row.amounts[which], *(a for i, a in enumerate(row.amounts) if i != which and a)]
            choices = []
            for amount in wanted:  # a later total may show that another reading of this one was right
                way = next(filter(None, (_reach(stack, amount, n, [start]) for n in range(CHANGES + 1))), None)
                if way:
                    usual = [m for x in stack[start:] for m in x.choices[0][1]]
                    choices.append((amount, [*usual, *way[1], (total, amount)]))
            item = Item([x for y in stack[start:] for x in y.lines], choices, True)
        else:
            sums = [total.amount - sum(x.choices[0][0] for x in stack[i:]) for i in range(len(stack))]
            start = next((i for i, gap in enumerate(sums) if abs(gap) <= ROUNDING and total.amount > 1000), None)
            if start is None:
                total.matches = total.amount == 0
                total.after = stack[-1].lines[-1] if stack else None
                continue
            total.off_by = sums[start]
            item = Item([x for y in stack[start:] for x in y.lines], [(total.amount - total.off_by, [m for y in stack[start:] for m in y.choices[0][1]])], True)
        total.matches, total.lines = True, item.lines
        stack[start:] = [item]
    for stack in stacks.values():
        for item in stack:
            for thing, amount in item.choices[0][1]:
                thing.amount = amount
    budget.uncovered = [x for stack in stacks.values() for item in stack if not item.added for x in item.lines if x.amount]
    return budget


def _group(row: Row, side: str) -> str:
    """What the site calls a source that the town gives a number of its own, or one that the state files elsewhere."""
    if side == "expense":
        return ""
    if row.code.startswith(("9000", "8020")):
        return SAVINGS
    return TRANSFERS if re.match("280[01]|50[35]", row.code) else SALES if row.code == "3003" else ""


def _account(row: Row, side: str) -> tuple[str, str]:
    """(function, object) of a line. Revenue has the state's code for its function; "9010.805" names both."""
    function, _, object_ = row.code.partition(".")
    if side == "revenue" or object_ or len(function) == 4:
        return function, object_
    return row.dept, function


def _pages(path: Path, numbers=None) -> dict[int, list[list[tuple]]]:
    with pymupdf.open(path) as doc:
        return {n: page_rows(page) for n, page in enumerate(doc, 1) if numbers is None or n in numbers}


def _again(path: Path, scan: Path, numbers: set[int], ways=scans.SECOND) -> dict[int, list[list[list[tuple]]]]:
    """The rows of some pages in other ways of reading them. Each way is kept in a file beside the scan's copy."""
    out = {n: [] for n in numbers}
    for dpi, wipe_rules in ways:
        kept = scan.with_name(f"{scan.stem}.{dpi}{'' if wipe_rules else '-ruled'}-pages.pdf")
        with pymupdf.open(kept) if kept.exists() else pymupdf.open() as book:
            have = [int(n) for n in (book.metadata.get("keywords") or "").split()]
            if missing := sorted(numbers - set(have)):
                for n in missing:
                    with pymupdf.open(stream=scans._read_page((path, n - 1), dpi, wipe_rules), filetype="pdf") as page:
                        book.insert_pdf(page)
                have += missing
                book.set_metadata({"producer": scans.PRODUCER, "keywords": " ".join(map(str, have))})
                partial = kept.with_suffix(".part")
                book.save(partial, garbage=3, deflate=True)
                partial.replace(kept)
        with pymupdf.open(kept) as book:
            for n, page in zip(have, book):
                if n in numbers:
                    out[n].append(page_rows(page))
    return out


def _key(row: Row) -> tuple[str, str]:
    return row.kind, re.sub(r"[^A-Z]", "", row.label.upper())[:4]


def _merged(readings: list[list[Row]], known: set[str] = frozenset()) -> list[Row]:
    """One page's rows, with what every reading of it says. The rows are those of the reading that made out the most.

    A name that the book prints elsewhere too comes before one that only a poor reading gave.
    """
    best = max(readings, key=lambda rows: sum(bool(x.amounts) and (x.kind == "total" or x.code.isdigit()) for x in rows))
    seen = [[x] for x in best]
    for other in readings:
        if other is not best:
            for _, a, end, b, other_end in SequenceMatcher(None, [_key(x) for x in best], [_key(x) for x in other], autojunk=False).get_opcodes():
                if end - a == other_end - b:  # the same rows, even where a name was read differently
                    for i in range(end - a):
                        if best[a + i].kind == other[b + i].kind:
                            seen[a + i].append(other[b + i])

    votes = [Counter(o.code for o in same).most_common(1)[0][1] for same in seen]

    def usual(values):
        return sorted((v for v, _ in Counter(values).most_common()), key=lambda v: v not in known)

    return [Row(x.page, x.kind, *(usual(getattr(o, name) for o in same)[0] for name in ("fund", "dept", "code", "label")),
                usual(a for o in same for a in o.amounts), x.title, usual(o.department for o in same)[0], agree, usual(a for o in same for a in o.beside))
            for x, same, agree in zip(best, seen, votes)]


def _book(pages: dict[int, list[list[Row]]], known: set[str] = frozenset()) -> list[Row]:
    """The rows of all pages in order. A table that runs on belongs to the fund before it.

    A page with both sides is about one fund, even where the book gives the second table another number. And a number
    found on one page only, below a name that has another number elsewhere, is that other number, badly read.
    """
    merged = {number: _merged(pages[number], known) for number in sorted(pages)}
    numbers: dict[str, Counter] = {}
    for rows in merged.values():
        for title, fund in {(x.title, x.fund) for x in rows if x.title and x.fund}:
            numbers.setdefault(title, Counter())[fund] += 1
    seen = Counter(fund for rows in merged.values() for fund in {x.fund for x in rows})
    out, fund = [], ""
    for rows in merged.values():
        for x in rows:
            usual = numbers.get(x.title, Counter()).most_common(1)
            if usual and seen[x.fund] == 1 and usual[0][1] > 1:
                x.fund = usual[0][0]
        both = [next((x.fund for x in rows if (x.dept == REVENUES) == side), None) for side in (False, True)]
        one = next((f for f in both if len(f or "") == 2), None) if None not in both else None
        for x in rows:
            fund = x.fund = one or x.fund or fund
            out.append(x)
    return out


PLAIN = {"expense": re.compile(r"\d{3}|9\d{3}|\d{4}\.\d{3}"), "revenue": re.compile(r"\d{4}(\.\d\d)?")}
LETTERS = str.maketrans("AMNatlIiJgT", "44441111197")  # how digits of these codes come out as letters


def _code(row: Row, side: str) -> str:
    """The code of a line without the marks around it; "" when it cannot be made out."""
    text = re.sub(r"^\W+|\W+$", "", row.code).replace("$", "")
    if m := re.fullmatch(r"(\d{3,4})\D?(\d{3})", text) if side == "expense" else re.fullmatch(r"(\d{4})\D?(\d\d)", text):
        text = f"{m[1].ljust(4, '0')}.{m[2]}"  # 190,434 is 1900.434
    elif m := re.fullmatch(r"(\d{4})\.(\d\d)", text):
        text += "0"  # printed as a number, so without its last zero: 9550.91 is 9550.910
    elif m := re.match(r"(\d{4})[.,]?[A-Z]", text):
        text = m[1]  # run together with the name after it
    elif m := re.fullmatch(r"[A-Za-z](\d{3})", text):
        text = m[1]  # a speck before it
    if not PLAIN[side].fullmatch(text):
        text = text.translate(LETTERS)
    return text if PLAIN[side].fullmatch(text) else ""


def _mend_codes(rows: list[Row]) -> None:
    """A code that cannot be made out is the one the book prints beside the same description elsewhere.

    So is one that differs from it only by a 4 for a 1, the digits these scans confuse, or that stands in the wrong hundred.
    """
    usual: dict[tuple[str, str], Counter] = {}
    lines = [(x, "revenue" if x.dept == REVENUES else "expense", re.sub(r"[^A-Z]", "", x.label.upper())) for x in rows if x.kind == "line"]
    for x, side, name in lines:
        x.code = _code(x, side)
        if x.code and name:
            usual.setdefault((side, name), Counter())[x.code] += 1
    hundreds, block = {}, []
    for x in rows:
        if x.kind == "line":
            block.append(x)
            continue
        if m := HUNDRED.search(x.label):
            hundreds |= {id(b): m[1] for b in block}
        block = []
    for x, side, name in lines:
        hundred = hundreds.get(id(x), "")
        codes = usual.get((side, name), Counter()).most_common()
        fits = [(c, n) for c, n in codes if len(c) != 3 or c.startswith(hundred)] or ([] if x.code else codes)
        if not fits or fits[0][0] == x.code:
            continue
        misplaced = hundred and len(x.code) == 3 and not x.code.startswith(hundred)
        confused = x.code.replace("4", "1") == fits[0][0].replace("4", "1") and fits[0][1] > usual[side, name][x.code]
        if not x.code or misplaced or confused:
            x.code = fits[0][0]


# In the 2026 book: the title of a fund's pages, its number in the town's other books, and the tables that list it.
SOURCES, DEPARTMENTS = "Revenues by Revenue Source", "Expenditures by Department"
FUNDS = {"General Fund": ("10", SOURCES, DEPARTMENTS), "Town Outside Village Fund": ("20", SOURCES, DEPARTMENTS),
         "Highway Fund": ("32", SOURCES, DEPARTMENTS), "Water Fund": ("41", SOURCES, DEPARTMENTS),
         "Special Districts": ("districts", SOURCES, "Expenditures by Fund"), "NorWest Fund": ("93", SOURCES, "Expenditures by Object Summary")}
TABLE = re.compile(r"(Revenues|Expenditures) by [A-Z][A-Za-z ]+$")
OVERVIEW_TOTAL = re.compile(r"\W*Total (Revenues|Expenditures)$")
# The numbers that the town's other books give these departments. "Administration" is highway administration with
# central operations (1490) in the general fund, and parks administration in the town outside village fund.
NUMBERS = {
    "10": {"Town Board": "1010", "Town Justice": "1110", "Supervisor": "1220", "Comptroller": "1315", "Auditor": "1320", "Tax Collector": "1330",
           "Purchasing": "1345", "Tax Assessment": "1355", "Town Clerk": "1410", "Legal": "1420", "Engineering": "1440", "Elections": "1450",
           "Administration": "5010", "Buildings": "1620", "Central Garage": "1640", "Central Printing": "1670", "Information Technology": "1680",
           "Special Items": "1900", "Jail": "3150", "Traffic Control": "3310", "Joint Hospital": "4500", "Ambulance": "4540",
           "Highway Garage - Verplank": "5132", "Veterans": "6510", "Programs for the Aging": "6772", "Nutrition": "6773", "Title III B": "6774",
           "Recreation Administration": "7020", "Band Concerts": "7270", "Youth Activities": "7310", "Youth Services": "7311",
           "Parks - Teen Center": "7312", "NorWest": "7315", "Historian": "7510", "Toll House": "7520", "Celebrations": "7550",
           "Cemetaries": "8820", "Employee Benefits": "9000", "Interfund": "9900", "Debt Service": "9700"},
    "20": {"Auditor": "1320", "Administration": "7110", "Special Items": "1900", "Police": "3120", "Animal Control": "3510", "Code Enforcement": "3620",
           "Vital Statistics": "4020", "Playgrounds": "7140", "Cook Pool": "7180", "Sprout Park": "7181", "NorWest": "7410", "Adult Recreations": "7620",
           "Zoning": "8010", "Planning": "8020", "Sanitation": "8160", "Recycling": "8165", "Employee Benefits": "9000", "Interfund": "9900", "Debt Service": "9700"},
    "32": {"Special Items": "1980", "General Repairs": "5110", "Improvements": "5112", "Machinery": "5130", "Brush and Weeds": "5140",
           "Snow and Ice": "5142", "Employee Benefits": "9000", "Interfund": "9900", "Debt Service": "9700"},
    "41": {"Auditor": "1320", "Special Items": "1900", "Water": "8340", "Employee Benefits": "9000", "Interfund": "9900", "Debt Service": "9700"},
}
SOURCE_GROUPS = {  # what these sources hold, in the site's own groups
    "Real Property Taxes": "Property tax", "Other Tax Items": "Other property charges", "Non Property Tax Items": "Other taxes",
    "Sales Tax": SALES, "Mortgage Tax": "State aid", "State Aid": "State aid", "Municipal Aid": "State aid", "Federal Aid": "Federal aid",
    "Departmental Income": "Fees and charges", "Intergovernmental Charges": "Fees and charges", "Other Licenses and Permits": "Fees and charges",
    "Interfund Transfers": TRANSFERS, "Appropriated Fund Balance": SAVINGS, "Use of Money and Property": OTHER_REVENUE,
    "Fines and Forfeitures": OTHER_REVENUE, "Sale of Property": OTHER_REVENUE, "Insurance Revenues": OTHER_REVENUE, "Miscellaneous": OTHER_REVENUE,
}


def _known(name: str, names) -> str:
    """The name in the list that a scanned one stands for, or the scanned one."""
    return next(iter(get_close_matches(name, names, 1, 0.8)), name)


def _legend(rows: list[list[tuple]]) -> set[str]:
    """The names below a chart, which stand in columns."""
    out = set()
    for row in rows:
        cells = []
        for x0, x1, text in row:
            if cells and x0 - cells[-1][0] < 15:
                cells[-1] = (x1, f"{cells[-1][1]} {text}")
            else:
                cells.append((x1, text))
        if len(cells) > 1 and not any(_amount(w[2]) for w in row[-3:]):
            out |= {name for _, name in cells if " " in name}
    return out


def _overview_rows(rows: list[list[tuple]], page: int, table: str = "") -> tuple[list[Row], str]:
    """The lines and totals of the 2026 book's tables on one page, and the table that runs on to the next page."""
    titles = [" ".join(w[2] for w in r) for r in rows[:2]]
    fund = next((f for f in FUNDS if f in titles), None)
    if fund is None:
        return [], ""
    number, *wanted = FUNDS[fund]
    out, above = [], ""
    rows = [_join(r, WIDE_SPLIT) for r in rows]
    full = [r for r in rows if len(r) > 6 and all(re.fullmatch(r"-?\d{1,3}(,\d{3})+", w[2]) for w in r[-6:])]
    if not full:
        return [], table
    right = sorted(r[-1][1] for r in full)[len(full) // 2]
    start = min(r[-6][0] for r in full) - 5
    for row in rows:
        text = " ".join(w[2] for w in row)
        if TABLE.match(text):
            table, above = text, ""
            continue
        if table not in wanted:
            continue
        words = [w for w in row if w[0] < start]
        amounts = row[len(words):]
        label = " ".join(w[2] for w in words)
        if sum(bool(re.search(r"\d|^-$", w[2])) for w in amounts) < 3:
            if out and out[-1].kind == "line" and not amounts and words and words[0][0] < start / 2 and "Budget" not in label and not label.isupper():
                out[-1].label += f" {label}"  # a long name runs on below its amounts
            continue
        if label.isupper() or re.search(r"FY|Actuals", text):
            continue  # an account of the object printed above it, or the headings
        here = [a for _, x1, t in amounts if abs(x1 - right) < NEAR and (a := _amount(t)) is not None]
        if not here and len(amounts) < 5:
            continue  # figures of a chart
        side = REVENUES if table == SOURCES else ""
        if OVERVIEW_TOTAL.match(label):
            out.append(Row(page, "total", number, side, "", label, here[-1:]))
            table = ""
        else:
            names = SOURCE_GROUPS if side else NUMBERS.get(number, {})
            out.append(Row(page, "line", number, side, "", _known(label, names), here[-1:] or [Decimal(0)]))
    return out, table


def _suspect(budget: MunicipalBudget) -> set[int]:
    """The pages to read again: what does not add up there, or a fund of which only one side was found."""
    sides = {}
    for x in budget.lines:
        sides.setdefault(x.fund, set()).add(x.side)
    lone = {x.page for x in budget.lines if len(sides[x.fund]) == 1}
    return MunicipalBudget.bad_pages(budget) | {x.page for x in MunicipalBudget.misread_codes(budget)} | lone


def _overview(path: Path, year: str, scan: Path, pages: dict[int, list[list[tuple]]]) -> MunicipalBudget:
    """The 2026 book. Its last amounts are the adopted budget; its pages with fund tables are all read in every way."""
    kept, running = {}, {}
    table = ""
    for n, rows in pages.items():
        running[n] = table
        found, table = _overview_rows(rows, n, table)
        if found:
            kept[n] = [found]
    for n, readings in _again(path, scan, set(kept)).items():
        kept[n] += [_overview_rows(rows, n, running[n])[0] for rows in readings]
    rows = _book(kept, set().union(SOURCE_GROUPS, *NUMBERS.values(), *(_legend(p) for n, p in pages.items() if n in kept)))
    for x in rows:
        if x.kind == "line":
            x.code = "" if x.dept else NUMBERS.get(x.fund, {}).get(x.label, "")
    budget = add_up(rows, year)
    budget.style, budget.detail = "cortlandt-overview", "department"
    for x in budget.lines:
        x.group = SOURCE_GROUPS.get(x.description, "") if x.side == "revenue" else ""
    return budget


def _tables(pages: dict[int, list[list[Row]]], year: str, last: bool = False) -> MunicipalBudget:
    rows = _book(pages)
    if last:
        for x in rows:
            x.amounts += [a for a in x.beside if a not in x.amounts]
    _mend_codes(rows)
    return add_up([x for x in rows if x.kind == "total" or x.code or any(x.amounts)], year)  # without specks read as a line of zeros


@book_errors.checked
def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    if scan is None:
        return None
    printed = _pages(scan)
    if sum(" ".join(w[2] for w in rows[0]) in FUNDS for rows in printed.values() if rows) > 10:
        budget = _overview(path, year, scan, printed)
        budget.looked_twice = True
        return budget
    pages = {n: [_table_rows(rows, n)[0]] for n, rows in printed.items()}
    budget = _tables(pages, year)
    if len(budget.lines) < 200:
        return None
    for ways in (scans.SECOND, OWN_SIZE):
        if not (doubtful := _suspect(budget)):
            break
        for n, readings in _again(path, scan, doubtful, ways).items():
            pages[n] += [_table_rows(rows, n)[0] for rows in readings]
        budget = _tables(pages, year)
    if budget.problems():
        budget = _tables(pages, year, last=True)
    budget.looked_twice = True
    return budget
