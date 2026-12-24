"""Students by grade, from the State Education Department's yearly enrollment databases.

Charter schools are listed under the district they are in. They are kept apart here, because the
State Comptroller's student counts include them and the districts' own counts do not.
"""
from __future__ import annotations

import re
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import polars as pl

from .places import school_key

PAGE = "https://data.nysed.gov/downloads.php"
LINK = re.compile(r'href="([^"]*/enrollment/\d\d-\d\d/enrollment_(20\d\d)\.zip)"', re.I)
TABLE = "BEDS Day Enrollment"
COUNTY = "66"  # how Westchester's school codes start
HIGH_SCHOOL = ("9", "10", "11", "12", "UGS")
SCHEMA = {"district": pl.String, "school": pl.String, "name": pl.String, "kind": pl.String, "year": pl.Int32,
          "prekindergarten": pl.Int64, "k12": pl.Int64, "high_school": pl.Int64}


def links(html: str) -> dict[int, str]:
    """The database for each school year, by the year it ends."""
    return {int(year): urljoin(PAGE, href) for href, year in LINK.findall(html)}


def _count(value) -> int:
    return int(float(value or 0))


def read(path: Path) -> list[dict]:
    """Each file holds three school years."""
    from access_parser import AccessParser

    with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as folder:
        name = next(n for n in archive.namelist() if n.lower().endswith(".mdb"))
        copy = Path(folder) / "enrollment.mdb"
        copy.write_bytes(archive.read(name))
        table = AccessParser(str(copy)).parse_table(TABLE)
    out = []
    for values in zip(*table.values()):
        row = dict(zip(table, values))
        code = str(row["ENTITY_CD"])
        charter = code[6:8] == "86"
        if code.startswith(COUNTY) and len(code) == 12 and (code.endswith("0000") or charter):
            out.append({"beds_code": code[:6], "school": code, "name": row["ENTITY_NAME"],
                        "kind": "charter" if charter else "district", "year": _count(row["YEAR"]),
                        "prekindergarten": _count(row["PKHALF"]) + _count(row["PKFULL"]), "k12": _count(row["K12"]),
                        "high_school": sum(_count(row[g]) for g in HIGH_SCHOOL)})
    return out


def table(files: dict[int, list[dict]], places: pl.DataFrame) -> pl.DataFrame:
    """One row for each district or charter school and year; a later file corrects an earlier one."""
    schools = [p for p in places.iter_rows(named=True) if p["kind"] == "school"]
    by_code = {p["beds_code"]: p["place"] for p in schools if p["beds_code"]}
    by_name = {school_key(p["name"]): p["place"] for p in schools}
    newest = {}
    for year in sorted(files):
        newest |= {(r["school"], r["year"]): r for r in files[year]}
    special = {r["beds_code"]: by_name.get(school_key(re.sub(r" UFSD$", " Union Free School District", r["name"])))
               for r in newest.values() if r["kind"] == "district" and r["beds_code"] not in by_code}
    codes = by_code | {k: v for k, v in special.items() if v}
    rows = [{**r, "district": codes[r["beds_code"]]} for r in newest.values() if r["beds_code"] in codes]
    missing = {p["place"] for p in schools} - {r["district"] for r in rows}
    if missing:
        raise ValueError(f"no enrollment found for {sorted(missing)}")
    return pl.DataFrame(rows).select(pl.col(k).cast(v) for k, v in SCHEMA.items()).sort("district", "school", "year")
