from westchester_budgets.books import tuckahoe_union_free_school_district as tuckahoe

EDGES = (386, 456, 526, 568, 660, 736, 779, 853, 937)


def words(text, start=62):
    out = []
    for t in text.split():
        out.append((start, start + 4 * len(t), t))
        start += 4 * len(t) + 2
    return out


def row(name, *figures):
    """Figures from left to right, with None for an empty cell."""
    return words(name) + [(e - 4 * len(t), e, t) for e, t in zip(EDGES, figures) if t]


def line(name, *amounts):
    """The amounts of the five columns; staff and changes are left empty."""
    a, b, c, d, e = amounts
    return row(name, a, b, c, None, d, e, None, "0", "0.00%")


HEADING = [(341, 374, "Actual"), (411, 444, "Actual"), (475, 519, "Adopted"), (545, 569, "Staff"), (599, 649, "Projected"), (678, 729, "Proposed"),
           (753, 778, "Staff"), (809, 854, "Increase"), (857, 860, "/"), (863, 919, "(Decrease)")]
SPENDING = [
    HEADING,
    words("CHIEF SCHOOL ADMINISTRATOR"),
    words("over 1,200 students in 2 schools"),
    row("Salary: Certified", "100", "110", "120", "1.00", "121", "130", "1.00", "10", "8.33%"),
    line("Contractual", "1", None, "3", "4", "5"),
    row("Sub-total:", "101", "110", "123", "1.00", "125", "135", "1.00", "12", "9.76%"),
    row("TOTAL - GENERAL SUPPORT", "101", "110", "123", "1.00", "125", "135", "1.00", "12", "9.76%"),
    words("OPERATIONS"),
    line("Salary: Overtime", "10", "10", "10", "10", "10"),
    line("BOCES Services*", "20", "20", "20", "20", "20"),
    line("Sub-total:", "30", "30", "30", "30", "30"),
    words("DEBT SERVICE"),
    line("Construction Bond Principal", "50", "50", "50", "50", "50"),
    line("Construction Bond Interest", "5", "5", "5", "5", "5"),
    line("Energy Contract Principal", "7", "7", "7", "7", "0"),
    line("Energy Contract Interest", "1", "1", "1", "1", "0"),
    line("Note Interest", "9", "9", "9", "9", "9"),
    line("TOTAL - DEBT SERVICE", "72", "72", "72", "72", "64"),
    line("GRAND TOTAL EXPENDITURES", "203", "212", "225", "227", "229"),
    line("Total - Central Administration", "101", "110", "123", "125", "135"),
]
CODES = [words(t) for t in ("1240....Chief School Administrator $135 $135", "1620....Operation of Plant $12 $12", "1621....Maintenance of Plant $18 $18",
                            "9711....Debt Service-Construction $55 $55", "9760....Debt Service- Note $9 $9", "9789....Debt Service-Energy Contract $0 $0")]


def lines(budget):
    return [(x.function, x.object, x.description, int(x.amount)) for x in budget.lines]


def test_lines_get_the_codes_whose_amounts_they_add_up_to():
    got = tuckahoe.read([[SPENDING, CODES]], "2024-25")
    assert lines(got["2024-25"]) == [
        ("1240", "", "Salary: Certified", 130), ("1240", "", "Contractual", 5),
        ("1620+1621", "", "Salary: Overtime", 10), ("1620+1621", "490", "BOCES Services", 20),
        ("9711", "", "Construction Bond Principal", 50), ("9711", "", "Construction Bond Interest", 5),
        ("9789", "", "Energy Contract Principal", 0), ("9789", "", "Energy Contract Interest", 0), ("9760", "", "Note Interest", 9)]
    assert got["2024-25"].names["1620+1621"] == "Operation of Plant and Maintenance of Plant"
    assert {year: (b.total, b.stated) for year, b in got.items()} == {"2024-25": (229, 229), "2023-24": (225, 225)}


def test_real_spending_is_not_what_was_projected():
    got = tuckahoe.actuals([[SPENDING, CODES]], "2024-25")
    assert {year: b.total for year, b in got.items()} == {"2021-22": 203, "2022-23": 212}
    assert [x.description for x in got["2022-23"].lines][:2] == ["Salary: Certified", "Salary: Overtime"]  # an empty cell is no line


def test_a_total_without_codes_is_not_read():
    assert tuckahoe.read([[SPENDING, CODES[1:]]], "2024-25") == {"2024-25": tuckahoe.SchoolBudget("2024-25", stated=229), "2023-24": tuckahoe.SchoolBudget("2023-24", stated=225)}


def test_a_book_without_the_tables_is_left_to_the_shared_readers():
    assert tuckahoe.read([[[words("Budget Review")]]], "2024-25") == {}
