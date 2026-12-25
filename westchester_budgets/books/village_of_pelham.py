"""The Village of Pelham's budget books, which list every account of the general fund.

To 2021-22  a report of the village's accounting program (BUD4050): the account and its name on one row, its amounts on a
            later one, the lines an amount is made of in between, and a total for every kind of cost, department and side.
            Older books are scans, which are read in several ways where something does not add up. Some have a second
            report, for the capital fund
2022-23 on  an online budget tool. A long name is wrapped around the row its amounts are on. Each account is printed again
            for its department, its kind of cost and its service, so it is taken once and must be the same everywhere
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from ..municipal_pdf import MOST_PAGES_AGAIN, Line, MunicipalBudget, Total, _collapse, page_rows, parse_amount
from .town_of_cortlandt import _again

CODE = re.compile(r"(?P<fund>[A-Z]{1,2})\.(?P<function>\d{4})(?:\.(?P<object>\d+(?:\.\d+)?))?")
STATED_NEAR = 25  # on that page the year is centered over its amounts
NEAR = 5  # points an amount may end from the right edge of its column
NEAR_SCAN = 20  # the same on a scan; its columns stand more than 60 apart

WAYS = (((400, True), (240, True)), ((350, True), (270, True)))  # the sizes to read the pictures of a scan at again
FIVE = re.compile(r"^(\(?)[§$](?=[\d,]*\.\d\d$)")  # the report prints no dollar signs before its amounts
CONFUSED = ((4, 1), (6, 8), (5, 9))  # what a digit was read as, and what it can be: a 1 can look like a 4 and an 8 like a 6, and § stands for a 5 or a 9
POWER = re.compile(r"10*(\.0+)?")
LOST_START = re.compile(r"\D{0,3}\d??(\d{2,4})[.,]+(\d{3})")  # 70,120, where a hole in the paper hides the start of A.8170.120
MISREAD_CODE = re.compile(r"\W{0,3}\d?([AH4])[.,]?(\d{4})(?:[.,]+(\d{1,3})(?:[.,]+(\d))?)?")  # A.1230.101 read as A.1230,101 or 4.1230.101
REPORT = re.compile(r"\bBUD40\d\d\b.*Account Table: [A-Z]\b")  # the head of the report's pages; the capital fund, H, has a report of its own
REPORT_TOTAL = re.compile(r"(?:Total|\S{4,7}(?= Group| \S{3,5} \d{4}\b)) (?P<what>Group|Type|\W?\w{2,4}(?= \d{4}\b))\b ?(?P<code>\w+)?|Grand Total")  # Total and Item can be misread
SIDES = {"R": "revenue", "E": "expense"}

ROW_GAP = 12  # points between the middles of two rows of the online books; the lines of a wrapped name stand closer
TABLES = {"Revenue Source": "revenue", "Expenditures": "expense", "Expense Objects": "expense"}
TAX_RATE = "Calculation of Village Tax Rate"  # the page that states what the whole budget comes to
STATED = {"Total Appropriations": "expense", "Total Revenues & Surplus": "revenue"}


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(scan or path) as doc:
        texts = [" ".join(p.get_text().split()) for p in doc]
        rows = [(n, page_rows(p)) for n, p in enumerate(doc, 1)]
        report = [(n, r) for n, r in rows if (report_columns(r, year) if scan else REPORT.search(" ".join(map(_text, r[:5]))))]
        if len(report) >= 10:
            return read_scan(path, scan, report, year) if scan else read_report(report, year)
        if sum("Account ID" in t for t in texts) >= 10:
            budget = read_online([(n, online_rows(p.get_text("words"))) for n, p in enumerate(doc, 1)], year)
            pages = {x.page for x in budget.lines}
            budget.tentative = sum(bool(re.search("tentative budget page", t, re.I)) for n, t in enumerate(texts, 1) if n in pages)
            return budget
    return None


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def _line(page: int, code: re.Match, name: str, amount, side: str = "") -> Line:
    return Line(page, code["fund"], code["function"], code["object"] or "", name, amount, "", side)


def _close(budget: MunicipalBudget, stack: list, total: Total) -> None:
    budget.totals.append(total)
    _collapse(stack, total)


def _misread(stack: list, total: Total) -> None:
    """Puts right a digit that these scans are known to hide, where that alone explains why a total differs from its lines.

    The larger totals further on, and the revenue equal to the spending, prove it.
    """
    value, last = stack[-1]
    if not total.amount and 0 < value < 10 and last[-1] is not None:  # 0.00 read as 6.00
        last[-1].amount = parse_amount("0")
        stack[-1] = (last[-1].amount, last)
        return
    if not value and 0 < total.amount < 10:
        total.amount = value
        return
    running, gaps = 0, []
    for i in range(len(stack) - 1, -1, -1):
        if stack[i][1][0].side != stack[-1][1][0].side:
            break
        running += stack[i][0]
        gaps.append((i, running, running - total.amount))
    if any(not gap for *_, gap in gaps):
        return
    for i, running, gap in gaps:
        for read, right in CONFUSED:
            step = abs(gap) / abs(read - right)
            if not POWER.fullmatch(str(step)):
                continue
            if gap == (right - read) * step and total.amount // step % 10 == read:
                total.amount = running
                return
            lines = [x for _, group in stack[i:] for x in group if x and x.amount // step % 10 == read]
            if gap == (read - right) * step and len(lines) == 1:
                place = next(k for k in range(i, len(stack)) if any(x is lines[0] for x in stack[k][1]))
                lines[0].amount -= gap
                stack[place] = (stack[place][0] - gap, stack[place][1])
                return


def _uncovered(stack: list) -> list[Line]:
    return [x for _, lines in stack for x in lines if None not in lines and x.amount]


# The accounting program's report


def mended(row: list[tuple]) -> list[tuple]:
    """A row of a scan, with its account and amounts written as the book writes them."""
    row = [(x0, x1, FIVE.sub(r"\g<1>5", re.sub(r"(?<=,\d{3}),(?=\d\d\)?$)", ".", text))) for x0, x1, text in row]
    for i, (x0, x1, text) in enumerate(row[:2]):  # specks at the edge of the page can come first
        if (m := MISREAD_CODE.fullmatch(text)) and x0 < 100 and ("." in text or "," in text):
            return [(x0, x1, ".".join(part for part in (m[1].replace("4", "A"), *m.groups()[1:]) if part)), *row[i + 1:]]
    return row


def _one_department(code: str, lines: list[Line]) -> str:
    """A department's total and the lines since the one before have the same number, so one that differs was misread."""
    usual = Counter([code, *(x.function for x in lines)]).most_common(1)[0][0]
    for x in lines:
        x.function = usual
    return usual


def _in_order(lines: list[Line]) -> None:
    """A.3120.421.1 can be read as A.3120.424.1. Where the 1 puts an account in its place between the ones around it, it is a 1."""
    parts = lambda text: [int(p) for p in text.split(".")]  # noqa: E731
    for a, b, c in zip(lines, lines[1:], lines[2:]):
        if (a.fund, a.function) == (b.fund, b.function) == (c.fund, c.function) and a.object and b.object and c.object:
            low, high = parts(a.object), parts(c.object)
            if low < high and not low <= parts(b.object) <= high:
                fits = [v for m in re.finditer("4", b.object) if low < parts(v := f"{b.object[:m.start()]}1{b.object[m.end():]}") < high]
                b.object = fits[0] if len(fits) == 1 else b.object


def restored(rows: list[list[tuple]]) -> list[list[tuple]]:
    """The rows of a page. An account whose start is lost belongs to the department above or below, whichever ends in the digits that are left."""
    out, above = [], ""
    rows = list(map(mended, rows))
    fund = next((r[i + 2][2] for r in rows[:8] for i in range(len(r) - 2) if [w[2] for w in r[i:i + 2]] == ["Account", "Table:"]), "A")
    codes = [CODE.fullmatch(row[0][2]) for row in rows]
    for number, row in enumerate(rows):
        near = {above, next((c["function"] for c in codes[number + 1:] if c), "")} - {""}
        for i, (x0, x1, text) in enumerate(row[:2]):
            ends = [f for f in near if (m := LOST_START.fullmatch(text)) and f.endswith(m[1])]
            if len(ends) == 1 and x1 < 100 and len(row) > 2 and parse_amount(row[-1][2]) is None:
                row = [(x0, x1, f"{fund}.{ends[0]}.{text[-3:]}"), *[w for w in row[:i] + row[i + 1:] if w[0] > x1]]
                break
        if code := CODE.fullmatch(row[0][2]):
            above = code["function"]
            row = [(*row[0][:2], fund + row[0][2][row[0][2].index("."):]), *row[1:]]  # a report has only one fund
        out.append(row)
    return out


def voted(readings: list[list[list[tuple]]]) -> list[list[tuple]]:
    """The rows of the first reading of a page, with every word as most readings have it. A word that only one has is dirt."""
    first, *others = readings
    same = [[row] for row in first]
    for other in others:
        for i, j in _pairs(first, other):
            same[i].append(other[j])
    out = []
    for rows in same:
        words: list[list[tuple]] = []  # the same word in each reading, told by its right edge
        for w in (w for r in rows for w in r):
            place = next((p for p in words if abs(p[0][1] - w[1]) < 5), None)
            place.append(w) if place else words.append([w])
        kept = [(p[0][0], p[0][1], Counter(w[2] for w in p).most_common(1)[0][0]) for p in words if len(rows) < 3 or len(p) > 1]
        out.append(sorted(kept) or rows[0])
    return out


def _pairs(one: list[list[tuple]], other: list[list[tuple]]) -> list[tuple[int, int]]:
    """Which rows of two readings of a page are the same: the pairs, in the order of the page, that have the most in common."""
    best = [[0] * (len(other) + 1) for _ in range(len(one) + 1)]
    alike = [[_alike(a, b) for b in other] for a in one]
    for i in range(len(one) - 1, -1, -1):
        for j in range(len(other) - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + alike[i][j])
    pairs, i, j = [], 0, 0
    while i < len(one) and j < len(other):
        if alike[i][j] and best[i][j] == best[i + 1][j + 1] + alike[i][j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def _alike(one: list[tuple], other: list[tuple]) -> float:
    """The share of the words of two rows that are the same and stand in the same place."""
    common = sum(any(a[2] == b[2] and abs(a[1] - b[1]) < 5 for b in other) for a in one)
    return common / max(len(one), len(other)) if 3 * common >= max(len(one), len(other)) else 0


def read_scan(path, scan, pages: list[tuple[int, list[list[tuple]]]], year: str) -> MunicipalBudget:
    """A scanned report. Pages on which something does not add up are read again in other ways, and the readings vote."""
    readings = {n: [restored(rows)] for n, rows in pages}
    budget = read_report([(n, r[0]) for n, r in readings.items()], year, NEAR_SCAN)
    for ways in WAYS:
        budget.scanned = True
        bad = budget.bad_pages() | {t.after.page for t in budget.totals if not t.matches and t.after} | {x.page for x in budget.lines if re.match(r"\d{4}", x.object)}
        if not bad or len(bad) > MOST_PAGES_AGAIN:  # nothing to mend, or too poor a scan
            break
        for n, more in _again(Path(path), Path(scan), bad & set(readings), ways).items():
            readings[n] += [restored(rows) for rows in more]
        budget = read_report([(n, restored(voted(r))) for n, r in readings.items()], year, NEAR_SCAN)
    _in_order(budget.lines)
    budget.scanned = budget.looked_twice = True
    return budget


def report_columns(rows: list[list[tuple]], year: str) -> tuple[int, list[float], float] | None:
    """The row the table starts at, the right edges of its columns, and that of the adopted budget: ADOPTED under the year it ends in."""
    start = max((i for i, r in enumerate(rows[:14], 1) if "Stage" in _text(r).split()), default=0)
    heads = [w for r in rows[:start] for w in r]
    named = sorted((x1, text) for _, x1, text in heads if re.fullmatch(r"20\d\d", text))
    years = [x1 for x1, text in named if text == "20" + year[-2:]]
    edges = [x1 for _, x1, text in heads if text == "ADOPTED" and any(abs(x1 - y) < NEAR_SCAN for y in years)]
    return (start, [x1 for x1, _ in named], edges[0]) if edges and max(edges) - min(edges) < NEAR else None


def read_report(pages: list[tuple[int, list[list[tuple]]]], year: str, near: float = NEAR) -> MunicipalBudget:
    budget = MunicipalBudget("pelham-report", year)
    stack: list = []
    unsided: list[Line] = []  # the total of a side says which side the lines above it are on
    department: list[Line] = []  # the lines since the total of the department before
    waiting = None  # the account, or the total, whose amounts are still to come
    latest = ""  # the account read last; at the top of the next page its name can come again without its amounts
    for number, rows in pages:
        if not (found := report_columns(rows, year)):
            budget.skipped.append(number)
            continue
        start, columns, edge = found
        budget.columns["ADOPTED"] += 1
        for row in rows[start:]:
            amounts = [(x1, a) for _, x1, text in row if (a := parse_amount(text)) is not None]
            words = [w for w in row if parse_amount(w[2]) is None]
            # A line that an amount is made of fills only the last columns, not the first, which hold earlier years.
            full = sum(any(abs(x1 - c) < near for x1, _ in amounts) for c in columns[:3]) > 1
            code, total = CODE.fullmatch(row[0][2]), REPORT_TOTAL.match(_text(row))
            if code or total:
                if waiting and not (code and waiting[2] and waiting[0][0] == code[0]) and waiting[0][0] != latest:
                    budget.unread.append((number, f"no amounts for {waiting[1] or waiting[0][0]}"))
                waiting = (code or total, "" if total else _text(row[1:]), bool(code))
                if not full:
                    continue
            if not waiting:
                if full:
                    budget.unread.append((number, _text(row)))
                continue
            what, name, is_line = waiting
            if not full:
                # The name of a total stands on the row below it. At the top of a page the heading comes again.
                if not is_line and not amounts and not re.match(r"(Item|Group|Type) ", _text(row)) and not _text(row).isdigit():
                    waiting = (what, f"{name} {_text(row)}".strip(), is_line)
                continue
            if not is_line and not total:
                name = f"{name} {' '.join(w[2] for w in words if not w[2].endswith('%'))}".strip()
            waiting = None
            here = [a for x1, a in amounts if abs(x1 - edge) < near]
            if len(here) != 1:
                budget.unread.append((number, f"{what[0]} {name}"))
            elif is_line:
                line = _line(number, what, name, here[0])
                budget.lines.append(line)
                unsided.append(line)
                department.append(line)
                stack.append((line.amount, [line]))
                latest = what[0]
            elif what[0] == "Grand Total":  # revenue less spending
                gap = sum(x.amount if x.side == "revenue" else -x.amount for x in budget.lines if x.fund == budget.lines[-1].fund)
                budget.totals.append(Total(number, "Grand Total", here[0], here[0] == gap, budget.lines[-1], list(budget.lines)))
            else:
                total = Total(number, f"{what[0]} {name}".strip(), here[0])
                if near == NEAR_SCAN and stack:
                    _misread(stack, total)
                _close(budget, stack, total)
                if what["what"] not in ("Group", "Type"):
                    code_ = _one_department(what["code"], department) if near == NEAR_SCAN else what["code"]
                    budget.names |= {code_: name} if name else {}
                    department = []
                if what["what"] == "Type" and what["code"] in SIDES:
                    for line in unsided:
                        line.side = SIDES[what["code"]]
                    unsided = []
    if waiting:
        budget.unread.append((pages[-1][0], f"no amounts for {waiting[0][0]}"))
    budget.uncovered = _uncovered(stack)
    _shorten(budget)
    return budget


# The online tool's books


def online_rows(words) -> list[list[tuple]]:
    """Rows as (x0, x1, text, line), with all the lines of a wrapped name in one row."""
    rows, last = [], None
    for middle, x0, x1, text in sorted(((w[1] + w[3]) / 2, w[0], w[2], w[4]) for w in words):
        if rows and any(t == text and abs(a - x0) < 1 and abs(m - middle) < 1 for a, _, t, m in rows[-1]):
            continue  # a heading printed twice, one a hair below the other
        if last is None or middle - last >= ROW_GAP:
            rows.append([])
        rows[-1].append((x0, x1, text, middle))
        last = middle
    return rows


def _name(words: list[tuple]) -> str:
    """The words of a wrapped name, line by line. Words of one line can differ by a fraction of a point."""
    return " ".join(w[2] for w in sorted(words, key=lambda w: (round((w[3] - words[0][3]) / 4), w[0])))


def online_column(head: list[tuple], below: list[list[tuple]], year: str) -> float | None:
    """The right edge of the budget year's column: the last one of dollars, if its heading says so."""
    edges = sorted(w[1] for r in below for w in r if w[2].lstrip("-(").startswith("$"))
    if not edges:
        return None
    before = max((x for x in edges if edges[-1] - x > NEAR), default=0)
    name = _name([w for w in head if w[0] > before and w[1] < edges[-1] + NEAR])
    fits = re.match(rf"(FY ?20{year[-2:]}|Fiscal Year {year})\b", name) and re.search(r"\bbudget", name, re.I) and not re.search(r"actual|\bvs\b|%", name, re.I)
    return edges[-1] if fits else None


def online_tables(pages, year: str, budget: MunicipalBudget):
    """The tables that list accounts, as (side, rows). A row is (page, code or None, name, amount)."""
    tables = []
    kind = None  # the first heading of the table we are in; a table can run on over many pages
    for number, rows in pages:
        heads = [i for i, r in enumerate(rows) if r and _name(r).startswith("Name ") and "Account" in _name(r)]
        for here, end in zip(heads, [*heads[1:], len(rows)]):
            below = rows[here + 1:end]
            edge = online_column(rows[here], below, year)
            if edge is None:
                if any(CODE.fullmatch(w[2]) for r in below for w in r):
                    budget.skipped.append(number)
                # Else only the first headings of a table fit on this page.
            for row in below if edge or not any("$" in w[2] for r in below for w in r) else []:
                code = next((m for w in row if (m := CODE.fullmatch(w[2]))), None)
                first = next((w[0] for w in row if CODE.fullmatch(w[2]) or w[2].lstrip("-(").startswith("$")), None)
                name = _name([w for w in row if first is None or w[0] < first])
                amounts = [a for w in row if edge and abs(w[1] - edge) < NEAR and w[2].lstrip("-(").startswith("$") and (a := parse_amount(w[2])) is not None]
                if first is None:
                    if name in TABLES:
                        kind = name
                        tables.append((TABLES[name], []))
                    continue
                if not kind and not code:
                    continue  # the figures of a chart below the table
                if not kind or not (code or name.startswith("Total ")):
                    budget.unread.append((number, name))
                elif len(amounts) != 1:
                    (budget.unread if amounts or not code else budget.blank).append((number, f"{name} {code[0] if code else ''}"))
                else:
                    tables[-1][1].append((number, code, name, amounts[0]))
                if name == f"Total {kind}:":
                    kind = None
    return tables


def stated_totals(pages, year: str) -> dict[str, Total]:
    """What the whole budget comes to, by side, from the page that works out the tax rate. It has a column for each of two years."""
    for number, rows in pages:
        if not any(TAX_RATE.lower() in _text(r).lower() for r in rows[:3]):
            continue
        # These rows stand close together, so they are told apart by the height of their words.
        lines = defaultdict(list)
        for word in (w for r in rows for w in r):
            lines[next((y for y in lines if abs(y - word[3]) < 3), word[3])].append(word)
        edges = [w[1] for line in lines.values() for w in line if w[2] == year]
        found = {}
        for line in lines.values():
            side = STATED.get(" ".join(w[2] for w in sorted(line) if parse_amount(w[2]) is None and not re.search(r"\d|^-$", w[2])))
            amounts = [a for w in line if edges and abs(w[1] - edges[0]) < STATED_NEAR and (a := parse_amount(w[2])) is not None]
            if side and len(amounts) == 1:
                found[side] = Total(number, f"{TAX_RATE}: {year}", amounts[0])
        if found:
            return found
    return {}


def read_online(pages, year: str) -> MunicipalBudget:
    budget = MunicipalBudget("pelham-online", year)
    tables = online_tables(pages, year, budget)
    found: dict[tuple, Line] = {}
    for side, rows in tables:
        stack, totals, new, times = [], [], False, Counter()
        for number, code, name, amount in rows:
            if not code:
                totals.append(Total(number, name, amount))
                _collapse(stack, totals[-1])
                continue
            times[code[0]] += 1
            key = (side, code[0], times[code[0]])
            if key not in found:
                new = True
                found[key] = _line(number, code, name, amount, side)
                budget.lines.append(found[key])
            elif found[key].amount != amount:
                budget.unread.append((number, f"{name} {code[0]}: {amount:,}, also printed as {found[key].amount:,}"))
            stack.append((amount, [found[key]]))
        budget.totals += [t for t in totals if new or not t.matches]  # the other tables print the same lines again
        budget.uncovered += _uncovered(stack)
    stated = stated_totals(pages, year)
    for side in ("revenue", "expense"):
        total = stated.get(side) or Total(0, f"no total {side} found", parse_amount("-1"))
        total.lines = [x for x in budget.lines if x.side == side]
        total.matches = total.amount == sum(x.amount for x in total.lines)
        budget.totals.append(total)
    _shorten(budget)
    return budget


def _shorten(budget: MunicipalBudget) -> None:
    """Accounts are named "POLICE DEPARTMENT.UTILITIES". Keep the first part once, as the name of the department."""
    parts = defaultdict(Counter)
    for x in budget.lines:
        if x.side == "expense" and "." in x.description:
            parts[x.function][x.description.split(".")[0]] += 1
    for function, names in parts.items():
        budget.names.setdefault(function, names.most_common(1)[0][0])
        for x in budget.lines:
            if x.function == function and x.side == "expense" and (part := x.description.partition("."))[0] in names and part[2].strip():
                x.description = part[2].strip()
