"""Check a parsed budget against the totals printed in the same document.

Errors mean the parse can't be trusted and must not be published as verified.
Notes are places where the document disagrees with itself; the printed numbers
are kept as they are and the disagreement is reported.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .budget_pdf import COLUMNS, Budget


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def verified(self) -> bool:
        return not self.errors


def _sum(rows):
    return tuple(sum(r.amounts[i] or 0 for r in rows) for i in range(3))


def check(budget: Budget) -> Report:
    report = Report()
    for page, text in budget.unread:
        report.errors.append(f"page {page}: unread row: {text}")

    group = []
    for row in budget.rows:
        if row.kind == "line":
            group.append(row)
            if not row.description:
                report.errors.append(f"page {row.page}: {row.code} has no description")
        elif row.kind == "subtotal":
            _compare(report, f"page {row.page}: subtotal {row.section}", _sum(group), row.amounts)
            group = []
        blanks = [c for c, v in zip(COLUMNS, row.amounts) if v is None]
        if blanks:
            report.notes.append(f"page {row.page}: {row.code or row.kind}: blank {', '.join(blanks)}")
        elif row.proposed - row.adopted != row.change:
            report.notes.append(
                f"page {row.page}: {row.code or row.kind + ' ' + row.section}: printed change "
                f"{row.change:,} but {row.proposed:,} - {row.adopted:,} = {row.proposed - row.adopted:,}"
            )
    if group:
        report.errors.append(f"{len(group)} lines after the last subtotal")

    totals = budget.of("grand_total")
    if len(totals) != 1:
        report.errors.append(f"expected one grand total, found {len(totals)}")
    else:
        _compare(report, "grand total from lines", _sum(budget.of("line")), totals[0].amounts)
        _compare(report, "grand total from subtotals", _sum(budget.of("subtotal")), totals[0].amounts)
    return report


def _compare(report, label, computed, printed):
    for name, a, b in zip(COLUMNS, computed, printed):
        if a != (b or 0):
            report.errors.append(f"{label}: {name} adds to {a:,}, printed {b or 0:,}")
