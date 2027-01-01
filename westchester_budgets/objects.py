"""What each city, town and village spends on pay, insurance, pensions and purchases, from the State Comptroller's detailed files.

The comptroller's workbooks (comptroller.py) group spending by department. These files list every account, and the last
part of an account says what was bought, which is what decides how fast its price rises.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path

URL = "https://wwe1.osc.state.ny.us/localgov/findata/detailedzip.cfm"
KINDS = ("city", "town", "village")
FIRST_YEAR = 2016
# Funds that hold other people's money, building projects, grants or a government's own insurance pool, which charges the other funds.
LEFT_OUT = ("TC", "TE", "PN", "H", "CD", "CM", "M", "MS")
COLUMNS = ("place", "year", "ends", "part", "amount")
GENERAL = ("place", "year", "ends", "function", "object", "amount")
FIRST_GENERAL_YEAR = 2011  # the first year any budget book here covers
PROTECTION = ("3120", "3410")  # police and fire
BENEFITS = {"9060": "health", "9010": "pensions", "9015": "police_pensions", "9030": "social_security", "9040": "workers_comp"}


def part(account: str, kind: str) -> str | None:
    """What an account pays for, or None when it is not a running cost of the government."""
    match = re.match(r"([A-Z]+)(\d{4})", account)
    if not match or match[1] in LEFT_OUT:
        return None
    function = match[2]
    if kind == "Personal Services":
        return "protection_pay" if function in PROTECTION else "pay"
    if kind == "Employee Benefits":
        return BENEFITS.get(function, "benefits")
    if kind in ("Debt Principal", "Debt Interest"):
        return "debt"
    if kind in ("Contractual", "Equipment and Capital Outlay"):
        if function == "1994":  # depreciation is not a payment
            return None
        return "insurance" if function == "1910" else "other"
    return None  # transfers between a government's own funds


def request(kind: str) -> dict[str, str]:
    """The form that asks for every year of one kind of government."""
    return {"radRebDebt": "reb", "radSingleAllYear": "scay", "selMuniClass": kind, "selSingYear": ""}


def read(path: Path, places: dict[str, str]) -> list[dict]:
    """One row for each place, year and part. `places` is by the comptroller's code."""
    sums, ends = defaultdict(float), {}
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            year = int(name[:4])
            if year < FIRST_YEAR:
                continue
            with archive.open(name) as handle:
                for row in csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8", errors="replace")):
                    place = places.get(row["MUNICIPAL_CODE"])
                    section = row.get("ACCOUNT_CODE_SECTION") or row.get("FINANCIAL_STATEMENT_SEGMENT") or ""
                    if not place or not section.upper().startswith("EXPENDITURE"):
                        continue
                    what = part(row["ACCOUNT_CODE"], row["OBJECT_OF_EXPENDITURE"])
                    if what:
                        sums[place, year, what] += float(row["AMOUNT"])
                        ends[place, year] = row.get("PERIOD_END") or f"{year}-{row['FISCAL_YEAR_END'].replace('/', '-')}"
    return [{"place": p, "year": y, "ends": ends[p, y], "part": what, "amount": round(v)} for (p, y, what), v in sorted(sums.items()) if round(v)]


def general_fund(path: Path, places: dict[str, str]) -> list[dict]:
    """What each place's general fund spent, transfers out included, by function and the first digit of the object."""
    sums, ends = defaultdict(float), {}
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            year = int(name[:4])
            if year < FIRST_GENERAL_YEAR:
                continue
            with archive.open(name) as handle:
                for row in csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8", errors="replace")):
                    place = places.get(row["MUNICIPAL_CODE"])
                    section = (row.get("ACCOUNT_CODE_SECTION") or row.get("FINANCIAL_STATEMENT_SEGMENT") or "").upper()
                    account = re.fullmatch(r"A(\d{4})(\d?)\d*", row["ACCOUNT_CODE"])
                    if place and account and section.startswith(("EXPENDITURE", "OTHER USES")) and row["AMOUNT"]:
                        sums[place, year, account[1], account[2]] += float(row["AMOUNT"])
                        ends[place, year] = row.get("PERIOD_END") or f"{year}-{row['FISCAL_YEAR_END'].replace('/', '-')}"
    return [{"place": p, "year": y, "ends": ends[p, y], "function": f, "object": o, "amount": round(v)} for (p, y, f, o), v in sorted(sums.items()) if round(v)]
