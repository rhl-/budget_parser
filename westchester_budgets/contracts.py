"""Find the union contracts each place, or the union itself, posts on its website.

Only links and dates are kept. A contract's own dates are used where it can be
read, and the words of the link where it cannot.

The state labor board's contracts are at Cornell University (perb.ny.gov/collective-bargaining-agreements),
which turns programs away, so they are not searched here.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date, datetime

import pymupdf

from .finder import DOCUMENT, Browser, Refused, Subject

COLUMNS = ("place", "union", "kind", "starts", "ends", "text", "url", "page", "result", "found")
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
                   r"budget|construction|vendor|inter-?municipal|lease|\bform\b|calendar|handbook|student|safety plan|schedule|policy|policies|collection", re.I)
MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
A_DATE = rf"({MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(20\d\d|19\d\d)|(\d{{1,2}})[/.](\d{{1,2}})[/.](20\d\d|19\d\d|\d\d)(?!\d)"
SPAN = re.compile(rf"(?:{A_DATE})\s*(?:,\s*)?(?:and\s+(?:ending|expiring|terminating)|(?:up )?to(?: and including)?|through(?: and including)?|until|[-–—])\s*(?:{A_DATE})", re.I)
YEARS = re.compile(r"(?<!\d)((?:19|20)\d\d)[\s-]*(?:[-–/]|to)[\s-]*(?:20)?(\d\d)(?!\d)", re.I)


def _words(text: str, url: str) -> str:
    name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1])
    return f"{text} {re.sub(r'[_+]', ' ', name)}"


def union(text: str) -> str:
    """The kind of staff covered, from the first pattern that fits, or an empty string."""
    return next((name for name, words in UNIONS if re.search(words, text, re.I)), "")


def names_contract(text: str, url: str, on_page: bool = False, heading: str = "") -> bool:
    words = _words(text, url)
    on_page = on_page or bool(re.search(r"contracts|bargaining|union|labor agreements", heading, re.I))
    if OTHER.search(words):
        return False
    if re.search(LABOR, words, re.I):
        return True
    named = re.search(ANY_UNION, words, re.I)
    if named and re.search(r"contract|agreement|\bmoa\b", words, re.I):
        return True
    # On a contracts page the staff's name, or a span of years, is enough.
    return on_page and bool(named or YEARS.search(words) or re.search(r"teachers|support staff|\bstaff association", words, re.I))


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


def terms(text: str) -> list[tuple[str, str]]:
    """Every span of one to twelve years in the text, as ISO dates."""
    found = []
    for m in SPAN.finditer(re.sub(r"\s+", " ", text)):
        starts, ends = _day(*m.groups()[:6]), _day(*m.groups()[6:])
        if starts and ends and 330 <= (ends - starts).days <= 12 * 366:
            found.append((starts.isoformat(), ends.isoformat()))
    return found


def term(text: str, link_ends: str = "") -> tuple[str, str]:
    """The contract's own dates. An earlier contract is often named too, so the latest
    span counts, or the one that agrees with the link when the link names a year. Raises
    are listed year by year, so of spans that end together the longest is the contract."""
    found = [x for x in terms(text) if not link_ends or x[1][:4] == link_ends[:4]]
    ends = max((e for _, e in found), default="")
    return min((x for x in found if x[1] == ends), default=("", ""))


def describe(text: str, link: str, heading: str) -> dict:
    words = _words(text, link)
    starts, ends = term(text)
    if not ends:
        starts, ends = link_term(words)
    if not ends and (m := re.search(r"(?:expires|through|thru|until)\s+(\d{1,2})[/. ](\d{1,2})[/. ](\d{4}|\d\d)(?!\d)", words, re.I)):
        day = _day(None, None, None, *m.groups())
        ends = day.isoformat() if day else ""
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
    starts, ends = term(text, document["ends"])
    document["union"] = document["union"] or union(text[:1500])
    if not ends:
        return document | {"result": "dates from link" if document["ends"] else "no dates found"}
    return document | {"starts": starts, "ends": ends, "result": "ok"}
