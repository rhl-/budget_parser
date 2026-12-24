import csv
from pathlib import Path

import pymupdf
import pytest

from westchester_budgets import teacher_raises

DISTRICTS = {"byramhills": "byram-hills-central-school-district", "tarrytowns": "union-free-school-district-of-the-tarrytowns"}


def edition(*lines):
    pdf = pymupdf.open()
    page = pdf.new_page(width=600)
    for i, line in enumerate(lines):
        for j, cell in enumerate(line):
            box = pymupdf.Rect(40 + 170 * j, 40 + 30 * i, 210 + 170 * j, 70 + 30 * i)
            page.draw_rect(box)
            page.insert_textbox(box + (3, 3, -3, -3), cell, fontsize=8)
    return pdf.tobytes()


def test_cells_are_read_by_district_and_year():
    body = edition(("School District", "2023-2024", "2024-2025"), ("Bryam Hills CSD", "2.0% plus step", ""),
                   ("Carmel CSD", "2% plus step", "2% plus step"), ("Tarrytown UFSD", "$700 plus step", "1.85% plus step"))
    rows = teacher_raises.read(body, DISTRICTS)
    assert [(r["place"][:5], r["school_year"], r["raise_percent"]) for r in rows] == [
        ("byram", "2023-24", 2.0), ("union", "2023-24", None), ("union", "2024-25", 1.85)]


def test_a_changed_heading_stops_the_reading():
    with pytest.raises(ValueError):
        teacher_raises.read(edition(("School District", "Notes"), ("Bryam Hills CSD", "2% plus step")), DISTRICTS)


def test_only_one_raise_for_the_whole_scale_is_a_number():
    given = {"1.4 % plus step": 1.4, "2.25%+Step": 2.25, "1.50%": 1.5, "1.75% plus step; step 16 shall be $1,000 greater": 1.75, "1.3%+$700 non-step movers": 1.3,
             ".75% (steps 1-18)": None, "1.25%-1.85% (steps 1-18)": None, "1.95% to Steps 1-18, 2.25% to Steps 19-20, plus step": None,
             "CPI Range 1.6%-2.0% plus step": None, "Step Only": None, "$1,000 added to all steps": None}
    assert {terms: teacher_raises.percent(terms) for terms in given} == given


def test_the_newest_edition_that_fills_a_year_wins():
    old = [{"place": "a", "school_year": "2023-24", "raise_percent": 1.0}, {"place": "a", "school_year": "2024-25", "raise_percent": 1.0}]
    new = [{"place": "a", "school_year": "2024-25", "raise_percent": 2.0}]
    assert [(r["raise_percent"], r["edition"]) for r in teacher_raises.newest([("2026-04", "n", new), ("2025-04", "o", old)])] == [(1.0, "2025-04"), (2.0, "2026-04")]


def test_the_stored_table_agrees_with_the_contracts():
    folder = Path(__file__).parents[1] / "data" / "contracts"
    rows = [{**r, "raise_percent": float(r["raise_percent"]) if r["raise_percent"] else None} for r in csv.DictReader((folder / "teacher_raises.csv").open())]
    assert teacher_raises.differences(rows, list(csv.DictReader((folder / "raises.csv").open()))) == []


def test_insurance_shares_and_a_last_column_headed_x():
    body = edition(("School District", "2027-2028", "x"), ("Bryam Hills CSD", "17.50%", "18%"))
    rows = teacher_raises.read(body, DISTRICTS, "employee_percent", teacher_raises.share)
    assert [(r["school_year"], r["employee_percent"]) for r in rows] == [("2027-28", 17.5), ("2028-29", 18.0)]
    assert teacher_raises.share("All employees contribute 15.65%") == 15.65
    assert teacher_raises.share("16% individual; 15% family") is None
    assert teacher_raises.share("5% (Pre-7/1/91 Hires); 15% (Post 7/1/91 Hires)") is None


def test_the_stored_insurance_table_agrees_with_the_teachers_contracts():
    root = Path(__file__).parents[1]
    table = {(r["place"], r["school_year"][:4] + "-07-01"): r["employee_percent"] for r in csv.DictReader((root / "data/contracts/teacher_insurance.csv").open())}
    compared = 0
    for r in csv.DictReader((root / "reference/contract_insurance.csv").open()):
        if r["union"] == "teachers" and not r["applies_to"]:
            for (place, day), share in table.items():
                if place == r["place"] and share and r["from"] <= day <= r["until"]:
                    compared += 1
                    assert float(share) == float(r["employee_percent"]), (place, day)
    assert compared >= 4
