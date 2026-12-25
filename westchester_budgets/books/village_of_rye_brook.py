"""Rye Brook's budgets of 2023-24 to 2025-26, made with an online budget tool, and of 2011-12 to 2017-18, typed in a spreadsheet.

The online books print every account of the general fund several times: by department, by type and in the summaries.
The shared reader counts the amounts of a row, but here cells can be empty, account numbers wrap over two lines, and
some tables have a column for the capital fund as well. So the adopted column is found by the right edge of its heading.

The older books have a page for each department, headed with its number: BOARD OF TRUSTEES (1010.0). It gives the
department's pay, equipment and other spending with their total, then the accounts of the other spending with theirs,
and then a salary schedule with the accounts of the pay. Below, these three parts of a department are its classes.
"""
from __future__ import annotations

import re
from decimal import Decimal

import pymupdf

from .. import municipal_pdf
from ..municipal_pdf import ONLINE_CODE, ONLINE_ROW_GAP, ONLINE_SOURCES, OTHER_REVENUE, Line, MunicipalBudget, Total, parse_amount

GENERAL = "101"
SAVINGS = re.compile(r"approp-[a-z-]+")  # savings the budget uses have no account number
EDGE = 5  # points an amount may end before or after its heading
SIDES = (("expense", re.compile(r"(Budgeted and Historical )?(20\d\d )?Expenditures by |Expense Objects$|Expenditures$")),
         ("revenue", re.compile(r"(Budgeted and Historical |Projected )?(20\d\d )?Revenues? by |Revenue( Source)?$")))


def page_words(page) -> list[tuple]:
    """(middle, left, right, text) of every word. Some pages print everything twice, one copy on top of the other."""
    words = {(round(w[0]), round(w[1]), w[4]): ((w[1] + w[3]) / 2, w[0], w[2], w[4]) for w in page.get_text("words")}
    return list(words.values())


def table_head(row) -> list[tuple]:
    """The first line of a table's headings, which starts 'Name, Account ID', if this row holds it."""
    for name in row:
        if name[3] == "Name":
            line = sorted((w for w in row if abs(w[0] - name[0]) <= 1), key=lambda w: w[1])
            if [w[3] for w in line[:2]] == ["Name", "Account"]:
                return line
    return []


def table_rows(words) -> list[list[tuple]]:
    """Words as (middle, left, right, text), grouped into rows. A long name or number is wrapped, but its lines stand closer than rows do."""
    rows, last = [], None
    for word in sorted(words):
        if last is None or word[0] - last >= ONLINE_ROW_GAP:
            rows.append([])
        rows[-1].append(word)
        last = word[0]
    return rows


def join_numbers(rows, account: float) -> list[list[tuple]]:
    """Puts together the rows of an account number that is wrapped over three lines: '101-', '4000-', '960'."""
    out: list[list[tuple]] = []
    for row in rows:
        above = [w[3] for w in sorted(out[-1]) if abs(w[1] - account) <= 3] if out else []
        if above and above[-1].endswith("-") and any(abs(w[1] - account) <= 3 for w in row):
            out[-1] = out[-1] + row
        else:
            out.append(row)
    return out


def adopted_edge(head, year: str) -> float | None:
    """The right edge of the heading that starts with 'FY 2026 Adopted'. The general fund's column comes before the capital fund's."""
    texts = [w[3] for w in head]
    for i in range(len(head) - 2):
        if texts[i] in ("FY", "FYE") and texts[i + 1:i + 3] == [year[:2] + year[-2:], "Adopted"]:
            end = next((j for j in range(i + 3, len(head)) if texts[j].startswith("FY")), len(head))
            return max(w[2] for w in head[i:end])
    return None


def split_row(row, account: float, edge: float) -> tuple[str, str, Decimal | None]:
    """(name, account number, adopted amount) of one row; account is where the account numbers start."""
    column = [w for w in sorted(row) if abs(w[1] - account) <= 3]
    code = "".join(w[3] for w in column)
    if not (ONLINE_CODE.fullmatch(code) or SAVINGS.fullmatch(code)):
        code, column = "", []
    figures = [w for w in row if parse_amount(w[3]) is not None and w[3] != "-" and w[1] > account]
    lines: dict[int, list[tuple]] = {}  # words of one printed line can differ by a fraction of a point
    for w in row:
        if w not in column and w not in figures and (not code or w[2] <= account + 3):
            lines.setdefault(round((w[0] - row[0][0]) / 3), []).append(w)
    name = " ".join(w[3] for _, line in sorted(lines.items()) for w in sorted(line, key=lambda w: w[1]) if not re.fullmatch(r"[\d,.-]+%|N/A", w[3]))
    here = [parse_amount(w[3]) for w in figures if abs(w[2] - edge) <= EDGE]
    return name, code, here[0] if len(here) == 1 else None


def read_tables(pages, year: str) -> MunicipalBudget:
    """Each account once. It must show the same amount wherever the book prints it, and every total must be the sum of the lines above it."""
    budget = MunicipalBudget("online-book", year)
    side = group = ""
    found: dict[tuple[str, str], Line] = {}
    whole: dict[str, Total] = {}
    stack: list[tuple[Decimal, list[Line]]] = []
    for number, words in enumerate(pages, 1):
        account = edge = None
        rows = table_rows(words)
        if head := next(filter(None, map(table_head, rows)), None):
            rows = join_numbers(rows, head[1][1])
        for row in rows:
            if head := table_head(row):
                account, edge = head[1][1], adopted_edge(head, year)
                budget.columns["adopted budget"] += edge is not None
                continue
            text = " ".join(w[3] for w in sorted(row, key=lambda w: w[1]))
            if now := next((name for name, sign in SIDES if sign.match(text)), None):
                if now != side:
                    stack.clear()
                side = now
            if edge is None or "| Budget Book" in text:
                continue
            name, code, amount = split_row(row, account, edge)
            if not code and amount is None:
                group = next((ours for theirs, ours in ONLINE_SOURCES.items() if name.startswith(theirs)), group)
            if name.startswith("Total ") and not code:
                if amount is not None:
                    total = Total(number, name.rstrip(":"), amount)
                    budget.totals.append(total)
                    municipal_pdf._collapse(stack, total)
                    if name.startswith(("Total Revenue", "Total Expenditures", "Total Expense", "Total General Fund")) and (side not in whole or amount > whole[side].amount):
                        whole[side] = Total(number, f"{name.rstrip(':')} (whole budget)", amount)
                continue
            m = ONLINE_CODE.fullmatch(code)
            if not code or m and m["fund"] != GENERAL and amount is None:
                continue
            if m and m["fund"] != GENERAL:  # the capital fund: only its totals are checked
                stack.append((amount, [Line(number, *m.groups(), name, amount, "", side)]))
                continue
            if amount is None:
                budget.blank.append((number, f"{name} {code}"))
                continue
            if not side:
                budget.unread.append((number, f"{name} {code}"))
                continue
            line = found.get((side, code))
            if line is None:
                account_code = (m["fund"], m["function"], m["object"]) if m else (GENERAL, "0599", "")
                source = "" if side == "expense" else group if m else "Savings from earlier years"
                line = found[side, code] = Line(number, *account_code, name, amount, "", side, source)
                budget.lines.append(line)
            if line.amount != amount:
                budget.unread.append((number, f"{name} {code}: also printed as {line.amount:,}"))
            stack.append((amount, [line]))
    for kind in ("revenue", "expense"):
        total = whole.get(kind) or Total(0, f"no total {kind} found", Decimal(-1))
        total.lines = [x for x in budget.lines if x.side == kind]
        total.matches = total.amount == sum(x.amount for x in total.lines)
        budget.totals.append(total)
    return budget


YEARS = re.compile(r"20\d\d-20\d\d")
HEADED = re.compile(r"\((?P<function>\d{4})\.(?P<object>\d{1,3})\)")  # the number of a department, or of an account that is all of one
NAMED = re.compile(r"[A-Za-z].?[A-Za-z]|\d-[a-z]$|^\(\d{4}\.\d")  # a word of a row's name, not of its amounts
SPECIAL = re.compile(r"(?P<function>\d{4})[.,](?P<object>\d{3}) ")  # in a scan a point can read as a comma
BENEFIT = re.compile(r"(?P<function>\d\d)[.,](?P<object>\d{3}) ")  # 10.428 under EMPLOYEE BENEFITS (9000.0) is 9010.428
CLASSES = (("1", re.compile(r"\W*\w?\W*PERSONAL SERVICES$")), ("2", re.compile(r"\W*\w?\W*EQUIPMENT$")), ("4", re.compile(r"\W*(\w?\W*OTHER$|4 [A-Z])")))
CUT_ACCOUNT = re.compile(r"(?P<rest>\d\d) (?=[A-Z])")  # a scan can lose the first digit; the account above has the same one
ACCOUNT = re.compile(r"[.,-]?(?P<object>\d{3})\b[ .]*")
CLASS_NAMES = {"1": "Personal services", "2": "Equipment", "4": "Other"}
SCHEDULE = re.compile(r"SALARY +AND +WAGE")
STAFF_NUMBER = re.compile(r" (\d\.\d|[Il|])$")  # how many people hold a position: 1.5, or a 1 that a scan reads as a letter
PAY_TOTAL = re.compile(r"TOTAL PERSON")
REVENUES = re.compile(r"REVENUE CATEGORY")
CAPITAL_FUND = re.compile(r"CAPITAL PROJ FUND")
OLD_SOURCES = (  # these books give revenue no numbers, so the names say which of the site's groups a line is in
    (re.compile(r"Fund Balance", re.I), "Savings from earlier years"),
    (re.compile(r"Real Property Taxes - Current"), "Property tax"),
    (re.compile(r"Real Property|on Taxes|PILOT"), "Other property charges"),
    (re.compile(r"Gross Receipts|Sales Tax|Hotel Tax|Cable TV"), "Sales and use taxes"),
    (re.compile(r"State Aid|Mortgage Tax|Highway Aid|Youth Funding|Selective Enforcement"), "State aid"),
    (re.compile(r"Cell Tower|Rental|Interest Earnings|Sale of|Insurance|Unclassified|^Fines"), OTHER_REVENUE),
    (re.compile(r"Fees|Airport|Statistics|Permit|Prisoner|PILOT|Recreation|Birthday|Program|Government Services|Grant|Compost"), "Fees and charges"),
)
LEVY_PAGE = "SPECIAL MAINTENANCE"
LEVY_ACCOUNT = re.compile(r"(?P<name>.*?) Account #(?P<function>\d{4})\.(?P<object>\d{3})$")
BALANCE_PAGE = "FUND BALANCE ANALYSIS"
STILL_PROPOSED = "{} pages of this book still head this column \"Proposed\", though its cover and its list of revenue say adopted"
OLD_HEADING = "page {} still has the headings of the book before, up to {}, but its amounts are this year's: the budget's totals need them"
OTHER_PAGE = "page {} gives {:,} for {}, but page {} and the book's total go with {:,}; that was used"
OTHER_SAVINGS = "page {} lists {:,} of savings used, but page {} gives {:,}, which is what the budget needs to balance; that was used"
SUMMARY_DIFFERS = "the book's summary gives {:,} for {}, and the page of that account gives {:,}; the page was used"


def last_column(rows) -> tuple[float, str, str] | None:
    """(left edge, what it is called, its year) of the last column. The columns before it are earlier years."""
    for row, below in zip(rows, rows[1:]):
        years = [w for w in row if YEARS.fullmatch(w[2])]
        if len(years) >= 6:
            return (years[-2][1] + years[-1][1]) / 2, below[-1][2].upper(), years[-1][2]
    return None


def cells(row, left: float) -> tuple[str, Decimal | None]:
    """The name at the start of a row, and the amount in the last column. A name can hold a number or a dash: GASB 45 ACTUARIAL."""
    texts = [w[2] for w in row]
    here = [parse_amount(text) for _, x1, text in row if x1 > left and parse_amount(text) is not None]
    end = max((i + 1 for i, text in enumerate(texts) if NAMED.search(text)), default=0)
    if not end and any(parse_amount(text) is None for text in texts):
        end = 1  # the number of an account whose name was lost
    return " ".join(texts[:end]), here[0] if len(here) == 1 else None


def book_rows(page, scanned: bool) -> list[list[tuple]]:
    """The rows of a page. In a scan, 10.428 at the start of a row can read as 10,428, which the shared cleaning takes for an amount."""
    if not scanned:
        return municipal_pdf.page_rows(page)
    words = [(((w[1] + w[3]) / 2), w[0], w[2], w[4]) for w in page.get_text("words")]
    rows, last = [], None
    for middle, x0, x1, text in sorted(municipal_pdf._straighten(words)):
        if last is None or middle - last >= 4:
            rows.append([])
            last = middle
        # These books print no dollar signs, so what looks like one is a 5, and "(1)" is a badly printed 0.
        rows[-1].append((x0, x1, "0" if re.fullmatch(r"\(\d\)", text) else re.sub(r"^\$(?=\d)", "5", text)))
    out = []
    for row in map(sorted, rows):
        first = [w for w in row[:1] if re.fullmatch(r"\d{2}(\d\d)?[.,]\d{3}", w[2]) and len(row) > 1 and parse_amount(row[1][2]) is None]
        out.append(first + municipal_pdf._clean_scan(row[len(first):]))
    return [row for row in out if row]


class Department:
    """One department's page, or a part of a page that ends in a total."""

    def __init__(self, budget: MunicipalBudget, page: int, function: str):
        self.budget, self.page, self.function = budget, page, function
        self.classes: dict[str, Decimal] = {}
        self.open: list[Line] = []  # accounts below the last total
        self.accounts: list[Line] = []

    def account(self, function: str, code: str, name: str, amount: Decimal) -> None:
        line = Line(self.page, GENERAL, function, code, name, amount, "", "expense")
        self.open.append(line)
        self.accounts.append(line)

    def total(self, label: str, amount: Decimal) -> None:
        """A printed total: of the classes, when they stand above it, or else of the accounts since the last one."""
        if self.classes and not self.accounts:
            total = Total(self.page, label, amount, amount == sum(self.classes.values()))
        else:
            total = Total(self.page, label, amount, amount == sum(x.amount for x in self.open), lines=self.open)
            self.open = []
        total.label = f"{self.function} {label}".strip()
        self.budget.totals.append(total)

    def close(self) -> None:
        """Files the accounts of each class, or the class itself where the book does not list them or they do not add up to it."""
        if not self.classes:
            self.budget.lines += self.accounts
            self.budget.uncovered += [x for x in self.open if x.amount]
            return
        for digit, amount in sorted(self.classes.items()):
            accounts = [x for x in self.accounts if x.object[0] == digit]
            whole = Line(self.page, GENERAL, self.function, f"{digit}00", CLASS_NAMES.get(digit, "Other"), amount, "", "expense")
            if sum(x.amount for x in accounts) == amount:
                self.budget.lines += accounts or [whole]
                continue
            self.budget.lines.append(whole)
            if digit == "1" or not accounts:  # the positions of a salary schedule; the department's total has the class
                if accounts:
                    self.budget.remarks.append(f"page {self.page}: the salary schedule of {self.function} adds up to {sum(x.amount for x in accounts):,}, "
                                               f"not to the {amount:,} budgeted for pay; one line was used for all of it")
            else:
                self.budget.totals.append(Total(self.page, f"{self.function} accounts of class {digit}", amount, after=accounts[-1]))
        self.budget.uncovered += [x for x in self.accounts if x.object[0] not in self.classes and x.amount]


def read_department_page(budget: MunicipalBudget, number: int, rows, left: float) -> None:
    now = Department(budget, number, "")
    schedule = False
    waiting = None  # a position whose pay is printed on the row below, with a second salary
    for row in rows:
        label, amount = cells(row, left)
        if YEARS.search(label) or re.match(r"(ACTUAL|Adopted|Title of|Page|DEPARTMENT|ACCOUNT NO)\b", label):
            continue
        if SCHEDULE.match(label):
            schedule, waiting = True, None
            continue
        if headed := HEADED.search(label):
            code, name = headed["object"], (label[:headed.start()] + label[headed.end():]).strip(" :")
            if amount is None or len(code) < 3:
                now.close()
                now, schedule = Department(budget, number, headed["function"]), False
                budget.names.setdefault(now.function, name)
            else:
                now.account(headed["function"], code, name, amount)
            continue
        if schedule:
            if PAY_TOTAL.match(label):
                schedule = False
                if amount is not None and amount != sum(x.amount for x in now.accounts if x.object[0] == "1"):
                    budget.totals.append(Total(number, f"{now.function} {label}", amount, amount == now.classes.get("1")))
            elif m := ACCOUNT.match(label):
                waiting = (m["object"], STAFF_NUMBER.sub("", label[m.end():]))
                if amount is not None:
                    now.account(now.function, *waiting, amount)
                    waiting = None
            elif amount is not None and waiting:
                now.account(now.function, *waiting, amount)
                waiting = None
            elif amount:
                budget.unread.append((number, " ".join(w[2] for w in row)))
            continue
        if amount is None:
            continue
        if not label or label.upper() == "TOTAL":
            now.total("total", amount)
        elif label.upper().startswith("TOTAL APPROP"):
            budget.totals.append(Total(number, label, amount))  # of every department before it; checked when all are read
        elif m := SPECIAL.match(label) or now.function == "9000" and BENEFIT.match(label):
            function = m["function"] if len(m["function"]) == 4 else f"90{m['function']}"
            now.account(function, m["object"], label[m.end():], amount)
        elif m := ACCOUNT.match(label):
            now.account(now.function, m["object"], label[m.end():], amount)
        elif not now.accounts and (kind := next((digit for digit, sign in CLASSES if sign.match(label)), None)):
            now.classes[kind] = amount
        elif (m := CUT_ACCOUNT.match(label)) and now.accounts:
            now.account(now.function, now.accounts[-1].object[0] + m["rest"], label[m.end():], amount)
        elif now.function == "9950":
            now.account(now.function, "900", label, amount)
        else:
            budget.unread.append((number, " ".join(w[2] for w in row)))
    now.close()


def read_revenue_page(budget: MunicipalBudget, number: int, rows, left: float) -> None:
    open_lines: list[Line] = []
    for row in rows[1 + next(i for i, r in enumerate(rows) if REVENUES.search(" ".join(w[2] for w in r))):]:
        label, amount = cells(row, left)
        if amount is None or label.startswith("Page"):
            continue
        if not label or label.startswith("Total"):
            budget.totals.append(Total(number, label or "revenue and savings", amount, amount == sum(x.amount for x in open_lines), lines=list(open_lines)))
            if not label:
                return
            continue
        group = next((ours for sign, ours in OLD_SOURCES if sign.search(label)), "")
        open_lines.append(Line(number, GENERAL, "", "", label, amount, "", "revenue", group))
        budget.lines.append(open_lines[-1])
    budget.uncovered += [x for x in open_lines if x.amount]  # the total below everything was not found


def summary_amounts(rows) -> tuple[dict[str, Decimal], Decimal | None]:
    """The adopted amount of each department in the book's summary, and their printed total."""
    amounts, total = {}, None
    for row in rows:
        text, amount = " ".join(w[2] for w in row), parse_amount(row[-1][2])
        if amount is None:
            continue
        if text.upper().startswith("TOTAL"):
            total = amount
        elif m := HEADED.search(text):
            amounts[f"{m['function']}.{m['object']}"] = amount
    return amounts, total


def levy_accounts(number: int, rows) -> list[Line]:
    """The water, lighting and sewer accounts as the page about them gives them: 'Account #8320.400', and below it 'Total Levy: $135,000'."""
    out, account = [], None
    for text in (" ".join(w[2] for w in row) for row in rows):
        if m := LEVY_ACCOUNT.match(text):
            account = m
        elif account and text.startswith("Total Levy:") and (amount := parse_amount(text.split()[-1])) is not None:
            out.append(Line(number, GENERAL, account["function"], account["object"], account["name"], amount, "", "expense"))
            account = None
    return out


def printed_balance(rows) -> tuple[Decimal, Decimal, Decimal] | None:
    """(revenue, spending, savings used) from the page that says how the budget balances."""
    found = {}
    for row in rows:
        text, amount = " ".join(w[2] for w in row), parse_amount(row[-1][2])
        name = next((n for n in ("Revenues", "Less Expenditures", "Excess (Deficiency)") if text.startswith(n)), None)
        if name and amount is not None:
            found[name] = amount
    return (found["Revenues"], found["Less Expenditures"], -found["Excess (Deficiency)"]) if len(found) == 3 else None


def read_department_book(pages, year: str, scanned: bool = False) -> MunicipalBudget | None:
    """The books of one page for each department. pages holds the rows of every page, as page_rows gives them."""
    budget = MunicipalBudget("department-schedules", year, scanned=scanned)
    texts = [[" ".join(w[2] for w in r) for r in rows] for rows in pages]
    if not scanned and not (texts and any("ADOPTED" in t.upper() for t in texts[0])):
        return None
    proposed, summary, stated, levies, balance = 0, {}, None, [], None
    start = int(year[:4])
    now, before = f"{start}-{start + 1}", f"{start - 1}-{start}"
    for number, (rows, text) in enumerate(zip(pages, texts), 1):
        if any("GENERAL FUND SUMMARY" in t for t in text[:2]):
            summary, stated = summary_amounts(rows)
        if any(t.startswith(LEVY_PAGE) for t in text[:2]):
            levies = levy_accounts(number, rows)
        if any(BALANCE_PAGE in t for t in text):
            balance = (number, printed_balance(rows))
        column = last_column(rows)
        if column is None or any(CAPITAL_FUND.search(t) for t in text[:5]):
            continue  # the capital projects are paid by a transfer that the general fund lists
        left, called, headed = column
        if headed == before and budget.lines:  # the totals over all pages prove that only the heading is old
            budget.remarks.append(OLD_HEADING.format(number, headed))
        elif headed != now:
            continue
        if not called.startswith(("ADOPT", "PROPOS")):
            continue
        proposed += called.startswith("PROPOS")
        budget.columns[called] += 1
        if any(REVENUES.search(t) for t in text[:5]):
            read_revenue_page(budget, number, rows, left)
        else:
            read_department_page(budget, number, rows, left)
    use_levies(budget, levies, stated)
    if balance and balance[1]:
        use_printed_savings(budget, balance[0], *balance[1])
    check_whole(budget, summary, stated)
    if proposed:
        budget.remarks.append(STILL_PROPOSED.format(proposed))
    return budget


def use_levies(budget: MunicipalBudget, levies: list[Line], stated: Decimal | None) -> None:
    """Takes the water, lighting and sewer accounts from the page about them where their table is missing or does not go with the book's total."""
    codes = {(x.function, x.object) for x in levies}
    table = {(x.function, x.object): x for x in budget.lines if x.side == "expense" and (x.function, x.object) in codes}
    rest = [x for x in budget.lines if x.side == "expense" and (x.function, x.object) not in codes]
    if not levies or sum(x.amount for x in [*rest, *table.values()]) == stated or sum(x.amount for x in [*rest, *levies]) != stated:
        return
    for x in levies:
        old = table.get((x.function, x.object))
        if old and old.amount != x.amount:
            budget.remarks.append(OTHER_PAGE.format(old.page, old.amount, old.description, x.page, x.amount))
    budget.lines = [x for x in budget.lines if not any(x is old for old in table.values())] + levies


def use_printed_savings(budget: MunicipalBudget, page: int, revenue: Decimal, spending: Decimal, savings: Decimal) -> None:
    """Takes the savings used from the page that balances the budget where the list of revenue prints another amount. The page's other figures must hold."""
    used = [x for x in budget.lines if x.side == "revenue" and x.group == "Savings from earlier years" and x.amount]
    other = sum(x.amount for x in budget.lines if x.side == "revenue") - sum(x.amount for x in used)
    spent = sum(x.amount for x in budget.lines if x.side == "expense")
    if (other, spent, savings) != (revenue, spending, spending - revenue) or len(used) != 1 or used[0].amount == savings:
        return
    [line] = used
    budget.remarks.append(OTHER_SAVINGS.format(line.page, line.amount, page, savings))
    budget.lines = [Line(page, GENERAL, "", "", x.description, savings, "", "revenue", x.group) if x is line else x for x in budget.lines]


def check_whole(budget: MunicipalBudget, summary: dict[str, Decimal], stated: Decimal | None) -> None:
    """The totals over all departments, and that the money coming in is the money going out."""
    spent = [x for x in budget.lines if x.side == "expense"]
    came = sum(x.amount for x in budget.lines if x.side == "revenue")
    for total in budget.totals:
        if total.label.upper().startswith("TOTAL APPROP"):
            total.lines = [x for x in spent if x.page <= total.page]
            total.matches = total.amount == sum(x.amount for x in total.lines)
    whole = sum(x.amount for x in spent)
    budget.totals.append(Total(0, "total appropriations in the book's summary", Decimal(-1) if stated is None else stated, stated == whole, lines=spent))
    budget.totals.append(Total(0, "revenue and savings, compared with spending", came, came == whole))
    for code, amount in summary.items():
        function, kind = code.split(".")
        lines = [x for x in spent if x.function == function or function == "9000" and x.function[:2] == "90"]
        if function in ("5182", "8120", "8320", "1910", "1930", "1980", "1990", "1995"):
            lines = [x for x in lines if x.object == kind]
        if lines and (found := sum(x.amount for x in lines)) != amount:
            budget.remarks.append(SUMMARY_DIFFERS.format(amount, budget.names.get(function) or lines[0].description, found))


def read(path, year: str, scan=None) -> MunicipalBudget | None:
    if year in ("2023-24", "2024-25", "2025-26"):
        with pymupdf.open(path) as doc:
            return read_tables([page_words(page) for page in doc], year)
    if "2011-12" <= year <= "2017-18":
        with pymupdf.open(scan or path) as doc:
            return read_department_book([book_rows(page, bool(scan)) for page in doc], year, scanned=bool(scan))
    return None  # the shared reader has the others
