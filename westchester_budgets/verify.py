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
from html.parser import HTMLParser
from pathlib import Path

from . import bond_budgets
from .crosscheck import with_money
from .headcount import steady
from .municipal_pdf import general_fund
from .school_books import year_columns

NOT_REVENUE = {"Other Sources", "Proceeds of Debt"}  # borrowing and transfers in, which the state leaves out of its total
NOT_SPENDING = {"Other Uses"}  # transfers out, which the state leaves out of its total
SUM = re.compile(r'data-sum="([^"]+)" data-amounts="([^"]+)"')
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
            row["ends"] = r["fiscal_year_end"]
            filings[r["muni_code"], int(r["year"])] = row
    sums, property_tax = defaultdict(float), defaultdict(lambda: defaultdict(float))
    for r in _read(data / "finances.csv"):
        if r["side"] == "revenues" and r["category"] in ("Real Property Taxes", "Star Payments"):
            property_tax[r["muni_code"], int(r["year"])][r["category"]] += float(r["amount"])
        sums[r["muni_code"], int(r["year"]), r["side"], r["group"]] += float(r["amount"])
    return {"places": places, "filings": filings, "sums": sums, "property_tax": property_tax}


def check_data(data: Path) -> tuple[list[str], list[str]]:
    errors, notices = [], []
    loaded = load(data)
    known = {(r["government"], int(r["year"])) for r in _read(data.parent / "reference/known_issues.csv") if r["figure"] == "revenue"}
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
            elif abs(added[code, year, side, "own"] - total) > 2 and not (side == "revenues" and (name, year) in known):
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
            errors.append(f"{places[code]['place']} {year}: general fund {amount:,.0f} is more than all funds "
                          f"{added[code, year, 'expenditures', 'all']:,.0f}")
    # Two state agencies count students. They agree once charter schools are added to the districts.
    students, ids = defaultdict(int), {p["place"]: c for c, p in places.items()}
    for r in _read(data / "enrollment.csv"):
        students[ids[r["district"]], int(r["year"])] += int(r["k12"])
    for key, count in students.items():
        if key in filings and filings[key]["enrollment"] and filings[key]["enrollment"] != count:
            errors.append(f"{places[key[0]]['place']} {key[1]}: {filings[key]['enrollment']:,.0f} students in one state file, {count:,} in another")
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
        if row["total_revenues"]:
            paid = sum(loaded["property_tax"][code, year].values())
            out[f"taxpart|{name}|{year}"] = paid / row["total_revenues"] * 100
        heads = row["enrollment" if place["kind"] == "school" else "population"]
        if heads:
            out[f"heads|{name}|{year}"] = heads
            out[f"each|{name}|{year}"] = row["total_expenditures"] / heads
    towns = [n.removeprefix("town-of-") for n in latest if n.startswith("town-of-")]
    for base in (b for b in towns if f"village-of-{b}" in latest):
        (year, town), (other, village) = latest[f"town-of-{base}"], latest[f"village-of-{base}"]
        if year == other and town["population"] == village["population"] and town["ends"] == village["ends"]:
            total = town["total_expenditures"] + village["total_expenditures"]
            out[f"spending|{base}|{year}"] = total
            out[f"each|{base}|{year}"] = total / town["population"]
    for r in json.loads((data / "budgets/report.json").read_text()):
        out[f"budget|{r['place']}|{int(r['budget_year'][:4]) + 1}"] = r["total"]
    codes = {p["tax_school_code"]: p["place"] for p in loaded["places"].values() if p["tax_school_code"]}
    towns_by_code = {p["tax_swis_prefix"]: p["place"] for p in loaded["places"].values() if p["tax_swis_prefix"]}
    county = next(p["place"] for p in loaded["places"].values() if p["kind"] == "county")
    for r in _read(data / "tax_levies.csv"):
        if r["school_code"] in codes:
            town = towns_by_code[r["swis_code"][:4]]
            for key, payee in (("school", codes[r["school_code"]]), ("municipal", town), ("county", county)):
                if r[f"{key}_levy"]:
                    out[f"raised|{payee}|{town}|{r['fiscal_year_ending']}"] = float(r[f"{key}_levy"])
    staffed = {p["beds_code"][:6]: p["place"] for p in loaded["places"].values() if p["beds_code"]}
    for r in _read(data / "staff.csv"):
        if r["group"] == "Classroom Teachers" and r["fte"]:
            for name, key in (("teachers", "fte"), ("teacherpay", "average_pay_per_fte")):
                out[f"{name}|{staffed.get(r['beds_code'])}|{int(r['school_year'][:4]) + 1}"] = float(r[key])
    # Health insurance here, in the rest of the county and across the state: $100 in the first year, and for every $100 of pay.
    costs: dict[tuple[str, str, int], int] = {(r["beds_code"], r["cost"], int(r["year"])): int(r["amount"]) for r in _read(data / "accounts/statewide.csv")}
    years = sorted({y for _, _, y in costs})
    every = {d for d, _, _ in costs if d != "300000" and all((d, "pay", y) in costs for y in years)}
    westchester = {d for d in every if d[:2] == "66"}
    for name, members in [("state", every), *((place, {d}) for d, place in staffed.items() if d in every),
                          *((f"besides {place}", westchester - {d}) for d, place in staffed.items() if d in every)]:
        for y in years:
            health, first, pay = (sum(costs.get((d, c, when), 0) for d in members) for c, when in (("health", y), ("health", years[0]), ("pay", y)))
            out[f"health100|{name}|{y}"], out[f"healthpay|{name}|{y}"] = 100 * health / first if first else 0, 100 * health / pay
    employed = defaultdict(dict)
    for r in _read(data / "school_headcount.csv"):
        employed[r["beds_code"]][int(r["school_year"][:4]) + 1] = float(r["fte"])
    employed = {d: steady(counts) for d, counts in employed.items()}
    for d, place in staffed.items():
        when = [y for y in employed.get(d, {}) if costs.get((d, "health", y))]
        counted = {k for k in every if all(y in employed.get(k, {}) and costs.get((k, "health", y)) for y in when)}
        for name, members in ((place, {d}), (f"besides {place}", (counted & westchester) - {d}), (f"state with {place}", counted)):
            for y in when:
                if members and d in every:
                    out[f"healthstaff|{name}|{y}"] = sum(costs[k, "health", y] for k in members) / sum(employed[k][y] for k in members)
    hourly = {(int(r["year"]), int(r["month"])): float(r["dollars_per_hour"]) for r in _read(data / "public_health_costs.csv")}
    nation = {y: sum(hourly.get(k, 0) for k in ((y - 1, 9), (y - 1, 12), (y, 3), (y, 6))) for y in years}
    out |= {f"health100|nation|{y}": 100 * v / nation[years[0]] for y, v in nation.items()}
    # Each year's cap figures come from the last report card that has the year.
    for r in sorted(_read(data / "tax_cap.csv"), key=lambda r: r["filed_for"]):
        name = f"{staffed.get(r['beds_code'])}|{int(r['school_year'][:4]) + 1}"
        out[f"cap-budget|{name}"], out[f"cap-levy|{name}"] = float(r["budget"]), float(r["levy"])
        out[f"cap-most|{name}"] = float(r["levy"]) + float(r["limit"]) - float(r["levy_counted"])
        out[f"cap-room|{name}"] = float(r["limit"]) - float(r["levy_counted"])
    for r in _read(data.parent / "reference/rates/dependent_revenue.csv"):
        out[f"cap-budget|{r['place']}|{int(r['school_year'][:4]) + 1}"] = float(r["budget"])
    for r in _read(data / "municipal_costs.csv"):
        if r["part"] in ("health", "pensions", "police_pensions", "social_security", "workers_comp", "benefits"):
            name = f"benefits|{r['place']}|{r['year']}"
            out[name] = out.get(name, 0) + float(r["amount"])
    # Older school budgets are shown as the newest book that has them prints them.
    for r in sorted((r for r in json.loads((data / "budgets/report.json").read_text()) if r["verified"]), key=lambda r: r["budget_year"]):
        rows = _read(data / "budgets" / r["place"] / f"{r['budget_year']}.csv")
        for column in year_columns(rows[0]):
            out[f"printed|{r['place']}|{int(column[:4]) + 1}"] = sum(float(x[column] or 0) for x in rows)
    beds = {p["beds_code"]: p["place"] for p in loaded["places"].values() if p["beds_code"]}
    for r in _read(data / "accounts/spending.csv"):
        if r["beds_code"] in beds:
            name = f"general|{beds[r['beds_code']]}|{r['year']}"
            out[name] = out.get(name, 0) + float(r["amount"])
    for r in _read(data / "tax_levies.csv"):
        rates = {k: float(r[f"{k}_rate"] or 0) for k in ("school", "municipal", "county")}
        if r["rate_basis"] == "Full Value" and r["school_code"] in codes and all(rates.values()):
            town, school = towns_by_code[r["swis_code"][:4]], codes[r["school_code"]]
            for k, payee in (("school", school), ("municipal", town), ("county", county)):
                out[f"share|{town}|{school}|{payee}|{r['fiscal_year_ending']}"] = rates[k] / sum(rates.values()) * 100
    for r in _read(data / "general_fund.csv"):
        name = f"generalfund|{r['place']}|{r['ends'][:4]}"
        out[name] = out.get(name, 0) + float(r["amount"])
    for (place, year, basis), rows in bond_budgets.settled(_read(data / "bond_budgets.csv")).items():
        if basis == "actual":
            out[f"bondfund|{place}|{year}"] = sum(float(r["amount"]) for r in rows)
    for r in _read(data / "checks/books.csv"):
        out[f"checked|{r['place']}|{r['budget_year']}"] = int(r["confirmed"])
        out[f"differ|{r['place']}|{r['budget_year']}"] = int(r["differs"])
    for path in (data / "budgets").glob("*/*.csv"):
        out[f"lines|{path.parent.name}|{path.stem}"] = with_money(_read(path), path.stem)
    for path in (data / "municipal").glob("*/*.csv"):
        book = _read(path)
        out[f"lines|{path.parent.name}|{path.stem}"] = with_money(book)
        general = general_fund(r["fund"] for r in book)
        out[f"budget|{path.parent.name}|20{path.stem[-2:]}"] = sum(
            float(r["amount"]) for r in book if r["side"] == "expense" and r["fund"] == general)
    return out


def shown(text: str) -> tuple[float, float] | None:
    """A printed figure and how far rounding can have moved it: '$359.5M' is 359,500,000 give or take 50,000."""
    m = re.fullmatch(r"(-?)\$?([\d,]+(?:\.\d+)?)( million|M|%)?", text)
    if not m:
        return None
    scale = 1e6 if m[3] in (" million", "M") else 1
    places = len(m[2].partition(".")[2])
    return float(m[2].replace(",", "")) * scale * (-1 if m[1] else 1), 0.51 * scale / 10**places


class _Tables(HTMLParser):
    """The amounts for every year that a table with a choice of years carries: what they are, the years, the rows and the total."""

    def __init__(self):
        super().__init__()
        self.found, self.foot = [], False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            self.table = None
            if "data-truth" in attrs:
                self.table = {"truth": attrs["data-truth"], "ends": json.loads(attrs["data-ends"]), "rows": [], "total": []}
                self.found.append(self.table)
        elif tag in ("tbody", "tfoot"):
            self.foot = tag == "tfoot"
        elif tag == "tr" and "data-past" in attrs and self.table:
            amounts = [int(attrs["data-now"]), *json.loads(attrs["data-past"])]
            if self.foot:
                self.table["total"] = amounts
            else:
                self.table["rows"].append(amounts)


def check_years(text: str, truth: dict[str, float]) -> tuple[list[str], int]:
    """Every year a reader can choose must add up, and match the data."""
    parser, errors, count = _Tables(), [], 0
    parser.feed(text)
    for table in parser.found:
        slack = 3 + len(table["rows"])  # each amount is rounded to a dollar
        if len(table["total"]) != len(table["ends"]):
            errors.append(f"{table['truth']}: {len(table['ends'])} years but {len(table['total'])} totals")
            continue
        for i, end in enumerate(table["ends"]):
            count += 1
            name, total = f"{table['truth']}|{end}", table["total"][i]
            if abs(sum(row[i] for row in table["rows"]) - total) > slack:
                errors.append(f"{name}: the rows add to {sum(row[i] for row in table['rows']):,}, the total is {total:,}")
            if truth.get(name) is None or abs(truth[name] - total) > slack:
                errors.append(f"{name}: the page has {total:,}, the data says {truth.get(name)}")
    # In the tables of years, the parts named on a row add up to one total.
    for name, amounts in SUM.findall(text):
        count += 1
        total = sum(json.loads(amounts))
        if truth.get(name) is None or abs(truth[name] - total) > 20:
            errors.append(f"{name}: the parts add to {total:,}, the data says {truth.get(name)}")
    return errors, count


def check_pages(data: Path, pages: Path) -> tuple[list[str], int]:
    truth, errors, count = expected(data), [], 0
    levies = defaultdict(lambda: defaultdict(set))
    for path in sorted(pages.glob("*.html")):
        page = path.read_text()
        wrong, years = check_years(page, truth)
        errors += [f"{path.name}: {w}" for w in wrong]
        count += years
        for name, text in FACT.findall(page):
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
