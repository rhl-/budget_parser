"""The rollover budget: what last year's budget would cost a year later, with the same staff and services.

No government has to publish it, so this is an estimate. Last year's costs are split by what they pay for, and each part is
raised by how its own price moves: raises and pension rates for pay, premiums for insurance, contracts for busing. The number
of staff stays where it was. Busing, BOCES services and tuition also grow by the usual rise in need, which a district does not
choose. Rates are the ones known when the budget was being written.

The next budget, which no one has written yet, is estimated the same way from the rates that are out so far.

Every part has a low, a middle and a high rate. The parts' errors are taken as independent, so the range of the whole is
narrower than the sum of the parts' ranges. Costs that follow pay move together with it.
"""
from __future__ import annotations

import csv
import math
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .cites import SOURCES
from .costs import buys
from .model import Period
from .school_books import year_columns

FIRST_SCHOOL = 2015  # the first budget year with two earlier years of spending on file and a year of growth to work from
FIRST_MUNICIPAL = 2020  # the first with raises from at least three unions of each kind
MUNICIPAL_STEPS = (0.0, 0.25, 1.0)
NEW_YORK_CITY = "300000"
FIXED_NEEDS = ("health", "busing")  # costs that follow premiums and routes more than choices. Tuition was tried: it did no better
TEACHING = 0.75  # roughly the share of pay that goes to the professional staff whose numbers the state publishes
RELIEF = re.compile("ARPA|CRRSA|Learning Loss")  # federal pandemic grants in the 2021-22 aid file, which are not general fund revenue
AID_SURGE = {2022, 2023, 2024}  # the years in which the state phased in all of its school aid formula
FIRST_MONEY = 2018  # the first year used to see how the money districts can count on usually moves
NEED_YEARS = 5  # closed years, leaving out AT_REST, that show how fast need has been growing
UNSETTLED = 0.75  # points a new teachers' contract can add over the last raise: what Hastings-on-Hudson's did in 2025
FRESH = 18  # months after which a debt schedule is too old to use
FEWEST_UNIONS = 3
AT_REST = {2020, 2021, 2022}  # years in which closed schools, or their reopening, moved busing
PROTECTION = re.compile(r"police|fire|PBA|superior officers|detective", re.I)

NAMES = {
    "pay": "Pay", "protection_pay": "Police and fire pay", "health": "Health insurance", "teacher_pensions": "Teachers' pensions",
    "pensions": "Other staff pensions", "police_pensions": "Police and fire pensions", "social_security": "Social Security",
    "workers_comp": "Workers' compensation", "benefits": "Other benefits", "busing": "Busing, besides staff pay",
    "boces": "BOCES services", "tuition": "Tuition to other schools", "charter": "Charter school tuition",
    "insurance": "Liability and property insurance", "plant": "Electricity, heat and building contracts",
    "other": "Supplies, contracts and the rest", "debt": "Debt payments", "transfers": "Moved to other funds",
}
FOLLOW_PAY = ("pay", "protection_pay", "social_security", "teacher_pensions", "pensions", "police_pensions")
BENEFITS = ("health", "pensions", "police_pensions", "social_security", "workers_comp", "benefits")
# Set so that about 8 in 10 results fall inside the range, on half of the districts and places. The other half is the test.
WIDER = 2.0
WIDER_BENEFITS = 2.9
UNSAID = 3  # points added to each side of the range for benefits whose kind is not reported
OVERSPENT = 2  # percent over budget at which a page says so
BUS_RULE = "https://p12.nysed.gov/schoolbus/regulations/html/section156.5_annual_extensions_of_transportation_contracts.html"
CONTRACTS = "https://github.com/rhl-/budget_parser/tree/main/data/contracts"
SCHOOL_BENEFITS = {9010: "pensions", 9020: "teacher_pensions", 9030: "social_security", 9040: "workers_comp", 9060: "health"}


@dataclass(frozen=True)
class Rate:
    """A yearly price change in percent."""
    low: float
    middle: float
    high: float
    why: str
    source: str = ""  # key of a source, or an address


@dataclass
class Estimate:
    place: str
    year: int  # the year the budget year ends in
    base: float  # last year's budget or spending
    parts: list[dict]
    low: float
    middle: float
    high: float
    notes: list[str] = field(default_factory=list)

    @property
    def growth(self) -> float:
        return (self.middle / self.base - 1) * 100


def school_part(account: str) -> str:
    """What a school account pays for, in finer groups than costs.buys."""
    function, _, object_ = account.partition(".")
    number = int("".join(c for c in function if c.isdigit()))
    kind = buys(account)
    if kind in ("health", "pensions", "benefits"):
        return SCHOOL_BENEFITS.get(number, "benefits")
    if kind == "tuition":
        return "boces" if object_.startswith("49") else "charter" if object_.startswith("473") else "tuition"
    if number == 9901 and object_.startswith("96"):  # some districts pay their bonds through a fund of their own
        return "debt"
    if number == 1910:
        return "insurance"
    if number == 1620 and kind == "other":
        return "plant"
    return kind


def _rows(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def together(parts: list[dict], wider: float) -> tuple[float, float, float]:
    """(low, middle, high) of the whole. Pay and what follows it is one error; the others are independent of it.
    `wider` allows for what no part's range covers, such as each district's own choices about what to carry over."""
    middle = sum(p["next"] for p in parts)
    ends = []
    for side in ("low", "high"):
        paid = sum(p[side] - p["next"] for p in parts if p["part"] in FOLLOW_PAY)
        rest = [p[side] - p["next"] for p in parts if p["part"] not in FOLLOW_PAY]
        ends.append(math.sqrt(paid**2 + sum(d**2 for d in rest)))
    return middle - wider * ends[0], middle, middle + wider * ends[1]


class Rollover:
    def __init__(self, data: Path, reference: Path, prices: dict):
        self.prices = prices
        rates = reference / "rates"
        self.places = {r["place"]: r for r in _rows(data / "places.csv")}
        self.by_code = {r["beds_code"][:6]: r["place"] for r in self.places.values() if r["beds_code"]}
        self.pensions = {}
        self.expected = {}  # rates the state has only given a range for: (low, high)
        for r in _rows(rates / "pensions.csv"):
            self.pensions[r["system"], int(r["year"])] = float(r["percent"]), r["source"]
            if r["low"]:
                self.expected[r["system"], int(r["year"])] = float(r["low"]), float(r["high"])
        self.plans = {r["place"]: r for r in _rows(rates / "health_plans.csv")}
        self.premiums = defaultdict(list)
        for r in _rows(rates / "health_premiums.csv"):
            self.premiums[r["plan"]].append({**r, "starts": date.fromisoformat(r["starts"]), "percent": float(r["percent"])})
        self.liability = _rows(rates / "liability_insurance.csv")
        self.debts = {}
        for r in sorted(_rows(rates / "debt_changes.csv"), key=lambda r: r["known"]):
            if int(r["age_months"]) <= FRESH:
                self.debts[r["place"], int(r["fiscal_year_end"])] = r
        self.staff = defaultdict(lambda: defaultdict(float))  # district code: year: full-time equivalents
        for r in _rows(data / "staff.csv"):
            self.staff[r["beds_code"][:6]][int(r["school_year"][:4]) + 1] += float(r["fte"] or 0)
        self.stated = _rows(rates / "stated_rollovers.csv")
        self.bus_contracts = {r["place"]: r for r in _rows(rates / "bus_contracts.csv")}

        self.spent = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))  # district: year: part: amount
        for r in _rows(data / "accounts/spending.csv"):
            self.spent[self.by_code[r["beds_code"][:6]]][int(r["year"])][school_part(r["account"])] += float(r["amount"])
        self.state = defaultdict(lambda: defaultdict(dict))  # district code: year: cost: amount, for every district
        for r in _rows(data / "accounts/statewide.csv"):
            if r["beds_code"] != NEW_YORK_CITY:
                self.state[r["beds_code"]][int(r["year"])][r["cost"]] = float(r["amount"])
        self.municipal, self.ends = defaultdict(lambda: defaultdict(dict)), {}
        for r in _rows(data / "municipal_costs.csv"):
            self.municipal[r["place"]][int(r["year"])][r["part"]] = float(r["amount"])
            self.ends[r["place"], int(r["year"])] = date.fromisoformat(r["ends"])
        self.cards = defaultdict(dict)  # place: year: the last report that has the year
        self.filed = defaultdict(dict)  # place: year: the report filed before that year's vote
        for r in sorted(_rows(data / "tax_cap.csv"), key=lambda r: r["filed_for"]):
            if r["beds_code"][:6] in self.by_code:
                place, year = self.by_code[r["beds_code"][:6]], int(r["school_year"][:4]) + 1
                card = {k: int(r[k]) if r[k] else None for k in ("budget", "levy", "limit", "levy_counted", "savings")}
                self.cards[place][year] = card
                if r["filed_for"] == r["school_year"]:
                    self.filed[place][year] = card
        self.dependent = defaultdict(dict)  # place: year: revenue of a district whose city levies its taxes, so no tax cap report has it
        for r in _rows(rates / "dependent_revenue.csv"):
            year = int(r["school_year"][:4]) + 1
            self.dependent[r["place"]][year] = {"state": int(r["state_and_other"]), "city": int(r["city"]), "source": r["source"], "note": r["note"], "note_source": r["note_source"]}
            self.cards[r["place"]][year] = {"budget": int(r["budget"]), "levy": None, "limit": None, "levy_counted": None, "savings": int(r["fund_balance"])}
        self.aid = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))  # place: year: [the year before, this year]
        for r in _rows(data / "school_aid.csv"):
            place = self.by_code.get(r["beds_code"][:6])
            if place and not r["aid_category"].startswith("Total") and not RELIEF.search(r["aid_category"]):
                pair = self.aid[place][int(r["school_year"][:4]) + 1]
                pair[0] += float(r["base_year_amount"] or 0)
                pair[1] += float(r["amount"] or 0)
        self.steps = defaultdict(dict)  # district code: year: what pay steps add, in percent
        for r in _rows(data / "steps.csv"):
            self.steps[r["beds_code"]][int(r["school_year"][:4]) + 1] = float(r["step_percent"])
        self.books = {}  # adopted budgets read line by line. A book also has a year or two before; a year's own book comes first
        for path in sorted((data / "budgets").glob("*/*.csv")):
            rows = _rows(path)
            if not all(r["object"] for r in rows):  # what a line buys is not coded
                continue
            for column in year_columns(rows[0]):
                parts, year = defaultdict(float), int(column[:4]) + 1
                if column != path.stem and (path.parent.name, year) in self.books:
                    continue
                for r in rows:
                    parts[school_part(f"A{r['function']}.{r['object']}")] += float(r[column] or 0)
                self.books[path.parent.name, year] = {p: a for p, a in parts.items() if a}
        self.raises = defaultdict(list)  # (place, group): (date, percent, source)
        contracts = data / "contracts"
        for name in ("raises.csv", "council_raises.csv"):
            for r in _rows(contracts / name):
                if r["effective"] and r["raise_percent"]:
                    group = "teachers" if r["union"] == "teachers" else "protection" if PROTECTION.search(r["union"]) else "civilian"
                    self.raises[r["place"], group].append((date.fromisoformat(r["effective"]), float(r["raise_percent"]), r["source"]))
        own = {(p, d.year + 1) for (p, group), found in self.raises.items() if group == "teachers" for d, _, _ in found}
        for r in _rows(contracts / "teacher_raises.csv"):
            year = int(r["school_year"][:4]) + 1
            if r["raise_percent"] and (r["place"], year) not in own:  # the contract itself comes first
                self.raises[r["place"], "teachers"].append((date(year - 1, 7, 1), float(r["raise_percent"]), r["source"]))
        self.summaries = {r["source"] for r in _rows(contracts / "teacher_raises.csv")}  # the school boards association's, not the contracts
        self._growths: dict = {}

    # What was known when a budget was written

    def inflation(self, year: int, month: int = 2) -> float:
        """The latest yearly change in consumer prices that was out when a budget was written in `year`."""
        year, month = min((year, month), max(self.prices))
        while (year, month) not in self.prices or (year - 1, month) not in self.prices:  # October 2025 was never published
            year, month = (year, month - 1) if month > 1 else (year - 1, 12)
        return (self.prices[year, month] / self.prices[year - 1, month] - 1) * 100

    def growths(self, cost: str, year: int, county: bool = True) -> float:
        """How fast districts together had been spending more on a cost, over up to three years whose accounts were closed."""
        key = cost, year, county
        if key not in self._growths:
            found = []
            for y in range(year - 4, year - 1):
                pairs = [(d[y].get(cost, 0), d[y - 1].get(cost, 0)) for code, d in self.state.items()
                         if y in d and y - 1 in d and (code[:2] == "66" or not county)]
                if pairs and sum(b for _, b in pairs):
                    found.append((sum(a for a, _ in pairs) / sum(b for _, b in pairs) - 1) * 100)
            self._growths[key] = sum(found) / len(found)
        return self._growths[key]

    def raise_in(self, place: str, group: str, start: date, end: date) -> tuple[float, str] | None:
        """The raises taking effect in a budget year, averaged over the unions that have one, and where they are written."""
        found = [(d, p, s) for d, p, s in self.raises.get((place, group), []) if start <= d <= end]
        if not found:
            return None
        dates = len({d for d, _, _ in found})
        total = sum(p for _, p, _ in found) / len(found) * dates
        return total, found[0][2]

    def last_raise(self, place: str | None, start: date) -> tuple[float, str] | None:
        """The teachers' raise of the newest year before `start`, if it is no more than three years old."""
        for back in range(1, 4):
            if place and (found := self.raise_in(place, "teachers", start.replace(year=start.year - back), date(start.year - back + 1, 6, 30))):
                return found
        return None

    def typical(self, group: str, start: date, end: date) -> float | None:
        """The middle raise among the unions of a kind that have one for the year."""
        found = [r[0] for (place, g) in self.raises if g == group and (r := self.raise_in(place, g, start, end))]
        return statistics.median(found) if len(found) >= FEWEST_UNIONS else None

    # Schools

    def step(self, code: str, year: int) -> float:
        """What yearly steps add to pay if everyone stays, from the average of the three newest years known, or the middle district's."""
        known = lambda d: [v for y, v in sorted(self.steps.get(d, {}).items()) if y <= year - 2][-3:]
        found = known(code)
        if found:
            return sum(found) / len(found)
        key = "step", year
        if key not in self._growths:
            self._growths[key] = statistics.median(sum(k) / len(k) for d in self.steps if d[:2] == "66" and (k := known(d)))
        return self._growths[key]

    def school_pay(self, place: str | None, year: int, code: str = "") -> Rate:
        span = date(year - 1, 7, 1), date(year, 6, 30)
        known = self.raise_in(place, "teachers", *span) if place else None
        typical = self.typical("teachers", *span)
        if known and (typical is not None or year >= 2023):
            raise_, source = known
            told = " in the school boards association's summary" if source in self.summaries else " in their contract"
            why = f"teachers' raise of {raise_:g}%{told}, and yearly pay steps"
        elif typical is not None and (last := self.last_raise(place, span[0])) and last[0] >= typical:
            # Districts that have been paying more than the middle raise have gone on doing so, and those below it catch up.
            raise_, source = last
            why = f"no teachers' raise is on file for this year, so their last one, {raise_:g}%, and yearly pay steps"
        elif typical is not None:
            raise_, source, why = typical, "wpsba", f"the middle raise of other districts' teachers, {typical:g}%, mostly from the school boards association's summary, and yearly pay steps"
        else:
            growth = self.growths("pay", year, place is not None)
            return Rate(growth - 1, growth, growth + 1, "how fast the county's districts had been spending more on pay", "accounts")
        step = self.step(code or self.places[place]["beds_code"][:6], year)
        # Newer staff on lower pay replace those who leave, which over the years cancels the steps. So the cost is between
        # the raise alone and the raise with every step, and the middle is halfway.
        return Rate(raise_, raise_ + step / 2, raise_ + step + (0 if known else UNSETTLED), f"{why} worth {step:.1f}% if nobody leaves", source)

    def premium(self, start: date, months: int, written: date) -> tuple[float, float]:
        """(change in the average state plan premium over a budget year, share of the year whose rate was not out yet)."""
        steps = sorted(self.premiums["NYSHIP"], key=lambda r: r["starts"])
        known = [r for r in steps if date.fromisoformat(r["known"] + "-28") <= written]
        # One change each January; the middle of 2023 is the only other.
        januaries = [r["percent"] for r in known if r["starts"].month == 1][-5:]
        guess = sum(januaries) / len(januaries)
        last = max(r["starts"].year for r in known)

        def level(y: int, m: int) -> float:
            index = 1.0
            for r in known:
                if r["starts"] <= date(y, m, 1):
                    index *= 1 + r["percent"] / 100
            return index * (1 + guess / 100) ** max(0, y - last)

        def over(first: date) -> float:
            keys = [(first.year + (first.month - 1 + i) // 12, (first.month - 1 + i) % 12 + 1) for i in range(months)]
            return sum(level(*k) for k in keys)

        before = date(start.year - 1, start.month, 1)
        unknown = sum((start.year + (start.month - 1 + i) // 12) > last for i in range(months)) / months
        return (over(start) / over(before) - 1) * 100, unknown

    def state_plan(self, start: date, written: date, why: str) -> Rate:
        middle, unknown = self.premium(start, 12, written)
        return Rate(middle - 1.5 - 3 * unknown, middle, middle + 1 + 5 * unknown, why, "nyship")

    def consortium(self, plan: str, year: int) -> Rate:
        rates = {r["starts"].year + 1: r for r in self.premiums[plan]}
        if year in rates and rates[year]["known"] <= f"{year - 1}-05":
            r = rates[year]
            return Rate(r["percent"] - 2.4, r["percent"], r["percent"] + 0.8, f"premium change of its plan, {plan}", r["source"])
        # `known` is when the figure first appears in a document on file.
        growth = self.growths("health", year)
        return Rate(growth - 3, growth, growth + 4, f"no rate on file for its plan, {plan}: how fast the county's districts had been spending more", "accounts")

    def school_health(self, place: str | None, year: int) -> Rate:
        plan = self.plans.get(place or "", {}).get("plan", "")
        start, written = date(year - 1, 7, 1), date(year - 1, 4, 15)
        if plan in ("SWSCHP", "PNWHBC"):
            return self.consortium(plan, year)
        if "and" in plan.split():
            a, b = self.state_plan(start, written, ""), self.consortium("PNWHBC", year)
            return Rate((a.low + b.low) / 2, (a.middle + b.middle) / 2, (a.high + b.high) / 2, "half the state plan and half its consortium", "nyship")
        rate = self.state_plan(start, written, "premium change of the state plan")
        if plan == "NYSHIP":
            return rate
        return Rate(rate.low - 2, rate.middle, rate.high + 4, "premium change of the state plan, because its own plan's is not on file", "nyship")

    def pension(self, system: str, year: int, pay: Rate) -> Rate:
        """The state sets the share of pay an employer owes, so the cost moves with that share and with pay."""
        now, source = self.pensions[system, year]
        before = self.pensions[system, year - 1][0]
        low, high = self.expected.get((system, year), (now, now))
        moved = [((1 + p / 100) * share / before - 1) * 100 for p, share in ((pay.low, low), (pay.middle, now), (pay.high, high))]
        paid = f"are expected to pay {low:g}% to {high:g}%" if low < high else f"pay {now:g}%"
        return Rate(*moved, f"employers {paid} of pay, was {before:g}%", source)

    def bus_jump(self, year: int) -> float:
        """How far one district in ten had seen busing outrun prices in a year. A new contract has no limit."""
        key = "jump", max(year, 2015)
        if key not in self._growths:
            over = []
            for d in self.state.values():
                for y in range(2013, max(year, 2015) - 1):
                    if y in AT_REST or y not in d or y - 1 not in d or d[y - 1].get("busing", 0) < 0.02 * sum(d[y - 1].values()):
                        continue
                    over.append((d[y].get("busing", 0) / d[y - 1]["busing"] - 1) * 100 - self.inflation(y - 1))
            self._growths[key] = sorted(over)[int(len(over) * 0.9)]
        return self._growths[key]

    def need(self, cost: str, year: int) -> float:
        """How much faster than inflation the state's districts together had been spending more on busing or on tuition and BOCES,
        in points a year. More students needing them is not a choice of the district, so it is part of what today's budget leads to."""
        key = "need", cost, year
        if key not in self._growths:
            found = []
            for y in [y for y in range(year - 2, 2012, -1) if y not in AT_REST][:NEED_YEARS]:
                pairs = [(d[y].get(cost, 0), d[y - 1][cost]) for d in self.state.values()
                         if y in d and y - 1 in d and d[y - 1].get(cost, 0) > 0.01 * sum(d[y - 1].values())]
                if pairs:
                    found.append((sum(a for a, _ in pairs) / sum(b for _, b in pairs) - 1) * 100 - self.inflation(y - 1))
            self._growths[key] = max(0, sum(found) / len(found)) if found else 0
        return self._growths[key]

    @staticmethod
    def needing(more: float) -> str:
        return f", and {more:.1f} points for the usual growth in need across the state" if round(more, 1) else ""

    def charter(self, place: str | None, year: int) -> Rate:
        """The state moves a district's charter rate by the average growth of its own running costs over three years."""
        years = self.state.get((self.places[place]["beds_code"] if place else "")[:6], {})
        counted = lambda y: sum(v for c, v in years[y].items() if c not in ("busing", "tuition", "debt", "transfers"))
        found = [(counted(y) / counted(y - 1) - 1) * 100 for y in range(year - 4, year - 1) if y in years and y - 1 in years]
        if not found:
            return Rate(2, 3, 5, "usual yearly change", "accounts")
        middle = sum(found) / len(found)
        return Rate(middle - 1, middle, middle + 1, "the state's formula: average growth of the district's own costs over three years", "accounts")

    def school_insurance(self, place: str | None, year: int) -> Rate:
        stated = [r for r in self.liability if int(r["starts"][:4]) == year - 1]
        own = [r for r in stated if r["stated_by"] == place]
        use = own or stated
        if use:
            middle = statistics.median(float(r["percent"]) for r in use)
            return Rate(middle - 12, middle, middle + 10, "rise the district expected" if own else "rise other districts and the schools' insurer expected", use[0]["source"])
        prices = self.inflation(year - 1)
        return Rate(prices - 4, prices, prices + 13, "inflation (CPI, New York area)", "cpi")

    def school_rate(self, part: str, place: str | None, year: int, pay: Rate) -> Rate:
        prices = self.inflation(year - 1)
        if part == "pay":
            return pay
        if part == "social_security":
            return Rate(pay.low, pay.middle, pay.high, "follows pay", pay.source)
        if part == "teacher_pensions":
            return self.pension("TRS", year, pay)
        if part == "pensions":
            return self.pension("ERS", year, pay)
        if part == "health":
            return self.school_health(place, year)
        if part == "workers_comp":
            return Rate(-8, 0, 10, "charges have stayed about flat", "accounts")
        if part == "busing":
            more = self.need("busing", year)
            return Rate(0, prices + more, prices + max(more, self.bus_jump(year)),
                        f"inflation, which limits a bus contract that is extended{self.needing(more)}. A new contract can cost far more", "busing")
        if part in ("boces", "tuition"):
            more = self.need("tuition", year)
            middle = max(3, prices + more)
            return Rate(2, middle, middle + (2 if part == "boces" else 1.3), f"inflation{self.needing(more)}", "accounts")
        if part == "charter":
            rate, more = self.charter(place, year), self.need("tuition", year)
            return Rate(rate.low, rate.middle + more, rate.high + more, rate.why + self.needing(more), rate.source)
        if part == "insurance":
            return self.school_insurance(place, year)
        if part == "plant":
            return Rate(prices - 5, prices, prices + 15, "inflation (CPI, New York area)", "cpi")
        return Rate(prices - 2, prices, prices + 2, "inflation (CPI, New York area)", "cpi")

    def debt(self, place: str, year: int, base: float, spread: float) -> dict:
        """Debt has no price: the change is the one in the schedule set when the bonds were sold."""
        row = self.debts.get((place, year))
        if row:
            change = float(row["scheduled_this_year"]) - float(row["scheduled_last_year"])
            change = max(change, -base)
            return {"part": "debt", "base": base, "next": base + change, "low": base + min(change, 0), "high": base + max(change, 0),
                    "why": f"payments scheduled in a statement of {row['known']}", "source": row["source"]}
        return {"part": "debt", "base": base, "next": base, "low": base * (1 - spread), "high": base * (1 + spread),
                "why": "no recent payment schedule on file, so held at last year's amount", "source": ""}

    def priced(self, part: str, base: float, rate: Rate) -> dict:
        low, middle, high = (base * (1 + r / 100) for r in (rate.low, rate.middle, rate.high))
        return {"part": part, "base": base, "next": middle, "low": low, "high": high, "why": rate.why, "source": rate.source}

    def school(self, place: str, year: int) -> Estimate | None:
        """The rollover of last year's adopted budget. Its split comes from the budget itself where that has been read,
        and otherwise from the newest actual spending that was on file when the budget was written."""
        card, book, notes = self.cards[place].get(year - 1), self.books.get((place, year - 1)), []
        if year < FIRST_SCHOOL or not card or ("TRS", year) not in self.pensions:
            return None
        if book and abs(sum(book.values()) / card["budget"] - 1) < 0.001:
            mix = book
        elif self.spent[place].get(self.closed(year)):
            mix = self.spent[place][self.closed(year)]
        else:
            return None
        scale = card["budget"] / sum(mix.values())
        pay = self.school_pay(place, year)
        parts = []
        for part, amount in mix.items():
            base = amount * scale
            if part == "debt":
                parts.append(self.debt(place, year, base, 0.15))
            elif part == "transfers":
                parts.append({"part": part, "base": base, "next": base, "low": base * 0.5, "high": base, "why": "held at last year's amount", "source": ""})
            else:
                rate = self.school_rate(part, place, year, pay)
                parts.append(self.priced(part, base, rate))
                floor = self.already_spent(part, place, year, pay) if mix is book else 0
                if floor > base:  # the budget had less for it than had already been spent, at a year's higher price
                    parts[-1] = {**self.priced(part, floor, rate), "base": base}
                    parts[-1]["why"] += ". Last year's budget had less than the district had already been spending, so this starts from the spending"
        parts.sort(key=lambda p: -p["base"])
        return Estimate(place, year, card["budget"], parts, *together(parts, WIDER), notes)

    def already_spent(self, part: str, place: str, year: int, pay: Rate) -> float:
        """The newest closed year's spending on a cost the district has little say over, moved up to last year at its own rate."""
        if part not in FIXED_NEEDS:
            return 0
        if self.closed(year) - 2 < min(min(years) for years in self.state.values() if years):
            return 0  # no two years of accounts had closed yet, so nothing says how fast the cost was growing
        spent = self.spent[place].get(self.closed(year), {}).get(part, 0)
        for y in range(self.closed(year) + 1, year):
            spent *= 1 + self.school_rate(part, place, y, pay).middle / 100
        return spent

    def closed(self, year: int) -> int:
        """The newest year whose accounts are on file when a budget is written: two years before, or one more for a budget still ahead."""
        return min(year - 2, max(max(years) for years in self.spent.values() if years))

    def anywhere(self, code: str, year: int) -> tuple[float, float, float] | None:
        """The same estimate for any New York district, from the state's broad cost groups, in percent. Debt and transfers are held."""
        costs = self.state.get(code, {}).get(min(year - 2, max(self.state.get(code, {0: 0}))))
        if not costs:
            return None
        place, pay = self.by_code.get(code), None
        pay = self.school_pay(place, year, code)
        parts = []
        for cost, amount in costs.items():
            if cost in ("debt", "transfers"):
                parts.append({"part": cost, "next": amount, "low": amount, "high": amount})
            elif cost == "pensions":  # most of it is for teachers
                parts += [self.priced("teacher_pensions", amount * 0.75, self.pension("TRS", year, pay)), self.priced("pensions", amount * 0.25, self.pension("ERS", year, pay))]
            else:
                parts.append(self.priced(*{"benefits": ("social_security", amount), "tuition": ("boces", amount)}.get(cost, (cost, amount)),
                                         self.school_rate({"benefits": "social_security", "tuition": "boces"}.get(cost, cost), place, year, pay)))
        base = sum(costs.values())
        return tuple((v / base - 1) * 100 for v in together(parts, WIDER))

    def gap(self, estimate: Estimate) -> dict | None:
        """What is left to find: the rollover less the money there would be without new savings: last year's other revenue
        without the savings that went into it, the change in state aid, and the highest levy the tax cap allowed.
        The limit is the one the district filed before the vote."""
        if estimate.place in self.dependent:
            return self.dependent_gap(estimate)
        now, before = self.filed[estimate.place].get(estimate.year), self.cards[estimate.place].get(estimate.year - 1)
        if not now or not before or None in (now["limit"], now["levy_counted"], before["savings"]):
            return None
        aid = self.aid[estimate.place].get(estimate.year)
        change = aid[1] - aid[0] if aid else 0
        allowed = now["levy"] + now["limit"] - now["levy_counted"]
        other = before["budget"] - before["levy"] - before["savings"]
        money = other + change + allowed
        return {"available": money, "allowed": allowed, "other": other, "aid": change if aid else None, "savings": before["savings"],
                "adopted": now["budget"], "low": estimate.low - money, "middle": estimate.middle - money, "high": estimate.high - money}

    def dependent_gap(self, estimate: Estimate) -> dict:
        """The gap of a district that cannot levy taxes: its city's contribution stays at last year's level, which state law makes
        the least it can pay, and state aid changes as enacted, or as it usually has where that is not on file yet."""
        place, year = estimate.place, estimate.year
        before, budget = self.dependent[place][year - 1], self.cards[place][year - 1]
        moves = {y: a[1] - a[0] for y, a in self.aid[place].items()}
        if year in moves:
            low = middle = high = moves[year]
        else:
            usual = sorted(m / self.cards[place][y - 1]["budget"] for y, m in moves.items() if y - 1 in self.cards[place] and y not in AID_SURGE)
            low, middle, high = (budget["budget"] * share for share in (usual[0], statistics.median(usual), usual[-1]))
        money = before["state"] + before["city"] + middle
        gap = estimate.middle - money
        return {"available": money, "city": before["city"], "other": before["state"], "aid": middle, "enacted": year in moves, "note": before["note"] if before["note_source"] else "", "note_source": before["note_source"], "source": before["source"],
                "savings": budget["savings"], "middle": gap,
                "low": gap - math.hypot(estimate.middle - estimate.low, high - middle), "high": gap + math.hypot(estimate.high - estimate.middle, middle - low)}

    def money_moves(self) -> tuple[float, float, float]:
        """How far the levy the cap allowed and state aid together moved beyond the cap's own percentage, in percent of the budget:
        the low, middle and high of past years, one in ten falling outside each end. For a year whose filings are not out."""
        if "money" not in self._growths:
            found = []
            for place, filed in self.filed.items():
                for year, now in filed.items():
                    before, aid = self.cards[place].get(year - 1), self.aid[place].get(year) if place in self.aid else None
                    if year in AID_SURGE or year < FIRST_MONEY or not before or not aid or None in (now["limit"], now["levy_counted"]):
                        continue
                    allowed = now["levy"] + now["limit"] - now["levy_counted"]
                    found.append((allowed - before["levy"] * (1 + self.cap(year) / 100) + aid[1] - aid[0]) / before["budget"] * 100)
            found.sort()
            self._growths["money"] = tuple(found[int(len(found) * at)] for at in (0.1, 0.5, 0.9))
        return self._growths["money"]

    def cap(self, year: int) -> float:
        """The yearly growth the tax cap starts from: inflation, but no more than 2% and no less than none."""
        return max(0, min(2, self.inflation(year - 1)))

    def next_gap(self, estimate: Estimate) -> dict | None:
        """The gap of a budget still ahead: the levy limit is not filed and state aid not proposed, so both move as they usually have."""
        if estimate.place in self.dependent:
            return self.dependent_gap(estimate)
        before = self.cards[estimate.place][estimate.year - 1]
        if before["savings"] is None:
            return None
        cap = self.cap(estimate.year)
        low, middle, high = (before["budget"] - before["savings"] + before["levy"] * cap / 100 + before["budget"] * move / 100 for move in self.money_moves())
        gap = estimate.middle - middle
        return {"available": middle, "cap": cap, "savings": before["savings"], "middle": gap,
                "low": gap - math.hypot(estimate.middle - estimate.low, high - middle), "high": gap + math.hypot(estimate.high - estimate.middle, middle - low)}

    # Cities, towns and villages

    def municipal_pay(self, place: str, group: str, start: date, end: date) -> Rate | None:
        known, typical = self.raise_in(place, group, start, end), self.typical(group, start, end)
        if not known and typical is None:
            return None
        raise_ = known[0] if known else typical
        why = f"raise of {raise_:g}% in its union contracts" if known else f"the middle raise in other places' contracts, {typical:g}%"
        return Rate(*(raise_ + s for s in MUNICIPAL_STEPS), why + ", and pay steps", known[1] if known else "contracts")

    def municipality(self, place: str, year: int) -> Estimate | None:
        """What last year's actual spending would cost a year later. Few adopted budgets can be read, so this starts from spending.
        Where last year is not reported yet, it starts from the estimate for that year, and the ranges add up."""
        costs, ended = self.municipal[place].get(year - 1), self.ends.get((place, year - 1))
        earlier = None
        if not costs and (newest := max(self.municipal[place], default=year)) < year - 1 <= newest + 2:
            earlier = self.municipality(place, year - 1)
            if earlier:
                costs, ended = {p["part"]: p["next"] for p in earlier.parts}, self.ends[place, newest]
                ended = ended.replace(year=ended.year + year - 1 - newest)
        if year < FIRST_MUNICIPAL or not costs or not costs.get("pay"):
            return None
        start = date(ended.year + (ended.month == 12), ended.month % 12 + 1, 1)
        end = date(ended.year + 1, ended.month, 28)
        december = ended.month == 12
        written = date(start.year - 1, 12, 1) if december else date(start.year, 4, 15)
        bill = year + 1 if december else year  # the state's pension year ends in March, and a calendar-year government pays in December
        rates = {"pay": self.municipal_pay(place, "civilian", start, end), "protection_pay": self.municipal_pay(place, "protection", start, end)}
        if not all(rates[p] for p in rates if costs.get(p)) or ("ERS", bill) not in self.pensions:
            return None
        prices = self.inflation(written.year, 10 if december else 2)
        cpi = lambda low, high, why="inflation (CPI, New York area)": Rate(prices - low, prices, prices + high, why, "cpi")
        rates["pensions"] = self.pension("ERS", bill, rates["pay"])
        if rates["protection_pay"]:
            rates["police_pensions"] = self.pension("PFRS", bill, rates["protection_pay"])
        paid = {p: costs.get(p, 0) for p in ("pay", "protection_pay")}
        blend = [sum(paid[p] * getattr(rates[p], side) for p in paid if rates[p]) / sum(paid.values()) for side in ("low", "middle", "high")]
        rates["social_security"] = Rate(*blend, "follows pay", "")
        plan = self.plans.get(place, {}).get("plan", "")
        rate = self.state_plan(start, written, "premium change of the state plan")
        rates["health"] = rate if plan == "NYSHIP" else Rate(rate.low - 2, rate.middle, rate.high + 4, "premium change of the state plan, because "
                                                             + ("its own plan's is not on file" if plan else "its plan is not on file"), "nyship")
        rates["workers_comp"] = Rate(-8, 0, 10, "held at last year's amount: no rate on file", "")
        rates["insurance"], rates["other"] = self.school_insurance(place, start.year + 1), cpi(2, 2)
        parts = []
        split = [p for p in ("health", "pensions", "police_pensions", "social_security", "workers_comp") if costs.get(p) and rates.get(p)]
        whole = sum(costs[p] for p in split)
        for part, amount in costs.items():
            if part == "debt":
                parts.append(self.debt(place, year, amount, 0.29))
            elif part == "benefits":  # benefits charged to departments, whose kind is not said
                mixed = [sum(costs[p] * getattr(rates[p], side) for p in split) / whole if whole else getattr(rates["health"], side) for side in ("low", "middle", "high")]
                parts.append(self.priced(part, amount, Rate(mixed[0] - UNSAID, mixed[1], mixed[2] + UNSAID, f"{'the average rise of its named benefits' if whole else 'premium change of the state health plan'}, because the state's file does not say what these are",
                                                                "" if whole else "nyship")))
            elif rates.get(part):
                parts.append(self.priced(part, amount, rates[part]))
            else:
                parts.append(self.priced(part, amount, cpi(2, 2)))
        if earlier:
            was = {p["part"]: p for p in earlier.parts}
            for p in parts:
                for side in ("low", "high"):
                    p[side] *= was[p["part"]][side] / p["base"] if p["base"] else 1
        parts.sort(key=lambda p: -p["base"])
        base = sum(costs.values())
        return Estimate(place, year, base, parts, *together(parts, WIDER_BENEFITS))

    # How well the method does

    def stated_test(self) -> dict:
        """Our estimate beside each increase that a New York district published for its own rollover budget.
        The method was adjusted on the districts in the tuning group only."""
        found = {"tuning": [], "test": []}
        for r in self.stated:
            year = int(r["budget_year"][:4]) + 1
            ours = self.anywhere(r["beds_code"], year) if r["use"] == "yes" and r["rollover_percent"] and year >= FIRST_SCHOOL else None
            if ours:
                theirs = float(r["rollover_percent"])
                found[r["group"]].append((abs(ours[1] - theirs), ours[0] <= theirs <= ours[2]))
        return {group: {"count": len(f), "miss": statistics.median(m for m, _ in f), "inside": sum(i for _, i in f)} for group, f in (*found.items(), ("all", [x for f in found.values() for x in f]))}

    def spending_test(self) -> dict:
        """The growth we would have estimated beside what each district's spending did a year later, corrected for the change
        in its staff. Debt and transfers are left out, and so are the years when schools closed and reopened. Real spending also moves with choices, so a miss is not all ours."""
        misses, inside, below = [], 0, 0
        for place, code in ((p, c) for c, p in self.by_code.items() if p in self.cards):
            for year in range(FIRST_SCHOOL, max(self.spent[place], default=0) + 1):
                estimate, now, before = self.school(place, year), self.spent[place].get(year), self.spent[place].get(year - 1)
                if year in AT_REST:
                    continue
                staff = self.staff[code].get(year, 0) / (self.staff[code].get(year - 1) or 1)
                if not (estimate and now and before) or abs(staff - 1) > 0.15:  # a bigger change is a change in reporting
                    continue
                actual, parts = 0, []
                for p in estimate.parts:
                    part, spent = p["part"], before.get(p["part"], 0)
                    if part in ("debt", "transfers") or spent < 100_000 or not p["base"]:
                        continue
                    share = {"pay": TEACHING, "social_security": TEACHING, "health": TEACHING, "teacher_pensions": 1}.get(part, 0)
                    parts.append({"part": part} | {side: spent * p[side] / p["base"] for side in ("low", "next", "high")})
                    actual += now.get(part, 0) / (1 + (staff - 1) * share)
                low, ours, high = together(parts, WIDER)
                misses.append((actual - ours) / sum(before.values()) * 100)
                inside += low <= actual <= high
                below += actual < low
        return {"count": len(misses), "inside": inside, "below": below, "above": len(misses) - inside - below, "lean": statistics.median(misses), "miss": statistics.median(map(abs, misses))}

    def municipal_test(self) -> dict:
        """The typical miss against what each place spent a year later, beside that of assuming inflation, for all costs and for benefits."""
        misses, inside = defaultdict(list), defaultdict(int)
        for place, years in self.municipal.items():
            for year in years:
                estimate = self.municipality(place, year)
                if not estimate:
                    continue
                for name, parts in (("all", estimate.parts), ("benefits", self.benefits(estimate))):
                    base = sum(p["base"] for p in parts)
                    if base:
                        actual = (sum(years[year].get(p["part"], 0) for p in parts) / base - 1) * 100
                        misses[name].append(abs((sum(p["next"] for p in parts) / base - 1) * 100 - actual))
                        low, _, high = together(parts, WIDER_BENEFITS)
                        inside[name] += (low / base - 1) * 100 <= actual <= (high / base - 1) * 100
                        misses[f"{name}, inflation"].append(abs(self.inflation(year - 1) - actual))
        return {"count": len(misses["all"]), "inside": 100 * inside["benefits"] / len(misses["benefits"])} | {name: statistics.median(m) for name, m in misses.items()}

    @staticmethod
    def benefits(estimate: Estimate) -> list[dict]:
        return [p for p in estimate.parts if p["part"] in BENEFITS]

    # The pages

    def link(self, source: str) -> str:
        """The address of a source named by a rate."""
        if source in SOURCES:
            return SOURCES[source][1]
        return {"nyship": self.premiums["NYSHIP"][-1]["source"], "busing": BUS_RULE, "contracts": CONTRACTS, "wpsba": CONTRACTS}.get(source, source)

    def _rows(self, parts: list[dict]) -> list[dict]:
        base = sum(p["base"] for p in parts)
        change = lambda p, k: (p[k] / p["base"] - 1) * 100 if p["base"] else 0
        return [{"name": NAMES[p["part"]], "share": 100 * p["base"] / base, "base": p["base"], "next": p["next"], "added": p["next"] - p["base"], "why": p["why"],
                 "link": self.link(p["source"]), **{k: change(p, at) for k, at in (("low", "low"), ("middle", "next"), ("high", "high"))}}
                for p in parts if round(p["base"])]

    def school_page(self, place: str) -> dict | None:
        years = []
        for year in range(FIRST_SCHOOL, max(self.cards[place], default=0) + 1):
            estimate, card = self.school(place, year), self.cards[place].get(year)
            if estimate and card:
                spent = sum(self.spent[place][year].values()) if year in self.spent[place] else None
                years.append({"end": year, "year": Period.ending(year, 6).fy, "before": Period.ending(year - 1, 6).fy, "estimate": estimate, "budget": card["budget"], "spent": spent, "gap": self.gap(estimate),
                              "rise": {k: (v / estimate.base - 1) * 100 for k, v in
                                       (("low", estimate.low), ("middle", estimate.middle), ("high", estimate.high), ("budget", card["budget"]))}})
        if not years:
            return None
        year = years[-1]["end"] + 1
        ahead = self.school(place, year) if year - 1 == max(self.cards[place]) else None
        if ahead:
            years.append({"end": year, "year": Period.ending(year, 6).fy, "before": Period.ending(year - 1, 6).fy, "estimate": ahead, "budget": None, "spent": None, "gap": self.next_gap(ahead),
                          "rise": {k: (v / ahead.base - 1) * 100 for k, v in (("low", ahead.low), ("middle", ahead.middle), ("high", ahead.high))}})
        ends = [v for y in years for v in y["rise"].values()]
        low, high = min(0, *ends), max(ends)
        at = lambda v: 2 + 96 * (v - low) / (high - low)
        for y in years:
            y["at"] = {k: at(v) for k, v in y["rise"].items()}
        closed = max((y for y in self.spent[place] if y in self.cards[place]), default=None)
        over = None
        if closed:
            spent, budget = sum(self.spent[place][closed].values()), self.cards[place][closed]["budget"]
            # A sudden transfer to another fund, usually for a building project, is not a running cost.
            moved = max(0, self.spent[place][closed].get("transfers", 0) - self.spent[place].get(closed - 1, {}).get("transfers", 0))
            if spent - moved > budget * (1 + OVERSPENT / 100):
                over = {"year": Period.ending(closed, 6).fy, "end": closed, "spent": spent, "more": spent - moved - budget, "moved": moved}
        stated = [{"year": Period.ending(int(r["budget_year"][:4]) + 1, 6).fy, "gap": float(r["gap"]) if r["gap"] else None, "note": r["note"], "news": r["kind"] == "news",
                   "percent": float(r["rollover_percent"]) if r["rollover_percent"] else None, "link": r["source"]}
                  for r in self.stated if r["place"] == place and (r["gap"] or r["rollover_percent"])]
        ranges = {y["year"]: y["rise"] for y in years}
        for s in stated:  # say where the district's own figure falls against ours, above all when ours missed
            ours = ranges.get(s["year"]) if s["percent"] is not None else None
            s["against"] = None if not ours else "above" if s["percent"] > ours["high"] else "below" if s["percent"] < ours["low"] else "inside"
        return {"years": years[::-1], "last": [y for y in years if y["budget"]][-1], "next": years[-1] if ahead else None, "rows": self._rows(years[-1]["estimate"].parts), "over": over, "stated": stated, "dependent": place in self.dependent, "bus": self.bus_contracts.get(place)}

    def municipal_page(self, place: str) -> dict | None:
        """Benefits only: for pay and purchases the method does no better than assuming inflation."""
        years = []
        newest = max(self.municipal[place], default=0)
        for year in range(FIRST_MUNICIPAL, max(newest + 1, self.coming(place, newest)) + 1):
            estimate = self.municipality(place, year)
            if estimate and (parts := self.benefits(estimate)):
                base, month = sum(p["base"] for p in parts), self.ends[place, newest].month
                low, middle, high = together(parts, WIDER_BENEFITS)
                spent = self.municipal[place].get(year)
                years.append({"year": Period.ending(year, month).fy, "before": Period.ending(year - 1, month).fy, "before_end": year - 1, "ahead": year > newest + 1, "base": base, "low": low, "middle": middle, "high": high,
                              "growth": (middle / base - 1) * 100, "parts": parts, "spent": sum(spent.get(p, 0) for p in BENEFITS) if spent else None})
        if not years:
            return None
        reported = [y for y in years if not y["ahead"]]
        return {"years": years[::-1], "last": reported[-1], "ahead": years[len(reported):], "rows": self._rows(years[-1]["parts"])}

    def coming(self, place: str, newest: int) -> int:
        """The first fiscal year still to start, by the newest month of prices on file, if the last reported year is near enough."""
        if (place, newest) not in self.ends:
            return 0
        year, month = max(self.prices)
        coming = year + 1 + (month > self.ends[place, newest].month)
        return coming if coming <= newest + 3 else 0

    def export(self, path: Path) -> None:
        """Every estimate by part, as a table."""
        with path.open("w", newline="") as handle:
            out = csv.writer(handle, lineterminator="\n")
            out.writerow(["place", "year_ending", "part", "last_year", "low", "middle", "high", "how", "source"])
            for places, estimate_for, wanted in ((self.cards, self.school, None), (self.municipal, self.municipality, BENEFITS)):
                for place in sorted(places):
                    newest = max(places[place])
                    for year in range(FIRST_SCHOOL, max(newest + 1, 0 if wanted is None else self.coming(place, newest)) + 1):
                        estimate = estimate_for(place, year)
                        for p in estimate.parts if estimate else []:
                            if wanted is None or p["part"] in wanted:
                                out.writerow([place, year, NAMES[p["part"]], *(round(p[k]) for k in ("base", "low", "next", "high")), p["why"], self.link(p["source"])])
