"""Adopted budgets against what was spent, by category and year.

Both sides are the general fund only, for the same dates, grouped by the same state function codes: the budget from a place's own
book, the spending from its yearly report to the state. Three things can look like overspending and are not, so they are kept apart:

- Debt payments and transfers to other funds are one row, left out of the total. Surplus moved to a building fund is not a cost,
  and places budget a debt payment here but report it as a transfer to a debt fund.
- Money a budget sets aside without saying what for is its own row, because it is spent under the other headings.
- Some places budget a cost under one heading and report it under another. Two headings that miss in opposite directions by similar
  amounts, year after year, are joined. Where it happens in a single year, that year is marked and not counted.
"""
from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import median

from . import bond_budgets
from .model import Model, Period, read_csv
from .municipal_pdf import general_fund
from .words import listing

OVER = 2  # percent above budget before a category counts as over
SMALL = 0.01  # a category that is this share of the budget, in every year, is not worth a row of its own
SIMILAR = 1 / 3  # two misses are alike when the smaller is at least this share of the larger
FAR = 0.2  # a department seldom misses its own budget by this share year after year, so a pair needs one that does
USUALLY = 0.6  # of the years
MOVED = 0.5  # in one year: off by this share of its budget, with a like amount missing elsewhere
NOTICED = 0.005  # a heading is named on a page only if it runs over by this share of the whole budget in an average year

MOVES, ASIDE = "Debt payments and transfers to other funds", "Set aside, or not given to a department"
PROGRAMS = "Recreation, libraries, health and community programs"
BOND = {"General Government Support": "General government", "Transportation": "Roads and transportation", "Debt Service": MOVES}  # other names stay as printed
MUNICIPAL = (("199", ASIDE), ("1", "General government"), ("3", "Public safety"), ("5", "Roads and transportation"), ("81", "Sanitation"), ("83", "Water and utilities"),
             ("90", "Employee benefits"), ("9999", ASIDE), ("9", MOVES), ("", ASIDE))
SCHOOL = (("2110", "Classroom teaching"), ("2250", "Special education"), ("2", "Other instruction and student services"), ("1", "Administration, buildings and security"),
          ("5", "Busing"), ("90", "Employee benefits"), ("9", MOVES), ("", "Community programs"))


def municipal(function: str, object_: str) -> str:
    """The heading for one account. Benefits and transfers count as that wherever they are printed, as in the state's reports."""
    kind = object_.lstrip("0")[:1]  # the first digit of a state object code: 8 benefits, 9 transfers
    if kind == "8" and (not function.startswith(("97", "99")) or function == "9999"):
        return "Employee benefits"
    if kind == "9" and function == "9999":
        return MOVES
    if function[:1] in ("4", "6", "7") or function[:1] == "8" and function[:2] not in ("81", "83"):
        return PROGRAMS
    return next(name for prefix, name in MUNICIPAL if function.startswith(prefix))


GROUPS = {"Employee benefits": "Employee benefits", "Transfers to other funds": MOVES, "Debt service": MOVES, "General government": "General government",
          "Public safety": "Public safety", "Transportation": "Roads and transportation", "Sanitation": "Sanitation", "Utilities": "Water and utilities",
          "Other shared costs": ASIDE, "Not coded to a department": ASIDE}


def school(code: str) -> str:
    found = re.search(r"\d{4}", code)
    return next(name for prefix, name in SCHOOL if (found[0] if found else "").startswith(prefix))


def _alike(x: float, y: float) -> bool:
    return x * y < 0 and min(abs(x), abs(y)) >= SIMILAR * max(abs(x), abs(y))


def _pair(years: list[tuple[Counter, Counter]]) -> tuple[str, str] | None:
    """The two headings that look most like one cost filed in two places, or None."""
    names = sorted({n for pair in years for side in pair for n in side} - {MOVES, ASIDE})
    best = None
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if "Employee benefits" in (a, b) and "Public safety" not in (a, b):  # only police and fire budgets commonly hold their own benefits
                continue
            misses = [(spent[a] - plan[a], spent[b] - plan[b], plan[a], plan[b]) for plan, spent in years]
            like = [max(abs(x) / (p or 1), abs(y) / (q or 1)) for x, y, p, q in misses if _alike(x, y)]
            if len(like) >= USUALLY * len(years) and median(like) >= FAR:
                # An amount that nets out is the sign of one cost, so among the pairs alike in the most years, the one that leaves the least is joined first.
                left = sum(abs(x + y) for x, y, *_ in misses) / sum(abs(x) + abs(y) for x, y, *_ in misses)
                score = len(like), -left
                if best is None or score > best[0]:
                    best = score, (a, b)
    return best[1] if best else None


def _rename(years: list[tuple[Counter, Counter]], old: tuple[str, ...], new: str) -> None:
    for pair in years:
        for side in pair:
            side[new] = sum(side.pop(name, 0) for name in old)


def compare(years: list[tuple[Period, Counter, Counter]]) -> dict:
    """Rows by heading and one total, each with every year's budget, spending and difference."""
    sides = [(Counter(plan), Counter(spent)) for _, plan, spent in years]
    joined = []
    small = tuple(sorted(n for n in {n for p in sides for s in p for n in s} - {MOVES, ASIDE, PROGRAMS}
                         if all(s[n] <= SMALL * sum(plan.values()) for plan, spent in sides for s in (plan, spent))))
    if len(small) > 1:
        _rename(sides, small, "Other")
    while pair := _pair(sides):
        new = "; ".join([pair[0], pair[1][:1].lower() + pair[1][1:]])
        _rename(sides, pair, new)
        joined = [j for j in joined if j not in pair] + [new]

    def cell(period, plan, spent, moved=False):
        over = spent - plan
        # A heading with no budget at all is over by any spending.
        return {"year": period.fy, "end": period.end.year, "budget": plan, "spent": spent, "over": over, "percent": over / plan * 100 if plan > 0 else None,
                "moved": moved, "counts": not moved and over > max(plan, 0) * OVER / 100}

    rows, crossed = [], set()  # years when a cost seems to have moved between the total and the transfers left out of it
    for name in {n for p in sides for s in p for n in s}:
        cells = []
        for (period, *_), (plan, spent) in zip(years, sides):
            miss = spent[name] - plan[name]
            others = [spent[n] - plan[n] for n in {*plan, *spent} - {name, ASIDE}]  # money set aside is meant to be spent elsewhere
            moved = (name not in (MOVES, ASIDE) and abs(miss) > max(MOVED * plan[name], NOTICED * sum(plan.values())) and any(_alike(miss, o) for o in others))
            if moved and _alike(miss, spent[MOVES] - plan[MOVES]):
                crossed.add(period)
            cells.append(cell(period, plan[name], spent[name], moved))
        if any(c["budget"] or c["spent"] for c in cells):
            rows.append({"name": name, "years": cells, "apart": name in (MOVES, ASIDE), "joined": name in joined})
    for row in rows:
        row |= summary(row["years"])
    rows.sort(key=lambda r: (r["apart"], r["name"] == MOVES, -max(c["budget"] for c in r["years"])))
    total = [cell(p, *(sum(v for n, v in side.items() if n != MOVES) for side in pair), p in crossed) for (p, *_), pair in zip(years, sides)]
    typical = sum(sum(plan.values()) for plan, _ in sides) / len(sides)
    worst = sorted((r for r in rows if not r["apart"] and r["times"] * 2 > r["of"] >= len(years) / 2 and r["sum"] >= NOTICED * typical * r["of"]), key=lambda r: -r["sum"])
    return {"rows": rows, "total": {"name": "Total without debt payments and transfers", "years": total, **summary(total)}, "joined": joined, "worst": worst[:3],
            "newest": sorted((r for r in rows if not r["apart"] and r["last"]["counts"] and r["last"]["over"] >= NOTICED * typical), key=lambda r: -r["last"]["over"])[:3],
            "whole": [cell(p, *(sum(side.values()) for side in pair)) for (p, *_), pair in zip(years, sides)]}


def summary(cells: list[dict]) -> dict:
    counted = [c for c in cells if not c["moved"]]
    return {"times": sum(c["counts"] for c in counted), "of": len(counted), "sum": sum(c["over"] for c in counted), "last": cells[-1], "any_moved": len(counted) < len(cells)}


class Overspending:
    def __init__(self, data: Path, model: Model):
        self.data, self.model = data, model
        self.spent = defaultdict(Counter)  # (place, last month of the year): dollars by heading
        for r in read_csv(data / "general_fund.csv"):
            self.spent[r["place"], r["ends"][:7]][municipal(r["function"], r["object"])] += float(r["amount"])
        self.bonds = bond_budgets.settled(read_csv(data / "bond_budgets.csv"))
        self.reported = defaultdict(list)
        for place, ends in sorted(self.spent):
            self.reported[place].append(ends)

    def years(self, place: str) -> list[tuple[Period, Counter, Counter]]:
        adopted = self.model.adopted(place)
        out = []
        if self.model.governments[place].kind == "school":
            actual = {s.period: s for s in self.model.statements if (s.government, s.basis, s.funds) == (place, "actual", "general")}
            for s in (s for s in adopted if s.period in actual):
                sides = Counter(), Counter()
                for side, statement in zip(sides, (s, actual[s.period])):
                    for line in self.model.lines[statement.id]:
                        side[school(line["code"])] += line["amount"]
                out.append((s.period, *sides))
            return out
        wanted = {s.period for s in adopted}
        for path in sorted((self.data / "municipal" / place).glob("*.csv")):
            period = self.model.budget_period(place, path.stem)
            spent = self.spent.get((place, f"{period.end:%Y-%m}"))
            if period in wanted and spent:
                out.append((period, self._book(path), spent))
        return sorted(out, key=lambda y: y[0]) or [(period, *(self._bond(rows) for rows in sides)) for period, *sides in self.statements(place)]

    def statements(self, place: str) -> list[tuple[Period, list[dict], list[dict]]]:
        """Years whose adopted budget and audited spending are both printed in statements to bond buyers."""
        ends = self.model.governments[place].year_ends
        return [(Period.ending(year, ends), rows, self.bonds[where, year, "actual"]) for (where, year, basis), rows in sorted(self.bonds.items())
                if (where, basis) == (place, "adopted") and (where, year, "actual") in self.bonds]

    @staticmethod
    def _bond(rows: list[dict]) -> Counter:
        side = Counter()
        for r in rows:
            name = r["category"]
            side[BOND.get(name, name.capitalize())] += float(r["amount"])
        return side

    @staticmethod
    def _book(path: Path) -> Counter:
        plan, book = Counter(), read_csv(path)
        fund = general_fund(r["fund"] for r in book)
        for r in book:
            if r["side"] == "expense" and r["fund"] == fund:
                group = r.get("group") or ""
                plan[GROUPS.get(group, PROGRAMS) if group else municipal(r["function"], r["object"])] += float(r["amount"])
        return plan

    def page(self, place: str) -> dict:
        """What a page shows, or the reason there is nothing to show."""
        g = self.model.governments[place]
        if g.kind == "county":
            return {"why": "The county's budget book and its report to the state group costs in different ways, so they cannot be compared by category."}
        years = self.years(place)
        if not years:
            adopted = self.model.adopted(place)
            if not adopted:
                return {"why": "We have not been able to read an adopted budget for this government yet."}
            return {"why": f"The adopted budgets read so far are for {listing([s.period.fy for s in adopted], 'and')}, and the state has no matching report of actual spending for "
                           f"{'that year' if len(adopted) == 1 else 'those years'} yet."}
        found = compare(years)
        most, least = (pick([0, *(c["over"] for r in found["rows"] for c in r["years"])]) for pick in (max, min))
        scale = 100 / ((most - least) or 1)
        for row in found["rows"]:
            for c in row["years"]:  # where each bar starts and how tall it is, on one scale for every heading
                c["top"], c["height"] = (most - max(c["over"], 0)) * scale, abs(c["over"]) * scale
        periods = [p for p, *_ in years]
        slots = range(periods[0].end.year, periods[-1].end.year + 1)
        for row in found["rows"]:  # a year with no comparison keeps its place, empty
            held = {c["end"]: c for c in row["years"]}
            row["slots"] = [held.get(y) for y in slots]
        ends = {p.end.year for p in periods}
        bonds = [] if self.model.adopted(place) else self.statements(place)
        papers = dict.fromkeys((rows[0]["posted"], rows[0]["source"], int(rows[0]["page"])) for _, *sides in bonds for rows in sides)
        misprints = [{"year": p.fy, "by": abs(sum(float(r["amount"]) for r in plan) - float(plan[0]["printed_total"]))} for p, plan, _ in bonds]
        return {"why": "", **found, "first": periods[0], "last": periods[-1], "zero": most * scale, "heads": [{"year": p.fy, "end": p.end.year, "spent": [round(r["years"][i]["spent"]) for r in found["rows"]]} for i, p in enumerate(periods)],
                "books": list(dict.fromkeys(s.source.removesuffix(" budget book") for s in self.model.adopted(place) if s.period in periods)), "missing": [Period.ending(y, periods[-1].end.month).fy for y in range(min(ends), max(ends)) if y not in ends], "school": g.kind == "school",
                "bonds": [(f"{date.fromisoformat(posted):%B} {int(posted[8:])}, {posted[:4]}", link, number) for posted, link, number in sorted(papers)], "misprints": [m for m in misprints if m["by"] > 2000]}  # the lines are rounded to thousands

    def everyone(self) -> list[dict]:
        """One line for each government with a comparison, by kind, for the county's page."""
        out = []
        for kind, title in (("city", "Cities"), ("town", "Towns"), ("village", "Villages"), ("school", "School districts")):
            places = [g for g in self.model.governments.values() if g.kind == kind]
            pages = [(g, self.page(g.id)) for g in places]
            rows = [{"place": g.id, "title": g.title, **{k: p[k] for k in ("total", "worst", "first", "last")}} for g, p in pages if not p["why"]]
            out.append({"title": title, "rows": sorted(rows, key=lambda r: r["title"]), "without": sorted(g.title for g, p in pages if p["why"])})
        return out

    def export(self, path: Path) -> None:
        with path.open("w", newline="") as handle:
            out = csv.writer(handle, lineterminator="\n")
            out.writerow(["government", "start", "end", "category", "adopted_budget", "spent", "over_budget", "may_be_filed_elsewhere"])
            for place in sorted(self.model.governments):
                page = self.page(place)
                if page["why"]:
                    continue
                dates = {p.end.year: p for p, *_ in self.years(place)}
                for row in page["rows"]:
                    for c in row["years"]:
                        out.writerow([place, dates[c["end"]].start, dates[c["end"]].end, row["name"], round(c["budget"]), round(c["spent"]), round(c["over"]), str(c["moved"]).lower()])
