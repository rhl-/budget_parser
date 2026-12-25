"""The village of Larchmont's budget books of 2016-17 to 2018-19, which are scans, and of 2020-21.

The scans have two reports of two accounting programs. The "Budget Listing" (2016-17 and 2017-18) names the fund and the department above
its accounts and prints this year's budget last, in whole dollars. The "Budget Report" (2018-19) prints whole account codes,
and its adopted column stands among others. Both add up every group of accounts, every department and every side of a fund,
and the front of the book has what each fund spends and collects, so a misread figure shows.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf

from .. import municipal_pdf, scans
from ..municipal_pdf import MOST_PAGES_AGAIN, ROUNDING, Line, MunicipalBudget, Style, Total, _collapse, _straighten, parse_amount

# The 2020-21 book has text, but its account codes run into the names after them: A1-0000-1162-000-00Sales Tax.
RUN_TOGETHER = Style("dashed", r"\b[A-Z]\d-\d{4}-\d{4}-\d{3}-\d\d(?!\d)", r"^(?P<fund>[A-Z]\d)-(?P<function>\d{4})-(?P<object>\d{4})(?:-\d{3}-\d\d|\b)")
ONE = r"[\dlI|!\]O]"  # a digit, or what a scan makes of a 1 or a 0
ACCOUNT = re.compile(rf"^({ONE}{{4}})(?:[ .,]+({ONE}{{1,3}}))?(?= )")
# A1-3120-4072-000-00, though a scan can put a space anywhere and read the 1 of the fund as other strokes.
CODE = re.compile(rf"^\W*(?P<fund>[A-Z$])\$? ?[1lIJi|!\]]{{1,4}} ?-(?P<function>(?: ?{ONE}){{4}}) ?-(?P<object>(?: ?{ONE}){{4}}) ?-(?P<detail>(?: ?{ONE}){{3}}) ?-(?: ?{ONE}){{2}}")
DEPARTMENT = re.compile(r"^Department (\S+)(?: \W+)? (.+)$")
FUND = re.compile(r"^Fund (\S+) .*FUND")
TOTAL = re.compile(r"\bTOTA\S")
REPORT_TOTAL = re.compile(r"^(?:(?P<function>\S{4}) )?[A-Z]")
SUMMARY = re.compile(r"SUMMARY OF BUDGET BY FUNDS")
FUNDS = {"GENERAL": "A", "WATER": "F", "LIBRARY": "L", "SEWER": "S", "DEBT": "V"}
FIGURES = str.maketrans("$SsOoQ@BlI|]!", "5550008811111")  # letters that text recognition makes of digits
SCALE = 3  # pixels to a point, when a picture is looked at again
# How the numbers of the accounts are read again: at which size, and how dark a dot has to be to count as black.
CLEAR = ((150, 0), (200, 0), (240, 0), (180, 220), (200, 210), (200, 220), (220, 230), (250, 235))
CLEAR_MORE = ((170, 0), (220, 0), (260, 0), (300, 0), (170, 215), (260, 220), (300, 235))  # where those do not agree
ONE_FIGURE = 6.5  # points; a narrower word holds one or two figures


@dataclass
class Row:
    page: int
    label: str
    amount: Decimal | None  # in the adopted column
    printed: bool  # whether anything stands in that column
    words: int  # how many stand to the right of the names


def figure(words: list[tuple]) -> Decimal | None:
    """The amount in one cell. A lone mark that cannot be read is the 0 that these books print for nothing."""
    text = re.sub(r"[—–_=~'‘’“”:;*]", "", "".join(w[2] for w in words))
    if words[-1][1] - words[0][0] < ONE_FIGURE and not re.fullmatch(r"\d\d", text):
        return Decimal(0)
    minus = text.startswith("-") or text.endswith("-")
    text = text.strip("-.,").translate(FIGURES)
    cents = re.search(r"[.,](\d\d)$", text)
    text = re.sub(r"[.,]", "", text[:cents.start()] if cents else text)
    value = parse_amount(text.lstrip("0") or "0") if text.isdigit() else None
    return value if value is None else (-1 if minus else 1) * (value + Decimal(cents[1] if cents else 0) / 100)


HEADINGS = re.compile(r"[Ee]xpended|Actual|Adopt|Budget$|Requested|Proposed|Approved")


def turned(page, words: list[tuple]) -> int:
    """How far to turn a page so that the words found in it stand on ink."""
    def ink(turn):
        page.set_rotation((as_it_is + turn) % 360)
        picture = page.get_pixmap(colorspace="gray")
        return sum(picture.pixel(x, y)[0] < 128 for w in words for y in [int((w[1] + w[3]) / 2)] for x in range(int(w[0]), int(w[2]))
                   if x < picture.width and y < picture.height)
    as_it_is = page.rotation
    turn = max((0, 90, 270), key=ink)
    page.set_rotation(as_it_is)
    return turn


def has_minus(picture: pymupdf.Pixmap, box: tuple) -> bool:
    """Whether the last thing printed at the end of an amount is a dash, which text recognition misses when it is faint."""
    x0, y0, x1, y1 = (int(v * SCALE) for v in (box[2] - 2, box[1], box[2] + 9, box[3]))
    strokes: list[list[tuple]] = []  # ink with nothing beside it: the last figures, then perhaps the dash
    for x in range(x0, min(x1, picture.width)):
        dark = [(x, y) for y in range(y0, min(y1, picture.height)) if picture.pixel(x, y)[0] < 225]
        if dark and strokes and x - strokes[-1][-1][0] <= 2:
            strokes[-1] += dark
        elif dark:
            strokes.append(dark)
    if len(strokes) < 2:
        return False
    across, down = [x for x, _ in strokes[-1]], [y for _, y in strokes[-1]]
    in_the_middle = abs((max(down) + min(down)) / 2 - (y0 + y1) / 2) < 1.5 * SCALE
    return max(across) - min(across) >= SCALE and max(down) - min(down) < SCALE and in_the_middle


def page_lines(page, original=None) -> list[list[tuple]]:
    """The words of a page as (x0, x1, text) in printed rows. Nothing is cleaned here: a mark can be a misread 0.

    With the page of the scan itself, the minus signs behind its amounts are looked up in the picture.
    """
    words = page.get_text("words")
    if original and any(w[4] == "ACCOUNT" for w in words):
        turn = turned(original, words)
        original.set_rotation((original.rotation + turn) % 360)
        picture = original.get_pixmap(matrix=pymupdf.Matrix(SCALE, SCALE), colorspace="gray")
        original.set_rotation((original.rotation - turn) % 360)
        words = [(*w[:4], w[4] + "-") if re.search(r"\d{3}$", w[4]) and has_minus(picture, w) else w for w in words]
    words = [((w[1] + w[3]) / 2, w[0], w[2], w[4]) for w in words]
    rows, middle = [], None
    for y, x0, x1, text in sorted(_straighten(words)):
        if middle is None or y - middle >= 4:
            rows.append([])
            middle = y
        rows[-1].append((x0, x1, text))
    return [sorted(r) for r in rows]


def columns(rows: list[list[tuple]]) -> tuple[int, float, float, float] | None:
    """(row of the headings, where the names end, where the adopted column starts and ends)."""
    for i, row in enumerate(rows):
        heads = [w for w in row if HEADINGS.match(w[2])]
        if len(heads) >= 4 and not any(w[2].startswith("Adopt") for w in heads):
            heads += [w for w in rows[i + 1] if w[2].startswith("Adopt")]  # a page at an angle can break the row
        if len(heads) >= 5:
            adopted = max((n for n, w in enumerate(heads) if w[2].startswith("Adopt")), default=0)
            if adopted:
                x0, x1, _ = heads[adopted]
                return i, heads[0][0] - 40, max(heads[adopted - 1][1] + 3, x0 - 0.8 * (x1 - x0)), x1 + 5
    return None


def table(rows: list[list[tuple]], page: int) -> list[Row]:
    """The rows below the headings of a page."""
    found = columns(rows)
    if found is None:
        return []
    first, names, left, right = found
    out = []
    for row in rows[first + 1:]:
        cell = [w for w in row if w[0] >= left and w[1] <= right and re.search(r"\w|[-@$]", w[2])]
        label = " ".join(w[2] for w in row if w[0] < names)
        out.append(Row(page, label, figure(cell) if cell else None, bool(cell), sum(w[0] >= names for w in row)))
    return out


def _object(number: str, detail: str) -> str:
    """6000.661 for the principal of loan 661, but 4009 for account 4009.0."""
    number, detail = (re.sub(r"\s", "", x).translate(FIGURES) for x in (number, detail))
    return f"{number}.{detail}" if len(detail) == 3 and detail != "000" else number


def _name(text: str) -> str:
    """The name of an account or a department: no name has an exclamation mark, so that is an l, or a rule beside a slash."""
    text = re.sub(r"[!’]? ?/ ?[!’]?", "/", text.strip(" -.")).replace("!", "l")
    return re.sub(r"[’]", "", text)


def add_total(budget: MunicipalBudget, stack: list, row: Row) -> None:
    total = Total(row.page, row.label, row.amount)
    budget.totals.append(total)
    _collapse(stack, total)


def read_listing(tables: list[list[Row]], year: str, revenue_pages: set[int]) -> MunicipalBudget:
    """The Budget Listing: a line has only its object's number, and "Fund", "Department" and the headings say the rest."""
    budget = MunicipalBudget("budget-listing", year, scanned=True)
    stack, fund, function, heading = [], "", "", ""
    for rows in tables:
        for row in rows:
            side = "revenue" if row.page in revenue_pages else "expense"
            if m := FUND.match(row.label):
                fund = next((f for name, f in FUNDS.items() if name in row.label), m[1])
            elif m := DEPARTMENT.match(row.label):
                number = m[1].translate(FIGURES)
                function = "0000" if side == "revenue" else number
                if side == "expense":
                    budget.names.setdefault(function, _name(m[2]))
            elif row.label == "ACCOUNT" or not row.label and not row.printed:
                continue
            elif (m := ACCOUNT.match(row.label)) or TOTAL.search(row.label):
                if row.amount is None:
                    budget.unread.append((row.page, row.label))
                elif m:
                    name = _name(row.label[m.end():])
                    line = Line(row.page, fund, function, _object(m[1], m[2] or ""), name, row.amount, heading, side)
                    budget.lines.append(line)
                    stack.append((row.amount, [line]))
                else:
                    add_total(budget, stack, row)
            elif row.words > 3:
                budget.unread.append((row.page, row.label))
            elif row.label not in ("REVENUE", "EXPENSE"):
                heading = row.label
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def read_report(tables: list[list[Row]], year: str) -> MunicipalBudget:
    """The Budget Report: every line has its whole account code, and every other row with amounts is a total."""
    budget = MunicipalBudget("budget-report", year, scanned=True)
    stack, heading, waiting = [], "", ""
    for rows in tables:
        for row in rows:
            if waiting:  # its amounts stand a little lower than its code
                row = Row(row.page, f"{waiting} {row.label}", row.amount, row.printed, row.words)
                waiting = ""
            m = CODE.match(row.label)
            if m and not row.printed and row.words < 4:
                waiting = row.label
            elif not row.printed and row.words < 4:
                heading = row.label or heading
            elif row.amount is None and re.search("Prior|Actual", row.label) is None and row.label:
                budget.unread.append((row.page, row.label))
            elif m:
                function = _object(m["function"], "")
                line = Line(row.page, m["fund"].replace("$", "S") + "1", function, _object(m["object"], m["detail"]), _name(row.label[m.end():]), row.amount, heading,
                            "revenue" if function == "0000" else "expense")
                budget.lines.append(line)
                stack.append((row.amount, [line]))
            elif row.amount is not None:
                named = REPORT_TOTAL.match(row.label)
                if named is None or re.search(r"\d- ?\d{3}", row.label):
                    budget.unread.append((row.page, row.label))
                    continue
                add_total(budget, stack, row)
                number = (named["function"] or "").translate(FIGURES)
                if number.isdigit() and budget.totals[-1].lines and {x.function for x in budget.totals[-1].lines if x.amount} - {number}:
                    budget.unread.append((row.page, f"{row.label}: adds up lines of another department"))
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def compare_with_summary(budget: MunicipalBudget, page: int, rows: list[list[tuple]]) -> None:
    """Every fund must spend and collect what the front of the book says: spending, then revenue, savings used and property tax."""
    for row in rows:
        fund = FUNDS.get(row[0][2]) if len(row) > 2 and any(w[2] == "FUND" for w in row[1:3]) else None
        if fund is None:
            continue
        cells = [w[2] for w in row if re.fullmatch(r"-|\(?[\d,.]+\)?", w[2])]
        amounts = [parse_amount(c) for c in cells]
        for side, stated in (("expense", amounts[:1]), ("revenue", amounts[1:])):
            total = Total(page, f"{row[0][2]} FUND, {side} in the summary", sum(stated) if stated and None not in stated else Decimal(-1))
            total.lines = [x for x in budget.lines if (x.fund[0], x.side) == (fund, side)]  # A, or A1 in the report
            gap = total.amount - sum(x.amount for x in total.lines)
            total.matches = abs(gap) <= ROUNDING
            total.off_by = gap if total.matches else Decimal(0)
            budget.totals.append(total)


def read_pages(pages: dict[int, list[list[tuple]]], year: str) -> MunicipalBudget | None:
    """The budget from the words of every page."""
    tables, revenue, summary, report = [], set(), 0, False
    for number, rows in pages.items():
        title = [" ".join(w[2] for w in r) for r in rows[:14]]
        if SUMMARY.search(" ".join(title)):
            summary = summary or number
        elif any(t.startswith(("DATE", "TIME", "Account Number")) for t in title) and columns(rows):
            tables.append(table(rows, number))
            report |= any(t.startswith("Account Number") for t in title)
            if sum(t.count("Actual") for t in title) > 1:  # over earlier years' spending it says "Expended"
                revenue.add(number)
    if len(tables) < 20 or not summary:
        return None
    budget = read_report(tables, year) if report else read_listing(tables, year, revenue)
    compare_with_summary(budget, summary, pages[summary])
    return budget


def again(path: Path, scan: Path, numbers: set[int], dpi: int, wipe_rules: bool) -> dict[int, list[list[tuple]]]:
    """Some pages, read in another way. What was read is kept in a file beside the scan's copy."""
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
    with pymupdf.open(kept) as book, pymupdf.open(path) as pictures:
        return {n: page_lines(page, pictures[n - 1]) for n, page in zip(have, book) if n in numbers}


def faults(budget: MunicipalBudget) -> int:
    """Problems, and totals that were probably misread though a larger one proves their lines."""
    return len(budget.problems()) + len(budget.misprints())


def _letters(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def _alike(one: str, other: str) -> bool:
    return SequenceMatcher(None, _letters(one), _letters(other)).ratio() > 0.8


def _best_name(name: str, seen: Counter) -> str:
    """The commonest spelling of a name that was read in several ways, whatever the spaces, and of that the one with the fewest breaks."""
    votes = Counter()
    for other, count in seen.items():
        votes[_letters(other)] += count
    return max((n for n in seen if _alike(n, name)), key=lambda n: (votes[_letters(n)], -len(re.findall(r"[^A-Za-z&/]+", n)), seen[n]), default=name)


def codes_again(path: Path, scan: Path, pages: dict[int, float], dpi: int, dark: int) -> dict[int, tuple[str, str, list[tuple[str, str]]]]:
    """The department's number and name, and the numbers and names of the accounts, read from the left part of pages alone.

    pages gives where that part ends. Anything darker than dark, if given, is made black first, since the scan has parts of its figures in gray.
    What was read is kept in a file beside the scan's copy.
    """
    kept = scan.with_name(f"{scan.stem}.{dpi}-{dark}-codes.json")
    out = {int(n): (number, name, [tuple(x) for x in listed]) for n, (number, name, listed) in json.loads(kept.read_text()).items()} if kept.exists() else {}
    missing = {n: end for n, end in pages.items() if n not in out}
    black = bytes((0 if level < dark else 255) if dark else level for level in range(256))
    with pymupdf.open(path) as doc, pymupdf.open(scan) as copy:
        for n, end in missing.items():
            page = doc[n - 1]
            page.set_rotation((page.rotation + turned(page, copy[n - 1].get_text("words"))) % 360)
            picture = page.get_pixmap(dpi=dpi, colorspace="gray", clip=pymupdf.Rect(0, 0, end + 20, page.rect.height))
            image = b"P5 %d %d 255\n" % (picture.width, picture.height) + picture.samples.translate(black)
            done = subprocess.run(["tesseract", "-", "-", "--psm", "6", "--dpi", str(dpi)], input=image, capture_output=True, check=True,
                                  env={**os.environ, "OMP_THREAD_LIMIT": "1"}, timeout=300)
            out[n] = _codes(done.stdout.decode().splitlines())
    if missing:
        partial = kept.with_suffix(".part")
        partial.write_text(json.dumps(out))
        partial.replace(kept)
    return {n: out[n] for n in pages}


def _codes(text: list[str]) -> tuple[str, str, list[tuple[str, str]]]:
    lines = [re.sub(r"^\W+", "", t) for t in text]
    department = next(filter(None, map(DEPARTMENT.match, lines)), None)
    number, name = (department[1].translate(FIGURES), _name(department[2])) if department else ("", "")
    return number, name, [(_object(m[1], m[2] or ""), _name(t[m.end():])) for t in lines if (m := ACCOUNT.match(t))]


def agree_on_codes(budget: MunicipalBudget, readings: list[dict[int, tuple]]) -> None:
    """The totals prove the amounts of the listing, but nothing in it proves which accounts these belong to.

    So the number of every department and account is what most readings of the page say. Three have to agree, and more than on
    any other. The listing is in the order of these numbers, so one that is not must be misread.
    """
    lines: dict[int, list[Line]] = {}
    for x in budget.lines:
        lines.setdefault(x.page, []).append(x)
    seen: list[tuple[Line, Counter, Counter]] = []
    accounts: dict[str, Counter] = {}
    departments: dict[str, Counter] = {}
    for n, on_page in lines.items():
        functions, objects = Counter({on_page[0].function: 1}), [Counter({x.object: 1}) for x in on_page]
        names = Counter([budget.names.get(on_page[0].function, "")])
        described = [Counter({x.description: 1}) for x in on_page]
        for number, name, listed in (r[n] for r in readings if n in r):
            functions[number] += 1
            names[name] += 1
            after = 0
            for x, numbers, said in zip(on_page, objects, described):  # a reading can miss a line, or see one too many
                at = next((i for i in range(after, len(listed)) if listed[i][0] == x.object or _alike(listed[i][1], x.description)), None)
                if at is not None:
                    after = at + 1
                    numbers[listed[at][0]] += 1
                    said[listed[at][1]] += 1
        for x, numbers, said in zip(on_page, objects, described):
            if x.side == "expense":
                x.function = _most_said(budget, x, x.function, functions)
            x.description = _best_name(said.most_common(1)[0][0], said)
            seen.append((x, numbers, said))
        if on_page[0].side == "expense":
            departments.setdefault(on_page[0].function, Counter()).update(n for n in names.elements() if n)
    known: dict[str, set[str]] = {}  # numbers that nearly every reading gives, by the name beside them
    for x, numbers, _ in seen:
        number, votes = numbers.most_common(1)[0]
        if votes > 0.7 * numbers.total() and votes > 2:
            known.setdefault(_letters(x.description), set()).add(number)
    for x, numbers, said in seen:
        # The accounts of a department have the same numbers in every other, which decides where the readings differ.
        elsewhere = known.get(_letters(x.description), set()) & set(numbers)
        x.object = elsewhere.pop() if len(elsewhere) == 1 else _most_said(budget, x, x.object, numbers)
        accounts.setdefault(x.object, Counter()).update(said)
    for x in budget.lines:
        x.description = _best_name(x.description, accounts[x.object])
    budget.names = {f: _best_name(names.most_common(1)[0][0], names) for f, names in departments.items() if names}
    for x, y in zip(budget.lines, budget.lines[1:]):
        if (x.fund, x.side) == (y.fund, y.side) and (x.function, x.object) > (y.function, y.object):
            budget.unread.append((y.page, f"{y.function} {y.object} stands behind {x.function} {x.object}, so one of them is misread"))


def _most_said(budget: MunicipalBudget, line: Line, first: str, seen: Counter) -> str:
    said = Counter({number: votes for number, votes in seen.items() if re.fullmatch(r"\d{4}(\.\d{3})?", number)}).most_common(2)
    if not said or said[0][1] < 3 or len(said) > 1 and said[1][1] == said[0][1]:
        budget.unread.append((line.page, f"{line.description}: its account was read as {', '.join(sorted(seen))}"))
        return first
    return said[0][0]


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    if scan is None:
        with pymupdf.open(path) as doc:
            front = municipal_pdf.page_rows(doc[0])
            if municipal_pdf.find_style(doc) or sum(bool(re.search(RUN_TOGETHER.sign, page.get_text())) for page in doc) < 5:
                return None  # the shared reader reads the other books that have text
        budget = municipal_pdf.read(path, year, RUN_TOGETHER)
        compare_with_summary(budget, 1, front)
        return budget
    with pymupdf.open(scan) as doc, pymupdf.open(path) as pictures:
        pages = {n: page_lines(page, pictures[n - 1]) for n, page in enumerate(doc, 1)}
    best = read_pages(pages, year)
    for dpi, wipe_rules in scans.SECOND if best else ():
        bad = {n for n in best.bad_pages() if n}
        if not faults(best) or len(bad) > MOST_PAGES_AGAIN:
            break
        for number, rows in again(path, scan, bad, dpi, wipe_rules).items():
            now = read_pages(pages | {number: rows}, year)
            if now and faults(now) < faults(best) and len(now.lines) >= len(best.lines):
                pages[number], best = rows, now
    if best and best.style == "budget-listing" and not faults(best):
        ends = {n: columns(pages[n])[1] for n in {x.page for x in best.lines}}
        readings = [codes_again(path, scan, ends, *way) for way in CLEAR]
        agreed = deepcopy(best)
        agree_on_codes(agreed, readings)
        if open_pages := {n: ends[n] for n, _ in agreed.unread}:
            agreed = deepcopy(best)
            agree_on_codes(agreed, readings + [codes_again(path, scan, open_pages, *way) for way in CLEAR_MORE])
        return agreed
    return best
