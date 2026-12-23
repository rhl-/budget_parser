"""Build the website as plain files from the data directory."""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import jinja2
import polars as pl

HERE = Path(__file__).parent
CODES = {c: pl.String for c in ("muni_code", "beds_code", "tax_school_code", "tax_swis_prefix",
                                "swis_code", "school_code", "function", "object")}
# Places whose pages have been reviewed: each municipality with its main school district.
PUBLISHED = {
    "city-of-new-rochelle": {"title": "City of New Rochelle", "short": "City", "district": "new-rochelle-city-school-district"},
    "new-rochelle-city-school-district": {"title": "New Rochelle schools", "short": "School district", "town": "city-of-new-rochelle"},
}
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


def tax_bill(levies: pl.DataFrame, town: dict, school: dict) -> dict:
    rows = levies.filter(
        pl.col("swis_code").str.starts_with(town["tax_swis_prefix"])
        & (pl.col("school_code") == school["tax_school_code"])
        & (pl.col("rate_basis") == "Full Value")
    ).sort("fiscal_year_ending").tail(2).to_dicts()
    before, now = rows
    if now["fiscal_year_ending"] - before["fiscal_year_ending"] != 1:
        raise ValueError(f"{town['place']}: tax years are not consecutive")
    parts = [
        {"name": name, "rate": now[f"{key}_rate"], "levy": now[f"{key}_levy"],
         "moved": moved(now[f"{key}_levy"], before[f"{key}_levy"]),
         "amount": now[f"{key}_rate"] * HOME_VALUE / 1000}
        for key, name in (("school", "Schools"), ("municipal", town["kind"].capitalize()), ("county", "County"))
    ]
    total = sum(p["amount"] for p in parts)
    for p in parts:
        p["share"] = p["amount"] / total * 100
    return {"year": now["fiscal_year_ending"], "parts": parts, "total": total, "value": HOME_VALUE}


def history(filings: pl.DataFrame, code: str) -> list[dict]:
    return (
        filings.filter((pl.col("muni_code") == code) & pl.col("filed")).sort("year")
        .select("year", "total_revenues", "total_expenditures", "debt_outstanding", "enrollment", "population")
        .to_dicts()
    )


def line_chart(rows: list[dict], series: list[tuple[str, str]]) -> dict:
    """Coordinates for the template, in a 720 by 300 box."""
    left, right, top, bottom, width, height = 52, 12, 14, 28, 720, 300
    peak = max(r[key] for r in rows for key, _ in series)
    step = next(s for s in (10e6, 20e6, 25e6, 50e6, 100e6, 250e6, 500e6, 1e9) if peak / s <= 6)
    ceiling = step * (int(peak / step) + 1)
    first, last = rows[0]["year"], rows[-1]["year"]

    def x(year):
        return round(left + (year - first) / (last - first) * (width - left - right), 1)

    def y(value):
        return round(top + (1 - value / ceiling) * (height - top - bottom), 1)

    return {
        "width": width, "height": height, "left": left, "right": width - right, "base": y(0), "top": top,
        "ticks": [{"y": y(i * step), "label": f"${i * step / 1e6:,.0f}M" if i else "$0"}
                  for i in range(int(ceiling / step) + 1)],
        "years": [{"x": x(r["year"]), "label": r["year"]} for r in rows if (last - r["year"]) % 2 == 0],
        "lines": [{"name": name, "points": [(x(r["year"]), y(r[key])) for r in rows]} for key, name in series],
        "data": json.dumps([{"x": x(r["year"]), "year": r["year"],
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


def actual_spending(finances: pl.DataFrame, code: str) -> dict:
    """Latest year of comptroller spending by group; transfers between funds are left out."""
    rows = finances.filter((pl.col("muni_code") == code) & (pl.col("side") == "expenditures")
                           & (pl.col("group") != "Other Uses"))
    year = rows["year"].max()
    sums = {(g, y): a for g, y, a in rows.group_by("group", "year").agg(pl.col("amount").sum()).iter_rows()}
    names = {g for g, y in sums if y in (year, year - 1)}
    groups = [{"name": g.capitalize(), "now": sums.get((g, year), 0), "before": sums.get((g, year - 1), 0)} for g in names]
    groups.sort(key=lambda g: -g["now"])
    return {"year": str(year), "before_year": str(year - 1), "groups": with_bars(groups),
            "total": sum(g["now"] for g in groups), "before_total": sum(g["before"] for g in groups)}


def foundation_aid(aid: pl.DataFrame, beds: str) -> dict | None:
    row = aid.filter((pl.col("beds_code") == beds) & (pl.col("aid_category") == "Foundation Aid")).sort("school_year").tail(1)
    if row.is_empty():
        return None
    r = row.to_dicts()[0]
    return {"year": r["school_year"], "amount": r["amount"], "moved": moved(r["amount"], r["base_year_amount"])}


def build(data: Path, manifest: Path, out: Path, pdf_base: str | None = None) -> None:
    def table(name):
        return pl.read_csv(data / f"{name}.csv", schema_overrides=CODES, infer_schema_length=None)

    places = {r["place"]: r for r in table("places").iter_rows(named=True)}
    filings, finances, levies, aid = (table(n) for n in ("filings", "finances", "tax_levies", "school_aid"))
    reports = {(r["place"], r["budget_year"]): r for r in json.loads((data / "budgets/report.json").read_text())}
    sources = json.loads((data / "sources.json").read_text())
    fetched = max(s["fetched"] for s in sources.values())
    with manifest.open() as handle:
        documents = list(csv.DictReader(handle))

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(HERE / "static", out / "static")
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True,
                             trim_blocks=True, lstrip_blocks=True, undefined=jinja2.StrictUndefined)
    env.filters.update(money=money, short=short, uncap=lambda t: t[:1].lower() + t[1:], dollars=lambda v: f"{'-' if v < 0 else ''}${abs(v):,.0f}")
    env.globals.update(percent=percent, moved=moved, fetched=fetched)

    pages = []
    for slug, info in PUBLISHED.items():
        place = places[slug]
        is_school = place["kind"] == "school"
        school = place if is_school else places[info["district"]]
        town = places[info["town"]] if is_school else place
        other = info["town"] if is_school else info["district"]
        docs = []
        for doc in sorted((d for d in documents if d["place"] == slug), key=lambda d: d["budget_year"], reverse=True):
            name = Path(doc["path"]).name
            if pdf_base:
                url = pdf_base + name
            else:
                (out / "documents").mkdir(exist_ok=True)
                shutil.copy(manifest.parent / doc["path"], out / "documents" / name)
                url = f"documents/{name}"
            docs.append({**doc, **reports[slug, doc["budget_year"]], "url": url})
        read = [d for d in docs if d["verified"]]
        years = history(filings, place["muni_code"])
        page = {
            "slug": slug, "title": info["title"], "place": place, "is_school": is_school,
            "other": {"slug": other, "title": PUBLISHED[other]["title"]},
            "tax": tax_bill(levies, town, school), "town": town,
            "documents": docs, "budget": school_budget(data, slug, read[0]) if read else None,
            "actual": None if read else actual_spending(finances, place["muni_code"]),
            "history": years, "first": years[0], "last": years[-1],
            "chart": line_chart(years, [("total_expenditures", "Spending"), ("total_revenues", "Revenue")]),
            "aid": foundation_aid(aid, place["beds_code"]) if is_school else None,
        }
        spending = page["budget"] or page["actual"]
        page["summary"] = (
            f"{'Budget' if page['budget'] else 'Actual spending'} for {spending['year']}: "
            f"{money(spending['total'])}, {moved(spending['total'], spending['before_total'])} from {spending['before_year']}."
        )
        (out / f"{slug}.html").write_text(env.get_template("place.html").render(page=page))
        pages.append(page)
    (out / "index.html").write_text(env.get_template("index.html").render(pages=pages, total=len(places)))
