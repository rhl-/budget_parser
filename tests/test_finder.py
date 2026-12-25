import http.client
import http.server
import threading

import pytest

from westchester_budgets import finder, websites


@pytest.mark.parametrize("text, year", [
    ("2025-26 Adopted Budget", "2025-26"), ("2025-2026 Budget", "2025-26"), ("Adopted_Budget_2026.pdf", "2026"),
    ("FY26 Budget", "2026"), ("Budget 2019 revised 2020", "2020"), ("Budget", None), ("26-27 Budget Analysis", "2026-27"), ("P4-26-28", None), ("View/120251", None),
])
def test_budget_year(text, year):
    assert finder.budget_year(text) == year


@pytest.mark.parametrize("text, url, wanted", [
    ("2026 Adopted Budget", "https://x.gov/DocumentCenter/View/9", True),
    ("Click here", "https://x.gov/files/2026_tentative_budget.pdf", True),
    ("Notice of Budget Hearing", "https://x.gov/a.pdf", False),
    ("Budget Committee Minutes", "https://x.gov/a.pdf", False),
    ("Dog license", "https://x.gov/a.pdf", False),
])
def test_names_budget(text, url, wanted):
    assert finder.names_budget(text, url) is wanted


@pytest.fixture
def town():
    pages = {
        "/robots.txt": ("text/plain", b"User-agent: *\nDisallow: /private/"),
        "/": ("text/html", b'<a href="/finance">Finance</a> <a href="/parks">Parks</a> <a href="/private/budget">Budget</a>'),
        "/finance": ("text/html", b'<h2>2026 budgets</h2><a href="/a.pdf">Adopted Budget</a><a href="/b.pdf">Budget 2025</a>'
                                  b'<a href="/c.pdf">Budget hearing notice</a>'),
        "/a.pdf": ("application/pdf", b"%PDF-1.7 adopted"),
        "/b.pdf": ("text/html", b"Sorry, moved"),
    }
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            kind, body = pages.get(self.path, ("text/html", None))
            self.send_response(200 if body else 403)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", asked
    server.shutdown()


def test_finds_and_saves_only_budgets(town, tmp_path):
    home, asked = town
    browser = finder.Browser(wait=0)
    documents, report = finder.explore(home + "/", browser)
    assert report["status"] == "ok"
    documents = finder.save(documents, tmp_path, "town-of-x", browser)
    assert [(d["budget_year"], d["stage"], d["result"]) for d in documents] == [
        ("2026", "adopted", "ok"), ("2025", "unlabeled", "not a PDF")]
    assert [p.name for p in tmp_path.iterdir()] == [documents[0]["file"]]
    assert documents[0]["file"].startswith("town-of-x_2026_adopted_")
    assert "/private/budget" not in asked and "/parks" not in asked


def test_a_refusal_ends_the_visit(town):
    home, asked = town
    documents, report = finder.explore(home + "/closed", finder.Browser(wait=0))
    assert documents == [] and report["status"] == "refused"
    assert asked.count("/closed") == 1


@pytest.mark.parametrize("text, wanted", [
    ("2026 Adopted Budget", "adopted"), ("2026-Proposed-City-Budget-Presentation---FINAL", "presentation"),
    ("Proposed Budget FINAL", "proposed"), ("2025/2026 Final Budget", "adopted"), ("Budget", "unlabeled"),
])
def test_stage(text, wanted):
    assert finder.stage(text) == wanted


def test_reads_links_written_by_scripts():
    page = '<a href="/x">X</a><script>var d="\\u003ca href=\\"https:\\/\\/files.org\\/b.pdf\\"\\u003e2026-27 Budget Book\\u003c/a\\u003e"</script>'
    assert finder.read_links("https://x.org/", page) == [
        ("https://x.org/x", "X", ""), ("https://files.org/b.pdf", "2026-27 Budget Book", "")]


def test_municipal_websites():
    assert websites.municipal([
        {"type": "City", "city_name": "Mt Vernon", "website": {"url": "http://a"}},
        {"type": "Village", "town_name": "Cortlandt", "village_name": "Croton-on-Hudson", "website": {"url": "http://b"}},
        {"type": "County", "website": {"url": "http://c"}},
    ]) == {"city-of-mount-vernon": "http://a", "village-of-croton-on-hudson": "http://b", "county-of-westchester": "http://c"}


def test_waits_as_long_as_the_site_asks(town, monkeypatch):
    home, _ = town
    waits = []
    monkeypatch.setattr(finder.time, "sleep", waits.append)
    browser = finder.Browser(wait=1)
    browser.robots[home] = rules = finder.urllib.robotparser.RobotFileParser()
    rules.parse(["User-agent: *", "Crawl-delay: 5", "Disallow: /private/"])
    browser.get(home + "/finance")
    browser.get(home + "/finance")
    assert 4 < waits[-1] <= 5


class Shelf:
    """A site made of a few pages, for visits that need no network."""
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, limit=0):
        if url not in self.pages:
            raise OSError("404")
        return url, "text/html", self.pages[url].encode()


def test_finds_archives_through_the_site_map():
    site = Shelf({
        "https://x.gov/": "<a href='/news'>News</a>",
        "https://x.gov/sitemap.xml": "<loc>https://x.gov/160/Budgets</loc><loc>https://x.gov/parks</loc>",
        "https://x.gov/160/Budgets": "<a href='/Archive.aspx?AMID=37'>Adopted Budget Archive</a>",
        "https://x.gov/Archive.aspx?AMID=37": "<a href='Archive.aspx?ADID=5'>Fiscal Year 2026 to 2027 Adopted Budget (PDF)</a>",
    })
    documents, report = finder.explore("https://x.gov/", site)
    assert [(d["url"], d["budget_year"], d["stage"]) for d in documents] == [("https://x.gov/Archive.aspx?ADID=5", "2026-27", "adopted")]
    assert report["pages"] == 3


def test_follows_a_page_that_sends_readers_on():
    button = "<a href='/cms/budgets/12-2027-adopted-budget/file'>Download (pdf, 1 MB)</a>"
    site = Shelf({"https://x.gov/": '<meta http-equiv="Refresh" content="0;url=https://x.gov/cms/" />',
                  "https://x.gov/cms/": "<a href='/cms/budgets'>Town Budget</a>", "https://x.gov/cms/budgets": button})
    documents, _ = finder.explore("https://x.gov/", site)
    assert [(d["text"], d["budget_year"], d["stage"]) for d in documents] == [("2027 adopted budget", "2027", "adopted")]


def test_an_answer_that_breaks_off_is_a_failed_page(town, monkeypatch):
    def cut(request, timeout):
        raise http.client.IncompleteRead(b"half")

    monkeypatch.setattr(finder.urllib.request, "urlopen", cut)
    documents, report = finder.explore(town[0] + "/", finder.Browser(wait=0))
    assert documents == [] and report["status"] == "failed"
