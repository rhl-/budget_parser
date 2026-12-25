"""The City of Peekskill's budget books, from the same accounting program as the Village of Ossining's oldest ones, and from a spreadsheet.

2019 to 2022   a spreadsheet: a heading for each department, then an object (402), its name and the amounts, the adopted budget last
2023 to 2026   reports of the accounting program: an account code (001.1210.0100) and its name, then the amounts on a row
               of their own. Under many accounts stand the items asked for, which add up to the account's amount
2027 on        a spreadsheet: the account code, its name and the amounts on one row, and the adopted budget last

The older books also hold the reports of the city manager's and the departments' requests. Their column for the adopted
budget was still empty when they were printed, so they are left out, even where a fund (section 8 in 2025) has no other report.
The water fund's pages of 2019 to 2022 do not print every account, so two of its departments add up to less than their totals.
"""
from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal

import pymupdf

from .. import municipal_pdf as shared
from .. import scans
from ..municipal_pdf import Line, MunicipalBudget, Total
from . import village_of_ossining as village

REPORT = re.compile(r"\bBUD4\d[15]0\b")
ITEMS = re.compile(r"^Rank \S+ Type\b")
TABLE_START = re.compile(r"(Type|Fund|Dept|Total|Grand) |\d{3}\.\d{4}\.\d{4}")
SCANNED_CODE = re.compile(r"\W*(0\d\d)\d?[.,]+([\dB]{4})[., ]+([\dB]{4})(?:[.,]+(\d{4}))?\b")
SHEET_CODE = re.compile(r"^(?P<fund>\d{3})\.(?P<function>\d{4})\.(?P<object>\d{4}|\dXXX)\b")
LINE_ITEMS = re.compile(r"BUDGET BY LINE ITEM (?P<fund>GENERAL|WATER|SEWER|SECTION 8) FUND\b")
FUNDS = {"GENERAL": "001", "WATER": "002", "SEWER": "003", "SECTION 8": "018"}  # the codes that the books from 2023 on print
LINE_ITEM = re.compile(r"^(?P<object>\d{3,4}) (?=[A-Z])")
SHEET_TOTAL = re.compile(r"\bTOTALS?\b")
SHEET_DEPARTMENT = re.compile(r"^DEPT (?P<function>\d{4}) (?P<name>[A-Z].*)$")
FOOTER = re.compile(r"[A-Z][A-Za-z0-9 ]+ - Page \d+ of \d+$")
FUND = re.compile(r"^Fund (\d{3}) ([A-Z].*)$")
_text = village._text


def whole_amounts(row: list[tuple]) -> list[tuple]:
    """Joins 1,031 and 659.00: every amount here has cents, so one without them goes on in the next word. The comma was too faint to see."""
    out = []
    for x0, x1, text in row:
        text = re.sub(r"(?<=\d),(?=\d\d\)?$)", ".", text)  # the same for the point before the cents
        if out and re.fullmatch(r"\d{3}(,\d{3})*\.\d\d\)?", text) and re.fullmatch(r"\(?\d{1,3}(,\d{3})*", out[-1][2]) and x0 - out[-1][1] < 6:
            x0, _, start = out.pop()
            text = f"{start},{text}"
        out.append((x0, x1, text))
    return out


def mend(rows: list[list[tuple]]) -> list[list[tuple]]:
    """Puts right the signs around an account code, a total or a zero that text recognition gets wrong. It changes no amount."""
    out, funds = [], Counter(m[1] for r in rows if (m := SCANNED_CODE.match(_text(r))))
    totals = False  # whether the total of a fund stands above; only the grand total can follow it
    for row in rows:
        text = _text(row := whole_amounts(row))
        if FOOTER.match(text):
            continue
        words, amounts = shared._trailing_amounts(row)
        if m := SCANNED_CODE.match(text):
            numbers = f"{m[2]}.{m[3]}".replace("B", "8")
            code, taken = f"{funds.most_common(1)[0][0]}.{numbers}" + (f".{m[4]}" if m[4] else ""), 1
            while len(" ".join(w[2] for w in row[:taken])) < m.end():
                taken += 1
            row = [(row[0][0], row[taken - 1][1], code), *row[taken:]]
        elif m := re.match(r"Tota\S? ?(Dept|Fund|Type)\b", text):
            row = [(*row[0][:2], "Total"), (*row[0][:2], m[1]), *(w for w in row if not re.match(r"Tota|Dept$|Fund$|Type$", w[2]))]
            totals = m[1] != "Dept"
        elif m := re.match(r"Type ?([RE])\b", text):
            row = [(*row[0][:2], f"Type {m[1]}"), (*row[-1][:2], "Revenue" if m[1] == "R" else "Expense")]
            totals = False
        elif totals and words and len(amounts) >= 6:
            row = [(*row[0][:2], "Grand Total"), *row[len(words):]]
        cut = len(shared._trailing_amounts(row)[0])
        out.append(row[:cut] + [(x0, x1, "0.00" if w == "0" else w) for x0, x1, w in row[cut:]])
    return out


def one_heading(rows: list[list[tuple]]) -> list[list[tuple]]:
    """The heading above the columns as one row, and nothing to the right of the adopted column, where some reports print the change."""
    top = next((i for i, r in enumerate(rows) if "Period From" in _text(r)), None)
    first = next((i for i, r in enumerate(rows) if top is not None and i > top and TABLE_START.match(_text(r))), None)
    if first is None:
        return rows
    heading = [w for r in rows[top + 1:first] for w in r]
    edge = max((w[1] for w in heading if w[2] == "ADOPTED"), default=None)
    if edge is None:
        return rows
    heading.sort(key=lambda w: w[2] != "Description")  # the shared reader knows a heading by this word
    return [*rows[:top + 1], *([w for w in r if w[0] < edge + 3] for r in (heading, *rows[first:]))]


def without_items(pages: list[tuple[int, list]]) -> tuple[list[tuple[int, list]], list[tuple[int, str]]]:
    """Leaves out the items listed under an account, which end with the row of the account's own amounts: no name, and one in every column.

    Also leaves out the accounts with a name but no amounts at all, and returns them apart.
    """
    account = village.STYLES["own-row"][1]
    out, blank, inside = [], [], False
    for number, rows in pages:
        kept, heading = [], True
        for row in rows:
            text = _text(row)
            if heading:
                heading = not village.LAST_HEADING.match(text)
                kept.append(row)
                continue
            # A rule in place of an amount means none.
            row = [(x0, x1, "0.00" if re.fullmatch(r"_{4,}", w) else w) for x0, x1, w in row]
            words, amounts = shared._trailing_amounts(row)
            if ITEMS.match(text):
                inside = True
            elif inside and (account.match(text) or not words and len(amounts) >= 6):
                inside = False
            if inside:
                continue
            if (account.match(text) or text.startswith("Total ")) and kept and account.match(before := _text(kept[-1])) and not shared._trailing_amounts(kept[-1])[1]:
                blank.append((number, before))
                kept.pop()
            kept.append(row)
        out.append((number, kept))
    return out, blank


def adopted_reports(pages: list[tuple[int, list]], year: str) -> list[tuple[int, list]]:
    """The pages of the reports that hold the adopted budget, each once.

    They are titled so, or, in 2026, the book is. That book prints the pages of each department a second time in its later part.
    """
    heads = {n: " ".join(map(_text, rows[:9])) for n, rows in pages}
    title = re.compile(rf"\b{year} Adopted Budget\b", re.I)
    reports = [(n, rows) for n, rows in pages if REPORT.search(heads[n]) and "Parameters" not in heads[n]]
    titled = [(n, rows) for n, rows in reports if title.search(heads[n])]
    if not titled and not any(title.search(heads[n]) for n, _ in pages[:3]):
        return []
    out, seen, last, again = [], set(), set(), False  # last: the accounts of the page before, whose lowest one can go on overleaf
    for number, rows in titled or reports:
        accounts = {m[0] for r in rows if (m := village.STYLES["own-row"][1].match(_text(r)))}
        if accounts:  # a page with none holds the last totals of the page before
            again = len(accounts & seen) > len(accounts) / 2
            if again:
                seen |= last
        if not again:
            out.append((number, rows))
            seen |= last
            last = accounts or last
    return out


def left_out(budget: MunicipalBudget, pages: list[tuple[int, list]]) -> list[str]:
    """Remarks on the funds of which the book has only a report of the proposed budget."""
    names = {m[1]: m[2] for _, rows in pages if REPORT.search(" ".join(map(_text, rows[:9]))) for r in rows[:16] if (m := FUND.match(_text(r)))}
    included = {name for fund, name in names.items() if any(x.fund == fund for x in budget.lines)}
    return [f"{name.capitalize()}: the book prints only the proposed budget of this fund, so it is not included here"
            for fund, name in sorted(names.items()) if name not in included]


def read_sheets(pages: list[tuple[int, list]], year: str) -> MunicipalBudget:
    """Reads the spreadsheets, whose last column is the adopted budget. A row with fewer amounts was left blank there."""
    budget = MunicipalBudget("spreadsheet", year)
    stack: list[tuple[Decimal, list]] = []
    right, fund, function = 0.0, "", ""
    for number, rows in pages:
        rows = [[w for w in r if w[2] != "$"] for r in rows]
        if m := next(filter(None, (LINE_ITEMS.search(_text(r)) for r in rows)), None):
            if FUNDS[m["fund"]] != fund:
                fund = FUNDS[m["fund"]]
                function = "0" + fund  # its revenue, up to the first department
            rows = [r for r in rows if not LINE_ITEMS.search(_text(r))]
        right = max((r[-1][1] for r in rows if SHEET_CODE.match(_text(r)) or fund and len(shared._trailing_amounts(r)[1]) >= 5), default=right)
        if fund:
            heading = [w[2] for r in rows[:9] for w in r if w[1] > right - 55 and w[0] < right + 5]
            if year not in heading or not {"ADOPTED", "ADPOTED"} & set(heading):  # one book misspells it
                budget.skipped.append(number)
                continue
        budget.columns[f"{year} ADOPTED BUDGET"] += 1
        for row in rows:
            words, amounts = shared._trailing_amounts(row)
            label = _text(words)
            if m := SHEET_DEPARTMENT.match(label):
                function = m["function"]
                budget.names.setdefault(function, m["name"])
            m = LINE_ITEM.match(label) if fund else SHEET_CODE.match(label)
            if not m and not (SHEET_TOTAL.search(label) and amounts):
                continue
            here = [v for x, v in amounts if abs(x - right) < 12]
            if not here:
                budget.blank.append((number, _text(row)))
            elif len(here) > 1:
                budget.unread.append((number, _text(row)))
            elif m:
                code = (fund, function) if fund else (m["fund"], m["function"])
                line = Line(number, *code, m["object"], label[m.end():].strip(), here[0], "", "revenue" if code[1].startswith("0") else "expense")
                budget.lines.append(line)
                stack.append((line.amount, [line]))
            else:
                budget.totals.append(Total(number, label, here[0]))
                shared._collapse(stack, budget.totals[-1])
                if budget.totals[-1].off_by:  # the book rounds each line, but a larger total adds up the totals as printed
                    stack[-1] = (here[0], stack[-1][1])
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def read_book(book, year: str) -> MunicipalBudget | None:
    """Reads a book, given as a path or as bytes."""
    with pymupdf.open(stream=book, filetype="pdf") if isinstance(book, bytes) else pymupdf.open(book) as doc:
        scanned, looked_twice = doc.metadata.get("producer") == scans.PRODUCER, doc.metadata.get("subject") == scans.TWICE
        pages = [(n, rows) for n, p in enumerate(doc, 1) if (rows := shared.page_rows(p) if scanned else village.rows_of(p))]
    sheets = [(n, rows) for n, rows in pages if f"{year} ADOPTED BUDGET" in map(_text, rows[:4])
              and any(SHEET_CODE.match(t) or t.startswith("TOTAL ") for t in map(_text, rows))]
    items = [(n, rows) for n, rows in pages if any(LINE_ITEMS.search(_text(r)) for r in rows)]
    if max(len(sheets), len(items)) >= 10:
        budget = read_sheets(sheets if len(sheets) > len(items) else items, year)
        return budget if budget.lines else None  # a proposed budget has no such column
    if scanned:
        pages = [(n, mend(rows)) for n, rows in pages]
    tables, blank = without_items([(n, one_heading(rows)) for n, rows in adopted_reports(pages, year)])
    if len(tables) < 10:
        return None
    budget = village.read_tables(tables, "own-row", year)
    budget.scanned, budget.looked_twice = scanned, looked_twice
    budget.blank += blank
    budget.remarks += left_out(budget, pages)
    return budget


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    budget = read_book(scan or path, year)
    if not scan or budget is None or budget.looked_twice or not budget.problems() or len(budget.bad_pages()) > shared.MOST_PAGES_AGAIN:
        return budget

    def check(book):
        now = read_book(book, year)
        return (now.problems(), len(now.lines)) if now else (["cannot be read"] * 10_000, 0)

    # A fund's revenue has one total, so a page can read right and still count for nothing until another page does too.
    for _ in range(2):
        before = len(budget.problems()), -len(budget.lines)
        scans.second_look(path, scan, lambda book: read_book(book, year).bad_pages(), check)
        budget = read_book(scan, year)
        if not budget.problems() or (len(budget.problems()), -len(budget.lines)) >= before:
            break
    return budget
