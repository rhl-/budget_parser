"""Readers for single places, for budget books that the shared readers cannot make out.

A place's module is named after the place, with underscores: `lakeland_central_school_district.py`. It holds
only what is particular to that place's books and builds on the shared readers (school_pdf, five_columns,
change_books, municipal_pdf). A place without a module goes through the shared readers alone.

A school district's module defines

    read(readings, year) -> dict[str, SchoolBudget]      budgets by school year: the book's own and the one before
    actuals(readings, year) -> dict[str, SchoolBudget]   optional: what the book says was really spent, by school year

where `readings` holds the pages of the book, as `school_pdf.load` gives them: once, or, for a scan, once for
every way it was read. Actual spending is checked against the ST-3 reports the district files with the state.

A city's, town's or village's module defines

    read(path, year, scan) -> MunicipalBudget | None     scan: the copy of a scanned book that has text, or None

and returns None for a book it does not know, which then goes to the shared readers.
"""
from __future__ import annotations

import ast
import importlib
import importlib.util
from pathlib import Path


def reader_for(place: str):
    """The place's own module, or None."""
    name = f"{__name__}.{place.replace('-', '_')}"
    return importlib.import_module(name) if importlib.util.find_spec(name) else None


def code_for(place: str) -> list[Path]:
    """The files that decide how a place's municipal budgets are read: the shared readers, its own, and what those import from here."""
    package = Path(__file__).parent.parent
    if place.startswith("county-of-"):
        waiting = [package / "county_pdf.py", package.parent / "reference/county_budget_lines.csv"]
    else:
        waiting = [package / f"{n}.py" for n in ("municipal_pdf", "scans")] + [Path(__file__)]
    waiting += [own] if (own := Path(__file__).parent / f"{place.replace('-', '_')}.py").exists() else []
    seen = set()
    while waiting:
        path = waiting.pop()
        if path in seen or not path.exists():
            continue
        seen.add(path)
        if path.suffix != ".py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.level:
                folder = path.parents[node.level - 1]
                if node.module:
                    waiting.append(folder / f"{node.module.replace('.', '/')}.py")
                else:
                    waiting += [folder / f"{n.name}.py" for n in node.names]
    return sorted(seen)
