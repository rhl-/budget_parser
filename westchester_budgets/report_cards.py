"""School budgets and tax levies beside the tax cap, from the property tax report cards districts file before each May vote.

Each card gives the year being voted on and the year before it, so most years are reported twice: once as proposed,
and once a year later. Both are kept, because a budget can be voted down or a limit corrected in between.
"""
from __future__ import annotations

import re
from pathlib import Path

import openpyxl
import polars as pl
import xlrd

FIRST = 2013  # the cap began with the 2012-13 school year
SCHEMA = {"beds_code": pl.String, "school_year": pl.String, "filed_for": pl.String, "budget": pl.Int64, "levy": pl.Int64,
          "exclusions": pl.Int64, "limit": pl.Int64, "levy_counted": pl.Int64, "savings": pl.Int64}
# The heading of each column, without its year. `limit` and `levy_counted` leave the exclusions out.
COLUMNS = {
    "budget": r"Total Proposed Spending|Budgeted Spending",
    "levy": r"Total Proposed Tax Levy|Tax Levy w/ ?Exclusions|Proposed Tax Levy",
    "exclusions": r"Permissible Exclusions",
    "limit": r"Tax Levy Limit w/o Exclusions|School Tax Levy Limit",
    "levy_counted": r"Proposed Tax Levy w/o Excl\.?|Tax Levy w/o Exclusions",
    "savings": r"(?:FB - )?(?:Assigned Approp FB|Asgnd Approp Fund Balance)",  # money from earlier years put into the budget
}
YEAR = re.compile(r"(20\d\d)-(?:20)?(\d\d)")


def _rows(path: Path) -> list[list]:
    if path.suffix == ".xlsx":
        sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    sheet = xlrd.open_workbook(path).sheet_by_index(0)
    return [sheet.row_values(i) for i in range(sheet.nrows)]


def _code(value) -> str:
    digits = str(value or "").removesuffix(".0")
    return digits.zfill(6) if digits.isdigit() and len(digits) in (5, 6) else ""


def headings(rows: list[list], card: str) -> dict[tuple[str, str], int]:
    """{(figure, school year): column}. Some files spread a heading over several rows."""
    first = next(i for i, row in enumerate(rows) if any(_code(v) for v in row[:1]))
    out = {}
    for column in range(max(len(r) for r in rows[:first])):
        words = " ".join(str(r[column]) for r in rows[:first] if column < len(r) and isinstance(r[column], str))
        text = " ".join(re.sub(r"Part I+ - [\w ]*?(?=20\d\d)|.*Report Card Data|Claim Year: \S+|\b\d{5}\b", " ", words).split())
        year = YEAR.search(text)
        name = " ".join(YEAR.sub(" ", text).split())
        for figure, pattern in COLUMNS.items():
            if year and re.fullmatch(pattern, name, re.I):
                key = figure, f"{year[1]}-{year[2]}"
                # The first card has a proposed levy only for the year before, which had no cap.
                if key in out:
                    raise ValueError(f"{card}: two columns for {key}")
                out[key] = column
    return out


def read(path: Path, card: str, districts: set[str]) -> list[dict]:
    """Two rows for each district wanted: the year voted on and the year before."""
    rows = _rows(path)
    at = headings(rows, card)
    missing = {f for f in COLUMNS if (f, card) not in at}
    if missing:
        raise ValueError(f"{card}: no column for {sorted(missing)}")
    out = []
    for row in rows:
        code = _code(row[0]) if row else ""
        if code not in districts:
            continue
        for year in sorted({y for _, y in at}):
            values = {f: row[at[f, year]] if (f, year) in at else None for f in COLUMNS}
            if values["limit"] in (None, ""):
                continue
            out.append({"beds_code": code, "school_year": year, "filed_for": card,
                        **{f: None if v in (None, "") else round(float(v)) for f, v in values.items()}})
    return out


def table(rows: list[dict]) -> pl.DataFrame:
    frame = pl.DataFrame(rows, schema=SCHEMA).sort("beds_code", "school_year", "filed_for")
    if frame.select("beds_code", "school_year", "filed_for").is_duplicated().any():
        raise ValueError("a district appears twice on one card")
    return frame
