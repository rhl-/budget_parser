"""Every place gets the same treatment, and every chart and table says where its figures come from."""
import re

import pytest

from westchester_budgets import trends
from westchester_budgets.cites import SOURCES, cited

from test_site import built  # noqa: F401
from test_trends import made  # noqa: F401


def test_every_government_and_district_with_enough_years_shows_them(built, made):
    from westchester_budgets.model import Model  # noqa: F401
    missing = []
    for g in made.model.governments.values():
        page = built / ("index.html" if g.kind == "county" else f"{g.id}.html")
        if 'id="over-time"' not in page.read_text():
            missing.append(g.id)
    assert missing == ["town-of-mount-kisco", "town-of-scarsdale"]  # three years on file


def test_every_chart_and_revenue_or_spending_table_links_its_source(built):
    for page in built.glob("*.html"):
        text = page.read_text()
        charts = re.findall(r'<div class="trend" id="trend-\w+">(.*?)(?=<div class="trend"|</section>)', text, re.S)
        tables = re.findall(r'<section[^>]* id="(?:spending|revenue|tax)">(.*?)</section>', text, re.S)
        for part in charts + [t for t in tables if "<table" in t]:
            assert re.search(r'class="note cite">Sources?:? .*?<a href="https://', part, re.S), page.name


def test_sources_are_government_sites():
    for _, link in SOURCES.values():
        assert re.match(r"https://([\w-]+\.)*(gov|state\.ny\.us)/", link), link
    with pytest.raises(KeyError):
        cited("nobody")


def levy(values):
    maker = trends.Trends.__new__(trends.Trends)
    maker.prices = {(y, m): 100.0 for y in range(2000, 2021) for m in range(1, 13)}
    return maker, maker.panel("Town", dict(zip(range(2010, 2021), values)), 12)


def test_growth_is_measured_after_a_sharp_step():
    maker, panel = levy([100, 100, 100, 200, 200, 200, 200, 200, 200, 200, 220])
    text, span, warning = maker.since_step(panel, "the town")
    assert text == "rose 10% for the town (FY2013 to FY2020)" and "up 100% in FY2013" in warning


def test_no_growth_is_given_when_the_step_is_recent():
    maker, panel = levy([100] * 9 + [200, 200])
    text, span, warning = maker.since_step(panel, "the town")
    assert not text and span is None and "up 100% in FY2019" in warning
