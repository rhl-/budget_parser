"""General fund budgets and audited spending, as a city tells the people who buy its bonds.

Some cities' own websites refuse programs. A city that borrows also publishes an official statement, and Yonkers prints
a table in each with its adopted budgets beside earlier years' audited spending. A column is used only if its lines add up
to its printed total, or miss it by less than a ten-thousandth, which is a misprint too small to matter and is stated on the page.
"""
from __future__ import annotations

import json
import re
import urllib.parse

import pymupdf

from .finder import Browser, Refused
from .statements import LISTING

PLACES = {"city-of-yonkers": "Yonkers"}
COLUMNS = ("place", "year", "basis", "category", "amount", "printed_total", "source", "page", "posted")
TITLE = re.compile(r"^\s*city\s*(?:[-–]\s*)?general fund\s+summary of operations and changes in fund balance", re.I | re.M)  # the next page has the same table for its schools
LINES = ("General Government Support", "Public Safety", "Transportation", "Culture and Recreation", "Home and Community Services", "Employee Benefits", "Debt Service")
MISPRINT = 1 / 10_000
NUMBER = re.compile(r"\(?\d[\d,]*\)?|(?<= )-(?= |$)")


def _amounts(text: str) -> list[int]:
    return [0 if x == "-" else int(re.sub(r"\D", "", x)) * (-1 if x[0] == "(" else 1) for x in NUMBER.findall(text)]


def table(text: str) -> list[dict]:
    """Every column of the table in a page's text that is an adopted budget or audited spending, with its lines. Amounts are printed in thousands."""
    if not TITLE.search(text):
        return []
    rows = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines() if x.strip()]
    years = next((re.findall(r"FY(\d\d)-(\d\d)", x) for x in rows if re.match(r"FY\d\d-\d\d( |$)", x)), [])
    kinds = next((re.findall(r"Adopted|Actual", x) for x in rows if re.fullmatch(r"((Adopted|Actual) ?)+", x)), [])
    checked = next((re.findall(r"Budget|\(Unaudited\)|\(Audited\)", x) for x in rows if re.fullmatch(r"((Budget|\(Unaudited\)|\(Audited\)) ?)+", x)), [])
    if not years or not len(years) == len(kinds) == len(checked) or "000" not in text:
        raise ValueError("the columns were not understood")
    spending = rows[next(i for i, x in enumerate(rows) if x.startswith("Expenditures:")):]
    found = {}
    for name in (*LINES, "Total Expenditures"):
        line = next((x for x in spending if x.startswith(name)), "")
        found[name] = _amounts(re.sub(r"^ ?\(\d\)", "", line[len(name):]).replace("$", " "))
        if len(found[name]) != len(years):
            raise ValueError(f"{name}: {len(found[name])} amounts for {len(years)} years")
    out = []
    for i, ((_, end), kind, check) in enumerate(zip(years, kinds, checked)):
        if check == "(Unaudited)":
            continue
        total = found["Total Expenditures"][i]
        if abs(sum(found[n][i] for n in LINES) - total) > max(2, MISPRINT * total):  # thousands, each rounded
            continue
        out.append({"year": 2000 + int(end), "basis": "adopted" if kind == "Adopted" else "actual", "total": total * 1000, "lines": {n: found[n][i] * 1000 for n in LINES}})
    return out


def read(body: bytes) -> tuple[list[dict], int]:
    """The table in one statement and its page."""
    with pymupdf.open(stream=body, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            if TITLE.search(page.get_text()) and (found := table(page.get_text("text", sort=True))):
                return found, number
    return [], 0


def listed(browser: Browser, name: str) -> list[dict]:
    """The statements posted for one city, newest first."""
    query = urllib.parse.urlencode({"search": name, "per_page": 100, "_fields": "date,source_url"})
    return [{"posted": x["date"][:10], "url": x["source_url"]} for x in json.loads(browser.get(f"{LISTING}?{query}")[2])
            if re.search(r"POS|Official.Statement", x["source_url"]) and not re.search(r"Supplement|NOS-", x["source_url"])]


def collect(browser: Browser, known: set[str]) -> tuple[list[dict], list[dict]]:
    """Rows from every statement not on file yet, and the statements that gave none."""
    rows, problems = [], []
    for place, name in PLACES.items():
        for item in listed(browser, name):
            if item["url"] in known:
                continue
            try:
                found, page = read(browser.get(item["url"], 60_000_000)[2])
                why = "" if found else "no table found"
            except (Refused, OSError, ValueError, RuntimeError) as error:
                found, page, why = [], 0, str(error)[:150]
            if why:
                problems.append({"place": place, "source": item["url"], "problem": why})
            rows += [{"place": place, "year": c["year"], "basis": c["basis"], "category": n, "amount": v, "printed_total": c["total"], "source": item["url"], "page": page, "posted": item["posted"]}
                     for c in found for n, v in c["lines"].items()]
    return rows, problems


def settled(rows: list[dict]) -> dict[tuple[str, int, str], list[dict]]:
    """One set of lines for each place, year and basis: spending from the newest statement, a budget from the first that prints it."""
    sets = {}
    for r in sorted(rows, key=lambda r: (r["posted"], r["source"])):
        sets.setdefault((r["place"], int(r["year"]), r["basis"]), {}).setdefault(r["source"], []).append(r)
    return {k: list(v.values())[-1 if k[2] == "actual" else 0] for k, v in sets.items()}
