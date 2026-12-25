"""The Village of Elmsford's budgets.

Through 2025-26 they are scans of one worksheet: the account's name, its code, then what was spent two years ago, last
year's budget and the adopted one. The rules around the totals are often read as part of them, and a 1 often as a 4, so
every page is read in several ways. A line then has a few possible amounts, each read from the page at least once, and
the ones that reach the printed total are taken. A page at the front, "Summary of budget by fund", gives the tax levy
and the savings used, and must agree with the worksheets. Some scans bind the tentative budget behind the adopted one.

The 2026-27 book opens with a memorandum and a table in the PDF itself, which prints every department twice, by kind of
cost (three digits after the department) and by account. The tentative budget that follows is not read.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations, product
from pathlib import Path

import pymupdf

from .. import scans
from ..municipal_pdf import OTHER_REVENUE, Line, MunicipalBudget, Total, _collapse, _straighten, page_rows, parse_amount

SAVINGS = ("0599", "")  # the state's code for savings from earlier years
PROPERTY_TAX = ("1000", "1001")  # 1000 on all other revenue, because some of its codes are departments' numbers too
SAME_ROW, NEAR = 4, 7  # points between words of one row, and between the same row in two readings
MORE = ((200, True), (600, True), (350, False))  # further ways to read a page that does not add up
FIGURE = re.compile(r"-?\$?\d{1,3}(,\d{3})*")
TOTAL_FIGURE = re.compile(r"\d{1,3}(,?\d{3})*")  # the rule through a total can hide its commas
NOUGHT = re.compile(r"[()oO°Q]{1,3}")  # how a lone 0 is misread
MISREAD = str.maketrans({"§": "5", ";": ",", ".": ",", "~": "-", "—": "-", "–": "-"})
CODE = re.compile(r"(?:^|[A-Z])(\d{4})(\d{0,3})(?:-+(\w{1,3}))?$")
TOTAL = re.compile(r"\bTOTALS?\b", re.I)
SUMMARY = re.compile(r"SUMMARY OF BUDGET", re.I)
LEVY_ROW = re.compile(r"\btotal tax levy\b", re.I)
SUMMARY_ROW = re.compile(r"\b(General|Water)\b", re.I)
FUNDS = {"GENERAL": "A", "WATER": "F"}
CHANGES = 2  # at most this many amounts of a section are taken from a less usual reading


@dataclass
class Row:
    """One printed row, with what every reading of the page made of it."""
    page: int
    side: str
    fund: str
    labels: Counter = field(default_factory=Counter)
    codes: Counter = field(default_factory=Counter)
    amounts: Counter = field(default_factory=Counter)
    empty: bool = False  # no reading found anything in the adopted column

    @property
    def label(self) -> str:
        return self.labels.most_common(1)[0][0] if self.labels else ""


def department(function: str, heading: str, name: str) -> str:
    """What to call a department: its heading, but transfers to other funds stand under headings of other things."""
    return name if function >= "9900" else heading


def rows_of(page) -> list[tuple[float, list[tuple]]]:
    """The words of a scanned page by printed row, each row with its height on the page."""
    middle = page.rect.width / 2  # turned about its middle, so that a row stays at one height in every reading
    words = _straighten([((w[1] + w[3]) / 2, w[0] - middle, w[2], w[4]) for w in page.get_text("words")])
    rows = []
    for y, x0, x1, text in sorted((y, x0 + middle, x1, text) for y, x0, x1, text in words):
        if not rows or y - rows[-1][0] >= SAME_ROW:
            rows.append((y, []))
        rows[-1][1].append((x0, x1, text))
    return [(y, sorted(r)) for y, r in rows]


def figures(words: list[str], total: bool = False) -> list[Decimal]:
    """The amounts a cell can hold, the likeliest first. In a total, a dash is part of the rule around it, which can also cut the figure up."""
    cleaned = [re.sub(r"S(?=[\d,])", "5", w.replace("_", " ").strip().translate(MISREAD)) for w in words]
    cleaned = [re.sub(r"[^\d,$-]+$|^[^\d$-]+", "", w).strip(",") for w in cleaned]
    found = []
    for text in ("".join(cleaned), *reversed(cleaned)):
        bare = re.sub(r"^-+(?=\D|$)", "", text)
        text = bare.lstrip("-") if total else re.sub(r"^-+", "-", text)
        if total and TOTAL_FIGURE.fullmatch(text) and (text == "0" or len(text) > 2):
            amount = Decimal(text.replace(",", ""))
        elif total or not FIGURE.fullmatch(text) or (amount := parse_amount(text)) is None:
            continue
        if amount not in found:
            found.append(amount)
    if not found and len(words) == 1 and NOUGHT.fullmatch(words[0]):
        found.append(Decimal(0))
    return found


def account(text: str) -> tuple[str, str] | None:
    """Department and object of a code such as A1010-01. The book also prints A50101, A12101-11 and F831011."""
    text = re.sub(r"^\W+|\W+$", "", text)
    text = re.sub(r"[ilI]", "1", text.replace("—", "-")).upper().replace("O", "0")
    if not (m := CODE.search(text)):
        return None
    last = m[3] or m[2]
    return m[1], last[-2:].rjust(2, "0") if last else ""


def columns_of(rows) -> tuple[float, float, float] | None:
    """The right edges of the three columns of amounts, or None for a page without this table."""
    full = [edges for _, r in rows if len(edges := [x1 for _, x1, t in r if figures([t]) and not account(t)]) == 3]
    if len(full) < 5:
        return None
    return tuple(sorted(e)[len(e) // 2] for e in zip(*full))


def read_page(rows, columns) -> list[tuple[float, str, tuple | None, list[str], int]]:
    """(height, label, account, words of the adopted cell, filled cells) of every row of one reading of a page."""
    first, before, last = columns
    names_end, start = first - (before - first) * 0.6, (before + last) / 2
    out = []
    for y, row in rows:
        adopted = [w for w in row if w[1] > start and w[0] > before]
        rest = [w for w in row if w not in adopted]
        words = [t for x0, x1, t in rest if x1 < names_end and re.search(r"\w|^[&-]$", t)]
        while words and not re.search(r"\w", words[-1]):
            words.pop()
        filled = sum(any(abs(w[1] - edge) < 25 and figures([w[2]]) for w in row) for edge in columns)
        if out and not words and adopted and y - out[-1][0] < NEAR and not out[-1][3]:
            out[-1] = (*out[-1][:3], [w[2] for w in adopted], out[-1][4] + 1)  # it stands a little lower than its row
            continue
        if len(words) > 1 and words[-2].endswith("-") and account(words[-2] + words[-1]):  # "A3120- 20"
            words[-2:] = [words[-2] + words[-1]]
        found = account(words[-1]) if words else None
        label = " ".join(words[:-1] if found else words)
        out.append((y, re.sub(r"^\W+", "", label), found, [w[2] for w in adopted], filled))
    return out


def merge(page: int, readings: list) -> list[Row]:
    """The rows of one page, from all its readings."""
    text = [" ".join(w[2] for _, r in rows for w in r) for rows in readings]
    side = "revenue" if any(re.search("Estimated Revenues", t, re.I) for t in text) else "expense"
    fund = "F" if sum(len(re.findall(r"\bF\d{4}", t)) for t in text) > sum(len(re.findall(r"\bA\d{4}", t)) for t in text) else "A"
    seen = sorted(((*r, n) for n, rows in enumerate(readings) if (c := columns_of(rows)) for r in read_page(rows, c)), key=lambda r: r[0])
    groups: list[list] = []
    for r in seen:
        if groups and r[0] - groups[-1][0][0] < NEAR and all(r[-1] != o[-1] for o in groups[-1]):
            groups[-1].append(r)
        else:
            groups.append([r])
    out, begun = [], False
    for group in groups:
        row = Row(page, side, fund, empty=not any(r[3] for r in group))
        for _, label, code, cell, filled, _ in group:
            row.labels[label] += bool(label)
            row.codes[code] += code is not None
            total = bool(TOTAL.search(label))
            for i, amount in enumerate(figures(cell, total) if filled > 1 or total or code else []):
                row.amounts[amount] += 1 if i else 10  # a second guess counts for little
        row.labels, row.codes = +row.labels, +row.codes
        begun = begun or bool(row.codes)
        if begun or row.labels:
            out.append(row if begun else Row(page, side, fund, row.labels))
    return out


def reach(stack: list, total: Counter) -> tuple[Decimal, int, list[tuple[Row, Decimal]]] | None:
    """Which printed total, from which item on, with which amounts changed. The fewest changes win, then the usual total."""
    least = min((i for i, x in enumerate(stack) if x[1].side == stack[-1][1].side and x[1].fund == stack[-1][1].fund), default=0)
    since = next((i + 1 for i in range(len(stack) - 1, -1, -1) if stack[i][2]), 0)  # after the total before this one
    starts = [since, *(i for i in range(least, len(stack)) if i != since)] if since < len(stack) else range(least, len(stack))
    wanted = [a for a, _ in total.most_common()]
    for changes in range(CHANGES + 1):
        for start in starts if not changes else starts[:1]:
            items = stack[start:]
            loose = [x for x in items if not x[2] and len(x[1].amounts) > 1]
            base = sum(x[0] for x in items)
            for amount in wanted:
                for some in combinations(loose, changes):
                    for new in product(*([a for a, _ in x[1].amounts.most_common() if a != x[0]] for x in some)):
                        if base + sum(b - x[0] for x, b in zip(some, new)) == amount:
                            return amount, start, [(x[1], b) for x, b in zip(some, new)]
    return None


def add_up(rows: list[Row], year: str) -> MunicipalBudget:
    budget = MunicipalBudget("elmsford-worksheets", year, scanned=True, looked_twice=True)
    stack: list[list] = []  # [amount, row, the lines of a total or None]
    lines: dict[int, Line] = {}
    heading, above = "", None
    for row in rows:
        total = bool(TOTAL.search(row.label))
        if not row.amounts and not total:
            if row.codes and row.empty:
                budget.blank.append((row.page, row.label))
            elif row.codes:
                budget.unread.append((row.page, row.label))
            elif re.search(r"[A-Za-z]{3}", row.label):
                heading = "" if re.search("APPROPRIATIONS", row.label, re.I) else row.label.rstrip(" :")  # not the page's title
            continue
        usual = row.amounts.most_common(1)[0][0] if row.amounts else Decimal(-1)
        if total:
            found = reach(stack, row.amounts) if stack else None
            printed = Total(row.page, row.label, found[0] if found else usual)
            budget.totals.append(printed)
            if not found:
                printed.matches = not usual and not stack
                printed.after = (stack[-1][2] or [lines[id(stack[-1][1])]])[-1] if stack else None
                continue
            for changed, amount in found[2]:
                lines[id(changed)].amount = amount
            part = [x for item in stack[found[1]:] for x in (item[2] or [lines[id(item[1])]])]
            printed.matches, printed.lines = True, part
            stack[found[1]:] = [[found[0], row, part]]
            continue
        code = row.codes.most_common(1)[0][0] if row.codes else above and (above[0], "")  # some accounts are printed without their code
        if not code:
            continue
        above = code
        if row.side == "revenue":
            code = SAVINGS if not row.codes and re.search("surplus", row.label, re.I) else ("1000", code[0] + (code[1] and f"-{int(code[1])}"))
        line = Line(row.page, row.fund, *code, row.label, usual, heading, row.side)
        if row.side == "expense" and heading:
            budget.names.setdefault(code[0], department(code[0], heading, row.label))
        lines[id(row)] = line
        budget.lines.append(line)
        stack.append([usual, row, None])
    budget.uncovered = [lines[id(row)] for amount, row, part in stack if not part and amount]
    return budget


def read_summary(pages: list[tuple[int, list]]) -> tuple[int, dict[str, list[Counter]]]:
    """For each fund, the readings of its appropriations, revenues, savings used and tax levy."""
    found: dict[str, list[Counter]] = {}
    where = 0
    for number, rows in pages:
        for _, row in rows:
            text = " ".join(w[2] for w in row)
            if LEVY_ROW.search(text) and "A" in found and (amount := figures([row[-1][2]])):
                found["A"][3][amount[0]] += 1
            if not (m := SUMMARY_ROW.search(text)):
                continue
            name = next(w for w in row if SUMMARY_ROW.search(w[2]))
            cells = found.setdefault(FUNDS[m[1].upper()], [Counter() for _ in range(4)])
            where = number
            for cell, w in zip(cells, (w for w in row if w[0] > name[1] and re.search(r"\w", w[2]))):
                if not (amount := figures([w[2]])):
                    break  # it is not sure in which column the rest stands
                cell[amount[0]] += 1
    return where, found


def add_summary(budget: MunicipalBudget, page: int, summary: dict[str, list[Counter]]) -> None:
    """Adds the property tax and the savings used, which only the summary has, and checks each fund against it."""
    for fund, (spending, revenue, savings, levy) in summary.items():
        have = {side: sum((x.amount for x in budget.lines if (x.fund, x.side) == (fund, side)), Decimal(0)) for side in ("expense", "revenue")}
        last = next((x for x in reversed(budget.lines) if x.fund == fund), None)
        for name, cell, side in (("appropriations", spending, "expense"), ("estimated revenues", revenue, "revenue")):
            stated = have[side] if have[side] in cell else next(iter(cell), Decimal(-1))
            budget.totals.append(Total(page, f"summary by fund, {fund}, {name}", stated, stated == have[side], last,
                                       [x for x in budget.lines if (x.fund, x.side) == (fund, side)]))
        pairs = sorted(product(levy.most_common(), savings.most_common()), key=lambda p: -p[0][1] - p[1][1])
        tax, used = next(((t, s) for (t, _), (s, _) in pairs if t + s == have["expense"] - have["revenue"]), (None, None))
        if tax is None:
            budget.unread.append((page, f"the summary's tax levy and savings do not pay for the rest of fund {fund}"))
            continue
        for code, name, amount in ((PROPERTY_TAX, "Real property tax", tax), (SAVINGS, "Appropriated surplus of prior years", used)):
            if amount:
                budget.lines.append(Line(page, fund, *code, name, amount, "", "revenue"))
    if set(summary) != {x.fund for x in budget.lines}:
        budget.unread.append((page, "the summary by fund"))


def _again(path: Path, scan: Path, number: int, ways=scans.SECOND) -> list:
    """The rows of one page in the other ways of reading it. Each reading is made once and kept."""
    out = []
    for dpi, wipe_rules in ways:
        kept = scan.parent / "pages" / f"{scan.stem}.{number}.{dpi}{'' if wipe_rules else '-ruled'}.pdf"
        if not kept.exists():
            kept.parent.mkdir(exist_ok=True)
            partial = kept.with_suffix(".part")
            partial.write_bytes(scans._read_page((path, number - 1), dpi, wipe_rules))
            partial.replace(kept)
        with pymupdf.open(kept) as doc:
            out.append(rows_of(doc[0]))
    return out


def read_worksheets(path: Path, year: str, scan: Path) -> MunicipalBudget | None:
    title = re.compile(rf"Elmsford\W+{year[2:4]}/{year[-2:]}\b|\b{year[:4]}/{year[:2]}{year[-2:]}\b")  # in the title or over the column
    with pymupdf.open(scan) as doc:
        pages = {n: rows_of(page) for n, page in enumerate(doc, 1)}
    top = {n: " ".join(w[2] for _, r in rows[:8] for w in r) for n, rows in pages.items()}
    tables = [n for n in pages if title.search(top[n]) and "tentative" not in top[n].lower() and columns_of(pages[n])]
    summary = [n for n, rows in pages.items() if tables and n < tables[0] and any(SUMMARY.search(" ".join(w[2] for w in r)) for _, r in rows)]
    if len(tables) < 5 or len(summary) != 1:
        return None
    readings = {n: [pages[n], *_again(path, scan, n)] for n in (*summary, *tables)}

    def build() -> MunicipalBudget:
        budget = add_up([r for n in tables for r in merge(n, readings[n])], year)
        add_summary(budget, *read_summary([(summary[0], rows) for rows in readings[summary[0]]]))
        return budget

    budget = build()
    if budget.problems() or budget.misprints():  # a total that looks misprinted is more likely misread
        for n in budget.bad_pages() & set(readings):
            readings[n] += _again(path, scan, n, MORE)
        budget = build()
    for t in budget.misprints():  # what a scan does not show clearly is not called a mistake of the book
        budget.totals = [u for u in budget.totals if u is not t]
        budget.remarks.append(f"page {t.page}: the total below {t.after.description!r} could not be made out; the larger total that its lines belong to is right")
    return budget


ACCOUNT = re.compile(r"^(?P<fund>[A-Z])-(?P<function>\d{4})(?:-+(?P<object>\w{0,3}))?(?: (?P<name>.*))?$")
STATED = re.compile(r"^(?P<name>[A-Z][A-Za-z ]+): \$(?P<amount>[\d,]+)$")
ADOPTED = re.compile(r"adopted budget amount of \$(\d[\d,]*)")
MONEY_IN = (("Property Tax", PROPERTY_TAX, ""), ("Sales Tax", ("1000", "1120"), ""), ("Fund Balance", SAVINGS, ""), ("", ("1000", ""), OTHER_REVENUE))


def amended_column(rows, year: str) -> tuple[float, float] | None:
    """Between which edges the right side of the year's amounts lies, from the table's one row of headings."""
    for row in rows:
        words = [w[2] for w in row]
        for i in range(len(row) - 3):
            if words[i:i + 3] == [f"FY{year[-2:]}", "Amd", "Budget"]:
                return row[i][0], row[i + 3][0]
    return None


def read_table(pages: list[tuple[int, list]], year: str) -> MunicipalBudget:
    """The 2026-27 table. Its rows by kind of cost must reach the same totals as its accounts."""
    budget = MunicipalBudget("elmsford-table", year)
    column = amended_column(pages[0][1], year)
    stack: list[tuple[Decimal, list[Line]]] = []
    by_kind: list[Decimal] = []
    heading = ""
    for number, rows in pages:
        for row in rows:
            end = next((i for i, w in enumerate(row) if w[2].startswith("$") or w[2] == "-" and i > 1 or parse_amount(w[2]) is not None), len(row))
            label = " ".join(w[2] for w in row[:end])
            here = [a for _, x1, t in row[end:] if column[0] < x1 < column[1] and (a := parse_amount(t)) is not None]
            m = ACCOUNT.match(label)
            if len(here) > 1:
                budget.unread.append((number, label))
            elif m and (m["object"] or "").isdigit() and len(m["object"]) == 3:
                by_kind += here
            elif m and m["object"] in (None, "", "00") and not any(here):
                heading = m["name"] or heading
                budget.names.setdefault(m["function"], heading.rstrip(" :"))
            elif m and not here:
                budget.blank.append((number, label))
            elif m:
                budget.names.setdefault(m["function"], department(m["function"], heading.rstrip(" :"), m["name"]))
                line = Line(number, m["fund"], m["function"], m["object"] or "", (m["name"] or "").strip(), here[0], heading, "expense")
                budget.lines.append(line)
                stack.append((here[0], [line]))
            elif here and re.match(r"Totals$|(GENERAL|WATER) FUND (TOTAL )?EXPENDIT", label):
                total = Total(number, label, here[0])
                budget.totals.append(total)
                if stack:
                    _collapse(stack, total)
                if by_kind and label == "Totals":
                    budget.totals.append(Total(number, "the same by kind of cost", sum(by_kind), sum(by_kind) == here[0], budget.lines[-1], total.lines))
                    by_kind = []
    empty = {x.fund for x in budget.lines} - {x.fund for x in budget.lines if x.amount}  # old capital accounts with nothing left in them
    budget.lines = [x for x in budget.lines if x.fund not in empty]
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    return budget


def add_memorandum(budget: MunicipalBudget, page: int, text: list[str]) -> None:
    """The memorandum says where the general fund's money comes from, and what each fund adopted."""
    spent = {f: sum((x.amount for x in budget.lines if x.fund == f), Decimal(0)) for f in ("A", "F")}
    adopted = [parse_amount(a) for a in ADOPTED.findall(" ".join(text))]
    for fund, amount in zip(spent, adopted + [Decimal(-1)] * (2 - len(adopted))):
        own = [x for x in budget.lines if x.fund == fund]
        budget.totals.append(Total(page, f"the memorandum's adopted amount for fund {fund}", amount, amount == spent[fund], own[-1], own))
    money = []
    for m in filter(None, map(STATED.match, text)):
        amount = parse_amount(m["amount"])
        if m["name"].startswith("Total"):
            budget.totals.append(Total(page, m["name"], amount, amount == spent["A"] == sum(x.amount for x in money), budget.lines[-1], money))
            break
        code, group = next((code, group) for name, code, group in MONEY_IN if name in m["name"])
        money.append(Line(page, "A", *code, m["name"], amount, "", "revenue", group))
    else:
        budget.unread.append((page, "the memorandum's list of the general fund's revenue"))
    budget.lines += money
    budget.remarks.append("the book gives the general fund's adopted revenue in four sums, and the water fund's not at all; the lists of revenue further on are of the tentative budget")


def read(path: Path, year: str, scan: Path | None) -> MunicipalBudget | None:
    path = Path(path)
    if scan is None:
        return None
    with pymupdf.open(path) as doc:
        start = next((i for i, page in enumerate(doc) if "Amd Budget" in page.get_text() and amended_column(page_rows(page), year)), None)
        if start is not None:
            pages = []
            for i in range(start, len(doc)):
                if not re.search(r"\b[AFH]-\d{4}-", doc[i].get_text()):
                    break
                pages.append((i + 1, page_rows(doc[i])))
            memo = next((i for i in range(start) if ADOPTED.search(" ".join(doc[i].get_text().split()))), None)
            if memo is None:
                return None
            budget = read_table(pages, year)
            add_memorandum(budget, memo + 1, [" ".join(w[2] for w in r) for r in page_rows(doc[memo])])
            return budget
    return read_worksheets(path, year, Path(scan))
