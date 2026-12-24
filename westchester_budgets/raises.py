"""The general pay raises written into union contracts.

A raise here is the percentage added to the pay scale on a date. Yearly steps, longevity,
one-time payments and raises for only some duties are not included. Scanned contracts are
read with Tesseract where it is installed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pymupdf

from .statements import DATE, as_date

COLUMNS = ("place", "union", "effective", "raise_percent", "words", "source", "page")
START = re.compile(rf"(?:effective(?: on)?|retroactive to)\s+(?={DATE.pattern})", re.I)
PERCENT = re.compile(r"(?<![\d.,-])(\d{1,2}(?:\.\d+)?)\s?%")
PAY = re.compile(r"salary increase|salary schedule|base wage|wage schedule|annual wages|pay scale", re.I)
# Raises for some duties only, and percentages that are not raises.
COLUMN_RAISES = re.compile(r"(?:\(\d{1,2}(?:[.,]\d+)?\s?%\)\s*){2,}")
OTHER = re.compile(r"differential|summer|extra-?curricular|supplemental|stipend|insurance|premium|contribut|pension|longevity|hourly rates|lump sum", re.I)
BY_YEAR = re.compile(r"\b(20\d\d)\s?[/-]\s?(?:20)?(\d\d):?\s+(\d{1,2}(?:\.\d+)?)\s?% added to (?:the )?20\d\d\s?[/-]\s?(?:20)?\d\d salary schedule", re.I)
# "2023-2024 2.0% 2024-2025 1.75%" under the name of the pay scale, in school years that start on July 1
LISTED_YEAR = re.compile(r"\b(20\d\d)\s?[/-]\s?(?:20)?(\d\d)(?: salary schedule)?:?\s+(?:[ia]\.\s)?(\d{1,2}(?:\.\d+)?)\s?%(?! added to)", re.I)
SCALE = re.compile(r"salary schedule|wage increase|salary increase", re.I)
# "increased by 1.79%, effective July 1, 2025; by 1.80%, effective July 1, 2026"
IN_TURN = re.compile(rf"\bby (\d{{1,2}}(?:\.\d+)?)\s?%, effective (?={DATE.pattern})", re.I)


def tidy(text: str) -> str:
    """One line of text, with common scanning slips undone: "2022123" for 2022/23 and "1. 75%"."""
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\b(20(\d\d))1(\d\d)\b", lambda m: f"{m[1]}/{m[3]}" if int(m[3]) == int(m[2]) + 1 else m[0], text)
    return re.sub(r"(\d)\. (\d\d?\s?%)", r"\1.\2", text)


def _yearly(heading: str, first: int, count: int) -> bool:
    """Whether a table heading names every one of these years but at most one, which a scan can garble."""
    years = {as_date(m[0]).year for m in DATE.finditer(heading) if as_date(m[0])}
    wanted = set(range(first, first + count))
    return years <= wanted and len(wanted - years) <= 1


def pages(body: bytes) -> list[str]:
    """Each page's text, by Tesseract if the contract is a scan."""
    with pymupdf.open(stream=body, filetype="pdf") as pdf:
        texts = [page.get_text() for page in pdf]
        if sum(len(t.split()) for t in texts) >= 50 or not shutil.which("tesseract"):
            return texts
        images = (page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY).tobytes("png") for page in pdf)
        with ThreadPoolExecutor(os.cpu_count()) as pool:
            return list(pool.map(recognize, images))


def recognize(image: bytes) -> str:
    done = subprocess.run(["tesseract", "-", "-", "--psm", "6"], input=image, capture_output=True,
                          env={**os.environ, "OMP_THREAD_LIMIT": "1"}, check=True)
    return done.stdout.decode(errors="replace")


def raises(texts: list[str]) -> tuple[list[dict], str]:
    """Every general raise in a contract, and why none are given if so."""
    found = {}
    unfinished = ""
    for number, text in enumerate(texts, 1):
        text = f"{unfinished} {tidy(text)}".strip()
        last = [m.start() for m in START.finditer(text)][-1:]
        # A sentence that runs on to the next page is read there.
        unfinished = text[last[0]:] if last and len(text) - last[0] < 60 and "%" not in text[last[0]:] else ""
        starts = [m for m in START.finditer(text)]
        for i, m in enumerate(starts):
            stop = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            clause = text[m.start():min(stop, m.start() + 600)]
            percent = PERCENT.search(clause)
            if not percent:
                continue
            before = clause[:percent.end() + 60]
            # A list of raises names the pay scale once, above its first line.
            listed = re.search(r"\bincrease by\b", before, re.I) and PAY.search(text[max(0, starts[0].start() - 200):starts[0].start()])
            if (PAY.search(before) or listed) and re.search(r"increase|placed on", before, re.I) and not OTHER.search(before):
                day = as_date(clause)
                if not day:
                    continue
                # A pay table can give one raise above each year's column.
                row = COLUMN_RAISES.search(clause)
                values = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", row[0])] if row else [float(percent[1])]
                if row and not _yearly(clause[:row.start()], day.year, len(values)):
                    return [], "a pay table whose years are not clear"
                for later, value in enumerate(values):
                    found.setdefault(day.replace(year=day.year + later).isoformat(), []).append(
                        (value, number, clause[:(row or percent).end() + (0 if row else 25)].strip()))
        for m in BY_YEAR.finditer(text):
            found.setdefault(f"{m[1]}-07-01", []).append((float(m[3]), number, m[0]))
        for m in IN_TURN.finditer(text):
            if SCALE.search(text[max(0, m.start() - 300):m.start()]) and (day := as_date(text[m.end():m.end() + 30])):
                found.setdefault(day.isoformat(), []).append((float(m[1]), number, text[m.start():m.end() + 14].strip()))
        years = [m for m in LISTED_YEAR.finditer(text) if int(m[2]) == (int(m[1]) + 1) % 100]
        above = text[max(0, years[0].start() - 160):years[0].end()] if years else ""
        if len(years) > 1 and SCALE.search(above) and not OTHER.search(above):
            for m in years:
                found.setdefault(f"{m[1]}-07-01", []).append((float(m[3]), number, m[0]))
    if any(len({p for p, _, _ in options}) > 1 for options in found.values()):
        return [], "more than one raise given for the same date"
    rows = [{"effective": day, "raise_percent": options[0][0], "words": options[0][2], "page": options[0][1]} for day, options in sorted(found.items())]
    if any(r["raise_percent"] > 10 for r in rows):
        return [], "a raise over 10%"
    return rows, "" if rows else "no raises found in the wording"


def read(body: bytes) -> tuple[list[dict], str]:
    texts = pages(body)
    if sum(len(t.split()) for t in texts) < 50:
        return [], "scanned"
    return raises(texts)
