"""The Village of Pelham's budget books, which list every account of the general fund.

To 2021-22  a report of the village's accounting program (BUD4050): the account and its name on one row, its amounts on a
            later one, the lines an amount is made of in between, and a total for every kind of cost, department and side
2022-23 on  an online budget tool. A long name is wrapped around the row its amounts are on. Each account is printed again
            for its department, its kind of cost and its service, so it is taken once and must be the same everywhere
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

import pymupdf

from ..municipal_pdf import Line, MunicipalBudget, Total, _collapse, page_rows, parse_amount

CODE = re.compile(r"(?P<fund>[A-Z]{1,2})\.(?P<function>\d{4})(?:\.(?P<object>\d+(?:\.\d+)?))?")
STATED_NEAR = 25  # on that page the year is centered over its amounts
NEAR = 5  # points an amount may end from the right edge of its column

REPORT = re.compile(r"\bBUD40\d\d\b.*Account Table: A\b")  # the head of the report's pages
REPORT_TOTAL = re.compile(r"Total (?P<what>Group|Item|Type)\b ?(?P<code>\w+)?|Grand Total")
SIDES = {"R": "revenue", "E": "expense"}

ROW_GAP = 12  # points between the middles of two rows of the online books; the lines of a wrapped name stand closer
TABLES = {"Revenue Source": "revenue", "Expenditures": "expense", "Expense Objects": "expense"}
TAX_RATE = "Calculation of Village Tax Rate"  # the page that states what the whole budget comes to
STATED = {"Total Appropriations": "expense", "Total Revenues & Surplus": "revenue"}


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        texts = [" ".join(p.get_text().split()) for p in doc]
        report = [(n, page_rows(p)) for n, (p, t) in enumerate(zip(doc, texts), 1) if REPORT.search(_heads(p))]
        if len(report) >= 10:
            return read_report(report, year)
        if sum("Account ID" in t for t in texts) >= 10:
            budget = read_online([(n, online_rows(p.get_text("words"))) for n, p in enumerate(doc, 1)], year)
            pages = {x.page for x in budget.lines}
            budget.tentative = sum(bool(re.search("tentative budget page", t, re.I)) for n, t in enumerate(texts, 1) if n in pages)
            return budget
    return None


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def _heads(page) -> str:
    return " ".join(map(_text, page_rows(page)[:5]))


def _line(page: int, code: re.Match, name: str, amount, side: str = "") -> Line:
    return Line(page, code["fund"], code["function"], code["object"] or "", name, amount, "", side)


def _close(budget: MunicipalBudget, stack: list, total: Total) -> None:
    budget.totals.append(total)
    _collapse(stack, total)


def _uncovered(stack: list) -> list[Line]:
    return [x for _, lines in stack for x in lines if None not in lines and x.amount]


# The accounting program's report


def report_columns(rows: list[list[tuple]], year: str) -> tuple[int, list[float], float] | None:
    """The row the table starts at, the right edges of its columns, and that of the adopted budget: ADOPTED under the year it ends in."""
    start = next((i for i, r in enumerate(rows[:12], 1) if _text(r).count("Stage") > 1), 0)
    heads = [w for r in rows[:start] for w in r]
    named = sorted((x1, text) for _, x1, text in heads if re.fullmatch(r"20\d\d", text))
    years = [x1 for x1, text in named if text == "20" + year[-2:]]
    edges = [x1 for _, x1, text in heads if text == "ADOPTED" and any(abs(x1 - y) < NEAR for y in years)]
    return (start, [x1 for x1, _ in named], edges[0]) if len(edges) == 1 else None


def read_report(pages: list[tuple[int, list[list[tuple]]]], year: str) -> MunicipalBudget:
    budget = MunicipalBudget("pelham-report", year)
    stack: list = []
    unsided: list[Line] = []  # the total of a side says which side the lines above it are on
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
            full = all(any(abs(x1 - c) < NEAR for x1, _ in amounts) for c in columns[:3])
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
            here = [a for x1, a in amounts if abs(x1 - edge) < NEAR]
            if len(here) != 1:
                budget.unread.append((number, f"{what[0]} {name}"))
            elif is_line:
                line = _line(number, what, name, here[0])
                budget.lines.append(line)
                unsided.append(line)
                stack.append((line.amount, [line]))
                latest = what[0]
            elif what[0] == "Grand Total":  # revenue less spending
                gap = sum(x.amount if x.side == "revenue" else -x.amount for x in budget.lines)
                budget.totals.append(Total(number, "Grand Total", here[0], here[0] == gap, budget.lines[-1], list(budget.lines)))
            else:
                _close(budget, stack, Total(number, f"{what[0]} {name}".strip(), here[0]))
                if what["what"] == "Item" and name:
                    budget.names[what["code"]] = name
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
