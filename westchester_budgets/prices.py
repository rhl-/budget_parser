"""Consumer prices in the New York area, month by month, from the Bureau of Labor Statistics' public data service."""
from __future__ import annotations

import csv
import json
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from .fetch import USER_AGENT

URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
SERIES = "CUURS12ASA0"  # all items, New York, Newark and Jersey City, not seasonally adjusted
FIRST = 2003  # the first tax levies on file are for the school year that began in July 2003
SPAN = 10  # years the service gives in one answer


class Refused(Exception):
    """The service did not answer, for example because too many requests came from this address today."""


def read(answer: dict) -> dict[tuple[int, int], float]:
    """{(year, month): index}. A month the Bureau did not publish is left out."""
    if answer["status"] != "REQUEST_SUCCEEDED":
        raise Refused(" ".join(answer["message"]))
    rows = answer["Results"]["series"][0]["data"]
    return {(int(r["year"]), int(r["period"][1:])): float(r["value"]) for r in rows
            if r["period"] != "M13" and r["value"].replace(".", "", 1).isdigit()}


def ask(first: int, last: int) -> dict:
    body = json.dumps({"seriesid": [SERIES], "startyear": str(first), "endyear": str(last)}).encode()
    request = urllib.request.Request(URL, body, {"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def fetch(path: Path) -> dict[tuple[int, int], float]:
    """Add the months not on file yet. Months already published are not revised, so old years are not asked for again."""
    months = load(path) if path.exists() else {}
    this_year = datetime.now(timezone.utc).year
    start = max(max(months)[0], FIRST) if months else FIRST
    for first in range(start, this_year + 1, SPAN):
        months |= read(ask(first, min(first + SPAN - 1, this_year)))
    with path.open("w", newline="") as handle:
        out = csv.writer(handle, lineterminator="\n")
        out.writerow(["year", "month", "index"])
        out.writerows([y, m, v] for (y, m), v in sorted(months.items()))
    return months


def load(path: Path) -> dict[tuple[int, int], float]:
    with path.open(newline="") as handle:
        return {(int(r["year"]), int(r["month"])): float(r["index"]) for r in csv.DictReader(handle)}


def average(months: dict[tuple[int, int], float], start: date, end: date) -> float | None:
    """The average index over the months a figure covers, or None when more than two of them are missing."""
    wanted = [(y, m) for y in range(start.year, end.year + 1) for m in range(1, 13)
              if (start.year, start.month) <= (y, m) <= (end.year, end.month)]
    found = [months[key] for key in wanted if key in months]
    return sum(found) / len(found) if len(found) >= len(wanted) - 2 else None
