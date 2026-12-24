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
EVERYONE = "Everyone"  # the whole payroll; only reports from 2026 on give it
CHART_COLUMNS = {"Government", "Type", "County", "Employees", "Total Pay", "Average Pay", "Median Pay", "Share Paid $100,000+",
                 "Paid more than $250,000", "Police/Fire Employees", "Police/Fire Average"}
SCHEMA = {"government": pl.String, "year": pl.Int32, "group": pl.String, "employees": pl.Int64, "average_pay": pl.Float64,
          "total_pay": pl.Float64, "median_pay": pl.Float64, "percent_100k": pl.Float64, "over_250k": pl.Int64}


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


def chart_rows(text: str) -> list[dict]:
    """The employers behind a chart. Reports from 2026 on give the whole payroll and its police and fire part."""
    table = list(csv.DictReader(io.StringIO(text)))
    if not table or not CHART_COLUMNS <= table[0].keys():
        raise ValueError(f"the chart's columns are {list(table[0]) if table else []}")
    return table


def _places(places: list[dict]) -> dict[tuple[str, str], str]:
    return {(p["kind"], re.sub(r"^\w+ of ", "", p["name"], flags=re.I).lower()): p["place"] for p in places if p["kind"] != "school"}


def _check_all_found(out: list[dict], year: int, places: list[dict]) -> None:
    """Some town and village pairs have one entry between them, so one of the two may be missing, but never both."""
    missing = {p["place"].split("-of-")[1] for p in places if p["kind"] != "school"} - {r["government"].split("-of-")[1] for r in out}
    if missing:
        raise ValueError(f"{year}: no pay found for {sorted(missing)}")


def _row(government: str, year: int, group: str, employees: int, average: float, **more) -> dict:
    return dict.fromkeys(SCHEMA) | {"government": government, "year": year, "group": group, "employees": employees, "average_pay": average} | more


def read_chart(table: list[dict], year: int, places: list[dict]) -> list[dict]:
    known, out = _places(places), []
    for r in table:
        if r["County"] != "Westchester":
            continue
        kind = r["Type"].lower()
        place = known[kind, re.sub(r"^\w+ of | county$", "", r["Government"], flags=re.I).lower()]
        everyone, total = int(r["Employees"]), float(r["Total Pay"])
        uniformed = int(r["Police/Fire Employees"] or 0)
        uniformed_average = float(r["Police/Fire Average"] or 0)
        out.append(_row(place, year, EVERYONE, everyone, float(r["Average Pay"]), total_pay=total, median_pay=float(r["Median Pay"]),
                        percent_100k=float(r["Share Paid $100,000+"]), over_250k=int(r["Paid more than $250,000"] or 0)))
        if uniformed:
            out.append(_row(place, year, "Police/Fire", uniformed, uniformed_average))
        if everyone > uniformed:
            # The chart leaves general employees out; they are everyone who is not police or fire.
            out.append(_row(place, year, "General Employee", everyone - uniformed,
                            float(round((total - uniformed * uniformed_average) / (everyone - uniformed)))))
    _check_all_found(out, year, places)
    return out


def read(table: list[list[str]], year: int, places: list[dict]) -> list[dict]:
    known = _places(places)
    out = []
    for region, kind, name, group, employees, pay in table:
        place = known.get((KINDS.get(kind), name.lower()))
        if region == REGION and place and employees.replace(",", "") != "0":
            out.append(_row(place, year, group, int(employees.replace(",", "")), float(re.sub(r"[$,]", "", pay))))
    _check_all_found(out, year, places)
    return out


def table(rows_: list[dict]) -> pl.DataFrame:
    frame = pl.DataFrame(rows_, schema=SCHEMA).sort("government", "year", "group")
    if frame.select("government", "year", "group").is_duplicated().any():
        raise ValueError("a group appears twice for one government and year")
    return frame
