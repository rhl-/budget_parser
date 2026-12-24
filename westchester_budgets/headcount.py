"""Everyone each New York school district employs, counted as full-time, from the federal Common Core of Data.

The state counts only teachers and other professionals. The federal count has aides, custodians and office staff too,
but it repeats what a district filed, and some years are plainly incomplete.
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import Path

import polars as pl

LISTING = "https://nces.ed.gov/ccd/datatables/api/File/2/5/{id}/0/0/0"  # 2 is nonfiscal data, 5 is school districts
FIRST = 2019  # the fiscal year the first file is for; New Rochelle's earlier counts swing by a third from year to year
FILE = re.compile(r"/ccd_lea_059_(\d\d)(\d\d)_[^/]*\.zip$", re.I)
TOTAL = "No Category Codes"
JUMP = 0.15
SCHEMA = {"beds_code": pl.String, "school_year": pl.String, "fte": pl.Float64}


def listing(year: int) -> str:
    return LISTING.format(id=year - 1986)


def link(text: str, year: int) -> str | None:
    """The staff file for the school year that ends in `year`, or None before it is out."""
    links = set(re.findall(r'"fileURL": ?"([^"]+)"', json.dumps(json.loads(text))))
    found = [u for u in links if (m := FILE.search(u)) and int(m[2]) == year % 100 and int(m[1]) == (year - 1) % 100]
    if len(found) > 1:
        raise ValueError(f"{year}: more than one staff file: {sorted(found)}")
    return found[0] if found else None


def read(path: Path, year: str, districts: set[str]) -> list[dict]:
    with zipfile.ZipFile(path) as archive:
        name, = (n for n in archive.namelist() if n.lower().endswith(".csv"))
        with archive.open(name) as handle:
            out = []
            for r in csv.DictReader(io.TextIOWrapper(handle, encoding="latin-1")):
                code = r["ST_LEAID"].removeprefix("NY-")
                if r["ST"] != "NY" or r["STAFF"] != TOTAL or not code.endswith("0000") or code[6:8] == "86" or code[:6] not in districts:
                    continue  # a charter school or regional body, or one kind of staff
                if r["SCHOOL_YEAR"] != f"{year[:4]}-{int(year[:4]) + 1}":
                    raise ValueError(f"{year}: the file has a row for {r['SCHOOL_YEAR']}")
                if r["STAFF_COUNT"]:
                    out.append({"beds_code": code[:6], "school_year": year, "fte": round(float(r["STAFF_COUNT"]), 2)})
    if len(out) < 600:
        raise ValueError(f"{year}: only {len(out)} districts found")
    return out


def table(rows: list[dict]) -> pl.DataFrame:
    frame = pl.DataFrame(rows, schema=SCHEMA).sort("beds_code", "school_year")
    if frame.select("beds_code", "school_year").is_duplicated().any():
        raise ValueError("a district appears twice in one year")
    return frame


def steady(counts: dict[int, float]) -> dict[int, float]:
    """The years to use. A year far above or below both years beside it is a filing gap, not hiring or layoffs."""
    years = sorted(y for y in counts if counts[y] > 0)
    out = {}
    for i, y in enumerate(years):
        beside = [counts[n] for n in years[max(i - 1, 0):i] + years[i + 1:i + 2]]
        moves = [counts[y] / n - 1 for n in beside]
        if len(moves) == 2 and (min(moves) > JUMP or max(moves) < -JUMP):
            continue
        out[y] = counts[y]
    return out
