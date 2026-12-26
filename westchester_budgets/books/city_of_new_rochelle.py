"""New Rochelle's budget books: a page for each department, in every fund. The shared reader knows the layout of 2019 and
later, with the state's account codes. This adds what is particular to some of the books.

The books of 2019 and 2020 print these pages four times over, a quarter of a point apart, to make them look bold.

Later books give the revenue of a few funds with the department in front of every line, on pages of their own:

    ORG      OBJ  PROJ DESCRIPTION        PROJECT TITLE     ACTUALS  RVSD BUD  ACT YTD  PROJECTED  ADOPTED
    5641ET - 2410      RENT-COMMERCIAL                      117,223    30,561   20,999     48,000   22,260

Books up to 2018 are from older software, with the city's own codes:

    029
    IS -INFORMATION SYSTEMS
    IS 110 SALARIES - FULL TIME          404,504   438,756   508,455  472,016    482,477   509,228
    1 PERSONAL SERVICES                  408,993   442,346   538,559  494,818    505,964   539,409
    Total 029                            864,331   914,829 1,155,635  997,405  1,128,358 1,132,036

The book of 2014 is a scan. Its text copy misreads digits in too many lines and totals for them to prove each other, so it is not read.

The budget for 2027 is from an online budget tool. A page or more for each department lists its accounts, then all of the general
fund's revenue is listed again in one place. A long name or account number is wrapped above and below its amounts:

                               1230-41350-
    NOT FOR PROFIT GRANT                             -     70,000     70,000     70,000     70,000
                                     24137

It prints totals for every kind of cost and department, but none for the general fund's spending. Its revenue proves that.

Summary Table I states the revenue and the spending of every fund, so each fund is held against it.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pymupdf

from .. import book_errors
from ..municipal_pdf import (OTHER_REVENUE, PAGE_TITLE, ROUNDING, TOTAL, Line, MunicipalBudget, Total, _collapse, _trailing_amounts,
                             page_rows, parse_amount, read_department_pages)

LEAST_PAGES = 5  # of spending, in any book this knows
OVERPRINTED = re.compile(r"\b([A-Z]{3,}) \1 \1\b")  # "CITY CITY CITY"; a year can head three columns in any book
SAME_HEADING = re.compile(r"\b(\w{3,}) \1 \1\b")  # a row of headings on any page of figures: "2016 2016 2016"
SAME_PLACE = 0.6  # points: a letter this close to the same letter is that letter again
LETTER_GAP = 1.0  # points between two letters of a word, at the most
ROW_HEIGHT = 4

ORG_LINE = re.compile(r"(?P<function>\d{4}(?:[A-Z]{1,3}\d?)?) - (?P<object>\d{4})\b")
OLD_TOTAL = re.compile(r"Total \d{3}\b")
OLD_OBJECT_TOTAL = re.compile(r"\d{1,2}[A-Z]? [A-Z]")  # "5B HAP PAYMENTS"
RUN_INTO = re.compile(r"-?\d{1,3}(,\d{3})*$")  # a long name with the first amount after it: "EQUIPMENT7,919"
OLD_LINE = re.compile(r"(?:[A-Z]{1,4} )?(?P<object>(?=[A-Z.]*\d)[A-Z\d]+(?:\.\w+)?) (?:0 )?(?P<name>\S.*)$")
OLD_DEPARTMENT = re.compile(r"(?P<code>\d{3})(?: (?P<name>\S.*))?$")
OLD_SOURCE = re.compile(r"(?P<code>\d\d) ?(?P=code) [A-Z]")  # "78 78 STATE - AID", which can overlap: "7878 S-TATE AID"
OLD_JOINED = re.compile(r"(?P<object>\d{3}\.[\dA-Z]|\d{5})(?=[A-Z])")  # "148.3OVERTIME"
OLD_OVERLAP = re.compile(r"(?<=^\d{3}\.\d)([A-Z])(\d)(?=[A-Z])")  # "220.1E7QUIPMENT" is 220.17 with its last digit over the name
UNFINISHED = ("PROPOSED", "RECOMMEND")  # headings that were left standing over an adopted budget
DEPARTMENT_LETTERS = re.compile(r"^[A-Z\d]{1,4} ?- ?(?=\S)")  # "CC - CITY COUNCIL"

ONLINE_FOOTER = re.compile(r"20\d\d (Proposed|Adopted) Budget \| City of New Rochelle\s+Page \d+")
ONLINE_ACCOUNT = re.compile(r"(?P<function>\d{4})-(?P<object>\d{4,5}(-\d{3,5}[A-Z]?)*)")
ONLINE_CODE = re.compile(r"\d{4}-\d{4,5}(-\d{3,5}[A-Z]?)*-?")
ONLINE_CODE_END = re.compile(r"\d{3,5}[A-Z]?")
ONLINE_END = re.compile(r"^INTERNAL SERVICE FUNDS$", re.M)  # the general fund is before this page
ONLINE_ROW_GAP = 8  # points between the middles of two rows
ONLINE_COLUMNS = 5  # last year's actuals, this year's budget, actuals and forecast, and the new budget

FUND_NAMES = {  # the funds as Summary Table I calls them, by the start of the name on their own pages
    "A": "GENERAL", "Community": "COMMUNITY DEVELOPMENT", "Housing": "HOUSING ASSISTANCE", "Home": "HOME PROGRAM", "Liability": "LIABILITY AND CASUALTY",
    "Workers": "WORKERS COMPENSATION", "Central": "CENTRAL GARAGE", "Parking": "PARKING FACILITIES", "Railroad": "RAILROAD STATION",
    "Marina": "MUNICIPAL MARINA", "Debt": "DEBT SERVICE", "Capital": "CAPITAL PROJECTS", "American": "AMERICAN RESCUE PLAN",
}
SAME_FUND = {"Community development fnd": "Community development fund", "Home program fund": "Home fund", "Parking facilities fund": "Parking fund"}
FUNCTIONS = tuple((re.compile(words), code) for words, code in (  # the state's code that later books give each department of the general fund
    ("CITY COUNCIL", "1010"), ("LOCAL COURT", "1110"), ("PARKING VIOLATIONS", "1130"), ("MAYOR", "1210"), ("CITY MANAGER", "1230"),
    ("FINANCIAL ACCOUNTING", "1310"), ("TAX & REVENUE|TAX REVENUE", "1330"), ("ASSESSMENT REVIEW", "1356"), ("ASSESSMENTS", "1355"), ("CITY CLERK", "1410"),
    ("LAW DEPARTMENT", "1420"), ("PERSONNEL", "1430"), ("CIVIL SERVICE", "1431"), ("ENGINEERING", "1440"), ("ELECTIONS", "1450"),
    ("MRKTNG|MARKETING|PUBLIC INFO", "1480"), ("CABLE TELEVISION", "1481"), ("DPW ADMIN", "1490"), ("PROPERTIES & GROUNDS", "1500"), ("CITY HALL", "1502"),
    ("POLICE/COURT", "1600"), ("^ADMIN SERVICES", "1610"), ("BUILDING INSPECTIONS", "1620"), ("REAL PROPERTIES", "1621"), ("CENTRAL GARAGE", "1640"),
    ("INFORMATION SYSTEMS", "1680"), ("LIABILITY & CASUALTY", "1710"), ("WORKERS COMP", "1711"), ("^COMMUNICATIONS", "3020"), ("POLICE DEPARTMENT", "3120"),
    ("TRAFFIC SERVICES", "3310"), ("FIRE DEPARTMENT", "3410"), ("DISABLED", "4320"), ("STREETS & HIGHWAYS", "5110"), ("LEAF & YARD", "5140"),
    ("SNOW", "5142"), ("INTERMODAL", "5640"), ("PARKING FACILITIES", "5650"), ("BUSINESS IMPROV", "6420"), ("OFFICE FOR AGING", "6772"),
    ("ELDERLY NUTRITION", "6773"), ("SENIOR CITIZEN", "6775"), ("DEVELOPMENT ADMIN", "6989"), ("HOMELESSNESS", "6993"), ("PARKS & REC ADMIN", "7020"),
    ("SOFTBALL", "7110"), ("BASKETBALL", "7111"), ("HUDSON PARK", "7112"), ("FIVE ISLANDS", "7113"), ("FACILITY MAINT", "7140"), ("YOUTH BUREAU", "7310"),
    ("SUMMER DAY CAMPS", "7320"), ("YOUTH NUTRITION", "7380"), ("SPORTING EVENTS", "7620"), ("TENNIS", "7621"), ("MARINA", "7989"),
    ("SEWERS & DRAINS", "8110"), ("REFUSE COLLECTION", "8160"), ("REFUSE DISPOSAL", "8189"), ("FORESTRY", "8730"), ("DEBT SERVICE", "9710"),
    ("UNDISTRIBUTED|FRINGE BENEFITS|INTERFUND TRANSFERS|OTHER AGENCIES", "9999"),
))
SOURCES = tuple((code, re.compile(words), group) for code, words, group in (  # the site's groups, by the number of the heading and the name of the line
    ("50", "ASSESSMENT", "Other property charges"), ("50", "", "Property tax"), ("52", "FRANCHISE", "Other taxes"), ("52", "", "Other property charges"),
    ("54", "", "Sales and use taxes"), ("56", "", "Other property charges"), ("58", "", "Fees and charges"), ("60", "", "Fees and charges"),
    ("70", "", "Fees and charges"), ("72", "", "Fees and charges"), ("74", "", "Fees and charges"), ("78", "", "State aid"), ("80", "", "Federal aid"),
    ("92", "", "Transfers from other funds"), ("96", "", "Savings from earlier years"), ("", "", OTHER_REVENUE),
))


def _fund(title: str) -> str:
    name = title.strip().capitalize()
    return "A" if name == "General fund" else SAME_FUND.get(name, name)


def _once(page) -> list[list[tuple]]:
    """The rows of a page whose letters are printed several times over, as (left, right, word)."""
    letters = sorted((c["origin"][1], c["origin"][0], c["bbox"][2], c["c"]) for b in page.get_text("rawdict")["blocks"]
                     for line in b.get("lines", ()) for s in line["spans"] for c in s["chars"])
    kept, seen = [], defaultdict(list)
    for y, x0, x1, letter in letters:
        if letter.isspace() or any(abs(y - v) < SAME_PLACE and abs(x0 - u) < SAME_PLACE for v, u in seen[letter][-60:]):
            continue
        seen[letter].append((y, x0))
        kept.append((y, x0, x1, letter))
    rows, top = [], None
    for y, *letter in kept:
        if top is None or y - top >= ROW_HEIGHT:
            rows.append([])
            top = y
        rows[-1].append(letter)
    return _with_names([_words(sorted(row)) for row in rows])


def _words(letters: list[list]) -> list[tuple]:
    words = []
    for x0, x1, letter in letters:
        if words and x0 - words[-1][1] < LETTER_GAP:
            words[-1] = (words[-1][0], x1, words[-1][2] + letter)
        else:
            words.append((x0, x1, letter))
    return [part for word in words for part in _apart(*word)]


def _apart(x0: float, x1: float, word: str) -> list[tuple]:
    """An object and a project of four digits stand so close that they join: 38895157, 410006006."""
    if not re.fullmatch(r"\d{8,9}", word):
        return [(x0, x1, word)]
    middle = x1 - (x1 - x0) * 4 / len(word)
    return [(x0, middle, word[:-4]), (middle, x1, word[-4:])]


def _with_names(rows: list[list[tuple]]) -> list[list[tuple]]:
    """Rows where a total whose amounts stand a line above its name, "1 PERSONAL SERVICES", is one row."""
    out = []
    for row in rows:
        words, amounts = _trailing_amounts(row)
        before = _trailing_amounts(out[-1]) if out else None
        if before and not before[0] and len(before[1]) > 2 and len(words) == len(row) and OLD_OBJECT_TOTAL.match(_text(row)):
            out[-1] = row + out[-1]
        else:
            out.append(row)
    return out


def _pages(doc) -> tuple[list[list[list[tuple]]], bool]:
    """The rows of every page, and whether this is a book from the older software. Its words overlap, so they are read by the letter too."""
    pages = [page_rows(p) for p in doc]
    old = sum(bool(OLD_TOTAL.match(_text(r))) for rows in pages for r in rows) >= LEAST_PAGES
    by_letter = SAME_HEADING if old else OVERPRINTED
    return [_once(p) if any(by_letter.search(_text(r)) for r in rows[:5]) else rows for p, rows in zip(doc, pages)], old


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def _title(rows):
    return next(filter(None, (PAGE_TITLE.search(_text(r)) for r in rows[:5])), None)


def _adopted(rows, year: str):
    """(row of the headings, left edge of the adopted column, number of columns), or None."""
    for i, row in enumerate(rows):
        heading = next((w for w in row if w[2] == "ADOPTED"), None)
        years = next(filter(None, ([w for w in r if re.fullmatch(r"20\d\d", w[2])] for r in (row, *rows[max(i - 2, 0):i][::-1]))), [])
        if heading and years and years[-1][2] == year and years[-1][1] > heading[0]:
            return i, heading[0], len(years)
    return None


def _cells(row, left: float, columns: int) -> tuple[str, list[Decimal], int]:
    """The label of a row, what it has in the adopted column, and how many of the columns are filled."""
    words, amounts = _trailing_amounts(row)
    extra = max(0, len(amounts) - columns)  # a number at the end of the name, such as a year
    return _text(row[:len(words) + extra]), [v for x, v in amounts[extra:] if x > left], len(amounts) - extra


def _relabel(rows, year: str) -> tuple[list[list[tuple]], str]:
    """The page with its last column headed ADOPTED, and the word that stands there where it is another one."""
    if _title(rows) and not _adopted(rows, year):
        for i, row in enumerate(rows[:10]):
            if len(row) > 2 and (word := row[-1][2]) in UNFINISHED:
                changed = [*rows[:i], [*row[:-1], (*row[-1][:2], "ADOPTED")], *rows[i + 1:]]
                return (changed, word) if _adopted(changed, year) else (rows, "")
    return rows, ""


def _stated(pages) -> dict[str, list[tuple[int, Decimal]]]:
    """What Summary Table I gives as the total of each fund: its revenue, then its spending."""
    found = defaultdict(list)
    for number, rows in enumerate(pages, 1):
        if not any(re.fullmatch(r"SUMMARY TABLE I( ALL FUNDS)?", _text(r)) for r in rows[:4]):
            continue
        for row in rows:
            words, amounts = _trailing_amounts(row)
            if words and amounts:
                found[re.sub(r"\W+(FUND)?$", "", _text(words))].append((number, amounts[-1][1]))
    return found


def _against_summary(pages, budget: MunicipalBudget) -> None:
    """Holds every fund against Summary Table I: a total for the general fund, a remark on any other fund that differs."""
    stated = _stated(pages)
    sums = defaultdict(list)
    for x in budget.lines:
        sums[x.fund, x.side].append(x)
    for (fund, side), lines in sorted(sums.items()):
        name = next((summary for first, summary in FUND_NAMES.items() if fund.split()[0] == first), "")
        if len(stated[name]) != 2:
            continue
        page, amount = stated[name][side == "expense"]
        total = _compared(Total(page, f"{name} {side} in Summary Table I", amount), lines, budget)
        if total.matches or fund == "A":
            budget.totals.append(total)
        else:
            word = "spending" if side == "expense" else "revenue"
            budget.remarks.append(f"{fund}: Summary Table I on page {page} gives {amount:,} as its {word}, but its own pages "
                                  f"list and add up to {sum(x.amount for x in lines):,}")


def _own_revenue(pages, year: str, funds: set[str]) -> dict[str, MunicipalBudget]:
    """The revenue of the funds whose reports carry the department on every line."""
    found, stacks, last = {}, {}, None
    for number, rows in enumerate(pages, 1):
        title = _title(rows)
        fund = title and _fund(title["fund"])
        if not title or title["kind"] == "APPROPRIATIONS" or fund not in funds:
            continue
        table = _adopted(rows, year)
        budget = found.setdefault(fund, MunicipalBudget("department-pages", year))
        if table is None:
            budget.skipped.append(number)
            continue
        department = next(filter(None, (re.search(r" - (\w+) - ", _text(r)) for r in rows[:6] if not PAGE_TITLE.search(_text(r)))), None)
        for row in rows[table[0] + 1:]:
            label, here, _ = _cells(row, *table[1:])
            m = ORG_LINE.match(label) or department and re.match(r"(?P<object>\d{4})\b", label)
            if not here or not (m or TOTAL.match(label)):
                continue
            if len(here) > 1:
                budget.unread.append((number, _text(row)))
            elif m:
                function = m["function"] if "function" in m.groupdict() else department[1]
                budget.lines.append(Line(number, fund, function, m["object"], label[m.end():].strip(), here[0], "", "revenue"))
                stacks.setdefault(fund, []).append((here[0], budget.lines[-1:]))
            else:
                budget.totals.append(Total(number, label, here[0]))
                _collapse(stacks.setdefault(fund, []), budget.totals[-1])
    for fund, budget in found.items():
        budget.uncovered = [x for _, lines in stacks.get(fund, ()) for x in lines if None not in lines and x.amount]
    return found


def _with_own_revenue(budget: MunicipalBudget, pages) -> None:
    """Adds the revenue of the funds the shared reader leaves out, where every total proves it and it pays for the spending."""
    spent = defaultdict(Decimal)
    for x in budget.lines:
        spent[x.fund] += x.amount if x.side == "expense" else 0
    missing = set(spent) - {x.fund for x in budget.lines if x.side == "revenue"}
    for fund, own in sorted(_own_revenue(pages, budget.year, missing).items()):
        raised = sum((x.amount for x in own.lines), Decimal(0))
        whole = any(t.label.startswith("TOTAL REVENUES") and abs(t.amount - raised) <= ROUNDING for t in own.totals)
        if whole and not own.problems() and abs(raised - spent[fund]) <= ROUNDING:
            budget.lines += own.lines
            budget.totals += own.totals
            budget.skipped = [p for p in budget.skipped if p not in {x.page for x in own.lines}]


def _against_departments(pages, budget: MunicipalBudget) -> None:
    """Adds a total for each department of the general fund, and for each group of them, as the summaries in front of them have it."""
    lines = defaultdict(list)
    for x in budget.lines:
        if (x.fund, x.side) == ("A", "expense"):
            lines[x.function].append(x)
    for number, rows in enumerate(pages, 1):
        table = any("SUMMARY OF APPROPRIATIONS" in _text(r) for r in rows[:4]) and _adopted(rows, budget.year)
        group: list[Line] = []
        for row in rows[table[0] + 1:] if table else ():
            label, here, _ = _cells(row, *table[1:])
            if not (m := re.match(r"(\d{2,4}) [A-Z]", label)) or not here:
                continue
            whole = len(m[1]) == 2  # "10 PUBLIC SAFETY" adds up the departments above it
            budget.totals.append(_compared(Total(number, f"{label}, in the summary of departments", here[-1]), group if whole else lines[m[1]], budget))
            group = [] if whole else group + lines[m[1]]


def _compared(total: Total, lines: list[Line], budget: MunicipalBudget) -> Total:
    gap = total.amount - sum((x.amount for x in lines), Decimal(0))
    total.lines, total.after = lines, (lines or budget.lines)[-1]
    if abs(gap) <= ROUNDING:
        total.matches, total.off_by = True, gap
    return total


def _read_old(pages, year: str) -> MunicipalBudget:
    """The books up to 2018. Every cell of these tables is filled, a zero where there is nothing."""
    budget = MunicipalBudget("department-pages", year)
    stacks: dict[tuple, list] = defaultdict(list)
    department, last = "", None
    for number, rows in enumerate(pages, 1):
        title = _title(rows)
        if title is None or title["kind"] == "DEPARTMENTAL REVENUES" and _fund(title["fund"]) == "A":
            continue  # the general fund's departments repeat its revenue
        fund, side = _fund(title["fund"]), "expense" if title["kind"] == "APPROPRIATIONS" else "revenue"
        if (fund, side) != last:
            department, last, source = "", (fund, side), ""
        nameless, waiting = False, ""
        table = _adopted(rows, year)
        if table is None:
            budget.skipped.append(number)
            continue
        budget.columns["ADOPTED"] += 1
        table_rows = rows[table[0] + 1:]
        margin = min((r[0][0] for r in table_rows if len(r) > table[2]), default=0) + 20
        for row in table_rows:
            label, here, filled = _cells(row, *table[1:])
            if len(row) == 1 and re.fullmatch(r"\d{1,3}", row[0][2]):
                if row[0][0] > margin:
                    continue  # the number of the page
                label, filled = row[0][2], 0
            if re.match(r"TOTAL REVENUES -?$", _text(row)):  # the name of the fund and the amounts are on the next row
                waiting = "TOTAL REVENUES -"
                continue
            if not filled:
                if m := side == "expense" and OLD_DEPARTMENT.match(label):
                    department, nameless = m["code"], not m["name"]
                    label = m["name"] or ""
                elif m := OLD_SOURCE.match(label):
                    source = m["code"]
                if label and department and (nameless or m and m["code"] == department):
                    budget.names.setdefault(department, DEPARTMENT_LETTERS.sub("", label))
                    nameless = False
                continue
            if filled == table[2] - 1 and RUN_INTO.search(label):
                label, filled = re.sub(r"(?<=[A-Z])\d+(?=[A-Z])", "", RUN_INTO.sub("", label)), table[2]
            if filled < table[2] or not here:
                budget.unread.append((number, _text(row)))
            elif TOTAL.match(label) or side == "expense" and OLD_OBJECT_TOTAL.match(label) or waiting:
                budget.totals.append(Total(number, label if TOTAL.match(label) else f"{waiting} {label}".strip(), here[-1]))
                _collapse(stacks[fund, side], budget.totals[-1])
            else:
                label = OLD_JOINED.sub(r"\g<object> ", OLD_OVERLAP.sub(r"\2 \1", re.sub(r"^[A-Z]{2,3} (?=\d{3}\.)", "", label)), count=1)
                m = OLD_LINE.match(label)
                name = m["name"] if m else DEPARTMENT_LETTERS.sub("", re.sub(r"^[A-Z]{2} ", "", label))
                group = next(g for code, words, g in SOURCES if source.startswith(code) and words.search(name)) if fund == "A" and side == "revenue" else ""
                code = m["object"] if m else ""
                if side == "expense":
                    code = re.sub(r"^[A-Z]{2,4}(?=\d)", "", code)  # "WCF850" is object 850 of department WCF
                budget.lines.append(Line(number, fund, department, code, name, here[-1], "", side, group))
                stacks[fund, side].append((here[-1], budget.lines[-1:]))
    budget.uncovered = [x for stack in stacks.values() for _, lines in stack for x in lines if None not in lines and x.amount]
    _count_once(budget)
    return budget


def _count_once(budget: MunicipalBudget) -> None:
    """A department can be printed a second time, whole or by division. The first printing stays when the others add up to it."""
    printed = defaultdict(list)
    for t in budget.totals:
        if t.matches and t.lines and OLD_TOTAL.match(t.label):
            printed[t.lines[0].fund, t.label[:9]].append(t)
    for first, *others in printed.values():
        if others and sum(t.amount for t in others) == first.amount:
            again = {id(x) for t in others for x in t.lines}
            budget.lines = [x for x in budget.lines if id(x) not in again]
            budget.repeated += others


def _with_state_codes(budget: MunicipalBudget) -> None:
    """Files the general fund's departments under the codes the later books give them, so that the years can be compared."""
    codes = {}
    for x in budget.lines:
        if x.fund == "A" and x.function:
            name = budget.names.get(x.function, "")
            codes[x.function] = next((code for words, code in FUNCTIONS if words.search(name)), x.function)
            x.function = codes[x.function]
    for old, code in codes.items():
        name = budget.names[old]
        if code not in budget.names or name.startswith("UNDISTRIBUTED"):
            budget.names[code] = name


def _online_rows(page) -> list[tuple[str, str, list[Decimal | None]]]:
    """Each row as (words, account number, amounts), with a name or number that is wrapped put together."""
    words = sorted(((w[1] + w[3]) / 2, w[0], w[2], w[4]) for w in page.get_text("words"))
    rows, last = [], None
    for word in words:
        if last is None or word[0] - last >= ONLINE_ROW_GAP:
            rows.append([])
        rows[-1].append(word)
        last = word[0]
    out = []
    for row in rows:
        code, across = "", sorted(row, key=lambda w: w[1])
        if first := next((w for w in across if ONLINE_CODE.fullmatch(w[3])), None):
            left, right = first[1], first[2]
            rest = [w for w in across if w[3][-1:] != "-" and w[0] > first[0] and left <= w[1] and w[2] <= right + 2 and ONLINE_CODE_END.fullmatch(w[3])]
            code = first[3] + (rest[0][3] if first[3].endswith("-") and rest else "")
            left = min([left, *(w[1] for w in rest)])
            named, amounts = [w for w in row if w[1] < left], [w for w in across if w[1] > right]
        else:
            cut = len(across)
            while cut and (across[cut - 1][3] == "-" or parse_amount(across[cut - 1][3]) is not None):
                cut -= 1
            named, amounts = [w for w in row if w in across[:cut]], across[cut:]
        names: list[list[tuple]] = []
        for word in named:
            if not names or word[0] - names[-1][0][0] > 2:  # words of one printed line can differ by a fraction of a point
                names.append([])
            names[-1].append(word)
        out.append((" ".join(w[3] for line in names for w in sorted(line, key=lambda n: n[1])), code,
                    [Decimal(0) if w[3] == "-" else parse_amount(w[3]) for w in amounts]))
    return out


def _read_online(doc, year: str) -> MunicipalBudget:
    budget = MunicipalBudget("new-rochelle-online", year)
    side = ""
    group_from = department_from = 0  # the first line that the next total adds up
    everything: dict[str, Decimal] = {}  # the revenue as listed in one place
    listed = False
    by_department: Counter = Counter()
    for number, page in enumerate(doc, 1):
        if ONLINE_END.search(page.get_text()):
            budget.remarks.append("only the general fund is read; this book numbers the accounts of its other funds in another way")
            break
        for name, code, amounts in _online_rows(page):
            if heading := re.match(r"(?:SUMMARY OF (REVENUE|EXPENDITURE)S|(Revenue|Expenditure)s by )", name):
                side = "revenue" if (heading[1] or heading[2]).upper() == "REVENUE" else "expense"
            if named := re.fullmatch(r"(\d{4}) - ([A-Z].*)", name):  # the chart above the table cuts a long name short
                words = " ".join(w for w in named[2].split() if not re.fullmatch(r"-?\$?[\d,.]+%?", w)).removesuffix(" -")
                budget.names[named[1]] = max(words, budget.names.get(named[1], ""), key=len)
            account = ONLINE_ACCOUNT.fullmatch(code)
            filled = len(amounts) == ONLINE_COLUMNS and None not in amounts
            if account and not filled:
                budget.unread.append((number, f"{name} {code}"))
            elif account and side == "revenue" and listed:  # again, with its department
                by_department[code] += amounts[-1]
            elif account:
                line = Line(number, "A", account["function"], account["object"].replace("-", "."), name, amounts[-1], "", side,
                            "Savings from earlier years" if side == "revenue" and account["object"].startswith(("98", "99")) else "")
                budget.lines.append(line)
                if side == "revenue":
                    everything[code] = everything.get(code, Decimal(0)) + amounts[-1]
            elif filled and name.startswith("Total "):
                whole = name in ("Total Revenues", "Total Expenditures")
                lines = budget.lines[department_from if whole else group_from:]
                if lines:
                    total = Total(number, name, amounts[-1], lines=lines, after=lines[-1])
                    total.off_by = total.amount - sum(x.amount for x in lines)
                    total.matches = abs(total.off_by) <= ROUNDING
                    budget.totals.append(total)
                group_from = len(budget.lines)
                if whole:
                    department_from = group_from
                    listed = listed or bool(lines) and side == "revenue"
    budget.uncovered = [x for x in budget.lines[department_from:] if x.amount]
    for code in sorted({*everything, *by_department}):
        if by_department and everything.get(code, 0) != by_department[code]:
            budget.unread.append((0, f"revenue {code}: {everything.get(code, 0):,} in the full list, {by_department[code]:,} by department"))
    sums = {s: sum(x.amount for x in budget.lines if x.side == s) for s in ("revenue", "expense")}
    if abs(sums["revenue"] - sums["expense"]) > ROUNDING:
        budget.unread.append((0, f"revenue of {sums['revenue']:,} against spending of {sums['expense']:,}"))
    return budget


@book_errors.checked
def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        if sum(bool(ONLINE_FOOTER.search(p.get_text())) for p in doc) > len(doc) / 2:
            return _read_online(doc, year)
        pages, old = _pages(doc)
    titles = [t for t in map(_title, pages) if t]
    if sum(t["kind"] == "APPROPRIATIONS" for t in titles) < LEAST_PAGES:
        return None
    year = Counter(t["year"] for t in titles).most_common(1)[0][0]
    relabeled = [_relabel(rows, year) for rows in pages]
    pages = [rows for rows, _ in relabeled]
    if old:
        budget = _read_old(pages, year)
        _against_departments(pages, budget)
        _with_state_codes(budget)
    else:
        budget = read_department_pages(None, year, pages)
        _with_own_revenue(budget, pages)
        _against_departments(pages, budget)
    _against_summary(pages, budget)
    for number, (_, word) in enumerate(relabeled, 1):
        if word:
            budget.remarks.append(f"page {number} heads its last column \"{word.capitalize()}\", not \"Adopted\"; "
                                  "its amounts are the ones that the summaries of the adopted budget add up")
    for fund in sorted({x.fund for x in budget.lines} - {x.fund for x in budget.lines if x.side == "expense"}):
        budget.remarks.append(f"{fund}: its spending is left out, because this book has no page that lists it for that fund alone")
    return budget
