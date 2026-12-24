"""How many people each government pays and their average pay, from the Empire Center's yearly reports.

Employers report pay to the state pension system for years ending March 31, and the Empire Center
publishes counts and averages for each employer. Only those are read here. The same pages list some
people by name; those tables are never kept.
"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser

import polars as pl

PAGE = "https://www.empirecenter.org/publications/what-they-make-{}/"
# Reports whose address does not follow the pattern, by the year the pay ends.
ODD_PAGES = {2020: "https://www.empirecenter.org/what-they-make-2019-20/"}
FIRST = 2020  # the earliest report with a table of employers
CHART = re.compile(r'<iframe[^>]*title="Pay at every local government[^"]*"[^>]*src="(https://datawrapper\.dwcdn\.net/\w+/\d+/)"')
HEADING = ["Region", "Municipality Type", "Municipality", "Employee Type", "Employee Count", "Average Pay"]
REGION = "Mid-Hudson"
KINDS = {"Counties": "county", "Cities": "city", "Towns": "town", "Villages": "village"}
SCHEMA = {"government": pl.String, "year": pl.Int32, "group": pl.String, "employees": pl.Int64, "average_pay": pl.Float64}


def address(year: int) -> str:
    return ODD_PAGES.get(year, PAGE.format(year))


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables, self.cell = [], None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1]:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.tables[-1][-1].append(" ".join("".join(self.cell).split()))
            self.cell = None


def rows(html: str) -> list[list[str]] | None:
    """The table of employers, or None when the page has none."""
    parser = _Tables()
    parser.feed(html)
    return next((t[1:] for t in parser.tables if t and t[0] == HEADING), None)


def chart_rows(text: str) -> list[list[str]]:
    """The same table from the data behind a chart."""
    table = list(csv.reader(io.StringIO(text), delimiter="\t" if "\t" in text.splitlines()[0] else ","))
    if table[0] != HEADING:
        raise ValueError(f"the chart's columns are {table[0]}")
    return table[1:]


def read(table: list[list[str]], year: int, places: list[dict]) -> list[dict]:
    known = {(p["kind"], re.sub(r"^\w+ of ", "", p["name"], flags=re.I).lower()): p["place"] for p in places if p["kind"] != "school"}
    out = []
    for region, kind, name, group, employees, pay in table:
        place = known.get((KINDS.get(kind), name.lower()))
        if region == REGION and place and employees.replace(",", "") != "0":
            out.append({"government": place, "year": year, "group": group, "employees": int(employees.replace(",", "")),
                        "average_pay": float(re.sub(r"[$,]", "", pay))})
    # Harrison, Mount Kisco and Scarsdale have one entry for a town and village, so two of a pair can be missing.
    bases = {p["place"].split("-of-")[1] for p in places if p["kind"] != "school"}
    missing = bases - {r["government"].split("-of-")[1] for r in out}
    if missing:
        raise ValueError(f"{year}: no pay found for {sorted(missing)}")
    return out


def table(rows_: list[dict]) -> pl.DataFrame:
    frame = pl.DataFrame(rows_, schema=SCHEMA).sort("government", "year", "group")
    if frame.select("government", "year", "group").is_duplicated().any():
        raise ValueError("a group appears twice for one government and year")
    return frame
