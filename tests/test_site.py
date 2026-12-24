import json
from pathlib import Path
from urllib.error import HTTPError

import pytest

from westchester_budgets import __main__ as commands
from westchester_budgets import comptroller, site

ROOT = Path(__file__).parent.parent
SCHOOL = "new-rochelle-city-school-district"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("web") / "site"
    site.build(ROOT / "data", ROOT / "documents.csv", out)
    return out


def test_every_local_link_exists(built):
    import re

    for page in built.glob("*.html"):
        for link in re.findall(r'(?:href|src)="([^"#]+)', page.read_text()):
            assert link.startswith("https://") or (built / link).exists(), link


def test_budget_groups_keep_the_verified_total():
    report = json.loads((ROOT / "data/budgets/report.json").read_text())
    for document in report:
        budget = site.school_budget(ROOT / "data", SCHOOL, document)
        assert budget["total"] == document["total"]
        assert sum(g["now"] for g in budget["groups"]) == document["total"]
        assert sum(s["now"] for g in budget["groups"] for s in g["sections"]) == document["total"]


def test_pages_say_which_budget_they_show(built):
    assert "The 2025-26 budget is <strong>$359.5 million</strong>" in (built / f"{SCHOOL}.html").read_text()
    assert "Shared benefits and transfers" in (built / "city-of-new-rochelle.html").read_text()
    assert "$181.9 million" in (built / "city-of-new-rochelle.html").read_text()
    assert "The adopted budget is not on this site yet" in (built / "city-of-white-plains.html").read_text()


@pytest.mark.parametrize("value, text", [
    (359_468_597, "$359.5 million"), (999_960, "$1.0 million"), (999_949, "$999,949"), (-2_062_731, "-$2.1 million"), (0, "$0"),
])
def test_money(value, text):
    assert site.money(value) == text


def test_only_the_newest_year_may_be_missing(monkeypatch):
    def missing(fetcher, kind, year):
        raise HTTPError("https://example.org", 404, "Not Found", None, None)

    monkeypatch.setattr(comptroller, "fetch", missing)
    assert commands._fetch_workbook(None, "city", comptroller.last_year()) is None
    with pytest.raises(HTTPError):
        commands._fetch_workbook(None, "city", comptroller.last_year() - 1)


def test_menu_reaches_every_place_once(built):
    import csv
    import re

    menu = re.search(r"<nav.*?</nav>", (built / "index.html").read_text(), re.S)[0]
    linked = re.findall(r'href="([^"]+)\.html"', menu)
    with (ROOT / "data/places.csv").open() as handle:
        kinds = {r["place"]: r["kind"] for r in csv.DictReader(handle)}
    for place, kind in kinds.items():
        assert (built / ("index.html" if kind == "county" else f"{place}.html")).exists()
        if kind in ("city", "town", "village"):
            assert linked.count(place) == 1, place
        elif kind == "school":
            assert place in linked, place


@pytest.mark.parametrize("place, words", [
    ("city-of-mount-vernon", "newest report in the state's files is for 2021"),
    ("village-of-elmsford", "newest report in the state's files is for 2017"),
    ("village-of-mamaroneck", "Town of Rye"),
    ("village-of-tarrytown", "does not include village taxes"),
])
def test_pages_state_what_is_missing(built, place, words):
    assert words in (built / f"{place}.html").read_text()


def test_chart_breaks_where_a_year_is_missing():
    rows = [{"year": y, "spent": 5e6} for y in (2014, 2015, 2019, 2020)]
    assert [len(run) for run in site.line_chart(rows, [("spent", "Spending")])["lines"][0]["runs"]] == [2, 2]
