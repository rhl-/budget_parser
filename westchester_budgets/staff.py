"""School staff counts and average pay, from the State Education Department's yearly personnel files."""
from __future__ import annotations

import re
import warnings
from pathlib import Path
from urllib.parse import urljoin

import openpyxl
import polars as pl

PAGE = "https://www.p12.nysed.gov/irs/pmf/"
LINK = re.compile(r'href="([^"]*statistical-?runs?-?(20\d\d-\d\d)\.xlsx)"', re.I)
FIRST = "2016-17"  # earlier files are laid out differently
# Each year's heading is one of these.
COLUMNS = {
    "school_year": ("REPORT_SCHOOL_YEAR",), "district": ("STATE_DISTRICT_ID",), "group_code": ("STAFF_IND", "STAFF_IND_CD"),
    "group": ("STAFF_IND_DESC",), "staff": ("TOTAL_COUNT", "TOTAL_STAFF_COUNT"), "average_pay": ("AVERAGE_SALARY", "AVG_SAL"),
    "fte": ("TOTAL_FTE",), "average_pay_per_fte": ("AVERAGE_SALARY_FOR_FTE", "AVG_SAL_FOR_FTE"),
}
SCHEMA = {"beds_code": pl.String, "school_year": pl.String, "group_code": pl.String, "group": pl.String,
          "staff": pl.Int64, "fte": pl.Float64, "average_pay": pl.Float64, "average_pay_per_fte": pl.Float64}
GROUPS = {"Classroom Teacher": "Classroom Teachers"}  # renamed by the state in 2019-20


def links(html: str) -> dict[str, str]:
    """The workbook address for each school year."""
    return {year: urljoin(PAGE, href) for href, year in LINK.findall(html) if year >= FIRST}


def read(path: Path, year: str, districts: set[str]) -> list[dict]:
    """Staff in each job group for the districts wanted, by the first six digits of the state code."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the state's files have no default style
        book = openpyxl.load_workbook(path, read_only=True)
    names = [n for n in book.sheetnames if n.upper().startswith(("AVG_SALARY", "AVERAGE SALARY"))]
    if len(names) != 1:
        raise ValueError(f"{year}: expected one sheet of average salaries, found {names}")
    rows = book[names[0]].iter_rows(values_only=True)
    heading = next(rows)
    at = {}
    for name, choices in COLUMNS.items():
        found = [heading.index(c) for c in choices if c in heading]
        if len(found) != 1:
            raise ValueError(f"{year}: no single column for {name}")
        at[name] = found[0]
    out = []
    for row in rows:
        full = str(row[at["district"]] or "")
        code = full[:6]
        if code not in districts or full[6:8] == "86":  # a charter school, listed under its district's number
            continue
        if row[at["school_year"]] != year:
            raise ValueError(f"{year}: the file has a row for {row[at['school_year']]}")
        group = row[at["group"]]
        out.append({"beds_code": code, "school_year": year, "group_code": str(row[at["group_code"]]),
                    "group": GROUPS.get(group, group), "staff": int(row[at["staff"]]),
                    **{k: None if row[at[k]] is None else round(float(row[at[k]]), 2)
                       for k in ("fte", "average_pay", "average_pay_per_fte")}})
    return out


def table(rows: list[dict]) -> pl.DataFrame:
    frame = pl.DataFrame(rows, schema=SCHEMA).sort("beds_code", "school_year", "group_code")
    if frame.select("beds_code", "school_year", "group_code").is_duplicated().any():
        raise ValueError("a job group appears twice for one district and year")
    return frame
