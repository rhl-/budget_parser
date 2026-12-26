"""What each source has for one school district, year by year: on the site, offered by the state, or missing."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from .model import Model, Period

OPEN_NY = "https://data.ny.gov/d/"
STATES = {"held": "in our data", "saved": "PDF saved, not read yet", "offered": "published by the state, not loaded yet", "none": "not found"}


def ranges(years: list[int]) -> str:
    """'2003-04 to 2024-25, without 2010-11'."""
    if not years:
        return "None in our data yet"
    label = lambda y: Period.ending(y, 6).fy
    missing = [label(y) for y in range(min(years), max(years)) if y not in years]
    span = label(min(years)) + (f" to {label(max(years))}" if len(years) > 1 else "")
    return span + (f", without {' and '.join(missing)}" if missing else "")


class Holdings:
    def __init__(self, data: Path, model: Model):
        self.model = model
        held = self.held = defaultdict(lambda: defaultdict(dict))  # source: district: year: address of the original

        def rows(name):
            with (data / name).open(newline="") as handle:
                yield from csv.DictReader(handle)

        def files(name):
            return {k: v["url"] for k, v in json.loads((data / name).read_text()).items()}

        schools = [g for g in model.governments.values() if g.kind == "school"]
        by_beds = {g.codes["beds_code"]: g.id for g in schools if g.codes["beds_code"]}
        by_staff = {beds[:6]: place for beds, place in by_beds.items()}
        by_tax = {g.codes["tax_school_code"]: g.id for g in schools if g.codes["tax_school_code"]}
        for r in rows("school_aid.csv"):
            if r["beds_code"] in by_beds and r["amount"]:
                held["aid"][by_beds[r["beds_code"]]][int(r["school_year"][:4]) + 1] = OPEN_NY + "9pb8-dg53"
        for r in rows("tax_levies.csv"):
            if r["school_code"] in by_tax and float(r["school_levy"] or 0):
                held["levies"][by_tax[r["school_code"]]][int(r["fiscal_year_ending"])] = OPEN_NY + "iq85-sdzs"
        workbooks = files("sources.json")
        for g in schools:
            for s in model.history(g.id):
                held["comptroller"][g.id][s.period.end.year] = workbooks[f"comptroller/school-{s.period.end.year}"]
        reports = files("accounts/sources.json")
        for r in rows("accounts/spending.csv"):
            if r["beds_code"] in by_beds:
                held["accounts"][by_beds[r["beds_code"]]][int(r["year"])] = reports[f"st3/{r['year']}-data.zip"]
        staff = files("staff_sources.json")
        for r in rows("staff.csv"):
            held["staff"][by_staff[r["beds_code"]]][int(r["school_year"][:4]) + 1] = staff[f"staff/{r['school_year']}.xlsx"]
        cards = files("tax_cap_sources.json")
        for r in rows("tax_cap.csv"):
            held["report cards"][by_staff[r["beds_code"]]][int(r["school_year"][:4]) + 1] = next(
                url for name, url in cards.items() if name.startswith(f"report-cards/{r['school_year']}."))
        students = {int(k[11:15]): v for k, v in files("enrollment_sources.json").items() if k.endswith(".zip")}
        for r in rows("enrollment.csv"):
            year = int(r["year"])  # each file covers its own year and the two before
            held["students"][r["district"]][year] = students[min(y for y in students if y >= year)]
        self.saved = defaultdict(dict)
        for r in rows("documents/found.csv"):
            if r["result"] == "ok" and r["stage"] == "adopted" and "-" in r["budget_year"]:
                self.saved[r["place"]][int(r["budget_year"][:4]) + 1] = r["url"]
        self.offered = defaultdict(dict)
        for r in rows("offered.csv"):
            self.offered[r["source"]][int(r["year"])] = r["url"]

    def table(self, place: str, documents: list[dict]) -> dict:
        """The rows and years for one district. `documents` are its budget books on this site."""
        books = {int(d["budget_year"][:4]) + 1: d["url"] for d in documents if d["verified"]}
        books = {year - 1: url for year, url in books.items()} | books  # each prints the year before beside its own
        books = {int(d["also"][:4]) + 1: d["url"] for d in documents if d["verified"] and d.get("also")} | books
        saved = {**self.saved[place], **{int(d["budget_year"][:4]) + 1: d["url"] for d in documents if not d["verified"]}}
        special = self.model.compare_group(place) == "special"
        listed = []
        for key, name, agency in (
                ("aid", "State aid by type", "Open NY"),
                ("levies", "Property tax raised and tax rate", "Open NY"),
                ("comptroller", "Total revenue, spending and debt", "State Comptroller"),
                ("accounts", "General fund by state code", "State Education Department"),
                ("students", "Students by grade", "State Education Department"),
                ("staff", "Teachers and other professional staff, with average pay", "State Education Department"),
                ("report cards", "Budget, tax levy and tax cap", "State Education Department"),
                ("books", "Budget book, line by line", "School district")):
            held = books if key == "books" else self.held[key][place]
            offered = {} if special else self.offered[key]
            if held or offered or key == "books":
                listed.append((name, agency, held, saved if key == "books" else {}, offered))
        years = [y for _, _, *parts in listed for part in parts for y in part]
        span = range(min(years), max(years) + 1)
        out = []
        for name, agency, *parts in listed:
            cells = []
            for y in span:
                state = next((s for s, part in zip(("held", "saved", "offered"), parts) if y in part), "none")
                cells.append({"year": Period.ending(y, 6).fy, "tick": y if y % 5 == 0 else "", "state": state, "says": STATES[state],
                              "url": next((part[y] for part in parts if y in part), "")})
            known = [i for i, c in enumerate(cells) if c["state"] != "none"] or [0]
            for i, cell in enumerate(cells):
                cell["outside"] = not known[0] <= i <= known[-1]  # before the first or after the last, left out on phones
            out.append({"name": name, "agency": agency, "held": ranges(sorted(parts[0])), "cells": cells})
        shown = {c["state"] for r in out for c in r["cells"]}
        return {"rows": out, "key": [(s, text) for s, text in STATES.items() if s in shown]}
