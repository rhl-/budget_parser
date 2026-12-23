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
    assert "The adopted budget is not on this site yet" in (built / "city-of-new-rochelle.html").read_text()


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
