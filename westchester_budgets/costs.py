"""What school spending buys, from the state's account codes, for every district in New York."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import polars as pl

from . import st3

BUYS = {"pay": "Pay", "health": "Health insurance", "busing": "Busing, besides staff pay", "pensions": "Pensions",
        "tuition": "BOCES and tuition", "benefits": "Social Security and other benefits", "debt": "Debt payments",
        "transfers": "Moved to other funds, such as building projects", "other": "Supplies, contracts and the rest"}
SCHEMA = {"beds_code": pl.String, "year": pl.Int64, "cost": pl.String, "amount": pl.Int64}
CLOSE = 0.01  # a district's lines may miss its reported total by this share


def buys(account: str) -> str:
    """The function is before the dot, the object after it."""
    function, _, object_ = account.partition(".")
    number = int("".join(c for c in function if c.isdigit()))
    if 9000 <= number < 9700:
        return {9060: "health", 9010: "pensions", 9020: "pensions"}.get(number, "benefits")
    if 9700 <= number < 9900:
        return "debt"
    if number >= 9900:
        return "transfers"
    if object_.startswith("1"):  # every object from 100 to 199 is pay, among them the 10 and 11 of young children's teachers
        return "pay"
    if 5500 <= number < 5600:
        return "busing"
    return "tuition" if object_[:2] in ("47", "49") else "other"


def statewide(data: Path, codes: dict[int, tuple[str, str]], year: int) -> tuple[list[dict], list[str]]:
    """(each district's spending by what it buys, districts left out because their lines miss the reported total)."""
    districts = st3.reporting(data)
    rows, _ = st3.read(data, codes, year, districts)
    totals = st3.totals(data, codes)
    amounts = Counter()
    for r in rows:
        amounts[r["beds_code"], buys(r["account"])] += r["amount"]
    added = Counter()
    for (beds, _), amount in amounts.items():
        added[beds] += amount
    out = {d for d in added if d not in totals or abs(added[d] - totals[d]) > CLOSE * abs(totals[d])}
    return [{"beds_code": d, "year": year, "cost": c, "amount": a} for (d, c), a in sorted(amounts.items()) if d not in out], \
        [f"{d} {year}: left out of the statewide file, its lines do not add up to its total" for d in sorted(out)]
