"""What yearly pay steps are worth in each district, from the state's personnel files.

A teacher moves up the pay table with each year of service until the top. The files give teachers' pay by years of
experience, in five-year bands, so they show what the same teachers would earn with one more year each: how much
more the next band is paid, a fifth of it for each year, times the teachers in the band.
"""
from __future__ import annotations

import warnings
from collections import defaultdict
from pathlib import Path

import openpyxl

BANDS = ("1-5", "6-10", "11-15", "16-20", "21-25", "26-30", "31-35", "36-40")  # later ones have few people
YEARS = 5  # in a band
FEWEST = 30  # full-time teachers a district needs for a figure
FIELDS = ("beds_code", "school_year", "teachers", "step_percent")


def rising(pay: list[float], people: list[int]) -> list[float]:
    """The closest pay curve that never falls with experience, as pay tables do not. Bands that fall are averaged together."""
    blocks = []  # [pay, people, bands]
    for value, count in zip(pay, people):
        blocks.append([value, count, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            b, a = blocks.pop(), blocks.pop()
            blocks.append([(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1], a[2] + b[2]])
    return [value for value, _, bands in blocks for _ in range(bands)]


def worth(bands: dict[str, tuple[int, float]]) -> float | None:
    """The percent by which the same teachers' pay rises with one more year each. `bands` holds (teachers, average pay)."""
    held = [(BANDS.index(b), n, pay) for b, (n, pay) in bands.items() if b in BANDS and n]
    held.sort()
    if len(held) < 3 or sum(n for _, n, _ in held) < FEWEST:
        return None
    people, curve = [n for _, n, _ in held], rising([p for *_, p in held], [n for _, n, _ in held])
    # Pay per year between one band's middle and the next. A band's own teachers are on both sides of its middle.
    slopes = [(curve[i + 1] - curve[i]) / (YEARS * (held[i + 1][0] - held[i][0])) for i in range(len(held) - 1)]
    gain = 0.0
    for i, count in enumerate(people):
        around = slopes[max(i - 1, 0):i + 1]  # the last band has only the slope that leads to it, and most of its people are at the top
        gain += count * (sum(around) / len(around) if i < len(people) - 1 else 0)
    return 100 * gain / sum(n * p for n, p in zip(people, curve))


def read(path: Path, year: str) -> list[dict]:
    """One row for each district with enough full-time classroom teachers."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the state's files have no default style
        book = openpyxl.load_workbook(path, read_only=True)
    names = [n for n in book.sheetnames if "EXP" in n.upper() and "DEGREE" in n.upper() and n.upper().startswith("SAL")]
    if len(names) != 1:
        raise ValueError(f"{year}: expected one sheet of pay by experience, found {names}")
    rows = book[names[0]].iter_rows(values_only=True)
    heading = [str(h or "").upper() for h in next(rows)]
    at = {name: next(i for i, h in enumerate(heading) if h in choices) for name, choices in {
        "district": ("STATE_DISTRICT_ID",), "group": ("STAFF_IND_DESC",), "time": ("FTPT_STATUS", "FT/PT_STATUS"),
        "band": ("YRS_EXP",), "count": ("TOTAL_COUNT",), "pay": ("50TH",)}.items()}
    found = defaultdict(lambda: defaultdict(lambda: [0, 0.0]))
    for row in rows:
        code = str(row[at["district"]] or "")
        if code[6:8] == "86" or not str(row[at["group"]]).startswith("Classroom Teacher") or not str(row[at["time"]]).startswith("Full"):
            continue
        count, pay = int(row[at["count"]] or 0), row[at["pay"]]
        if count and pay:
            band = found[code[:6]][str(row[at["band"]]).strip()]
            band[0] += count
            band[1] += count * float(pay)
    out = []
    for code, bands in sorted(found.items()):
        percent = worth({b: (n, total / n) for b, (n, total) in bands.items()})
        if percent is not None:
            out.append({"beds_code": code, "school_year": year, "teachers": sum(n for n, _ in bands.values()), "step_percent": round(percent, 2)})
    return out
