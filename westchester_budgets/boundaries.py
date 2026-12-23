"""Which school districts serve each village, from the county's boundary maps.

The state's tax table already pairs towns and cities with districts, but it
does not mention villages.
"""
from __future__ import annotations

import json
import re

import polars as pl
from shapely.geometry import shape
from shapely.ops import unary_union

from .fetch import Fetcher
from .places import school_key, slug

URL = "https://giswww.westchestergov.com/arcgis/rest/services/Datahub_Boundaries/MapServer"
DISTRICTS, MUNICIPALITIES = 154, 163
SMALLEST_SHARE = 0.03  # smaller overlaps are mostly drawing differences between the maps
DISTRICT_KEYS = {"port-chester-rye": "port-chester-rye", "blind-brook": "blind-brook-rye",
                 "hastings": "hastings-on-hudson", "rye-city": "rye", "tarrytown": "tarrytowns"}


def _shapes(fetcher: Fetcher, layer: int, field: str) -> dict[str, object]:
    query = "where=1%3D1&outFields=*&outSR=2263&f=geojson"
    path, _ = fetcher.get(f"county/boundaries-{layer}.json", f"{URL}/{layer}/query?{query}")
    parts: dict[str, list] = {}
    for feature in json.loads(path.read_text())["features"]:
        parts.setdefault(feature["properties"][field], []).append(shape(feature["geometry"]).buffer(0))
    return {name: unary_union(shapes) for name, shapes in parts.items()}


def village_districts(fetcher: Fetcher, places: pl.DataFrame) -> pl.DataFrame:
    return match(_shapes(fetcher, MUNICIPALITIES, "NAME"), _shapes(fetcher, DISTRICTS, "DISTNAME"), places)


def match(municipalities: dict, districts: dict, places: pl.DataFrame) -> pl.DataFrame:
    schools = {school_key(r["name"]): r["place"] for r in places.iter_rows(named=True) if r["kind"] == "school"}
    areas = {slug(re.sub(r" Village$", "", name)): area for name, area in municipalities.items()}
    rows = []
    for village in places.filter(pl.col("kind") == "village")["place"]:
        area = areas.get(village.removeprefix("village-of-"))
        if area is None:
            raise ValueError(f"{village} is not on the county map")
        for name, district in districts.items():
            share = area.intersection(district).area / area.area
            if share >= SMALLEST_SHARE:
                key = slug(name)
                rows.append({"village": village, "district": schools[DISTRICT_KEYS.get(key, key)], "share": round(share, 2)})
    found = pl.DataFrame(rows).sort("village", "share", "district", descending=[False, True, False])
    missing = set(places.filter(pl.col("kind") == "village")["place"]) - set(found["village"])
    if missing:
        raise ValueError(f"no school district found for: {sorted(missing)}")
    return found
