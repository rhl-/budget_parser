from westchester_budgets.books import town_of_mount_pleasant as mount_pleasant

EDGES = (287, 356, 426, 495)
SUMMARY_EDGES = (185, 225, 261, 314, 358, 410, 455, 500, 545)


def words(text, start):
    out = []
    for t in text.split():
        out.append((start, start + 4 * len(t), t))
        start += 4 * len(t) + 2
    return out


def row(label, *figures, start=44, edges=EDGES):
    return words(label, start) + [(e - 4 * len(t), e, t) for e, t in zip(edges, figures) if t]


def summary_row(label, *figures):
    return row(label, "1", "2", "3", "4", "5", *figures, start=37, edges=SUMMARY_EDGES)


HEADINGS = [
    [(x - 40, x, t) for x, t in zip(EDGES, ("ACTUAL", "ADOPTED", "ESTIMATED", "BUDGET"))],
    [(e - 19, e, t) for e, t in zip((268, 337, 407, 476), ("2025", "2026", "2026", "2027"))],
]
GENERAL = [
    *HEADINGS,
    row("COMPTROLLER", start=69),
    row("A1315 .100 Regular Staff", "9", "9", "9", "5,000"),
    row(".195 Overtime", "9", "9", "9", "1,000", start=78),
    row("", "18", "18", "18", "6,000"),
    row("A1315 .400 Contractual", "9", "9", "9", "2,000"),
    row(". .463 Travel", "9", "9", "9", "-"),
    row("TOTAL COMPTROLLER", "36", "36", "36", "8,000", start=93),
    row("SPECIAL ITEMS", start=69),
    row("A1910 .400 Insurance", "9", "9", "9", "300"),
    row("A1990 .400 Contingent Account", "9", "9", "9", "200"),
    row("TRANSFER OUT TO OTHER FUNDS:", start=93),
    row("Capital Fund", "9", "9", "9", "500", start=93),
    row("TOTAL GENERAL FUND APPROPRIATIONS", "63", "63", "63", "9,000"),
    row("REVENUE"),
    row("A2801 Interfund Revenue - Garage:", "9", "9", "9", "-"),
    row("Highway", "9", "9", "9", "1,500", start=93),
    row("Real Property Tax Levy", "9", "9", "9", "7,000", start=93),
    row("TOTAL GENERAL FUND REVENUES", "27", "27", "27", "8,500"),
    row("Appropriated Fund Balance", "9", "9", "9", "500", start=93),
    row("", "36", "36", "36", "9,000"),
    row("", "", "10", start=300),
]
DISTRICTS = [
    *HEADINGS,
    row("SM00.4540 .400 Contractual", "9", "9", "9", "2,000"),
    row("Total Appropriation", "9", "9", "9", "2,000", start=127),
    row("REVENUE"),
    row("2229 Services", "9", "9", "9", "600", start=104),
    row("Real Property Tax Levy", "9", "9", "9", "1,400", start=122),
    row("Total Revenue", "18", "18", "18", "2,000", start=127),
    row("SM01.4541 4541.400 Contractual", "9", "9", "9", "3,000"),
    row("Total Appropriation", "9", "9", "9", "3,000", start=127),
    row("Real Property Tax Levy", "9", "9", "9", "3,500", start=122),
    row("Appropriated fund balance", "9", "9", "9", "(500)", start=122),
    row("", "18", "18", "18", "3,000"),
]
SUMMARY = [
    row("2027 BUDGET SUMMARY", start=300),
    row("FUND BALANCE Projected", start=145),
    summary_row("01-A GENERAL FUND", "9,000", "1,500", "500", "7,000"),
    row("04-SM AMBULANCE"),
    summary_row("Valhalla District", "2,000", "600", "-", "1,400"),
    summary_row("Pleasantville District", "3,000", "-", "(500)", "3,500"),
    summary_row("TOTAL", "5,000", "600", "(500)", "4,900"),
]


def read(general=GENERAL, districts=DISTRICTS, front=SUMMARY):
    return mount_pleasant.read_pages([front, general, districts], "2027")


def changed(rows, label, amount):
    """The rows with this year's amount changed on the first one that starts with the label."""
    i = next(i for i, r in enumerate(rows) if " ".join(w[2] for w in r).startswith(label))
    return [*rows[:i], [*rows[i][:-1], (*rows[i][-1][:2], amount)], *rows[i + 1:]]


def test_every_line_is_read_and_every_fund_agrees_with_the_summary():
    budget = read()
    assert not budget.problems() and not budget.unread
    found = [(x.side, x.fund, x.function, x.object, x.description, int(x.amount)) for x in budget.lines if x.amount]
    assert ("expense", "A", "1315", "195", "Overtime", 1000) in found
    assert ("expense", "A", "", "", "Capital Fund", 500) in found
    assert ("revenue", "A", "2801", "", "Highway", 1500) in found
    assert ("revenue", "SM00", "2229", "", "Services", 600) in found
    assert ("expense", "SM01", "4541", "400", "Contractual", 3000) in found
    assert ("revenue", "SM01", "", "", "Appropriated fund balance", -500) in found
    assert len(budget.lines) == 17
    assert {x.description: x.group for x in budget.lines if x.group} == {"Capital Fund": "Transfers to other funds", "Real Property Tax Levy": "Property tax"}


def test_a_department_is_named_by_the_heading_above_it_alone():
    assert read().names == {"1315": "COMPTROLLER"}  # not "SPECIAL ITEMS", which has two accounts


def test_a_total_the_book_has_wrong_is_reported_once():
    general = changed(GENERAL, "A1315 .100", "4,700")
    budget = read(general)
    assert budget.problems() == ["page 2: : printed 6,000 does not match the lines above it"]
    gaps = {t.label: int(t.off_by) for t in budget.totals if t.off_by}
    assert gaps == {"TOTAL COMPTROLLER": 300, "TOTAL GENERAL FUND APPROPRIATIONS": 300, "spending of fund A in the summary": 300}


def test_a_second_wrong_total_is_not_hidden_by_the_first():
    general = changed(changed(GENERAL, "A1315 .100", "4,700"), "TOTAL GENERAL FUND APPROPRIATIONS", "9,100")
    assert any("TOTAL GENERAL FUND APPROPRIATIONS" in p for p in read(general).problems())


def test_a_fund_that_differs_from_the_summary_is_a_problem():
    front = changed(SUMMARY, "Pleasantville District", "3,600")
    assert read(front=front).problems() == ["page 1: property tax of fund SM01 in the summary: printed 3,600 does not match the lines above it"]
    assert read(front=SUMMARY[:-3]).problems()  # a fund that the summary does not list


def test_another_years_book_has_no_column_to_read():
    assert not mount_pleasant.read_pages([SUMMARY, GENERAL], "2026").lines
