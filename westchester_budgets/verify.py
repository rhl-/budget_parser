"""Look for figures that contradict each other, in the data and on the finished pages.

An error stops the site from publishing. A notice is a figure that is unusual but can be real, such as
spending that jumps in the year of a building project, and is only listed for someone to look at.

The pages are checked by reading them back: every figure a template marks with data-fact is compared with
the value worked out here from the CSV files, without using the code that built the page.
"""
from __future__ import annotations

import csv
import html
import json
import re
from collections import defaultdict
from pathlib import Path

from .municipal_pdf import GENERAL_FUNDS

# The state's own 2018 figures disagree: the revenue lines add to less than the printed total.
KNOWN_REVENUE_GAPS = {("county-of-westchester", 2018), ("city-of-new-rochelle", 2018), ("town-of-cortlandt", 2018)}
NOT_REVENUE = {"Other Sources", "Proceeds of Debt"}  # borrowing and transfers in, which the state leaves out of its total
NOT_SPENDING = {"Other Uses"}  # transfers out, which the state leaves out of its total
JOINED = ("harrison", "mount-kisco", "scarsdale")
FACT = re.compile(r'data-fact="([^"]+)"[^>]*>\s*([^<]*?)\s*<')


def _read(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _number(text: str) -> float | None:
    return float(text) if text else None


def load(data: Path) -> dict:
    places = {p["muni_code"]: p for p in _read(data / "places.csv")}
    filings = {}
    for r in _read(data / "filings.csv"):
        if r["filed"] == "true" and r["muni_code"] in places:
            row = {k: _number(r[k]) for k in ("total_expenditures", "total_revenues", "debt_outstanding", "population", "enrollment")}
            filings[r["muni_code"], int(r["year"])] = row
    sums = defaultdict(float)
    for r in _read(data / "finances.csv"):
        sums[r["muni_code"], int(r["year"]), r["side"], r["group"]] += float(r["amount"])
    return {"places": places, "filings": filings, "sums": sums}


def check_data(data: Path) -> tuple[list[str], list[str]]:
    errors, notices = [], []
    loaded = load(data)
    places, filings, sums = loaded["places"], loaded["filings"], loaded["sums"]
    added = defaultdict(float)
    for (code, year, side, group), amount in sums.items():
        added[code, year, side, "all"] += amount
        if group not in (NOT_REVENUE if side == "revenues" else NOT_SPENDING):
            added[code, year, side, "own"] += amount

    for (code, year), row in sorted(filings.items()):
        name = places[code]["place"]
        label = f"{name} {year}"
        for side, key in (("expenditures", "total_expenditures"), ("revenues", "total_revenues")):
            total = row[key]
            if not total or total <= 0:
                errors.append(f"{label}: reported, but its {side} are {total}")
            elif abs(added[code, year, side, "own"] - total) > 2 and not (side == "revenues" and (name, year) in KNOWN_REVENUE_GAPS):
                errors.append(f"{label}: {side} add to {added[code, year, side, 'own']:,.0f}, reported total is {total:,.0f}")
        before = filings.get((code, year - 1))
        if before and year >= max(y for _, y in filings) - 1:
            change = row["total_expenditures"] / before["total_expenditures"] - 1
            if abs(change) > 0.35:
                notices.append(f"{label}: spending moved {change:+.0%} in a year")

    for year in sorted({y for _, y in filings}):
        people = defaultdict(float)
        for (code, y), row in filings.items():
            if y == year:
                people[places[code]["kind"]] += row["population"] or 0
        # A town that did not report leaves a gap, so only a sum above the county's is a contradiction.
        if people["city"] + people["town"] > people["county"]:
            errors.append(f"{year}: cities and towns have {people['city'] + people['town']:,.0f} residents, the county {people['county']:,.0f}")

    # One government has one levy a year, however many rows it is repeated on.
    levies = defaultdict(set)
    for r in _read(data / "tax_levies.csv"):
        for key in ("municipal_levy", "county_levy"):
            if r[key]:
                levies[r["fiscal_year_ending"], r["swis_code"], r["rate_basis"], key].add(r[key])
    errors += [f"tax levies {' '.join(k)}: {len(v)} different values" for k, v in sorted(levies.items()) if len(v) > 1]

    # The general fund is one of a district's funds, so it cannot be more than all of them, transfers included.
    codes = {p["beds_code"]: c for c, p in places.items() if p["beds_code"]}
    general = defaultdict(float)
    for r in _read(data / "accounts/spending.csv"):
        general[codes.get(r["beds_code"]), int(r["year"])] += float(r["amount"])
    for (code, year), amount in sorted(general.items(), key=str):
        if (code, year) in filings and amount > added[code, year, "expenditures", "all"] * 1.02:
            errors.append(f"{places[code]["place"]} {year}: general fund {amount:,.0f} is more than all funds "
                          f"{added[code, year, 'expenditures', 'all']:,.0f}")
    return errors, notices


def expected(data: Path) -> dict[str, float]:
    """What each marked figure must show, by its data-fact name."""
    loaded = load(data)
    out, latest = {}, {}
    for (code, year), row in sorted(loaded["filings"].items()):
        place = loaded["places"][code]
        name = place["place"]
        latest[name] = (year, row)
        for key, value in (("spending", "total_expenditures"), ("revenue", "total_revenues"), ("debt", "debt_outstanding")):
            out[f"{key}|{name}|{year}"] = row[value]
        heads = row["enrollment" if place["kind"] == "school" else "population"]
        if heads:
            out[f"heads|{name}|{year}"] = heads
            out[f"each|{name}|{year}"] = row["total_expenditures"] / heads
    for base in JOINED:
        (year, town), (other, village) = latest[f"town-of-{base}"], latest[f"village-of-{base}"]
        if year == other:
            total = town["total_expenditures"] + village["total_expenditures"]
            out[f"spending|{base}|{year}"] = total
            out[f"each|{base}|{year}"] = total / town["population"]
    for r in json.loads((data / "budgets/report.json").read_text()):
        out[f"budget|{r['place']}|{r['budget_year']}"] = r["total"]
    for path in (data / "municipal").glob("*/*.csv"):
        out[f"budget|{path.parent.name}|{path.stem}"] = sum(
            float(r["amount"]) for r in _read(path) if r["side"] == "expense" and r["fund"] in GENERAL_FUNDS)
    return out


def shown(text: str) -> tuple[float, float] | None:
    """A printed figure and how far rounding can have moved it: '$359.5M' is 359,500,000 give or take 50,000."""
    m = re.fullmatch(r"(-?)\$?([\d,]+(?:\.\d+)?)( million|M)?", text)
    if not m:
        return None
    scale = 1e6 if m[3] else 1
    places = len(m[2].partition(".")[2])
    return float(m[2].replace(",", "")) * scale * (-1 if m[1] else 1), 0.51 * scale / 10**places


def check_pages(data: Path, pages: Path) -> tuple[list[str], int]:
    truth, errors, count = expected(data), [], 0
    levies = defaultdict(lambda: defaultdict(set))
    for path in sorted(pages.glob("*.html")):
        for name, text in FACT.findall(path.read_text()):
            name, text = html.unescape(name), html.unescape(text)
            count += 1
            if name.startswith("levy|"):
                levies[name][text].add(path.name)
                continue
            if name not in truth:
                errors.append(f"{path.name}: {name} is not in the data")
                continue
            value, figure = truth[name], shown(text)
            if value is None:
                if text != "not reported":
                    errors.append(f"{path.name}: {name} shows {text}, but was not reported")
            elif figure is None or abs(figure[0] - value) > figure[1]:
                errors.append(f"{path.name}: {name} shows {text}, the data says {value:,.0f}")
    errors += [f"{name} differs between pages: {dict(v)}" for name, v in levies.items() if len(v) > 1]
    if count < 1000:
        errors.append(f"only {count} marked figures were found on the pages")
    return errors, count
