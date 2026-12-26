"""One model of who spends what, for whom and when, built from the source tables.

Governments and the municipalities people live in are separate things, joined by links: a town and a
village can govern the same ground, and a village can lie in two towns. A statement is one set of
figures for one government, exact dates, one basis (actual or adopted) and one scope of funds.
Whether two figures may be compared or added is decided here, from those facts, and nowhere else.
"""
from __future__ import annotations

import calendar
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .municipal_pdf import general_fund
from .places import slug
from .school_books import year_columns

GOVERNS = {"city": "City", "town": "Town", "village": "Village"}
# How the comptroller's groups that sit outside its printed totals move money.
FLOWS = {"Other Uses": "transfer out", "Other Sources": "transfer in", "Proceeds of Debt": "borrowing"}


@dataclass(frozen=True, order=True)
class Period:
    start: date
    end: date

    @classmethod
    def ending(cls, year: int, month: int) -> Period:
        end = date(year, month, calendar.monthrange(year, month)[1])
        start = date(year - (month < 12), month % 12 + 1, 1)
        return cls(start, end)

    @property
    def label(self) -> str:
        return str(self.end.year) if self.start.year == self.end.year else f"{self.start.year}-{self.end.year % 100:02}"

    @property
    def fy(self) -> str:
        return f"FY{self.label}"

    @property
    def dates(self) -> str:
        """The months covered, for a reader: 'June 2024 to May 2025'."""
        return f"{self.start:%B}{'' if self.start.year == self.end.year else f' {self.start.year}'} to {self.end:%B %Y}"

    def follows(self, other: Period) -> bool:
        return other.end + timedelta(days=1) == self.start


@dataclass(frozen=True)
class Government:
    id: str
    name: str
    title: str
    kind: str
    year_ends: int  # the month its newest fiscal year ends in
    levies_property_tax: bool
    codes: dict = field(compare=False)


PROPERTY_TAX = {("Real Property Taxes and Assessments", "Real Property Taxes"), ("Other Real Property Tax Items", "Star Payments")}


@dataclass(frozen=True)
class Municipality:
    """Somewhere people say they live. Usually one government runs it, sometimes a town and a village both do."""
    id: str
    label: str
    governments: tuple[str, ...]


@dataclass(frozen=True)
class Link:
    subject: str
    relation: str  # governs, lies in, serves
    object: str
    share: float | None
    source: str


@dataclass(frozen=True)
class Statement:
    government: str
    period: Period
    basis: str  # actual or adopted, or what a budget not adopted yet calls itself: proposed, tentative or preliminary
    funds: str  # all, general or other
    source: str
    spending: float
    revenue: float | None = None
    debt: float | None = None

    @property
    def id(self) -> str:
        return "|".join((self.government, self.period.end.isoformat(), self.basis, self.funds, self.source))


@dataclass(frozen=True)
class Refusal:
    """Why two figures cannot be put together."""
    reason: str

    def __bool__(self) -> bool:
        return False


@dataclass(frozen=True)
class Rate:
    value: float
    count: int
    unit: str


def same_kind(now: Statement, before: Statement) -> Refusal | bool:
    """Whether two years of one government measure the same thing, however far apart they are."""
    if now.basis != before.basis:
        return Refusal(f"{now.basis} and {before.basis} figures")
    if now.funds != before.funds:
        return Refusal(f"{now.funds} funds and {before.funds} funds")
    if now.period.end.month != before.period.end.month:
        return Refusal("fiscal years that end in different months")
    return True


def comparable(now: Statement, before: Statement) -> Refusal | bool:
    """Whether the change between two statements is a change from one year to the next."""
    same = same_kind(now, before)
    if not same:
        return same
    if not now.period.follows(before.period):
        return Refusal("not one year after the other")
    return True


def _out_of_line(levy: float, around: list[float | None]) -> bool:
    return len(around) == 2 and all(around) and max(around) < 1.35 * min(around) and not 0.5 * min(around) < levy < 1.5 * max(around)


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _number(text: str) -> float | None:
    return float(text) if text else None


def _title(name: str, kind: str) -> str:
    name = name.replace("-On-", "-on-")
    if kind == "county":
        return re.sub(r"^County of (.*)$", r"\1 County", name)
    if kind != "school":
        return name
    name = name.replace("Union Free School District Of The ", "")
    return re.sub(r"( Union Free| Central| City)? School District$", "", name) + " schools"


class Model:
    def __init__(self, data: Path, reference: Path):
        self.data = data
        self.governments: dict[str, Government] = {}
        self.municipalities: dict[str, Municipality] = {}
        self.links: list[Link] = []
        self.counts: dict[tuple[str, str, int], int] = {}
        self.statements: list[Statement] = []
        self.lines: dict[str, list[dict]] = defaultdict(list)
        self.taxes: list[dict] = []
        self.raised: dict[tuple[str, str], dict[int, float]] = defaultdict(dict)  # (who gets the tax, where): amount by year
        self.issues = {(r["government"], int(r["year"]), r["figure"]): r["note"]
                       for r in read_csv(reference / "known_issues.csv")}
        places = read_csv(data / "places.csv")
        self.by_muni = {p["muni_code"]: p["place"] for p in places}
        self._read_governments(places)
        self._read_counts()
        self._link(places, reference)
        self._read_actual()
        self._read_adopted()
        self._read_taxes(places)

    # Reading the source tables

    def _read_governments(self, places):
        self.filings = [r | {"government": self.by_muni[r["muni_code"]]} for r in read_csv(self.data / "filings.csv")]
        ends = {}
        for r in sorted(self.filings, key=lambda r: r["year"]):
            ends[r["government"]] = int(r["fiscal_year_end"][5:7])
        self.finances = read_csv(self.data / "finances.csv")
        taxed = {self.by_muni[r["muni_code"]] for r in self.finances if r["category"] == "Real Property Taxes" and float(r["amount"])}
        for p in places:
            codes = {k: p[k] or None for k in ("muni_code", "beds_code", "tax_school_code", "tax_swis_prefix")}
            self.governments[p["place"]] = Government(
                p["place"], p["name"], _title(p["name"], p["kind"]), p["kind"], ends[p["place"]], p["place"] in taxed, codes)
        self.county = next(g for g in self.governments.values() if g.kind == "county")

    def _read_counts(self):
        for r in self.filings:
            for column, measure in (("population", "residents"), ("enrollment", "students, with charter schools")):
                if r["filed"] == "true" and r[column]:
                    self.counts[r["government"], measure, int(r["year"])] = int(r[column])
        for r in read_csv(self.data / "enrollment.csv"):
            for column, measure in (("k12", "students"), ("high_school", "high school students"),
                                    ("prekindergarten", "preschool students")):
                key = r["district"], measure if r["kind"] == "district" else "charter " + measure, int(r["year"])
                self.counts[key] = self.counts.get(key, 0) + int(r[column])

    def _link(self, places, reference):
        by_code = {p["muni_code"][4:7]: p["place"] for p in places if p["kind"] == "town"}
        self.towns_with_land = {r["town"] for r in read_csv(self.data / "towns.csv") if r["land_outside_villages"] == "true"}
        people = {g: n for (g, measure, _), n in sorted(self.counts.items(), key=lambda i: i[0][2]) if measure == "residents"}
        bases = {g.id: re.sub(r"^(City|Town|Village|County) of ", "", g.title) for g in self.governments.values() if g.kind in GOVERNS}
        villages = [p for p in places if p["kind"] == "village"]
        same = {}  # villages that cover the whole of the town they lie in
        for p in villages:
            town = by_code[p["muni_code"][4:7]]
            self.links.append(Link(p["place"], "lies in", town, None, "State Comptroller municipal code"))
            if bases[town] == bases[p["place"]] and people[town] == people[p["place"]]:
                same[p["place"]] = town
        self.links += [Link(r["village"], "lies in", r["town"], None, r["note"]) for r in read_csv(reference / "village_towns.csv")]
        names = Counter(bases.values())
        grouped = defaultdict(list)
        for g in (g for g in self.governments.values() if g.kind in GOVERNS):
            label = bases[g.id]
            if names[label] > 1 and g.id not in same and g.id not in same.values():
                label += f" ({g.kind})"
            grouped[label].append(g.id)
        for label, ids in sorted(grouped.items()):
            self.municipalities[slug(label)] = Municipality(slug(label), label, tuple(ids))
            self.links += [Link(g, "governs", slug(label), None, "State Comptroller list of governments") for g in ids]

        levies = read_csv(self.data / "tax_levies.csv")
        last = max(r["fiscal_year_ending"] for r in levies)
        schools = {p["tax_school_code"]: p["place"] for p in places if p["tax_school_code"]}
        towns = {p["tax_swis_prefix"]: p["place"] for p in places if p["tax_swis_prefix"]}
        served = defaultdict(list)
        for r in sorted((r for r in levies if r["fiscal_year_ending"] == last), key=lambda r: -float(r["school_levy"] or 0)):
            if r["school_code"] in schools:
                served[towns[r["swis_code"][:4]]].append((schools[r["school_code"]], None, "State tax table"))
        for r in read_csv(self.data / "village_districts.csv"):
            served[r["village"]].append((r["district"], float(r["share"]), "County boundary maps"))
        for g, districts in served.items():
            self.links += [Link(d, "serves", g, share, source) for d, share, source in dict.fromkeys(districts)]

    def _add(self, statement: Statement, lines: list[dict]):
        self.statements.append(statement)
        self.lines[statement.id] = lines

    def _read_actual(self):
        lines = defaultdict(list)
        for r in self.finances:
            lines[self.by_muni[r["muni_code"]], int(r["year"])].append({
                "side": r["side"].removesuffix("s").replace("expenditure", "spending"), "flow": FLOWS.get(r["group"], "own"),
                "category": r["group"], "code": "", "description": r["category"], "amount": float(r["amount"]), "page": None})
        for r in self.filings:
            if r["filed"] == "true":
                if r["months"] not in ("12", ""):  # older reports do not say
                    raise ValueError(f"{r['government']} {r['year']}: a report for {r['months']} months")
                period = Period.ending(int(r["fiscal_year_end"][:4]), int(r["fiscal_year_end"][5:7]))
                self._add(Statement(r["government"], period, "actual", "all", "State Comptroller", _number(r["total_expenditures"]),
                                    _number(r["total_revenues"]), _number(r["debt_outstanding"])), lines[r["government"], int(r["year"])])
        schools = {g.codes["beds_code"]: g.id for g in self.governments.values() if g.codes["beds_code"]}
        coded = defaultdict(list)
        for r in read_csv(self.data / "accounts/spending.csv"):
            coded[schools[r["beds_code"]], int(r["year"])].append({
                "side": "spending", "flow": "own", "category": "", "code": r["account"], "description": "",
                "amount": float(r["amount"]), "page": None})
        for (school, year), rows in coded.items():
            self._add(Statement(school, Period.ending(year, 6), "actual", "general", "State Education Department",
                                sum(r["amount"] for r in rows)), rows)

    def budget_period(self, government: str, label: str) -> Period:
        """The dates a budget covers. '2027' and '2026-27' are the same year for a village whose year ends in May."""
        year = int(label[:4]) + 1 if "-" in label else int(label)
        return Period.ending(year, self.governments[government].year_ends)

    def _read_adopted(self):
        books = {f: r for r in json.loads((self.data / "municipal/report.json").read_text()) for f in (*r.get("parts", {}), r["file"])}
        for path in sorted((self.data / "municipal").glob("*/*.csv")):
            place, period = path.parent.name, self.budget_period(path.parent.name, path.stem)
            by_funds = defaultdict(list)
            book = read_csv(path)
            general = general_fund(r["fund"] for r in book)
            for r in book:
                by_funds["general" if r["fund"] == general else "other"].append({
                    "side": "spending" if r["side"] == "expense" else "revenue", "flow": "own", "category": "",
                    "code": f"{r['fund']}{r['function']}" + (f".{r['object']}" if r["object"] else ""),
                    "description": r["description"], "amount": float(r["amount"]), "page": int(r["page"])})
            for funds, rows in by_funds.items():
                spent, raised = (sum(r["amount"] for r in rows if r["side"] == side) for side in ("spending", "revenue"))
                source = books[book[-1]["file"]]
                basis = source.get("stage", "adopted") if self.budget_period(place, source["budget_year"]) == period else "adopted"  # beside it is last year's
                self._add(Statement(place, period, basis, funds, f"{source['budget_year']} budget book", spent, raised), rows)
        for document in json.loads((self.data / "budgets/report.json").read_text()):
            if not document["verified"]:
                continue
            place, year = document["place"], document["budget_year"]
            rows = read_csv(self.data / "budgets" / place / f"{year}.csv")
            # Each book prints two or three years. An older one is that book's version, which can differ from the year's own book.
            settled = "url" not in document or document["voted"] or document["stage"] == "adopted"
            for column in year_columns(rows[0]):
                lines = [{"side": "spending", "flow": "own", "category": r["section"], "code": r["code"], "description": r["description"],
                          "amount": float(r[column] or 0), "page": int(r["page"])} for r in rows]
                self._add(Statement(place, self.budget_period(place, column), "adopted" if settled or column != year else "proposed", "general", f"{year} budget book",
                                    sum(r["amount"] for r in lines)), lines)

    def _read_taxes(self, places):
        schools = {p["tax_school_code"]: p["place"] for p in places if p["tax_school_code"]}
        towns = {p["tax_swis_prefix"]: p["place"] for p in places if p["tax_swis_prefix"]}
        for r in read_csv(self.data / "tax_levies.csv"):
            if r["school_code"] not in schools:
                continue
            town, school = towns[r["swis_code"][:4]], schools[r["school_code"]]
            for payee, key in ((school, "school"), (town, "municipal"), (self.county.id, "county")):
                if amount := float(r[f"{key}_levy"] or 0):
                    self.raised[payee, town][int(r["fiscal_year_ending"])] = amount
                if r["rate_basis"] != "Full Value":  # earlier rates are on a different basis, but the dollars raised are not
                    continue
                self.taxes.append({"government": payee, "raised_in": town, "district": school, "year": int(r["fiscal_year_ending"]),
                                   "levy": float(r[f"{key}_levy"] or 0) or None, "rate": float(r[f"{key}_rate"] or 0) or None})
        series = defaultdict(dict)
        for t in self.taxes:
            series[t["government"], t["raised_in"], t["district"]][t["year"]] = t
        for years in series.values():
            for year, t in years.items():
                around = [years[y]["levy"] for y in (year - 1, year + 1) if y in years]
                # A levy that leaves and returns within a year is a mistake in the state's table.
                t["suspect"] = t["levy"] is not None and _out_of_line(t["levy"], around)
        for key, years in self.raised.items():
            self.raised[key] = {y: v for y, v in years.items() if not _out_of_line(v, [years[n] for n in (y - 1, y + 1) if n in years])}

    # Questions the rest of the code may ask

    def census(self, year: int) -> int:
        """Which census a year's count of residents is from. The state repeats one count each year until the next, so the
        last change before that year dates it, and counts from before the first change are from the census of that decade."""
        counts = sorted((y, n) for (g, measure, y), n in self.counts.items() if (g, measure) == (self.county.id, "residents"))
        changed = [y for (_, before), (y, n) in zip(counts, counts[1:]) if n != before and y <= year]
        return changed[-1] if changed else counts[0][0] // 10 * 10

    def linked(self, relation: str, subject: str | None = None, object_: str | None = None) -> list[str]:
        """The other ends of a government's links, in order."""
        return [x.object if subject else x.subject for x in self.links
                if x.relation == relation and (x.subject == subject if subject else x.object == object_)]

    def villages(self, town: str) -> list[str]:
        """Villages in a town, except one that covers all of it and is part of the same municipality."""
        whole = {g for m in self.municipalities.values() if town in m.governments for g in m.governments}
        return [v for v in self.linked("lies in", object_=town) if v not in whole]

    def history(self, government: str) -> list[Statement]:
        return sorted((s for s in self.statements if (s.government, s.basis, s.funds) == (government, "actual", "all")),
                      key=lambda s: s.period)

    def property_tax_percent(self, statement: Statement) -> float | None:
        """How much of a year's revenue was property tax, with the part the state paid for homeowners through STAR."""
        if not statement.revenue:
            return None
        return sum(line["amount"] for line in self.lines[statement.id] if line["side"] == "revenue"
                   and (line["category"], line["description"]) in PROPERTY_TAX) / statement.revenue * 100

    def adopted(self, government: str, funds: str = "general") -> list[Statement]:
        """One statement a year, from the book for that year where there is one."""
        found = {}
        for s in self.statements:
            if (s.government, s.basis, s.funds) == (government, "adopted", funds):
                own = self.budget_period(government, s.source.removesuffix(" budget book")) == s.period
                if own or s.period not in found:
                    found[s.period] = s
        return [found[p] for p in sorted(found)]

    def together(self, municipality: Municipality) -> Statement | Refusal:
        """What the governments that share one municipality spent, if their years match."""
        last = [self.history(g)[-1] for g in municipality.governments]
        if len(last) == 1:
            return last[0]
        if len({s.period for s in last}) > 1:
            return Refusal("their fiscal years cover different months")
        return Statement(municipality.id, last[0].period, "actual", "all", last[0].source, sum(s.spending for s in last),
                         sum(s.revenue for s in last), sum(s.debt for s in last))

    def compare_group(self, government: str) -> str:
        """Governments are only listed side by side with others that do the same job and are paid for the same way."""
        g = self.governments[government]
        return "special" if g.kind == "school" and not g.levies_property_tax else g.kind

    def per_head(self, statement: Statement) -> Rate | Refusal:
        """Spending for each person it was for. Refused when no count matches the people it paid for."""
        year = statement.period.end.year
        if statement.government in self.municipalities:
            first, *_ = self.municipalities[statement.government].governments
            return self._rate(statement, self.counts.get((first, "residents", year)), "resident")
        g = self.governments[statement.government]
        if g.kind != "school":
            town = next((m for m in self.municipalities.values() if g.id in m.governments and len(m.governments) > 1), None)
            if town:
                return Refusal("a town and a village share the work here")
            if g.kind == "town" and self.linked("lies in", object_=g.id):
                return Refusal("some of a town's spending is only for the area outside its villages")
            return self._rate(statement, self.counts.get((g.id, "residents", year)), "resident")
        high = [n for (d, measure, _), n in self.counts.items() if d == g.id and measure == "high school students"]
        if not any(high):
            return Refusal("the district pays other districts to teach its older students, who are not in its count")
        # The comptroller's count, which includes the charter school students a district pays for.
        return self._rate(statement, self.counts.get((g.id, "students, with charter schools", year)), "student")

    @staticmethod
    def _rate(statement, count, unit):
        return Rate(statement.spending / count, count, unit) if count else Refusal("no count for that year")

    def bills(self, town: str, district: str) -> list[dict]:
        """The newest taxes for a home in one town and district: school, municipality, county, with the year before."""
        rows = [t for t in self.taxes if t["raised_in"] == town and t["district"] == district]
        last = max((t["year"] for t in rows), default=None)
        old = {t["government"]: t for t in rows if t["year"] == (last or 0) - 1}
        return [{**t, "before": old[t["government"]]["levy"] if t["government"] in old and not old[t["government"]]["suspect"] else None}
                for t in rows if t["year"] == last]

    # Publishing

    def export(self, out: Path) -> dict[str, int]:
        def period(s):
            return {"start": s.period.start.isoformat(), "end": s.period.end.isoformat(), "year": s.period.label}

        tables = {
            "governments": [{**{k: v for k, v in asdict(g).items() if k != "codes"}, "levies_property_tax": str(g.levies_property_tax).lower(),
                             "compared_with": self.compare_group(g.id)} for g in self.governments.values()],
            "links": [asdict(x) for x in self.links],
            "counts": [{"government": g, "counted": m, "year_ending": y, "count": n} for (g, m, y), n in sorted(self.counts.items())],
            "statements": [{"statement": s.id, "government": s.government, **period(s), "basis": s.basis, "funds": s.funds, "source": s.source,
                            "spending": s.spending, "revenue": s.revenue, "debt": s.debt} for s in self.statements],
            "figures": [{"statement": s.id, **line} for s in self.statements for line in self.lines[s.id]],
            "taxes": self.taxes,
        }
        out.mkdir(parents=True, exist_ok=True)
        for name, rows in tables.items():
            with (out / f"{name}.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, rows[0])
                writer.writeheader()
                writer.writerows(rows)
        return {name: len(rows) for name, rows in tables.items()}
