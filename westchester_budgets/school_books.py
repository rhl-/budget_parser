"""Fetch the school budget books listed in reference/school_books.csv and turn those that check out into tables.

Many districts' own websites refuse programs, but post their books on a public file host that accepts them.
Each book is read twice, for its own year and for the year it prints beside it, and each reading has to add up
to the budget the district reported to the state for that year.
"""
from __future__ import annotations

import csv
import hashlib
import urllib.request
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

from . import finder, five_columns, school_pdf

RELEASE = "https://github.com/rhl-/budget_parser/releases/download/documents-school"


SCAN = "this book is a scan; a program read each page several times, and the lines were then checked against its totals and the reported budget"


def fetch(books: list[dict], found: list[dict], fresh: Path, cache: Path) -> tuple[list[dict], list[dict]]:
    """Each book with the path of its PDF, and the rows to add to the list of documents.

    Books that are not in the release yet are saved in `fresh`, which the weekly job uploads.
    """
    listed = {(d["place"], d["url"]): d for d in found if d["result"] == "ok"}
    browser, out, added = finder.Browser(), [], []
    for book in books:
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


def year_before(year: str) -> str:
    return f"{int(year[:4]) - 1}-{year[2:4]}"


def read(book: dict, reported: dict[str, dict[str, int]]) -> tuple[dict, dict]:
    """The report on one book; its lines, keyed by where they are printed: {(page, row): {year: Line}}; and its names for functions."""
    result = {"place": book["place"], "budget_year": book["budget_year"], "stage": book["stage"], "url": book["url"], "file": book["file"],
              "layout": "school-book", "verified": False, "total": None, "lines": 0, "errors": [], "notes": [], "off": []}
    if not book["path"]:
        return {**result, "errors": [f"could not be downloaded: {book['why']}"]}, {}
    readings = [school_pdf.load(p) for p in book.get("readings") or [book["path"]]]
    pages = readings[0]
    lines: dict[tuple[int, int], dict] = {}
    own = None
    wide = None
    if five_columns.is_five_columns(pages):
        wide = five_columns.read_scan(readings) if len(readings) > 1 else five_columns.read(pages)
    if len(readings) > 1:
        result["notes"].append(SCAN)
    for year in (book["budget_year"], year_before(book["budget_year"])):
        filed = reported.get(year, {})
        # The later report comes first: a budget can change between the first report and the vote.
        budget = None
        for amount in [filed[k] for k in sorted(filed, reverse=True)] or [None]:
            budget = wide.budget(year, book["budget_year"]) if wide else school_pdf.read(pages, year, amount, own)
            if not budget.problems(amount):
                break
        result["errors"] += [f"{year}: {p}" for p in budget.problems(amount)]
        if own is None:
            own = budget
            result |= {"total": plain(budget.total), "lines": len(budget.lines), "voted": filed.get(following(year)) == amount}
        if amount and 0 < abs(budget.total - amount) <= amount * school_pdf.CLOSE:
            result["off"].append(f"the FY{year} lines come to ${abs(budget.total - amount):,.0f} {'less' if budget.total < amount else 'more'}")
        result["notes"] += [f"{year}: {n}" for n in budget.notes()]
        for x in budget.lines:
            lines.setdefault((x.page, x.row), {})[year] = x
    names = own.names if any(x.object for x in own.lines) else {}  # a book without objects prints line names, not function names
    return {**result, "verified": not result["errors"]}, {"lines": lines, "names": names}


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
    """Rows in the format of data/budgets: this year's amount and the year before's, blank where the book has none."""
    before, out = year_before(year), []
    for (page, _), years in sorted(read["lines"].items()):
        x = years.get(year) or years[before]
        out.append({"code": x.code or x.function, "function": x.function, "object": x.object,
                    "section": (title := function_title(x.function, names, read["names"])), "description": x.description or title,
                    **{y: plain(years[y].amount) if y in years else "" for y in (year, before)}, "printed_change": "", "page": page})
    return out


def write(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
