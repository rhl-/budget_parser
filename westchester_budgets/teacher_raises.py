"""Teacher raises and health insurance contributions by district and school year, from the tables of the Westchester Putnam School Boards Association.

The association is run by the county's school boards. Its tables are a summary of the districts' contracts, not the
contracts, so where data/contracts/raises.csv has a district's own contract, that is the better source.
"""
from __future__ import annotations

import re

import pymupdf

COLUMNS = ("place", "school_year", "raise_percent", "terms", "edition", "source", "page")
INSURANCE_COLUMNS = ("place", "school_year", "employee_percent", "terms", "edition", "source", "page")
YEAR = re.compile(r"(20\d\d)\s*-\s*(20\d\d)")
# One raise for the whole scale. Ranges tied to inflation, dollar amounts and raises for some steps are left as words.
GENERAL = re.compile(r"(\d*\.?\d+) ?%\s*(?:$|;|plus steps?\b|\+ ?steps?\b|\+\$)", re.I)
# One share of the premium for every teacher. Shares that depend on when a teacher was hired are left as words.
SHARE = re.compile(r"(?:all employees contribute )?(\d+(?:\.\d+)?) ?%(?: for all unit members)?", re.I)
KIND = re.compile(r"\b(?:ufsd|csd|union free school district|central school district|city school district|school district|public schools|of the)\b|[^a-z]")
SPELLED = {"bryamhills": "byramhills", "tarrytown": "tarrytowns", "unionfreeschooldistricttarrytowns": "tarrytowns"}


def key(name: str) -> str:
    short = KIND.sub("", name.lower())
    return SPELLED.get(short, short)


def percent(terms: str) -> float | None:
    found = GENERAL.match(terms)
    return float(found[1]) if found else None


def share(terms: str) -> float | None:
    found = SHARE.fullmatch(terms)
    return float(found[1]) if found else None


def _years(heading: list[str]) -> list[str]:
    """The school years above the columns. One edition prints "x" over its last column, which is the year after."""
    years = []
    for cell in heading:
        found = YEAR.fullmatch(cell)
        if found:
            years.append(int(found[1]))
        elif cell == "x" and years:
            years.append(years[-1] + 1)
        else:
            raise ValueError(f"the table's heading has changed: {cell!r}")
    return [f"{y}-{(y + 1) % 100:02}" for y in years]


def read(body: bytes, districts: dict[str, str], value: str = "raise_percent", number_in=percent) -> list[dict]:
    """The filled cells of one edition. `districts` gives the place for each `key` of a district's name."""
    rows = []
    with pymupdf.open(stream=body, filetype="pdf") as pdf:
        for number, page in enumerate(pdf, 1):
            for table in page.find_tables().tables:
                grid = [[re.sub(r"\s+", " ", cell or "").strip() for cell in line] for line in table.extract()]
                columns = [column for column in zip(*grid) if any(column)]  # doubled rules can leave an empty column between two
                heading, *lines = [list(line) for line in zip(*columns)]
                if heading[0] != "School District":
                    raise ValueError(f"the table's heading has changed: {heading[0]!r}")
                years = _years(heading[1:])
                for name, *cells in lines:
                    place = districts.get(key(name))
                    if place:
                        rows += [{"place": place, "school_year": year, value: number_in(terms),
                                  "terms": terms, "page": number} for year, terms in zip(years, cells) if terms]
    return rows


def newest(editions: list[tuple[str, str, list[dict]]]) -> list[dict]:
    """One row for each district and year, from the last edition that fills it in."""
    kept = {}
    for edition, source, rows in sorted(editions, key=lambda e: e[0]):
        for row in rows:
            kept[row["place"], row["school_year"]] = {**row, "edition": edition, "source": source}
    return [kept[k] for k in sorted(kept)]


def differences(rows: list[dict], contracts: list[dict]) -> list[str]:
    """Where the table and a teachers' contract give one district different raises for the same year."""
    given = {(r["place"], r["school_year"][:4] + "-07-01"): r["raise_percent"] for r in rows}
    return [f"{c['place']} {c['effective']}: contract {c['raise_percent']}%, table {given[c['place'], c['effective']]}%"
            for c in contracts if c["union"].startswith("teachers") and given.get((c["place"], c["effective"])) is not None
            and float(c["raise_percent"]) != given[c["place"], c["effective"]]]
