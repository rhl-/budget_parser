"""State Comptroller annual financial reports ("level two" workbooks).

One workbook per kind of government per year, for the whole state. They hold
what governments actually took in and spent, not what they budgeted.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import polars as pl

from .fetch import Fetcher

URL = "https://wwe1.osc.state.ny.us/localgov/findata/financial-data-action.cfm"
KINDS = ("county", "city", "town", "village", "school")
FIRST_YEAR = 2011  # older workbooks split each heading over several rows
# Spellings that differ between years, mapped to the current one.
RENAME = {
    "Employement Services": "Employment Services",
    "Finanacial Assistance": "Financial Assistance",
    "Forefeitures": "Forfeitures",
    "Interest & Penatlies": "Interest & Penalties",
    "LOSAP/Miscellaneous": "LOSAP / Miscellaneous",
    "Medical Insurace": "Medical Insurance",
    "Miscelaneous Use Taxes": "Miscellaneous Use Taxes",
    "Miscellaneou Education": "Miscellaneous Education",
    "Social Services Fees": "Social Service Fees",
    "Transporation Charges": "Transportation Charges",
}
RENAME_IN_GROUP = {
    ("Charges for Services", "Sanitation"): "Sanitation Fees",
    ("Other Sources", "Transfers"): "Transfers (Rev)",
    ("Other Uses", "Transfers"): "Transfers (Exp)",
    ("Other Uses", "Other Uses"): "Transfers (Exp)",
}
SCHEMA = {
    "kind": pl.String, "muni_code": pl.String, "name": pl.String, "year": pl.Int32,
    "side": pl.String, "group": pl.String, "category": pl.String, "amount": pl.Float64,
}
FILING_SCHEMA = {
    "kind": pl.String, "muni_code": pl.String, "name": pl.String, "year": pl.Int32,
    "fiscal_year_end": pl.String, "months": pl.Int32, "population": pl.Int64,
    "enrollment": pl.Int64, "full_value": pl.Float64, "debt_outstanding": pl.Float64,
    "total_revenues": pl.Float64, "total_expenditures": pl.Float64, "filed": pl.Boolean,
}


def fetch(fetcher: Fetcher, kind: str, year: int) -> Path:
    form = {"dataSet": "level2", "dataReport1": kind, "selYear": year}
    path, final = fetcher.get(f"comptroller/{kind}-{year}", URL, form)
    if not final.lower().endswith((".xls", ".xlsx")):
        raise ValueError(f"comptroller returned {final} for {kind} {year}, not a workbook")
    return path


def load_rows(path: Path) -> list[list]:
    if path.read_bytes()[:4] == b"PK\x03\x04":
        import openpyxl

        with path.open("rb") as handle:
            sheet = openpyxl.load_workbook(handle, read_only=True, data_only=True).worksheets[0]
            return [list(r) for r in sheet.iter_rows(values_only=True)]
    import xlrd

    sheet = xlrd.open_workbook(path).sheet_by_index(0)
    return [[None if v == "" else v for v in sheet.row_values(i)] for i in range(sheet.nrows)]


def _clean(value) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _date(value) -> str | None:
    if isinstance(value, (int, float)):  # Excel day number
        value = datetime(1899, 12, 30) + timedelta(days=value)
    if isinstance(value, datetime):
        return value.date().isoformat()
    return datetime.strptime(_clean(value), "%m/%d/%Y").date().isoformat() if value else None


def parse(rows: list[list], kind: str, year: int, county: str = "Westchester"):
    """Return (amounts, filings, problems) for one county's governments."""
    at = next((i for i, r in enumerate(rows) if "Entity Name" in map(_clean, r)), None)
    if at is None:
        raise ValueError(f"{kind} {year}: no 'Entity Name' heading")
    heads = [RENAME.get(_clean(h), _clean(h)) for h in rows[at]]

    # The two rows above hold merged cells: a value covers the columns after it.
    # In 2011 they are a single row, such as "REVENUES - State Aid".
    side, group, columns = "", "", {}
    for i, head in enumerate(heads):
        above = [_clean(r[i]) if i < len(r) else "" for r in rows[at - 2 : at]]
        if " - " in above[1] and above[1].split(" - ")[0] in ("REVENUES", "EXPENDITURES"):
            above = above[1].split(" - ", 1)
        side = above[0].lower() or side
        group = above[1] or group
        head = heads[i] = head or above[1]  # totals may be named only in the group row
        if side in ("revenues", "expenditures") and head:
            columns[i] = (side, group, RENAME_IN_GROUP.get((group, head), head))

    def col(*names):
        return next((i for i, h in enumerate(heads) if h.startswith(names) or h.endswith(names)), None)

    where = {
        "population": col("Population"), "enrollment": col("Enrollment"),
        "full_value": col("Full Value"), "debt_outstanding": col("Debt Outstanding", "Total Debt Outstanding"),
        "months": col("Months in Fiscal Period"), "end": col("Fiscal Year End Date"),
        "code": col("Muni Code"), "county": col("County"),
        "name": col("Entity Name"),
    }
    amounts, filings, problems = [], [], []
    for row in rows[at + 1 :]:
        if _clean(row[where["county"]]) != county:
            continue
        name, code = _clean(row[where["name"]]), _clean(row[where["code"]])
        base = {"kind": kind, "muni_code": code, "name": name, "year": year}
        sums = {"revenues": 0.0, "expenditures": 0.0}
        totals = {}
        for i, (s, g, head) in columns.items():
            value = _number(row[i])
            if head in ("Total Revenues", "Total Expenditures"):
                totals[s] = value
            if value is None or head == "Local Revenues" or head.startswith("Total "):
                continue
            # Debt proceeds and transfers sit outside the printed totals.
            if g not in ("Proceeds of Debt", "Other Sources", "Other Uses"):
                sums[s] += value
            if value:
                amounts.append({**base, "side": s, "group": g, "category": head, "amount": float(value)})
        filed = any(totals.get(s) for s in sums)
        for s, total in totals.items():
            if filed and abs(sums[s] - (total or 0)) > 1:
                problems.append(f"{name} {year}: {s} add to {sums[s]:,.0f}, printed {total or 0:,.0f}")

        def get(key):
            return _number(row[where[key]]) if where[key] is not None else None

        end = row[where["end"]] if where["end"] is not None else None
        filings.append({
            **base,
            "fiscal_year_end": _date(end),
            "months": int(get("months") or 0) or None,
            "population": int(get("population") or 0) or None,
            "enrollment": int(get("enrollment") or 0) or None,
            "full_value": get("full_value"), "debt_outstanding": get("debt_outstanding"),
            "total_revenues": totals.get("revenues"),
            "total_expenditures": totals.get("expenditures"), "filed": filed,
        })
    return amounts, filings, problems


def last_year() -> int:
    return date.today().year - 1
