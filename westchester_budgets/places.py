"""One list of places, linking the codes each state agency uses.

Matching is by name, and any code that can't be matched stops the build, so a
renamed district can't silently drop out of the data.
"""
from __future__ import annotations

import re

import polars as pl

OUTSIDE = {"372803"}  # Putnam Valley: a Putnam County district reaching into Cortlandt


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def school_key(name: str) -> str:
    key = slug(name)
    key = key.replace("union-free-school-district-of-the-", "")
    key = re.sub(r"(-union-free|-central|-city)?-school-district$", "", key)
    key = re.sub(r"^mt-", "mount-", key)
    return {"tarrytown": "tarrytowns"}.get(key, key)


def build(filings: pl.DataFrame, aid: pl.DataFrame, levies: pl.DataFrame) -> pl.DataFrame:
    latest = filings.sort("year").unique("muni_code", keep="last")

    beds = _codes(aid, "beds_code", "district", school_key)
    schools = _codes(levies, "school_code", "school_district", school_key)
    # City codes run 5508 to 5518 and town codes start at 5520, which is what
    # tells the City of Rye from the Town of Rye.
    towns = levies.with_columns(
        (pl.when(pl.col("swis_code") < "5520").then(pl.lit("city ")).otherwise(pl.lit("town "))
         + pl.col("municipality")).alias("municipality"),
        pl.col("swis_code").str.slice(0, 4),
    )
    swis = _codes(towns, "swis_code", "municipality", lambda n: slug(n).replace("-mt-", "-mount-"))

    rows = []
    for row in latest.iter_rows(named=True):
        name, kind = row["name"], row["kind"]
        key = school_key(name) if kind == "school" else slug(name).replace("-of-", "-", 1)
        rows.append({
            "place": slug(name), "name": name, "kind": kind, "muni_code": row["muni_code"],
            "beds_code": beds.pop(key, None) if kind == "school" else None,
            "tax_school_code": schools.pop(key, None) if kind == "school" else None,
            "tax_swis_prefix": swis.pop(key, None) if kind in ("city", "town") else None,
        })
    left = {**beds, **swis, **{k: v for k, v in schools.items() if v not in OUTSIDE}}
    if left:
        raise ValueError(f"no place found for: {left}")
    places = pl.DataFrame(rows, infer_schema_length=None).sort("kind", "place")
    if places["place"].n_unique() != len(places):
        raise ValueError("two places share a name")
    return places


def _codes(frame: pl.DataFrame, code: str, name: str, key) -> dict[str, str]:
    codes: dict[str, str] = {}
    for c, n in frame.select(code, name).unique().iter_rows():
        if codes.setdefault(key(n), c) != c:
            raise ValueError(f"{n} has two codes: {codes[key(n)]} and {c}")
    return codes
