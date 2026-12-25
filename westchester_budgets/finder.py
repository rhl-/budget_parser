"""Find and download the budget documents each place posts on its website.

Starts at the home page, follows the links most likely to lead to budgets, and
keeps documents whose link names a budget. It says who it is, obeys robots.txt,
waits between requests, and gives up on a site that refuses it.
"""
from __future__ import annotations

import hashlib
import heapq
import html
import http.client
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

USER_AGENT = "westchester-budgets/0.1 (+https://github.com/rhl-/budget_parser)"
WAIT = 1.0
MAX_PAGES = 40
MAX_SECONDS = 420
MAX_BYTES = 100_000_000
MAX_DOCUMENTS = 120
REFUSED = {401, 403, 406, 429, 451, 503}

BUDGET = re.compile(r"budget", re.I)
# Budget-related papers that are not the budget.
OTHER = re.compile(
    r"minutes|agenda|calendar|notice|hearing|newsletter|flyer|postcard|absentee|ballot|application|transfer|resolution|"
    r"committee|survey|timeline|audit|faq|questions|video|registration|press|letter|message|memo|vote\b|results|"
    r"energy|carbon|participatory|budget request|instructions|assessment roll|financial (report|statement)|acfr|fees|"
    r"\bida\b|rescue plan|arpa|citizens.{0,3}guide", re.I)
STAGES = (("presentation", r"presentation|slides|workshop|overview|\.pptx"), ("adopted", r"adopted|approved"),
          ("tentative", r"tentative|preliminary|first pass|second pass"), ("proposed", r"proposed|recommended|executive budget"),
          ("adopted", r"\bfinal"))
YEARS = re.compile(r"(?<!\d)(20[0-3]\d)\s*(?:[-–_/ ]|to)\s*(?:20)?([0-3]\d)(?!\d)|(?<!\d)(20[0-3]\d)(?!\d)|\bFYE?\s*'?([0-3]\d)\b"
                   r"|(?<![\d-])([12]\d)[-/]([123]\d)(?![\d/-])", re.I)
PAGE_WORDS = ((r"budget", 10), (r"financ|business (office|admin|service)|comptroller|treasurer|fiscal", 5),
              (r"department|government|district|administration|document|transparen|board of ed|archive", 2))
SKIP_PAGE = re.compile(r"\.(jpe?g|png|gif|svg|ics|mp[34]|docx?|xlsx?|pptx?|zip|css|js|xml)$|/(calendar|event|login|search)|"
                       r"[?&](month|day|date|sort|print|share)=", re.I)
DOCUMENT = re.compile(r"\.pdf($|\?)|/documentcenter/view/|/resource-manager/view/|/sites/[^/]+/files/.*\.pdf|"
                      r"drive\.google\.com/(file/d/|open\?id=|uc\?)|showpublisheddocument|/viewfile/|/home/showdocument|archive\.aspx\?adid=|/\d+-[^/]+/file$", re.I)


class Links(HTMLParser):
    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base, self.links, self.href, self.text, self.heading, self.in_heading = base, [], None, [], "", False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base" and attrs.get("href"):
            self.base = urllib.parse.urljoin(self.base, attrs["href"])
        if tag == "a" and attrs.get("href"):
            self.close_link()
            self.href, self.text = attrs["href"], [attrs.get("title") or attrs.get("aria-label") or ""]
        if tag in ("h1", "h2", "h3", "h4"):
            self.in_heading, self.heading = True, ""

    def handle_data(self, data):
        if self.href is not None:
            self.text.append(data)
        if self.in_heading:
            self.heading += data

    def handle_endtag(self, tag):
        if tag == "a":
            self.close_link()
        if tag in ("h1", "h2", "h3", "h4"):
            self.in_heading = False

    def close_link(self):
        if self.href is not None:
            try:
                url = urllib.parse.urldefrag(urllib.parse.urljoin(self.base, self.href.strip()))[0]
            except ValueError:
                url = ""
            if url.startswith("http"):
                self.links.append((url, squeeze(" ".join(self.text)), squeeze(self.heading)))
        self.href = None


def read_links(address: str, page: str) -> list[tuple[str, str, str]]:
    """(address, words, heading) of each link, including links a script would write in later."""
    reader = Links(address)
    reader.feed(page)
    reader.close_link()
    found = reader.links
    if "\\u003c" in page.lower() or '\\"' in page:
        plain = re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), page, flags=re.I)
        inner = Links(address)
        for piece in re.findall(r"<a\b[^>]{0,2000}>.{0,400}?</a>", plain.replace('\\"', '"').replace("\\/", "/"), re.S | re.I):
            inner.feed(piece)
        inner.close_link()
        known = {link for link, _, _ in found}
        found = found + [x for x in inner.links if x[0] not in known]
    return found


def forwards_to(address: str, page: str) -> str:
    """Where a page that only passes readers on would send them, or nothing."""
    m = re.search(r"<meta[^>]+http-equiv=[\"']?refresh[\"']?[^>]*content=[\"']\s*\d+\s*;\s*url=([^\"']+)", page, re.I)
    return urllib.parse.urljoin(address, m[1].strip()) if m else ""


def site_map(home: str, browser) -> list[str]:
    """The pages a site lists for visiting programs. Menus written by scripts are missing from the pages themselves."""
    try:
        body = browser.get(urllib.parse.urljoin(home, "/sitemap.xml"), 20_000_000)[2]
    except (Refused, OSError, ValueError):
        return []
    return [html.unescape(x.strip()) for x in re.findall(r"<loc>(.*?)</loc>", body.decode("utf-8", "replace"), re.S)]


def squeeze(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def budget_year(*texts: str) -> str | None:
    """The budget year named in the first text that has one, as 2026 or 2025-26."""
    for text in texts:
        found = []
        for m in YEARS.finditer(urllib.parse.unquote(text)):
            if m[1] and int(m[2]) == (int(m[1]) + 1) % 100:
                found.append(f"{m[1]}-{m[2]}")
            elif m[1] or m[3]:
                found.append(m[1] or m[3])
            elif m[4]:
                found.append(f"20{m[4]}")
            elif int(m[6]) == int(m[5]) + 1:
                found.append(f"20{m[5]}-{m[6]}")
        if found:
            return max(found)
    return None


def stage(text: str) -> str:
    return next((name for name, words in STAGES if re.search(words, text, re.I)), "unlabeled")


def names_budget(text: str, url: str) -> bool:
    """Whether a link is to a budget, going by its own words before its address."""
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path).replace("_", " ").replace("-", " ").split("/")[-1]
    words = f"{text} {path}"
    return bool(BUDGET.search(words)) and not OTHER.search(words)


def site_of(url: str) -> str:
    return ".".join((urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.").split(".")[-2:])


def download_address(url: str) -> str:
    """Google Drive's viewer links, turned into the file itself."""
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:.*&)?id=)([\w-]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m[1]}"
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit(parts._replace(path=urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=~"),
                                                  query=urllib.parse.quote(parts.query, safe="=&%/:?+,;@")))


class Refused(Exception):
    pass


@dataclass
class Browser:
    """One place's visit: remembers robots.txt and when it last asked."""
    wait: float = WAIT
    last: float = 0
    robots: dict = field(default_factory=dict)

    def get(self, url: str, limit: int = 5_000_000) -> tuple[str, str, bytes]:
        """Return (final address, content type, body)."""
        url = download_address(url)
        if not self.allowed(url):
            raise Refused("robots.txt")
        parts = urllib.parse.urlsplit(url)
        rules = self.robots[f"{parts.scheme}://{parts.netloc}"]
        return self._ask(url, limit, float(rules.crawl_delay(USER_AGENT) or 0))

    def _ask(self, url, limit, pause=0.0):
        """Ask once, after waiting as long as the site's rules want between two requests, and never less than our own wait."""
        time.sleep(max(0.0, self.last + max(self.wait, pause) - time.monotonic()))
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf,*/*"})
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise OSError(f"larger than {limit:,} bytes")
                return response.url, response.headers.get_content_type(), body
        except urllib.error.HTTPError as error:
            # Amazon's file storage answers "access denied" when a file does not exist, so this is a host without rules.
            if error.code == 403 and url.endswith("/robots.txt") and error.headers.get("Server") == "AmazonS3" and b"<Code>AccessDenied</Code>" in error.read(2000):
                raise OSError("no robots.txt") from None
            if error.code in REFUSED:
                raise Refused(f"HTTP {error.code}") from None
            raise
        except http.client.HTTPException as error:  # an answer that breaks off, for example
            raise OSError(f"broken answer: {error!r}") from None
        finally:
            self.last = time.monotonic()

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        root = f"{parts.scheme}://{parts.netloc}"
        if root not in self.robots:
            rules = urllib.robotparser.RobotFileParser()
            try:
                rules.parse(self._ask(f"{root}/robots.txt", 500_000)[2].decode("utf-8", "replace").splitlines())
            except Refused as why:
                # A site that will not show its rules has refused; a busy one may be tried another day.
                rules.disallow_all = True
                self.robots[root] = rules
                raise Refused(f"{why} for robots.txt") from None
            except (OSError, ValueError):
                rules.allow_all = True
            self.robots[root] = rules
        return self.robots[root].can_fetch(USER_AGENT, url)


def page_score(url: str, text: str, page_words=PAGE_WORDS) -> int:
    words = f"{text} {urllib.parse.urlsplit(url).path}"
    return sum(points for pattern, points in page_words if re.search(pattern, words, re.I))


def wants_budget(text: str, link: str, on_page: bool, heading: str) -> bool:
    return names_budget(text, link) or (on_page and names_budget(f"budget {text}", link) and bool(budget_year(text, link))
                                        and stage(f"{text} {link}") != "unlabeled")


def page_of_one_budget(url: str) -> str:
    """The words of an address such as /537/Adopted-Budget-for-Fiscal-Year-2026-2027. Every file on that page is part of that budget."""
    words = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1])
    return re.sub(r"[-_ ]+", " ", words) if stage(re.sub(r"[-_]+", " ", words)) == "adopted" and names_budget("", url) and budget_year(words) else ""


def describe_budget(text: str, link: str, heading: str) -> dict:
    name = link.split("/")[-1]
    return {
        "budget_year": budget_year(text, urllib.parse.urlsplit(link).path.split("/")[-1], heading),
        "stage": next((x for x in map(stage, (text, urllib.parse.unquote(name).replace("_", " "), heading)) if x != "unlabeled"),
                      "unlabeled"),
    }


@dataclass(frozen=True)
class Subject:
    """What a visit looks for."""
    page: re.Pattern  # names a page that is all about it
    page_words: tuple  # points for links likely to lead there
    document: re.Pattern  # addresses that are documents, not pages
    wants: Callable[[str, str, bool, str], bool]  # (words, address, on such a page, heading above it)
    describe: Callable[[str, str, str], dict]  # (words, address, heading)


BUDGETS = Subject(BUDGET, PAGE_WORDS, DOCUMENT, wants_budget, describe_budget)


def explore(home: str, browser: Browser, start: str | None = None, max_pages=MAX_PAGES, max_seconds=MAX_SECONDS,
            subject: Subject = BUDGETS) -> tuple[list[dict], dict]:
    """Return (links to the subject's documents, what happened)."""
    started = time.monotonic()
    queue, seen, documents = [(-100, 0, home, "")], {home}, {}
    if start:
        queue.append((-90, 1, start, ""))
        seen.add(start)
    report = {"pages": 0, "status": "ok", "detail": "", "failed_pages": 0}
    sites = {site_of(home)}
    while queue and report["pages"] < max_pages and time.monotonic() - started < max_seconds:
        score, _, url, _ = heapq.heappop(queue)
        try:
            final, kind, body = browser.get(url)
        except (Refused, OSError, ValueError) as error:
            if url == home:
                report |= {"status": "refused" if isinstance(error, Refused) else "failed", "detail": str(error)[:200]}
                return [], report
            report["failed_pages"] += 1
            continue
        if url == home:
            sites.add(site_of(final))
        report["pages"] += 1
        if kind != "text/html" or site_of(final) not in sites:
            continue
        page = body.decode("utf-8", "replace")
        links = read_links(final, page)
        if (onward := forwards_to(final, page)) and site_of(onward) in sites:
            links.append((onward, "budget", ""))  # so that it is visited next
        if url == home:
            named = [(x, re.sub(r"[-_/ ]+", " ", urllib.parse.unquote(urllib.parse.urlsplit(x).path)).strip(), "") for x in site_map(final, browser)]
            links += [x for x in named if subject.document.search(x[0]) or page_score(x[0], x[1], subject.page_words) >= 5]
        on_page = bool(subject.page.search(f"{final} {url}"))
        whole = page_of_one_budget(final) if subject is BUDGETS else ""
        for link, text, heading in links:
            if link.endswith("/file"):  # the button only says "Download"; the address before it has the name
                text = re.sub(r"^\d+ ", "", re.sub(r"[-_]+", " ", urllib.parse.unquote(link.split("/")[-2])))
            if subject.document.search(link):
                if whole and names_budget(f"budget {text}", link) and not budget_year(text, link):
                    documents[link] = {"url": link, "text": text[:200], "page": final, **subject.describe(text, link, whole)}
                elif subject.wants(text, link, on_page, heading):
                    documents.setdefault(link, {"url": link, "text": text[:200], "page": final, **subject.describe(text, link, heading)})
            elif link not in seen and site_of(link) in sites and not SKIP_PAGE.search(link):
                bonus = 3 if on_page else 0
                points = page_score(link, text, subject.page_words) + bonus
                if points > bonus:
                    seen.add(link)
                    heapq.heappush(queue, (-points, len(seen), link, text))
    return list(documents.values()), report


def save(documents: list[dict], folder: Path, place: str, browser: Browser, limit=MAX_DOCUMENTS) -> list[dict]:
    """Download the newest documents, naming each by place, year, stage and fingerprint."""
    order = {"adopted": 0, "proposed": 1, "tentative": 2, "unlabeled": 3, "presentation": 4}
    documents = sorted(documents, key=lambda d: (order[d["stage"]], d["url"]))
    documents.sort(key=lambda d: d["budget_year"] or "", reverse=True)
    names: dict[str, str] = {}
    for doc in documents[limit:]:
        doc["result"] = "waiting for a later visit"
    for doc in documents[:limit]:
        try:
            _, _, body = browser.get(doc["url"], MAX_BYTES)
        except (Refused, OSError, ValueError) as error:
            doc["result"] = f"{'refused' if isinstance(error, Refused) else 'failed'}: {str(error)[:120]}"
            continue
        if not body[:1024].lstrip().startswith(b"%PDF"):
            doc["result"] = "not a PDF"
            continue
        digest = hashlib.sha256(body).hexdigest()
        if digest not in names:
            names[digest] = f"{place}_{doc['budget_year'] or 'undated'}_{doc['stage']}_{digest[:8]}.pdf"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / names[digest]).write_bytes(body)
        doc |= {"result": "ok", "file": names[digest], "sha256": digest, "bytes": len(body),
                "found": date.today().isoformat()}
    return documents
