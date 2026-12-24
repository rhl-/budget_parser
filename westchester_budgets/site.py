"""Build the website as plain files from the data directory."""
from __future__ import annotations

import csv
import json
import re
import shutil
from collections import Counter
from pathlib import Path

import jinja2
import polars as pl

from .municipal_pdf import GENERAL_FUNDS
from .places import slug

HERE = Path(__file__).parent
CODES = {c: pl.String for c in ("account", "muni_code", "beds_code", "tax_school_code", "tax_swis_prefix",
                                "swis_code", "school_code", "function", "object")}
KINDS = {"city": "City", "town": "Town", "village": "Village"}
# Codes that cover several lines with names of their own.
FUNCTIONS = {"A1710": "Administration", "A9785": "Installment Purchase Debt", "A9788": "Leases",
             "A9901": "Transfers to Other Funds", "A9950": "Transfers to Capital Funds"}
# A town and village that cover the same ground share one entry in the menu.
SHARED = ("harrison", "mount-kisco", "scarsdale")
# Everyone here also lives in a village, whose tax is missing from the state's rate table.
NO_TAX_ESTIMATE = {"town-of-harrison", "town-of-mount-kisco", "town-of-pelham", "town-of-rye", "town-of-scarsdale"}
# Villages that lie in a second town besides the one in their state code.
ALSO_IN = {"village-of-briarcliff-manor": "town-of-mount-pleasant", "village-of-mamaroneck": "town-of-rye"}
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


def tax_bills(levies: pl.DataFrame, pairs: list[tuple[dict, dict]], only: str | None = None) -> dict | None:
    """Rates for each pair of town and school district a reader can choose from, or one government's own tax."""
    bills = []
    for town, school in pairs:
        rows = levies.filter(
            pl.col("swis_code").str.starts_with(town["tax_swis_prefix"])
            & (pl.col("school_code") == school["tax_school_code"])
            & (pl.col("rate_basis") == "Full Value")
        ).sort("fiscal_year_ending").tail(2).to_dicts()
        keys = (("school", "Schools"), ("municipal", KINDS[town["kind"]]), ("county", "County"))
        if only:
            keys = tuple(k for k in keys if k[0] == only)
        if (town["place"] in NO_TAX_ESTIMATE and only != "school") or not rows or not all(rows[-1][f"{k}_rate"] for k, _ in keys):
            continue
        now = rows[-1]
        before = next((r for r in rows if r["fiscal_year_ending"] == now["fiscal_year_ending"] - 1), None)
        parts = []
        for key, name in keys:
            levy, old = now[f"{key}_levy"], before and before[f"{key}_levy"]
            parts.append({"name": name, "rate": now[f"{key}_rate"], "levy": short(levy),
                          "fact": f"levy|{town['place']}|{school['place'] if key == 'school' else key}|{now['fiscal_year_ending']}",
                          "moved": moved(levy, old) if old else ""})
        bills.append({"label": town["name"] if only else f"{town['name']}, {school['title']}", "town": town["base"],
                      "year": now["fiscal_year_ending"], "size": now["school_levy"], "parts": parts})
    if not bills:
        return None
    newest = max(b["year"] for b in bills)
    bills = sorted((b for b in bills if b["year"] == newest), key=lambda b: -b["size"])
    if only == "municipal":
        bills = bills[:1]  # a government charges one rate, whichever school district the home is in
    first = [p["rate"] * HOME_VALUE / 1000 for p in bills[0]["parts"]]
    return {"year": newest, "school_year": year_label(newest, True), "bills": bills, "value": HOME_VALUE, "amounts": first, "total": sum(first),
            "has_town": any(p["name"] == "Town" for b in bills for p in b["parts"]), "data": json.dumps(bills)}


def history(filings: pl.DataFrame, code: str) -> list[dict]:
    return (
        filings.filter((pl.col("muni_code") == code) & pl.col("filed")).sort("year")
        .select("year", "total_revenues", "total_expenditures", "debt_outstanding", "enrollment", "population")
        .to_dicts()
    )


def line_chart(rows: list[dict], series: list[tuple[str, str]], school: bool = False) -> dict:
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
        "years": [{"x": x(r["year"]), "label": year_label(r["year"], school)} for r in rows if (last - r["year"]) % 2 == 0],
        "lines": [{"name": name, "last": (x(last), y(rows[-1][key])),
                   "runs": [[(x(r["year"]), y(r[key])) for r in run] for run in runs]} for key, name in series],
        "data": json.dumps([{"x": x(r["year"]), "year": year_label(r["year"], school),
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
        "year": now, "before_year": before, "document": document,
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


def table_kind(place: dict) -> str:
    """The state gives special districts no code in its general fund files. They live on tuition, not property tax."""
    return "special" if place["kind"] == "school" and not place["beds_code"] else place["kind"]


def year_label(year: int, school: bool) -> str:
    """A school year is written 2024-25, so that it cannot be taken for the calendar year or the next budget."""
    return f"{year - 1}-{year % 100:02}" if school else str(year)


def municipal_budget(root: Path, place: str, reports: list[dict]) -> dict | None:
    """The newest adopted budget that adds up: the general fund by department, and the other funds' totals."""
    years = sorted(p.stem for p in (root / "municipal" / place).glob("*.csv"))
    if not years:
        return None

    def spending(year):
        frame = pl.read_csv(root / "municipal" / place / f"{year}.csv", schema_overrides={"fund": pl.String, "function": pl.String, "object": pl.String})
        return frame.filter(pl.col("side") == "expense").fill_null("")

    year = years[-1]
    earlier = f"{int(year[:4]) - 1}" + (f"-{int(year[-2:]) - 1:02}" if "-" in year else "")
    lines = spending(year)
    old = spending(earlier) if earlier in years else None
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
    return {"year": year, "before_year": earlier, "compare": old is not None,
            "total": sum(g["now"] for g in ordered), "before_total": sum(before.values()),
            "others": others, "groups": with_bars(ordered), "count": sum(len(s["lines"]) for g in ordered for s in g["sections"]),
            "url": files[used[0]]["copy"], "source": files[used[0]]["source"]}


def actual_spending(finances: pl.DataFrame, code: str, school: bool) -> dict:
    """Latest year of comptroller spending by group; transfers between funds are left out."""
    rows = finances.filter((pl.col("muni_code") == code) & (pl.col("side") == "expenditures")
                           & (pl.col("group") != "Other Uses"))
    year = rows["year"].max()
    sums = {(g, y): a for g, y, a in rows.group_by("group", "year").agg(pl.col("amount").sum()).iter_rows()}
    compare = any(y == year - 1 for _, y in sums)
    names = {g for g, y in sums if y in (year, year - 1)}
    groups = [{"name": g.capitalize(), "now": sums.get((g, year), 0), "before": sums.get((g, year - 1), 0)} for g in names]
    groups.sort(key=lambda g: -g["now"])
    return {"year": year_label(year, school), "before_year": year_label(year - 1, school), "groups": with_bars(groups),
            "compare": compare, "total": sum(g["now"] for g in groups), "before_total": sum(g["before"] for g in groups)}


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
    lines = [{"code": code, "name": names[code], "now": sums.get((code, year), 0), "before": sums.get((code, year - 1), 0)}
             for code in sorted({c for c, y in sums if y >= year - 1})]
    return {"year": year, "lines": lines, "total": sum(r["now"] for r in lines), "before_total": sum(r["before"] for r in lines)}


def base_name(name: str) -> str:
    """'Village of Croton-On-Hudson' becomes 'Croton-on-Hudson'."""
    return re.sub(r"^(City|Town|Village|County) of ", "", name).replace("-On-", "-on-")


def district_title(name: str) -> str:
    name = name.replace("Union Free School District Of The ", "")
    return re.sub(r"( Union Free| Central| City)? School District$", "", name).replace("-On-", "-on-") + " schools"


def menu(places: dict, districts: dict[str, list[str]]) -> list[dict]:
    """One entry for each municipality, holding its governments and its schools."""
    entries: dict[str, dict] = {}
    names = Counter(p["base"] for p in places.values() if p["kind"] in KINDS)
    for place in places.values():
        if place["kind"] not in KINDS:
            continue
        shared = slug(place["base"]) in SHARED
        label = place["base"]
        if names[label] > 1 and not shared:
            label += f" ({place['kind']})"
        entry = entries.setdefault(label, {"label": label, "slug": slug(label), "governments": [], "schools": []})
        entry["governments"].append({"place": place["place"], "label": f"{KINDS[place['kind']]} government"})
        for school in districts[place["place"]]:
            if school not in [s["place"] for s in entry["schools"]]:
                entry["schools"].append({"place": school, "label": places[school]["title"]})
    return sorted(entries.values(), key=lambda e: e["label"])


def comparison(places: dict, histories: dict[str, list[dict]]) -> list[dict]:
    """Every place's latest reported spending, grouped by kind."""
    # A town and village that share their ground and residents are one row, filed under the larger spender.
    joined, skip = {}, set()
    for base in SHARED:
        pair = [f"town-of-{base}", f"village-of-{base}"]
        last = [histories[p][-1] for p in pair]
        if last[0]["year"] == last[1]["year"] and last[0]["population"] == last[1]["population"]:
            large, small = sorted(pair, key=lambda p: -histories[p][-1]["total_expenditures"])
            joined[large] = sum(r["total_expenditures"] for r in last)
            skip.add(small)
    groups = []
    for kind, title, unit in (("city", "Cities", "population"), ("town", "Towns", "population"),
                              ("village", "Villages", "population"), ("school", "School districts", "enrollment"),
                              ("special", "Special school districts", "enrollment")):
        rows = []
        for place in places.values():
            if table_kind(place) == kind and histories[place["place"]] and place["place"] not in skip:
                last = histories[place["place"]][-1]
                spent = joined.get(place["place"], last["total_expenditures"])
                rows.append({"place": place["place"] if place["place"] not in joined else slug(place["base"]),
                             "title": place["title"] if place["place"] not in joined else f"{place['base']} (town and village)",
                             "year": year_label(last["year"], place["kind"] == "school"), "end": last["year"], "spending": spent,
                             "each": spent / last[unit] if last[unit] else None})
        rows.sort(key=lambda r: -r["spending"])
        groups.append({"title": title, "rows": rows, "unit": "student" if unit == "enrollment" else "resident",
                       "newest": max(r["year"] for r in rows)})
    return groups


def build(data: Path, manifest: Path, out: Path, pdf_base: str | None = None) -> None:
    def table(name):
        return pl.read_csv(data / f"{name}.csv", schema_overrides=CODES, infer_schema_length=None)

    filings, finances, levies, aid, villages = (
        table(n) for n in ("filings", "finances", "tax_levies", "school_aid", "village_districts"))
    spending, dictionary = (pl.read_csv(data / "accounts" / f"{n}.csv", schema_overrides=CODES) for n in ("spending", "codes"))
    places = {}
    for row in table("places").iter_rows(named=True):
        title = district_title(row["name"]) if row["kind"] == "school" else row["name"].replace("-On-", "-on-")
        places[row["place"]] = {**row, "title": title, "base": base_name(row["name"])}
    county = next(p for p in places.values() if p["kind"] == "county")
    county["title"] = "Westchester County"
    reports = {(r["place"], r["budget_year"]): r for r in json.loads((data / "budgets/report.json").read_text())}
    municipal = json.loads((data / "municipal/report.json").read_text())
    sources = json.loads((data / "sources.json").read_text())
    with manifest.open() as handle:
        documents = list(csv.DictReader(handle))

    # Which districts serve each municipality, largest share of the taxes or land first.
    by_code = {p["tax_school_code"]: slug_ for slug_, p in places.items() if p["tax_school_code"]}
    newest = levies.filter(pl.col("fiscal_year_ending") == pl.col("fiscal_year_ending").max()).sort("school_levy", descending=True)
    districts = {}
    for slug_, place in places.items():
        if place["kind"] in ("city", "town"):
            codes = newest.filter(pl.col("swis_code").str.starts_with(place["tax_swis_prefix"]))["school_code"]
            districts[slug_] = [by_code[c] for c in codes if c in by_code]
        elif place["kind"] == "village":
            districts[slug_] = villages.filter(pl.col("village") == slug_)["district"].to_list()
    towns_by_code = {p["muni_code"][4:7]: slug_ for slug_, p in places.items() if p["kind"] == "town"}

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(HERE / "static", out / "static")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True,
                             trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    env.filters.update(money=money, short=short, uncap=lambda t: t[:1].lower() + t[1:],
                       dollars=lambda v: "not reported" if v is None else f"{'-' if v < 0 else ''}${abs(v):,.0f}")
    entries = menu(places, districts)
    listed = {s["place"] for e in entries for s in e["schools"]}
    others = [{"place": p["place"], "label": p["title"]} for p in places.values()
              if p["kind"] == "school" and p["place"] not in listed]
    histories = {slug_: history(filings, p["muni_code"]) for slug_, p in places.items()}
    env.globals.update(yr=year_label, percent=percent, moved=moved, fetched=max(s["fetched"] for s in sources.values()),
                       menu=entries, others=others, url=lambda slug_: "index.html" if slug_ == county["place"] else f"{slug_}.html")

    pages = {}
    for slug_, place in places.items():
        is_school = place["kind"] == "school"
        if is_school:
            serves = sorted((m for m, ds in districts.items() if slug_ in ds), key=lambda m: places[m]["base"])
            pairs = [(places[m], place) for m in serves if places[m]["tax_swis_prefix"]]
        else:
            serves = []
            pairs = [(place, places[d]) for d in districts.get(slug_, [])] if place["tax_swis_prefix"] else []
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
        towns = []
        if place["kind"] == "village" and slug(place["base"]) not in SHARED:
            towns = [towns_by_code[place["muni_code"][4:7]]] + ([ALSO_IN[slug_]] if slug_ in ALSO_IN else [])
        page = {
            "slug": slug_, "key": slug_, "title": place["title"], "place": place, "is_school": is_school, "is_special": table_kind(place) == "special",
            "is_county": place is county, "towns": [places[t] for t in towns],
            "entries": [e["label"] for e in entries
                        if slug_ in [x["place"] for x in e["governments"] + e["schools"]]],
            "overviews": [e for e in entries if slug_ in [x["place"] for x in e["governments"] + e["schools"]]],
            "tax": tax_bills(levies, pairs, "school" if is_school else "municipal"), "documents": docs,
            "budget": school_budget(data, slug_, read[0]) if read and is_school else None,
            "adopted": None if is_school else municipal_budget(data, slug_, municipal),
            "actual": actual_spending(finances, place["muni_code"], is_school),
            "accounts": account_spending(spending, dictionary, place["beds_code"]) if place["beds_code"] else None,
            "history": years, "first": years[0], "last": years[-1],
            "chart": line_chart(years, [("total_expenditures", "Spending"), ("total_revenues", "Revenue")], is_school),
            "aid": foundation_aid(aid, place["beds_code"]) if place["beds_code"] else None,
            "late": years[-1]["year"] < comptroller_year(filings),
            "comparison": comparison(places, histories) if place is county else None,
        }
        pages[slug_] = page
        (out / env.globals["url"](slug_)).write_text(env.get_template("place.html").render(page=page))

    for entry in entries:
        if entry["slug"] in places:
            raise ValueError(f"{entry['slug']} names both an overview and a place")
        own = [x["place"] for x in entry["governments"]]
        schools = [x["place"] for x in entry["schools"]]
        towns = [t["place"] for g in own for t in pages[g]["towns"]]
        pairs = [(places[g], places[d]) for g in own if places[g]["tax_swis_prefix"] for d in districts[g]]
        rows = [{"place": places[p], "budget": pages[p]["budget"] or pages[p]["adopted"], "last": pages[p]["last"]}
                for p in [*own, *towns, *schools, county["place"]]]
        page = {"slug": entry["slug"], "title": entry["label"], "entries": [entry["label"]], "overviews": [entry],
                "is_school": False, "is_special": False, "is_county": False, "tax": tax_bills(levies, pairs), "rows": rows}
        (out / env.globals["url"](entry["slug"])).write_text(env.get_template("overview.html").render(page=page))


def comptroller_year(filings: pl.DataFrame) -> int:
    """The newest year that most places have reported."""
    filed = filings.filter(pl.col("filed")).group_by("year").len()
    return filed.filter(pl.col("len") > filings["muni_code"].n_unique() / 2)["year"].max()
