"""Westchester tables from the state open data site (data.ny.gov)."""
from __future__ import annotations

import json
import urllib.parse

import polars as pl

from .fetch import Fetcher

BASE = "https://data.ny.gov/resource"
PAGE = 50_000


def _rows(fetcher: Fetcher, name: str, dataset: str, where: str) -> list[dict]:
    rows: list[dict] = []
    while True:
        query = urllib.parse.urlencode(
            {"$where": where, "$order": ":id", "$limit": PAGE, "$offset": len(rows)}
        )
        path, _ = fetcher.get(f"opendata/{name}-{len(rows)}.json", f"{BASE}/{dataset}.json?{query}")
        page = json.loads(path.read_text())
        rows += page
        if len(page) < PAGE:
            return rows


def _number(column: str) -> pl.Expr:
    return pl.col(column).str.replace_all(r"[$,]", "").cast(pl.Float64)


def school_aid(fetcher: Fetcher) -> pl.DataFrame:
    """State aid by category, as enacted, for each school district."""
    rows = _rows(fetcher, "school-aid", "9pb8-dg53", "county='Westchester'")
    return (
        pl.DataFrame(rows, infer_schema_length=None)
        .select(
            pl.col("event").str.slice(0, 7).alias("school_year"),
            "beds_code",
            "district",
            "aid_category",
            _number("base_year").alias("base_year_amount"),
            _number("school_year").alias("amount"),
        )
        .sort("beds_code", "school_year", "aid_category")
    )


def tax_levies(fetcher: Fetcher) -> pl.DataFrame:
    """Levies and rates for each pair of municipality and school district."""
    rows = _rows(fetcher, "tax-levies", "iq85-sdzs", "county='Westchester'")
    rate = "_per_1000_assessed_value"
    return (
        pl.DataFrame(rows, infer_schema_length=None)
        .select(
            pl.col("fiscal_year_ending").cast(pl.Int32),
            pl.col("roll_year").cast(pl.Int32),
            "swis_code",
            "municipality",
            "school_code",
            pl.col("school_name").alias("school_district"),
            pl.col("type_of_value_on_whichtax_rates_are_applied").alias("rate_basis"),
            _number("county_tax_levy").alias("county_levy"),
            _number("municipality_tax_levy").alias("municipal_levy"),
            _number("school_district_tax_levy").alias("school_levy"),
            _number(f"county_tax_rate_outside_village{rate}").alias("county_rate"),
            _number(f"municipal_tax_rate_outside_village{rate}").alias("municipal_rate"),
            _number(f"school_district_tax_rate{rate}").alias("school_rate"),
        )
        .sort("fiscal_year_ending", "swis_code", "school_code")
    )
