"""Fetch the school budget books listed in reference/school_books.csv and turn those that check out into tables.

Many districts' own websites refuse programs, but post their books on a public file host that accepts them.
Each book is read twice, for its own year and for the year it prints beside it, and each reading has to add up
to the budget the district reported to the state for that year.
"""
from __future__ import annotations

import csv
import hashlib
import re
import urllib.request
from collections import Counter
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

from . import book_errors, books, finder, five_columns, school_pdf

RELEASE = "https://github.com/rhl-/budget_parser/releases/download/documents-school"


SCAN = "this book is a scan; a program read each page several times, and the lines were then checked against its totals and the reported budget"


ST3_ROUNDING = 5  # dollars; books round every line


def fetch(listed_books: list[dict], found: list[dict], fresh: Path, cache: Path) -> tuple[list[dict], list[dict]]:
    """Each book with the path of its PDF, and the rows to add to the list of documents.

    Books that are not in the release yet are saved in `fresh`, which the weekly job uploads.
    """
    listed = {(d["place"], d["url"]): d for d in found if d["result"] == "ok"}
    browser, out, added = finder.Browser(), [], []
    for book in listed_books:
        row = listed.get((book["place"], book["url"]))
        path = next((f / row["file"] for f in (fresh, cache) if (f / row["file"]).exists()), None) if row else None
        if row and not path:
            try:
                with urllib.request.urlopen(f"{RELEASE}/{row['file']}", timeout=120) as response:
                    content = response.read()
                if hashlib.sha256(content).hexdigest() != row["sha256"]:
                    raise ValueError(f"{row['file']} is not the file that was stored")
                cache.mkdir(parents=True, exist_ok=True)
                path = cache / row["file"]
                path.write_bytes(content)
            except HTTPError as error:
                if error.code != 404:
                    raise
        if not path:
            document = {"budget_year": book["budget_year"], "stage": book["stage"], "text": Path(urlsplit(book["url"]).path).name,
                        "url": book["url"], "page": "reference/school_books.csv"}
            [document] = finder.save([document], fresh, book["place"], browser)
            if document["result"] != "ok":
                out.append({**book, "path": None, "file": "", "why": document["result"]})
                continue
            if row and row["sha256"] != document["sha256"]:
                raise ValueError(f"{book['url']} no longer holds the file that was stored")
            row, path = {"place": book["place"], **document}, fresh / document["file"]
            if (book["place"], book["url"]) not in listed:
                added.append(row)
        out.append({**book, "path": path, "file": row["file"], "why": ""})
    return out, added


def reported_budgets(tax_cap: list[dict]) -> dict[tuple[str, str], dict[str, int]]:
    """What each district reported as its budget for a year: before the vote, and again a year later."""
    out: dict[tuple[str, str], dict[str, int]] = {}
    for r in tax_cap:
        if r["budget"]:
            out.setdefault((r["beds_code"][:6], r["school_year"]), {})[r["filed_for"]] = int(r["budget"])
    return out


def st3_functions(spending: list[dict]) -> dict[str, dict[str, dict[str, int]]]:
    """Actual spending by function from the ST-3 reports: {district: {school year: {"2110": dollars}}}."""
    out: dict[str, dict[str, dict[str, int]]] = {}
    totals: dict[str, dict[str, dict[str, int]]] = {}
    for r in spending:
        if re.match(r"A[1-9]\d{3}\.", r["account"]):
            end, function = int(r["year"]), r["account"][1:5]
            kind = totals if r["account"].endswith(".0") else out
            year = kind.setdefault(r["beds_code"][:6], {}).setdefault(f"{end - 1}-{end % 100:02}", {})
            year[function] = year.get(function, 0) + int(r["amount"])
    for district, years in totals.items():
        for year, functions in years.items():
            for function, amount in functions.items():  # a function without objects has only its total
                out.setdefault(district, {}).setdefault(year, {}).setdefault(function, amount)
    return out


def year_before(year: str) -> str:
    return f"{int(year[:4]) - 1}-{year[2:4]}"


def _as_printed(filed: dict[str, int], functions) -> dict[str, int]:
    """The report's functions, added up where a book prints several as one: "1420-1480", or "2110+2280"."""
    several = {f: [part.split("-") for part in f.split("+")] for f in functions if len(f) > 4}
    out: dict[str, int] = {}
    for function, amount in filed.items():
        name = function if function in functions else next(
            (f for f, parts in several.items() if any(p[0] <= function <= p[-1] for p in parts)), function)
        out[name] = out.get(name, 0) + amount
    return out


def against_st3(budget: school_pdf.SchoolBudget, filed: dict[str, int]) -> dict:
    """How a book's column of actual spending compares with the ST-3 report, function by function."""
    sums: dict[str, int] = {}
    for x in budget.lines:
        sums[x.function] = sums.get(x.function, 0) + x.amount
    filed = _as_printed(filed, sums)
    book, state = sum(sums.values()), sum(filed.values())
    off = {f: plain(sums.get(f, 0) - filed.get(f, 0)) for f in sums | filed if abs(sums.get(f, 0) - filed.get(f, 0)) > ST3_ROUNDING}
    agree = sum(v for f, v in filed.items() if f not in off)
    return {"book": plain(book), "st3": state, "share_matching": round(agree / state, 4) if state else 0,
            "off": dict(sorted(off.items(), key=lambda kv: -abs(kv[1]))[:12])}


def read(book: dict, reported: dict[str, dict[str, int]], st3: dict[str, dict[str, int]] | None = None, next_book: dict | None = None) -> tuple[dict, dict]:
    """The report on one book; its lines, keyed by where they are printed: {(page, row): {year: Line}}; and its names for functions.

    `next_book` is this budget by account as the next year's book prints it, for places whose reader uses it.
    """
    result = {"place": book["place"], "budget_year": book["budget_year"], "stage": book["stage"], "url": book["url"], "file": book["file"],
              "layout": "school-book", "verified": False, "total": None, "lines": 0, "errors": [], "notes": [], "off": []}
    if not book["path"]:
        return {**result, "errors": [f"could not be downloaded: {book['why']}"]}, {}
    readings = [school_pdf.load(p) for p in book.get("readings") or [book["path"]]]
    pages = readings[0]
    lines: dict[tuple[int, int], dict] = {}
    own = None
    wide = None
    place = books.reader_for(book["place"])
    more = {"next_book": next_book} if uses_next_book(book["place"]) else {}
    own_books = place.read(readings, book["budget_year"], **more) if place else {}
    if not own_books and five_columns.is_five_columns(pages):
        wide = five_columns.read_scan(readings) if len(readings) > 1 else five_columns.read(pages)
    if len(readings) > 1:
        result["notes"].append(SCAN)
    for year in (book["budget_year"], year_before(book["budget_year"])):
        filed = reported.get(year, {})
        # The later report comes first: a budget can change between the first report and the vote.
        budget = None
        for amount in [filed[k] for k in sorted(filed, reverse=True)] or [None]:
            budget = own_books.get(year) or (wide.budget(year, book["budget_year"]) if wide else school_pdf.read(pages, year, amount, own))
            if not budget.problems(amount):
                break
        result["errors"] += [f"{year}: {p}" for p in budget.problems(amount)]
        if own is None:
            own = budget
            result |= {"total": plain(budget.total), "lines": len(budget.lines), "voted": bool(filed) and filed.get(following(year)) == amount,
                       "checked_against": "state" if filed else "book", "remarks": budget.remarks}
        if amount and 0 < abs(budget.total - amount) <= amount * school_pdf.CLOSE:
            result["off"].append(f"the FY{year} lines come to ${abs(budget.total - amount):,.0f} {'less' if budget.total < amount else 'more'}")
        result["notes"] += [f"{year}: {n}" for n in budget.notes()]
        for x in budget.lines:
            lines.setdefault((x.page, x.row), {})[year] = x
    if wide:  # it also prints the budget of two years before, which counts only where it adds up too
        year = year_before(year_before(book["budget_year"]))
        budget = wide.budget(year, book["budget_year"])
        if any(not budget.problems(amount) for amount in reported.get(year, {}).values()):
            result["also"] = year
            for x in budget.lines:
                lines[x.page, x.row][year] = x
    if place and hasattr(place, "actuals"):
        result["st3"] = {year: against_st3(spent, st3[year]) for year, spent in place.actuals(readings, book["budget_year"]).items() if (st3 or {}).get(year)}
    # In the shared reader, a book without objects prints line names, not function names. A place's own reader knows which it has.
    names = own.names if own_books or any(x.object for x in own.lines) else {}
    if result["errors"] and (known := book_errors.listed().get(book["file"])) and result["errors"] == known["problems"]:
        result |= {"errors": [], "book_errors": [*book_errors.notes(book["file"]), *(f"FY{e}." for e in result["errors"])]}
    return {**result, "verified": not result["errors"]}, {"lines": lines, "names": names}


def uses_next_book(place: str) -> bool:
    return getattr(books.reader_for(place), "USES_NEXT_BOOK", False)


def read_in_turn(jobs: list[tuple]) -> list[tuple[dict, dict]]:
    """Read one place's books, the newest first, each with the help of the one after it if that one adds up."""
    out, newer = {}, {}
    for job in sorted(jobs, key=lambda job: job[0]["budget_year"], reverse=True):
        year = job[0]["budget_year"]
        result, lines = out[id(job)] = read(*job, next_book=newer.get(following(year)))
        if result["verified"]:
            newer[year] = by_account([years[year_before(year)] for years in lines["lines"].values() if year_before(year) in years])
    return [out[id(job)] for job in jobs]


def by_account(lines: list) -> dict[str, Decimal]:
    """Amounts by account, without accounts that are listed twice."""
    often = Counter(x.code for x in lines)
    return {x.code: x.amount for x in lines if often[x.code] == 1}


def following(year: str) -> str:
    return f"{int(year[:4]) + 1}-{int(year[5:]) + 1:02}"


def plain(amount):
    return int(amount) if amount == int(amount) else float(amount)


def function_title(function: str, state: dict[str, str], printed: dict[str, str]) -> str:
    """The state's name for a function, or the book's own; districts add functions, such as 1623, beside the state's 1620."""
    if name := state.get(function) or printed.get(function):
        return name
    near = state.get(function[:3] + "0")
    return f"{near} (account {function})" if near else f"Account {function}"


def table(read: dict, year: str, names: dict[str, str]) -> list[dict]:
    """Rows in the format of data/budgets: this year's amount and those of earlier years, blank where the book has none."""
    before, out = year_before(year), []
    earlier = sorted({y for years in read["lines"].values() for y in years} - {year, before})
    for (page, _), years in sorted(read["lines"].items()):
        x = years.get(year) or years.get(before) or years[earlier[0]]
        out.append({"code": x.code or x.function, "function": x.function, "object": x.object,
                    "section": (title := function_title(x.function, names, read["names"])), "description": x.description or title,
                    **{y: plain(years[y].amount) if y in years else "" for y in (year, before, *earlier)}, "printed_change": "", "page": page})
    return out


def year_columns(names) -> list[str]:
    """The budgets a file in data/budgets holds, its own year first."""
    return [n for n in names if re.fullmatch(r"\d{4}-\d\d", n)]


def write(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
