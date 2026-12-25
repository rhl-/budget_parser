"""The Town of Yorktown's budget books, printed by the KVS accounting program.

What the town's website lists as the adopted budgets of 2011 to 2013, 2015, 2019 and 2021 to 2023 are preliminary budgets:
the cover says so, and the column headed "FINAL" is empty. But every book prints the original budget of the year before beside
its own, which is the budget the town adopted for that year. So

* a book whose final column is empty gives the adopted budget of the year before, and never its own;
* an adopted book that follows a preliminary one gives that year too, as `earlier`.

The books to 2022 are scans; so far only that of 2020 adds up. Their totals are the proof of every amount: where a department does not add up, the amounts of that
department are read again, each cell by itself, and another reading of a cell is taken only if the total then matches exactly.
"""
from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal
from itertools import combinations, product
from pathlib import Path

import pymupdf

from .. import municipal_pdf, scans
from ..municipal_pdf import Line, MunicipalBudget, Total

KVS = next(s for s in municipal_pdf.STYLES if s.name == "kvs")
ORIGINAL = replace(KVS, called="Original")
ONLY_PRELIMINARY = {"2011", "2012", "2013", "2015", "2019", "2021", "2022", "2023"}  # the years for which the town publishes no adopted book
OF_THE_YEAR_BEFORE = ("the town's website lists this file as its adopted {} budget, but it is the preliminary one, with an empty column for the final amounts; "
                      "what is read here is the {} budget as adopted, which it prints beside it")
FROM_THE_NEXT = "the {} budget is also read from this book, which prints it beside its own, because the town publishes only the preliminary budget of that year"


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    book, before = Scan(path, scan) if scan else None, str(int(year) - 1)
    if book and not book.pages:
        return None

    def column(heading: str, of: str) -> MunicipalBudget | None:
        return book.budget(heading, of) if book else municipal_pdf.read(path, of, ORIGINAL if heading == "Original" else KVS)
    budget = None if book and book.is_empty("FINAL") else column("FINAL", year)
    if budget is None or not any(x.amount for x in budget.lines):
        budget = column("Original", before)
        budget.remarks.append(OF_THE_YEAR_BEFORE.format(year, before))
    elif before in ONLY_PRELIMINARY and not (past := column("Original", before)).problems() and past.lines:
        budget.earlier = [past]
        budget.remarks.append(FROM_THE_NEXT.format(before))
    return budget


# ---- scans

CODE = re.compile(r"^(?:[^\w$§¥&]|_)*([A-Za-z0-9$§¥&]{0,3}?)[.,:; ]*(\d{4,5})[.,:; ]+(\d{4,5}|\d{3}%)(?:[.,:; ]+(\d{4}))?(?=[^A-Za-z0-9,]|$)")
ACCOUNT = re.compile(r"\d{4}(\.\d{4})?")
LETTERS = str.maketrans("$§5¥1086&4", "SSSYIOBGAA")  # what the letter of a fund can be taken for
CENTS = re.compile(r"(\(?)[^\d(]*(\d{1,3}(?:[.,:; ]?\d{3})*)[.,:;-](\d\d)\W*")
DEPARTMENT = re.compile(r"^Dept ?(\d{4})\b\W*(.*)")
DEPARTMENT_TOTAL = re.compile(r"^\W*T[a-z]{2,3}[l1!]? ?D.pt\D?(\d{4})(?!\d)")
TOTAL = re.compile(r"\W*(Tota[l1!]|T[a-z]{2,3}[l1!]? ?D.pt|Grand)")
WAYS = ((400, True, 5), (300, True, 8), (600, True, 5), (240, True, 8), (400, False, 5))  # how a column is read again: at which size, whether without ruled lines, and with what margin
WIDTH = 46  # points a column takes
NEAR = 12  # points an amount may stand off the edge of its column
MOST_CHANGES = 3  # cells of one department that may have to be read differently


@dataclass
class Row:
    page: int
    y: float  # its height on the page, before the page was straightened
    height: float  # the same at its account code, since a page can lie at an angle
    right: float  # the right edge of the wanted column
    label: str
    amount: Decimal | None
    code: tuple[str, str, str] | None = None
    others: list[Decimal] = field(default_factory=list)  # every amount of the row
    change: Decimal | None = None  # percent, from the original budget of the year before to the new one, as the last column prints it

    def fits(self, amount: Decimal) -> int:
        """With how many other amounts of its row an amount makes the percentage printed there. The same misreading can happen twice."""
        def percent(old, new):
            return (new - old) / old * 100 if old else 0 if not new else None
        return 0 if self.change is None else sum(any(
            (p := percent(*pair)) is not None and abs(p - self.change) < Decimal("0.011") for pair in ((amount, other), (other, amount))) for other in self.others)


def money(text: str) -> Decimal | None:
    """An amount as these books print them, always with cents. Other marks around it are dirt."""
    m = CENTS.fullmatch(text) or re.fullmatch(r"()(\d+)(00)", text)  # the point is easily lost
    if not m:
        return None
    value = Decimal(re.sub(r"\D", "", m[2]) + "." + m[3])
    return -value if m[1] and text.rstrip().endswith(")") else value


def dollars(amount: Decimal | None) -> Decimal | None:
    """A budget is in whole dollars, with a rare half, so other cents are misread."""
    return amount if amount is None or amount % 1 in (0, Decimal("0.5")) else Decimal(int(amount))


def rows_of(page) -> list[list[tuple]]:
    """The printed rows, each word as (x0, x1, text, y)."""
    words = [((w[1] + w[3]) / 2, w[0], w[2], w[4], (w[1] + w[3]) / 2) for w in page.get_text("words")]
    rows, last = [], None
    for y, x0, x1, text, printed in sorted(municipal_pdf._straighten(words)):
        if last is None or y - last >= 4:
            rows.append([])
            last = y
        rows[-1].append((x0, x1, text, printed))
    return [sorted(r) for r in rows]


def text_of(row: list[tuple]) -> str:
    return " ".join(w[2] for w in row)


def edge(rows: list[list[tuple]], heading: str) -> float | None:
    """The right edge of the column under a heading."""
    found = [w[1] for r in rows[:12] for w in r if re.sub(r"\W", "", w[2]).upper() == heading.upper()]
    return found[0] if len(found) == 1 else None


def parse_page(rows: list[list[tuple]], number: int, right: float) -> list[Row]:
    out = []
    start = next((i for i, r in enumerate(rows) if re.match(r"(Dept|Fund|Tota[l1!]|Grand) ?\w", text_of(r)) or CODE.match(text_of(r))), len(rows))
    for row in rows[start:]:
        first = next((i for i, w in enumerate(row) if w[0] > 150 and money(w[2]) is not None), len(row))
        label = re.sub(r"(?<=\.\d{3}),(?=\d )|(?<=[A-Z]\.\d\d)\.(?=\d\d\.)", "", text_of(row[:first]))
        amounts = [(x1, y, v) for _, x1, text, y in row[first:] if (v := money(text)) is not None]
        m = CODE.match(label)
        total = re.match(TOTAL, label)
        if not (m and amounts) and not total:  # the years over the columns look like an account too
            if (named := DEPARTMENT.match(label)) or not amounts and label:
                out.append(Row(number, 0, 0, right, label, None, ("Dept", named[1], named[2]) if named else None))
            continue
        here = [v for x, _, v in amounts if abs(x - right) < NEAR]
        x, y = row[0][0], row[0][3]
        near = min(amounts, key=lambda a: abs(a[0] - right), default=(x, y, None))
        code = (m[1].upper().translate(LETTERS), m[2], m[3] + (f".{m[4]}" if m[4] else "")) if m else None
        out.append(Row(number, near[1], y, right, label[m.end():].strip() if m else label, dollars(here[0]) if len(here) == 1 else None, code,
                       [v for *_, v in amounts], Decimal(f"{printed[1]}.{printed[2]}") if (printed := re.search(r"(-?\d+)[.:](\d\d)%", text_of(row[-3:]))) else None))
    return out


class Scan:
    def __init__(self, path: Path, copy: Path):
        self.path = path
        with pymupdf.open(copy) as doc:
            pages = [(n, rows_of(p)) for n, p in enumerate(doc, 1)]
        self.pages = [(n, rows) for n, rows in pages if any(re.search("Account Table", text_of(r)) for r in rows[:8])]
        self.codes: dict[int, list[tuple[float, tuple[str, str]]]] = {}
        self.cells: dict[tuple, list[tuple[float, Decimal]]] = {}

    def rows(self, heading: str) -> list[Row]:
        edges = {n: edge(rows, heading) for n, rows in self.pages}
        usual = sorted(e for e in edges.values() if e)
        if not usual:
            return []
        middle = usual[len(usual) // 2]
        out = []
        for n, rows in self.pages:  # a heading can be read beside its place, so the edge is the one that more amounts keep to
            tried = [parse_page(rows, n, right) for right in (edges[n] or middle, middle)]
            out += max(tried, key=lambda found: sum(r.amount is not None for r in found))
        return out

    def is_empty(self, heading: str) -> bool:
        """Whether a column holds nothing but blanks and zeros, some of which are misread."""
        amounts = [r.amount for r in self.rows(heading) if r.code and r.code[0] != "Dept" or r.amount is not None]
        return sum(bool(a) for a in amounts) < len(amounts) / 10

    def budget(self, heading: str, year: str) -> MunicipalBudget:
        rows = self.rows(heading)
        budget = MunicipalBudget("kvs-scan", year, scanned=True, looked_twice=True)
        budget.names = {r.code[1]: r.code[2] for r in rows if r.code and r.code[0] == "Dept" and r.code[2]}
        budget.columns[heading] = len(self.pages)
        if any(r.amount for r in rows):
            for row in rows:
                if row.code and row.code[0] != "Dept":
                    row.code = (row.code[0], *most_read(row.code[1:], self.code_again(row)))
            settle(rows, self.again)
            mend_accounts([r for r in rows if r.code and r.code[0] != "Dept"])
        add_up(budget, rows)
        return budget

    def again(self, row: Row) -> list[Decimal]:
        """What other readings of its column make of one cell."""
        key = (row.page, round(row.right))
        if key not in self.cells:
            self.cells[key] = [(y, dollars(amount)) for way in WAYS for y, text in self._column(row.page, row.right - WIDTH, row.right, *way, "0123456789.,()")
                               if (amount := money(text)) is not None]
        return [amount for y, amount in self.cells[key] if abs(y - row.y) < 4]

    def code_again(self, row: Row) -> list[tuple[str, str]]:
        """What other readings of the account codes make of one of them, without the letters of the fund."""
        if row.page not in self.codes:
            left, right = self.code_column(row.page)
            self.codes[row.page] = [(y, (m[2], m[3] + (f".{m[4]}" if m[4] else ""))) for way in WAYS[:2]
                                    for y, text in self._column(row.page, left, right, *way, "ABCDFGHIJLMOPRSWY0123456789.") if (m := CODE.match(text))]
        return [code for y, code in self.codes[row.page] if abs(y - row.height) < 4]

    def code_column(self, page: int) -> tuple[float, float]:
        rows = next(rows for n, rows in self.pages if n == page)
        coded = [r[0] for r in rows if CODE.match(r[0][2])]
        return min((w[0] for w in coded), default=20) - 6, max((w[1] for w in coded), default=100) + 1

    def _column(self, page: int, left: float, right: float, dpi: int, wipe_rules: bool, margin: int, letters: str) -> list[tuple[float, str]]:
        """One column of a page, read by itself and as nothing but the given characters: (height on the page, text)."""
        with pymupdf.open(self.path) as doc:
            box = pymupdf.Rect(left, 0, right + margin, doc[page - 1].rect.height)
            picture = doc[page - 1].get_pixmap(dpi=dpi, colorspace="gray", clip=box)
            picture.set_dpi(dpi, dpi)
            image = scans._without_rules(picture) if wipe_rules else picture.tobytes("pgm")
        done = subprocess.run(["tesseract", "-", "-", "--psm", "6", "--dpi", str(dpi), "-c", "textonly_pdf=1", "-c", f"tessedit_char_whitelist={letters}", "pdf"],
                              input=image, capture_output=True, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"}, timeout=60)
        with pymupdf.open(stream=done.stdout, filetype="pdf") as doc:
            return [((w[1] + w[3]) / 2, w[4]) for w in doc[0].get_text("words")]


def most_read(first: tuple[str, str], others: list[tuple[str, str]]) -> tuple[str, str]:
    """A code as most readings have it; the first one where they do not agree."""
    votes = Counter(code for code in (first, *others) if re.fullmatch(r"\d{4}/\d{4}(\.\d{4})?", "/".join(code)))
    best = votes.most_common(2)
    return best[0][0] if best and (len(best) == 1 or best[0][1] > best[1][1] or best[0][0] == first) else first


def level(row: Row) -> int:
    """0 for an account, more for a total: a group's is part of its department's, which is part of the grand total."""
    if row.code:
        return 0
    return next((n for n, name in ((1, r"Group"), (2, r"D.pt"), (3, r"Fund")) if re.search(name, row.label[:14])), 4)


def blocks(rows: list[Row]):
    """(rows added up, their total), with the departments' totals standing for their lines in the grand totals."""
    stack: list[Row] = []
    for row in rows:
        if row.code and row.code[0] == "Dept" or not row.code and not re.match(TOTAL, row.label):
            continue
        parts = []
        if height := level(row):
            named = DEPARTMENT_TOTAL.match(row.label)  # where the total above was not read, its lines wait for the grand total
            while stack and level(stack[-1]) < height and not (named and parts and stack[-1].code and stack[-1].code[1] != parts[0].code[1]):
                parts.insert(0, stack.pop())
            yield parts, row
        if height < 4:
            stack.append(row)
        else:
            stack.clear()


def settle(rows: list[Row], again) -> None:
    """Mends codes and amounts that were misread, where the book itself shows what they are."""
    mend_codes(rows)
    for parts, total in blocks(rows):
        if adds_up(parts, total):
            continue
        cells = [*(p for p in parts if not level(p)), total]
        readings = [Counter([c.amount] * (c.amount is not None) + again(c)) for c in cells]
        fixed = sum((abs(p.amount or 0) for p in parts if level(p)), Decimal(0))
        first = [c.amount for c in cells]
        voted = [found.most_common(1)[0][0] if found else None for found in readings]
        change = doubtful = None
        for guess in (0, 1, 2):  # what was read, and then what it may have been taken for
            choices = [set(found) | {b for a in found for b in misreadings(a, guess)} for found in readings]
            # The percentage on its row speaks for one of them.
            proven = [max(found, key=lambda a: (c.fits(a), of[a]), default=None) for c, found, of in zip(cells, choices, readings)]
            for amounts in (first, voted, proven):
                change = fewest_changes(amounts, {i: found - {amounts[i]} for i, found in enumerate(choices)}, fixed, lambda i, amount: cells[i].fits(amount) > cells[i].fits(amounts[i] or 0))
                if change is not None:
                    change = dict(enumerate(amounts)) | change
                    if not any(old is not None and c.fits(change[i]) < c.fits(old) for i, (c, old) in enumerate(zip(cells, first))):
                        break
                    doubtful = doubtful or change  # it takes an amount that its row's percentage bears out for a wrong one
                    change = None
            if change is not None:
                break
        for i, amount in (change or doubtful or {}).items():
            cells[i].amount = amount


def misreadings(amount: Decimal, how: int) -> set[Decimal]:
    """What an amount may really be: a 1 in front is taken for a 4 or a 7 (1), and specks before it for a digit (2)."""
    text = str(abs(amount))
    likely = {text, text[1:]} if how == 2 and re.match(r"\d[1-9]\d", text) else {text}
    sign = -1 if amount < 0 else 1
    return {sign * Decimal(t) for t in likely | {re.sub(r"^[47](?=\d)", "1", t) for t in likely if how}}


def adds_up(parts: list[Row], total: Row) -> bool:
    return None not in [p.amount for p in (*parts, total)] and abs(sum(value(p) for p in parts)) == abs(total.amount)


def value(row: Row) -> Decimal:
    """The totals of revenue are printed as negative, its lines are not."""
    return abs(row.amount) if level(row) else row.amount


def fewest_changes(amounts: list[Decimal | None], choices: dict[int, set[Decimal]], fixed: Decimal = Decimal(0),
                   fits=lambda i, amount: False) -> dict[int, Decimal] | None:
    """The fewest cells, by number, to read differently so that all but the last add up to the last. None if there is no one answer.

    Of several answers, the one counts whose every change fits the percentage printed on its row.
    """
    missing = [i for i, a in enumerate(amounts) if a is None]
    if any(not choices[i] for i in missing):
        return None
    others = [i for i in choices if choices[i] and i not in missing]
    for count in range(MOST_CHANGES + 1):
        if len(others) ** count > 200_000:
            break
        found = []
        for picked in combinations(others, count):
            cells = [*missing, *picked]
            for values in product(*(choices[i] for i in cells)):
                now = dict(zip(cells, values))
                *lines, total = [now.get(i, a) for i, a in enumerate(amounts)]
                if abs(fixed + sum(lines)) == abs(total) and now not in found:
                    found.append(now)
        if found:
            proven = [f for f in found if all(fits(i, a) for i, a in f.items())]
            return found[0] if len(found) == 1 else proven[0] if len(proven) == 1 else None
    return None


def mend_codes(rows: list[Row]) -> None:
    """Every page is of one fund, and every account stands under the heading and above the total of its department."""
    pages: dict[int, list[Row]] = {}
    for row in rows:
        if row.code and row.code[0] != "Dept":
            pages.setdefault(row.page, []).append(row)
    for page in pages.values():
        fund = Counter(r.code[0] for r in page).most_common(1)[0][0]
        for row in page:
            row.code = (fund, *row.code[1:])
    among = []
    for row in rows:
        if row.code and row.code[0] == "Dept" and among and row.code[1] not in {r.code[1] for r in among}:
            among = []  # the total of the department above was not read
        if row.code:
            among.append(row)
        elif m := DEPARTMENT_TOTAL.match(row.label):
            printed = Counter([m[1], *(r.code[1] for r in among)]).most_common(1)[0][0]
            for r in among:
                r.code = (r.code[0], printed, r.code[2])
            among = []
        elif re.match(r"\W*Grand", row.label):
            among = []


def mend_accounts(rows: list[Row]) -> None:
    """The accounts of a department are printed in order. One that breaks it is mended where the rest of the book shows what it is.

    That is the account that the same name has in other departments, or a further digit group of the account above it.
    """
    def named(row):
        return re.sub(r"\W", "", row.label)
    usual: dict[str, Counter] = {}
    for row in rows:
        usual.setdefault(named(row), Counter())[row.code[2]] += 1
    for before, row, after in zip([None, *rows], rows, [*rows[1:], None]):
        above = before.code[2] if before and before.code[:2] == row.code[:2] else ""
        below = after.code[2] if after and after.code[:2] == row.code[:2] else "~"
        if ACCOUNT.fullmatch(row.code[2]) and above < row.code[2] and (row.code[2] <= below or below <= above):
            continue
        candidates = [a for a, n in usual[named(row)].most_common() if n > 1] + [f"{above[:4]}.{row.code[2]}"] * row.code[2].startswith("00")
        for account in candidates:
            if ACCOUNT.fullmatch(account) and above < account < below:
                row.code = (*row.code[:2], account)
                break


def add_up(budget: MunicipalBudget, rows: list[Row]) -> None:
    made: dict[int, list[Line]] = {}
    for parts, total in blocks(rows):
        for part in parts:
            if not level(part):
                fund, function, account = part.code
                if part.amount is None or not ACCOUNT.fullmatch(account) or any((x.fund, x.function, x.object) == part.code for x in budget.lines[-60:]):
                    budget.unread.append((part.page, f"{'.'.join(part.code)} {part.label}"))
                line = Line(part.page, fund, function, account, part.label, part.amount or Decimal(0), "", "revenue" if function == "0000" else "expense")
                made[id(part)] = [line]
                budget.lines.append(line)
        lines = [x for p in parts for x in made.get(id(p), [])]
        made[id(total)] = lines
        budget.totals.append(Total(total.page, total.label, total.amount or Decimal(0), False, lines[-1] if lines else None, lines))
        # The totals it adds up, and the lines under them too: a wrong one must not hide behind a right one.
        budget.totals[-1].matches = adds_up(parts, total) and abs(sum(x.amount for x in lines)) == abs(total.amount)
    for fund in dict.fromkeys(x.fund for x in budget.lines):
        spent, raised = ([x for x in budget.lines if x.fund == fund and x.side == side] for side in ("expense", "revenue"))
        amount = sum(x.amount for x in spent)
        budget.totals.append(Total(raised[-1].page if raised else 0, f"fund {fund}, whose revenue must equal its spending", amount,
                                   amount == sum(x.amount for x in raised), (raised or spent)[-1], raised))
    covered = {id(x) for t in budget.totals for x in t.lines}
    budget.uncovered = [x for x in budget.lines if id(x) not in covered]
