"""White Plains prints its spending by expense type for the whole city, and by department only in the ordinances that adopt it.

Those ordinances, near the end of every book, are the budget itself: one for each fund. Each lists, for every
department, what is adopted for pay, benefits, supplies and so on, with a total for the department, for the part of
the government it belongs to, and for the fund; then where the money comes from, with a total that must be the same.
The money for the general fund is listed there by kind only. An earlier table has every source, and where that table
adds up to the same total, its lines are taken instead. Nearly all the books are scans, so a page on which something does
not add up is read again in other ways.
"""
from __future__ import annotations

import difflib
import re
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable
from decimal import Decimal
from itertools import combinations
from pathlib import Path

import pymupdf

from .. import scans
from ..municipal_pdf import OTHER_REVENUE, SPECKS, Line, MunicipalBudget, Total, _collapse, _straighten, page_rows, parse_amount

FIRST = re.compile(r"ADOPTING THE TAX BUDGET", re.I)
TITLE = re.compile(r"BUDGET FOR (?:THE )?(GENERAL) FUND|(?:THE )?([A-Z][A-Z -]*?) FUND FOR (?:THE )?FISCAL YEAR")
YEARS = re.compile(r"(?:day of July|July 1),? (20\d\d)", re.I)  # the day each ordinance takes effect
FOOTER = re.compile(r"City of White Plains\W+20\d\d|\bBudget Book\b|\bPage \d+$|^\W*\d{1,3}\W*$", re.I)
LAST_FUND = "Debt service"
ROW_HEIGHT = 5  # points
LINE = 13  # the most, in points, that a line of a wrapped name stands from its amounts
WAYS = (*scans.SECOND, (600, True), (200, True))  # to read a picture again; the older books are worn copies
MOST_SWAPS = 40
MOST_PAGES = 40  # from the first ordinance to the last one
DEPARTMENT = re.compile(r"C[o0]de\W+(?P<function>\d{3,4})\b\W*(?P<name>.*)")
NAMELESS = re.compile(r"(GENERAL )?(ADMINISTRATION|OPERATIONS)")  # says nothing without the part of the government it is in
SPENDING = re.compile(r"(?:Total )?Expen(?:ses|ditures)\W*$", re.I)
RAISING = re.compile(r"(?:Less Estimated |Estimated )?Revenues\W*$", re.I)
ACCOUNT = re.compile(r"(?P<object>\d{5}|[^\W\d_]?[^\s\w]?\d?[.,]?\d{3})\W*(?:\d{3}\b\W*)? (?P<name>[A-Z(].*)")
AFTER = re.compile(r"(?:^|\W)2\.? ?(No portion|For purposes|Appropriations from|This ordinance|The appropriations)", re.I)  # the second section of an ordinance
WHOLE = re.compile(r"(GROSS|SUBTOTAL|TOTAL\W*$|TOTAL (ESTIMATED )?(EXPEN|REVENUE)|$)", re.I)
TAX = re.compile(r"TAX LEVY", re.I)

# What a department does, in the State Comptroller's groups. The first match wins.
DEPARTMENTS = tuple((re.compile(words), group) for words, group in (
    (r"BUILDING MAINT|WORKS ADMIN|ENGINEERING|GARAGE AND", "General government"),
    (r"PUBLIC SAFETY|POLICE|FIRE|TRAFFIC|BUILDING DEP|^BUILDING$", "Public safety"),
    (r"PARKING|GARAGE|HIGHWAY|STREET", "Transportation"),
    (r"LIBRARY|RECREATION|PARKS|YOUTH", "Culture and recreation"),
    (r"SANITATION|STORM|SEWER|REFUSE", "Sanitation"),
    (r"WATER", "Utilities"),
    (r"PLANNING|ZONING|COMMUNITY", "Community services"),
    (r"HOUSING|URBAN RENEWAL", "Economic development"),
    (r"DEBT", "Debt service"),
))
# What is bought, where the comptroller reports it apart from the departments.
PURPOSES = ((re.compile(r"^Employee Benefits", re.I), "Employee benefits"),
            (re.compile(r"Transfer|Contribution|^To |Other Financial Uses", re.I), "Transfers to other funds"))
SOURCES = tuple((re.compile(words, re.I), group) for words, group in (
    (r"Appropriat", "Savings from earlier years"),
    (r"^Tax Related|BID |Assessment", "Other property charges"),
    (r"Tax Levy|Uncollected", "Property tax"),
    (r"Sales|Use Tax", "Sales and use taxes"),
    (r"State|Intergov|Environmental Fac", "State aid"),
    (r"Federal", "Federal aid"),
    (r"Contribution|Transfer", "Transfers from other funds"),
    (r"Charge|Licens|Services", "Fees and charges"),
    (r"", OTHER_REVENUE),
))

# The table of every source has its own headings, and some names under them say more.
SCHEDULE = re.compile(r"SOURCES? OF REVENUE", re.I)
SCHEDULE_FIRST = re.compile(r"Property Tax Levy \W*\d", re.I)
SCHEDULE_LAST = re.compile(r"Total Revenue(s| Source)\W*$", re.I)
SCHEDULE_PAGES = 7
SCHEDULE_GROUPS = tuple((re.compile(heading, re.I), re.compile(words, re.I), group) for heading, words, group in (
    (r"", r"^Appropriat|^Apprtd|^Prior Year Encumb", "Savings from earlier years"),
    (r"^TAXES", r"Tax Levy|^Property Tax(?! Interest)|Uncollected|Prior Year|^Pr Yr", "Property tax"),
    (r"^TAXES", r"^Sales|Hotel|Utility|Cannabis", "Sales and use taxes"),
    (r"^TAXES", r"", "Other property charges"),
    (r"^INTERGOV", r"^Federal|FEMA|HUD|Community Dev|Justice Vest|DOJ|F\.?B\.?I|Senior|Nutrition|Commodity", "Federal aid"),
    (r"^INTERGOV", r"", "State aid"),
    (r"^(CHARGES|LICENSES)", r"", "Fees and charges"),
    (r"", r"", OTHER_REVENUE),
))


def spending_group(department: str, section: str, description: str) -> str:
    """The comptroller's group for a line: by what is bought, then by the department's name, then by the heading it stands under."""
    named = next((group for pattern, group in PURPOSES if pattern.search(description)), None)
    return named or next((group for name in (department, section) for pattern, group in DEPARTMENTS if pattern.search(name.upper())), "General government")


def _figure(text: str) -> str:
    """An amount without the specks around it, and with commas where a scan reads points."""
    if re.fullmatch(r"[-—–~_]+", text):
        return "-"
    text = SPECKS.sub("", text)
    return text.replace(".", ",") if re.fullmatch(r"\$?\(?\d{1,3}([.,]\d{3})+\)?", text) else text


def _cells(row: list[tuple]) -> tuple[str, list[Decimal]]:
    """The label of a row and the amounts after it. A scan can split an amount at its comma."""
    words: list[tuple] = []
    for n, (x0, x1, text, *_) in enumerate(row):
        text = _figure(text) if n else text
        if len(words) > 1 and x0 - words[-1][1] < 12 and re.fullmatch(r"\$?\d{1,3}(,\d{3})*", words[-1][2]) and re.fullmatch(r"\d{3}(,\d{3})*", text):
            before = words.pop()
            x0, text = before[0], f"{before[2]},{text}"
        words.append((x0, x1, text))
    amounts: list[Decimal] = []
    coded = bool(words and re.fullmatch(r"\S?[.,]?\d{3}\W*|\d{5}\W*", words[0][2]))
    while len(words) > (2 if coded and len(words) > 1 and words[1][2] == "-" else coded):
        amount = parse_amount(words[-1][2])
        if amount is None and re.search(r"[A-Za-z0-9]", words[-1][2]) and words[-1][2] != "S":
            break
        words.pop()
        if amount is not None:
            amounts.insert(0, amount)
    return " ".join(w[2] for w in words), amounts


def _rows(page) -> list[list[tuple]]:
    """The words of a page read from its picture, as (left, right, text, height on the page), in printed rows."""
    words = [((w[1] + w[3]) / 2, w[0], w[2], w[4]) for w in page.get_text("words")]
    rows, top = [], None
    for middle, *word in sorted(_straighten(words)):
        if top is None or middle - top >= ROW_HEIGHT:
            rows.append([])
            top = middle
        rows[-1].append((*word, middle))
    return [sorted(row) for row in rows]


def parse(pages: dict[int, list[list[tuple]]], year: str, words: Counter | None = None) -> MunicipalBudget:
    """The ordinances on these pages, given as rows of words. The words of the rest of the book, counted, help to mend names."""
    budget = MunicipalBudget("ordinances", year, detail="department")
    years: Counter = Counter()
    lines = budget.lines
    fund = heading = section = side = code = item = ""
    table = False
    run: list[Line] = []  # lines no total has added up yet
    part: list[Line] = []  # lines since the last part of the government was added up
    whole: dict[str, Total] = {}  # the fund's last total on each side

    def add(page, label, amount, added) -> Total:
        total = Total(page, label, amount, amount == sum(x.amount for x in added), added[-1] if added else None)
        total.lines = list(added) if total.matches else []
        budget.totals.append(total)
        return total

    def finish(page):
        nonlocal table
        if table:
            if not {"expense", "revenue"} <= whole.keys():
                budget.unread.append((page, f"{fund}: no total of its {'revenue' if 'expense' in whole else 'spending'}"))
            else:
                add(page, f"{fund}: revenue, which should equal its spending of {whole['expense'].amount:,}", whole["revenue"].amount, [x for x in lines if (x.fund, x.side) == (fund, "expense")])
        table = False
        whole.clear()
        run.clear()
        part.clear()

    page = 0
    for page, rows in pages.items():
        for row in rows:
            text = " ".join(w[2] for w in row)
            if found := YEARS.search(text):
                years[f"{found[1]}-{int(found[1][2:]) + 1:02d}"] += 1
            if found := TITLE.search(text):
                finish(page)
                fund, side, heading = (found[1] or found[2]).capitalize(), "expense", ""
                fund = "A" if fund == "General" else fund
                continue
            if not fund or FOOTER.search(text):
                continue
            if table and AFTER.search(text):
                finish(page)
                fund = ""
                continue
            label, amounts = _cells(row)
            if found := DEPARTMENT.match(text):
                if len(run) > 1:
                    budget.unread.append((page, f"no total before {text}"))
                run.clear()
                if not table:
                    table, section = True, heading
                code, side, item = found["function"], "expense", ""
                if lines and (lines[-1].fund, lines[-1].side) == (fund, side) and lines[-1].function >= code:
                    budget.unread.append((page, f"department out of order: {text}"))
                section = heading or section
                name = re.sub(r"[^\w(]+$", "", found["name"])
                budget.names.setdefault(code, f"{section} {name}" if NAMELESS.fullmatch(name) else name)
                continue
            if not table:
                heading = label if label.isupper() and not amounts else heading
                continue
            if not amounts and (SPENDING.match(label) or RAISING.match(label)):
                side, item = "revenue" if RAISING.match(label) else "expense", ""
                run.clear()
                continue
            account = ACCOUNT.match(re.sub(r"^\W+", "", label))
            if not account and not amounts:
                heading = label if label.isupper() and len(label) > 5 else heading
                continue
            if account and not amounts:
                item = account["object"]
                if fund == "A":
                    budget.blank.append((page, text))
                else:
                    run.clear()  # the heading of a few lines with a total of their own
                continue
            if len(amounts) > 2:
                budget.unread.append((page, text))
                continue
            if not account and (WHOLE.match(label) or label.upper().startswith("TOTAL")) and not TAX.search(label):
                if not label and len(run) > 1 and amounts[-1] == sum(x.amount for x in run):
                    add(page, f"{fund}: subtotal of {side}", amounts[-1], run)
                elif WHOLE.match(label):
                    whole[side] = add(page, f"{fund}: {label or 'total revenue'}", amounts[-1], [x for x in lines if (x.fund, x.side) == (fund, side)])
                else:
                    add(page, label, amounts[-1], part)
                    part.clear()
                    heading = ""
                run.clear()
                continue
            if not account and side == "expense" and not item:
                budget.unread.append((page, text))
                continue
            if account:
                item = account["object"]
            elif side == "revenue":
                item = ""
            line = Line(page, fund, code if side == "expense" else "", item, account["name"] if account else label, amounts[0], section, side)
            if side == "expense" and fund == "A" and any(x.function == code for x in lines if x.fund == fund) and not run:
                budget.unread.append((page, f"a line after its department's total: {text}"))
            lines.append(line)
            run.append(line)
            part.append(line)
            if len(amounts) == 2:
                add(page, f"{budget.names.get(code, '')}: total" if side == "expense" else f"{fund}: subtotal of revenue", amounts[1], run)
                run.clear()
    finish(page)
    _tidy(lines, words or Counter())
    for x in lines:
        x.group = spending_group(budget.names.get(x.function, ""), x.heading, x.description) if x.side == "expense" else next(g for p, g in SOURCES if p.search(x.description))
    if years:
        budget.year = years.most_common(1)[0][0]
    return budget


def parse_schedule(pages: dict[int, list[list[tuple]]], year: str) -> MunicipalBudget:
    """Every source of the general fund's money, from the column headed as adopted. Every line must be in a total that matches."""
    budget = MunicipalBudget("schedule", year)
    stack: list[tuple[Decimal, list[Line]]] = []
    edge = left = None  # where the adopted column ends, and where the first column starts
    headed = f"{year[:4]}-{year[:2]}{year[-2:]}"  # some books only put the year over the column
    top = heading = ""
    waiting: list[Line] = []  # a line whose name is wrapped around its amounts
    above = ""
    for page, rows in pages.items():
        for row in rows:
            text = " ".join(w[2] for w in row)
            if (adopted := next((w for w in row if w[2].lower() in ("adopted", "budgeted", headed)), None)) and not re.search(r"Budget Book|\d,\d{3}", text):
                edge = adopted[1]
            left = _names_end([row]) or left
            if edge is None or left is None or FOOTER.search(text):
                continue
            label = " ".join(w[2] for w in row if (w[0] + w[1]) / 2 < left and w[2] != "|").strip(" .-—_")
            figures = [w for w in row if (w[0] + w[1]) / 2 >= left]
            # A lone figure before a comma is the front of an amount that the scan has split.
            here = [v for w in figures if abs(w[1] - edge) < 20 and (v := parse_amount(_figure(w[2]))) is not None]
            if len(here) > 1:
                here = [v for v in here if v] or here[:1]
            if any(re.search(r"[A-Za-z]{3}", w[2]) for w in figures):
                continue  # headings, and names drawn beside a chart
            if not figures:
                if waiting:
                    waiting.pop().description += f" {label}"
                else:
                    above = label
                    name = re.sub(r"\W*(\(?cont\S*)?\W*$", "", label, flags=re.I)
                    if name.isupper() or re.match(r"(Taxes|Intergov|Charges for|Licenses|Fines|Miscellaneous|Interest|Appropriation)", name):
                        top = name
                    heading = name
                continue
            waiting.clear()
            if len(here) != 1:
                if label and any(parse_amount(_figure(w[2])) is None and re.search(r"\d", w[2]) and abs(w[1] - edge) < 20 for w in figures):
                    budget.unread.append((page, text))
                continue
            if label.lower().startswith("total"):
                total = Total(page, label, here[0])
                _collapse(stack, total)
                total.matches &= not total.off_by
                budget.totals.append(total)
                if SCHEDULE_LAST.match(label):
                    if len(total.lines) < len([x for x in budget.lines if x.amount]) or sum(x.amount for x in budget.lines) != here[0]:
                        total.matches = False
                    return budget
                continue
            line = Line(page, "A", "", "", label or above, here[0], heading, "revenue")
            if not label:
                waiting.append(line)
            name = line.description
            if re.match(r"Interest$", name) and not name.isupper():
                top = heading = name  # a kind of its own, with one line
            line.group = next(g for h, w, g in SCHEDULE_GROUPS if h.search(top) and w.search(heading if name == "Other" else name))
            if name == "Other":
                line.description = f"{heading.capitalize() if heading.isupper() else heading}: {name.lower()}"
            budget.lines.append(line)
            stack.append((line.amount, [line]))
    budget.unread.append((max(pages, default=0), "no total of all sources"))
    return budget


def _tidy(lines: list[Line], words: Counter) -> None:
    """Mends names and account numbers that the scan has wrong, by what the rest of the book prints.

    Every department has the same few accounts, so a rare spelling beside a common one of the same account is a misreading,
    and so is an account number that a common name has only once or twice.
    """
    spent = [x for x in lines if x.side == "expense" and x.object]
    for x in spent:
        x.object = re.sub(r"^\D?(\d)\D?(\d{3})$", r"\1.\2", x.object)
        x.description = x.description.strip(" .:-")
    objects = defaultdict(Counter)
    for x in spent:
        if x.object[0].isdigit():
            objects[x.description][x.object] += 1
    for x in spent:
        if seen := objects[x.description]:
            usual, times = seen.most_common(1)[0]
            if times > 2 * seen[x.object]:
                x.object = usual
    names = defaultdict(Counter)
    for x in spent:
        names[x.object][x.description] += 1
    for x in spent:
        same = names[x.object]

        def common(name):
            return min((words[w] for w in re.findall(r"[A-Z]+", name.upper())), default=0), same[name]

        usual = max((n for n in same if difflib.SequenceMatcher(None, n, x.description).ratio() > 0.8), key=common)
        if common(usual)[0] > 2 * common(x.description)[0] or same[usual] > 2 * same[x.description]:
            x.description = usual
    for x in lines:
        if x.side == "revenue":
            x.description = re.sub(r"^TOTAL (TAX LEVY).*", "Tax levy", re.sub(r"\bA\W?[1Il]\W?M\b", "A.I.M", x.description))


def _spell(name: str, words: Counter) -> str:
    """A name, with each word that the rest of the book does not have replaced by one like it that the book often has."""
    def mend(word):
        upper = word.upper()
        if words[upper] > 1 or len(word) < 4:
            return word
        often = [w for w, times in words.items() if times > 2 and w[:2] == upper[:2]]
        # In a short word, one wrong letter is a large part of it.
        close = difflib.get_close_matches(upper, [w for w in often if len(w) == len(word)], 1, 0.75) or difflib.get_close_matches(upper, often, 1, 0.8)
        return word if not close else close[0] if word.isupper() else close[0].capitalize()
    return re.sub(r"[A-Za-z0-9]+", lambda m: mend(m[0]), name)


def _faults(budget: MunicipalBudget) -> int:
    return len(budget.unread) + sum(not t.matches for t in budget.totals)


def settle(pages: dict[int, list], parse: Callable[[dict], MunicipalBudget], again: list[Callable[[int], list]]) -> MunicipalBudget:
    """Reads the pages, then each page with a fault in other ways, keeping what is read otherwise only where more of the book adds up."""
    budget = parse(pages)
    others: dict[int, list] = defaultdict(list)

    def keep(number, rows) -> bool:
        nonlocal budget, pages
        tried = parse(changed := pages | {number: rows})
        if better := _faults(tried) < _faults(budget) and len(tried.lines) >= len(budget.lines):
            budget, pages = tried, changed
        return better

    for reread in again:
        for number in sorted(_bad_pages(budget) & pages.keys()):
            others[number].append(reread(number))
            keep(number, others[number][-1])
            _mend(pages[number], others[number], lambda rows, number=number: keep(number, rows))
    return budget


def _bad_pages(budget: MunicipalBudget) -> set[int]:
    return {p for p, _ in budget.unread} | {t.page for t in budget.totals if not t.matches}


def _mend(rows: list, others: list[list], keep: Callable[[list], bool]) -> None:
    """Takes one or two rows of a page from its other readings, for as long as that makes more of the book add up."""
    figures = lambda row: [w[2] for w in row if parse_amount(_figure(w[2])) is not None]  # noqa: E731

    def swaps():
        return [(i, row) for other in others for row in other for i, old in enumerate(rows)
                if len(old[0]) > 3 and abs(old[0][3] - row[0][3]) < ROW_HEIGHT / 2 and figures(old) != figures(row)]

    again = True
    while again:
        found = swaps()
        again = False
        pairs = combinations(found, 2) if len(found) < MOST_SWAPS else ()  # with so many, the page is read badly as a whole
        for chosen in (*((s,) for s in found), *((a, b) for a, b in pairs if 0 < b[0] - a[0] < 10)):
            changed = list(rows)
            for i, row in chosen:
                changed[i] = row
            if again := keep(changed):
                rows = changed
                break


def _recognized(path: Path, number: int, *way) -> list[list[tuple]]:
    """The rows of one page, read from its picture."""
    with pymupdf.open(stream=scans._read_page((path, number - 1), *way), filetype="pdf") as page:
        return _rows(page[0])


def _name_column(path: Path, number: int, left: float) -> list[list[tuple]]:
    """The rows of the part of a page that lies left of the figures, read by itself."""
    with pymupdf.open(path) as doc, pymupdf.open() as cut, tempfile.TemporaryDirectory() as folder:
        whole = doc[number - 1].rect
        part = pymupdf.Rect(0, 0, left, whole.height)
        cut.new_page(width=whole.width, height=whole.height).show_pdf_page(part, doc, number - 1, clip=part)
        cut.save(alone := Path(folder) / "names.pdf")
        return _recognized(alone, 1)


def join_names(rows: list, left: float, names: list) -> list:
    """Puts names that are wrapped on two lines back on the row of their amounts, which stands level with the middle of the name.

    The lines are so near to that row that text recognition runs all of it together, unless it reads the names alone.
    """
    heights = [row[-1][3] for row in rows if sum(parse_amount(_figure(w[2])) is not None for w in row if w[0] > left) > 1]
    around = defaultdict(list)
    for name in names:
        text = " ".join(w[2] for w in name)
        near = min(heights, key=lambda y: abs(y - name[0][3]), default=-LINE)
        if abs(name[0][3] - near) < LINE and not text.isupper() and text[-1] != ":":  # neither a heading
            around[near].append((name[0][3] - near, name))
    for height, lines in around.items():
        first, last = min(lines, key=lambda n: n[0]), max(lines, key=lambda n: n[0])
        if len(lines) < 2:
            continue
        name = [(*w[:3], height) for _, line in sorted(lines, key=lambda n: n[0]) for w in line]
        rows = [name + [w for w in row if w[0] > left] if row[-1][3] == height else row for row in rows
                if row[-1][3] == height or not first[0] - 2 < row[-1][3] - height < last[0] + 2]
    return rows


def _is_picture(page) -> bool:
    """Whether the page is a picture, even if it has a footer or somebody else's reading of it."""
    covered = max((abs(pymupdf.Rect(i["bbox"]) & page.rect) for i in page.get_image_info()), default=0) / abs(page.rect)
    return covered > (0.1 if len(page.get_text()) < 2 * scans.ENOUGH_TEXT else 0.5)


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    ordinances, schedule, names, scanned = {}, {}, {}, False
    with pymupdf.open(scan or path) as doc:
        texts = [" ".join(page.get_text().split()) for page in doc]

        def rows(number):
            nonlocal scanned
            pictured = _is_picture(doc[number - 1])
            scanned |= pictured or scan is not None
            return _recognized(path, number) if pictured else _rows(doc[number - 1]) if scan else page_rows(doc[number - 1])

        first = next((n for n, text in enumerate(texts, 1) if FIRST.search(text)), None)
        if first is None:
            return None
        for number in range(first, min(first + MOST_PAGES, len(doc) + 1)):
            ordinances[number] = rows(number)
            if any(m and m[2] and m[2].capitalize() == LAST_FUND for m in (TITLE.search(" ".join(w[2] for w in row)) for row in ordinances[number])):
                break
        else:
            return None  # the ordinances do not end where they should, so a fund may be missing
        if start := next((n for n, text in enumerate(texts[:first], 1) if SCHEDULE.search(text) and SCHEDULE_FIRST.search(text)), None):
            for number in range(start, min(start + SCHEDULE_PAGES, first)):
                schedule[number] = rows(number)
                left = _names_end(schedule[number])
                if left and len(schedule[number][0][0]) > 3:
                    names[number] = left, _name_column(path, number, left)
                    schedule[number] = join_names(schedule[number], *names[number])
                if any(SCHEDULE_LAST.match(_cells(row)[0]) for row in schedule[number]):
                    break
    again = [lambda number, way=way: _recognized(path, number, *way) for way in WAYS] if scanned else []
    words = Counter(word for text in texts[:first - 1] for word in re.findall(r"[A-Z0-9]+", text.upper()))
    budget = settle(ordinances, lambda pages: parse(pages, year, words), again)
    if scanned:
        budget.names = {code: _spell(name, words) for code, name in budget.names.items()}
        for line in budget.lines:
            line.description = _spell(line.description, words) if line.side == "expense" else line.description
    budget.scanned = scanned
    budget.looked_twice = True
    if schedule:
        _add_sources(budget, settle(schedule, lambda pages: parse_schedule(pages, year), [
            lambda number, reread=reread: join_names(reread(number), *names[number]) if number in names else reread(number) for reread in again]))
    return budget


def _names_end(rows: list) -> float | None:
    """Where the first column of figures starts, from its heading."""
    return next((w[0] - 35 for row in rows for w in row if w[2].lower() == "actual"), None)


def _add_sources(budget: MunicipalBudget, sources: MunicipalBudget) -> None:
    """Every source in place of the ordinance's kinds of revenue, when it all adds up to the total that the ordinance adopts."""
    adopted = [x for x in budget.lines if (x.fund, x.side) == ("A", "revenue")]
    if _faults(sources) or sum(x.amount for x in sources.lines) != sum(x.amount for x in adopted) or len(sources.lines) <= len(adopted):
        return
    budget.lines = [x for x in budget.lines if not any(x is y for y in adopted)] + sources.lines
    budget.totals += sources.totals
