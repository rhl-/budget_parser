"""Pelham Manor's budgets. The shared reader takes most of them; this module takes two kinds that it cannot.

Books up to 2022-23 are scans, in which any one reading has a digit wrong here and there. So their tables are read
in several ways and put side by side. An amount is what most readings say, and where a department does not add up to
its printed total, what another reading says, if that makes it add up in only one way.

These books have the budget of the year before in a column of its own, in full. That gives 2021-22, for which the
village posted the tentative budget under the name of the adopted one.

The 2024-25 book lists a department that its own larger totals leave out. The reader of the page is told so.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations, product
from pathlib import Path

import pymupdf

from .. import municipal_pdf, scans
from ..municipal_pdf import Line, MunicipalBudget, Total, page_rows, parse_amount
from .town_of_cortlandt import _again

WAYS = ((300, True), (400, True), (240, True), (350, True), (270, True))  # the sizes to read the pictures at; there are no ruled lines on them
TABLE = re.compile(r"GENERAL FUND")  # the title of its pages
HEADING = re.compile(r"Expended|Actual|Budget|Modified|Recommend|Estimate|Adopted")
YEARS = re.compile(r"20\d\d-20\d\d")
CODE = re.compile(r"[A4](\d{4})(?:\W?(\d{1,3}))?")
NINE = re.compile(r"^Ag9?(?=\d{3})")  # A9902 read as Ag902 or Ag9902
ONE = re.compile(r"^A1?[iIl](?=\d{3})")  # A1410 read as Ai410 or A1i410
ITEM = re.compile(r"\W?(\d{3})")  # ".401 Vehicle Repair", a part of the account above it
OBJECT = re.compile(r"\W?(\d)")
KINDS = {"Personal Services": "1", "Equipment": "2", "Contractual Exp.": "4"}  # a lone digit is easier to misread than the name
TOTAL = re.compile(r"\btota\S?\b", re.I)
GRAND = re.compile(r"\bgrand tota", re.I)
NEAR = 14  # points between the right edge of a heading and that of the amounts under it
MOST_CHANGES = 3
FEWEST_LINES = 40


def columns(rows: list[list[tuple]]) -> tuple[int, dict[str, float]] | None:
    """The row the table starts at, and the right edge of each column by its heading and year, such as "Adopted 2017-18"."""
    for i, row in enumerate(rows[:12]):
        named = [w for w in row if HEADING.fullmatch(w[2])]
        years = [w for r in rows[i + 1:i + 3] for w in r if YEARS.fullmatch(w[2])]
        if len(named) >= 4:
            found = {}
            for _, x1, name in named:
                if year := next((y for _, right, y in years if abs(right - x1) < NEAR), None):
                    found[f"{name} {year[:5]}{year[-2:]}"] = x1
            return i + 1, found
    return None


def read_page(rows: list[list[tuple]]) -> list[tuple[tuple, str, dict[str, Decimal]]]:
    """One reading of a page, as (what the row is, its name, its amounts by column). A row is an account or a total."""
    if not (head := columns(rows)):
        return []
    start, edges = head
    out, function, object_, heading, totals, grand = [], "", "", "", 0, False
    for row in rows[start:]:
        cut = len(row)
        while cut and (row[cut - 1][2] == "$" or parse_amount(row[cut - 1][2]) is not None):
            cut -= 1
        amounts = {}
        for _, x1, text in row[cut:]:
            name = min(edges, key=lambda n: abs(edges[n] - x1), default=None)
            if name and text != "$" and abs(edges[name] - x1) < NEAR:
                amounts[name] = parse_amount(text)
        words = [w[2] for w in row[:cut]]
        label = " ".join(words)
        if words and (m := CODE.fullmatch(ONE.sub("A1", NINE.sub("A9", words[0])))):
            if m[1] != function:
                function, totals = m[1], 0
                if heading:
                    out.append((("department", function), heading, {}))
            object_, words = m[2] or "", words[1:]
            if not object_ and len(words) > 1 and (o := OBJECT.fullmatch(words[0])):
                object_, words = o[1], words[1:]
            name = " ".join(words)
            out.append((("line", function, KINDS.get(name, object_)), name, amounts))
        elif words and function and len(words) > 1 and (m := ITEM.fullmatch(words[0])):
            out.append((("line", function, m[1]), " ".join(words[1:]), amounts))
        elif TOTAL.search(label) or grand and amounts:
            grand = grand or bool(GRAND.search(label))
            if amounts:
                out.append((("total", "grand") if grand else ("total", function, totals), label or "GRAND TOTAL", amounts))
                grand = False  # what follows is the number of the page
            totals += 1
            heading = ""
        elif words and not amounts and len(label) > 3:
            heading = label
    return out


def same_codes(readings: list[list[tuple]]) -> list[list[tuple]]:
    """A code that most readings of the page do not have is one that they do have, with one digit misread."""
    for part in (1, 2):  # the department, then the account in it
        seen = Counter(key for r in readings for key in {k[:part + 1] if part > 1 else ("", k[1]) for k, *_ in r if part == 1 or k[0] == "line"})
        usual = [k for k, n in seen.items() if 2 * n > len(readings)]
        mend = {k: near[0] for k in seen if k not in usual
                and len(near := [u for u in usual if u[:-1] == k[:-1] and len(u[-1]) == len(k[-1]) > 2 and sum(a != b for a, b in zip(u[-1], k[-1])) == 1]) == 1}
        if part == 1:
            readings = [[((k[0], mend.get(("", k[1]), k)[1], *k[2:]), *rest) for k, *rest in r] for r in readings]
        else:
            readings = [[(mend.get(k, k), *rest) for k, *rest in r] for r in readings]
    return readings


class Page:
    """What all readings of a page say, row by row."""

    def __init__(self, readings: list[list[tuple]]):
        readings = same_codes([r for r in readings if r])
        self.order: list[tuple] = []
        self.names: dict[tuple, Counter] = defaultdict(Counter)
        self.amounts: dict[str, dict[tuple, Counter]] = defaultdict(lambda: defaultdict(Counter))
        seen = Counter(key for r in readings for key in {row[0] for row in r})
        good = {key for key, n in seen.items() if n * 3 > len(readings)}  # not the codes that only a poor reading gave

        def twice(reading):
            return sum(n - 1 for n in Counter(key for key, *_ in reading).values())

        for reading in sorted(readings, key=lambda r: (twice(r), -len(good & {key for key, *_ in r}))):
            after = 0  # the place in the order after the last row that this reading shares
            for key, name, amounts in reading:
                self.names[key][name] += 1
                for column, amount in amounts.items():
                    self.amounts[column][key][amount] += 1
                if key in good:
                    if key not in self.order:
                        self.order.insert(after, key)
                    after = self.order.index(key) + 1
        for cells in self.amounts.values():
            for key, counts in cells.items():
                if (missing := seen[key] - counts.total()) > 0:
                    counts[None] = missing  # readings with nothing there: a speck is not an amount

    def name(self, key: tuple) -> str:
        return self.names[key].most_common(1)[0][0] if key in self.names else ""


def swaps(amount: Decimal | None) -> list[Decimal]:
    """The amount with one 1 in it turned into a 4, or the other way around: these scans' 1 has a foot that makes it look like a 4."""
    text = str(amount or "")
    return [Decimal(text[:i] + {"1": "4", "4": "1"}[c] + text[i + 1:]) for i, c in enumerate(text) if c in "14"]


@dataclass
class Block:
    """A department in one column: its accounts and what its amounts and its total can be."""
    page: int
    side: str
    keys: list[tuple]
    ways: list[tuple[list[Decimal | None], Decimal | None]]  # that add up, the likeliest first; or only what most readings say
    loose: bool = False  # an account that is in no total but the grand total

    @property
    def total(self) -> Decimal:
        return self.ways[0][1] or Decimal(0)

    def adds_up(self) -> bool:
        amounts, total = self.ways[0]
        return abs(sum(a or 0 for a in amounts) - (total or 0)) <= 1


def ways_to_add_up(cells: list[Counter], total: Counter, beside: list[Decimal | None]) -> list[tuple[list[Decimal | None], Decimal | None]]:
    """The amounts of a department and its total: what most readings say, then with as few changes as make it add up.

    A change is what another reading says, or a 1 for a 4. Where several changes would do, the one that gives the amounts
    printed beside them, in the column of the recommended budget, is taken. Otherwise what most readings say stays, and
    the check on totals fails.
    """
    read = [[a for a, _ in c.most_common()] for c in (*cells, total)]
    first = [r[0] for r in read]
    others = [r[1:] for r in read]
    swapped = [o + [s for s in swaps(f) if s not in o] for f, o in zip(first, others)]
    found = []
    for near, options, most in ((0, others, MOST_CHANGES), (0, swapped, 2), (1, others, MOST_CHANGES), (1, swapped, 2)):  # books round by a dollar
        if near and found:
            break
        for size in range(most + 1):
            right = []
            for places in combinations([i for i, o in enumerate(options) if o], size):
                for change in product(*(options[i] for i in places)):
                    tried = list(first)
                    for i, amount in zip(places, change):
                        tried[i] = amount
                    if tried[-1] and abs(sum(a or 0 for a in tried[:-1]) - tried[-1]) <= near:
                        right.append((tried, all(tried[i] == beside[i] for i in places)))
            if len(right) > 1 and sum(same for _, same in right) == 1:
                right.sort(key=lambda r: not r[1])
                right = right[:1] if not found else right
            if found:
                found += [r for r, _ in right if r not in found]
            elif len(right) == 1:
                found = [right[0][0]]
            elif right:
                return [(first[:-1], first[-1])]  # no telling which
    return [(r[:-1], r[-1]) for r in found or [first]]


def department(number: int, side: str, keys: list[tuple], key: tuple, cells: dict[tuple, Counter], beside: dict[tuple, Counter]) -> Block:
    recommended = [beside[k].most_common(1)[0][0] if k in beside else None for k in (*keys, key)]
    return Block(number, side, keys, ways_to_add_up([cells[k] for k in keys], cells[key], recommended))


def alone(number: int, side: str, key: tuple, cells: dict[tuple, Counter]) -> Block:
    amounts = [a for a, _ in cells[key].most_common()]
    return Block(number, side, [key], [([a], a) for a in dict.fromkeys(amounts + swaps(amounts[0]))], loose=True)


def fit(blocks: list[Block], total: Counter) -> Decimal | None:
    """Makes departments agree with the larger total over them: one of them can have an account and its total misread alike."""
    amounts = [a for a, _ in total.most_common() if a is not None]
    if not amounts or not blocks:
        return amounts[0] if amounts else None
    listed = sum(b.total for b in blocks)
    for near in (0, municipal_pdf.ROUNDING):
        if close := next((a for a in amounts if abs(a - listed) <= near), None):
            return close
    right = [(b, way) for b in blocks for way in b.ways[1:] if listed - b.total + (way[1] or 0) == amounts[0]]
    if len(right) == 1:
        [(block, way)] = right
        block.ways.insert(0, way)
    return amounts[0]


def add_up(pages: dict[int, Page], heading: str, year: str) -> MunicipalBudget:
    """One column of the tables. An account is an amount only where its own row has one: often its parts have them instead."""
    budget = MunicipalBudget("scanned-schedules", year, scanned=True, looked_twice=True)
    table: list[tuple[Block | Total, str, Page]] = []
    side, group, all_blocks = "expense", [], []
    for number, page in pages.items():
        cells = page.amounts.get(heading)
        if cells is None:
            budget.skipped.append(number)
            continue
        beside = next((c for name, c in page.amounts.items() if name.startswith(("Recommend", "Estimate"))), {}) if heading.startswith("Adopted") else {}
        now = "revenue" if any(name.startswith("Actual") for name in page.amounts) else "expense"
        if now != side:
            side, group, all_blocks = now, [], []
        keys: list[tuple] = []
        for key in page.order:
            if key[0] == "department" and side == "expense":
                budget.names.setdefault(key[1], page.name(key))
            elif key[0] == "line" and key in cells:
                keys.append(key)
            elif key[0] == "total" and key in cells:
                if keys:
                    found = [department(number, side, keys, key, cells, beside)]
                    if len(keys) > 1 and not found[0].adds_up() and (rest := department(number, side, keys[1:], key, cells, beside)).adds_up():
                        found = [alone(number, side, keys[0], cells), rest]  # a tax above the first heading
                    table += [(block, page.name(key), page) for block in found]
                    group += found
                    all_blocks += found
                    keys = []
                else:
                    stated = fit(all_blocks if key[1] == "grand" else group, cells[key])
                    table.append((Total(number, page.name(key), stated or Decimal(0)), side if key[1] == "grand" else "", page))
                    group = []
        table += [(alone(number, side, key, cells), "", page) for key in keys]
    stack: list[tuple[Decimal, list[Line]]] = []
    grand = 0
    for item, name, page in table:
        total = item
        if isinstance(item, Block):
            amounts, stated = item.ways[0]
            for key, amount in zip(item.keys, amounts):
                if amount is not None:
                    budget.lines.append(line := Line(item.page, "A", key[1], key[2], page.name(key), amount, "", item.side))
                    stack.append((amount, [line]))
            if item.loose or stated is None:
                continue
            total = Total(item.page, name, stated)
        budget.totals.append(total)
        municipal_pdf._collapse(stack, total)
        grand += bool(item is total and total.matches and name and len(total.lines) == sum(x.side == name for x in budget.lines))
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    if grand != 2:
        budget.unread.append((0, "the lines of the whole table are not all in one printed total, for spending and for revenue"))
    return budget


def same_names(pages: dict[int, Page]) -> None:
    """Spells a name as most of the book does where a page has one letter of it wrong: "Contractua! Exp."."""
    book = Counter()
    for page in pages.values():
        book.update(page.name(key) for key in page.order)
    for page in pages.values():
        for key in page.order:
            name = page.name(key)
            near = max((n for n in book if len(n) == len(name) and sum(a != b for a, b in zip(n, name)) <= 1), key=lambda n: (book[n], n == name))
            if near != name and book[near] > 2 * book[name]:
                page.names[key] = Counter([near])


def read_scan(readings: dict[int, list[list[list[tuple]]]], year: str) -> MunicipalBudget:
    """The adopted budget in a scanned book, and the one of the year before."""
    pages = {n: Page([read_page(rows) for rows in ways]) for n, ways in sorted(readings.items())}
    same_names(pages)
    budget = add_up(pages, f"Adopted {year}", year)
    before = f"{int(year[:4]) - 1}-{year[2:4]}"
    budget.earlier = [add_up(pages, f"Budget {before}", before)]
    if not budget.earlier[0].problems():
        budget.remarks.append(f"the book also prints the budget of {before} in full; it is used here where the village has posted no adopted budget for that year")
    return budget


def own_total_only(budget: MunicipalBudget, pages: list[list[list[tuple]]]) -> bool:
    """Accepts a department with a printed total of its own that the book's larger totals leave out. Returns whether that is all that was wrong.

    The larger totals must be short by exactly that department, so that everything else in them is proven.
    """
    left_out = budget.uncovered
    failed = [t for t in budget.totals if not t.matches]
    if not left_out or not failed or len({(x.page, x.function) for x in left_out}) > 1:
        return False
    gap, page = sum(x.amount for x in left_out), left_out[0].page
    if not any(row and all(parse_amount(w[2]) == gap for w in row) for row in pages[page - 1]):
        return False
    for total in failed:
        at = next((i for i, x in enumerate(budget.lines) if x is total.after), -1)
        above = [x for x in budget.lines[:at + 1] if x.side == left_out[0].side]
        if not any(x is left_out[0] for x in above) or abs(sum(x.amount for x in above) - gap - total.amount) > municipal_pdf.ROUNDING:
            return False
        total.lines, total.off_by = above, total.amount - sum(x.amount for x in above)
    for total in failed:
        total.matches = True
    budget.totals.append(Total(page, budget.names.get(left_out[0].function, "a department"), gap, True, None, left_out))
    budget.uncovered = []
    function, listed = left_out[0].function, sum(x.amount for x in failed[-1].lines)
    budget.remarks.append(f"the book lists {gap:,} for {budget.names.get(function, 'a department')} (A{function}), but leaves it out of its larger totals; "
                          f"it is included here, so the lines add up to {listed:,}, where the book prints {failed[-1].amount:,}")
    summary = next((a for rows in pages for r in rows if r[0][2] == "Appropriations" and len(r) > 1 and (a := parse_amount(r[-1][2]))), None)
    if summary and summary != listed:
        budget.remarks.append(f"the summary from which the book works out its property tax has yet another total, {summary:,}, "
                              f"which is {abs(listed - summary):,} {'less' if summary < listed else 'more'} than the lines")
    return not budget.problems()


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    path = Path(path)
    shared = municipal_pdf.read(scan or path, year)
    if shared and len(shared.lines) >= FEWEST_LINES and not shared.problems():
        return None
    with pymupdf.open(scan or path) as doc:
        pages = [page_rows(page) for page in doc]
    if shared and own_total_only(shared, pages):
        return shared
    wanted = {n for n, rows in enumerate(pages, 1) if TABLE.search(" ".join(w[2] for r in rows[:4] for w in r))}
    if not any(w[2] == "Adopted" for n in wanted for r in pages[n - 1][:6] for w in r):
        return None  # a tentative budget
    budget = read_scan(_again(path, scan or path.parent.parent / "scans" / path.name, wanted, WAYS), year)
    return budget if len(budget.lines) >= FEWEST_LINES else None
