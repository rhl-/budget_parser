from westchester_budgets.books import union_free_school_district_of_the_tarrytowns as tarrytowns

EDGES = (600, 700, 800)


def row(label, *figures, start=90):
    """Words from `start` on, the name of an account always at 200, and the figures at the edges of the columns."""
    out, x = [], start
    for k, t in enumerate(label.split()):
        out.append((x, x + 5 * len(t), t))
        x = 200 if k == 0 and t[0].isdigit() else x + 5 * len(t) + 5
    return out + [(e - 5 * len(t), e, t) for e, t in zip(EDGES, figures) if t is not None]


HEADING = [row("", None, "2025-2026"), row("", "2026-2027"), row("ADMINISTRATION Budget Budget Change", start=150)]
PAGE = [
    *HEADING,
    row("1010-400-00-0000 Contracts", "370", "360", "10"),
    row("1010-450-07-FLEX Supplies for Grade 1", "20", "-", "20"),
    row("1010-490-00-0000 Clerical, hourly,", "270", "280", "(10)"),
    row("extras", start=200),
    row("Subtotal", "660", "640", "20", start=500),
    row("2259-407-00-0000 Travel", "80", None, "80"),
]


def lines(*pages, year="2026-27"):
    return {y: [(x.function, x.object, x.description, int(x.amount)) for x in b.lines] for y, b in tarrytowns.read([pages], year).items()}


def test_two_budgets_and_the_change():
    got = lines(PAGE)
    assert got["2026-27"] == [("1010", "400", "Contracts", 370), ("1010", "450", "Supplies for Grade 1", 20),
                              ("1010", "490", "Clerical, hourly, extras", 270), ("2259", "407", "Travel", 80)]
    assert [x[3] for x in got["2025-26"]] == [360, 0, 280]  # the last account has no amount there


def test_a_function_in_two_parts_of_the_budget_counts_twice():
    rows = [row("1420 Legal", "5", "4", "1"), row("Total Administration", "5", "4", "1"), row("1420 Legal", "7", "6", "1"), row("2110 Teaching", "9", "8", "1")]
    assert lines([*HEADING, *rows])["2026-27"] == [("1420", "", "Legal", 5), ("1420", "", "Legal", 7), ("2110", "", "Teaching", 9)]


def test_other_years_and_other_tables_are_left_alone():
    assert lines(PAGE, year="2024-25") == {}
    assert lines([*HEADING, row("1010 Board of Education", "1", "2", "(1)")]) == {}  # one row is no table
