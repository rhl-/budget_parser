import html
import json
import re
from pathlib import Path
from urllib.error import HTTPError

import pytest

from westchester_budgets import __main__ as commands
from westchester_budgets import comptroller, site, verify
from westchester_budgets.model import Model

ROOT = Path(__file__).parent.parent
SCHOOL = "new-rochelle-city-school-district"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("web") / "site"
    site.build(ROOT / "data", ROOT / "documents.csv", out)
    return out


def test_every_local_link_exists(built):
    for page in built.glob("*.html"):
        for link in re.findall(r'(?:href|src)="([^"#]+)', page.read_text()):
            assert link.startswith("https://") or (built / link).exists(), link


def test_budget_groups_keep_the_verified_total():
    report = json.loads((ROOT / "data/budgets/report.json").read_text())
    for document in (d for d in report if d["verified"]):
        budget = site.school_budget(ROOT / "data", document["place"], [document])
        assert budget["total"] == pytest.approx(document["total"], abs=0.01)
        assert sum(g["now"] for g in budget["groups"]) == pytest.approx(document["total"], abs=0.01)
        assert sum(s["now"] for g in budget["groups"] for s in g["sections"]) == pytest.approx(document["total"], abs=0.01)


def test_pages_say_which_budget_they_show(built):
    assert re.search(r"The proposed FY2026-27 budget is <strong[^>]*>\$370\.4 million</strong>", (built / f"{SCHOOL}.html").read_text())
    # A draft is shown until its budget is adopted, and is never called adopted.
    for r in json.loads((ROOT / "data/municipal/report.json").read_text()):
        if r["verified"] and "stage" in r:
            text = (built / ("index.html" if r["place"] == "county-of-westchester" else f"{r['place']}.html")).read_text()
            assert f"FY{r['budget_year']} {r['stage']} " in text and "a draft that can still change" in text
            assert f"FY{r['budget_year']} adopted budget" not in text
    assert "The adopted budget is not on this site yet" in (built / "village-of-ardsley.html").read_text()


def test_per_resident_figures_say_whose_spending_it_is(built):
    assert "County government spending per county resident" in (built / "index.html").read_text()
    assert "City government spending per city resident" in (built / "city-of-new-rochelle.html").read_text()


def test_each_page_keeps_to_its_own_government(built):
    def section(name):
        text = (built / f"{name}.html").read_text()
        return text[text.index('id="tax"'):text.index("</section>", text.index('id="tax"'))]

    overview, schools, city = section("new-rochelle"), section(SCHOOL), section("city-of-new-rochelle")
    assert all(name in overview for name in ("Schools", "City", "County"))
    names = [re.findall(r"&#34;name&#34;: &#34;(.*?)&#34;", text) for text in (overview, schools, city)]
    assert names == [["Schools", "City", "County"], ["Schools"], ["City"]]
    assert "in school tax" in schools and "in city tax" in city
    whole = (built / "new-rochelle.html").read_text()
    assert all(f'href="{link}"' in whole for link in ("city-of-new-rochelle.html", f"{SCHOOL}.html", "index.html"))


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
    menu = re.search(r"<nav.*?</nav>", (built / "index.html").read_text(), re.S)[0]
    linked = re.findall(r'href="([^"]+)\.html"', menu)
    with (ROOT / "data/places.csv").open() as handle:
        kinds = {r["place"]: r["kind"] for r in csv.DictReader(handle)}
    for place, kind in kinds.items():
        assert (built / ("index.html" if kind == "county" else f"{place}.html")).exists()
        if kind in ("city", "town", "village"):
            assert linked.count(place) == 1, place
            assert (built / f"{linked[linked.index(place) - 1]}.html").exists()
        elif kind == "school":
            assert place in linked, place


@pytest.mark.parametrize("place, words", [
    ("city-of-mount-vernon", "newest report in the state's files is for FY2021"),
    ("village-of-elmsford", "newest report in the state's files is for FY2016-17"),
    ("village-of-mamaroneck", "Town of Rye"),
    ("village-of-tarrytown", "leaves out village taxes"),
])
def test_pages_state_what_is_missing(built, place, words):
    assert words in (built / f"{place}.html").read_text()


def test_chart_breaks_where_a_year_is_missing():
    rows = [{"year": y, "label": str(y), "spent": 5e6} for y in (2014, 2015, 2019, 2020)]
    assert [len(run) for run in site.line_chart(rows, [("spent", "Spending")])["lines"][0]["runs"]] == [2, 2]


def test_special_districts_are_kept_apart(built):
    page = (built / "greenburgh-eleven-union-free-school-district.html").read_text()
    assert "levies no property tax" in page and "village taxes" not in page
    county = (built / "index.html").read_text()
    regular, special = county.split("<summary>School districts</summary>")[1].split("<summary>Special school districts</summary>")
    assert "Greenburgh Eleven" in special and "Greenburgh Eleven" not in regular


def test_the_tax_split_and_total_spending_are_told_apart(built):
    page = (built / "new-rochelle.html").read_text()
    table = page.split('id="tax"')[1].split("</table>")[0]
    assert sum(int(n) for n in re.findall(r'data-fact="share[^>]*>(\d+)%', table)) in (99, 100, 101)
    assert "levy" not in re.sub(r'data-bills="[^"]*"', "", table)  # what is raised in all does not follow the rates
    spending = page.split('id="bodies"')[1]
    assert "property tax pays only part of them" in spending
    assert len(re.findall(r'data-fact="taxpart', spending)) == 3


def test_every_page_says_where_the_money_came_from(built):
    for path in built.glob("*.html"):
        text = path.read_text()
        if 'id="history"' in text:  # a government's or district's own page
            assert 'id="revenue"' in text, path.name
    city = (built / "city-of-new-rochelle.html").read_text()
    assert city.index('id="budget-revenue"') < city.index('id="budget"') < city.index('id="revenue"') < city.index('id="spending"')
    # The lines read from this book leave out the tax levy, so its revenue is not shown as the budget's.
    assert 'id="budget-revenue"' not in (built / "city-of-mount-vernon.html").read_text()
    assert "listed only as miscellaneous revenues" in (built / "index.html").read_text()


@pytest.mark.parametrize("function, object_, description, group", [
    ("1330", "1001", "PROP TAXES-CURR", "Property tax"), ("0000", "1002", "APPR FUND BALANCE", "Savings from earlier years"),
    ("1310", "9998", "APPROPRIATED FB", "Savings from earlier years"), ("1235", "", "SALES TAX", "Sales and use taxes"),
    ("1255", "5", "Passport Application Fee", "Fees and charges"), ("1310", "3005", "STATE AID-MTG TAX", "State aid"),
    ("1310", "9000", "UNKNOWN", None),
])
def test_revenue_groups(function, object_, description, group):
    assert site.revenue_group({"function": function, "object": object_, "description": description}) == group


def test_revenue_that_does_not_pay_for_the_spending_is_not_shown():
    import polars as pl
    rows = [{"fund": "A", "side": "expense", "function": "1010", "object": "1", "description": "PAY", "amount": 100.0},
            {"fund": "A", "side": "revenue", "function": "", "object": "1001", "description": "TAX", "amount": 99.0}]
    assert site.budgeted_revenue(pl.DataFrame(rows))["groups"][0]["name"] == "Property tax"
    rows[1]["amount"] = 90.0
    assert site.budgeted_revenue(pl.DataFrame(rows)) is None


def test_every_change_names_the_year_it_is_measured_from(built):
    for path in built.glob("*.html"):
        text = path.read_text()
        assert not re.search(r"<th[^>]*>(Change|Percent)</th>", text), path.name
        for years in re.findall(r'class="compare"[^>]* data-years="([^"]+)"', text):
            years = json.loads(html.unescape(years))
            assert [y["end"] for y in years] == sorted({y["end"] for y in years}, reverse=True), path.name
    school = (built / f"{SCHOOL}.html").read_text()
    assert 'Change from <span class="from">FY2025-26</span>' in school
    city = (built / "city-of-new-rochelle.html").read_text()
    assert 'Percent change from <span class="from">FY2024</span>' in city
    assert '<option value="2011">FY2011</option>' in city


def test_a_wrong_amount_in_an_earlier_year_is_caught(built):
    truth = verify.expected(ROOT / "data")
    text = (built / "city-of-new-rochelle.html").read_text()
    errors, count = verify.check_years(text, truth)
    assert not errors and count > 30
    total = f"{round(truth['spending|city-of-new-rochelle|2015'])}"
    assert verify.check_years(text.replace(total, "5"), truth)[0]


def test_part_of_a_total_the_state_does_not_itemize_is_shown():
    model = Model(ROOT / "data", ROOT / "reference")
    revenue = site.actual_revenue(model, "city-of-new-rochelle")
    at = [y["end"] for y in revenue["past"]].index(2018)
    reported = next(s.revenue for s in model.history("city-of-new-rochelle") if s.period.end.year == 2018)
    assert revenue["past_total"][at] == pytest.approx(reported)
    assert any(g["name"] == "Not listed by source" and g["past"][at] for g in revenue["groups"])


def test_tax_figures_say_whose_tax_they_are(built):
    def words(name):
        section = (built / f"{name}.html").read_text().partition('id="tax"')[2].partition("</section>")[0]
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", section))
    assert "Property owners in the Town of Greenburgh part of the Edgemont school district pay" in words("edgemont-union-free-school-district")
    assert "for a home outside a village" in words("greenburgh")
    assert "in the village of Ardsley, Dobbs Ferry" in words("greenburgh")
    assert "village" not in words("new-rochelle") and "village" not in words("somers")


def words(built, name):
    text = re.sub(r"<nav.*?</nav>", "", (built / f"{name}.html").read_text(), flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))


def test_the_reason_for_no_tax_estimate_fits_the_place(built):
    assert "charges no property tax of its own" in words(built, "town-of-scarsdale")
    assert "leaves out village taxes" in words(built, "village-of-scarsdale")
    rye = words(built, "town-of-rye")
    assert "Everyone in this town also pays village tax" in rye and "outside a village" not in rye


def test_an_overview_says_which_governments_a_home_pays(built):
    greenburgh = words(built, "greenburgh")
    assert "For example, a $700,000 home in the Town of Greenburgh, outside its villages and in the Greenburgh school district, pays" in greenburgh
    assert "Schools (each home is in one district)" in greenburgh and "Village of Tarrytown" in greenburgh
    assert "Town (each home is in one)" in words(built, "briarcliff-manor")
    assert "each home" not in words(built, "new-rochelle")


def test_residents_are_dated_by_the_census_they_come_from(built):
    assert "residents in the 2010 census" in words(built, "village-of-elmsford")
    assert "residents in the 2020 census" in words(built, "city-of-mount-vernon")


def test_percent_says_where_a_large_change_started():
    assert site.percent(150, 100, "FY2024") == "+50.0%"
    assert site.percent(6_000_000, 76_000, "FY2024") == "from $76,000"
    assert site.percent(5, 0, "FY2011") == "none in FY2011"


def test_the_county_figure_is_not_read_as_everyones(built):
    page = words(built, "index")
    assert "These figures are for the county government only." in page
    assert page.index("operating budget is") < page.index("Actual spending from all of the county's funds")


def test_a_missing_report_is_explained(built):
    assert "no report for FY2016 to FY2018" in words(built, "city-of-mount-vernon")
    assert "no report for" not in words(built, "city-of-new-rochelle")


def test_only_yonkers_has_a_city_income_tax(built):
    def groups(name):
        revenue = (built / f"{name}.html").read_text().partition('id="revenue"')[2].partition("</table>")[0]
        return re.findall(r'<th scope="row">([^<]+)</th>', revenue)
    assert "City income tax" in groups("city-of-yonkers") and "City income tax" not in groups("city-of-peekskill")
