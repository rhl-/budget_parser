"""School districts' ST-3 reports: actual general fund spending by state account code.

The Education Department publishes one text file a year of (district, form, item,
amount) and a workbook holding that year's dictionary: which account code and
description each item stands for. The dictionary changes, so every year is read
with its own, and the lines are checked against the total the district reported.
"""
from __future__ import annotations

import html
import re
import urllib.parse
import warnings
import zipfile
from pathlib import Path

import openpyxl
import polars as pl

PAGE = "https://stateaid.nysed.gov/st3/st3data.htm"
FIRST_YEAR = 2012  # the first year with a dictionary in a workbook
SPENDING = "49"  # Schedule A4, general fund expenditures
PROJECTED = 500  # items from here on are next year's budget
TOTAL = "AT9999.0"
SCHEMA = {"beds_code": pl.String, "year": pl.Int64, "item": pl.Int64, "account": pl.String, "amount": pl.Int64}


def links(page: str) -> dict[int, dict[str, str]]:
    """For each year ending in June, the addresses of the data and the dictionary."""
    found: dict[int, dict[str, str]] = {}
    for link in re.findall(r'href="(st3data/[^"]+)"', page):
        link = html.unescape(link)
        name = link.split("/")[-1]
        if m := re.match(r"Raw_\d{4}-(\d{4})|st3-(\d{4})\.zip", name):
            kind, year = "data", int(m[1] or m[2])
        elif m := re.match(r"\d{4}-(\d{2,4})_.*\.xlsx$|(?:public)?\d\d(\d\d)st3\.xlsx$", name):
            kind, year = "dictionary", 2000 + int((m[1] or m[2])[-2:])
        else:
            continue
        found.setdefault(year, {})[kind] = urllib.parse.urljoin(PAGE, urllib.parse.quote(link))
    return {y: f for y, f in sorted(found.items()) if y >= FIRST_YEAR and len(f) == 2}


def dictionary(path: Path) -> dict[int, tuple[str, str]]:
    """Item number to (account code, description), for general fund spending."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        book = openpyxl.load_workbook(path, read_only=True)
    sheets = {s.title.lower(): s for s in book.worksheets}
    sheet = sheets.get("sflist") or next(s for t, s in sheets.items() if t.endswith("key"))
    rows = sheet.iter_rows(values_only=True)
    header = [str(c or "").strip() for c in next(rows)]

    def column(*names):
        return next(i for i, h in enumerate(header) if h in names or h.endswith(" Id") and "Id" in names)

    code, account, text = column("Legacy Code", "Legacy", "Id"), column("Account Code", "Account #", "Account"), \
        column("Account Description", "Description")
    out = {}
    for row in rows:
        m = re.match(r"#?(\d+):(\d+)$", str(row[code] or "").strip())
        if m and m[1].lstrip("0") == SPENDING and int(m[2]) < PROJECTED and row[account]:
            out[int(m[2])] = (str(row[account]).strip().replace("_", "."), str(row[text] or "").strip())
    return out


def is_subtotal(account: str) -> bool:
    return account.startswith("AT") or account.endswith(".0")


def _lines(data: Path) -> list[list[str]]:
    with zipfile.ZipFile(data) as archive:
        name = next(n for n in archive.namelist() if n.lower().endswith(".txt"))
        lines = archive.read(name).decode("latin1").splitlines()
    return [parts for line in lines if len(parts := [p.strip() for p in line.split(",")]) == 4]


def reporting(data: Path) -> set[str]:
    """Every district in the file."""
    return {parts[0][:6] for parts in _lines(data) if parts[0][:6].isdigit()}


def totals(data: Path, codes: dict[int, tuple[str, str]]) -> dict[str, int]:
    """Each district's own total of general fund spending."""
    items = {str(i) for i, (account, _) in codes.items() if account == TOTAL}
    return {p[0][:6]: round(float(p[3])) for p in _lines(data) if p[1].lstrip("0") == SPENDING and p[2].isdigit() and str(int(p[2])) in items and p[3]}


def read(data: Path, codes: dict[int, tuple[str, str]], year: int, districts: set[str]):
    """Return (spending rows, problems)."""
    rows, totals = [], {}
    for parts in _lines(data):
        if parts[0][:6] not in districts or parts[1].lstrip("0") != SPENDING:
            continue
        item = int(parts[2]) if parts[2].isdigit() else PROJECTED
        if item >= PROJECTED or not parts[3] or item not in codes:
            continue
        account, amount = codes[item][0], round(float(parts[3]))
        if account == TOTAL:
            totals[parts[0][:6]] = amount
        elif amount and not is_subtotal(account):
            rows.append({"beds_code": parts[0][:6], "year": year, "item": item, "account": account, "amount": amount})
    problems = []
    for beds in sorted(districts):
        added = sum(r["amount"] for r in rows if r["beds_code"] == beds)
        if beds not in totals:
            problems.append(f"{beds} {year}: no report")
        elif abs(added - totals[beds]) > 5:
            problems.append(f"{beds} {year}: lines add to {added:,}, reported total is {totals[beds]:,}")
    return rows, problems


def code_table(books: dict[int, dict[int, tuple[str, str]]]) -> pl.DataFrame:
    """Every item, with its newest wording and the years the state's dictionary lists it."""
    rows = {}
    for year, codes in sorted(books.items()):
        for item, (account, text) in codes.items():
            row = rows.setdefault((item, account), {"item": item, "account": account, "first_year": year})
            row |= {"last_year": year, "description": clean(text), "function": function_name(text)}
    return pl.DataFrame(sorted(rows.values(), key=lambda r: (r["account"], r["item"])))


def clean(text: str) -> str:
    text = re.sub(r"^(ST-3 )?Schedule A4\w? \(General Fund\) - ", "", text)
    text = re.sub(r" \((Line|ST-3)[^)]*\)( - Actual Column)?$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def function_name(text: str) -> str | None:
    """The name of the group a subtotal line closes, or of a line that stands alone."""
    text = re.sub(r" \((NOTE|Specify)[^)]*\)", "", clean(text))
    if m := re.search(r"(?:^| - )total (?:for )?(.+)$", text, re.I):
        text = m[1]
    elif m := re.search(r"(?:Debt Service - (?:Principal|Interest)|Employee Benefits|Interfund Transfers|"
                        r"Special Items|Garage Building|Other Finance) - (.+)$", text):
        text = m[1]
    else:
        return None
    return text.capitalize() if text.isupper() else text
