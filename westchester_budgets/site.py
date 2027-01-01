"""Build the website as plain files from the data directory."""
from __future__ import annotations

import csv
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import jinja2
import polars as pl

from . import crosscheck, prices
from .cites import SOURCES
from .holdings import Holdings
from .model import PROPERTY_TAX, Model, Period, same_kind
from .trends import Trends
from .words import listing, money, moved, percent, short
from .municipal_pdf import general_fund
from .places import slug
from .school_books import year_columns
from .overspending import OVER, Overspending
from .rollover import AID_SURGE, Rollover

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
# The comptroller's groups, in the words the school budgets use.
SCHOOL_NAMES = {"General Government": "Administration and buildings", "Transportation": "Busing", "Debt Service": "Debt payments"}
PASSED_ON = "County Distribution of Sales Tax"

# First match wins, by the start of the state function code.
SCHOOL_CATEGORIES = (
    ("2110", "Classroom teaching"),
    ("2250", "Special education"),
    ("2", "Other instruction and student services"),
    ("1", "Administration, buildings and security"),
    ("5", "Busing"),
    ("90", "Employee benefits"),
    ("97", "Debt payments"),
    ("9900", "Debt payments and transfers"),  # a book that gives only one total for all of these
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
                 (re.compile(r"^(SALES TAX|HOTEL OCC)", re.I), "Sales and use taxes"),
                 (re.compile(r"\bREC(REATION)? FEES\b|\bSPECIALTY CAMPS\b|\bPERMIT FEES\b", re.I), "Fees and charges"),
                 (re.compile(r"^INTERFUND TRANSFER", re.I), "Transfers from other funds"))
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
        if only is None and here.kind == "town" and town not in model.towns_with_land:
            continue
        names = {school: "Schools", town: KINDS[here.kind], model.county.id: "County"}
        wanted = {"school": school, "municipal": town}.get(only)
        rows = [t for t in rows if wanted in (None, t["government"])]
        if not rows or not all(t["rate"] for t in rows):
            continue
        year = rows[0]["year"]
        # A district can cover part of a town, and a town can have several districts.
        name = re.sub(" schools$", "", district.title)
        area = here.title if only == "municipal" or len(model.linked("serves", object_=town)) == 1 else f"{here.title} part of the {name} school district"
        outside = model.villages(town) if town in model.towns_with_land else []
        home = here.title + (f", outside its village{'s' if len(outside) > 1 else ''}" if outside else "")
        if len(pairs) > 1:
            home += f"{' and' if outside else ','} in the {name} school district,"
        elif outside:
            home += ","
        bills.append({"label": here.title if only else f"{here.title}, {district.title}", "area": area, "home": home, "year": year,
                      "label_year": Period.ending(year, here.year_ends), "size": next(
                          (t["levy"] or 0 for t in model.bills(town, school) if t["government"] == school), 0),
                      "parts": [{"name": names[t["government"]], "rate": t["rate"], "levy": short(t["levy"]),
                                 "fact": f"levy|{town}|{t['government']}|{year}",
                                 "share_fact": f"share|{town}|{school}|{t['government']}|{year}",
                                 "moved": f"{moved(t['levy'], t['before'])} from {Period.ending(year - 1, model.governments[t['government']].year_ends).fy}"
                                 if t["before"] else ""} for t in rows]})
    if not bills:
        return None
    newest = max(b["year"] for b in bills)
    bills = sorted((b for b in bills if b["year"] == newest), key=lambda b: -b["size"])
    if only == "municipal":
        bills = bills[:1]  # a government charges one rate, whichever school district the home is in
    first = [p["rate"] * HOME_VALUE / 1000 for p in bills[0]["parts"]]
    villages = sorted({base_name(model.governments[v].title) for town, _ in pairs for v in model.villages(town)})
    all_villages = only == "municipal" and any(model.governments[town].kind == "town" and town not in model.towns_with_land for town, _ in pairs)
    own, school = bills[0]["label_year"], Period.ending(newest, 6)
    for bill in bills:
        del bill["label_year"]
    return {"year": own.label, "dates": own.dates, "school_year": school.label, "school_dates": school.dates,
            "county_dates": Period.ending(newest, model.county.year_ends).dates, "bills": bills, "value": HOME_VALUE,
            "amounts": first, "total": sum(first), "outside": listing(villages, "or") if only != "school" and not all_villages else "", "all_villages": all_villages,
            "data": json.dumps(bills)}


def history(model: Model, government: str) -> list[dict]:
    """One row for each year a government reported, for the tables and the chart."""
    return [{"year": s.period.end.year, "label": s.period.label, "dates": s.period.dates, "statement": s, "total_expenditures": s.spending,
             "total_revenues": s.revenue, "debt_outstanding": s.debt, "each": model.per_head(s),
             "enrollment": model.counts.get((government, "students, with charter schools", s.period.end.year)),
             "charter": model.counts.get((government, "charter students", s.period.end.year)),
             "population": model.counts.get((government, "residents", s.period.end.year))} for s in model.history(government)]


def since(rows: list[dict]) -> list[dict]:
    """What the history section says for each year a reader can start from, the earliest first."""
    last = rows[-1]
    return [{"end": r["year"], "year": r["statement"].period.fy, "dates": r["dates"], "spent": money(r["total_expenditures"]),
             "moved": moved(last["total_expenditures"], r["total_expenditures"]), "debt": money(r["debt_outstanding"]) if r["debt_outstanding"] is not None else "not reported",
             "students": f"{r['enrollment']:,}" if r["enrollment"] else "not reported", "each": f"${r['each'].value:,.0f}" if r["each"] else "no figure"}
            for r in rows[:-1]]


def unreported(rows: list[dict]) -> str:
    """The years missing between a government's first and last reports: 'FY2016 to FY2018'."""
    gaps = [(a["statement"].period, b["statement"].period) for a, b in zip(rows, rows[1:]) if b["year"] - a["year"] > 1]
    spans = [(Period.ending(a.end.year + 1, a.end.month).fy, Period.ending(b.end.year - 1, b.end.month).fy) for a, b in gaps]
    return listing([a if a == b else f"{a} to {b}" for a, b in spans], "or")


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
        "years": [{"x": x(r["year"]), "label": f"FY{r['label']}"} for r in rows if (last - r["year"]) % 2 == 0],
        "lines": [{"name": name, "last": (x(last), y(rows[-1][key])),
                   "runs": [[(x(r["year"]), y(r[key])) for r in run] for run in runs]} for key, name in series],
        "data": json.dumps([{"x": x(r["year"]), "year": f"FY{r['label']}",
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


def school_budget(root: Path, place: str, documents: list[dict]) -> dict:
    """The newest parsed budget. Each book prints a year or two before beside its own, and older books add the years before that."""
    books = [pl.read_csv(root / "budgets" / place / f"{d['budget_year']}.csv", schema_overrides={**CODES, "code": pl.String}, infer_schema_length=None) for d in documents]
    now = books[0].columns[5]
    amounts = {}  # year: amount by function; a year is taken from the newest book that prints it
    for book in books:
        for column in year_columns(book.columns):
            if column not in amounts:
                amounts[column] = dict(book.group_by("function").agg(pl.col(column).fill_null(0).sum()).rows())
    past = sorted((y for y in amounts if y < now), reverse=True)
    titles = {code: section for book in reversed(books) for code, section in book.select("function", "section").rows()}
    lines = defaultdict(list)
    for line in books[0].rename({now: "now", past[0]: "before"}).with_columns(pl.col("now", "before").fill_null(0)).to_dicts():
        lines[line["function"]].append(line)
    sections = []
    for code, title in titles.items():
        older = [amounts[y].get(code, 0) for y in past]
        sections.append({"code": code, "name": function_name(code, title), "category": category(code),
                         "now": amounts[now].get(code, 0), "past": older, "before": older[0], "lines": lines[code]})
    groups: dict[str, dict] = {}
    for section in sections:
        group = groups.setdefault(section["category"], {"name": section["category"], "now": 0, "past": [0] * len(past), "sections": []})
        group["now"] += section["now"]
        group["past"] = [a + b for a, b in zip(group["past"], section["past"])]
        if section["lines"]:
            group["sections"].append(section)
    for group in groups.values():
        group["before"] = group["past"][0]
        group["sections"].sort(key=lambda s: -s["now"])
    totals = [sum(amounts[y].values()) for y in (now, *past)]
    period, *earlier = (Period.ending(int(y[:4]) + 1, 6) for y in (now, *past))
    return {
        **_compared(period, earlier), "document": documents[0], "total": totals[0], "past_total": totals[1:], "before_total": totals[1],
        "groups": with_bars(sorted(groups.values(), key=lambda g: -g["now"])), "sections": sections,
        "changes": changes(sections, 6), "count": len(books[0]), "coded": books[0]["object"].fill_null("").ne("").mean() > 0.5,
    }


def municipal_category(function: str, object_: str, group: str | None = None) -> str:
    """Benefits and transfers are their own groups wherever a book prints them, as in the comptroller's reports."""
    if group:  # the county's book has its own codes, so its reader says what each line is for
        return group
    kind = object_.lstrip("0")[:1]  # the first digit of a state object code: 1 pay, 4 contracts, 8 benefits, 9 transfers
    if kind == "8" and not function.startswith(("97", "99")) or kind == "8" and function == "9999":
        return "Employee benefits"
    if kind == "9" and function == "9999":
        return "Transfers to other funds"
    return next(name for prefix, name in MUNICIPAL_CATEGORIES if function.startswith(prefix))


def line_checks(data: Path, place: str, is_school: bool) -> list[dict]:
    """For each budget year, newest first, how many lines a second printed figure confirms. A budget read since the last check is left out."""
    folder = data / ("budgets" if is_school else "municipal") / place
    with (data / "checks/books.csv").open() as handle:
        rows = [{**r, **{k: int(r[k]) for k in ("lines", "row", "next", "confirmed", "differs")}} for r in csv.DictReader(handle) if r["place"] == place]
    out = []
    for r in sorted(rows, key=lambda r: r["budget_year"], reverse=True):
        path = folder / f"{r['budget_year']}.csv"
        if path.exists():
            with path.open() as handle:
                if crosscheck.with_money(list(csv.DictReader(handle)), r["budget_year"] if is_school else "amount") == r["lines"]:
                    out.append(r)
    return out


def municipal_budget(model: Model, root: Path, place: str, reports: list[dict]) -> dict | None:
    """The newest adopted budget that adds up: the general fund by department, and the other funds' totals."""
    periods = {model.budget_period(place, p.stem): p.stem for p in (root / "municipal" / place).glob("*.csv")}
    if not periods:
        return None
    period, *earlier = sorted(periods, reverse=True)
    earlier = [p for p in earlier if p.end.month == period.end.month]
    books = [pl.read_csv(root / "municipal" / place / f"{periods[p]}.csv", schema_overrides={"fund": pl.String, "function": pl.String, "object": pl.String}).fill_null("")
             for p in (period, *earlier)]
    # Larchmont's older books call the general fund A, its newer ones A1.
    books = [b.with_columns(general=pl.col("fund") == general_fund(b["fund"])) for b in books]
    general = pl.col("general")
    spending = [b.filter(pl.col("side") == "expense") for b in books]
    lines = spending[0]
    sums = []
    for frame in spending:
        year = Counter()
        for r in frame.filter(general).iter_rows(named=True):
            year[r["function"], municipal_category(r["function"], r["object"], r.get("group"))] += r["amount"]
        sums.append(year)
    names = {}
    for frame in reversed(spending):
        names |= {r["function"]: r["department"] for r in frame.iter_rows(named=True) if r["department"]}
    groups: dict[str, dict] = {}
    for code, name in sorted(set().union(*sums)):
        amounts = [year.get((code, name), 0) for year in sums]
        if not any(amounts):
            continue
        group = groups.setdefault(name, {"name": name, "now": 0, "past": [0] * len(earlier), "sections": []})
        group["now"] += amounts[0]
        group["past"] = [a + b for a, b in zip(group["past"], amounts[1:])]
        rows = [r for r in lines.filter(general & (pl.col("function") == code)).to_dicts()
                if municipal_category(code, r["object"], r.get("group")) == name and r["amount"]]
        if rows:
            # A book does not name every code. Its largest line then says what it is for.
            largest = max(rows, key=lambda r: r["amount"])["description"] or f"Function {code}"
            title = names.get(code) or (largest if len(rows) == 1 else f"{largest.capitalize() if largest.isupper() else largest}, and other lines")
            group["sections"].append({"code": code, "name": title.capitalize() if title.isupper() else title, "now": amounts[0], "lines": rows})
    ordered = sorted(groups.values(), key=lambda g: -g["now"])
    for group in ordered:
        group["before"] = group["past"][0] if earlier else 0
        group["sections"].sort(key=lambda s: -s["now"])
    totals = [sum(year.values()) for year in sums]
    read = [r for r in reports if r["place"] == place and r["verified"]]
    files = {f: {**r, **copy} for r in read for f, copy in r.get("parts", {}).items()} | {r["file"]: r for r in read}
    # Some places post a budget as several files, one for each fund. The one with the most general fund spending comes first.
    used = sorted(books[0]["file"].unique().to_list(), key=lambda f: (-lines.filter(general & (pl.col("file") == f)).height, f))
    if len(used) > 1:
        for line in (x for g in ordered for s in g["sections"] for x in s["lines"]):
            line["url"] = files[line["file"]]["copy"]
    return {**_compared(period, earlier), "total": totals[0], "past_total": totals[1:], "before_total": totals[1] if earlier else 0,
            "others": lines.filter(~general)["amount"].sum(), "groups": with_bars(ordered),
            "count": sum(len(s["lines"]) for g in ordered for s in g["sections"]),
            "revenue": budgeted_revenue(books[0], list(zip(earlier, books[1:])), period),
            "notes": list(dict.fromkeys(n for f in used for n in files[f]["notes"])), "url": files[used[0]]["copy"], "source": files[used[0]]["source"],
            "stage": files[used[0]].get("stage", "adopted"), "detail": files[used[0]].get("detail", ""), "parts": [files[f]["copy"] for f in used[1:]]}


def disagreeing(documents: list[dict]) -> list[dict]:
    """The budgets on a page whose books print figures that do not agree, the newest first."""
    found = [{"year": d["budget_year"], "url": d.get("copy", d.get("url")), "notes": d["book_errors"]} for d in documents if d["verified"] and d.get("book_errors")]
    return sorted(found, key=lambda d: d["year"], reverse=True)


def revenue_group(line: dict) -> str | None:
    """The group a budget's revenue line belongs to, or None for a code this does not know."""
    if line.get("group"):
        return line["group"]
    # Some software puts a 4 before the state's revenue code: 41120 is 1120, sales tax.
    code = next((c for c in (re.sub(r"^4(?=\d{4}$)", "", line["object"]), line["function"]) if re.match(r"[1-9]\d{3}", c)), "")
    return (next((name for pattern, name in REVENUE_NAMES if pattern.search(line["description"])), None)
            or next((name for prefix, name in REVENUE_CODES if code.startswith(prefix)), None))


def _compared(period: Period, earlier: list[Period]) -> dict:
    """The year a table shows and every earlier year a reader can compare it with, the newest first."""
    past = [{"label": p.label, "dates": p.dates, "end": p.end.year} for p in earlier]
    return {"year": period.label, "dates": period.dates, "end": period.end.year, "past": past, "compare": bool(past),
            "before_year": past[0]["label"] if past else None, "year_before": Period.ending(period.end.year - 1, period.end.month).label}


def _groups(years: list[list[tuple]]) -> dict:
    """Rows of (group, line, amount) for the year shown and each earlier year, as groups with their lines, the largest first.

    A line that only an earlier year has is kept, because a reader can choose that year.
    """
    def row(name, amounts):
        return {"name": name, "now": amounts[0], "past": amounts[1:], "before": amounts[1] if len(amounts) > 1 else 0}

    sums = defaultdict(lambda: [0.0] * len(years))
    for i, rows in enumerate(years):
        for group, line, amount in rows:
            sums[group, line][i] += amount
    lines = defaultdict(list)
    for (group, line), amounts in sorted(sums.items()):
        if any(amounts):
            lines[group].append(row(line, amounts))

    def added(rows):
        return [sum(r["now"] for r in rows)] + [sum(r["past"][i] for r in rows) for i in range(len(years) - 1)]

    groups = [{**row(name, added(rows)), "lines": sorted(rows, key=lambda r: -r["now"])} for name, rows in lines.items()]
    total = row("Total", added(groups))
    return {"groups": with_bars(sorted(groups, key=lambda g: (-g["now"], -max(g["past"], default=0)))),
            "total": total["now"], "past_total": total["past"], "before_total": total["before"]}


def budgeted_revenue(frame: pl.DataFrame, earlier: list[tuple[Period, pl.DataFrame]] = (), period: Period | None = None) -> dict | None:
    """Where a general fund budget's money comes from, when the lines read pay for all of its spending."""
    def rows(f):
        f = f.filter(pl.col("fund") == general_fund(f["fund"]))
        out = [(revenue_group(r), r["description"], r["amount"])
               for r in f.filter(pl.col("side") == "revenue").to_dicts() if r["amount"]]
        spent = f.filter(pl.col("side") == "expense")["amount"].sum()
        balanced = abs(sum(r[2] for r in out) - spent) <= 2  # books round each line
        return out if out and balanced and all(r[0] for r in out) else None

    now = rows(frame)
    if now is None:
        return None
    past = [(p, r) for p, f in earlier if (r := rows(f)) is not None]
    return _groups([now, *(r for _, r in past)]) | (_compared(period, [p for p, _ in past]) if period else {})


def actual_revenue(model: Model, government: str) -> dict | None:
    """The newest year of actual revenue by source, and the years before. Borrowing and transfers in are not revenue."""
    now, *earlier = reversed(model.history(government))
    if not now.revenue:
        return None
    earlier = [s for s in earlier if s.revenue and same_kind(now, s)]

    misfiled = next((note for (g, _, figure), note in model.issues.items() if (g, figure) == (government, "income tax")), "")

    def group(line):
        if (line["category"], line["description"]) in PROPERTY_TAX:
            return "Property tax"
        if line["description"] == "City Income Tax" and not misfiled:
            return "City income tax"
        name = REVENUE_GROUPS.get(line["category"], "")
        return "Tuition and other charges" if name == "Fees and charges" and model.compare_group(government) == "special" else name

    def rows(statement, flow="own"):
        return [(group(l),
                 l["description"], l["amount"])
                for l in model.lines[statement.id] if l["side"] == "revenue" and l["flow"] == flow]

    def whole(statement):
        """Every source, and whatever part of the reported total the state's file does not list."""
        listed = rows(statement)
        missing = statement.revenue - sum(r[2] for r in listed)
        return listed + ([("Not listed by source", "Rest of the reported total", missing)] if abs(missing) > 2 else [])

    vague = sum(amount for _, name, amount in rows(now) if name == "Miscellaneous Revenues")
    found = _groups([whole(s) for s in (now, *earlier)])
    for g in found["groups"]:
        if g["name"] == OTHER_REVENUE and vague > g["now"] / 2:
            g["name"] = "Miscellaneous and other"
    return {**_compared(now.period, [s.period for s in earlier]), **found, "misfiled": misfiled,
            "tax": model.property_tax_percent(now), "vague": vague if vague > 0.05 * now.revenue else 0,
            "borrowed": sum(r[2] for r in rows(now, "borrowing"))}


def actual_spending(model: Model, government: str) -> dict:
    """The newest year of actual spending by category, and the years before; transfers between funds are left out."""
    now, *earlier = reversed(model.history(government))
    earlier = [s for s in earlier if same_kind(now, s)]

    names = SCHOOL_NAMES if model.governments[government].kind == "school" else {}

    def rows(statement):
        return [(names.get(l["category"], l["category"].capitalize()), l["description"], l["amount"]) for l in model.lines[statement.id]
                if l["side"] == "spending" and l["flow"] == "own"]

    passed_on = sum(amount for _, name, amount in rows(now) if name == PASSED_ON)
    return {**_compared(now.period, [s.period for s in earlier]), **_groups([rows(s) for s in (now, *earlier)]), "passed_on": passed_on}


def foundation_aid(aid: pl.DataFrame, beds: str) -> dict | None:
    row = aid.filter((pl.col("beds_code") == beds) & (pl.col("aid_category") == "Foundation Aid")).sort("school_year").tail(1)
    if row.is_empty():
        return None
    r = row.to_dicts()[0]
    before = Period.ending(int(r["school_year"][:4]), 6)
    return {"year": r["school_year"], "amount": r["amount"], "moved": f"{moved(r['amount'], r['base_year_amount'])} from {before.fy}"}


def account_spending(spending: pl.DataFrame, codes: pl.DataFrame, beds: str) -> dict | None:
    """Every year of a district's general fund, by state function code."""
    rows = spending.filter(pl.col("beds_code") == beds)
    if rows.is_empty():
        return None
    year = rows["year"].max()
    # A function with no name of its own in the dictionary goes by the description of its account.
    names = dict(codes.select(pl.col("account").str.extract(r"^(AL?\d+)"), pl.col("description").str.split(" - ").list.last()).rows())
    names |= dict(codes.filter(pl.col("function").is_not_null()).select(
        pl.col("account").str.extract(r"^(AL?\d+)"), "function").rows()) | FUNCTIONS
    names = {code: re.sub(r"\bELL\b", "English language learners", re.sub(r" \(ELL\)", "", name)) for code, name in names.items()}
    sums = dict(((code, y), v) for code, y, v in rows.group_by(
        pl.col("account").str.extract(r"^(AL?\d+)").alias("code"), "year").agg(pl.col("amount").sum()).rows())
    # Functions the state added after the first year of its dictionary on file.
    began = codes.group_by(pl.col("account").str.extract(r"^(AL?\d+)").alias("code")).agg(pl.col("first_year").min())
    first = began["first_year"].min()
    added = [{"name": names[code], "year": Period.ending(y, 6).label} for code, y in began.sort("code").rows()
             if y > first and any(c == code for c, _ in sums)]
    years = sorted({y for _, y in sums}, reverse=True)
    amounts = {code: [sums.get((code, y), 0) for y in years] for code in sorted({c for c, _ in sums})}
    lines = [{"code": code, "name": names[code], "now": a[0], "past": a[1:], "before": a[1] if a[1:] else 0} for code, a in amounts.items()]
    totals = [sum(a[i] for a in amounts.values()) for i in range(len(years))]
    now, *earlier = (Period.ending(y, 6) for y in years)
    return {**_compared(now, earlier), "added": added, "lines": lines, "total": totals[0], "past_total": totals[1:],
            "before_total": totals[1] if earlier else 0}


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
                             "spending": row[2].spending, "each": model.per_head(row[2]), "year": row[2].period.fy})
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
        documents = [*csv.DictReader(handle), *(r for r in reports.values() if "url" in r)]

    # Which districts serve each municipality, largest share of the taxes or land first.
    districts = {g.id: model.linked("serves", object_=g.id) for g in model.governments.values() if g.kind in KINDS}

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(HERE / "static", out / "static")
    model.export(out / "data")
    shutil.copy(data / "checks/books.csv", out / "data/line_checks.csv")
    shutil.copy(data / "checks/differences.csv", out / "data/line_differences.csv")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True,
                             trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    env.filters.update(money=money, short=short, fy=lambda label: f"FY{label}", sections=lambda rows: [[r["name"], round(r["now"]), [round(p) for p in r["past"]]] for r in rows],
                       whole=lambda amounts: json.dumps([round(a) for a in amounts]), rise=lambda v: f"{round(v, 1) + 0:+.1f}%", about=lambda v: f"{'-' if v < 0 else ''}${abs(v) / 1e6:,.1f}M", uncap=lambda t: t[:1].lower() + t[1:], capitalize_first=lambda t: t[:1].upper() + t[1:],
                       dollars=lambda v: "not reported" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}")
    entries = menu(model, districts)
    listed = {s["place"] for e in entries for s in e["schools"]}
    others = [{"place": p["place"], "label": p["title"]} for p in places.values()
              if p["kind"] == "school" and p["place"] not in listed]
    histories = {slug_: history(model, slug_) for slug_ in places}
    most = Counter(rows[-1]["year"] for rows in histories.values()).most_common(1)[0][0]
    env.globals.update(census=model.census, percent=percent, moved=moved, sources=SOURCES, most=most,
                       fetched=f"{date.fromisoformat(max(s['fetched'] for s in sources.values())):%B %-d, %Y}",
                       menu=entries, others=others, url=lambda slug_: "index.html" if slug_ == county["place"] else f"{slug_}.html")

    holdings = Holdings(data, model)
    trends = Trends(data, model, prices.load(data / "prices.csv"))
    rollover = Rollover(data, data.parent / "reference", prices.load(data / "prices.csv"))
    rollover.export(out / "data" / "rollover.csv")
    overspending = Overspending(data, model)
    overspending.export(out / "data" / "overspending.csv")
    books = {(r["place"], r["budget_year"]): r["copy"] for r in municipal if r["verified"]}
    env.globals["over_limit"] = OVER
    env.globals["rollover_test"] = {"stated": rollover.stated_test(), "spending": rollover.spending_test(), "surge": f"{Period.ending(min(AID_SURGE), 6).fy} to {Period.ending(max(AID_SURGE), 6).fy}", "municipal": rollover.municipal_test()}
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
            name = Path(doc.get("path", "")).name
            if "url" in doc:  # posted by the district, not kept in this repository
                link = doc["url"]
            elif pdf_base:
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
            "charges_none": not model.governments[slug_].levies_property_tax,
            "overviews": [e for e in entries if slug_ in [x["place"] for x in e["governments"] + e["schools"]]],
            "tax": tax_bills(model, pairs, "school" if is_school else "municipal"), "documents": docs,
            "budget": school_budget(data, slug_, read) if read and is_school else None,
            "adopted": None if is_school else municipal_budget(model, data, slug_, municipal),
            "book_errors": disagreeing(docs if is_school else [r for r in municipal if r["place"] == slug_]),
            "actual": actual_spending(model, slug_), "revenue": actual_revenue(model, slug_),
            "holdings": holdings.table(slug_, docs) if is_school else None, "checks": line_checks(data, slug_, is_school),
            "category_notes": [note for (g, _, figure), note in model.issues.items() if (g, figure) == (slug_, "categories")],
            "accounts": account_spending(spending, dictionary, place["beds_code"]) if place["beds_code"] else None,
            "school_taxes": [places[d] for d in districts.get(slug_, [])], "since": since(years),
            "whole_bill": [e for e in entries if slug_ in [x["place"] for x in e["governments"] + e["schools"]]
                           and any(places[x["place"]]["kind"] == "city" or x["place"] in model.towns_with_land for x in e["governments"])], "unreported": unreported(years),
            "history": years, "first": years[0], "last": years[-1],
            "chart": line_chart(years, [("total_expenditures", "Spending"), ("total_revenues", "Revenue")]),
            "aid": foundation_aid(aid, place["beds_code"]) if place["beds_code"] else None,
            "late": years[-1]["year"] < most,
            "comparison": comparison(model) if place is county else None,
        }
        page["rollover"] = (rollover.school_page if is_school else rollover.municipal_page)(slug_)
        page["trends"] = (trends.school if is_school else trends.municipality)(slug_, page["actual"], page["revenue"])
        page["over"] = overspending.page(slug_)
        if not page["over"]["why"]:
            links = books | {(slug_, d["budget_year"]): d["url"] for d in docs}
            page["over"]["links"] = [(y, links[slug_, y]) for y in page["over"]["books"]]
        page["overs"] = overspending.everyone() if place is county else None
        pages[slug_] = page
        (out / env.globals["url"](slug_)).write_text(env.get_template("place.html").render(page=page))

    for entry in entries:
        if entry["slug"] in places:
            raise ValueError(f"{entry['slug']} names both an overview and a place")
        own = [x["place"] for x in entry["governments"]]
        schools = [x["place"] for x in entry["schools"]]
        towns = [t["place"] for g in own for t in pages[g]["towns"]]
        pairs = [(g, d) for g in own if places[g]["tax_swis_prefix"] for d in districts[g]]
        villages = sorted({v for g in own for v in model.villages(g)})
        partly = any(len(model.linked("lies in", v)) > 1 for v in villages)
        kinds = [KINDS[places[g]["kind"]] for g in own]
        groups = [(" and ".join(kinds).lower().capitalize(), own),
                  ("Town (each home is in one)" if len(towns) > 1 else "Town", towns),
                  (f"Village{'s' if len(villages) > 1 else ''} in this town{', or partly in it' if partly else ''} (homes there also pay village tax)", villages),
                  ("Schools (each home is in one district)" if len(schools) > 1 else "Schools", schools), ("County", [county["place"]])]
        rows = [(name, [{"place": places[p], "last": pages[p]["last"], "property_tax": model.property_tax_percent(model.history(p)[-1])} for p in members])
                for name, members in groups if members]
        page = {"slug": entry["slug"], "title": entry["label"], "entries": [entry["label"]], "overviews": [entry], "school_taxes": [places[d] for d in schools], "charges_none": False, "choices": len(towns) > 1 or len(schools) > 1 or bool(villages),
                "place": places[own[0]],                 "is_school": False, "is_special": False, "is_county": False, "tax": tax_bills(model, pairs), "groups": rows,
                "trends": trends.overview(entry["label"], [(g, own[0]) for g in [*schools, *own, county["place"]]])}
        (out / env.globals["url"](entry["slug"])).write_text(env.get_template("overview.html").render(page=page))
