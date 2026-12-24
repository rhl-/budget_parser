"""Pay raises in the labor deals city councils approve, read from their agendas and minutes.

The pages to read are listed in reference/council_deals.csv, because one agenda holds many
subjects and sometimes several unions' deals.
"""
from __future__ import annotations

import re

import pymupdf

from .raises import OTHER, PERCENT, recognize
from .statements import DATE, as_date

START = re.compile(rf"effective\s+(?={DATE.pattern})", re.I)
PAY = re.compile(r"each step on|annual salaries|salaries of all|members' salaries|wage increase|\bsalary schedule\b", re.I)
ALIKE = re.compile(rf"((?:\(\d+(?:\.\d+)?%\)\s*){{2,}})((?:{DATE.pattern}\s*){{2,}})", re.I)
FEW_WORDS = 40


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

    for number, text in texts:
        marks = list(START.finditer(text))
        for i, mark in enumerate(marks):
            stop = marks[i + 1].start() if i + 1 < len(marks) else len(text)
            clause = text[mark.start():min(stop, mark.start() + 600)]
            percent = PERCENT.search(clause)
            if percent and PAY.search(clause[:percent.end() + 20]) and not OTHER.search(clause[:percent.end()]):
                add(as_date(clause), float(percent[1]), number, clause[:percent.end() + 1])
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
