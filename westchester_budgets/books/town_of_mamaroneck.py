"""The Town of Mamaroneck's budget books.

Since 2023, each department's section ends with two reports of the town's accounting software, one of revenue and one of spending. They are
pictures with recognized text underneath, so that a number can come apart ("1, 111,401. 16") and SS8120 can read as 558120. Every
report prints totals by department and by fund and a grand total, and a table near the front, "Budget Summary-Comparison",
gives each fund's appropriations and revenue. The lines must add up to all of them.

Earlier books print the reports of other software, whose codes look like SM.4189.1010 and whose revenue is all under department
0000. The books of 2018 and 2019 hold one such report for the whole town. The later ones have one for each department, which ends
with what is left of its revenue after its spending.
"""
from __future__ import annotations

import re
import shutil
from decimal import Decimal

import pymupdf

from .. import scans
from ..municipal_pdf import Line, MunicipalBudget, Total, _collapse, _trailing_amounts, page_rows, parse_amount
from ..municipal_pdf import read as shared_read

REPORT = re.compile(r"YEAR\s*/\s*CURRENT YEAR BUDGET ANALYSIS")
YEARS = re.compile(r"^(?:20\d\d ){5}(20\d\d) PCT")
COMPARISON = re.compile(r"\bAppropriations\W+Revenues\W+Fund ?Balance", re.I)
FUND = re.compile(r"^(.*?[a-z].*?)((?: \$| \(?[\d,]{3,}\)?| [-‐–])+)$", re.I)
# The table's names of the funds. Scans can lose the letters before them, and the books of 2018 and 2019 print none.
FUNDS = (("A", r"town-?wide|general town"), ("B", r"part.?town"), ("CD", "housing"), ("DB", "highway"), ("SF", "fire"), ("SL", "lighting"),
         ("SM", "ambulance"), ("SR", "garbage"), ("SS", "sewer"), ("SW", "water"))
CODE = re.compile(r"^([A-Z5]{1,2})([\dlIOo]{4,5}) (\d\d ?\d\d)(?= )")  # B3510 42 92 is B3510 4292
DEPARTMENT = re.compile(r"^([A-Z5]{1,2})([\dlIOo]{4,5}) ([A-Z].*)$")
GRAND_TOTAL = re.compile(r"^GRAND TOTAL\b")
# Once the spaces are out, amounts end in two decimals and the change that follows them ends in one and a percent sign.
AMOUNTS = re.compile(r"-?[\d,]*\.\d%|(-?[\d,]*\.\d\d)")
FIGURES = re.compile(r"(?: -?[\d.,][\d., ]*%?)+$")
SAVINGS = "Savings from earlier years"  # money left from earlier years that the budget uses
MOST_PICTURES = 20  # pages without text worth reading; a book with more is a scan
CENTS = str.maketrans("so", "50")
COLUMNS = 6  # two years of actual spending, two of the budget before, a projection, and last the adopted budget


def _figures(text: str) -> tuple[str, list[Decimal]]:
    """What a row is called, and its amounts, put back together where they came apart."""
    text = re.sub(r"(?<=[.,])( ?)([so\d]{2})(?= |$)", lambda m: m[1] + m[2].translate(CENTS), text)  # .oo is .00, and .so is .50
    text = re.sub(r",(?= ?\d\d(?: |$))", ".", text)  # ,00 is .00
    text = re.sub(r"(?<![.,]) 00(?= |$)", " .00", re.sub(r" -0%$", " .0%", text))  # the point was too faint to see
    m = FIGURES.search(text)
    if not m:
        return text, []
    amounts = AMOUNTS.findall(m[0].replace(" ", ""))
    return text[:m.start()].strip(), [Decimal(a.replace(",", "")) for a in amounts if a]


def _account(fund: str, function: str, funds) -> tuple[str, str]:
    """An account code with its letters and digits told apart: Al62O is A1620, and 558120 is SS8120."""
    function = function.translate(str.maketrans("lIOo", "1100"))
    return fund if fund in funds else fund.replace("5", "S"), function


def _stated(pages: list[list[str]], year: str) -> dict[str, tuple[int, Decimal, Decimal]]:
    """Each fund's page, appropriations and revenue in the year's budget, from the comparison near the front."""
    for number, rows in enumerate(pages, 1):
        starts = [i for i, t in enumerate(rows) if COMPARISON.search(t)]  # the same table for the year before can follow
        start = next((i for i in starts if any(re.search(rf"\b{year}\b", t) for t in rows[max(i - 3, 0):i])), None)
        if start is None:
            continue
        found = {}
        for text in rows[start + 1:]:
            if "TOTAL" in text.upper():
                return found
            if (m := FUND.match(text)) and (fund := next((f for f, name in FUNDS if re.search(name, m[1].replace("‐", "-"), re.I)), None)):
                amounts = [Decimal(0) if t in "-‐–" else parse_amount(t) for t in m[2].replace("$", " ").split()]
                if len(amounts) == 4 and None not in amounts:
                    found[fund] = number, amounts[0], sum(amounts[1:])
    return {}


def _compare(budget: MunicipalBudget, funds: dict[str, tuple[int, Decimal, Decimal]]) -> None:
    """Adds the budget of each fund, as the front of the book states it, to the totals to be met."""
    if not funds:
        budget.unread.append((0, "no table of the funds' budgets found"))
    for fund, (number, spending, revenue) in funds.items():
        for side, amount in (("expense", spending), ("revenue", revenue)):
            lines = [x for x in budget.lines if (x.fund, x.side) == (fund, side)]
            off = amount - sum(x.amount for x in lines)
            budget.totals.append(Total(number, f"Budget summary: {side} of fund {fund}", amount, not off, lines[-1] if off and lines else None, [] if off else lines))
    for fund in sorted({x.fund for x in budget.lines} - funds.keys()):  # such as debt service, which the table leaves out
        if sum(x.amount if x.side == "revenue" else -x.amount for x in budget.lines if x.fund == fund):
            budget.unread.append((0, f"fund {fund} is not in the table of the funds' budgets, and its revenue does not equal its spending"))


def parse(pages: list[list[str]], year: str) -> MunicipalBudget | None:
    """The budget in a book given as the text of its rows, page by page."""
    reports = [n for n, rows in enumerate(pages, 1) if any(REPORT.search(t) for t in rows[:12])]
    if len(reports) < 5:
        return None
    budget = MunicipalBudget("department-reports", year)
    funds = _stated(pages, year)
    report: list[tuple[int, str, list[Decimal]]] = []
    seen = []
    for number in reports:
        rows = [t for t in pages[number - 1] if CODE.match(t)]
        if rows and rows in seen:
            continue  # a page bound into the book twice
        seen.append(rows)
        years = next(filter(None, map(YEARS.match, pages[number - 1])), None)
        if years and years[1] != year:  # where the shaded heading cannot be read, the totals must do
            budget.skipped.append(number)
            continue
        for text in pages[number - 1]:
            label, amounts = _figures(text)
            report.append((number, label if amounts else text, amounts))
            if GRAND_TOTAL.match(label) and amounts:
                _add_report(budget, report, funds)
                report = []
    if any(amounts for _, _, amounts in report):
        budget.unread.append((report[0][0], "a report without its grand total"))
    _compare(budget, funds)
    return budget


def _add_report(budget: MunicipalBudget, report: list[tuple[int, str, list[Decimal]]], funds) -> None:
    """Adds one report's lines, checked against every total it prints. Revenue is printed as negative amounts."""
    side = "revenue" if sum(report[-1][2]) < 0 else "expense"
    stack: list[tuple[Decimal, list[Line]]] = []
    lines, totals, unread = [], [], []
    for number, label, amounts in report:
        code, department = CODE.match(label + " "), DEPARTMENT.match(label)
        if not amounts:
            if department and not code:
                fund, function = _account(department[1], department[2], funds)
                if fund in funds:
                    budget.names.setdefault(function, department[3])
            continue
        if len(amounts) != COLUMNS or not code and not label.startswith(("TOTAL", "GRAND TOTAL")):
            unread.append((number, label))
            continue
        amount = -amounts[-1] if side == "revenue" else amounts[-1]
        if code:
            if not amount and _account(code[1], code[2], funds)[0] not in funds:
                continue  # a fund that has no budget any more
            line = Line(number, *_account(code[1], code[2], funds), code[3].replace(" ", ""), label[code.end():].strip(), amount + 0, "", side)
            line.group = SAVINGS if side == "revenue" and line.object == "5995" else ""
            lines.append(line)
            stack.append((line.amount, [line]))
        else:
            totals.append(Total(number, label, amount + 0))
            _collapse(stack, totals[-1])
    if lines and not any(x.fund in funds for x in lines):
        return  # the capital projects, which are a budget of their own
    budget.lines += lines
    budget.totals += totals
    budget.unread += unread + [(x.page, f"{x.fund}{x.function} {x.object}: no such fund") for x in lines if x.fund not in funds]
    budget.uncovered += [x for _, group in stack for x in group if None not in group and x.amount]


TABLES = re.compile(r"\bBUD40\d\d\b")
TABLE_CODE = re.compile(r"\b(?P<fund>[A-Z]{1,2})\.(?P<function>\d{4})\.(?P<object>\d{4}(?:\.\d{4})?(?:\.\d\d)?)(?= |$)")
HIDDEN = re.compile(r"^[0A]{3}(\.[0A]{2,4})+")  # a code that is in the file but not on the page
TABLE_COLUMNS = 6  # two years of actual spending, the budget before as adopted and as changed, spending so far, and the adopted budget
ADOPTED_BEFORE = 2  # where the budget before stands


def read_one_table(doc, path, year: str) -> MunicipalBudget | None:
    """The books of 2018 and 2019: the shared reader knows the table, but the list of salaries behind it repeats its codes."""
    tables = [n for n, page in enumerate(doc) if TABLES.search(page.get_text())]
    front = [_text(page) for page in doc.pages(0, tables[0])]
    funds = _stated(front, year) or _stated(_with_pictures(doc, path, front), year)
    doc.select(range(tables[-1] + 1))
    budget = shared_read(doc.tobytes(), year)
    if budget:
        for x in budget.lines:
            x.side = "revenue" if x.function == "0000" else "expense"
            x.group = SAVINGS if x.function == "0000" and x.object == "5995" else ""
        _compare(budget, funds)
    return budget


def parse_tables(pages: list[list[tuple[str, list[Decimal]]]], funds, year: str, column: int = TABLE_COLUMNS - 1) -> MunicipalBudget:
    """The books with one table for each department, given as the label and the amounts of every row, page by page."""
    budget = MunicipalBudget("department-tables", year)
    stack: list[tuple[Decimal, list[Line]]] = []
    first = 0  # where the report's lines begin
    for number, rows in enumerate(pages, 1):
        above = None  # the line, or the department, that the row before names
        for label, amounts in rows:
            code = TABLE_CODE.search(label)
            if not amounts and above and re.fullmatch(r"[A-Z][A-Z&/ .-]+", label):  # the rest of a long name
                if isinstance(above, Line):
                    above.description = f"{above.description} {label}".rstrip(" .")
                else:
                    budget.names[above] = f"{budget.names[above]} {label}"
                continue
            above = None
            if not amounts or not code and "Total" not in label:
                continue
            if len(amounts) < TABLE_COLUMNS:  # a name can end in a number too, such as "Section 8"
                budget.unread.append((number, label))
                continue
            amount = amounts[-TABLE_COLUMNS:][column]
            if code:
                side = "revenue" if code["function"] == "0000" else "expense"
                line = Line(number, code["fund"], code["function"], code["object"], label[code.end():].strip(" ."), amount, "", side,
                            SAVINGS if side == "revenue" and code["object"] == "5995" else "")
                above = line
                budget.lines.append(line)
                stack.append((line.amount, [line]))
            else:
                total = Total(number, label, amount)
                budget.totals.append(total)
                if (named := re.search(r"Dept ([1-9]\d{3}) ([A-Z].*)", label)) and named[1] not in budget.names:
                    above = named[1]
                    budget.names[above] = named[2]
                if "Grand Total" not in label:
                    _collapse(stack, total)
                    continue
                report = budget.lines[first:]
                left = sum(x.amount if x.side == "revenue" else -x.amount for x in report)
                total.matches = abs(total.amount) == abs(left)
                if total.matches:
                    total.lines, stack = report, []
                else:
                    total.after = report[-1] if report else None
                first = len(budget.lines)
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    _compare(budget, funds)
    return budget


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(path) as doc:
        tables = [n for n, page in enumerate(doc) if TABLES.search(page.get_text())]
        if tables and tables[-1] - tables[0] == len(tables) - 1:
            return read_one_table(doc, path, year)
        if tables:
            with pymupdf.open(scan or path) as copy:
                front = [_text(page) for page in copy.pages(0, tables[0])]
                funds = _stated(front, year)
                before = str(int(year) - 1)
                # A scanned row can be misread. Without it, the fund's revenue must still equal its spending.
                funds_before = {f: row for f, row in _stated(front, before).items() if row[1] == row[2]}
            rows = [_table_rows(page) if n in tables else [] for n, page in enumerate(doc)]
            budget = parse_tables(rows, funds, year)
            # The scan of the 2021 book prints 1 and 4 too much alike to be read, but this book prints that budget again.
            budget.earlier = [parse_tables(rows, funds_before, before, ADOPTED_BEFORE)]
            return budget
        pages = [_text(page) for page in doc]
        budget = parse(pages, year)
        if budget and budget.problems():
            budget = parse(_with_pictures(doc, path, pages), year)  # now and then a report's page has no text
    return budget


def _with_pictures(doc, path, pages: list[list[str]]) -> list[list[str]]:
    """The same pages, with the text of those that are only pictures recognized."""
    pictures = [n for n, _ in enumerate(pages) if len(doc[n].get_text().strip()) < scans.ENOUGH_TEXT and (doc[n].get_images() or len(doc[n].get_drawings()) > 20)]
    out = list(pages)
    if len(pictures) <= MOST_PICTURES and shutil.which("tesseract"):
        for n in pictures:
            with pymupdf.open(stream=scans._read_page((path, n)), filetype="pdf") as found:
                out[n] = _text(found[0])
    return out


def _text(page) -> list[str]:
    return [" ".join(w[2] for w in row) for row in page_rows(page)]


def _table_rows(page) -> list[tuple[str, list[Decimal]]]:
    out = []
    for row in page_rows(page):
        words, amounts = _trailing_amounts([w for w in row if w[2] != "-" and not HIDDEN.match(w[2])])  # nothing is 0.00 here, and a dash is part of a name
        out.append((" ".join(w[2] for w in words), [amount for _, amount in amounts]))
    return out
