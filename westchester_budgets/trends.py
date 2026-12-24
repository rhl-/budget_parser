"""Charts of how one government's figures changed, one question to a chart.

Every year is drawn over its real dates, in the dollars of that year. A dashed line shows what the first year's
figure would have become if it had only kept up with consumer prices. The sentences are made here too.
"""
from __future__ import annotations

import csv
import json
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path

from .cites import cited
from .costs import BUYS, buys
from .headcount import steady
from .model import Model, Period
from .prices import average, load
from .words import listing, money

NEW_YORK_CITY = "300000"  # so large that it would hide every other district in a state total
SLIVER = 0.01  # the least share of a municipality's school tax for a district's growth to be quoted
FEWEST = 5  # years a chart needs before it can show a trend
STEP = 0.2  # a levy that moves more than this in a year was probably counted in another way
LEAP = 0.3  # the same, for a government's total spending or revenue
SMALL = 0.002  # a cost under this share of a district's spending has no meaningful growth rate
SHOWN = 7  # groups that get a chart of their own; the rest are added together


def growth(new: float, old: float) -> str:
    change = round((new / old - 1) * 100)
    return f"rose {change}%" if change > 0 else f"fell {-change}%" if change else "barely changed"


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


class Trends:
    def __init__(self, data: Path, model: Model, prices: dict):
        self.model, self.prices = model, prices

        def rows(name):
            with (data / name).open(newline="") as handle:
                yield from csv.DictReader(handle)

        self.general = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))  # district code: group: year: amount
        for r in rows("accounts/spending.csv"):
            self.general[r["beds_code"]][buys(r["account"])][int(r["year"])] += float(r["amount"])
        self.teachers = defaultdict(dict)
        for r in rows("staff.csv"):
            if r["group"] == "Classroom Teachers" and r["fte"]:
                self.teachers[r["beds_code"]][int(r["school_year"][:4]) + 1] = (float(r["fte"]), float(r["average_pay_per_fte"]))

        self.districts = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))  # the whole state, as in `general`
        for r in rows("accounts/statewide.csv"):
            self.districts[r["beds_code"]][r["cost"]][int(r["year"])] = int(r["amount"])
        headcounts = defaultdict(dict)
        for r in rows("school_headcount.csv"):
            headcounts[r["beds_code"]][int(r["school_year"][:4]) + 1] = float(r["fte"])
        self.employees = {d: steady(counts) for d, counts in headcounts.items()}
        self.public_health = load(data / "public_health_costs.csv")
        self.caps = defaultdict(lambda: defaultdict(list))  # district code: year: what each card says, oldest card first
        for r in rows("tax_cap.csv"):
            self.caps[r["beds_code"]][int(r["school_year"][:4]) + 1].append(
                {"card": r["filed_for"], **{k: int(r[k]) for k in ("budget", "levy", "exclusions", "limit", "levy_counted")}})

    # Pieces

    def inflation(self, first: Period, last: Period) -> float:
        return average(self.prices, last.start, last.end) / average(self.prices, first.start, first.end)

    def panel(self, title: str, values: dict[int, float], month: int, unit: str = "$", priced: bool = True, fact: str = "") -> dict:
        """One small chart. `values` is by the year a fiscal year ends in; `month` is the month it ends in."""
        years = [(Period.ending(y, month), v) for y, v in sorted(values.items())]
        first = years[0][0]
        line = [{"start": p.start.isoformat(), "end": p.end.isoformat(), "label": p.fy, "dates": p.dates, "value": round(v, 2),
                 **({"prices": round(years[0][1] * self.inflation(first, p))} if priced else {})} for p, v in years]
        return {"title": title, "unit": unit, "years": line, "fact": fact, "first": years[0], "last": years[-1]}

    def chart(self, id_: str, title: str, lead: str, panels: list[dict], note: str = "", same: bool = True, total: str = "", cites: tuple = (), **more) -> dict:
        """Charts side by side, with a table of every figure. `total` names what the panels of a year add up to."""
        labels = {y["end"]: y["label"] for p in panels for y in p["years"]}
        ends = sorted({y["end"][:4] for p in panels for y in p["years"]}, reverse=True)
        table = []
        for end in ends:
            cells = [next((y for y in p["years"] if y["end"][:4] == end), None) for p in panels]
            names = list(dict.fromkeys(labels[c["end"]] for c in cells if c))
            table.append({"year": " / ".join(names), "sum": f"{total}|{end}" if total else "", "amounts": [round(c["value"]) for c in cells if c],
                          "cells": [{"value": c["value"], "unit": p["unit"], "fact": p["fact"] and f"{p['fact']}|{end}"} if c else None
                                    for c, p in zip(cells, panels)]})
        shown = [{k: p[k] for k in ("title", "unit", "years")} for p in panels]
        return {"id": id_, "title": title, "lead": lead, "note": note, "same": same, "heads": [p["title"] for p in panels], "table": table,
                "measure": "Actual dollars", "cites": cited(*cites), "priced": any("prices" in p["years"][0] for p in panels), "data": json.dumps({"same": same, "panels": shown}), **more}

    def grew(self, p: dict) -> str:
        return growth(p["last"][1], p["first"][1])

    def prices_rose(self, panels: list[dict]) -> str:
        rises = sorted({round((self.inflation(p["first"][0], p["last"][0]) - 1) * 100) for p in panels})
        return f"Inflation (CPI, New York area) was {' to '.join(f'{r}%' for r in dict.fromkeys((rises[0], rises[-1])))}"

    # Questions

    def tax(self, where: str, payees: list[tuple[str, str]]) -> dict | None:
        """Dollars raised, by who gets them. Each payee comes with the municipality the tax is raised in."""
        several = sum(self.model.governments[payee].kind == "school" for payee, _ in payees) > 1
        panels, told, warnings, abrupt = [], [], [], []
        newest = {p: self.model.raised[p][max(self.model.raised[p])] for p in payees if self.model.raised.get(p) and self.model.governments[p[0]].kind == "school"}
        slivers = 0  # districts that reach only slightly into the municipality, whose growth says little about it
        schools = []  # one entry for each district, told together when there are several
        for payee, town in payees:
            g = self.model.governments[payee]
            years = self.model.raised.get((payee, town))
            if len(years or ()) < FEWEST:
                continue
            name, who = g.kind.capitalize(), f"the {g.kind}"
            if g.kind == "school":
                name, who = (g.title, g.title) if several else ("Schools", "schools")
            panels.append(self.panel(name, years, g.year_ends, fact=f"raised|{payee}|{town}"))
            text, span, warning = self.since_step(panels[-1], who)
            if several and newest.get((payee, town), 0) < SLIVER * sum(newest.values()) and g.kind == "school":
                slivers += 1
                continue
            if text:
                (schools if several and g.kind == "school" else told).append((text, span))
            else:
                abrupt.append(who)
            if warning:
                warnings.append(warning)
        if not panels:
            return None
        spans = [span for _, span in (*told, *schools)]
        lead = f"Property tax raised in {where} {listing([text for text, _ in told], 'and')}." if told else ""
        lead += self.together(schools, slivers) if schools else ""
        lead += f" The figures for {listing(abrupt, 'and')} change too abruptly to give a rate." if abrupt and spans else ""
        lead = (f"{lead.strip()} {self.prices_rose(spans)} over the same years." if spans
                else f"The property tax figures for {where} change too abruptly to give one rate of growth.")
        aside = " ".join(warnings)
        if len(warnings) == 1:
            lead, aside = f"{lead} {aside}", ""
        note = ("These are the dollars raised from all property in the municipality, before any one home's share."
                + (" The county's figure is the one in the state's table, which is more than the county's tax rate explains."
                   if any(self.model.governments[p].kind == "county" for p, _ in payees) else ""))
        note += "".join(self.disagreement(payee, town) for payee, town in payees)
        note += f" {aside}" if aside else ""
        reported = any(self.disagreement(payee, town) for payee, town in payees)
        return self.chart("tax", "How has the property tax changed?", lead, panels, note, cites=("levies", *(("cap",) if reported else ()), "cpi"))

    def together(self, schools: list[tuple[str, dict]], slivers: int) -> str:
        """The range of growth in several districts' taxes, in one sentence."""
        rises = sorted(round((s["last"][1] / s["first"][1] - 1) * 100) for _, s in schools)
        spans = sorted((s["first"][0].end, s["first"][0].fy, s["last"][0].fy) for _, s in schools)
        later = ", or from a later year for some" if spans[0][0] != spans[-1][0] else ""
        who = f"the {len(schools)} school districts" if len(schools) > 1 else "one school district"
        if slivers:
            who += f" that each raise at least {SLIVER:.0%} of the school tax here"
        return f" For {who}, the change was {' to '.join(f'{r:+d}%' for r in dict.fromkeys((rises[0], rises[-1])))} ({spans[0][1]} to {spans[0][2]}{later})."

    def since_step(self, p: dict, who: str) -> tuple[str, dict | None, str]:
        """(how much a levy grew, the years that covers, a warning). Growth is counted from after the last step in the series."""
        years = [(date.fromisoformat(y["end"]).year, y["label"], y["value"]) for y in p["years"]]
        steps = [(i, b[2] / a[2] - 1, a[1], b[1]) for i, (a, b) in enumerate(zip(years, years[1:]), 1) if abs(b[2] / a[2] - 1) > STEP]
        month = p["first"][0].end.month
        at = lambda i: (Period.ending(years[i][0], month), years[i][2])
        start = steps[-1][0] if steps else 0
        warning = ""
        if steps:
            moves = listing([f"{'up' if size > 0 else 'down'} {abs(size):.0%} in {after}" for _, size, _, after in steps], "and")
            warning = (f"The state's figure for {who} moves sharply ({moves}). That can be a change in what the state counted, not in what people paid"
                       + (f", so its growth here is measured from {years[start][1]}." if len(years) - start >= FEWEST else "."))
        if len(years) - start < FEWEST:
            return "", None, warning
        span = {"first": at(start), "last": at(-1)}
        return f"{self.grew(span)} for {who} ({years[start][1]} to {years[-1][1]})", span, warning

    def disagreement(self, payee: str, town: str) -> str:
        """Says so when the state's levy table and the district's own report differ, since that bends the line."""
        g = self.model.governments[payee]
        if g.kind != "school" or len([t for p, t in self.model.raised if p == payee]) != 1:
            return ""
        table = self.model.raised.get((payee, town), {})
        reported = {y: cards[-1]["levy"] for y, cards in self.caps.get(g.codes["beds_code"][:6], {}).items()}
        gaps = {y: table[y] - v for y, v in sorted(reported.items()) if y in table}
        off = [y for y, gap in gaps.items() if abs(gap) > 0.01 * reported[y]]
        if not off:
            return ""
        label = lambda y: Period.ending(y, g.year_ends).fy
        sizes = sorted(abs(gaps[y]) for y in off)
        later = [y for y in gaps if y > off[-1]]
        same = f" From {label(later[0])} the two agree within 1%, so a rise measured from before then may be shown {'smaller' if gaps[off[0]] > 0 else 'larger'} than it was." if later else ""
        when = f"the {len(off)} years from {label(off[0])} to {label(off[-1])}" if len(off) > 1 else label(off[0])
        amounts = listing(list(dict.fromkeys((money(sizes[0]), money(sizes[-1])))), "to")
        return (f" For {when}, the state's table has the levy for {g.title} {amounts}{' a year' if len(off) > 1 else ''} "
                f"{'higher' if gaps[off[0]] > 0 else 'lower'} than the district reported in its tax cap filings.{same}")

    def groups(self, section: dict, month: int) -> list[tuple[str, dict[int, float]]]:
        """The largest groups of a revenue or spending table, by year, and everything else together."""
        ends = [section["end"], *(y["end"] for y in section["past"])]
        rows = [(g["name"], dict(zip(ends, [g["now"], *g["past"]]))) for g in section["groups"]]
        if len(rows) > SHOWN + 1:
            rest = [values for _, values in rows[SHOWN:]]
            rows = rows[:SHOWN] + [("Everything else", {y: sum(v[y] for v in rest) for y in ends})]
        return rows

    def money_in(self, place: str, revenue: dict | None) -> dict | None:
        if not revenue or len(revenue["past"]) + 1 < FEWEST:
            return None
        month = self.model.governments[place].year_ends
        rows = self.groups(revenue, month)
        first, last = min(rows[0][1]), max(rows[0][1])
        totals = {y: sum(v[y] for _, v in rows) for y in (first, last)}
        largest = sorted((r for r in rows if r[0] != "Everything else"), key=lambda r: -r[1][last])[:2]
        lead = " ".join(f"{name} went from {v[first] / totals[first]:.0%} of revenue in {Period.ending(first, month).fy} to "
                        f"{v[last] / totals[last]:.0%} in {Period.ending(last, month).fy}." for name, v in largest)
        return self.chart("money", "Where has the money come from?", lead, [self.panel(n, v, month) for n, v in rows], total=f"revenue|{place}",
                          note="Actual revenue of all funds, reported to the State Comptroller. Property tax here is what was reported as revenue, "
                               "which can differ from the amount levied." + self.leaps(revenue, month), cites=("comptroller", "cpi"))

    def leaps(self, section: dict, month: int) -> str:
        """Names the years a total jumped, since a reader cannot tell a building project from a change in reporting."""
        totals = dict([(section["end"], section["total"]), *zip((y["end"] for y in section["past"]), section["past_total"])])
        years = sorted(totals)
        big = [f"{'up' if totals[b] > totals[a] else 'down'} {abs(totals[b] / totals[a] - 1):.0%} in {Period.ending(b, month).fy}"
               for a, b in zip(years, years[1:]) if b == a + 1 and abs(totals[b] / totals[a] - 1) > LEAP]
        return f" The total moved sharply in some years: {listing(big, 'and')}. The reports do not say why." if big else ""

    def rise(self, what: str, totals: dict[int, float], month: int) -> str:
        first, last = Period.ending(min(totals), month), Period.ending(max(totals), month)
        old, new = totals[min(totals)], totals[max(totals)]
        rise = round((self.inflation(first, last) - 1) * 100)
        return f"{what} went from {money(old)} in {first.fy} to {money(new)} in {last.fy}. It {growth(new, old)}, while inflation (CPI, New York area) was {rise}%."

    def overview(self, where: str, payees: list[tuple[str, str]]) -> list[dict]:
        return [c for c in (self.tax(where, payees),) if c]

    def municipality(self, place: str, spending: dict, revenue: dict | None) -> list[dict]:
        g = self.model.governments[place]
        return [c for c in (self.tax(where(g.title), [(place, place)]), self.money_in(place, revenue), self.spent(place, spending)) if c]

    def spent(self, place: str, spending: dict) -> dict | None:
        """Actual spending by the comptroller's categories, for a government that has no finer accounts."""
        g = self.model.governments[place]
        if len(spending["past"]) + 1 < FEWEST:
            return None
        rows = self.groups(spending, g.year_ends)
        years = rows[0][1]
        notes = [note for (who, _, figure), note in self.model.issues.items() if (who, figure) == (place, "categories")]
        return self.chart("spent", "What has the money been spent on?",
                           self.rise("Actual spending", {y: sum(v[y] for _, v in rows) for y in years}, g.year_ends),
                           [self.panel(n, v, g.year_ends) for n, v in rows], total=f"spending|{place}",
                           note="Actual spending of all funds, reported to the State Comptroller. It includes building projects, "
                                "so a category can jump for a few years and fall back." + self.leaps(spending, g.year_ends) + "".join(f" {n}" for n in notes),
                          cites=("comptroller", "cpi"))

    def school(self, place: str, spending: dict, revenue: dict | None) -> list[dict]:
        g = self.model.governments[place]
        beds = g.codes["beds_code"]
        if len({y for v in self.general.get(beds, {}).values() for y in v}) < FEWEST:  # the special districts do not file by account
            return [c for c in (self.money_in(place, revenue), self.spent(place, spending)) if c]
        towns = [t for p, t in self.model.raised if p == place]
        general = self.general[beds]
        years = sorted({y for v in general.values() for y in v})
        values = {k: {y: general[k].get(y, 0) for y in years} for k in BUYS}
        totals = {y: sum(v[y] for v in values.values()) for y in years}
        order = sorted((k for k in BUYS if any(values[k].values())), key=lambda k: -values[k][years[-1]])
        first, last = Period.ending(years[0], 6), Period.ending(years[-1], 6)
        rise = self.inflation(first, last) - 1
        added = sorted(({"name": BUYS[k], "added": v[years[-1]] - v[years[0]], "prices": v[years[0]] * rise} for k, v in values.items() if k in order),
                       key=lambda r: -r["added"])
        most = max(max(r["added"], r["prices"]) for r in added)
        bars = [{**r, "width": max(r["added"], 0) / most * 100, "mark": max(r["prices"], 0) / most * 100} for r in added]
        bought = self.chart("buys", "What do the schools' dollars buy?", self.rise("General fund spending", totals, 6),
                            [self.panel(BUYS[k], values[k], 6) for k in order], total=f"general|{place}", bars=bars, since=first.fy,
                            note="Accounts are grouped by what they pay for, not by department, so a cost that moves between departments stays in one group. "
                                 "The grouping is this project's, made from the state's account codes.", cites=("accounts", "cpi"))
        charts = [self.tax(where(self.model.governments[t].title), [(place, t)]) for t in towns[:1] if len(towns) == 1]
        return [c for c in (*charts, self.cap(place, beds), self.money_in(place, revenue), bought, *self.elsewhere(place, beds), self.staff(place, beds, values["pay"]), self.peers(place)) if c]

    def cap(self, place: str, beds: str) -> dict | None:
        """How the levy and the budget moved each year, beside the most the tax cap allowed the levy to move."""
        years = {y: cards[-1] for y, cards in sorted(self.caps.get(beds[:6], {}).items())}
        if len(years) < FEWEST:
            return None
        label = {y: Period.ending(y, 6).fy for y in years}
        rows = []
        for y, c in years.items():
            before = years.get(y - 1)
            most = allowed(c)
            rows.append({"year": label[y], "end": y, "budget": c["budget"], "levy": c["levy"], "most": most, "room": c["limit"] - c["levy_counted"],
                         "stands": stands(c), "moves": before and {k: (v / before[b] - 1) * 100 for k, v, b in (
                             ("levy", c["levy"], "levy"), ("most", most, "levy"), ("budget", c["budget"], "budget"))}})
        moves = [v for r in rows if r["moves"] for v in r["moves"].values()]
        low, high = min(0, *moves), max(moves) * 1.05  # room for the last mark
        for r in rows:
            if r["moves"]:
                r["at"] = {k: (v - low) / (high - low) * 100 for k, v in r["moves"].items()}
        first, last = rows[0], rows[-1]
        counts = [f"{word} its cap in {n}" for word in ("at", "under", "over") if (n := sum(side(c) == word for c in years.values()))]
        lead = (f"From {first['year']} to {last['year']}, the budget {growth(last['budget'], first['budget'])} and the property tax levy "
                f"{growth(last['levy'], first['levy'])}. Of those {len(rows)} years, the levy was {listing(counts, 'and')}.")
        changed = []
        for y, cards in sorted(self.caps[beds[:6]].items()):
            old, new = cards[0], cards[-1]
            if stands(old) != stands(new):
                what = [f"the {name} from {money(a)} to {money(b)}" for name, a, b in (
                    ("levy", old["levy"], new["levy"]), ("most the cap allowed", allowed(old), allowed(new))) if a != b]
                changed.append(f"For {label[y]}, the report filed before the vote had the levy {stands(old)}. The next year's report changed "
                               f"{listing(what, 'and')}, which puts it {stands(new)}.")
        pending = f"FY{years[max(years)]['card']}" == label[max(years)]
        return {"id": "cap", "title": "How have the budget and tax levy moved compared with the tax cap?", "lead": lead, "cap": rows[::-1], "zero": -low / (high - low) * 100,
                "changed": changed, "pending": last["year"] if pending else "", "place": place,
                "note": "The tax cap limits the levy, which is the total property tax a district raises, and not its budget. The most it allows is worked out for each district "
                        "and year, with some costs left out, so it is not always 2%. A levy over the cap needs 60% of the vote. "
                        "These are the figures the district reported to the State Education Department.", "cites": cited("cap")}

    def elsewhere(self, place: str, beds: str) -> list[dict]:
        """How each cost grew here, in the other Westchester districts and across the state, and health insurance more closely."""
        beds = beds[:6]
        own = self.districts.get(beds)
        if not own:
            return []
        years = sorted(own["pay"])
        a, b = years[0], years[-1]
        first, last = (Period.ending(y, 6).fy for y in (a, b))
        complete = [d for d, costs in self.districts.items() if d != NEW_YORK_CITY and all(costs["pay"].get(y) for y in years)]
        groups = {"here": [beds], "county": [d for d in complete if d[:2] == beds[:2] and d != beds], "state": complete}
        names = {"here": place, "county": f"besides {place}", "state": "state"}
        added = {g: {c: {y: sum(self.districts[d][c].get(y, 0) for d in members) for y in years} for c in BUYS} for g, members in groups.items()}
        rise = lambda g, c: (added[g][c][b] / added[g][c][a] - 1) * 100
        rows = [{"name": BUYS[c], "cost": c, **{g: rise(g, c) for g in groups}} for c in BUYS if c != "transfers" and all(added[g][c][a] > SMALL * sum(added[g][k][a] for k in BUYS) for g in groups)]
        rows.sort(key=lambda r: -r["here"])
        low, high = min(0, *(r[g] for r in rows for g in groups)), max(r[g] for r in rows for g in groups) * 1.05
        for r in rows:
            r["at"] = {g: (r[g] - low) / (high - low) * 100 for g in groups}
        health = next(r for r in rows if r["cost"] == "health")
        ahead = sum(added["here"]["health"][b] / added["here"]["health"][a] < self.districts[d]["health"][b] / self.districts[d]["health"][a]
                    for d in groups["county"] if self.districts[d]["health"].get(a))
        lead = (f"From {first} to {last}, total health insurance spending {growth(100 + health['here'], 100)} here, compared with {health['county']:.0f}% in the other Westchester districts "
                f"and {health['state']:.0f}% across the state. Here it was the {ordinal(ahead + 1) + ' ' if ahead else ''}largest increase of the "
                f"{len(groups['county']) + 1} Westchester districts.")
        covers = (f"The state is the {len(complete)} districts outside New York City that reported every year, added together. Westchester is the other "
                  f"{len(groups['county'])} districts in the county.")
        compared = {"id": "elsewhere", "title": "Which costs rose faster here than in other districts?", "lead": lead, "elsewhere": rows, "zero": -low / (high - low) * 100,
                    "span": f"{first} to {last}", "place": place,
                    "note": f"General fund spending in total, not adjusted for the number of staff or students, so growth in either also raises it. Transfers to other funds are left out, because one building project can multiply them.", "cites": cited("accounts")}
        hundred = [self.panel(name, {y: v / added[g]["health"][a] * 100 for y, v in added[g]["health"].items()}, 6, "$1", fact=f"health100|{names[g]}")
                   for g, name in (("here", "This district"), ("county", "Other Westchester districts"), ("state", "New York State, outside New York City"))]
        nation = {y: average(self.public_health, (p := Period.ending(y, 6)).start, p.end, quarters=True) for y in years}
        if all(nation.values()):
            hundred.append(self.panel("State and local governments nationwide, for each hour worked", {y: v / nation[a] * 100 for y, v in nation.items()}, 6, "$1", fact="health100|nation"))
        ends = [f"${p['last'][1]:,.0f} {where_}" for p, where_ in zip(hundred, ("here", "in the other Westchester districts", "across the state", "for state and local governments nationwide"))]
        against = self.chart("health", "How fast has total health insurance spending grown?",
                             f"For every $100 spent on health insurance in {first}, the cost in {last} was {listing(ends, 'and')}. "
                             f"Keeping up with inflation (CPI, New York area) would have made it ${100 * self.inflation(hundred[0]['first'][0], hundred[0]['last'][0]):,.0f}.",
                             hundred, "District figures are total spending, not adjusted for the number of staff, retirees or students, so they also rise when more people are covered. "
                                      "The national figure is what state and local governments, schools included, pay for each hour worked, "
                                      "from the Bureau of Labor Statistics, so it does not rise with the number of staff. The two are not the same measure.", measure=f"What $100 in {first} became", cites=("accounts", "health", "cpi"))
        ratio = [self.panel(name, {y: added[g]["health"][y] / added[g]["pay"][y] * 100 for y in years}, 6, "$1", False, f"healthpay|{names[g]}")
                 for g, name in (("here", "This district"), ("county", "Other Westchester districts"), ("state", "New York State, outside New York City"))]
        spoken = [f"${p['first'][1]:.0f} to ${p['last'][1]:.0f} {where_}, {growth(p['last'][1], p['first'][1]).replace('rose', 'up').replace('fell', 'down')}"
                  for p, where_ in zip(ratio, ("here", "in the other Westchester districts", "across the state"))]
        per_pay = self.chart("healthpay", "How does health insurance compare, for every $100 of pay?",
                             f"From {first} to {last}, health insurance for every $100 of pay went from {'; '.join(spoken[:-1])}; and {spoken[-1]}.", ratio,
                             "Dividing by pay takes out most of the effect of having more or fewer staff. "
                             "It does not adjust for pay levels: where pay is higher, the same insurance is a smaller share. "
                             f"It also rises with the number of retirees a district insures, and falls when employees pay more of the premium. {covers}", cites=("accounts",))
        return [chart for chart in (per_pay, self.per_employee(beds, complete, names | {"state": f"state with {place}"}), against, compared) if chart]

    def per_employee(self, beds: str, complete: list[str], names: dict[str, str]) -> dict | None:
        """Health insurance divided by everyone employed. Each group holds the same districts every year."""
        mine = self.employees.get(beds, {})
        years = sorted(y for y in mine if self.districts[beds]["health"].get(y))
        if len(years) < FEWEST:
            return None
        counted = [d for d in complete if all(y in self.employees.get(d, {}) and self.districts[d]["health"].get(y) for y in years)]
        groups = {"here": [beds], "county": [d for d in counted if d[:2] == beds[:2] and d != beds], "state": counted}
        panels = [self.panel(name, {y: sum(self.districts[d]["health"][y] for d in groups[g]) / sum(self.employees[d][y] for d in groups[g]) for y in years},
                             6, "$1", fact=f"healthstaff|{names[g]}")
                  for g, name in (("here", "This district"), ("county", "Other Westchester districts"), ("state", "New York State, outside New York City"))]
        spoken = [f"${p['first'][1]:,.0f} to ${p['last'][1]:,.0f} {where_} ({growth(p['last'][1], p['first'][1]).replace('rose', 'up').replace('fell', 'down')})"
                  for p, where_ in zip(panels, ("here", "in the other Westchester districts", "across the state"))]
        first, last = (Period.ending(y, 6).fy for y in (years[0], years[-1]))
        dropped = [Period.ending(y, 6).fy for y in range(years[0], years[-1]) if y not in years]
        left_out = f" {listing(dropped, 'and')} {'is' if len(dropped) == 1 else 'are'} left out, because the count this district filed is far out of line with the years beside it." if dropped else ""
        return self.chart("healthstaff", "How does health insurance compare, for every employee?",
                          f"From {first} to {last}, health insurance spending for each employee, counted as full-time, went from {'; '.join(spoken[:-1])}; and {spoken[-1]}.", panels,
                          "This is not what one employee's insurance costs. The spending also covers retirees, who are not in the count of employees, and two half-time employees count as one. "
                          f"Employees are everyone the district employs, from teachers to custodians, as filed with the federal government.{left_out} "
                          f"Counts from before FY2018-19 are not used, because some districts' swing too much from year to year. "
                          f"The state is the {len(counted)} districts outside New York City with a usable count in every year shown, and Westchester is the other {len(groups['county'])} in the county.",
                          measure="Health insurance for each employee", cites=("accounts", "headcount", "cpi"))

    def staff(self, place: str, beds: str, pay: dict[int, float]) -> dict | None:
        teachers = self.teachers.get(beds[:6], {})
        students = {y: self.model.counts.get((place, "students, with charter schools", y)) for y in teachers}
        usable = steady({y: fte for y, (fte, _) in teachers.items()})
        years = [y for y in sorted(teachers) if y in pay and students[y] and y in usable]
        if len(years) < FEWEST:
            return None
        gone = [Period.ending(y, 6).fy for y in sorted(set(teachers) - set(usable))]
        dropped = f" {listing(gone, 'and')} {'is' if len(gone) == 1 else 'are'} left out, because the number of teachers filed is far out of line with the years beside it." if gone else ""
        panels = [self.panel("Pay for all staff, general fund", {y: pay[y] for y in years}, 6),
                  self.panel("Average pay of a full-time teacher", {y: teachers[y][1] for y in years}, 6, "$1", fact=f"teacherpay|{place}"),
                  self.panel("Teachers, counted as full-time", {y: teachers[y][0] for y in years}, 6, "n", False, f"teachers|{place}"),
                  self.panel("Students", {y: students[y] for y in years}, 6, "n", False, f"heads|{place}")]
        span = f"From {panels[0]['first'][0].fy} to {panels[0]['last'][0].fy}"
        lead = (f"{span}, pay for all staff {self.grew(panels[0])}. Average teacher pay {self.grew(panels[1])}, the number of teachers {self.grew(panels[2])} "
                f"and the number of students {self.grew(panels[3])}. {self.prices_rose(panels[:1])}.")
        return self.chart("pay", "Is pay growing because of more staff or higher pay?", lead, panels, same=False,
                          note="The state counts teachers and other professional staff, not aides, custodians or office staff, while pay for all staff covers everyone. "
                               "Average pay also falls when new teachers replace senior ones. A jump in one year can be a change in how staff were reported." + dropped, cites=("accounts", "staff", "comptroller", "cpi"))

    def peers(self, place: str) -> dict | None:
        """General fund spending per student, beside every district that serves all grades."""
        each = {}
        for g in self.model.governments.values():
            general = self.general.get(g.codes["beds_code"]) if g.codes["beds_code"] else None
            if general and any(n for (d, who, _), n in self.model.counts.items() if d == g.id and who == "high school students"):
                heads = {y: self.model.counts.get((g.id, "students, with charter schools", y)) for y in {y for v in general.values() for y in v}}
                each[g.id] = {y: sum(v.get(y, 0) for v in general.values()) / n for y, n in heads.items() if n}
        if len(each.get(place, ())) < FEWEST:  # it sends its older students elsewhere, so its cost per student is not comparable
            return None
        years = sorted(each[place])
        each = {k: v for k, v in each.items() if set(years) <= set(v)}
        middle = {y: statistics.median(v[y] for v in each.values()) for y in years}
        labels = [Period.ending(y, 6).fy for y in years]
        rank = lambda y: sorted(v[y] for v in each.values()).index(each[place][y]) + 1
        a, b = years[0], years[-1]
        title = lambda k: self.model.governments[k].title
        lead = (f"This district's general fund spent ${each[place][a]:,.0f} per student in {labels[0]}, {ordinal(rank(a))} lowest of {len(each)} districts. "
                f"In {labels[-1]} it spent ${each[place][b]:,.0f}, {ordinal(rank(b))} lowest. The middle district spent ${middle[b]:,.0f}.")
        lines = [{"name": title(k), "values": [round(v[y]) for y in years], "own": k == place} for k, v in each.items()]
        lines.sort(key=lambda r: -r["values"][-1])
        return {"id": "peers", "title": "How does spending per student compare?", "lead": lead, "peers": lines, "years": labels,
                "middle": [round(middle[y]) for y in years],
                "data": json.dumps({"years": labels, "lines": lines, "middle": [round(middle[y]) for y in years]}),
                "note": "Every district that serves all grades, with the same fiscal year and the same state account codes. Students include those in charter schools, whose tuition "
                        "the district pays. Spending per student also rises when there are fewer students, even if spending does not.",
                "cites": cited("accounts", "comptroller")}


def allowed(card: dict) -> int:
    """The levy that would have been exactly at the cap. The filed exclusions are not used, since some do not match the filed levy."""
    return card["levy"] + card["limit"] - card["levy_counted"]


def side(card: dict) -> str:
    room = card["limit"] - card["levy_counted"]
    return "at" if abs(room) < 1000 else "under" if room > 0 else "over"


def stands(card: dict) -> str:
    """'at the cap' or '$3.4 million under the cap'."""
    room, word = card["limit"] - card["levy_counted"], side(card)
    return "at the cap" if word == "at" else f"{money(abs(room))} {word} the cap"


def where(title: str) -> str:
    """'City of New Rochelle' is 'New Rochelle' when it is a place and not a government."""
    return title.partition(" of ")[2] or title
