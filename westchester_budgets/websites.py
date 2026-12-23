"""Find each place's official website in public directories.

Municipal addresses come from the state's locality list and school districts'
from the federal Common Core of Data. `website_fixes.csv` corrects addresses that
have since moved, mostly from the federal registry of .gov names, and can name a
budget page to start from.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

import polars as pl

from .fetch import Fetcher
from .places import slug

LOCALITIES = "https://data.ny.gov/resource/55k6-h6qq.json?county=Westchester&$limit=5000"
DISTRICTS = ("https://ies.ed.gov/sites/default/files/data-asset/ccd-common-core-data/2025/08/"
             "2024-25-common-core-data-ccd-preliminary-directory-files/"
             "2025046%20Preliminary%20Data%20Release%20CCD%20Nonfiscal_0.zip")


def municipal(rows: list[dict]) -> dict[str, str]:
    """'village-of-ardsley' to its address."""
    found = {}
    for row in rows:
        kind, site = row["type"].lower(), row.get("website", {}).get("url")
        name = slug(row.get(f"{kind}_name", "")).replace("mt-", "mount-", 1)
        if site:
            found["county-of-westchester" if kind == "county" else f"{kind}-of-{name}"] = site
    return found


def _tables(archive: zipfile.ZipFile):
    """Every CSV in the archive, including those in archives inside it."""
    for name in archive.namelist():
        if name.lower().endswith(".zip"):
            yield from _tables(zipfile.ZipFile(io.BytesIO(archive.read(name))))
        elif name.lower().endswith(".csv"):
            yield name, archive


def school(path: Path) -> dict[str, str]:
    """Six-digit state district code to its address."""
    found = {}
    for name, archive in _tables(zipfile.ZipFile(path)):
        with archive.open(name) as handle:
            rows = csv.DictReader(io.TextIOWrapper(handle, "utf-8-sig", errors="replace"))
            if not {"ST_LEAID", "WEBSITE"} <= set(rows.fieldnames or []) or "ST_SCHID" in rows.fieldnames:
                continue
            for row in rows:
                if row["ST_LEAID"].startswith("NY-66") and row["WEBSITE"].strip():
                    found[row["ST_LEAID"][3:9]] = row["WEBSITE"].strip()
    return found


def build(fetcher: Fetcher, places: pl.DataFrame, fixes: Path) -> tuple[pl.DataFrame, list[str]]:
    towns = municipal(json.loads(fetcher.get("websites/localities.json", LOCALITIES)[0].read_text()))
    schools = school(fetcher.get("websites/districts.zip", DISTRICTS)[0])
    with fixes.open() as handle:
        corrected = {r["place"]: r for r in csv.DictReader(handle)}
    rows, missing = [], []
    for place in places.iter_rows(named=True):
        name = place["place"]
        listed = schools.get(place["beds_code"]) if place["kind"] == "school" else \
            towns.get(name)
        source = "corrected" if name in corrected else "federal list" if place["kind"] == "school" else "state list"
        site = corrected[name]["website"] if name in corrected else listed
        if site:
            rows.append({"place": name, "website": site if "://" in site else f"https://{site}", "source": source,
                         "start": corrected.get(name, {}).get("start") or None})
        else:
            missing.append(f"{name}: no website listed")
    return pl.DataFrame(rows, infer_schema_length=None), missing
