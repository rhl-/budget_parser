import json
from pathlib import Path

import pytest

from westchester_budgets import prices, trends, verify
from westchester_budgets.model import Model

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def made():
    return trends.Trends(ROOT / "data", Model(ROOT / "data", ROOT / "reference"), prices.load(ROOT / "data/prices.csv"))


@pytest.mark.parametrize("account, group", [
    ("A2110.120", "pay"), ("A2110.10", "pay"), ("A2630.100", "pay"), ("A9060.158", "health"), ("A2110.480", "other"), ("A2250.490", "tuition"), ("A5540.400", "busing"), ("A5510.160", "pay"),
    ("A9060.800", "health"), ("A9010.800", "pensions"), ("A9030.800", "benefits"), ("A9711.600", "debt"), ("A9901.950", "transfers")])
def test_accounts_are_grouped_by_what_they_buy(account, group):
    assert trends.buys(account) == group


def test_the_price_line_starts_at_the_first_figure_and_follows_the_index():
    maker = trends.Trends.__new__(trends.Trends)
    maker.prices = {(y, m): 100.0 * (y - 2019) for y in (2020, 2021) for m in range(1, 13)}
    years = maker.panel("City", {2020: 50.0, 2021: 60.0}, 12)["years"]
    assert [(y["dates"], y["value"], y["prices"]) for y in years] == [
        ("January to December 2020", 50.0, 50), ("January to December 2021", 60.0, 100)]


def test_each_year_keeps_its_own_dates(made):
    tax = json.loads(made.overview("New Rochelle", [("new-rochelle-city-school-district", "city-of-new-rochelle"),
                                                    ("city-of-new-rochelle", "city-of-new-rochelle")])[0]["data"])
    school, city = (p["years"][-1] for p in tax["panels"])
    assert school["start"][5:] == "07-01" and city["start"][5:] == "01-01"


def test_a_wrong_amount_in_a_table_of_years_is_caught():
    row = '<tr data-sum="spending|x|2020" data-amounts="[100, {}]">'
    assert verify.check_years(row.format(50), {"spending|x|2020": 150.0})[0] == []
    assert verify.check_years(row.format(500), {"spending|x|2020": 150.0})[0] != []


def test_ordinals():
    assert [trends.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 32)] == ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "32nd"]


def test_every_price_comparison_names_the_index(tmp_path):
    from westchester_budgets import site
    site.build(ROOT / "data", ROOT / "documents.csv", tmp_path / "site", "https://example.org/")
    for page in ("new-rochelle", "city-of-new-rochelle", "new-rochelle-city-school-district"):
        text = (tmp_path / "site" / f"{page}.html").read_text()
        assert "Consumer Price Index (CPI) for the New York area" in text and "rising prices" not in text and "consumer prices" not in text.lower()
