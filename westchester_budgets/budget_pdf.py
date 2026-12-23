"""Read line-item budget books by word position.

Each document style is described by a Layout. Numbers are assigned to columns
by their right edge, never by the order they appear in, so blank cells and
missing descriptions cannot shift a value into the wrong column.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

COLUMNS = ("proposed", "adopted", "change")
CODE = re.compile(r"^\d{4}\.\d{3}-\d{2}-\d{4}$")
MONEY = re.compile(r"^(-?)\$?(\(?)\$?(\d{1,3}(?:,\d{3})*|\d+)(\)?)$")
YEARS = re.compile(r"(20\d\d)\s*-\s*(20\d\d)")


class LayoutError(ValueError):
    """No known layout fits the document."""


@dataclass(frozen=True)
class Layout:
    name: str
    change_header: str  # third column heading: "Dollar <change_header>"
    right_edges: tuple[float, float, float]
    tolerance: float = 9.0
    amounts_from: float = 370.0  # amounts never start left of this


LAYOUTS = (
    Layout("nrps-variance", "Variance", (435, 510, 578)),
    Layout("nrps-change", "Change", (441, 510, 574)),
)


@dataclass
class Row:
    kind: str  # line, subtotal, grand_total
    page: int  # 1-based
    section: str
    code: str | None
    description: str
    proposed: int | None
    adopted: int | None
    change: int | None

    @property
    def amounts(self):
        return (self.proposed, self.adopted, self.change)


@dataclass
class Budget:
    source: str
    layout: str
    proposed_year: str
    adopted_year: str
    rows: list[Row] = field(default_factory=list)
    unread: list[tuple[int, str]] = field(default_factory=list)

    def of(self, kind: str) -> list[Row]:
        return [r for r in self.rows if r.kind == kind]


def parse_money(text: str) -> int | None:
    """'-' is zero; '(5)', '-$5' and '-5' are negative; other text is None."""
    if text in ("-", "$-"):
        return 0
    m = MONEY.match(text)
    if not m or bool(m[2]) != bool(m[4]):
        return None
    value = int(m[3].replace(",", ""))
    return -value if m[1] or m[2] else value


def visual_rows(page) -> list[list[tuple]]:
    """Group words into printed rows, each sorted left to right."""
    rows: list[list[tuple]] = []
    for w in sorted(page.get_text("words"), key=lambda w: (w[1] + w[3]) / 2):
        mid = (w[1] + w[3]) / 2
        if rows and mid - (rows[-1][0][1] + rows[-1][0][3]) / 2 < 4:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w[0]) for r in rows]


def detect_layout(page) -> Layout:
    text = page.get_text()
    if "Expenditure Budget Detail" in " ".join(text.split()):
        for layout in LAYOUTS:
            if re.search(rf"\b{layout.change_header}\b", text):
                return layout
    raise LayoutError("no known layout matches this page")


def _split(row, layout: Layout):
    """Return (label words, {column: amount}, words that fit no column)."""
    labels, amounts, stray = [], {}, []
    for w in row:
        if w[0] < layout.amounts_from:
            labels.append(w[4])
            continue
        value = parse_money(w[4])
        gaps = [abs(w[2] - edge) for edge in layout.right_edges]
        col = gaps.index(min(gaps))
        if value is None or gaps[col] > layout.tolerance or COLUMNS[col] in amounts:
            stray.append(w[4])
        else:
            amounts[COLUMNS[col]] = value
    return labels, amounts, stray


def read_budget(path: str | Path) -> Budget:
    with pymupdf.open(path) as doc:
        budget = None
        section = ""
        for number, page in enumerate(doc, 1):
            layout = detect_layout(page)
            rows = visual_rows(page)
            # The column headings end with the "Budget  Budget" row.
            head = next(
                (i for i, r in enumerate(rows) if [w[4] for w in r] == ["Budget", "Budget"]),
                None,
            )
            if head is None:
                raise LayoutError(f"page {number}: column headings not found")
            years = [
                f"{a}-{b[2:]}"
                for r in rows[:head]
                for a, b in YEARS.findall(" ".join(w[4] for w in r))
            ]
            if len(years) != 2:
                raise LayoutError(f"page {number}: expected two budget years, got {years}")
            if budget is None:
                budget = Budget(Path(path).name, layout.name, *years)
            elif (budget.layout, budget.proposed_year, budget.adopted_year) != (layout.name, *years):
                raise LayoutError(f"page {number}: layout or years change mid-document")

            # Text with no amounts is a section title when it starts a page or
            # follows a subtotal. Inside a group it is a long description,
            # printed partly above and partly below its own line.
            previous = "start"
            wrapped = ""
            for row in rows[head + 1 :]:
                labels, amounts, stray = _split(row, layout)
                text = " ".join(labels)
                kind = code = None
                if stray:
                    pass
                elif len(labels) >= 2 and labels[0] == "A" and CODE.match(labels[1]):
                    kind, code, text = "line", f"A {labels[1]}", " ".join(labels[2:])
                elif text == "Subtotal" or (not labels and len(amounts) == 3):
                    kind = "subtotal"  # one subtotal is printed without its label
                elif text == "Grand Totals:":
                    kind = "grand_total"
                elif labels and not amounts:
                    if previous == "line":
                        wrapped, previous = text, "wrap above"
                    elif previous == "wrapped line":
                        budget.rows[-1].description += f" {text}"
                        previous = "line"
                    elif previous == "title":
                        section = f"{section} {text}"
                    else:
                        section, previous = text, "title"
                    continue

                if kind is None or (previous == "wrap above" and (kind != "line" or text)):
                    budget.unread.append((number, f"{wrapped} {' '.join(w[4] for w in row)}".strip()))
                    wrapped, previous = "", "line"
                    continue
                if previous == "wrap above":
                    text, wrapped, previous = wrapped, "", "wrapped line"
                else:
                    previous = kind
                budget.rows.append(
                    Row(kind, number, section, code, text, *(amounts.get(c) for c in COLUMNS))
                )
            if wrapped:
                budget.unread.append((number, wrapped))
    if budget is None:
        raise LayoutError("empty document")
    return budget
