from pathlib import Path

import pytest

from westchester_budgets import payroll
from westchester_budgets.model import Model, read_csv

ROOT = Path(__file__).parent.parent
HEAD = "".join(f"<th>{h}</th>" for h in payroll.HEADING)
PLACES = [{"kind": "city", "name": "City of New Rochelle", "place": "city-of-new-rochelle"},
          {"kind": "town", "name": "Town of Scarsdale", "place": "town-of-scarsdale"},
          {"kind": "village", "name": "Village of Scarsdale", "place": "village-of-scarsdale"}]


def page(*rows):
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr><th>Name</th></tr><tr><td>A Person</td></tr></table><table><tr>{HEAD}</tr>{body}</table>"


def test_only_the_table_of_employers_is_read():
    rows = payroll.rows(page(["Mid-Hudson", "Cities", "New Rochelle", "General Employee", "1,348", "$81,903"],
                             ["Mid-Hudson", "Towns", "Scarsdale", "General Employee", "272", "$58,829"],
                             ["Long Island", "Towns", "Scarsdale", "General Employee", "5", "$1"]))
    assert [(r["government"], r["group"], r["employees"], r["average_pay"]) for r in payroll.read(rows, 2025, PLACES)] == [
        ("city-of-new-rochelle", "General Employee", 1348, 81903.0), ("town-of-scarsdale", "General Employee", 272, 58829.0)]
    assert payroll.rows("<table><tr><th>Name</th></tr></table>") is None


def test_a_missing_place_is_an_error():
    with pytest.raises(ValueError, match="scarsdale"):
        payroll.read([["Mid-Hudson", "Cities", "New Rochelle", "General Employee", "1", "$1"]], 2025, PLACES)


def test_the_chart_gives_everyone_and_police_and_fire():
    head = 'Government,Type,County,Region,Employees,Total Pay,Average Pay,Median Pay,"Share Paid $100,000+","Paid more than $250,000",Police/Fire Employees,Police/Fire Average'
    text = head + "\nCity of New Rochelle,City,Westchester,Mid-Hudson,10,1000,100,90,5.5,1,4,175\nVillage of X,Village,Nassau,Long Island,1,1,1,1,0,0,0,0"
    rows = payroll.read_chart(payroll.chart_rows(text), 2026, PLACES[:1])
    assert [(r["group"], r["employees"], r["average_pay"], r["total_pay"]) for r in rows] == [
        ("Everyone", 10, 100.0, 1000.0), ("Police/Fire", 4, 175.0, None), ("General Employee", 6, 50.0, None)]
    with pytest.raises(ValueError, match="columns"):
        payroll.chart_rows("Name,Pay\nx,1")


def test_no_names_are_stored():
    assert set(read_csv(ROOT / "data/payroll.csv")[0]) == set(payroll.SCHEMA)


def test_pay_keeps_its_own_dates_and_employer():
    model = Model(ROOT / "data", ROOT / "reference")
    rochelle = model.staff("city-of-new-rochelle")
    assert next(r for r in rochelle if r["period"].end.year == 2025)["period"].dates == "April 2024 to March 2025"
    # One entry covers Scarsdale's town and village, so both show it under the shared name.
    assert model.staff("village-of-scarsdale") == model.staff("town-of-scarsdale")
    assert {r["employer"] for r in model.staff("village-of-scarsdale")} == {"scarsdale"}
    # Harrison's town and village shared an entry until 2025 and are listed apart from 2026.
    harrison = {(r["employer"], r["period"].end.year) for r in model.staff("town-of-harrison")}
    assert ("harrison", 2025) in harrison and ("town-of-harrison", 2026) in harrison and ("harrison", 2026) not in harrison
    # Rye's city, town and village are separate employers.
    assert not {r["employer"] for r in model.staff("town-of-rye")} & {r["employer"] for r in model.staff("city-of-rye")}
