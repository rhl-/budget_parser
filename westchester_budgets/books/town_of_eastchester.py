"""Eastchester's budget books. Up to 2025 they are printed from the bookkeeping system, one department to a page:

     DEPT                        2022      2023     2024   2024 ORIG   2024 REV     2025
     CODE    ACCOUNT NAME    EXPENDED  EXPENDED      YTD      BUDGET     BUDGET   BUDGET
    A1010        TOWN BOARD
    .100     Salaries          63,324    63,324   81,954      88,000     88,000   88,000
             PERSONNEL SERVICES
                               63,324    63,324   81,954      88,000     88,000   88,000
     TOTAL TOWN BOARD          63,324    63,324   81,954      88,000     88,000   88,000

A page with "TOTAL DB  Highway" ends the departments of a fund and says which fund they were: D5110 and DB1980 are both
in fund DB. Revenue has five-digit codes under the name of the fund. A recapitulation in front repeats every department and fund.

The 2026 book is made with an online budget tool and prints no account codes. Each fund has a table of its revenue by source and
one of its spending by department. The departments' own pages list what most of them buy, but often several departments run on
without a name between them, so a department's lines are the ones that add up to it in all five columns of years.
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pymupdf

from ..municipal_pdf import OTHER_REVENUE, ROUNDING, Line, MunicipalBudget, Total, page_rows, parse_amount

COLUMNS = 6  # two years of actuals, the current year so far, its budget as adopted and as revised, and the new budget
DEPARTMENT = re.compile(r"(?P<code>[A-Z]{1,2}(?P<function>\d{4})) (?P<name>\S.*)$")
OBJECT = re.compile(r"\.(?P<object>\d{3}[A-Z]?) (?P<name>\S.*)$")
REVENUE = re.compile(r"0(?P<function>\d{4}) (?P<name>\S.*)$")
SOURCE_OF = re.compile(r"(?P<fund>[A-Z]{1,2})(\d{4})? \S")  # a fund, or one project in it, above its revenue
FUND_TOTAL = re.compile(r"TOTAL (?P<fund>[A-Z]{1,2}) \S.*$")

ONLINE_COLUMNS = 5  # three years of actuals, last year's budget, the new budget
TABLE = re.compile(r"(Revenues|Expenditures) by [A-Z][\w ]*|Comprehensive Fund Summary")
FUNDS = {  # the codes the earlier books give the funds
    "General Fund Town Wide": "A", "Town Outside Villages Fund": "B", "Highway Fund": "DB", "Lake Isle Fund": "E", "Library Fund": "L",
    "General Liability Fund": "MG", "Workers Compensation Fund": "MW", "Street Lighting District": "SL", "Refuse District": "SR",
    "Sewer District Fund": "SS", "Garth Road Fund": "ST",
}
FUNCTIONS = {  # and the departments
    "Town Board": "1010", "Justice": "1110", "Supervisor": "1220", "Comptroller": "1315", "Printing": "1325", "Receiver Of Taxes": "1330",
    "Computer": "1345", "Assessor": "1355", "Town Clerk": "1410", "Law": "1420", "Elections": "1450", "Central Telephone": "1650",
    "Special Items": "1900", "MTA Tax": "1980", "Traffic Control": "3310", "Parking": "3320", "Grayrock Commuter Lot": "3325",
    "Emergency Control": "3640", "Highway Superintendent": "5010", "Senior Program": "6770", "Senior Nutrition Program": "6872",
    "Community Fund-Sr Programs": "6910", "Recreation": "7140", "Day Camps - Recreation": "7141", "Recreation-Teen": "7142",
    "Parks & Building Maint.": "7150", "Employee Benefits": "9000", "Interfund Transfers": "9950", "Debt Service": "9700",
    "Education - D.A.R.E.": "2989", "Police": "3120", "Police Civilian": "3121", "Animal Control": "3510", "Safety Inspection": "3620",
    "Cable Television": "6410", "Zoning Board Of Appeals": "8010", "Planning Board": "8020",
    "General Repairs": "5110", "Permanent Improvements": "5112", "Machinery": "5130", "Misc. - Brush And Weeds": "5140",
    "Locker Room": "3150", "Buildings And Maintenance": "3250", "Pool Operations": "3300", "Golf Course Admin.": "3515",
    "Golf Course Maintenance": "3520", "Administration": "3600", "Library": "7410", "Gen. Liability & Property": "1935",
    "Workers' Compensation": "1930", "Street Lighting": "5182", "Refuse And Garbage": "8160", "Recycling": "8165",
    "Sanitary Sewer": "8120", "Garth Road Parking Dist.": "5650",
}
SOURCES = {  # the site's own groups; the first is how the book spells it
    "Approriated Fund Balance": "Savings from earlier years", "Appropriated Fund Balance": "Savings from earlier years",
    "Real Property Taxes": "Property tax", "Real Property Taxes Items": "Other property charges", "Non Property Tax Items": "Sales and use taxes",
    "Department Income": "Fees and charges", "State Aid": "State aid", "Federal Aid": "Federal aid",
}


def _check(budget: MunicipalBudget, page: int, label: str, amount: Decimal, lines: list[Line]) -> None:
    """Records a printed total and whether it is what exactly these lines add up to."""
    gap = amount - sum(x.amount for x in lines)
    total = Total(page, label, amount, abs(gap) <= (ROUNDING if amount > 1000 else 0), lines[-1] if lines else None, lines)
    total.off_by = gap if total.matches else Decimal(0)
    budget.totals.append(total)


def _figures(row: list[tuple]) -> tuple[str, list[Decimal]]:
    """The words of a row and its amounts. A row without an amount for every column has none."""
    amounts = [parse_amount(w[2]) for w in row[-COLUMNS:]]
    if len(row) <= COLUMNS or None in amounts:
        return " ".join(w[2] for w in row), []
    return " ".join(w[2] for w in row[:-COLUMNS]), amounts


def read_accounts(pages: list[list[list[tuple]]], year: str) -> MunicipalBudget:
    """The books with account codes, from the rows of each page."""
    budget = MunicipalBudget("eastchester-accounts", year)
    departments: dict[str, list[Line]] = {}  # by printed code, in the fund that is not ended yet
    repeated: list[tuple[int, str, str, str, Decimal]] = []  # what the recapitulation says
    ended: dict[tuple[str, str], list[Line]] = {}  # by printed code and side
    code = ""
    open_lines: list[Line] = []  # not in a subtotal yet
    income: list[Line] = []  # not in a total yet
    for number, page in enumerate(pages, 1):
        text = [" ".join(w[2] for w in row) for row in page]
        first = next((i for i, t in enumerate(text) if t.startswith("CODE ACCOUNT NAME ")), None)
        top = " ".join(text[:first])
        if not first or "BUDGET" not in top:
            continue
        if text[first - 1].split()[-1] != year or not text[first].endswith(" BUDGET"):
            budget.skipped.append(number)
            continue
        side = "revenue" if "REVENUE" in top or " REVENUE " in text[first] else "expense"
        for row, whole in zip(page[first + 1:], text[first + 1:]):
            label, amounts = _figures(row)
            department, account, source, fund = (p.match(label) for p in (DEPARTMENT, OBJECT, REVENUE, FUND_TOTAL))
            if "RECAPITULATION" in top:
                if amounts and (department or fund):
                    repeated.append((number, label, side, fund["fund"] if fund else department["code"], amounts[-1]))
                elif amounts:
                    budget.unread.append((number, whole))
            elif not amounts:
                if account or source or label.startswith("TOTAL "):
                    budget.unread.append((number, whole))
                elif department and side == "expense" and department["code"] != code:
                    code, open_lines = department["code"], []
                    departments[code] = []
                    budget.names.setdefault(department["function"], department["name"])
                elif side == "revenue" and (heading := SOURCE_OF.match(label)):
                    code = heading["fund"]
            elif account and side == "expense" and code in departments:
                line = Line(number, "", code[-4:], account["object"], account["name"], amounts[-1], "", side)
                departments[code].append(line)
                open_lines.append(line)
            elif source and side == "revenue":
                income.append(Line(number, code, source["function"], "", source["name"], amounts[-1], "", side))
            elif fund and side == "expense":
                lines = [x for d in departments.values() for x in d]
                for x in lines:
                    x.fund = fund["fund"]
                budget.lines += lines
                _check(budget, number, label, amounts[-1], lines)
                ended |= {(c, side): d for c, d in departments.items()} | {(fund["fund"], side): lines}
                departments, code = {}, ""
            elif label.startswith("TOTAL ") and side == "revenue":
                budget.lines += income
                _check(budget, number, label, amounts[-1], income)
                ended[code, side] = ended.get((code, side), []) + income
                income = []
            elif label.startswith("TOTAL ") and code in departments:
                _check(budget, number, label, amounts[-1], departments[code])
            elif side == "expense" and re.fullmatch(r"[A-Z][^a-z]*", label):
                _check(budget, number, f"{code} {label}", amounts[-1], open_lines)
                open_lines = []
            else:
                budget.unread.append((number, whole))
    left = [x for d in departments.values() for x in d] + income
    budget.lines += left
    budget.uncovered = [x for x in left if x.amount]
    for number, label, side, printed, amount in repeated:
        _check(budget, number, f"recapitulation, {side}: {label}", amount, ended.get((printed, side), []))
        budget.totals[-1].after = None  # so that one that differs is a problem, and never passes for a misprint in a department
    named = {(printed, side) for _, _, side, printed, _ in repeated}
    budget.uncovered += [x for key, lines in ended.items() if key not in named for x in lines if x.amount]
    return budget


def _online_row(cell: str) -> tuple[str, tuple[Decimal, ...]]:
    """The name in a row of an online table, whose words can be wrapped, and its amounts, if it has all of them."""
    parts = [t.strip() for t in cell.split("\n") if t.strip()]
    amounts = [parse_amount(t) for t in parts[-ONLINE_COLUMNS:]]
    if len(parts) < ONLINE_COLUMNS or None in amounts:
        parts, amounts = parts + [""], []
    name = "\n".join(parts[:len(parts) - len(amounts)])
    name = re.sub(r"(?m)^([^\s-]{13,})\n(?=[a-z])", r"\1", name)  # "Telecommunicat" fills its cell and "ions" stands below it
    return " ".join(name.split()), tuple(amounts)


def _own_lines(tables: list[list[tuple]], wanted: tuple[Decimal, ...]) -> list[tuple]:
    """The rows, one after another in one table, that add up to a department in every column of years."""
    for table in tables:
        for start in range(len(table)):
            sums = [Decimal(0)] * ONLINE_COLUMNS
            for end in range(start, len(table)):
                sums = [a + b for a, b in zip(sums, table[end][2])]
                if sums[-1] == wanted[-1] and all(abs(a - b) <= ROUNDING for a, b in zip(sums, wanted)):
                    return table[start:end + 1]
    return []


def read_online(pages: list[list[str]], year: str) -> MunicipalBudget:
    """The book made with the online tool, from the blocks of text of each page: a table row is one block."""
    budget = MunicipalBudget("eastchester-online", year, detail="department")
    funds: dict[tuple[str, str], list[tuple]] = {}
    tables: list[list[tuple]] = [[]]  # of the departments' own pages, cut at every total
    totals: list[tuple[int, str, str, Decimal]] = []
    table = place = ""
    for number, cells in enumerate(pages, 1):
        title = " ".join(cells[0].replace("Table of Contents", "").split()) if cells else ""
        if title != place:
            table, place = "", title
            tables.append([])
        headed = " ".join(" ".join(cells).split())
        current = re.search(rf"FY {year} Adopted Budget(?! FY)", headed)  # the last column
        above = ""
        for cell in cells[1:]:
            name, amounts = _online_row(cell)
            if amounts and not name:
                name = above  # three lines of name are a block of their own, which starts above the amounts
            above = "" if amounts else name
            if TABLE.fullmatch(name):
                table = name
            if not amounts or not current:
                continue
            if title not in FUNDS:
                if table == "Expenditures by Function" and name.startswith("Total "):
                    tables.append([])
                elif table == "Expenditures by Function":
                    tables[-1].append((number, name, amounts))
            elif table in ("Revenues by Revenue Source", "Expenditures by Department"):
                side = "revenue" if table.startswith("Rev") else "expense"
                if name in ("Total Revenues", "Total Expenditures"):
                    totals.append((number, FUNDS[title], side, amounts[-1]))
                else:
                    funds.setdefault((FUNDS[title], side), []).append((number, name, amounts))
    for (fund, side), rows in funds.items():
        lines = []
        for number, name, amounts in rows:
            if side == "revenue":
                lines.append(Line(number, fund, "", "", name, amounts[-1], "", side, SOURCES.get(name, OTHER_REVENUE)))
                continue
            if name not in FUNCTIONS:
                budget.unread.append((number, f"{name}: a department without a known code"))
                continue
            function = FUNCTIONS[name]
            budget.names.setdefault(function, name)
            own = [Line(n, fund, function, "", what, paid[-1], "", side) for n, what, paid in (_own_lines(tables, amounts) if amounts[-1] else [])]
            if own:
                _check(budget, number, f"{fund} {name}", amounts[-1], own)
            lines += own or [Line(number, fund, function, "", name, amounts[-1], "", side)]
        budget.lines += lines
        printed = [(n, amount) for n, f, s, amount in totals if (f, s) == (fund, side)]
        for number, amount in printed:
            _check(budget, number, f"{fund} total {side}", amount, lines)
        if not printed:
            budget.uncovered += [x for x in lines if x.amount]
    return budget


def _balance(budget: MunicipalBudget) -> None:
    """Every fund here lists both its revenue and its spending, and they must be equal."""
    for fund in dict.fromkeys(x.fund for x in budget.lines):
        raised, spent = ([x for x in budget.lines if (x.fund, x.side) == (fund, side)] for side in ("revenue", "expense"))
        _check(budget, 0, f"revenue of fund {fund}, against its spending", sum((x.amount for x in raised), Decimal(0)), spent)


def read(path: Path, year: str, scan: Path | None = None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        text = [" ".join(p.get_text().split()) for p in doc]
        if sum(f"{year} APPROPRIATION BUDGET" in t for t in text) >= 5:
            budget = read_accounts([page_rows(p) for p in doc], year)
        elif sum(f"FY {year} Adopted" in t and f"{year} | Eastchester" in t for t in text) >= 5:
            blocks = [sorted(p.get_text("blocks"), key=lambda b: (b[1], b[0])) for p in doc]
            budget = read_online([[b[4] for b in page] for page in blocks], year)
        else:
            return None
    _balance(budget)
    return budget
