"""Build the website as plain files from the data directory."""
from __future__ import annotations

import csv
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import jinja2
import polars as pl

from .model import PROPERTY_TAX, Model, Period, comparable
from .municipal_pdf import GENERAL_FUNDS
from .places import slug

HERE = Path(__file__).parent
CODES = {c: pl.String for c in ("account", "muni_code", "beds_code", "tax_school_code", "tax_swis_prefix",
                                "swis_code", "school_code", "function", "object")}
KINDS = {"city": "City", "town": "Town", "village": "Village"}
COMPARED = (("city", "Cities", "resident"), ("town", "Towns", "resident"), ("village", "Villages", "resident"),
            ("school", "School districts", "student"), ("special", "Special school districts", "student"))
# Codes that cover several lines with names of their own.
FUNCTIONS = {"A1710": "Administration", "A9785": "Installment Purchase Debt", "A9788": "Leases",
             "A9901": "Transfers to Other Funds", "A9950": "Transfers to Capital Funds"}
HOME_VALUE = 700_000

# First match wins, by the start of the state function code.
SCHOOL_CATEGORIES = (
    ("2110", "Classroom teaching"),
    ("2250", "Special education"),
    ("2", "Other instruction and student services"),
    ("1", "Administration, buildings and security"),
    ("5", "Busing"),
    ("90", "Employee benefits"),
    ("97", "Debt payments"),
    ("", "Transfers and community programs"),
)
# State function codes mean the same in every city, town and village. The names follow the State
# Comptroller's groups, so a budget and the actual spending below it can be read side by side.
MUNICIPAL_CATEGORIES = (
    ("1", "General government"), ("3", "Public safety"), ("4", "Health"), ("5", "Transportation"),
    ("64", "Economic development"), ("69", "Economic development"), ("677", "Community services"), ("6", "Social services"),
    ("7", "Culture and recreation"), ("81", "Sanitation"), ("83", "Utilities"), ("86", "Economic development"),
    ("8", "Community services"), ("90", "Employee benefits"), ("97", "Debt service"),
    ("9999", "Other shared costs"), ("99", "Transfers to other funds"), ("", "Not coded to a department"),
)
# Plain groups for where money comes from: the comptroller's categories, then the state revenue codes that budgets use.
OTHER_REVENUE = "Fines, interest, rent and other"
REVENUE_GROUPS = {
    "Real Property Taxes and Assessments": "Other property charges", "Other Real Property Tax Items": "Other property charges",
    "Sales and Use Tax": "Sales and use taxes", "Other Non Property Taxes": "Other taxes", "State Aid": "State aid", "Federal Aid": "Federal aid",
    "Charges for Services": "Fees and charges", "Charges to Other Governments": "Fees and charges",
    "Use and Sale of Property": OTHER_REVENUE, "Other Local Revenues": OTHER_REVENUE,
}
REVENUE_CODES = (
    ("1001", "Property tax"), ("1002", "Property tax"), ("1003", "Property tax"), ("10", "Other property charges"),
    ("117", "Other taxes"), ("118", "Other taxes"), ("119", "Other taxes"), ("11", "Sales and use taxes"), ("1", "Fees and charges"),
    ("20", "Fees and charges"), ("21", "Fees and charges"), ("22", "Fees and charges"), ("23", "Fees and charges"),
    ("25", "Fees and charges"), ("2", OTHER_REVENUE), ("3", "State aid"), ("4", "Federal aid"), ("50", "Transfers from other funds"), ("5", OTHER_REVENUE),
)
# Some books give these their own codes, so their names decide.
REVENUE_NAMES = ((re.compile(r"\bFUND BAL|\bAPPROPRIATED FB\b", re.I), "Savings from earlier years"),
                 (re.compile(r"^(SALES TAX|HOTEL OCC)", re.I), "Sales and use taxes"))
# Plain names for the functions whose printed titles are abbreviated.
FUNCTION_NAMES = {
    "1240": "Superintendent's office", "1380": "Fiscal agent fee", "1622": "School security",
    "1964": "Property tax refunds", "1981": "BOCES administrative costs", "1983": "BOCES capital expenses",
    "2010": "Curriculum development and supervision", "2016": "Family and community engagement",
    "2017": "MBK MSKH", "2110": "Classroom teaching", "2250": "Special education",
    "2610": "School libraries and audiovisual", "2805": "Attendance", "2810": "Guidance",
    "2815": "Health services", "2820": "Psychological services", "2825": "Social work services",
    "2850": "Clubs and activities", "2855": "School sports", "5540": "Contract busing",
    "5581": "Busing from BOCES", "9010": "State retirement", "9060": "Health and dental insurance",
    "9760": "Tax anticipation notes", "9901": "Transfer to special aid", "9950": "Transfer to building projects",
}


def money(value: float, sign: bool = False) -> str:
    """Rounded for reading: $359.5 million, $82,895."""
    mark = "-" if value < 0 else "+" if sign and value > 0 else ""
    value = abs(value)
    if value >= 999_950:
        return f"{mark}${value / 1e6:,.1f} million"
    return f"{mark}${value:,.0f}"


def short(value: float, sign: bool = False) -> str:
    """For table cells: $359.5M."""
    return money(value, sign).replace(" million", "M")


def percent(new: float, old: float, sign: bool = True) -> str:
    if not old:
        return "new"
    change = (new / old - 1) * 100
    return f"{change:{'+' if sign else ''}.1f}%"


def moved(new: float, old: float) -> str:
    """'up $12.0 million (3.4%)', for use in a sentence."""
    if new == old:
        return "unchanged"
    return f"{'up' if new > old else 'down'} {money(abs(new - old))} ({abs(new / old - 1) * 100:.1f}%)"


def function_name(code: str, section: str) -> str:
    return FUNCTION_NAMES.get(code) or section.capitalize().replace("Boces", "BOCES")


def category(code: str) -> str:
    return next(name for prefix, name in SCHOOL_CATEGORIES if code.startswith(prefix))


def tax_bills(model: Model, pairs: list[tuple[str, str]], only: str | None = None) -> dict | None:
    """Rates for each pair of town and school district a reader can choose from, or one government's own tax."""
    bills = []
    for town, school in pairs:
        here, district = model.governments[town], model.governments[school]
        rows = model.bills(town, school)
        # Everyone in a town with no land outside its villages also pays village tax, which the state's table leaves out.
        if only != "school" and here.kind == "town" and town not in model.towns_with_land:
            continue
        names = {school: "Schools", town: KINDS[here.kind], model.county.id: "County"}
        wanted = {"school": school, "municipal": town}.get(only)
        rows = [t for t in rows if wanted in (None, t["government"])]
        if not rows or not all(t["rate"] for t in rows):
            continue
        base = base_name(here.title)
        year = rows[0]["year"]
        bills.append({"label": here.title if only else f"{here.title}, {district.title}", "town": base, "year": year,
                      "label_year": Period.ending(year, here.year_ends), "size": next(
                          (t["levy"] or 0 for t in model.bills(town, school) if t["government"] == school), 0),
                      "parts": [{"name": names[t["government"]], "rate": t["rate"], "levy": short(t["levy"]),
                                 "fact": f"levy|{town}|{t['government']}|{year}",
                                 "share_fact": f"share|{town}|{school}|{t['government']}|{year}",
                                 "moved": moved(t["levy"], t["before"]) if t["before"] else ""} for t in rows]})
    if not bills:
        return None
    newest = max(b["year"] for b in bills)
    bills = sorted((b for b in bills if b["year"] == newest), key=lambda b: -b["size"])
    if only == "municipal":
        bills = bills[:1]  # a government charges one rate, whichever school district the home is in
    first = [p["rate"] * HOME_VALUE / 1000 for p in bills[0]["parts"]]
    own, school = bills[0]["label_year"], Period.ending(newest, 6)
    for bill in bills:
        del bill["label_year"]
    return {"year": own.label, "dates": own.dates, "school_year": school.label, "school_dates": school.dates,
            "county_dates": Period.ending(newest, model.county.year_ends).dates, "bills": bills, "value": HOME_VALUE,
            "amounts": first, "total": sum(first), "has_town": any(p["name"] == "Town" for b in bills for p in b["parts"]),
            "data": json.dumps(bills)}


def history(model: Model, government: str) -> list[dict]:
    """One row for each year a government reported, for the tables and the chart."""
    return [{"year": s.period.end.year, "label": s.period.label, "dates": s.period.dates, "statement": s, "total_expenditures": s.spending,
             "total_revenues": s.revenue, "debt_outstanding": s.debt, "each": model.per_head(s),
             "enrollment": model.counts.get((government, "students, with charter schools", s.period.end.year)),
             "charter": model.counts.get((government, "charter students", s.period.end.year)),
             "population": model.counts.get((government, "residents", s.period.end.year))} for s in model.history(government)]


def line_chart(rows: list[dict], series: list[tuple[str, str]]) -> dict:
    """Coordinates for the template, in a 720 by 300 box."""
    left, right, top, bottom, width, height = 52, 12, 14, 28, 720, 300
    peak = max(r[key] for r in rows for key, _ in series)
    step = next(s for s in (0.2e6, 0.5e6, 1e6, 2e6, 5e6, 10e6, 20e6, 50e6, 100e6, 200e6, 500e6, 1e9) if peak / s <= 6)
    ceiling = step * (int(peak / step) + 1)
    first, last = rows[0]["year"], rows[-1]["year"]

    def x(year):
        return round(left + (year - first) / (last - first) * (width - left - right), 1)

    def y(value):
        return round(top + (1 - value / ceiling) * (height - top - bottom), 1)

    # Break the line where a year was never reported.
    runs = [[rows[0]]]
    for row in rows[1:]:
        if row["year"] - runs[-1][-1]["year"] > 1:
            runs.append([])
        runs[-1].append(row)

    return {
        "width": width, "height": height, "left": left, "right": width - right, "base": y(0), "top": top,
        "ticks": [{"y": y(i * step), "label": f"${i * step / 1e6:,g}M" if i else "$0"}
                  for i in range(int(ceiling / step) + 1)],
        "years": [{"x": x(r["year"]), "label": r["label"]} for r in rows if (last - r["year"]) % 2 == 0],
        "lines": [{"name": name, "last": (x(last), y(rows[-1][key])),
                   "runs": [[(x(r["year"]), y(r[key])) for r in run] for run in runs]} for key, name in series],
        "data": json.dumps([{"x": x(r["year"]), "year": r["label"],
                             "values": [[name, money(r[key]), y(r[key])] for key, name in series]} for r in rows]),
    }


def changes(rows: list[dict], count: int) -> dict:
    ranked = sorted(rows, key=lambda r: r["now"] - r["before"], reverse=True)
    return {
        "up": [r for r in ranked if r["now"] > r["before"]][:count],
        "down": [r for r in reversed(ranked) if r["now"] < r["before"]][:count],
    }


def with_bars(rows: list[dict]) -> list[dict]:
    peak = max(r["now"] for r in rows)
    return [{**r, "bar": max(r["now"], 0) / peak * 100} for r in rows]


def school_budget(root: Path, place: str, document: dict) -> dict:
    """The newest parsed budget, compared with the year before as printed in the same book."""
    frame = pl.read_csv(root / "budgets" / place / f"{document['budget_year']}.csv",
                        schema_overrides=CODES)
    now, before = frame.columns[5], frame.columns[6]
    lines = frame.rename({now: "now", before: "before"}).with_columns(
        pl.col("now", "before").fill_null(0)).to_dicts()
    sections: dict[str, dict] = {}
    for line in lines:
        code = line["function"]
        section = sections.setdefault(code, {
            "code": code, "name": function_name(code, line["section"]), "category": category(code),
            "now": 0, "before": 0, "lines": []})
        section["now"] += line["now"]
        section["before"] += line["before"]
        section["lines"].append(line)
    groups: dict[str, dict] = {}
    for section in sections.values():
        group = groups.setdefault(section["category"], {"name": section["category"], "now": 0, "before": 0, "sections": []})
        group["now"] += section["now"]
        group["before"] += section["before"]
        group["sections"].append(section)
    for group in groups.values():
        group["sections"].sort(key=lambda s: -s["now"])
    return {
        "year": now, "dates": Period.ending(int(now[:4]) + 1, 6).dates, "end": int(now[:4]) + 1, "before_year": before, "document": document,
        "total": sum(l["now"] for l in lines), "before_total": sum(l["before"] for l in lines),
        "groups": with_bars(sorted(groups.values(), key=lambda g: -g["now"])),
        "changes": changes(list(sections.values()), 6), "count": len(lines),
    }


def municipal_category(function: str, object_: str) -> str:
    """Benefits and transfers are their own groups wherever a book prints them, as in the comptroller's reports."""
    kind = object_.lstrip("0")[:1]  # the first digit of a state object code: 1 pay, 4 contracts, 8 benefits, 9 transfers
    if kind == "8" and not function.startswith(("97", "99")) or kind == "8" and function == "9999":
        return "Employee benefits"
    if kind == "9" and function == "9999":
        return "Transfers to other funds"
    return next(name for prefix, name in MUNICIPAL_CATEGORIES if function.startswith(prefix))


def municipal_budget(model: Model, root: Path, place: str, reports: list[dict]) -> dict | None:
    """The newest adopted budget that adds up: the general fund by department, and the other funds' totals."""
    periods = {model.budget_period(place, p.stem): p.stem for p in (root / "municipal" / place).glob("*.csv")}
    years = sorted(periods)
    if not years:
        return None

    def everything(year):
        return pl.read_csv(root / "municipal" / place / f"{periods[year]}.csv", schema_overrides={"fund": pl.String, "function": pl.String, "object": pl.String}).fill_null("")

    def spending(year):
        return everything(year).filter(pl.col("side") == "expense")

    year = years[-1]
    earlier = next((y for y in years if year.follows(y)), None)
    lines = spending(year)
    old = spending(earlier) if earlier else None
    general = pl.col("fund").is_in(GENERAL_FUNDS)

    def by_function(frame):
        sums = Counter()
        for r in frame.filter(general).iter_rows(named=True):
            sums[r["function"], municipal_category(r["function"], r["object"])] += r["amount"]
        return sums

    before = by_function(old) if old is not None else {}
    names = {}
    for frame in (old, lines):
        if frame is not None:
            names |= {r["function"]: r["department"] for r in frame.iter_rows(named=True) if r["department"]}
    groups: dict[str, dict] = {}
    now = by_function(lines)
    for code, name in sorted(set(now) | set(before)):
        group = groups.setdefault(name, {"name": name, "now": 0, "before": 0, "sections": []})
        rows = [r for r in lines.filter(general & (pl.col("function") == code)).to_dicts()
                if municipal_category(code, r["object"]) == name]
        title = names.get(code) or (rows[0]["description"] if len(rows) == 1 else "") or f"Function {code}"
        section = {"code": code, "name": title.capitalize() if title.isupper() else title,
                   "now": now.get((code, name), 0), "before": before.get((code, name), 0),
                   "lines": [r for r in rows if r["amount"]]}
        if section["now"] or section["before"]:
            group["now"] += section["now"]
            group["before"] += section["before"]
            group["sections"].append(section)
    ordered = sorted((g for g in groups.values() if g["sections"]), key=lambda g: -g["now"])
    for group in ordered:
        group["sections"].sort(key=lambda s: -s["now"])
    others = lines.filter(~general)["amount"].sum()
    files = {r["file"]: r for r in reports if r["place"] == place and r["verified"]}
    used = lines["file"].unique().to_list()
    return {"year": year.label, "dates": year.dates, "end": year.end.year, "before_year": earlier and earlier.label, "compare": old is not None,
            "total": sum(g["now"] for g in ordered), "before_total": sum(before.values()),
            "others": others, "groups": with_bars(ordered), "count": sum(len(s["lines"]) for g in ordered for s in g["sections"]),
            "revenue": budgeted_revenue(everything(year), everything(earlier) if earlier else None),
            "url": files[used[0]]["copy"], "source": files[used[0]]["source"]}


def revenue_group(line: dict) -> str | None:
    """The group a budget's revenue line belongs to, or None for a code this does not know."""
    code = next((c for c in (line["object"], line["function"]) if re.match(r"[1-9]\d{3}", c)), "")
    return (next((name for pattern, name in REVENUE_NAMES if pattern.search(line["description"])), None)
            or next((name for prefix, name in REVENUE_CODES if code.startswith(prefix)), None))


def _sources(now: list[tuple[str, str, float]], before: list[tuple[str, str, float]]) -> list[dict]:
    """Rows of (group, line, amount) for two years, as groups with their lines, the largest first."""
    sums = [defaultdict(float), defaultdict(float)]
    for year, rows in zip(sums, (now, before)):
        for group, line, amount in rows:
            year[group, line] += amount
    groups = {}
    for key in sorted(sums[0].keys() | sums[1].keys()):
        group = groups.setdefault(key[0], {"name": key[0], "now": 0, "before": 0, "lines": []})
        new, old = sums[0].get(key, 0), sums[1].get(key, 0)
        if new or old:
            group["now"] += new
            group["before"] += old
            group["lines"].append({"name": key[1], "now": new, "before": old})
    for group in groups.values():
        group["lines"].sort(key=lambda l: -l["now"])
    return with_bars(sorted((g for g in groups.values() if g["lines"]), key=lambda g: -g["now"]))


def budgeted_revenue(frame: pl.DataFrame, old: pl.DataFrame | None) -> dict | None:
    """Where a general fund budget's money comes from, when the lines read pay for all of its spending."""
    def rows(f):
        f = f.filter(pl.col("fund").is_in(GENERAL_FUNDS))
        out = [(revenue_group(r), r["description"], r["amount"])
               for r in f.filter(pl.col("side") == "revenue").to_dicts() if r["amount"]]
        spent = f.filter(pl.col("side") == "expense")["amount"].sum()
        balanced = abs(sum(r[2] for r in out) - spent) <= 2  # books round each line
        return out if out and balanced and all(r[0] for r in out) else None

    now = rows(frame)
    if now is None:
        return None
    before = rows(old) if old is not None else None
    return {"compare": before is not None, "groups": _sources(now, before or []), "total": sum(r[2] for r in now),
            "before_total": sum(r[2] for r in before or [])}


def actual_revenue(model: Model, government: str) -> dict | None:
    """The newest year of actual revenue by source, next to the year before. Borrowing and transfers in are not revenue."""
    now, *earlier = reversed(model.history(government))
    if not now.revenue:
        return None
    before = earlier[0] if earlier and earlier[0].revenue and comparable(now, earlier[0]) else None

    def rows(statement, flow="own"):
        return [("Property tax" if (l["category"], l["description"]) in PROPERTY_TAX else REVENUE_GROUPS.get(l["category"], ""),
                 l["description"], l["amount"])
                for l in (model.lines[statement.id] if statement else ()) if l["side"] == "revenue" and l["flow"] == flow]

    lines = rows(now)
    vague = sum(amount for _, name, amount in lines if name == "Miscellaneous Revenues")
    return {"year": now.period.label, "dates": now.period.dates, "compare": before is not None, "groups": _sources(lines, rows(before)),
            "before_year": before and before.period.label, "total": sum(r[2] for r in lines), "before_total": sum(r[2] for r in rows(before)),
            "tax": model.property_tax_percent(now), "vague": vague if vague > 0.05 * now.revenue else 0,
            "borrowed": sum(r[2] for r in rows(now, "borrowing"))}


def actual_spending(model: Model, government: str) -> dict:
    """The newest year of actual spending by category, next to the year before; transfers between funds are left out."""
    now, *earlier = reversed(model.history(government))
    before = earlier[0] if earlier and comparable(now, earlier[0]) else None

    def by_category(statement):
        sums = Counter()
        for line in model.lines[statement.id] if statement else ():
            if line["side"] == "spending" and line["flow"] == "own":
                sums[line["category"]] += line["amount"]
        return sums

    new, old = by_category(now), by_category(before)
    groups = [{"name": g.capitalize(), "now": new[g], "before": old[g]} for g in sorted(new.keys() | old.keys())]
    groups.sort(key=lambda g: -g["now"])
    return {"year": now.period.label, "dates": now.period.dates, "before_year": before and before.period.label, "groups": with_bars(groups), "compare": before is not None,
            "total": sum(g["now"] for g in groups), "before_total": sum(g["before"] for g in groups)}


def foundation_aid(aid: pl.DataFrame, beds: str) -> dict | None:
    row = aid.filter((pl.col("beds_code") == beds) & (pl.col("aid_category") == "Foundation Aid")).sort("school_year").tail(1)
    if row.is_empty():
        return None
    r = row.to_dicts()[0]
    return {"year": r["school_year"], "amount": r["amount"], "moved": moved(r["amount"], r["base_year_amount"])}


def account_spending(spending: pl.DataFrame, codes: pl.DataFrame, beds: str) -> dict | None:
    """The newest two years of a district's general fund, by state function code."""
    rows = spending.filter(pl.col("beds_code") == beds)
    if rows.is_empty():
        return None
    year = rows["year"].max()
    names = dict(codes.filter(pl.col("function").is_not_null()).select(
        pl.col("account").str.extract(r"^(AL?\d+)"), "function").rows()) | FUNCTIONS
    sums = dict(((code, y), v) for code, y, v in rows.group_by(
        pl.col("account").str.extract(r"^(AL?\d+)").alias("code"), "year").agg(pl.col("amount").sum()).rows())
    # Functions the state added after the first year of its dictionary on file.
    began = codes.group_by(pl.col("account").str.extract(r"^(AL?\d+)").alias("code")).agg(pl.col("first_year").min())
    first = began["first_year"].min()
    added = [{"name": names[code], "year": Period.ending(y, 6).label} for code, y in began.sort("code").rows()
             if y > first and any(c == code for c, _ in sums)]
    lines = [{"code": code, "name": names[code], "now": sums.get((code, year), 0), "before": sums.get((code, year - 1), 0)}
             for code in sorted({c for c, y in sums if y >= year - 1})]
    return {"year": Period.ending(year, 6).label, "dates": Period.ending(year, 6).dates, "before_year": Period.ending(year - 1, 6).label, "added": added, "lines": lines, "total": sum(r["now"] for r in lines), "before_total": sum(r["before"] for r in lines)}


def base_name(name: str) -> str:
    """'Village of Croton-On-Hudson' becomes 'Croton-on-Hudson'."""
    return re.sub(r"^(City|Town|Village|County) of ", "", name).replace("-On-", "-on-")


def menu(model: Model, districts: dict[str, list[str]]) -> list[dict]:
    """One entry for each municipality, holding its governments and its schools."""
    entries = []
    for m in model.municipalities.values():
        schools = dict.fromkeys(d for g in m.governments for d in districts[g])
        entries.append({"label": m.label, "slug": m.id,
                        "governments": [{"place": g, "label": f"{KINDS[model.governments[g].kind]} government"} for g in m.governments],
                        "schools": [{"place": d, "label": model.governments[d].title} for d in schools]})
    return sorted(entries, key=lambda e: e["label"])


def comparison(model: Model) -> list[dict]:
    """The latest reported spending, listed only with governments that do the same job."""
    listed = {}
    for m in model.municipalities.values():
        whole = model.together(m)
        if len(m.governments) > 1 and whole:  # one row, among the governments of the kind that spends the most
            largest = max(m.governments, key=lambda g: model.history(g)[-1].spending)
            listed |= {g: None for g in m.governments} | {largest: (m.id, f"{m.label} (town and village)", whole)}
    groups = []
    for kind, title, unit in COMPARED:
        rows = []
        for g in model.governments.values():
            if model.compare_group(g.id) != kind:
                continue
            row = listed.get(g.id, (g.id, g.title, model.history(g.id)[-1]))
            if row:
                rows.append({"place": row[0], "title": row[1], "dates": row[2].period.dates, "end": row[2].period.end.year,
                             "spending": row[2].spending, "each": model.per_head(row[2])})
        rows.sort(key=lambda r: -r["spending"])
        groups.append({"title": title, "rows": rows, "unit": unit})
    return groups


def build(data: Path, manifest: Path, out: Path, pdf_base: str | None = None) -> None:
    def table(name):
        return pl.read_csv(data / f"{name}.csv", schema_overrides=CODES, infer_schema_length=None)

    model = Model(data, data.parent / "reference")
    # The rows below are what the pages are made from, so they are published with them.
    aid = table("school_aid")
    spending, dictionary = (pl.read_csv(data / "accounts" / f"{n}.csv", schema_overrides=CODES) for n in ("spending", "codes"))
    places = {g.id: {"place": g.id, "title": g.title, "kind": g.kind, "base": base_name(g.title), **g.codes} for g in model.governments.values()}
    county = places[model.county.id]
    reports = {(r["place"], r["budget_year"]): r for r in json.loads((data / "budgets/report.json").read_text())}
    municipal = json.loads((data / "municipal/report.json").read_text())
    sources = json.loads((data / "sources.json").read_text())
    with manifest.open() as handle:
        documents = list(csv.DictReader(handle))

    # Which districts serve each municipality, largest share of the taxes or land first.
    districts = {g.id: model.linked("serves", object_=g.id) for g in model.governments.values() if g.kind in KINDS}

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(HERE / "static", out / "static")
    model.export(out / "data")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True,
                             trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    env.filters.update(money=money, short=short, uncap=lambda t: t[:1].lower() + t[1:],
                       dollars=lambda v: "not reported" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}")
    entries = menu(model, districts)
    listed = {s["place"] for e in entries for s in e["schools"]}
    others = [{"place": p["place"], "label": p["title"]} for p in places.values()
              if p["kind"] == "school" and p["place"] not in listed]
    histories = {slug_: history(model, slug_) for slug_ in places}
    most = Counter(rows[-1]["year"] for rows in histories.values()).most_common(1)[0][0]
    env.globals.update(census=model.census, percent=percent, moved=moved, fetched=max(s["fetched"] for s in sources.values()),
                       menu=entries, others=others, url=lambda slug_: "index.html" if slug_ == county["place"] else f"{slug_}.html")

    pages = {}
    for slug_, place in places.items():
        is_school = place["kind"] == "school"
        if is_school:
            serves = sorted((m for m, ds in districts.items() if slug_ in ds), key=lambda m: places[m]["base"])
            pairs = [(m, slug_) for m in serves if places[m]["tax_swis_prefix"]]
        else:
            serves = []
            pairs = [(slug_, d) for d in districts.get(slug_, [])] if place["tax_swis_prefix"] else []
        docs = []
        for doc in sorted((d for d in documents if d["place"] == slug_), key=lambda d: d["budget_year"], reverse=True):
            name = Path(doc["path"]).name
            if pdf_base:
                link = pdf_base + name
            else:
                (out / "documents").mkdir(exist_ok=True)
                shutil.copy(manifest.parent / doc["path"], out / "documents" / name)
                link = f"documents/{name}"
            docs.append({**doc, **reports[slug_, doc["budget_year"]], "url": link})
        read = [d for d in docs if d["verified"]]
        years = histories[slug_]
        shared = any(slug_ in m.governments and len(m.governments) > 1 for m in model.municipalities.values())
        towns = [] if shared else model.linked("lies in", slug_)
        page = {
            "slug": slug_, "key": slug_, "title": place["title"], "place": place, "is_school": is_school, "is_special": model.compare_group(slug_) == "special",
            "is_county": place is county, "towns": [places[t] for t in towns],
            "entries": [e["label"] for e in entries
                        if slug_ in [x["place"] for x in e["governments"] + e["schools"]]],
            "overviews": [e for e in entries if slug_ in [x["place"] for x in e["governments"] + e["schools"]]],
            "tax": tax_bills(model, pairs, "school" if is_school else "municipal"), "documents": docs,
            "budget": school_budget(data, slug_, read[0]) if read and is_school else None,
            "adopted": None if is_school else municipal_budget(model, data, slug_, municipal),
            "actual": actual_spending(model, slug_), "revenue": actual_revenue(model, slug_),
            "accounts": account_spending(spending, dictionary, place["beds_code"]) if place["beds_code"] else None,
            "history": years, "first": years[0], "last": years[-1],
            "chart": line_chart(years, [("total_expenditures", "Spending"), ("total_revenues", "Revenue")]),
            "aid": foundation_aid(aid, place["beds_code"]) if place["beds_code"] else None,
            "late": years[-1]["year"] < most,
            "comparison": comparison(model) if place is county else None,
        }
        pages[slug_] = page
        (out / env.globals["url"](slug_)).write_text(env.get_template("place.html").render(page=page))

    for entry in entries:
        if entry["slug"] in places:
            raise ValueError(f"{entry['slug']} names both an overview and a place")
        own = [x["place"] for x in entry["governments"]]
        schools = [x["place"] for x in entry["schools"]]
        towns = [t["place"] for g in own for t in pages[g]["towns"]]
        pairs = [(g, d) for g in own if places[g]["tax_swis_prefix"] for d in districts[g]]
        rows = [{"place": places[p], "last": pages[p]["last"],
                 "property_tax": model.property_tax_percent(model.history(p)[-1])}
                for p in [*own, *towns, *schools, county["place"]]]
        page = {"slug": entry["slug"], "title": entry["label"], "entries": [entry["label"]], "overviews": [entry],
                "is_school": False, "is_special": False, "is_county": False, "tax": tax_bills(model, pairs), "rows": rows}
        (out / env.globals["url"](entry["slug"])).write_text(env.get_template("overview.html").render(page=page))
