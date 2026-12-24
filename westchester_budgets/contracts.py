"""Find union contracts: on each place's website, and in the state labor board's library.

The Public Employment Relations Board's contracts are kept by Cornell University.
The library's documents are for noncommercial educational use, so only links are
kept here, never copies. Contracts on a website are read for their dates, which
are more reliable than the words of a link.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from datetime import date, datetime

import pymupdf

from .finder import DOCUMENT, Browser, Refused, Subject

COLUMNS = ("place", "union", "kind", "starts", "ends", "text", "url", "page", "result", "found")
LIBRARY = "https://ecommons.cornell.edu"
COLLECTION = "7603db13-cd5d-46ce-abd3-05c6f3b41b0b"
MAX_BYTES = 60_000_000

LABOR = r"collective bargaining|\bcba\b|\bmo[au]\b|memorand(?:um|a) of (?:agreement|understanding)|labor (?:contract|agreement)|union (?:contract|agreement)"
UNIONS = (
    ("teachers", r"teachers?\W*(?:'s)? (?:association|federation|union|contract|agreement|cba)|congress of teachers|federation of teachers|united school employees|\bfuse\b"),
    ("administrators", r"administrators|principals|supervisors"),
    ("aides", r"\baides?\b|teaching assistants|paraprofessionals"),
    ("nurses", r"nurses"),
    ("office staff", r"secretar|clerical"),
    ("police", r"\bpba\b|police|superior officers|detectives"),
    ("fire", r"fire ?fighters|fire officers|\biaff\b|\buffa\b"),
    ("custodians", r"custodia"),
    ("Teamsters", r"teamsters|local 456"),
    ("CSEA", r"\bcsea\b|civil service employees"),
    ("other", r"\bseiu\b|\bafscme\b|\bdpw\b|crossing guards|correction officers"),
)
ANY_UNION = "|".join(words for _, words in UNIONS)
# Papers that mention a contract but are not one with a union.
OTHER = re.compile(r"minutes|agenda|\brfp\b|\bbid\b|request for|superintendent|application|benefit|insurance|enrollment|press|news|"
                   r"budget|construction|vendor|inter-?municipal|lease|\bform\b|calendar|handbook|student|safety plan", re.I)
MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
A_DATE = rf"({MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(20\d\d|19\d\d)|(\d{{1,2}})/(\d{{1,2}})/(20\d\d|19\d\d|\d\d)(?!\d)"
SPAN = re.compile(rf"(?:{A_DATE})\s*(?:,\s*)?(?:and\s+(?:ending|expiring|terminating)|(?:up )?to(?: and including)?|through(?: and including)?|until|[-–—])\s*(?:{A_DATE})", re.I)
YEARS = re.compile(r"(?<!\d)((?:19|20)\d\d)[\s-]*(?:[-–/]|to)[\s-]*(?:20)?(\d\d)(?!\d)", re.I)


def _words(text: str, url: str) -> str:
    name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1])
    return f"{text} {re.sub(r'[_+]', ' ', name)}"


def union(text: str) -> str:
    """The kind of staff covered, from the first pattern that fits, or an empty string."""
    return next((name for name, words in UNIONS if re.search(words, text, re.I)), "")


def names_contract(text: str, url: str, on_page: bool = False) -> bool:
    words = _words(text, url)
    if OTHER.search(words):
        return False
    if re.search(LABOR, words, re.I):
        return True
    named = re.search(ANY_UNION, words, re.I)
    # On a contracts page the union's name, or a span of years, is enough.
    return bool(named and re.search(r"contract|agreement|\bmoa\b", words, re.I)) or (on_page and bool(named or YEARS.search(words)))


def kind(text: str) -> str:
    return "amendment" if re.search(r"\bmo[au]\b|memorand|side letter|amend|addendum|extension", text, re.I) else "contract"


def link_term(text: str) -> tuple[str, str]:
    """First and last year named in a link such as 'PTA 2024-2028'."""
    spans = [(int(a), int(a[:2] + b)) for a, b in YEARS.findall(text)]
    spans = [(a, b) for a, b in spans if 0 < b - a <= 12]
    return tuple(map(str, max(spans, key=lambda x: x[1]))) if spans else ("", "")


def _day(month, day, year, m, d, y) -> date | None:
    try:
        if month:
            return datetime.strptime(f"{month} {day} {year}", "%B %d %Y").date()
        return date(int(y) + (2000 if len(y) == 2 else 0), int(m), int(d))
    except ValueError:
        return None


def term(text: str) -> tuple[str, str]:
    """The first span of one to twelve years a contract gives, as ISO dates."""
    text = re.sub(r"\s+", " ", text)
    for m in SPAN.finditer(text):
        starts, ends = _day(*m.groups()[:6]), _day(*m.groups()[6:])
        if starts and ends and 330 <= (ends - starts).days <= 12 * 366:
            return starts.isoformat(), ends.isoformat()
    return "", ""


def describe(text: str, link: str, heading: str) -> dict:
    words = _words(text, link)
    starts, ends = link_term(words)
    return {"union": union(words) or union(heading), "kind": kind(words), "starts": starts, "ends": ends}


CONTRACTS = Subject(
    page=re.compile(r"contracts|collective|bargaining|union|labor|agreements", re.I),
    page_words=((r"union|bargaining|labor relations|employment (contract|agreement)|collective", 12), (r"contracts|agreements", 8),
                (r"human.resources|personnel|employment|civil.service", 7), (r"business (office|admin|service)|staff\b|transparen", 4),
                (r"department|government|district|administration|document|archive", 2)),
    document=re.compile(DOCUMENT.pattern + r"|boarddocs\.com/.*(goto|files)|laserfiche.*docview|sharepoint\.com/:b:|/doclink/", re.I),
    wants=names_contract,
    describe=describe,
)


def read(document: dict, browser: Browser) -> dict:
    """Replace a link's years with the dates printed in the contract, where it can be opened."""
    document = {**document, "found": date.today().isoformat()}
    try:
        _, _, body = browser.get(document["url"], MAX_BYTES)
    except (Refused, OSError, ValueError) as error:
        return document | {"result": f"not opened: {str(error)[:100]}"}
    if not body[:1024].lstrip().startswith(b"%PDF"):
        return document | {"result": "not a PDF"}
    try:
        with pymupdf.open(stream=body, filetype="pdf") as pdf:
            text = " ".join(page.get_text() for page in pdf)
    except (RuntimeError, ValueError):
        return document | {"result": "unreadable PDF"}
    if len(text.split()) < 50:
        return document | {"result": "scanned, dates from link"}
    starts, ends = term(text)
    document["union"] = document["union"] or union(text[:1500])
    if not ends:
        return document | {"result": "no dates found in text"}
    return document | {"starts": starts, "ends": ends, "result": "ok"}


def _title_place(place: dict) -> re.Pattern:
    """How the library names a government: 'New Rochelle, City of and ...'."""
    name, sort = place["name"], place["kind"]
    if sort in ("city", "town", "village", "county"):
        bare = re.sub(r"^(City|Town|Village|County) of ", "", name)
        bare = bare.replace("Mount ", "(?:Mount|Mt\\.?) ")
        return re.compile(rf"^{bare},? \(?{sort}\b(?: of\b|(?! school))|^{sort} of {bare}\b|^{bare} {sort}\b(?! school)", re.I)
    bare = re.split(r" (?:Union|Central|City|School)\b", name.replace("Union Free School District Of The ", ""))[0]
    bare = bare.replace("Mount ", "(?:Mount|Mt\\.?) ")
    return re.compile(rf"^{bare}\b.*\b(?:School|UFSD|CSD)", re.I)


def library(places: list[dict], browser: Browser) -> tuple[list[dict], str]:
    """Contracts the labor board's library holds, and a note if it could not be searched."""
    found: dict[tuple, dict] = {}
    for place in places:
        pattern = _title_place(place)
        bare = re.sub(r"^(City|Town|Village|County) of |^Union Free School District Of The | (Union Free|Central|City)? ?School District$", "", place["name"])
        number, pages = 0, 1
        while number < pages:
            query = urllib.parse.urlencode({"scope": COLLECTION, "query": f'"{bare}"', "dsoType": "item", "size": 100, "page": number})
            try:
                answer = json.loads(browser.get(f"{LIBRARY}/server/api/discover/search/objects?{query}")[2])["_embedded"]["searchResult"]
            except (Refused, OSError, ValueError, KeyError) as error:
                return list(found.values()), f"library search stopped at {place['place']}: {error}"
            pages, number = answer["page"]["totalPages"], number + 1
            for entry in answer["_embedded"]["objects"]:
                item = entry["_embedded"]["indexableObject"]
                title = item["name"]
                if pattern.search(title):
                    issued = re.search(r"\((\d{4})\)\s*$", title)
                    found[place["place"], item["uuid"]] = {
                        "place": place["place"], "union": union(re.split(r"\band\b", title, maxsplit=1)[-1]), "kind": kind(title),
                        "starts": issued[1] if issued else "", "ends": "", "text": title[:300],
                        "url": f"https://hdl.handle.net/{item['handle']}", "page": f"{LIBRARY}/collections/{COLLECTION}",
                        "result": "listed", "found": date.today().isoformat()}
    return list(found.values()), ""
