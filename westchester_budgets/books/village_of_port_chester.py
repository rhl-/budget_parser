"""The Village of Port Chester's budget books, from three programs.

2012 to 2020   a spreadsheet: a page for each department, whose lines carry only an object, "403 - EDUCATION & TRAINING"; 2012 and 2013 are scans
2021 to 2024   scanned reports of the accounting program that the Village of Ossining used too
2025 on        tables from a newer accounting program, with an account number such as A -1010-0403- before each line

Every book also lists the salary of each position, which repeats the lines for pay, so those pages are left out.
"""
from __future__ import annotations

import re
from decimal import Decimal

import pymupdf

from .. import municipal_pdf as shared, scans
from ..municipal_pdf import Line, MunicipalBudget, Style, Total
from . import village_of_ossining as ossining

HYPHENS = str.maketrans("‐‑", "--")
ACCOUNTS = Style("dashed-accounts", r"\b[A-Z] ?-\d{4}-\d{4}-", r"^(?P<fund>[A-Z]) ?-(?P<function>\d{4})-(?P<object>\d{4})?-?(?: -)?(?= )", skip_page=r"SALARY SCHEDULE")
PERCENT = re.compile(r"\s+-?[\d,.]+%$")  # the change from the year before, which stands before the amounts
SHEET = re.compile(r"\bFY 20\d\d-\d\d (?P<fund>GENERAL|SEWER) FUND (?P<side>REVENUES|APPROPRIATIONS)\b")
SHEET_FUNDS = {"GENERAL": "001", "SEWER": "002"}  # as the headings of the same pages number them
CODE = re.compile(r"^(?P<code>\d{4}|\d\.?\d\d)(?: ?- ?(?=[A-Z0-9])| (?=[A-Z]))(?P<name>.*)$")  # one book has 1.97 for 197
YEARS = re.compile(r"\bFY (?:20)?\d\d-\d\d\b")
NEAR = 25  # points an amount may stand from the right edge of its heading
LAST_HEADING = re.compile(r"% I ?\(D\)|^GENERAL FUND ?- ?001 .*ADOPTED$|^SEWER .*FUND ?- ?002.* ADOPTED$")


MOST_PAGES_AGAIN = 40  # the scans of 2012 and 2013 have a page for each department, and 1 is often read as 4
REPORT = re.compile(r"\bBUD4050\b")
SCANNED_CODE = re.compile(r"(\d{3})[., ]{1,2}(\d{4})[., ]{1,2}(\d{4})")  # its points can be read as commas, or not at all
REVENUE = "000"  # the reports list a fund's revenue under a department numbered as the fund, 0001 for 001
MISREAD_MINUS = re.compile(r"^[^\w(]+(?=[\d,.]+%$)")


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def rows_of(page) -> list[list[tuple]]:
    """The page's rows. The text decides which side is up, since some pages are turned the wrong way, or not at all."""
    lines = [line["dir"] for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_WORDS)["blocks"] for line in block.get("lines", ())]
    if sum(y < -0.9 for _, y in lines) > len(lines) / 2:
        page.set_rotation(90)
    elif sum(x > 0.9 for x, _ in lines) > len(lines) / 2:
        page.set_rotation(0)
    return [[(*w[:2], w[2].translate(HYPHENS)) for w in r] for r in shared.page_rows(page)]


def adopted_edge(headings: list[list[tuple]], year: str) -> tuple[float, float] | None:
    """Where the amounts of the adopted column end, and where the first column starts. The year stands above the word ADOPTED."""
    top = next((i for i, r in enumerate(headings) if len(YEARS.findall(_text(r))) > 1), len(headings))  # the title above also names the year
    wanted = [w[1] for r in headings[top:] for w in r if re.fullmatch(rf"{year[:4]}-{year[-2:]}", w[2])]
    adopted = [w[1] for r in headings[top:] for w in r if w[2] == "ADOPTED"]
    edges = {x for x in adopted if any(abs(x - y) < NEAR for y in wanted)}
    starts = [w[0] for r in headings[top:] for w in r if w[2] == "FY"]
    return (edges.pop(), min(starts) - 10) if len(edges) == 1 else None


def read_accounts(path, year: str) -> MunicipalBudget:
    """The newer books, whose department names stand on a row of their own, with the object 0000."""
    budget = shared.read(path, year, ACCOUNTS)
    code = re.compile(ACCOUNTS.code)
    for _, row in budget.blank:
        if (m := code.match(row)) and m["object"] == "0000":
            budget.names.setdefault(m["function"], row[m.end():].strip(" -"))
    budget.blank = [(n, row) for n, row in budget.blank if not ((m := code.match(row)) and m["object"] == "0000")]
    for line in budget.lines:
        line.description = PERCENT.sub("", line.description).strip(" -")
    return budget


def read_sheets(pages: list[tuple[int, list, re.Match]], year: str) -> MunicipalBudget:
    """The spreadsheet pages, given with their page numbers and titles."""
    budget = MunicipalBudget("department-sheets", year)
    stack: list[tuple[Decimal, list]] = []
    function, column = "", None
    for number, rows, title in pages:
        fund, side = SHEET_FUNDS[title["fund"]], "revenue" if title["side"] == "REVENUES" else "expense"
        first = next((i for i, r in enumerate(rows) if LAST_HEADING.search(_text(r))), -1) + 1
        if first:
            column = adopted_edge(rows[:first], year) or column  # a scan can garble a heading, which stands at the same place on every page
        if column is None:
            budget.skipped.append(number)
            continue
        right, start = column
        for row in rows[first:]:
            words, amounts = shared._trailing_amounts(row, start)
            if len(words) > 2 and words[0][2].isdigit() and CODE.match(_text(words[1:])):
                words = words[1:]  # on turned pages the page number stands beside a row
            label = _text(words)
            here = [v for x, v in amounts if abs(x - right) < NEAR]
            m = CODE.match(label)
            if side == "expense" and m and len(m["code"]) == 4 and "." not in m["code"] and not amounts:
                function = m["code"]
                budget.names.setdefault(function, m["name"])
                continue
            total = shared.TOTAL.search(label)
            if not m and not total:
                if len(here) == 1 and here[0] and label.startswith("RESERVE FOR"):  # the one kind of line without a number
                    budget.lines.append(Line(number, fund, "", "", label, here[0], "", side))
                    stack.append((here[0], [budget.lines[-1]]))
                elif any(here):
                    budget.unread.append((number, _text(row)))
                continue
            if len(here) != 1:  # a blank cell adds nothing
                (budget.unread if here else budget.blank).append((number, _text(row)))
            elif total:
                budget.totals.append(Total(number, label, here[0]))
                shared._collapse(stack, budget.totals[-1])
            else:
                account = (m["code"], "") if side == "revenue" else (function, m["code"].replace(".", ""))
                budget.lines.append(Line(number, fund, *account, m["name"], here[0], "", side))
                stack.append((here[0], [budget.lines[-1]]))
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    if budget.lines and not any(x.fund == SHEET_FUNDS["SEWER"] for x in budget.lines):
        budget.remarks.append("the sewer fund is not shown, because this book has no accounts for it under a heading that says adopted")
    return budget


def find_sheets(doc) -> list[tuple[int, list, re.Match]]:
    """The pages of the spreadsheet: page number, rows and title."""
    sheets = []
    for number, page in enumerate(doc, 1):
        after = bool(sheets) and sheets[-1][0] == number - 1
        if not after and "FUND" not in page.get_text():
            continue
        rows = rows_of(page)
        title = SHEET.search(" ".join(map(_text, rows[:6])))
        if title is None and after and any(CODE.match(_text(r)) and len(shared._trailing_amounts(r)[1]) >= 7 for r in rows):
            title = sheets[-1][2]  # a table that runs on without repeating its headings
        if title:
            sheets.append((number, rows, title))
    return sheets


def report_rows(page) -> list[list[tuple]]:
    """A scanned report's rows, with the points of its account codes put back."""
    rows = [[(*w[:2], MISREAD_MINUS.sub("-", w[2])) for w in r] for r in shared.page_rows(page)]
    return [[(row[0][0], row[-1][1], ".".join(m.groups()))] if (m := SCANNED_CODE.fullmatch(_text(row))) else row for row in rows]


def read_reports(pages: list[tuple[int, list]], year: str) -> MunicipalBudget:
    """The reports of the accounting program, given with their page numbers."""
    budget = ossining.read_tables(pages, "own-row", year[:4])  # these reports name a year by its start
    budget.year = year
    for line in budget.lines:
        if line.function.startswith(REVENUE):
            line.side, line.function, line.object = "revenue", line.object, ""
    return budget


def read_copy(copy, year: str) -> MunicipalBudget | None:
    """A scanned book, from a copy with text, given as a file or as bytes."""
    with pymupdf.open(stream=copy, filetype="pdf") if isinstance(copy, bytes) else pymupdf.open(copy) as doc:
        reports = [(n, rows) for n, p in enumerate(doc, 1) if "BUD" in p.get_text() and REPORT.search(" ".join(map(_text, (rows := report_rows(p))[:3])))]
        sheets = [] if len(reports) >= 10 else find_sheets(doc)
        looked_twice = doc.metadata.get("subject") == scans.TWICE
    if max(len(reports), len(sheets)) < 10:
        return None
    budget = read_reports(reports, year) if len(reports) >= 10 else read_sheets(sheets, year)
    budget.scanned, budget.looked_twice = True, looked_twice
    return budget


def read_scan(path, copy, year: str) -> MunicipalBudget | None:
    """A scanned book. Pages that do not add up are read a second time."""
    budget = read_copy(copy, year)
    if budget and budget.problems() and not budget.looked_twice and len(budget.bad_pages()) <= MOST_PAGES_AGAIN:
        def check(book):
            now = read_copy(book, year)
            return now.problems(), len(now.lines)

        scans.second_look(path, copy, lambda book: read_copy(book, year).bad_pages(), check)
        budget = read_copy(copy, year)
    return budget


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        if sum(bool(re.search(ACCOUNTS.sign, p.get_text())) for p in doc) >= 5:
            return read_accounts(path, year)
        sheets = find_sheets(doc)
    if len(sheets) >= 10:
        return read_sheets(sheets, year)
    return read_scan(path, scan, year) if scan else None
