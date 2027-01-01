"""Commands: `parse FILE`, `budgets`, `municipal`, `data`, `site`."""
from __future__ import annotations

import argparse
import csv
import hashlib
import inspect
import json
import re
import shutil
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError

import polars as pl
import pymupdf

from . import bond_budgets, book_errors, books as place_books, boundaries, comptroller, contracts, costs, council, county_pdf, crosscheck, enrollment, finder, headcount, model, municipal_pdf, objects, offered, opendata, places, prices, raises, report_cards, scans, school_books, site, st3, staff, statements, steps, teacher_raises as teacher_table, verify, websites as directory
from .budget_pdf import Budget, read_budget
from .checks import check
from .fetch import Fetcher


def budget_table(budget: Budget) -> pl.DataFrame:
    return pl.DataFrame(
        [
            {
                "code": r.code, "function": r.code[2:6], "object": r.code[7:10],
                "section": r.section, "description": r.description,
                budget.proposed_year: r.proposed, budget.adopted_year: r.adopted,
                "printed_change": r.change, "page": r.page,
            }
            for r in budget.of("line")
        ],
        infer_schema_length=None,
    )


def show(budget: Budget, report) -> None:
    print(f"{budget.source}: {budget.proposed_year}, {len(budget.of('line'))} lines,",
          "verified" if report.verified else "NOT VERIFIED")
    for total in budget.of("grand_total"):
        print(f"  total {total.proposed or 0:,}; year before {total.adopted or 0:,}")
    for line in report.errors:
        print("  error:", line)
    for line in report.notes:
        print("  note:", line)


def parse(args) -> int:
    budget = read_budget(args.file)
    report = check(budget)
    show(budget, report)
    if args.out:
        budget_table(budget).write_csv(args.out)
    return 0 if report.verified else 1


def budgets(args) -> int:
    """Parse every document listed in documents.csv."""
    root = args.manifest.parent
    results, seen, failed = [], {}, False
    listing = args.out / "report.json"  # keeps the books that `school-books` read from other districts
    others = [r for r in json.loads(listing.read_text()) if "url" in r] if listing.exists() else []
    with args.manifest.open() as handle:
        documents = sorted(csv.DictReader(handle), key=lambda d: (d["place"], d["budget_year"]))
    for doc in documents:
        budget = read_budget(root / doc["path"])
        report = check(budget)
        if budget.proposed_year != doc["budget_year"]:
            report.errors.append(f"document is for {budget.proposed_year}, listed as {doc['budget_year']}")
        # A book restates the year before; say so when that differs from last year's book.
        total = next(iter(budget.of("grand_total")), None)
        earlier = seen.get((doc["place"], budget.adopted_year))
        if total and earlier is not None and earlier != total.adopted:
            report.notes.append(
                f"{budget.adopted_year} total is {total.adopted:,} here but {earlier:,} in that year's own book"
            )
        seen[doc["place"], budget.proposed_year] = total.proposed if total else None
        show(budget, report)
        failed |= not report.verified
        results.append({
            **doc, "layout": budget.layout, "verified": report.verified,
            "total": total.proposed if total else None, "lines": len(budget.of("line")),
            "errors": report.errors, "notes": report.notes,
        })
        if report.verified:
            out = args.out / doc["place"]
            out.mkdir(parents=True, exist_ok=True)
            budget_table(budget).write_csv(out / f"{doc['budget_year']}.csv")
    args.out.mkdir(parents=True, exist_ok=True)
    listing.write_text(json.dumps(results + others, indent=1) + "\n")
    return int(failed)


def _read_school_books(jobs):
    return school_books.read_in_turn(jobs)


def _filed_spending(data: Path) -> dict:
    return school_books.st3_functions(pl.read_csv(data / "accounts/spending.csv", infer_schema=False).to_dicts())


def check_book(args) -> int:
    """Read one budget PDF, with its place's own reader if it has one, and show how it compares with the state's figures."""
    [place] = [p for p in pl.read_csv(args.data / "places.csv", infer_schema=False).to_dicts() if p["place"] == args.place]
    if place["kind"] == "school":
        code = place["beds_code"][:6]
        reported = school_books.reported_budgets(pl.read_csv(args.data / "tax_cap.csv", infer_schema=False).to_dicts())
        reported = {year: v for (c, year), v in reported.items() if c == code}
        book = {"place": args.place, "budget_year": args.year, "stage": "", "url": "", "file": args.file.name, "path": args.file, "why": ""}
        if scans.is_scan(args.file):
            book["readings"] = scans.readings(args.file, args.scans)
        newer = args.data / "budgets" / args.place / f"{school_books.following(args.year)}.csv"
        next_book = {r["code"]: Decimal(r[args.year]) for r in pl.read_csv(newer, infer_schema=False).unique("code", keep="none").to_dicts() if r[args.year]} if newer.exists() else None
        result, lines = school_books.read(book, reported, _filed_spending(args.data).get(code, {}), next_book)
        print(json.dumps({"reported to the state": {y: reported.get(y) for y in (args.year, school_books.year_before(args.year))}} | result, indent=1))
        if args.lines:
            for (page, _), years in sorted(lines["lines"].items()):
                x = years.get(args.year) or next(iter(years.values()))
                print(page, x.code, x.description, *(f"{y}={v.amount}" for y, v in years.items()), sep="\t")
        return 0
    copy = scans.with_text([args.file], args.scans).get(args.file)
    result = _read_municipal(({"place": args.place, "budget_year": args.year, "file": args.file.name, "source": "", "copy": "", "kind": place["kind"]}, args.file, copy))
    tables = result.pop("tables", {})
    print(json.dumps(result, indent=1))
    for year, lines in tables.items():
        with pl.Config(tbl_rows=100):
            print(year, lines.group_by("side", "fund").agg(pl.len().alias("lines"), pl.col("amount").sum()).sort("side", "fund"))
    history = pl.read_csv(args.data / "filings.csv", infer_schema_length=None).filter(pl.col("muni_code").cast(pl.String) == place["muni_code"])
    print("all funds, as filed with the comptroller:", history.select("fiscal_year_end", "total_revenues", "total_expenditures").tail(5))
    return 0


def read_school_books(args) -> int:
    """Fetch and read the school budget books listed in reference/school_books.csv."""
    listed = pl.read_csv(args.books, infer_schema=False).to_dicts()
    listing = args.data / "documents/found.csv"
    found = pl.read_csv(listing, infer_schema=False)
    books, added = school_books.fetch(listed, found.to_dicts(), args.files, args.cache)
    if added:
        fresh = pl.DataFrame([{k: None if (v := row.get(k)) is None else str(v) for k in found.columns} for row in added], schema=found.schema)
        order = ("place", "budget_year", "stage", "url")
        pl.concat([found, fresh]).sort(*order, descending=[False, True, False, False], nulls_last=True).write_csv(listing)
    codes = {p["place"]: p["beds_code"][:6] for p in pl.read_csv(args.data / "places.csv", infer_schema=False).to_dicts() if p["beds_code"]}
    reported = school_books.reported_budgets(pl.read_csv(args.data / "tax_cap.csv", infer_schema=False).to_dicts())
    names = {r["account"][1:5]: r["function"] for r in pl.read_csv(args.data / "accounts/codes.csv", infer_schema=False).to_dicts() if r["function"]}
    for book in books:
        if book["path"] and scans.is_scan(book["path"]):
            book["readings"] = scans.readings(book["path"], args.files.parent.parent / "scans")
    filed = _filed_spending(args.data)
    jobs = [(b, {year: v for (code, year), v in reported.items() if code == codes[b["place"]]}, filed.get(codes[b["place"]], {})) for b in books]
    # A book that needs the next year's waits for it; all others are read side by side.
    turns: dict[str, list] = {}
    for n, job in enumerate(jobs):
        turns.setdefault(job[0]["place"] if school_books.uses_next_book(job[0]["place"]) else str(n), []).append(job)
    with ProcessPoolExecutor() as pool:
        read = {id(job): result for group, results in zip(turns.values(), pool.map(_read_school_books, turns.values())) for job, result in zip(group, results)}
    results = [read[id(job)] for job in jobs]
    printed = {(r["place"], y) for r, _ in results if r["verified"] for y in (r["budget_year"], school_books.year_before(r["budget_year"]))}
    for result, lines in results:
        if (result["place"], result.get("also")) in printed:  # that year has a newer version or a book of its own
            year = result.pop("also")
            for years in lines["lines"].values():
                years.pop(year, None)
    report = args.out / "report.json"
    own = [r for r in json.loads(report.read_text()) if "url" not in r]
    for entry in (r for r in json.loads(report.read_text()) if "url" in r):
        (args.out / entry["place"] / f"{entry['budget_year']}.csv").unlink(missing_ok=True)
    for result, lines in results:
        if result["verified"]:
            rows = school_books.table(lines, result["budget_year"], names)
            school_books.write(rows, args.out / result["place"] / f"{result['budget_year']}.csv")
        print(f"{result['place']} {result['budget_year']}: {result['lines']} lines, {'adds up' if result['verified'] else '; '.join(result['errors'])}")
    report.write_text(json.dumps(own + [r for r, _ in results], indent=1) + "\n")
    return 0




MINIMUM_LINES = 40  # fewer is a summary, not a line-item budget
RELEASES = "https://github.com/rhl-/budget_parser/releases/download"


def _read_municipal(job) -> dict:
    row, path, scan = job
    result = {**row, "layout": None, "verified": False, "lines": 0, "problems": []}
    earlier = []
    try:
        if result.pop("kind") == "county":
            with pymupdf.open(path) as doc:  # the county's other books, such as its capital budget, have no such tables
                budget, *earlier = county_pdf.read(doc, row["budget_year"]) if county_pdf.is_county_book(doc) else [None]
        else:
            own = place_books.reader_for(row["place"])
            budget = own and own.read(path, row["budget_year"], scan)
            if budget:
                scan = scan if budget.scanned else None
            else:
                budget = municipal_pdf.read(path, row["budget_year"])
            if budget and own and not budget.problems():
                earlier = [b for b in budget.earlier if not b.problems()]
            elif scan and (budget is None or budget.problems() or len(budget.lines) < MINIMUM_LINES):
                # The place's own reading stays when the shared one finds nothing: a fund that is wrong can still be left out.
                budget = municipal_pdf.read_scan(path, scan, row["budget_year"]) or (budget if own else None)
            else:
                scan = None  # the pages that matter have text of their own
    except Exception as error:  # one odd PDF must not stop the others
        return {**result, "problems": [f"could not be read: {error!r}"]}
    if budget is None:
        return {**result, "problems": ["no known layout"]}
    result["budget_year"] = budget.year  # the year printed in the book, where it differs from the link
    left_out = budget.drop_broken_funds()
    problems = [p for b in (budget, *earlier) for p in b.problems()]
    if len(budget.lines) < MINIMUM_LINES:
        problems.append(f"only {len(budget.lines)} lines found under a heading that says adopted")
    if any(not x.side for x in budget.lines):
        problems.append("some lines are not marked as revenue or spending")
    general = municipal_pdf.general_fund(x.fund for x in budget.lines)
    if not any(x.side == "expense" and x.fund == general for x in budget.lines) and not problems:
        sides = {x.side for x in budget.lines}
        if "expense" in sides:
            problems.append("the general fund is not in this file")
    notes = [f"page {t.page}: {t.label}: printed total differs from its lines by ${abs(t.off_by)}"
             for t in budget.totals if t.off_by]
    notes += [f"page {t.page}: {t.label}: the book prints {t.amount:,}, which is not what its lines add up to; the larger total they belong to is right"
              for t in budget.misprints()]
    notes += [f"page {t.page}: {t.label}: the book prints these lines twice; counted once" for t in budget.repeated]
    notes += [f"fund {fund} is left out, because its lines could not be matched to its totals ({'; '.join(why[:3])})" for fund, why in left_out.items()]
    if scan or getattr(budget, "scanned", False):
        notes.append(f"{SCANNED}; a program turned its pages into text, and the lines were then checked against its totals")
    notes += [f"page {x.page}: account {x.fund}{x.function} {x.object} is out of order, but every reading of the scan gave the same code"
              for x in (budget.misread_codes() if isinstance(budget, municipal_pdf.MunicipalBudget) else [])]
    notes += getattr(budget, "remarks", [])
    if budget.tentative:
        notes.append(f"{budget.tentative} pages of this book are still marked \"Tentative Budget\", though its amounts are headed as adopted")
    if budget.preliminary:
        notes.append(f"{budget.preliminary} pages head this column \"Preliminary\", though the same pages are marked as the adopted budget")
    if budget.skipped:
        notes.append(f"pages {', '.join(map(str, budget.skipped))}: accounts listed without a column headed as adopted for this year; not read")
    return {**result, "layout": budget.style, "verified": not problems, "lines": len(budget.lines),
            "totals": len(budget.totals), "detail": getattr(budget, "detail", ""), "problems": problems[:5], "problem_count": len(problems),
            "notes": notes, "tables": {} if problems else {b.year: municipal_pdf.table(b) for b in (budget, *earlier)}}


SCANNED = "this book is a scan"


def _drafts(found: pl.DataFrame, kinds: dict[str, str], this_year: int) -> pl.DataFrame:
    """The drafts of budgets that are still to come: for this year or later, and for a year with no adopted budget on file.

    An adopted budget replaces them as soon as the finder stores one, even one that does not add up.
    """
    end = pl.col("budget_year").str.slice(0, 4).cast(pl.Int64) + pl.col("budget_year").str.contains("-").cast(pl.Int64)
    dated = found.filter((pl.col("result") == "ok") & pl.col("budget_year").str.contains(r"^\d{4}")).with_columns(end=end)
    # A county's or town's year is the calendar year, so "2026-27" there is something else, such as the community college's budget.
    calendar = [place for place, kind in kinds.items() if kind in ("county", "town")]
    dated = dated.filter(~(pl.col("place").is_in(calendar) & pl.col("budget_year").str.contains("-")))
    adopted = dated.filter(pl.col("stage") == "adopted").group_by("place").agg(last=pl.col("end").max())
    return dated.filter(pl.col("stage").is_in(["proposed", "tentative"]) & (pl.col("end") >= this_year)).join(adopted, "place", "left").filter(
        pl.col("end") > pl.col("last").fill_null(0)).select(found.columns)


def _draft_stage(path: Path, found: str) -> str:
    """What a draft calls itself in its first pages. The finder's own word, from the link, is for a book that does not say."""
    with pymupdf.open(path) as doc:
        for page in doc.pages(0, min(len(doc), 10)):
            if named := re.search(r"\b(proposed|tentative|preliminary)\b.{0,60}?\bbudget\b", page.get_text(), re.I | re.S):
                return named[1].lower()
    return found


def _proven_scans(out: Path) -> dict[str, dict]:
    """The scans that added up the last time, with their lines, by file.

    A program can read a scan a little differently on another day or machine. A reading whose totals all matched
    stays good, so a worse one does not replace it, and a machine without the scan's text need not make it again. To read every
    book afresh, delete the folder first.
    """
    listing = out / "report.json"
    if not listing.exists():
        return {}
    known = book_errors.listed()
    results = [r for r in json.loads(listing.read_text()) if r["verified"] and any(n.startswith(SCANNED) for n in r["notes"])
               and not (r.get("book_errors") and r["file"] not in known)]  # one that is no longer listed comes off the site
    years = {place: {path.stem: pl.read_csv(path, schema_overrides={"amount": pl.Float64, "page": pl.Int64}, infer_schema=False)
                     for path in sorted((out / place).glob("*.csv"))} for place in {r["place"] for r in results}}
    proven = {}
    for result in results:
        files = [result["file"], *result.get("parts", {})]
        tables = {year: own for year, lines in years[result["place"]].items() if (own := lines.filter(pl.col("file").is_in(files))).height}
        if tables:
            proven[result["file"]] = {**result, "tables": tables}
    return proven


def _reading_keys(rows: list[dict]) -> dict[str, str]:
    """For each place, a fingerprint of its list of budgets and of the code that reads them."""
    shared = inspect.getsource(_read_municipal)
    keys, known = {}, book_errors.listed()
    for place in {r["place"] for r in rows}:
        code = [shared, *(path.read_text() for path in place_books.code_for(place))]
        code += [json.dumps(known[r["file"]]) for r in rows if r["place"] == place and r["file"] in known]
        files = sorted([r["file"], r["budget_year"], r["url"]] for r in rows if r["place"] == place)
        keys[place] = hashlib.sha256(json.dumps([code, files]).encode()).hexdigest()
    return keys


def municipal(args) -> int:
    """Read the adopted city, town, village and county budgets the finder has stored, and drafts of those still to be adopted.

    A place whose list of budgets and readers are the same as the last time keeps its results. To read everything afresh, delete
    the folder first.
    """
    kinds = dict(pl.read_csv(args.data / "places.csv", infer_schema=False).select("place", "kind").rows())
    listed = pl.read_csv(args.data / "documents/found.csv", infer_schema=False).filter(
        pl.col("place").replace_strict(kinds).is_in(["city", "town", "village", "county"]))
    adopted = listed.filter((pl.col("result") == "ok") & (pl.col("stage") == "adopted") & (pl.col("budget_year").str.slice(0, 4) >= args.since))
    found = pl.concat([adopted, _drafts(listed, kinds, date.today().year)]).unique("file").sort("place", "budget_year", "file")
    args.files.mkdir(parents=True, exist_ok=True)
    keys, listing, reading = _reading_keys(found.to_dicts()), args.out / "report.json", args.out / "read.json"
    before = json.loads(reading.read_text()) if reading.exists() and listing.exists() else {}
    same = {place for place, key in keys.items() if before.get(place) == key}
    unchanged = [r for r in json.loads(listing.read_text()) if r["place"] in same] if same else []
    print(f"{len(same)} places are as they were the last time; reading the budgets of {len(keys) - len(same)}", flush=True)
    found = found.filter(~pl.col("place").is_in(list(same)))

    def get(row):
        path = args.files / row["file"]
        address = f"{RELEASES}/documents-{kinds[row['place']]}/{row['file']}"
        if not path.exists():
            with urllib.request.urlopen(address, timeout=120) as response:
                content = response.read()
            if hashlib.sha256(content).hexdigest() != row["sha256"]:
                raise ValueError(f"{row['file']} is not the file the finder stored")
            path.write_bytes(content)
        draft = {} if row["stage"] == "adopted" else {"stage": _draft_stage(path, row["stage"])}
        return {k: row[k] for k in ("place", "budget_year", "file")} | draft | {"kind": kinds[row["place"]], "source": row["url"], "copy": address}, path

    with ThreadPoolExecutor(6) as pool:
        jobs = list(pool.map(get, found.to_dicts()))
    copies = {row["file"]: {"copy": row["copy"], "source": row["source"]} for row, _ in jobs}
    copied = args.files.parent / "scans"
    proven = {file: r for file, r in _proven_scans(args.out).items() if file in copies}
    known = {row["file"] for row, path in jobs if row["file"] in proven and not (copied / path.name).exists()}
    text = scans.with_text([path for row, path in jobs if row["kind"] != "county" and row["file"] not in known], copied)
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(_read_municipal, [(row, path, text.get(path)) for row, path in jobs if row["file"] not in known]))
    broken = {r["place"] for r in results if any(p.startswith("could not be read") for p in r["problems"])}  # try again the next time
    results = [r if r["verified"] else proven.get(r["file"], r) for r in results] + [proven[f] for f in known]
    results.sort(key=lambda r: (r["place"], r["budget_year"], r["file"]))

    for result in results:
        if result["verified"] and (wrong := book_errors.notes(result["file"])):
            result["book_errors"] = wrong
        # The other files a year is put together from. Each must be one we list and keep a copy of.
        parts = {f for t in result.get("tables", {}).values() if "file" in t.columns for f in t["file"].drop_nulls()} - {result["file"]}
        if missing := sorted(parts - set(copies)):
            result |= {"verified": False, "tables": {}, "problems": [f"uses files that are not in the list of documents: {', '.join(missing)}"], "problem_count": 1}
        elif parts:
            result["parts"] = {f: copies[f] for f in sorted(parts)}

    best: dict[tuple, dict] = {}  # revenue and spending can come from separate files
    for result in results:
        for year, lines in result.pop("tables", {}).items():
            own = year == result["budget_year"]  # a year's own book comes before what the next one prints for it
            for side, fund in lines.select("side", "fund").unique().rows():  # a scan can hold only some of the funds
                part = lines.filter((pl.col("side") == side) & (pl.col("fund") == fund))
                # A reader that puts a year together from several files says which one each line is from.
                files = pl.col("file").fill_null(result["file"]) if "file" in part.columns else pl.lit(result["file"])
                part = part.with_columns(file=files)
                key = (result["place"], year, side, fund)
                if key not in best or (own, part.height) > (best[key][0], best[key][1].height):
                    best[key] = own, part
    args.out.mkdir(parents=True, exist_ok=True)
    for folder in args.out.iterdir():
        if folder.is_dir() and folder.name not in same:
            shutil.rmtree(folder)
    for place, year in sorted({k[:2] for k in best}):
        (args.out / place).mkdir(exist_ok=True)
        pl.concat((best[k][1] for k in sorted(best) if k[:2] == (place, year)), how="diagonal").write_csv(args.out / place / f"{year}.csv")
    everything = sorted(unchanged + results, key=lambda r: (r["place"], r["budget_year"], r["file"]))
    listing.write_text(json.dumps(everything, indent=1) + "\n")
    reading.write_text(json.dumps({p: k for p, k in sorted(keys.items()) if p not in broken}, indent=1) + "\n")
    good = [r for r in everything if r["verified"]]
    print(f"{len(everything)} budgets, {len(good)} add up; {sum('stage' in r for r in good)} of these are not adopted yet")
    for r in results:
        print(" ", "ok " if r["verified"] else "-- ", r["file"], r["layout"], r["lines"], r.get("problem_count", ""), *r["problems"][:1])
    return 0


def cross_check(args) -> int:
    """Check the lines of every published budget against the other figures the books print."""
    found = crosscheck.run(args.data, args.files, args.files.parent / "scans", args.data / "checks")
    print(f"{found['checked']} places checked again:", ", ".join(f"{k} {v:,}" for k, v in found["totals"].items()))
    for line in found["missing"]:
        print("note:", line)
    return 0


def _fetch_workbook(fetcher, kind, year):
    try:
        return comptroller.fetch(fetcher, kind, year)
    except HTTPError as error:
        # Early in the year, last year's reports are not posted yet.
        if error.code == 404 and year == comptroller.last_year():
            return None
        raise


def _parse_workbook(job):
    path, kind, year = job
    return comptroller.parse(comptroller.load_rows(path), kind, year)


def data(args) -> int:
    """Download the state tables and rebuild the data directory."""
    fetcher = Fetcher(args.raw)
    jobs = [
        (kind, year)
        for year in range(comptroller.FIRST_YEAR, comptroller.last_year() + 1)
        for kind in comptroller.KINDS
    ]
    with ThreadPoolExecutor(4) as pool:
        paths = list(pool.map(lambda job: _fetch_workbook(fetcher, *job), jobs))
    jobs = [(path, *job) for path, job in zip(paths, jobs) if path]
    aid, levies = opendata.school_aid(fetcher), opendata.tax_levies(fetcher)

    amounts, filings, problems = [], [], []
    with ProcessPoolExecutor() as pool:
        for a, f, p in pool.map(_parse_workbook, jobs):
            amounts += a
            filings += f
            problems += p
    amounts = pl.DataFrame(amounts, schema=comptroller.SCHEMA)
    filings = pl.DataFrame(filings, schema=comptroller.FILING_SCHEMA)
    listing = places.build(filings, aid, levies)
    villages, towns = boundaries.village_districts(fetcher, listing), boundaries.towns(fetcher, listing)

    args.out.mkdir(parents=True, exist_ok=True)
    keys = ["muni_code", "year"]
    tables = {
        "places": listing,
        "filings": filings.drop("kind", "name").sort(keys),
        "finances": amounts.drop("kind", "name").sort(*keys, "side", "group", "category"),
        "school_aid": aid,
        "tax_levies": levies,
        "village_districts": villages,
        "towns": towns,
    }
    for name, table in tables.items():
        table.write_csv(args.out / f"{name}.csv")
        print(f"{name}: {len(table):,} rows")
    (args.out / "problems.json").write_text(json.dumps(problems, indent=1) + "\n")
    fetcher.write_sources(args.out / "sources.json")
    for line in problems:
        print("note:", line)
    return 0


def _read_accounts(job):
    year, data, book, districts = job
    codes = st3.dictionary(book)
    return year, codes, *st3.read(data, codes, year, districts), *costs.statewide(data, codes, year)


def accounts(args) -> int:
    """Download every district's spending by state account code, with the code dictionary."""
    fetcher = Fetcher(args.raw)
    listing = pl.read_csv(args.out / "places.csv", infer_schema=False).drop_nulls("beds_code")
    districts = set(listing["beds_code"])
    page, _ = fetcher.get("st3/index.html", st3.PAGE)
    files = [(f"st3/{year}-{kind}{Path(url).suffix}", url)
             for year, pair in st3.links(page.read_text(errors="replace")).items() for kind, url in pair.items()]
    with ThreadPoolExecutor(4) as pool:
        paths = dict(zip([name for name, _ in files], pool.map(lambda f: fetcher.get(*f)[0], files)))
    years = sorted({int(Path(name).name[:4]) for name in paths})
    jobs = [(y, *(next(p for n, p in paths.items() if n.startswith(f"st3/{y}-{k}")) for k in ("data", "dictionary")), districts)
            for y in years]
    books, rows, problems, everywhere = {}, [], [], []
    with ProcessPoolExecutor() as pool:
        for year, codes, r, p, statewide, left_out in pool.map(_read_accounts, jobs):
            books[year] = codes
            rows += r
            problems += p + left_out
            everywhere += statewide
    out = args.out / "accounts"
    out.mkdir(parents=True, exist_ok=True)
    spending = pl.DataFrame(rows, schema=st3.SCHEMA).sort("beds_code", "year", "item")
    spending.write_csv(out / "spending.csv")
    pl.DataFrame(everywhere, schema=costs.SCHEMA).sort("beds_code", "year", "cost").write_csv(out / "statewide.csv")
    st3.code_table(books).write_csv(out / "codes.csv")
    (out / "problems.json").write_text(json.dumps(problems, indent=1) + "\n")
    fetcher.write_sources(out / "sources.json")
    print(f"accounts: {len(spending):,} rows, {years[0]} to {years[-1]}")
    for line in problems:
        print("note:", line)
    return 0


def _read_staff(job):
    path, year, districts = job
    return staff.read(path, year, districts), steps.read(path, year)


def school_staff(args) -> int:
    """Add the years of school staff counts not downloaded yet; each file is about 45 MB."""
    fetcher = Fetcher(args.raw)
    listing = pl.read_csv(args.out / "places.csv", infer_schema=False).drop_nulls("beds_code")
    districts = {code[:6] for code in listing["beds_code"]}
    target, record = args.out / "staff.csv", args.out / "staff_sources.json"
    old = pl.read_csv(target, schema=staff.SCHEMA) if target.exists() else pl.DataFrame(schema=staff.SCHEMA)
    page, _ = fetcher.get("staff/index.html", staff.PAGE)
    links = {y: u for y, u in staff.links(page.read_text(errors="replace")).items() if y not in set(old["school_year"])}
    fetcher.sources = json.loads(record.read_text()) if record.exists() else {}
    if links:
        with ThreadPoolExecutor(3) as pool:
            paths = dict(zip(links, pool.map(lambda y: fetcher.get(f"staff/{y}.xlsx", links[y])[0], links)))
        with ProcessPoolExecutor() as pool:
            read = list(pool.map(_read_staff, [(p, y, districts) for y, p in paths.items()]))
        old = staff.table(old.to_dicts() + [row for rows, _ in read for row in rows])
        old.write_csv(target)
        kept = pl.read_csv(args.out / "steps.csv", schema_overrides={"beds_code": pl.String}) if (args.out / "steps.csv").exists() else None
        added = pl.DataFrame([row for _, rows in read for row in rows]).select(steps.FIELDS)
        (pl.concat([kept, added]) if kept is not None else added).sort("beds_code", "school_year").write_csv(args.out / "steps.csv")
        fetcher.write_sources(record)
    print(f"staff: {len(old):,} rows, {len(links)} new years, {old['school_year'].min()} to {old['school_year'].max()}")
    return 0


def school_headcount(args) -> int:
    """Add the years of federal counts of all school staff not downloaded yet, for every district with spending on file."""
    districts = set(pl.read_csv(args.out / "accounts/statewide.csv", infer_schema=False)["beds_code"])
    fetcher = Fetcher(args.raw)
    target, record = args.out / "school_headcount.csv", args.out / "school_headcount_sources.json"
    old = pl.read_csv(target, schema=headcount.SCHEMA) if target.exists() else pl.DataFrame(schema=headcount.SCHEMA)
    sources = json.loads(record.read_text()) if record.exists() else {}
    new = []
    for end in range(headcount.FIRST, date.today().year + 1):
        year = f"{end - 1}-{end % 100:02d}"
        if year in set(old["school_year"]):
            continue
        try:
            page, _ = fetcher.get(f"headcount/{year}.json", headcount.listing(end))
        except HTTPError as error:
            if error.code == 404:  # the survey does not list the year yet
                continue
            raise
        if (url := headcount.link(page.read_text(), end)) is None:
            if end < date.today().year - 1:
                raise ValueError(f"no staff file found for {year}")
            continue
        path, _ = fetcher.get(f"headcount/{year}.zip", url)
        sources[f"headcount/{year}.zip"] = fetcher.sources[f"headcount/{year}.zip"]
        new += headcount.read(path, year, districts)
    if new:
        old = headcount.table(old.to_dicts() + new)
        old.write_csv(target)
        fetcher.sources = sources
        fetcher.write_sources(record)
    print(f"headcount: {len(old):,} rows, {old['school_year'].min()} to {old['school_year'].max()}")
    return 0


def tax_cap(args) -> int:
    """Load school budgets, tax levies and levy limits from every property tax report card since the cap began."""
    fetcher = Fetcher(args.raw)
    page, _ = fetcher.get("report-cards/index.html", offered.REPORT_CARDS)
    links = {y: u for y, u in offered.report_card_years(page.read_text(errors="replace")).items() if y >= report_cards.FIRST}
    if missing := [y for y in range(report_cards.FIRST, max(links) + 1) if y not in links]:
        raise ValueError(f"no report cards found for {missing}")
    listing = pl.read_csv(args.out / "places.csv", infer_schema=False).drop_nulls("beds_code")
    districts = {code[:6] for code in listing["beds_code"]}
    label = lambda y: f"{y - 1}-{y % 100:02d}"
    fetcher.sources = {}
    with ThreadPoolExecutor(4) as pool:
        paths = dict(zip(links, pool.map(lambda y: fetcher.get(f"report-cards/{label(y)}{Path(links[y]).suffix}", links[y])[0], links)))
    table = report_cards.table([row for y, path in paths.items() for row in report_cards.read(path, label(y), districts)])
    table.write_csv(args.out / "tax_cap.csv")
    fetcher.write_sources(args.out / "tax_cap_sources.json")
    print(f"tax cap: {len(table):,} rows, {table['school_year'].min()} to {table['school_year'].max()}")
    return 0


def municipal_costs(args) -> int:
    """Load what every city, town and village spends on pay, benefits and purchases, from the comptroller's detailed files."""
    fetcher = Fetcher(args.raw)
    listing = {r["muni_code"]: r["place"] for r in pl.read_csv(args.out / "places.csv", infer_schema=False).to_dicts() if r["muni_code"]}
    rows, general = [], []
    for kind in objects.KINDS:
        path, _ = fetcher.get(f"detailed/{kind}.zip", objects.URL, objects.request(kind))
        rows += objects.read(path, listing)
        general += objects.general_fund(path, listing)
    table = pl.DataFrame(rows).select(objects.COLUMNS).sort("place", "year", "part")
    accounts = pl.DataFrame(general).select(objects.GENERAL).sort("place", "year", "function", "object")
    for target, new in ((args.out / "municipal_costs.csv", table), (args.out / "general_fund.csv", accounts)):
        if target.exists() and len(new) < 0.95 * len(pl.read_csv(target, infer_schema=False)):
            raise ValueError(f"{target.name}: only {len(new)} rows, fewer than are on file")
    table.write_csv(args.out / "municipal_costs.csv")
    accounts.write_csv(args.out / "general_fund.csv")
    fetcher.write_sources(args.out / "municipal_costs_sources.json")
    print(f"municipal costs: {len(table):,} rows, {table['year'].min()} to {table['year'].max()}")
    return 0


def _read_enrollment(job):
    year, path = job
    return year, enrollment.read(path)


def students(args) -> int:
    """Download students by grade for every district and charter school."""
    fetcher = Fetcher(args.raw)
    page, _ = fetcher.get("enrollment/index.html", enrollment.PAGE)
    urls = enrollment.links(page.read_text(errors="replace"))
    # Each file covers three years, so every other one leaves no gap.
    wanted = sorted(urls, reverse=True)[::2]
    with ThreadPoolExecutor(4) as pool:
        paths = list(pool.map(lambda y: fetcher.get(f"enrollment/{y}.zip", urls[y])[0], wanted))
    with ProcessPoolExecutor() as pool:
        files = dict(pool.map(_read_enrollment, zip(wanted, paths)))
    table = enrollment.table(files, pl.read_csv(args.out / "places.csv", infer_schema=False))
    table.write_csv(args.out / "enrollment.csv")
    fetcher.write_sources(args.out / "enrollment_sources.json")
    print(f"enrollment: {len(table):,} rows, {table['year'].min()} to {table['year'].max()}")
    return 0


def offered_years(args) -> int:
    """List the years the state's own pages offer, so the site can show which ones are not loaded."""
    table = offered.fetch(Fetcher(args.raw))
    table.write_csv(args.out / "offered.csv")
    print(f"offered: {len(table)} years from {table['source'].n_unique()} sources")
    return 0


def price_index(args) -> int:
    """Add the newest months of the consumer price index. A refusal leaves the file as it is, since old months do not change."""
    path = args.out / "prices.csv"
    try:
        months = prices.fetch(path)
    except prices.Refused as reason:
        print("note: no new prices,", reason)
        return 0 if path.exists() else 1
    print(f"prices: {len(months)} months, {min(months)} to {max(months)}")
    quarters = prices.fetch(args.out / "public_health_costs.csv", prices.PUBLIC_HEALTH)
    print(f"public health insurance costs: {len(quarters)} quarters, {min(quarters)} to {max(quarters)}")
    return 0


def export_model(args) -> int:
    for name, rows in model.Model(args.data, args.reference).export(args.out).items():
        print(f"{name}: {rows:,} rows")
    return 0


def websites(args) -> int:
    """List every place's official website."""
    fetcher = Fetcher(args.raw)
    listing, missing = directory.build(fetcher, pl.read_csv(args.data / "places.csv", infer_schema=False), args.fixes)
    listing.write_csv(args.data / "websites.csv")
    print(f"websites: {len(listing)} rows")
    for line in missing:
        print("note:", line)
    return 0


def find(args) -> int:
    """Visit the websites and download the budget PDFs they link to."""
    schema = {n: pl.String for n in ("place", "budget_year", "stage", "text", "url", "page", "result", "file", "sha256", "found")}
    schema["bytes"] = pl.Int64
    kinds = dict(pl.read_csv(args.data / "places.csv", infer_schema=False).select("place", "kind").rows())
    sites = pl.read_csv(args.data / "websites.csv", infer_schema=False).to_dicts()
    # A town and village run as one government share a website: visit it once.
    villages = {s["website"] for s in sites if kinds[s["place"]] == "village"}
    sites = [s for s in sites if not (kinds[s["place"]] == "town" and s["website"] in villages)]
    if args.place:
        sites = [s for s in sites if s["place"] in args.place]
    listing = args.out / "found.csv"
    kept = pl.read_csv(listing, schema_overrides=schema).filter(pl.col("result") == "ok").to_dicts() if listing.exists() else []
    known = {(d["place"], d["url"]) for d in kept}
    # Budgets on pages the visit does not reach, such as a site's archive.
    listed = pl.read_csv(args.books, infer_schema=False).to_dicts() if args.books.exists() else []

    def visit(site):
        try:
            return look(site)
        except Exception as error:  # one odd website must not stop the others
            report = {"pages": 0, "status": "failed", "detail": f"stopped: {error!r}"[:200], "failed_pages": 0, "links": 0}
            return [], {"place": site["place"], "website": site["website"], **report}

    def look(site):
        place = site["place"]
        browser = finder.Browser()
        documents, report = finder.explore(site["website"], browser, site["start"])
        if report["status"] != "refused":
            linked = {d["url"]: d for d in documents}
            linked |= {b["url"]: {k: v for k, v in b.items() if k != "place"} for b in listed if b["place"] == place}
            documents = list(linked.values())
        fresh = [d for d in documents if (place, d["url"]) not in known]
        fresh = finder.save(fresh, args.files / kinds[place], place, browser)
        return [{"place": place, **d} for d in fresh], {"place": place, "website": site["website"], **report, "links": len(documents)}

    with ThreadPoolExecutor(24) as pool:
        results = list(pool.map(visit, sites))
    # A document stays listed after its website drops the link, because we have a copy.
    found = pl.DataFrame(kept + [d for docs, _ in results for d in docs], schema=schema)
    visits = []
    for docs, report in results:
        have = found.filter((pl.col("place") == report["place"]) & (pl.col("result") == "ok"))["sha256"].n_unique()
        visits.append({**report, "documents": have})
        print(f"{report['place']}: {report['status']} {report['detail']} {report['pages']} pages, {report['links']} budget links, "
              f"{sum(d['result'] == 'ok' for d in docs)} new, {have} in all")
    args.out.mkdir(parents=True, exist_ok=True)
    found.sort("place", "budget_year", "stage", "url", descending=[False, True, False, False], nulls_last=True).write_csv(listing)
    pl.DataFrame(visits).write_csv(args.out / "visits.csv")
    return 0


def union_contracts(args) -> int:
    """List the union contracts posted on each website."""
    places = pl.read_csv(args.data / "places.csv", infer_schema=False).to_dicts()
    kinds = {p["place"]: p["kind"] for p in places}
    sites = pl.read_csv(args.data / "websites.csv", infer_schema=False).to_dicts()
    villages = {s["website"] for s in sites if kinds[s["place"]] == "village"}
    sites = [s for s in sites if not (kinds[s["place"]] == "town" and s["website"] in villages)]
    if args.place:
        places = [p for p in places if p["place"] in args.place]
        sites = [s for s in sites if s["place"] in args.place]
    with args.unions.open() as handle:  # unions that post the contract themselves
        sites += [s for s in csv.DictReader(handle) if s["place"] in {p["place"] for p in places}]

    def visit(site):
        browser = finder.Browser()
        documents, report = finder.explore(site["website"], browser, subject=contracts.CONTRACTS)
        return ([{"place": site["place"], **contracts.read(d, browser)} for d in documents],
                {"place": site["place"], "website": site["website"], **report, "contracts": len(documents)})

    with ThreadPoolExecutor(24) as pool:
        results = list(pool.map(visit, sites))
    found, visits = [d for docs, _ in results for d in docs], [report for _, report in results]
    # A site that did not answer this time keeps what was found before.
    listing = args.out / "found.csv"
    before = list(csv.DictReader(listing.open())) if listing.exists() else []
    answered = {(v["place"], finder.site_of(v["website"])) for v in visits if v["status"] == "ok"}
    answered |= {(d["place"], finder.site_of(d["page"])) for d in found}
    kept = [r for r in before if (r["place"], finder.site_of(r["page"])) not in answered]
    args.out.mkdir(parents=True, exist_ok=True)
    pl.DataFrame([{k: str(r.get(k) or "") for k in contracts.COLUMNS} for r in kept + found],
                 schema={k: pl.String for k in contracts.COLUMNS}).sort("place", "union", "ends", "url").write_csv(listing)
    print(f"{len(found)} contracts for {len({r['place'] for r in found})} places, {len(kept)} kept from before")
    if not args.place:
        pl.DataFrame(visits).write_csv(args.out / "visits.csv")
    return 0


def contract_ends(args) -> int:
    """List when each union's contract runs out, from the statements governments give bond buyers."""
    places = pl.read_csv(args.data / "places.csv", infer_schema=False).to_dicts()
    listing = args.out / "expirations.csv"
    before = list(csv.DictReader(listing.open())) if listing.exists() else []
    found, problems = statements.collect(places, finder.Browser(), {r["source"]: r["place"] for r in before})
    renewed = {r["place"] for r in found}
    rows = [r for r in before if r["place"] not in renewed] + found
    args.out.mkdir(parents=True, exist_ok=True)
    pl.DataFrame([{k: str(r[k] or "") for k in statements.COLUMNS} for r in rows],
                 schema={k: pl.String for k in statements.COLUMNS}).sort("place", maintain_order=True).write_csv(listing)
    pl.DataFrame(problems, schema={"place": pl.String, "source": pl.String, "problem": pl.String}).write_csv(args.out / "unread_statements.csv")
    print(f"{len(rows)} unions in {len({r['place'] for r in rows})} places, {len(renewed)} places new or updated, {len(problems)} statements not read")
    return 0


def bond_budget_tables(args) -> int:
    """Read adopted budgets and audited spending from the statements Yonkers gives bond buyers."""
    before = pl.read_csv(args.out, infer_schema=False).to_dicts() if args.out.exists() else []
    found, problems = bond_budgets.collect(finder.Browser(), {r["source"] for r in before})
    rows = [{k: str(r[k]) for k in bond_budgets.COLUMNS} for r in before + found]
    pl.DataFrame(rows, schema={k: pl.String for k in bond_budgets.COLUMNS}).sort("place", "posted", "source", maintain_order=True).write_csv(args.out)
    for p in problems:
        print(f"{p['source']}: {p['problem']}")
    print(f"{len({r['source'] for r in found})} new statements read, {len(rows)} figures on file")
    return 0


def contract_raises(args) -> int:
    """List the pay raises in every posted contract that can be opened."""
    listed = list(csv.DictReader((args.out / "found.csv").open()))
    contracts_found = [(r["place"], r["union"], r["url"]) for r in listed if r["result"] == "ok" or r["result"].startswith("scanned")]
    with args.pages.open() as handle:  # contracts found by hand on sites the finder does not reach
        contracts_found += [(r["place"], contracts.union(r["what"]) or r["what"].removesuffix(" contract"), r["url"]) for r in csv.DictReader(handle)
                            if r["url"].endswith(".pdf") and "refuses" not in r["checked"]]
    listing, unread = args.out / "raises.csv", args.out / "unread_contracts.csv"
    rows, problems = ([dict(r) for r in csv.DictReader(p.open())] if p.exists() else [] for p in (listing, unread))
    known = {r["source"] for r in rows + problems}

    def visit(contract):
        place, union, url = contract
        try:
            found, problem = raises.read(finder.Browser().get(url, contracts.MAX_BYTES)[2])
        except (finder.Refused, OSError, ValueError, RuntimeError) as error:
            print(f"not opened: {url}: {str(error)[:100]}")  # tried again next time
            return [], []
        return ([{"place": place, "union": union, "source": url, **row} for row in found],
                [{"place": place, "source": url, "problem": problem}] if problem else [])

    for found, problem in map(visit, [c for c in contracts_found if c[2] not in known]):
        rows, problems = rows + found, problems + problem
    pl.DataFrame([{k: str(r[k]) for k in raises.COLUMNS} for r in rows],
                 schema={k: pl.String for k in raises.COLUMNS}).sort("place", "source", "effective").write_csv(listing)
    pl.DataFrame(problems, schema={k: pl.String for k in ("place", "source", "problem")}).write_csv(unread)
    print(f"{len(rows)} raises in {len({r['source'] for r in rows})} contracts, {len(problems)} contracts without readable raises")
    return 0


def _association_tables(args, column: str, number_in) -> list[dict]:
    districts = {teacher_table.key(p["name"]): p["place"] for p in pl.read_csv(args.data / "places.csv", infer_schema=False).to_dicts()
                 if p["kind"] == "school"}
    browser = finder.Browser()
    with args.tables.open() as handle:
        rows = teacher_table.newest([(t["edition"], t["url"], teacher_table.read(browser.get(t["url"], contracts.MAX_BYTES)[2], districts, column, number_in))
                                     for t in csv.DictReader(handle)])
    print(f"{len(rows)} years for {len({r['place'] for r in rows})} districts, {sum(r[column] is not None for r in rows)} with one percentage for all")
    return rows


def _write(rows: list[dict], columns: tuple, path: Path) -> None:
    pl.DataFrame([{k: "" if r[k] is None else str(r[k]) for k in columns} for r in rows], schema={k: pl.String for k in columns}).write_csv(path)


def teacher_raises(args) -> int:
    """List each district's teacher raises from the school boards association's tables."""
    rows = _association_tables(args, "raise_percent", teacher_table.percent)
    _write(rows, teacher_table.COLUMNS, args.out / "teacher_raises.csv")
    for line in teacher_table.differences(rows, list(csv.DictReader((args.out / "raises.csv").open()))):
        print(f"differs: {line}")
    return 0


def teacher_insurance(args) -> int:
    """List the share of health insurance premiums each district's teachers pay, from the association's tables."""
    _write(_association_tables(args, "employee_percent", teacher_table.share), teacher_table.INSURANCE_COLUMNS, args.out / "teacher_insurance.csv")
    return 0


def council_raises(args) -> int:
    """List the pay raises in the labor deals councils approved."""
    listing, unread = args.out / "council_raises.csv", args.out / "unread_council_deals.csv"
    rows, problems = ([dict(r) for r in csv.DictReader(p.open())] if p.exists() else [] for p in (listing, unread))
    known = {(r["place"], r["union"], r["starts"]) for r in rows + problems}
    browser, bodies = finder.Browser(), {}
    with args.deals.open() as handle:
        deals = [d for d in csv.DictReader(handle) if (d["place"], d["union"], d["starts"]) not in known]
    for deal in deals:
        url = deal["url"]
        try:
            bodies[url] = bodies.get(url) or browser.get(url, council.MAX_BYTES)[2]
            texts = council.pages(bodies[url], int(deal["first_page"]), int(deal["last_page"]))
        except (finder.Refused, OSError, ValueError, RuntimeError) as error:
            print(f"not opened: {url}: {str(error)[:100]}")  # tried again next time
            continue
        found, problem = council.raises(texts, deal["starts"], deal["ends"])
        about = {k: deal[k] for k in ("place", "union", "starts", "ends", "approved")} | {"source": url}
        rows += [about | row for row in found]
        if problem:
            problems.append(about | {"problem": problem})
    keys = ("place", "union", "starts", "ends", "approved")
    for path, listed, columns in ((listing, rows, (*keys, "effective", "raise_percent", "words", "source", "page")),
                                  (unread, problems, (*keys, "source", "problem"))):
        pl.DataFrame([{k: str(r[k]) for k in columns} for r in listed],
                     schema={k: pl.String for k in columns}).sort("place", "union", "starts", columns[5]).write_csv(path)
    print(f"{len(rows)} raises, {len(problems)} deals without readable raises")
    return 0


def council_search(args) -> int:
    """Look through recent board agendas and minutes for labor deals, to be added to reference/council_deals.csv."""
    listing = args.out / "council_mentions.csv"
    rows = [dict(r) for r in csv.DictReader(listing.open())] if listing.exists() else []
    known, today = {r["source"] for r in rows}, date.today()
    with args.sites.open() as handle:
        sites = list(csv.DictReader(handle))

    def visit(site):
        browser, found = finder.Browser(), []
        try:
            listed = council.records(site, browser, today - timedelta(days=args.days), today)
        except (finder.Refused, OSError, ValueError) as error:
            print(f"not searched: {site['place']}: {str(error)[:100]}")
            return found
        for record in listed:
            if record["url"] in known:
                continue
            try:
                pages = council.mentions(browser.get(record["url"], council.MAX_BYTES)[2])
            except (finder.Refused, OSError, ValueError, RuntimeError) as error:
                print(f"not opened: {record['url']}: {str(error)[:100]}")
                continue
            found += [{"place": site["place"], "date": record["date"], "source": record["url"], **page} for page in pages]
        return found

    with ThreadPoolExecutor(8) as pool:
        new = [row for found in pool.map(visit, sites) for row in found]
    columns = ("place", "date", "raises", "source", "page")  # no wording: it can name people
    pl.DataFrame([{k: str(r[k]) for k in columns} for r in rows + new],
                 schema={k: pl.String for k in columns}).sort("place", "date", "source", maintain_order=True).write_csv(listing)
    print(f"{len(new)} new pages about labor deals")
    return 0


def website(args) -> int:
    site.build(args.data, args.manifest, args.out, args.pdf_base)
    print(f"built {args.out}/index.html")
    return 0


def verify_figures(args) -> int:
    errors, notices = verify.check_data(args.data)
    count = 0
    if args.pages:
        more, count = verify.check_pages(args.data, args.pages)
        errors += more
    for text in notices:
        print(f"notice: {text}")
    for text in errors:
        print(f"ERROR: {text}")
    print(f"{len(errors)} contradictions, {len(notices)} notices, {count} figures read back from the pages")
    return 1 if errors else 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="westchester_budgets")
    commands = parser.add_subparsers(required=True)
    p = commands.add_parser("parse", help="parse and check one budget PDF")
    p.add_argument("file", type=Path)
    p.add_argument("--out", type=Path, help="write the line items to this CSV")
    p.set_defaults(run=parse)
    p = commands.add_parser("municipal", help="read the adopted municipal budgets the finder stored")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--files", type=Path, default=Path("raw/municipal"))
    p.add_argument("--out", type=Path, default=Path("data/municipal"))
    p.add_argument("--since", default="2011")
    p.set_defaults(run=municipal)
    p = commands.add_parser("crosscheck", help="check single budget lines against the other figures in the books")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--files", type=Path, default=Path("raw/municipal"))
    p.set_defaults(run=cross_check)
    p = commands.add_parser("budgets", help="parse every PDF in documents.csv")
    p.add_argument("--manifest", type=Path, default=Path("documents.csv"))
    p.add_argument("--out", type=Path, default=Path("data/budgets"))
    p.set_defaults(run=budgets)
    p = commands.add_parser("check-book", help="read one budget PDF and compare it with the state's figures")
    p.add_argument("place")
    p.add_argument("year", help="2026-27, or 2026 for a calendar year")
    p.add_argument("file", type=Path)
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--scans", type=Path, default=Path("raw/scans"))
    p.add_argument("--lines", action="store_true", help="print every line of a school budget")
    p.set_defaults(run=check_book)

    p = commands.add_parser("school-books", help="fetch and read the budget books of other school districts")
    p.add_argument("--books", type=Path, default=Path("reference/school_books.csv"))
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--files", type=Path, default=Path("raw/documents/school"), help="where new books are saved")
    p.add_argument("--cache", type=Path, default=Path("raw/school-books"))
    p.add_argument("--out", type=Path, default=Path("data/budgets"))
    p.set_defaults(run=read_school_books)
    p = commands.add_parser("data", help="download the state open data")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=data)
    p = commands.add_parser("accounts", help="download school spending by state account code")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=accounts)
    p = commands.add_parser("staff", help="download school staff counts and average pay")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=school_staff)
    p = commands.add_parser("headcount", help="download federal counts of all school staff")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=school_headcount)
    p = commands.add_parser("cap", help="download school budgets, tax levies and levy limits")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=tax_cap)
    p = commands.add_parser("enrollment", help="download students by grade")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=students)
    p = commands.add_parser("offered", help="list the years the state offers for each source")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=offered_years)
    p = commands.add_parser("prices", help="download the consumer price index")
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=price_index)
    p = commands.add_parser("model", help="write the governments, links, counts, statements and figures as tables")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--reference", type=Path, default=Path("reference"))
    p.add_argument("--out", type=Path, default=Path("_model"))
    p.set_defaults(run=export_model)
    p = commands.add_parser("websites", help="list every place's official website")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--fixes", type=Path, default=Path("website_fixes.csv"))
    p.set_defaults(run=websites)
    p = commands.add_parser("find", help="find and download budget PDFs from those websites")
    p.add_argument("place", nargs="*", help="only these places")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("data/documents"))
    p.add_argument("--files", type=Path, default=Path("raw/documents"))
    p.add_argument("--books", type=Path, default=Path("reference/municipal_books.csv"), help="budgets the visits do not reach")
    p.set_defaults(run=find)
    p = commands.add_parser("contracts", help="list the union contracts each place or union posts")
    p.add_argument("place", nargs="*", help="only these places")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--unions", type=Path, default=Path("reference/union_sites.csv"))
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=union_contracts)
    p = commands.add_parser("contract-ends", help="list when union contracts run out, from bond statements")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=contract_ends)
    p = commands.add_parser("bond-budgets", help="read adopted budgets and audited spending from bond statements")
    p.add_argument("--out", type=Path, default=Path("data/bond_budgets.csv"))
    p.set_defaults(run=bond_budget_tables)
    p = commands.add_parser("raises", help="list the pay raises in the posted contracts")
    p.add_argument("--pages", type=Path, default=Path("reference/contract_pages.csv"))
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=contract_raises)
    p = commands.add_parser("teacher-raises", help="list teacher raises from the school boards association's tables")
    p.add_argument("--tables", type=Path, default=Path("reference/teacher_raise_tables.csv"))
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=teacher_raises)
    p = commands.add_parser("teacher-insurance", help="list what teachers pay toward health insurance, from the same association's tables")
    p.add_argument("--tables", type=Path, default=Path("reference/teacher_insurance_tables.csv"))
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=teacher_insurance)
    p = commands.add_parser("council-raises", help="list the pay raises in the labor deals councils approved")
    p.add_argument("--deals", type=Path, default=Path("reference/council_deals.csv"))
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=council_raises)
    p = commands.add_parser("council-search", help="look through recent board agendas and minutes for labor deals")
    p.add_argument("--sites", type=Path, default=Path("reference/council_sites.csv"))
    p.add_argument("--days", type=int, default=45)
    p.add_argument("--out", type=Path, default=Path("data/contracts"))
    p.set_defaults(run=council_search)
    p = commands.add_parser("municipal-costs", help="load what cities, towns and villages spend on pay, benefits and purchases")
    p.add_argument("--raw", type=Path, default=Path("raw"))
    p.add_argument("--out", type=Path, default=Path("data"))
    p.set_defaults(run=municipal_costs)
    p = commands.add_parser("site", help="build the website from the data directory")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--manifest", type=Path, default=Path("documents.csv"))
    p.add_argument("--out", type=Path, default=Path("_site"))
    p.add_argument("--pdf-base", help="link PDFs here instead of copying them into the site")
    p.set_defaults(run=website)
    p = commands.add_parser("verify", help="look for figures that contradict each other")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--pages", type=Path, help="also check a built website")
    p.set_defaults(run=verify_figures)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
