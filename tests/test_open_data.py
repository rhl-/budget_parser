from datetime import datetime

import polars as pl
import pytest

from westchester_budgets import comptroller, places


def workbook(tax=60, date=datetime(2024, 12, 31), style="two rows"):
    lead = [None] * 4
    if style == "two rows":
        above = [lead + ["REVENUES", None, None, None, "EXPENDITURES", None, None],
                 lead + ["Property Taxes", "State Aid", "Total Revenues", "Other Sources", "Public Safety", None, "Other Uses"]]
    else:
        above = [[], lead + ["REVENUES - Property Taxes", "REVENUES - State Aid", None, "REVENUES - Other Sources",
                             "EXPENDITURES - Public Safety", None, "EXPENDITURES - Other Uses"]]
    heads = ["Muni Code", "Entity Name", "County", "Fiscal Year End Date", "Real Property\nTaxes", "Mortgage Tax",
             "Total Revenues", "Transfers", "Police", "Total Expenditures", "Transfers"]
    return [["Snapshot Date"], *above, heads,
            ["55", "City of Rye", "Westchester", date, tax, 40, 100, 7, 90, 90, 5],
            ["01", "City of Albany", "Albany", date, 1, 1, 2, 0, 1, 1, 0]]


@pytest.mark.parametrize("style", ["two rows", "one row"])
def test_comptroller_layouts(style):
    amounts, filings, problems = comptroller.parse(workbook(style=style), "city", 2024)
    assert problems == []
    assert [(a["side"], a["group"], a["category"], a["amount"]) for a in amounts] == [
        ("revenues", "Property Taxes", "Real Property Taxes", 60),
        ("revenues", "State Aid", "Mortgage Tax", 40),
        ("revenues", "Other Sources", "Transfers (Rev)", 7),
        ("expenditures", "Public Safety", "Police", 90),
        ("expenditures", "Other Uses", "Transfers (Exp)", 5),
    ]
    assert len(filings) == 1 and filings[0]["filed"]
    assert filings[0]["fiscal_year_end"] == "2024-12-31"


def test_comptroller_reports_rows_that_do_not_add_up():
    assert comptroller.parse(workbook(tax=50), "city", 2024)[2] == [
        "City of Rye 2024: revenues add to 90, printed 100"
    ]


@pytest.mark.parametrize("date", [45657.0, "12/31/2024"])
def test_comptroller_date_styles(date):
    assert comptroller.parse(workbook(date=date), "city", 2024)[1][0]["fiscal_year_end"] == "2024-12-31"


def frames(district="Mt Vernon"):
    filings = pl.DataFrame({
        "kind": ["city", "town", "school"], "name": ["City of Rye", "Town of Rye", "Mount Vernon School District"],
        "muni_code": ["1", "2", "3"], "year": [2024] * 3,
    })
    aid = pl.DataFrame({"beds_code": ["660900"], "district": [district]})
    levies = pl.DataFrame({
        "swis_code": ["551400", "554800"], "municipality": ["Rye", "Rye"],
        "school_code": ["550800", "372803"], "school_district": ["Mount Vernon", "Putnam Valley"],
    })
    return filings, aid, levies


def test_places_tell_rye_city_from_rye_town():
    rows = {r["place"]: r for r in places.build(*frames()).iter_rows(named=True)}
    assert rows["city-of-rye"]["tax_swis_prefix"] == "5514"
    assert rows["town-of-rye"]["tax_swis_prefix"] == "5548"
    assert rows["mount-vernon-school-district"]["beds_code"] == "660900"


def test_unknown_district_stops_the_build():
    with pytest.raises(ValueError, match="no place found"):
        places.build(*frames("New District"))
