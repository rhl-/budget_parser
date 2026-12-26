"""The Town of New Castle's budget books, which bind a report of the town's accounting software, "Budget Preparation Publication".

Each page names its fund, its side, its office ("Budget 01 TOWN BOARD"), its department and a group of accounts ("Sort1"). An account
takes two rows, its code and then its name with eight amounts, and a total does the same:

    A.1010.0410
    OFFICE SUPPLIES   796.55   500.00   500.00   356.48   500.00   500.00   500.00   500.00
    Total Sort1 600015
    CONTRACTUAL
                  169,256.30  197,700.00 ...

The last amount is the one the town board adopted. An amount never entered is a blank to fill in ("____________"). Totals of
revenue are printed as negative, and the total of a fund is its spending less its revenue.

A summary made separately stands in front: a page or two for each fund, with every group of revenue and every department, and one
table of all funds. The accounts must add up to it as well.
"""
from __future__ import annotations

import re
from decimal import Decimal

import pymupdf

from .. import scans
from ..municipal_pdf import MOST_PAGES_AGAIN, ROUNDING, Line, MunicipalBudget, Total, page_rows, parse_amount

REPORT = re.compile(r"Budget Preparation (Publication|Report)")
NEAR = 10  # points between the right edges of a heading and of its amounts
FEWEST_PAGES = 50
COLUMNS = 8  # last year's actuals, this year's budget twice, actuals and projection, and three stages of the new budget
FEWEST = 4  # a row of a scan with at least this many amounts is a row of amounts
STAGES = re.compile(r"\bDEPT\W+ADMIN\W+TOWNBD(?P<change> TOWNBD)?$")
NOT_ENTERED = re.compile(r"_{5,}$")
CODE = re.compile(r"(?P<fund>[A-Z]{1,3}\d?)\.(?P<function>\d{4})\.(?P<object>\d{4}(?:\.\d{4})*)$")
CODE_AND_NAME = re.compile(r"([A-Z]{1,3}\d?\.\d{4}\.\d{4}(?:\.\d{4})*) (.+)$")
HEADING = re.compile(r"(?P<total>Total )?(?P<level>Fund|Type|Budget|Dept|Sort1)\b ?(?P<code>[A-Z]{1,3}\d?\b|\d+)? ?(?P<name>.*)$")
SAVINGS = "6000"  # this town's own code for the fund balance it uses
CENTS = re.compile(r"\.\d\d\)?$")
LEVELS = ("Fund", "Type", "Budget", "Dept", "Sort1")
SUMMARY = re.compile(r"BUDGET SUMMARY - FISCAL YEAR (20\d\d)$")
SUMMARY_FUND = re.compile(r"(?P<fund>[A-Z]{1,3}\d?) - (?P<name>[A-Z].*)$")
SUMMARY_ROW = re.compile(r"(?:(?P<sort>4\d{5})|(?P<function>\d{4})(?= [A-Z])|TOTAL (?P<side>REVENUE|EXPENSE):)(?: |$)")


def _text(row) -> str:
    return " ".join(w[2] for w in row)


def _split(row, edges: list[float]) -> tuple[str, list]:
    """The words in front of a row's amounts, and the amount in each column, None where there is none."""
    first = next((i for i, (_, x1, word) in enumerate(row) if x1 > edges[0] - NEAR and _amount(word) is not None), len(row))
    amounts = [next((a for _, x1, word in row[first:] if abs(x1 - edge) < NEAR and (a := _amount(word)) is not None), None) for edge in edges]
    return _text(row[:first]), amounts


def _mend_rows(rows) -> list:
    """The rows of a scan, with a "Total" that was read below its own name back in front, and amounts that lost a comma put together."""
    out = []
    for row in rows:
        if _text(row) == "Total" and out and re.match(r"(Fund|Type|Budget|Dept|Sort1)\b", _text(out[-1])):
            out[-1] = row + out[-1]
            continue
        words = []
        for x0, x1, word in row:
            if words and re.fullmatch(r"\d{3}(,\d{3})*\.\d\d\)?", word) and x0 - words[-1][1] < 8 and re.fullmatch(r"\(?\d{1,3}(,\d{3})*", words[-1][2]):
                word, x0 = f"{words[-1][2]},{word}", words.pop()[0]  # every amount in the report has cents, so the first part was not one
            words.append((x0, x1, word))
        out.append(words)
    return out


def _mend(text: str) -> str:
    """A row of a scan with its account code or heading as printed: S1 can read as $1, Sort1 as Sorti, and specks can stand beside a code."""
    code = re.sub(r"^\W*\$", "S", text)
    code = re.sub(r"^\W+|[\W_]+$", "", re.sub(r"\s+", "", re.sub(r" [iIjl|]$", "", code)))
    if CODE.match(code):
        return code
    if side := re.match(r"([RE]) (Revenue|Expense)$", text):  # its first word is on a row of its own
        return f"Type {text}"
    return re.sub(r"^((?:Total )?)Sort[^\s\d]?1?[ .]*(?=\d{6}|$)", r"\1Sort1 ", re.sub(r"^((?:Total )?)(Fund|Type)([A-Z])", r"\1\2 \3", re.sub(r"^((?:Total )?Fund )\$", r"\1S", text))).strip()


def _amount(word: str) -> Decimal | None:
    return Decimal(0) if NOT_ENTERED.match(word) else parse_amount(word)


def _add(budget: MunicipalBudget, page: int, label: str, amount: Decimal, lines: list[Line], rounding: int = 0) -> None:
    """Compares a printed total with its lines: spending counts as positive and, in a total of both sides, revenue as negative."""
    both = len({x.side for x in lines}) > 1
    total = Total(page, label, amount, after=lines[-1] if lines else None)
    gap = amount - sum((-x.amount if both and x.side == "revenue" else x.amount for x in lines), Decimal(0))
    if abs(gap) <= rounding:
        total.matches, total.off_by, total.lines, total.after = True, gap, lines, None
    budget.totals.append(total)


def add_report(budget: MunicipalBudget, pages) -> dict[int, tuple]:
    """Reads the report's pages, given as (number, rows). Returns the headings each line stood under, by the line's id."""
    at = dict.fromkeys(LEVELS, "")
    under: dict[int, tuple] = {}
    waiting = None  # the account or total whose amounts come next, sometimes on the next page
    named = None  # the line whose name can run on below its amounts
    title = ""  # the name beside the last code
    account = ""  # the code of the last line
    again: list[str] = []  # what follows an account code before any amounts
    for number, rows in pages:
        texts = [_text(r) for r in rows]
        top = next((i for i, t in enumerate(texts[:9]) if STAGES.search(t)), None)
        newer = top is not None and STAGES.search(texts[top])["change"]
        if top is None or not re.search(rf"\b{budget.year}( Variance To)?$", texts[top - 1]):
            budget.skipped.append(number)
            continue
        named = None
        # Since 2026 the change follows the amounts, and an account's name stands beside its code.
        edges = [x1 for _, x1, word in rows[top + 1][:-1] if word != "Per"] if newer else [x1 for _, x1, _ in rows[top][-COLUMNS:]]
        for row in _mend_rows(rows[top + 2:]) if budget.scanned else rows[top + 2:]:
            text = _mend(_text(row)) if budget.scanned else _text(row)
            label, amounts = _split(row, edges)
            if newer and not label and any(a is not None for a in amounts):
                amounts[-1] = amounts[-1] or Decimal(0)  # these blanks stay empty; the totals prove it
            beside = newer and CODE_AND_NAME.match(text)
            if beside:
                text = beside[1]
            if budget.scanned and sum(a is not None for a in amounts) >= FEWEST and not any(abs(x1 - edges[-1]) < NEAR and re.search(r"\d", word) for _, x1, word in row if _amount(word) is None):
                amounts[-3:] = [a or Decimal(0) for a in amounts[-3:]]  # the text of a scan leaves out the blanks to fill in; the totals prove it
            filled = amounts[-1] is not None and (budget.scanned or newer or None not in amounts)
            code, heading = CODE.match(text), HEADING.match(text)
            # An account at the foot of a page is printed again at the top of the next, for the rest of its name or for all of it.
            if (code or heading) and isinstance(waiting, re.Match):
                if waiting[0] == account and again:
                    budget.lines[-1].description = " ".join([budget.lines[-1].description, *again[1:]])
                    waiting = None
                elif code and code[0] == waiting[0]:
                    waiting = None
            if filled:
                if label == "Grand Total":
                    _add(budget, number, label, amounts[-1], budget.lines)
                elif newer and label == "Grand":  # "Total" is below it; this one takes the spending from the revenue
                    net = sum(x.amount if x.side == "expense" else -x.amount for x in budget.lines)
                    if abs(net - amounts[-1]) > ROUNDING:
                        budget.unread.append((number, f"{text}: the lines come to {net:,}"))
                elif waiting is None:
                    budget.unread.append((number, text))
                elif isinstance(waiting, re.Match):
                    named = Line(number, waiting["fund"], waiting["function"], waiting["object"], label or title, amounts[-1], "",
                                 {"R": "revenue", "E": "expense"}.get(at["Type"], ""),
                                 "Savings from earlier years" if waiting["object"].startswith(SAVINGS) else "")
                    if waiting["fund"] != at["Fund"] or at["Dept"] not in ("", waiting["function"]) or not named.side:
                        budget.unread.append((number, f"{waiting[0]} stands under another heading"))
                    budget.lines.append(named)
                    account = waiting[0]
                    under[id(named)] = tuple(at.values())
                else:
                    name, scope = waiting
                    lines = [x for x in budget.lines if under[id(x)][:len(scope)] == scope]
                    _add(budget, number, f"{name} {label}".strip(), -amounts[-1] if {x.side for x in lines} == {"revenue"} else amounts[-1], lines)
                waiting = None
            elif code:
                if waiting:
                    budget.unread.append((number, f"no amounts before {text}"))
                waiting, named, again = code, None, []
                title = beside[2].rstrip(".") if beside else ""
            elif heading:
                level = LEVELS.index(heading["level"])
                named = None
                if budget.scanned and not heading["total"] and not heading["code"] and level < 2:
                    continue  # its code was read as a row of its own
                if heading["total"]:
                    if waiting:
                        budget.unread.append((number, f"no amounts before {text}"))
                    if heading["code"] and heading["code"] != at[heading["level"]] and at[heading["level"]]:
                        budget.unread.append((number, f"{text} stands under another heading"))
                    waiting = (text, tuple(at.values())[:level + 1])
                    continue
                at[heading["level"]] = heading["code"] or ""
                at.update(dict.fromkeys(LEVELS[level + 1:], ""))
                if level == LEVELS.index("Dept") and heading["name"]:
                    budget.names.setdefault(heading["code"], heading["name"])
            elif CENTS.search(text):
                budget.unread.append((number, text))
            elif isinstance(waiting, re.Match):
                again.append(text)
            elif named and not text.isdigit():  # not the number of the page
                named.description += f" {text}"
    if waiting:
        budget.unread.append((number, "no amounts at the end"))
    return under


def add_summary(budget: MunicipalBudget, pages, under: dict[int, tuple]) -> None:
    """Compares the accounts with the summary in front, which prints whole dollars.

    It was typed separately and can file an account under another group than the report does. Where the fund's total is
    the same all the same, that is a remark and not a fault.
    """
    fund = name = ""
    seen, apart = set(), set()
    rest: list[Total] = []  # rows of this side of the fund that differ
    for number, rows in pages:
        texts = [_text(r) for r in rows]
        if any(t.endswith("FUND BALANCE TO BE RAISED") for t in texts):  # the table of all funds
            whole = [r for r in rows if len(r) == 6 and None not in [parse_amount(w[2]) for w in r]]
            if len(whole) == 1:
                _add(budget, number, "summary: all funds", parse_amount(whole[0][0][2]), [x for x in budget.lines if x.side == "expense"], ROUNDING)
            continue
        fund, name = next(((m["fund"], m["name"].title()) for t in texts[:4] if (m := SUMMARY_FUND.match(re.sub(r"^\$(?=\d)", "S", t) if budget.scanned else t))), (fund, name))
        edge = next((w[1] for r in rows for w in r if w[2] == "BOARD" and "BUDGET" in _text(r)), None)
        if edge is None or not fund:
            continue
        for row, text in zip(rows, texts):
            m = SUMMARY_ROW.match(text)
            if not m or len(row) < 4:
                continue
            here = [a for _, x1, word in row if abs(x1 - edge) < 12 and (a := parse_amount(word)) is not None]
            side = "revenue" if m["sort"] or m["side"] == "REVENUE" else "expense"
            lines = [x for x in budget.lines if x.fund == fund and x.side == side
                     and (not m["function"] or x.function == m["function"]) and (not m["sort"] or under[id(x)][-1] == m["sort"])]
            if len(here) == 1:
                _add(budget, number, f"summary: {fund} {m[0].strip()}", here[0], lines, ROUNDING)
            elif any(x.amount for x in lines):
                budget.unread.append((number, text))
            if m["side"]:
                if len(here) == 1:
                    seen.add((fund, side))
                if rest and budget.totals[-1].matches:
                    apart.add(name)
                else:
                    budget.totals += rest
                rest = []
            elif len(here) == 1 and not budget.totals[-1].matches:
                rest.append(budget.totals.pop())
    budget.totals += rest
    if apart:
        budget.remarks.append(f"The summary at the front of the book sorts some amounts of these funds under other headings than its list of accounts, "
                              f"with the same totals: {', '.join(sorted(apart))}.")
    for fund, side in sorted({(x.fund, x.side) for x in budget.lines if x.amount} - seen):
        budget.unread.append((0, f"the summary has no total of the {side} of fund {fund}"))


def read_pages(doc, year: str) -> MunicipalBudget | None:
    scanned = doc.metadata.get("producer") == scans.PRODUCER
    texts = [" ".join(p.get_text().split()) for p in doc]
    report = [(n, page_rows(doc[n - 1])) for n, t in enumerate(texts, 1) if REPORT.search(t)]
    if len(report) < FEWEST_PAGES:
        return None
    front = [(n, page_rows(doc[n - 1])) for n in range(2, report[0][0])]
    # The second page of a fund's summary can lack the title.
    titled = [n for n, rows in front if any((m := SUMMARY.match(_text(r))) and m[1] == year for r in rows[:4])]
    # Every account's code is compared with the headings above it, so none can be misread unnoticed.
    budget = MunicipalBudget("budget-publication", year, scanned=scanned, looked_twice=True)
    under = add_report(budget, report)
    add_summary(budget, [(n, rows) for n, rows in front if titled and titled[0] <= n <= titled[-1] + 1], under)
    covered = {id(x) for t in budget.totals if t.matches for x in t.lines}
    budget.uncovered = [x for x in budget.lines if x.amount and id(x) not in covered]
    return budget


def pages_in_doubt(budget: MunicipalBudget) -> set[int]:
    """The pages with something unread, and those with the accounts of the smallest totals that do not match."""
    doubt = {(t.after.fund, t.after.side, t.after.function) for t in budget.totals if not t.matches and t.after and "Sort1" in t.label}
    return ({n for n, _ in budget.unread if n} | {t.page for t in budget.totals if not t.matches and "Sort1" in t.label}
            | {x.page for x in budget.lines if (x.fund, x.side, x.function) in doubt})


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    with pymupdf.open(scan or path) as doc:
        budget = read_pages(doc, year)
    if budget and budget.scanned and 0 < len(pages_in_doubt(budget)) <= MOST_PAGES_AGAIN and not scans.looked_twice(scan):
        def again(book: bytes) -> MunicipalBudget:
            with pymupdf.open(stream=book, filetype="pdf") as doc:
                return read_pages(doc, year)

        def check(book: bytes) -> tuple[list, int]:
            now = again(book)
            return now.unread + [t for t in now.totals if not t.matches], len(now.lines)

        scans.second_look(path, scan, lambda book: pages_in_doubt(again(book)), check)
        with pymupdf.open(scan) as doc:
            budget = read_pages(doc, year)
    return budget
