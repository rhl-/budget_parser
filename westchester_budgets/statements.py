"""When each union's contract runs out, as governments tell the people who buy their bonds.

A government that borrows publishes an official statement, with a table of its unions,
how many employees each covers and when each contract expires. Capital Markets Advisors,
which prepares statements for many New York governments, posts them at capmark.org.
A table is used only if every row in it is understood.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from datetime import date, datetime

import pymupdf

from .finder import Browser, Refused

LISTING = "https://capmark.org/wp-json/wp/v2/media"
COLUMNS = ("place", "union", "employees", "expires", "status", "as_of", "source", "page")
MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
DATE = re.compile(rf"(?:({MONTHS})\s+(\d{{1,2}}),?\s+(\d{{4}})|(\d{{1,2}})[/-](\d{{1,2}})[/-](\d{{4}}|\d\d))(?!\d)", re.I)
NONE = re.compile(r"n/a|in negotiations?", re.I)
MARK = re.compile(r"\(\d\)|\*")
HEADER = re.compile(r"(?:employees?|represented|representation|union|contracts?|expiration|expires|dates?|number|members|organization|"
                    r"bargaining|agent|unit|labor|group|budgeted|full.?time|no\.?|of|by|and|the|status|name|[\s:&/-])+", re.I)
END = re.compile(r"\s*(?:source\b|employees? (?:pension|benefits?|retirement)|\((?:the )?remainder|_{5,}|pension)", re.I)


def as_date(text: str) -> date | None:
    m = DATE.search(text)
    if not m:
        return None
    try:
        if m[1]:
            return datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%B %d %Y").date()
        return date(int(m[6]) + (2000 if len(m[6]) == 2 else 0), int(m[4]), int(m[5]))
    except ValueError:
        return None


def rows(text: str) -> tuple[list[dict], str]:
    """The union table in the Employees section of a page, and why it was not used if so."""
    start = re.search(r"^[ \t]*(?:\w+ )?employees[ \t]*$", text, re.I | re.M)
    if not start:
        return [], "no Employees heading"
    lines, notes, after = [], "", 0
    for line in text[start.end():].splitlines():
        line = re.sub(r"\.{4,}", "  ", line).strip()
        if END.match(line):
            if not line.lower().startswith("source"):
                break
            after = 1
            continue
        if after:  # a note can follow the source
            after += bool(line)
            if after > 4:
                break
            notes += " " + line if re.search(r"negotiat", line, re.I) else ""
        elif lines and re.match(r"(?:\(\d\)|\*|\d)?\s*(?:currently |contracts? |contacts? )*(?:in|under) negotiat", line, re.I) and (not NONE.fullmatch(line) or MARK.fullmatch(lines[-1])):
            notes += " " + line
            if MARK.fullmatch(lines[-1]) and any(lines[-1] in x for x in lines[:-1]):
                lines.pop()  # that mark opens this note; the one on the row came earlier
        elif re.match(r"(?:\(\d\)|\*)\s*[A-Z]", line):
            notes += " " + line
        else:
            lines += [x for x in re.split(r"\s{2,}", line) if x]
    # Numbers and dates may share a line with the union's name.
    pieces = []
    for line in lines:
        m = DATE.search(line)
        if m and not line[m.end():].strip(" ()*0123456789"):
            pieces += [x for x in (line[:m.start()].strip(), line[m.start():].strip()) if x]
        else:
            pieces.append(line)
    first = next((i for i, x in enumerate(pieces) if DATE.match(x) or NONE.fullmatch(x)), None)
    if first is None:
        return [], "no dates in the table"
    head = max((i for i in range(first) if HEADER.fullmatch(pieces[i])), default=-1)
    found, name, count = [], [], None
    for piece in pieces[head + 1:]:
        if MARK.fullmatch(piece):
            if found and not name and count is None:
                found[-1]["mark"] = piece
        elif DATE.match(piece) or NONE.match(piece):
            day = as_date(piece)
            mark = MARK.search(piece)
            found.append({"union": " ".join(name), "employees": count, "expires": day.isoformat() if day else "",
                          "mark": mark[0] if mark else "", "said": piece})
            name, count = [], None
        elif re.fullmatch(r"\d{1,2},\d{3}|\d{1,4}", piece) and count is None:
            number = int(piece.replace(",", ""))
            if found and found[-1]["employees"] is None and not name:  # the count comes last in each row
                found[-1]["employees"] = number
            else:
                count = number
        elif found and not name and count is None and re.fullmatch(r"\(.*\)", piece):
            found[-1]["union"] += " " + piece
        else:
            m = re.fullmatch(r"(\d{1,4}) (\D.*)", piece) if count is None and not name else None
            if m:
                count, piece = int(m[1]), m[2]
            name.append(piece)
    for row in found:
        if not row["union"] or len(row["union"]) > 110 or row["employees"] is None:
            return [], f"row not understood: {row['union'][:60]!r} {row['employees']} {row['said']}"
        talks = re.search(r"negotiat", row["said"], re.I) or (row["mark"] and re.search(r"negotiat", notes, re.I))
        row["status"] = "in negotiation" if talks else "no union contract" if not row["expires"] else ""
        row["union"] = re.sub(r"\s+", " ", MARK.sub("", row["union"])).strip()
        del row["mark"], row["said"]
    return (found, "") if found else ([], "no rows")


def issuer(cover: str, places: list[dict], url: str) -> str | None:
    """The place whose own name comes first on a statement's cover, of those its file name could mean."""
    words = plain(url)
    places = [p for p in places if key(p["name"]) in words]
    cover = re.sub(r"[\s–-]+", " ", cover).upper()
    best = []
    for place in places:
        name = re.sub(r"[\s–-]+", " ", place["name"]).upper()
        names = [name]
        m = re.fullmatch(r"(.+?) (UNION FREE |CENTRAL |CITY )?SCHOOL DISTRICT", name)
        if m:
            names += [f"{m[1]} {k}SCHOOL DISTRICT" for k in ("UNION FREE ", "CENTRAL ", "CITY ", "")]
            names += [f"CITY SCHOOL DISTRICT OF THE CITY OF {m[1]}", f"{m[2] or ''}SCHOOL DISTRICT OF {m[1]}"]
        for option in names:
            at = re.search(rf"(?<!DISTRICT OF THE ){re.escape(option)}\b(?! MANOR| NECK| SCHOOL)", cover)
            if at:
                best.append((at.start(), -len(option), place["place"]))
    return min(best)[2] if best else None


def listed(browser: Browser, since: str = "2021-01-01") -> list[dict]:
    """Every statement posted since a date, newest first."""
    found, page, pages = [], 1, 1
    while page <= pages:
        query = urllib.parse.urlencode({"search": "POS", "per_page": 100, "page": page, "after": f"{since}T00:00:00",
                                        "_fields": "date,source_url"})
        batch = json.loads(browser.get(f"{LISTING}?{query}")[2])
        found += [{"posted": x["date"][:10], "url": x["source_url"]} for x in batch if x["source_url"].lower().endswith(".pdf")]
        pages, page = page + (len(batch) == 100), page + 1
    return sorted(found, key=lambda x: x["posted"], reverse=True)


def possible(url: str, places: list[dict]) -> bool:
    """Whether a file's name mentions a place here, to avoid opening the rest of the state's."""
    words = plain(url)
    if re.search(r"supplement|fire|library|housing|common.sd", words):
        return False
    return any(key(p["name"]) in words for p in places)


def plain(url: str) -> str:
    return re.sub(r"[-_]+", " ", urllib.parse.unquote(url.split("/")[-1])).lower()


def base(name: str) -> str:
    name = re.sub(r"^(?:City|Town|Village|County) of |^Union Free School District Of The | (?:Union Free |Central |City )?School District$", "", name)
    return re.sub(r"[-\s]+", " ", name).lower()


def key(name: str) -> str:
    """The shortest form of a name that file names use: Briarcliff for Briarcliff Manor, but all of New Castle."""
    first = base(name).split()[0]
    return first.rstrip("s") if len(first) > 7 else base(name)


def read(body: bytes, places: list[dict], url: str) -> dict:
    """The place, date and union table in one statement."""
    with pymupdf.open(stream=body, filetype="pdf") as pdf:
        pages = [p.get_text() for p in pdf]
    cover = " ".join(pages[:2])
    dated = re.search(rf"DATED:?\s+((?:{MONTHS})\s+\d{{1,2}},?\s+\d{{4}})", cover, re.I)
    result = {"place": issuer(cover, places, url), "as_of": as_date(dated[1]).isoformat() if dated else "", "rows": [], "page": "", "problem": "no table found"}
    for number, text in enumerate(pages, 1):
        following = pages[number] if number < len(pages) else ""
        if re.search(r"expir", text + following, re.I) and re.search(r"^[ \t]*(?:\w+ )?employees[ \t]*$", text, re.I | re.M):
            found, problem = rows(text)
            if not found and "no dates" in problem:
                found, problem = rows(text + "\n" + following)
            result |= {"rows": found, "problem": problem, "page": number}
            if found:
                break
    return result


def collect(places: list[dict], browser: Browser, known: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Rows from the newest readable statement of each place, and the statements that could not be read.
    `known` maps each statement already on file to its place, so that it and older ones are not opened again."""
    found, problems, done = [], [], set()
    for item in listed(browser):
        if item["url"] in known:
            done.add(known[item["url"]])
            continue
        if not possible(item["url"], [p for p in places if p["place"] not in done]):
            continue
        try:
            result = read(browser.get(item["url"], 60_000_000)[2], places, item["url"])
        except (Refused, OSError, ValueError, RuntimeError) as error:
            problems.append({"place": "", "source": item["url"], "problem": str(error)[:150]})
            continue
        place = result["place"]
        if place in done:
            continue
        if place and result["rows"]:
            done.add(place)
            found += [{"place": place, **row, "as_of": result["as_of"] or item["posted"], "source": item["url"], "page": result["page"]}
                      for row in result["rows"]]
        else:
            problems.append({"place": place or "", "source": item["url"], "problem": result["problem"] or "place not recognized"})
    return found, problems
