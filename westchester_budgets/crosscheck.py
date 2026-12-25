"""Check single budget lines against the other numbers the books print.

Totals prove a budget as a whole, but two mistakes can cancel out, and a line can sit under the wrong heading. So this goes
back to the page of every published line and looks at the rest of its row, without the readers' own idea of the columns:

- row: where a book prints an earlier amount and the change, in dollars or percent, the three must agree.
- next: a book often prints last year's budget beside the new one. That column must repeat what last year's own book says for
  the same account. A difference can be a real change made during the year, so it is listed and not called a mistake.

Which column is which is learned from the numbers, because headings differ too much from book to book: a rule counts when it
fits nearly every row where it could fail. Lines of zero dollars are left out, since they would agree with too much.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf

from . import municipal_pdf

ENOUGH = 12  # rows with real numbers that must show a rule before it counts
NEARLY_ALL = 0.8  # of those rows
CLOSE = 1.01  # dollars; books round
USUALLY = 0.7  # a budget can be changed during the year, so fewer rows repeat last year's exactly
Row = tuple  # the numbers of a printed row, left to right


def numbers(row: list[tuple]) -> Row:
    """The amounts of a printed row. Percentages are left out."""
    out = []
    for i, (_, _, text) in enumerate(row):
        if "%" in text or i + 1 < len(row) and row[i + 1][2] == "%":
            continue
        value = municipal_pdf.parse_amount(text.strip("|"))
        if value is not None:
            out.append(float(value))
    return tuple(out)


def percent(row: list[tuple]) -> float | None:
    """The one percentage of a printed row, or None."""
    found = re.findall(r"([-(]?)(\d[\d,]*\.?\d*)\)? ?%", " ".join(w[2] for w in row))
    return float(found[0][1].replace(",", "")) * (-1 if found[0][0] else 1) if len(found) == 1 else None


def _named(rows: list[list[tuple]]) -> list[tuple[str, Row, float | None]]:
    """Each row's words, amounts and percentage. A row of amounts alone belongs to the name printed above it."""
    out, above = [], ""
    for row in rows:
        text = " ".join(w[2] for w in row)
        if re.search(r"[A-Za-z]{3}", text):
            above = text
        out.append((text if text == above else f"{above} {text}", numbers(row), percent(row)))
    return out


def rows_of(path: Path, pages: set[int]) -> dict[int, list[tuple[str, Row, float | None]]]:
    with pymupdf.open(path) as doc:
        return {n: _named(municipal_pdf.page_rows(doc[n - 1])) for n in sorted(pages) if n <= len(doc)}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}|\d{3,}", text.lower()))


def locate(line: dict, rows: list[tuple[str, Row, float | None]]) -> tuple[Row, int, float | None] | None:
    """The numbers of the line's printed row, which of them is its amount (the last, where several are equal), and the percentage."""
    amount = abs(float(line["amount"]))
    wanted = _words(f"{line['description']} {line['function']} {line['object']}")
    best = max(((len(wanted & _words(text)), -i) for i, (text, found, _) in enumerate(rows) if any(abs(abs(v) - amount) < 0.01 for v in found)), default=None)
    if best is None or not best[0] and wanted:
        return None
    _, found, change = rows[-best[1]]
    return found, max(i for i, v in enumerate(found) if abs(abs(v) - amount) < 0.01), change


def _holds(row: Row, i: int, j: int, k: int) -> bool:
    return abs(abs(row[i] - row[j]) - abs(row[k])) <= CLOSE


def differences(located: list[tuple[Row, int]]) -> dict[tuple[int, int], tuple[int, int]]:
    """For rows with so many numbers and the amount in this place: the columns (earlier amount, change) that fit nearly every row."""
    groups = defaultdict(list)
    for row, i in located:
        groups[len(row), i].append(row)
    rules = {}
    for (n, i), rows in groups.items():
        best = None
        for j in range(n):
            for k in range(n):
                if len({i, j, k}) < 3:
                    continue
                telling = [r for r in rows if abs(r[k]) > CLOSE and abs(r[j]) > CLOSE and abs(r[i]) > CLOSE and abs(r[j] - r[k]) > CLOSE]
                share = sum(_holds(r, i, j, k) for r in telling) / len(telling) if len(telling) >= ENOUGH else 0
                if share >= NEARLY_ALL and (best is None or (share, len(telling)) > best[0]):
                    best = (share, len(telling)), (j, k)
        if best:
            rules[n, i] = best[1]
    return rules


def repeats(pairs: list[tuple[Row, int, float]]) -> dict[tuple[int, int], int]:
    """For the next year's rows and what this year's book says for the same accounts: the column that repeats it."""
    groups = defaultdict(list)
    for row, i, earlier in pairs:
        if abs(earlier) > CLOSE:
            groups[len(row), i].append((row, earlier))
    rules = {}
    for (n, i), rows in groups.items():
        shares = Counter()
        for j in set(range(n)) - {i}:
            telling = [(r, e) for r, e in rows if abs(r[j] - r[i]) > CLOSE]  # not only copies of the new budget
            if len(telling) >= ENOUGH:
                shares[j] = sum(abs(abs(r[j]) - abs(e)) <= CLOSE for r, e in telling) / len(telling)
        if shares and (best := max(shares.values())) >= USUALLY:
            rules[n, i] = max(j for j, s in shares.items() if s == best)
    return rules


def _grows(row: Row, i: int, j: int, change: float) -> bool:
    return abs((abs(row[i]) / abs(row[j]) - 1) * 100 - change) <= (0.011 if change % 1 else 0.51)


def growths(located: list[tuple[Row, int, float | None]]) -> dict[tuple[int, int], int]:
    """The same for a printed percentage: the column it counts from."""
    groups = defaultdict(list)
    for row, i, change in located:
        if change:
            groups[len(row), i].append((row, change))
    rules = {}
    for (n, i), rows in groups.items():
        shares = {}
        for j in set(range(n)) - {i}:
            telling = [(r, c) for r, c in rows if abs(r[j]) > CLOSE and abs(r[i]) > CLOSE]
            if len(telling) >= ENOUGH:
                shares[j] = sum(_grows(r, i, j, c) for r, c in telling) / len(telling)
        if shares and max(shares.values()) >= NEARLY_ALL:
            rules[n, i] = max(shares, key=shares.get)  # an adjusted budget is often the same as the original one
    return rules


KEYS = (  # how the same account is found in two books, best first
    lambda x: tuple(x[k] or "" for k in ("side", "fund", "function", "object", "department")),
    lambda x: (x["side"], x["fund"], x["function"], x["object"], x["description"][:12].lower()),
    lambda x: tuple(x[k] or "" for k in ("side", "fund", "function", "object")),
)


def pairs_of(lines: list[dict], later: list[dict]) -> list[tuple[int, int]]:
    """Which line of the later budget is the same account as which of these. Accounts that appear twice are left out."""
    out, done = [], set()
    for key in KEYS:
        ours, theirs = Counter(map(key, lines)), Counter(map(key, later))
        at = {key(x): n for n, x in enumerate(later)}
        for n, x in enumerate(lines):
            if n not in done and ours[key(x)] == 1 == theirs[key(x)]:
                done.add(n)
                out.append((n, at[key(x)]))
    # One book cannot confirm itself: some print two years, and we take both from it.
    return [(n, m) for n, m in out if lines[n]["file"] != later[m]["file"]]


def with_money(lines: list[dict], column: str = "amount") -> int:
    """How many lines there are to check: those that are not zero."""
    return sum(abs(float(x[column] or 0)) > 0.004 for x in lines)


def one_digit(a: float, b: float) -> bool:
    """Whether two amounts are the same but for one digit, as when a 1 in a scan is read as a 4."""
    a, b = (f"{abs(x):.2f}" for x in (a, b))
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


OWN_ROW, OTHER_COLUMN, OTHER_DIGIT = "our amount is printed more than once on its row", "the other book has our amount in another column", "one digit differs, and the other book is a scan"
TYPED, OPEN = "our book is not a scan, so the budget was probably changed later", "not explained"


def reason(ours: float, own: tuple | None, own_scan: bool, printed: float, other: Row, other_scan: bool) -> str:
    """The likeliest reason why the next book prints something else, strongest evidence for our figure first."""
    if any(abs(abs(v) - abs(ours)) <= CLOSE for v in other):
        return OTHER_COLUMN
    if own and sum(abs(abs(v) - abs(ours)) < 0.01 for v in own[0]) > 1:
        return OWN_ROW
    if not own_scan:
        return OTHER_DIGIT if other_scan and one_digit(ours, printed) else TYPED
    return OPEN


def check_place(place: str, budgets: dict[str, list[dict]], located: dict[str, list], scanned: frozenset = frozenset()) -> tuple[list[dict], list[dict]]:
    """(one row for each budget year, the lines another figure does not agree with)."""
    books, differ = [], []
    for year, lines in sorted(budgets.items()):
        real = {n for n, x in enumerate(lines) if abs(float(x["amount"])) > 0.004}
        row, after, wrong = set(), set(), set()
        by_file = defaultdict(list)
        for n in real:
            if located[year][n]:
                by_file[lines[n]["file"]].append(n)
        for ns in by_file.values():
            here = {n: located[year][n] for n in ns}
            changes, rates = differences([x[:2] for x in here.values()]), growths(list(here.values()))
            for n, (numbers_, i, change) in here.items():
                shape, told = (len(numbers_), i), []
                if shape in changes:
                    told.append(_holds(numbers_, i, *changes[shape]))
                if shape in rates and change is not None and abs(numbers_[rates[shape]]) > CLOSE:
                    told.append(_grows(numbers_, i, rates[shape], change))
                if told:
                    (row if any(told) else wrong).add(n)
                    if not any(told):
                        amount = abs(float(lines[n]["amount"]))
                        twice = sum(abs(abs(v) - amount) < 0.01 for v in numbers_) > 1
                        why = OWN_ROW if twice else OPEN if lines[n]["file"] in scanned else "our book is not a scan, so the book's own change is off or counts from another amount"
                        differ.append(_difference(place, year, lines[n], "row", None, why))
        later = next((y for y in budgets if int(y[:4]) == int(year[:4]) + 1), None)
        if later:
            pairs = [(n, located[later][m], budgets[later][m]["file"]) for n, m in pairs_of(lines, budgets[later]) if n in real and located[later][m]]
            rules = repeats([(*x[:2], float(lines[n]["amount"])) for n, x, _ in pairs])
            for n, (numbers_, i, _), other in pairs:
                if (len(numbers_), i) not in rules:
                    continue
                printed = numbers_[rules[len(numbers_), i]]
                if abs(abs(printed) - abs(float(lines[n]["amount"]))) <= CLOSE:
                    after.add(n)
                else:
                    wrong.add(n)
                    why = reason(float(lines[n]["amount"]), located[year][n], lines[n]["file"] in scanned, printed,
                                 numbers_[:i] + numbers_[i + 1:], other in scanned)
                    differ.append(_difference(place, year, lines[n], "next", printed, why))
        books.append({"place": place, "budget_year": year, "lines": len(real), "row": len(row), "next": len(after),
                      "confirmed": len(row | after), "differs": len(wrong - row - after)})
    return books, differ


def _difference(place, year, line, check, printed, why) -> dict:
    return {"place": place, "budget_year": year, "check": check, **{k: line[k] for k in ("side", "fund", "function", "object", "description", "amount")},
            "other_book_says": "" if printed is None else printed, "likely": why, "page": line["page"], "file": line["file"]}


def check_school(place: str, budgets: dict[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    """The same for a school district, whose tables already hold the earlier year and the change the book prints."""
    def amount(row, column):
        return float(row.get(column) or 0)

    books, differ = [], []
    for year, lines in sorted(budgets.items()):
        real = [x for x in lines if abs(amount(x, year)) > 0.004]
        before = f"{int(year[:4]) - 1}-{year[2:4]}"
        row = {n for n, x in enumerate(real) if x.get("printed_change") and abs(amount(x, year) - amount(x, before) - float(x["printed_change"])) <= CLOSE}
        later = budgets.get(f"{int(year[:4]) + 1}-{int(year[2:4]) + 2:02d}", [])
        after, wrong = set(), set()
        if later and year in later[0]:
            ours, theirs = defaultdict(float), defaultdict(float)
            for x in lines:
                ours[x["code"]] += amount(x, year)
            for x in later:
                theirs[x["code"]] += amount(x, year)
            parts, told = Counter(x["code"] for x in (*lines, *later)), set()
            for n, x in enumerate(real):
                if x["code"] in theirs:
                    # A code spread over several lines is compared as a whole, and each of them may be rounded.
                    same = abs(ours[x["code"]] - theirs[x["code"]]) <= CLOSE * max(1, parts[x["code"]] / 2)
                    (after if same else wrong).add(n)
                    if not same and x["code"] not in told:
                        told.add(x["code"])
                        differ.append(_difference(place, year, {**x, "side": "expense", "fund": "", "amount": ours[x["code"]], "file": ""}, "next", theirs[x["code"]], "the budget was probably changed between the two books"))
        books.append({"place": place, "budget_year": year, "lines": len(real), "row": len(row), "next": len(after),
                      "confirmed": len(row | after), "differs": len(wrong - row)})
    return books, differ


def _read(path: Path) -> list[dict]:
    with path.open() as handle:
        return list(csv.DictReader(handle))


def _municipal(job) -> tuple[list[dict], list[dict]] | None:
    """The results for one place, or None when a scan here has no copy with text to look at."""
    folder, files, copies = job
    budgets = {p.stem: _read(p) for p in sorted(folder.glob("*.csv"))}
    pages = defaultdict(set)
    for lines in budgets.values():
        for x in lines:
            pages[x["file"]].add(int(x["page"]))
    rows = {f: rows_of(copies / f if (copies / f).exists() else files / f, p) for f, p in pages.items()}
    if any(not any(found.values()) for found in rows.values()):
        return None
    located = {y: [locate(x, rows[x["file"]].get(int(x["page"]), [])) for x in lines] for y, lines in budgets.items()}
    return check_place(folder.name, budgets, located, frozenset(f for f in pages if (copies / f).exists()))


def run(data: Path, files: Path, copies: Path, out: Path) -> dict:
    """Check every published budget. A place whose budgets have not changed keeps its results."""
    listing, listed, record = out / "books.csv", out / "differences.csv", out / "read.json"
    done = json.loads(record.read_text()) if record.exists() and listing.exists() and listed.exists() else {}
    code = Path(__file__).read_text() + Path(municipal_pdf.__file__).read_text()
    old = {"books": _read(listing) if done else [], "differ": _read(listed) if done else []}
    keys, jobs, results, missing = {}, [], [], []
    for folder in sorted(p for p in (*(data / "municipal").iterdir(), *(data / "budgets").iterdir()) if p.is_dir()):
        place = folder.name
        keys[place] = hashlib.sha256((code + "".join(p.name + p.read_text() for p in sorted(folder.glob("*.csv")))).encode()).hexdigest()
        school = folder.parent.name == "budgets"
        kept = [r for r in old["books"] if r["place"] == place], [r for r in old["differ"] if r["place"] == place]
        if done.get(place) == keys[place]:
            results.append(kept)
        elif school:
            results.append(check_school(place, {p.stem: _read(p) for p in folder.glob("*.csv")}))
        elif lacking := {x["file"] for p in folder.glob("*.csv") for x in _read(p)} - {p.name for p in files.glob("*.pdf")}:
            results.append(kept)
            missing.append(f"{place}: {len(lacking)} files are not on this machine")
            del keys[place]
        else:
            jobs.append((folder, files, copies))
    with ProcessPoolExecutor() as pool:
        for (folder, *_), result in zip(jobs, pool.map(_municipal, jobs)):
            if result is None:
                place = folder.name
                result = [r for r in old["books"] if r["place"] == place], [r for r in old["differ"] if r["place"] == place]
                missing.append(f"{place}: a scan has no copy with text on this machine")
                del keys[place]
            results.append(result)
    books, differ = [b for r in results for b in r[0]], [d for r in results for d in r[1]]
    out.mkdir(parents=True, exist_ok=True)
    for path, rows, by in ((listing, books, ("place", "budget_year")), (listed, differ, ("place", "budget_year", "file", "page"))):
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(sorted(rows, key=lambda r: [str(r[k]).zfill(5) for k in by]))
    record.write_text(json.dumps(dict(sorted(keys.items())), indent=1) + "\n")
    totals = Counter()
    for b in books:
        totals.update({k: int(b[k]) for k in ("lines", "row", "next", "confirmed", "differs")})
    return {"totals": dict(totals), "missing": missing, "checked": len(jobs)}
