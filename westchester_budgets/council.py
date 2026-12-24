"""Pay raises in the labor deals councils and boards approve, read from their agendas and minutes.

`mentions` searches the records for pages about labor deals. The deals to read are then listed in
reference/council_deals.csv, because one agenda holds many subjects and sometimes several unions' deals.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date

import pymupdf

from .raises import OTHER, PERCENT, recognize
from .statements import DATE, as_date

START = re.compile(rf"effective\s+(?:on the first day of the first (?:full )?payroll period following\s+)?(?={DATE.pattern})", re.I)
PAY = re.compile(r"each step on|annual salaries|salaries of all|members' salaries|wage increase|salary increase of|\bsalary schedule\b|% (?:general |salary |base )?increase|"
                 r"salar(?:y|ies) (?:\([^)]*\) )?(?:shall|will) (?:be )?increased?|rate of pay will increase", re.I)
STARTING = re.compile(r"starting (?:salary|rate)", re.I)
# "2% effective June 1, 2020" and "3% salary increases effective June 1, 2021, June 1, 2022 and June 1, 2023"
BEFORE = re.compile(rf"(\d{{1,2}}(?:\.\d+)?) ?%\)?[^%$;.]{{0,70}}?\(?(effective|retroactive)(?: and retroactive)? ?(?:to )?((?:{DATE.pattern}(?:,? and |, )?)+)", re.I)
FISCAL = re.compile(r"\b(20\d\d) ?[/-] ?(?:20)?(\d\d)(?: \d\d/\d\d/\d\d-\d\d/\d\d/\d\d)? (?:[–-] )?(\d(?:\.\d+)?) ?%")
ALIKE = re.compile(rf"((?:\(\d+(?:\.\d+)?%\)\s*){{2,}})((?:{DATE.pattern}\s*){{2,}})", re.I)
FEW_WORDS = 40
MAX_BYTES = 400_000_000  # full meeting packets with scanned plans run past 60 MB


def tidy(text: str) -> str:
    """Undo common scanning slips: "3o/o" and "loA" for 3% and 1%, "1 .75%", and a missing space in "July 1,2021"."""
    text = re.sub(r"\s+", " ", text.replace("’", "'"))
    text = re.sub(r"(?<![\w.])([\dl](?:\.\d+)?)\s?o(?:/o|A)(?!\w)", lambda m: m[1].replace("l", "1") + "%", text)
    text = re.sub(r"(\d) (\.\d+\s?%)", r"\1\2", text)
    text = re.sub(r"\b(July|January) [Il],", r"\1 1,", text)
    return re.sub(r"(\d),(20\d\d)\b", r"\1, \2", text)


def pages(body: bytes, first: int, last: int) -> list[tuple[int, str]]:
    """The text of some pages, by Tesseract for each one that is a picture."""
    found = []
    with pymupdf.open(stream=body, filetype="pdf") as pdf:
        for number in range(first, min(last, len(pdf)) + 1):
            page = pdf[number - 1]
            text = page.get_text()
            if len(text.split()) < FEW_WORDS:
                text = recognize(page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY).tobytes("png"))
            found.append((number, tidy(text)))
    return found


def raises(texts: list[tuple[int, str]], starts: str, ends: str) -> tuple[list[dict], str]:
    """The general raise on each date within the deal, and why none are given if so."""
    found: dict[str, list] = {}

    def add(day, value, number, words):
        if day and starts <= day.isoformat() <= ends:
            found.setdefault(day.isoformat(), []).append((value, number, words.strip()))

    unfinished = ""
    for number, text in texts:
        text = f"{unfinished} {text}".strip()
        last = [m.start() for m in START.finditer(text)][-1:]
        # A sentence that runs on to the next page is read there.
        unfinished = text[last[0]:] if last and len(text) - last[0] < 200 and "%" not in text[last[0]:] else ""
        # A small "effective" after the percentage belongs to it; "2.5%. Effective June 1" starts the next raise.
        given = [m for m in BEFORE.finditer(text) if m[2].islower()]
        taken = {m.start(2) for m in given}
        marks = [m for m in START.finditer(text) if m.start() not in taken]
        for i, mark in enumerate(marks):
            stop = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            clause = text[mark.start():min(stop, mark.start() + 600)]
            percent = PERCENT.search(clause)
            if percent and PAY.search(clause[:percent.end() + 20]) and not OTHER.search(clause[:percent.end()]) \
                    and not STARTING.search(clause[:percent.end()]):
                add(as_date(clause), float(percent[1]), number, clause[:percent.end() + 1])
        for one in given:
            said = text[max(0, one.start() - 40):one.end()]
            if re.search(r"increase", said, re.I) and not OTHER.search(said) and not STARTING.search(said):
                for day in DATE.finditer(one[3]):
                    add(as_date(day[0]), float(one[1]), number, said)
        years = FISCAL.findall(text)  # "2018/2019 2% 2019/2020 2%", in years that start when the deal does
        if len(years) > 1 and re.search(r"increase|wages", text, re.I) and all(int(b) == (int(a) + 1) % 100 for a, b, _ in years):
            for first, last, value in years:
                add(date.fromisoformat(first + starts[4:]), float(value), number, f"{first}-{last} {value}%")
        # A pay table can give each year's raise above its date.
        for table in ALIKE.finditer(text):
            values = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", table[1])]
            days = [as_date(m[0]) for m in DATE.finditer(table[2])]
            if len(values) == len(days):
                for day, value in zip(days, values):
                    add(day, value, number, f"{table[1]} above {table[2]}")
    if any(len({value for value, _, _ in options}) > 1 for options in found.values()):
        return [], "more than one raise given for the same date"
    rows = [{"effective": day, "raise_percent": options[0][0], "words": options[0][2], "page": options[0][1]}
            for day, options in sorted(found.items())]
    if any(r["raise_percent"] > 10 for r in rows):
        return [], "a raise over 10%"
    return rows, "" if rows else "no raises found in the wording"


BOARD = re.compile(r"town board|village board|board of trustees|trustees|common council|city council|town council|legislature", re.I)
DEAL = re.compile(r"(?:memorand(?:um|a)|stipulations?) of (?:agreement|understanding)|collective(?:ly)? bargain|\bCBA\b|\bMOA\b|(?:union|labor) (?:contract|agreement)", re.I)
UNION = re.compile(r"\bPBA\b|\bP\.B\.A|benevolent|\bCSEA\b|C\.S\.E\.A|civil service employees|teamsters|local \d{2,4}\b|\bIBT\b|I\.B\.T|\bIAFF\b|"
                   r"fire ?fighters'? association|police association|\bAFSCME\b|\bSEIU\b|\bunion\b", re.I)
# Standard clauses in construction bids and appointments that name a union without settling anything.
ROUTINE = re.compile(r"employment agency, labor union|probationary period|at an annual salary|counseling service", re.I)
FEW_PICTURES = 8
SETTLED = re.compile(r"ratif|approv|authoriz|resol|adopt|successor", re.I)


def documents(page: str, base: str) -> list[dict]:
    """The governing board's agendas and minutes on a CivicPlus search page, with the full packet where there is one."""
    found = {}
    sections = re.split(r'<div class="listing[^"]*" id="cat\d+">', page)[1:]
    for section in sections:
        name = re.search(r"<h2[^>]*>(.*?)</h2>", section, re.S)
        if not name or not BOARD.search(name[1]):
            continue
        for path, kind, stamp, rest in re.findall(r'href="(/AgendaCenter/ViewFile/(Agenda|Minutes)/_(\d{8})-\d+)([^"]*)"', section):
            day = date(int(stamp[4:]), int(stamp[:2]), int(stamp[2:4])).isoformat()
            packet = "?packet=true" if "packet=true" in rest else ""
            before = found.get(path, {"url": ""})
            found[path] = {"date": day, "kind": kind.lower(), "url": max(before["url"], urllib.parse.urljoin(base, path) + packet, key=len)}
    return sorted(found.values(), key=lambda d: (d["date"], d["url"]))


def linked(page: str, base: str, words: str, since: int) -> list[dict]:
    """Agendas and minutes linked from a page, by the year in each one's name. `words` picks out the governing board's."""
    found = {}
    for path, label in re.findall(r"""href=["']([^"']+\.pdf[^"']*)["'][^>]*>(.*?)</a>""", page, re.S | re.I):
        name = urllib.parse.unquote(path.split("?")[0]) + " " + re.sub(r"<.*?>|\s+", " ", label)
        year = re.search(r"(?<!\d)(20[12]\d)(?!\d)", name) or re.search(r"(?<!\d)(?:\d{1,2}[.\-_]){2}([12]\d)(?!\d)|/([12]\d)-\d\d-\d\d", name)
        if not year or not re.search(words, name, re.I):
            continue
        number = int(next(g for g in year.groups() if g))
        if number % 100 + 2000 >= since:
            url = urllib.parse.quote(urllib.parse.urljoin(base, path), safe=":/?&=%,()+")
            found[url] = {"date": str(number % 100 + 2000), "kind": "record", "url": url}
    return list(found.values())


def search_address(site: str, since: date, until: date) -> str:
    query = {"term": "", "CIDs": "all", "startDate": f"{since:%m/%d/%Y}", "endDate": f"{until:%m/%d/%Y}", "dateRange": "", "dateSelector": ""}
    return urllib.parse.urljoin(site, "/AgendaCenter/Search/") + "?" + urllib.parse.urlencode(query)


def mentions(body: bytes) -> list[dict]:
    """Pages that seem to settle a labor deal, with any raises on them. Scanned pages are read only in short documents."""
    found = []
    with pymupdf.open(stream=body, filetype="pdf") as pdf:
        texts = [page.get_text() for page in pdf]
        pictures = [i for i, text in enumerate(texts) if len(text.split()) < 10]
        if len(pictures) <= FEW_PICTURES:
            for i in pictures:
                texts[i] = recognize(pdf[i].get_pixmap(dpi=150, colorspace=pymupdf.csGRAY).tobytes("png"))
    for number, text in enumerate(map(tidy, texts), 1):
        for deal in DEAL.finditer(text):
            around = text[max(0, deal.start() - 300):deal.end() + 300]
            if UNION.search(around) and SETTLED.search(around) and not ROUTINE.search(around):
                rows, _ = raises([(number, text)], "2010-01-01", "2039-12-31")
                found.append({"page": number, "raises": "; ".join(f"{r['effective']} {r['raise_percent']}%" for r in rows),
                              "words": text[max(0, deal.start() - 150):deal.end() + 200].strip()})
                break
    return found


def records(site: dict, browser, since: date, until: date) -> list[dict]:
    """A governing board's agendas and minutes between two dates."""
    if site["kind"] == "agenda center":
        page = browser.get(search_address(site["url"], since, until), 20_000_000)[2].decode("utf-8", "replace")
        return documents(page, site["url"])
    page = browser.get(site["url"], 20_000_000)[2].decode("utf-8", "replace")
    return linked(page, site["url"], site["words"], since.year)
