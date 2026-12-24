"""Consumer prices in the New York area, and what health insurance costs state and local governments across the country, from the
Bureau of Labor Statistics' public data service."""
from __future__ import annotations

import csv
import json
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from .fetch import USER_AGENT

URL = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
SERIES = "CUURS12ASA0"  # all items, New York, Newark and Jersey City, not seasonally adjusted
PUBLIC_HEALTH = "CMU3150000000000D"  # what health insurance costs for each hour worked, all state and local government workers
FIRST = 2003  # the first tax levies on file are for the school year that began in July 2003
SPAN = 10  # years the service gives in one answer


class Refused(Exception):
    """The service did not answer, for example because too many requests came from this address today."""


def read(answer: dict) -> dict[tuple[int, int], float]:
    """{(year, month): index}. A month the Bureau did not publish is left out."""
    if answer["status"] != "REQUEST_SUCCEEDED":
        raise Refused(" ".join(answer["message"]))
    rows = answer["Results"]["series"][0]["data"]
    month = lambda period: int(period[1:]) * (3 if period[0] == "Q" else 1)  # a quarter is named by its last month
    return {(int(r["year"]), month(r["period"])): float(r["value"]) for r in rows
            if r["period"] != "M13" and r["value"].replace(".", "", 1).isdigit()}


def ask(series: str, first: int, last: int) -> dict:
    body = json.dumps({"seriesid": [series], "startyear": str(first), "endyear": str(last)}).encode()
    request = urllib.request.Request(URL, body, {"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def fetch(path: Path, series: str = SERIES) -> dict[tuple[int, int], float]:
    """Add the months not on file yet. Months already published are not revised, so old years are not asked for again."""
    months = load(path) if path.exists() else {}
    this_year = datetime.now(timezone.utc).year
    start = max(max(months)[0], FIRST) if months else FIRST
    for first in range(start, this_year + 1, SPAN):
        months |= read(ask(series, first, min(first + SPAN - 1, this_year)))
    with path.open("w", newline="") as handle:
        out = csv.writer(handle, lineterminator="\n")
        out.writerow(["year", "month", "index" if series == SERIES else "dollars_per_hour"])
        out.writerows([y, m, v] for (y, m), v in sorted(months.items()))
    return months


def load(path: Path) -> dict[tuple[int, int], float]:
    with path.open(newline="") as handle:
        return {(int(r[0]), int(r[1])): float(r[2]) for r in list(csv.reader(handle))[1:]}


def average(months: dict[tuple[int, int], float], start: date, end: date, quarters: bool = False) -> float | None:
    """The average over the months a figure covers, or None when more than two of them are missing. With `quarters`,
    there is one figure for every third month and none may be missing."""
    wanted = [(y, m) for y in range(start.year, end.year + 1) for m in range(1, 13)
              if (start.year, start.month) <= (y, m) <= (end.year, end.month) and (not quarters or m % 3 == 0)]
    found = [months[key] for key in wanted if key in months]
    return sum(found) / len(found) if len(found) >= len(wanted) - (0 if quarters else 2) else None
