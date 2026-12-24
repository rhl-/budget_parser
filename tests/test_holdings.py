from pathlib import Path

import pytest

from westchester_budgets import offered
from westchester_budgets.holdings import Holdings, ranges
from westchester_budgets.model import Model

DATA = Path(__file__).parent.parent / "data"
SCHOOL = "new-rochelle-city-school-district"


@pytest.fixture(scope="module")
def holdings():
    return Holdings(DATA, Model(DATA, DATA.parent / "reference"))


def test_ranges():
    assert ranges([2025]) == "FY2024-25"
    assert ranges([2001, 2003]) == "FY2000-01 to FY2002-03, without FY2001-02"
    assert ranges([]) == "None in our data yet"


def test_every_loaded_year_opens_a_government_file(holdings):
    for place in [g.id for g in holdings.model.governments.values() if g.kind == "school"]:
        for row in holdings.table(place, [])["rows"]:
            for cell in row["cells"]:
                assert cell["url"].startswith("https://") == (cell["state"] != "none"), (place, row["name"], cell)


def test_a_year_is_held_offered_or_missing(holdings):
    books = [{"budget_year": "2025-26", "verified": True, "url": "https://example.gov/book.pdf"}]
    rows = {r["name"]: {c["year"]: c["state"] for c in r["cells"]} for r in holdings.table(SCHOOL, books)["rows"]}
    assert rows["General fund by state code"]["FY2024-25"] == "held"
    assert rows["General fund by state code"]["FY2002-03"] == "offered"
    assert rows["State aid by type"]["FY2010-11"] == "none"
    assert rows["Budget, tax levy and tax cap"]["FY2026-27"] == "held"
    assert rows["Budget, tax levy and tax cap"]["FY2011-12"] == "offered"
    assert rows["Adopted budget, line by line"]["FY2025-26"] == "held"


def test_reading_the_states_pages():
    assert offered.account_years('<a href="st3data/a b.zip" title="Link to ST-3 data ending June, 2003">ST-3</a>') == {
        2003: "https://stateaid.nysed.gov/st3/st3data/a%20b.zip"}
    page = ('<a href="docs/a.xlsx">2025-26 Property Tax Report Card Data</a><a href="docs/b.xlsx">2025-26 Property Tax Report Card Re-Vote Data</a>'
            '<a href="docs/c.xls"><b>2009-10</b></a>')
    assert offered.report_card_years(page) == {2026: offered.REPORT_CARDS + "docs/a.xlsx", 2010: offered.REPORT_CARDS + "docs/c.xls"}
    assert offered.comptroller_years('<div id="years-container"><label for="1996"></label></form><label for="1995">') == {1996: offered.COMPTROLLER}
