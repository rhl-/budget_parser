"""The Village of Buchanan's budget books.

2014-15 to 2019-20   four columns, the last headed "Final Budget Adopted". An account (1325.100) carries no fund; each
                     schedule is of one fund. Most of these books are scans.
2020-21 on           nine columns and an account with its fund (A1325.100), which the shared reader knows. One page of the
                     books to 2022-23 heads the adopted column without its year.

The older books keep the property tax out of the list of revenue. It stands on their first page, the summary by funds,
which also says what each fund spends and takes in.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from decimal import Decimal

import pymupdf

from .. import municipal_pdf as shared
from .. import scans
from ..municipal_pdf import Line, MunicipalBudget, Total

NEWER = replace(next(s for s in shared.STYLES if s.name == "lettered-funds"), adopted=r"\bBudget Adopted Budget$")
CODE = re.compile(r"^(?!\d{4} \d{4}\b)(?:F\W{0,2})?(?P<function>\d{4})(?:[. ]{1,2}(?P<object>\d{2,3}))?\b")
SCANNED = re.compile(r"\W*(?P<function>[\d$]{3,5}?)[.,: ]*(?P<object>\d{3})(?=\s|$)")
SCHEDULES = (  # by title: the fund and the side
    (re.compile(r"APPROPRIATIONS\W*WATER\W*FUND"), "F", "expense"),
    (re.compile(r"ESTIMATED\W*REVENUES\W*WATER\W*FUND"), "F", "revenue"),
    (re.compile(r"ESTIMATED\W*REVENUES\W*OTHER\W*THAN"), "A", "revenue"),
)
SUMMARY = re.compile(r"SUMMARY OF BUDGET BY FUNDS")
END = re.compile(r"ESTIMATED SURPLUS\W+END OF|SALARIES AND WAGES|STATEMENT OF DEBT", re.I)  # what follows the last schedule
ADOPTED = re.compile(r"\bADOPTED\b")
COLUMNS = 4
EMPTY = "the column of the final, adopted budget holds only zeros in this copy of the book"
NEAR = 20  # points an amount may stand from the right edge of its column


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def rows_of(page) -> list[list[tuple]]:
    """The page's rows without the rules above totals, which are typed as hyphens, and the frames around them."""
    rows = []
    for row in shared.page_rows(page):
        row = [(x0, x1, re.sub(r"§(?=[\d,.]*\b)", "5", text)) for x0, x1, text in row]  # a scanned 5
        row = [(x0, x1, re.sub(r"^([\d,.]+)[)}\]|]+$", r"\1", text)) for x0, x1, text in row]
        if row := [w for w in row if re.search(r"[A-Za-z0-9]", w[2])]:
            rows.append(row)
    return rows


def mend_codes(rows: list, known: set[str]) -> None:
    """Writes the account at the start of each scanned row the way it is printed, 1325.100, where a speck or a lost digit hides it.

    `known` holds the departments of the pages before. A code that fits no department stays as it is, and the row is then not read.
    """
    found = [(row, m) for row in rows if (m := SCANNED.match(_text(row[:2])))]
    here = {m["function"] for _, m in found if re.fullmatch(r"\d{4}", m["function"])}
    for row, m in found:
        code = re.sub(r"\D", "", m["function"])
        if len(code) == 5:
            may_be = {code[:i] + code[i + 1:] for i in range(5)}
            fits = may_be & here or may_be & known or {code[1:]}
        else:
            fits = {code} if len(code) == 4 else {f for f in here if f[1:] == code} or {f for f in known if f[1:] == code}
        if len(fits) == 1:
            words = 2 if m.end() > len(row[0][2]) else 1
            row[:words] = [(row[0][0], row[words - 1][1], f"{min(fits)}.{m['object']}")]


MISREAD_1 = ("4", "41", "7", "71", "74")


def mend_objects(lines: list[Line]) -> None:
    """The same misread 1 turns 1110.410 INSURANCE into 1110.440. In these books a name goes with one number, which its other lines show."""
    numbers: dict[str, Counter] = {}
    for x in lines:
        if x.side == "expense" and re.fullmatch(r"\d{3}", x.object):
            numbers.setdefault(x.description, Counter())[x.object] += 1
    for x in lines:
        if x.side != "expense" or not (m := re.fullmatch(r"(\d{4}) (.+)", x.description) if not x.object else re.fullmatch("()(.+)", x.description)):
            continue
        usual, times = numbers.get(m[2], Counter({"": 0})).most_common(1)[0]
        if times >= 3 and usual != x.object and re.fullmatch(usual.replace("1", f"(1|{'|'.join(MISREAD_1)})"), m[1] or x.object):
            x.object, x.description = usual, m[2]


def mend_amounts(stack: list, total: Total, beside: dict[int, Decimal]) -> int:
    """In these scans a 1 at the front of an amount is often read as a 4 or a 7, or with one before it: 13000 as 43000 or 413000.

    Such amounts are put right only where the printed total does not equal the lines since the total before it, and does
    then: exactly one amount that can be read so, or else all those whose row shows the right one in the column before,
    the budget officer's, which `beside` holds by line. Returns how many were put right.
    """
    since = next((i + 1 for i in range(len(stack) - 1, -1, -1) if None in stack[i][1]), 0)
    lines = [group[0] for _, group in stack[since:]]
    off = sum((x.amount for x in lines), Decimal(0)) - total.amount
    ways = [(x, Decimal("1" + text[len(front):])) for x in lines for front in MISREAD_1
            if (text := str(int(x.amount))).startswith(front) and len(text) > len(front) + 1]
    alone = [(x, right) for x, right in ways if x.amount - right == off]
    chosen = alone if len(alone) == 1 else [(x, right) for x, right in ways if beside.get(id(x)) == right]
    if not chosen or sum(x.amount - right for x, right in chosen) != off:
        return 0
    for line, right in chosen:
        line.amount = right
    stack[since:] = [(x.amount, [x]) for x in lines]
    shared._collapse(stack, total)
    return len(chosen)


def _summary(rows: list) -> dict[str, list[Decimal]]:
    """The summary's rows, by the last words of their names: the amounts for all funds, the general fund and the water fund."""
    out = {}
    for row in rows:
        words, amounts = shared._trailing_amounts(row)
        if len(amounts) == 3:
            out.setdefault(re.sub(r"[^A-Z ]", "", _text(words)).strip(), []).append([v for _, v in amounts])
    return out


def _check_summary(budget: MunicipalBudget, number: int, rows: list) -> None:
    """Adds the property tax, and compares each fund's lines with the summary by funds."""
    summary = _summary(rows)
    levy = next((v[0] for k, v in summary.items() if k.endswith("PROPERTY TAX LEVY")), None)
    spending = next((v[0] for k, v in summary.items() if k == "APPROPRIATIONS"), None)
    if not levy or not spending:
        budget.unread.append((number, "the summary by funds"))
        return
    budget.lines.append(Line(number, "A", "1001", "", "Real property taxes", levy[1], "", "revenue"))
    for column, fund, name in ((1, "A", "General fund"), (2, "F", "Water fund")):
        spent, raised = ([x for x in budget.lines if (x.fund, x.side) == (fund, side)] for side in ("expense", "revenue"))
        got, out = (sum((x.amount for x in lines), Decimal(0)) for lines in (raised, spent))
        budget.totals.append(Total(number, f"{name}: revenue in the summary by funds", spending[column], got == spending[column], (raised or [None])[-1], raised))
        if out != spending[column] and not any(t.matches and t.amount == out and re.search(r"TOTAL (GENERAL|WATER) FUND", t.label) for t in budget.totals):
            budget.totals.append(Total(number, f"{name}: spending in the summary by funds", spending[column], after=(spent or [None])[-1]))
        elif out != spending[column]:
            budget.remarks.append(f"{name}: page {number}, the summary by funds, has spending of ${spending[column]:,.0f}, the same as its revenue, "
                                  f"but the accounts and their own total come to ${out:,.0f}")


def read_older(book, year: str) -> MunicipalBudget | None:
    """The books to 2019-20, from a path or bytes."""
    with pymupdf.open(stream=book, filetype="pdf") if isinstance(book, bytes) else pymupdf.open(book) as doc:
        meta = doc.metadata
        pages = [(n, rows) for n, p in enumerate(doc, 1) if (rows := rows_of(p))]
    summary = next(((n, rows) for n, rows in pages if any(SUMMARY.search(_text(r)) for r in rows[:6])), None)
    if summary is None:
        return None
    budget = MunicipalBudget("buchanan-schedules", year, scanned=meta.get("producer") == scans.PRODUCER, looked_twice=meta.get("subject") == scans.TWICE)
    stack: list[tuple[Decimal, list]] = []
    mended: list[int] = []
    beside: dict[int, Decimal] = {}  # by line, what the budget officer recommended
    names_at = None  # where the names of the accounts begin
    fund, side, heading, right, wanted = "A", "expense", "", None, shared.year_pattern(year)
    for number, rows in pages[pages.index(summary) + 1:]:
        title = " ".join(re.sub(r"\b(\w) (?=\w\b)", r"\1", _text(r)) for r in rows[:9])  # some titles are typed as "W A T E R"
        if END.search(title):
            break
        fund, side = next(((f, s) for sign, f, s in SCHEDULES if sign.search(title)), (fund, side))
        if column := shared.adopted_column(rows, wanted, CODE, ADOPTED):
            right = column[1] - 5
            budget.columns[column[2]] += 1
        elif right is None or ADOPTED.search(title):  # a heading that cannot be read: the adopted column is the last of the four
            full = [a[-1][0] for r in rows if len(a := shared._trailing_amounts(r)[1]) == COLUMNS and not shared._is_heading(r)]
            right = max(full, default=right)
        if right is None:
            budget.skipped.append(number)
            continue
        first = next((i + 1 for i, r in enumerate(rows[:12]) if len(wanted.findall(_text(r))) == 2), 0)  # the row of years ends the heading
        if budget.scanned and side == "expense":
            mend_codes(rows[first:], {x.function for x in budget.lines if x.side == side})
        for row in rows[first:]:
            words, amounts = shared._trailing_amounts(row)
            label = _text(words)
            m = CODE.match(label) or (CODE.match(_text(row)) if len(amounts) > COLUMNS else None)
            if m and not CODE.match(label):  # an account without a name
                amounts = amounts[-COLUMNS:]
            near = [v for x, v in amounts if abs(x - right) < NEAR]
            total = shared.TOTAL.search(label)
            unnumbered = not m and not total and names_at and row[0][0] > names_at - 10 and re.fullmatch(r"[A-Z &'./-]{4,}", label)
            if not m and not total and not (unnumbered and near) and (len(amounts) < COLUMNS - 1 or re.search("[a-z]{3}", label)):
                if not amounts and re.search("[A-Za-z]{3}", label):
                    heading = label
                continue
            if not amounts:
                if m and not re.search("[a-z]{3}", label):  # otherwise it is a note about the account
                    budget.blank.append((number, _text(row)))
                continue
            if len(near) != 1 or len(amounts) != COLUMNS and not budget.scanned:
                budget.unread.append((number, _text(row)))
            elif unnumbered:  # an account without a number, under the one above it
                budget.lines.append(Line(number, fund, budget.lines[-1].function if budget.lines else "", "", label, near[0], heading, side))
                stack.append((near[0], [budget.lines[-1]]))
            elif total or not m:  # a few totals have no name
                budget.totals.append(Total(number, label or f"total of {heading}", near[0]))
                shared._collapse(stack, budget.totals[-1])
                if budget.scanned and not budget.totals[-1].matches:
                    mended += [number] * mend_amounts(stack, budget.totals[-1], beside)
            else:
                function = m["function"]
                name = label[m.end():].strip(" .|_-") or heading
                if side == "expense":
                    budget.names.setdefault(function, heading)
                line = Line(number, fund, function, m["object"] or "", name, near[0], heading, side)
                budget.lines.append(line)
                stack.append((line.amount, [line]))
                if len(amounts) > 1:
                    beside[id(line)] = amounts[-2][1]
                if side == "expense" and len(words) > 1:
                    names_at = words[1][0]
    budget.uncovered = [x for _, lines in stack for x in lines if None not in lines and x.amount]
    if len(budget.lines) > 50 and not any(x.amount for x in budget.lines if len(str(x.amount)) > 1):
        budget.lines, budget.totals, budget.uncovered = [], [], []
        budget.unread = [(summary[0], EMPTY)]
        return budget
    if budget.scanned:
        mend_objects(budget.lines)
    _check_summary(budget, *summary)
    if mended:
        budget.remarks.append(f"{len(mended)} of the amounts in this scan were put right by their printed totals, because the 1 in front had been misread: page {', '.join(map(str, sorted(set(mended))))}")
    return budget


def name_funds(budget: MunicipalBudget) -> MunicipalBudget:
    """The water fund's transfer is printed with the general fund's letter in some books. The water fund's total holds it."""
    for total in budget.totals:
        if total.matches and re.match(r"TOTAL WATER FUND\b", total.label):
            for line in total.lines:
                line.fund = "W"
    return budget


def read_newer(book, year: str) -> MunicipalBudget | None:
    budget = shared.read(book, year, NEWER)
    if budget is None or len(budget.lines) <= 50:
        return None
    with pymupdf.open(stream=book, filetype="pdf") if isinstance(book, bytes) else pymupdf.open(book) as doc:
        if any(re.search(rf"{year[:4]}/{int(year[:4]) + 1}\s+Tentative Tax Levy", page.get_text()) for page in doc):
            budget.remarks.append("The book's summary still calls this year's tax levy tentative. The amounts here are those of its column headed \"Adopted Budget\"")
    return name_funds(budget)


def drop_unsure_totals(budget: MunicipalBudget) -> None:
    """In a scan, a total that is wrong while the larger one it is part of is right can be a misread one. That must not be laid to the book."""
    if wrong := budget.misprints():
        budget.totals = [t for t in budget.totals if not any(t is w for w in wrong)]
        budget.remarks.append("Some smaller totals, as read from this scan, are not the sum of the lines above them, but the larger totals they are part of are right: "
                              f"page {', '.join(map(str, sorted({t.page for t in wrong})))}")


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    book = scan or path
    reader = next((r for r in (read_older, read_newer) if r(book, year)), None)
    if reader is None:
        return None
    budget = reader(book, year)
    if scan and budget.problems() and not budget.looked_twice and all(why != EMPTY for _, why in budget.unread):
        def check(tried):
            now = reader(tried, year)
            return (now.problems(), len(now.lines)) if now else (["cannot be read"] * 10_000, 0)

        scans.second_look(path, scan, lambda tried: reader(tried, year).bad_pages(), check)
        budget = reader(scan, year)
    if budget.scanned:
        drop_unsure_totals(budget)
    return budget
