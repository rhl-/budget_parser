from westchester_budgets.books import mount_pleasant_central_school_district as mount_pleasant

EDGES = (340, 480, 590, 700)


def row(label, *figures, start=10):
    out, x = [], start
    for t in label.split():
        out.append((x, x + 5 * len(t), t))
        x += 5 * len(t) + 5
    return out + [(e - 5 * len(t), e, t) for e, t in zip(EDGES, figures)]


TITLE = row("Expenditure Assumptions (as of March 19, 2025)", start=80)
YEARS = row("", "2024-2025", "2025-2026")
TEACHING = [
    TITLE, YEARS, row("Instruction", "Adopted", "Proposed", start=60),
    row("Curriculum", "$80", "$90", "$10", "12.5%"),
    row("Development"),
    row("Health", "20", "30", "10", "50.0%"),
    row("Contractual Services -"),
    row("", "45", "-", "(45)", "-100.0%"),
    row("Special Schools"),
    row("Athletics", "5", "6", "1", "20.0%"),
    row("TOTAL"),
    row("", "150", "126", "(24)", "-16.0%"),
    row("INSTRUCTION"),
]
BUSING = [TITLE, YEARS, row("District", "7", "8", "1", "14.3%"), row("TOTAL TRANSPORTATION", "7", "8", "1", "14.3%")]
SUMMARY = [
    row("2025-2026 Budget Summary", start=80), row("", "2025-2026", "2024-2025"),
    row("General Support", "50", "40", "10", "25.0%"), row("Instruction", "126", "150", "(24)", "-16.0%"),
    row("Transportation", "8", "7", "1", "14.3%"), row("Undistributed", "3", "2", "1", "50.0%"), row("TOTAL BUDGET", "187", "199", "(12)", "-6.0%"),
]
REVENUE = [row("Revenue Assumptions (as of March 19, 2025)"), YEARS, row("Health", "1", "2", "1", "100%")]


def lines(*pages, year="2025-26"):
    return {y: [(x.function, x.description, int(x.amount)) for x in b.lines] for y, b in mount_pleasant.read([pages], year).items()}


def test_functions_and_the_areas_without_any():
    got = lines(REVENUE, TEACHING, BUSING, SUMMARY)
    assert got["2025-26"] == [("2010", "Curriculum Development", 90), ("2815", "Health", 30), ("2330", "Contractual Services - Special Schools", 0),
                              ("2855", "Athletics", 6), ("5510", "District", 8), ("1000", "General Support", 50), ("9900", "Undistributed", 3)]
    assert [x[2] for x in got["2024-25"]] == [80, 20, 45, 5, 7, 40, 2]  # the summary prints the years the other way round


def test_an_area_without_its_slide_stays_one_line():
    assert ("5000", "Transportation", 8) in lines(TEACHING, SUMMARY)["2025-26"]


def test_other_years_and_half_a_presentation_are_left_alone():
    assert lines(TEACHING, SUMMARY, year="2026-27") == {}
    assert lines(TEACHING) == {}
    assert lines(SUMMARY) == {}
