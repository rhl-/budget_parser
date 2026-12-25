from westchester_budgets.books import north_salem_central_school_district as north_salem

EDGES = (241, 299, 356, 413, 470, 528)


def words(text, start):
    out = []
    for t in text.split():
        out.append((start, start + 4 * len(t), t))
        start += 4 * len(t) + 2
    return out


def row(label, *figures, start=24, name="", name_at=102):
    return words(label, start) + words(name, name_at) + [(e - 4 * len(t), e, t) for e, t in zip(EDGES, figures) if t]


def heading(*columns):
    return [(x0 + dx, x1 + dx, t) for edge, a, b in columns for dx, x0, x1, t in ((edge, -28, -13, a), (edge, -12, -10, "-"), (edge, -7, 0, b))]


HEADINGS = [
    heading((242, "2024", "25"), (299, "2023", "24"), (470, "2023", "24"), (528, "2022", "23")),
    row("Account", "Proposed", "Budget", "", "", "Projected", "Expenditures", name="Description"),
    row("", "Budget", "", "", "", "Expenditures"),
]
PAGE = [
    *HEADINGS,
    row("A 1310.150-01-0000", "210.00", "", "210.00", "<N/A>", "102.00", name="Assistant Superintendent"),
    words("for Business", 102),
    row("A 1310.404-01-RESV", "50.00", "80.00", "(30.00)", "(37.500%)", "70.00", "65.00", name="Conference 2 Days"),
    words("Workshops", 39) + [(185, 198, "1.00"), (243, 263, "50.00")],
    words("for staff", 102),
    row("1310", "260.00", "80.00", "180.00", "225.000%", "172.00", "65.00", start=39, name="BUSINESS OFFICE *", name_at=87),
    words("AND MORE", 87),
    row("Grand Totals:", "260.00", "80.00", "180.00", "225.000%", "172.00", "65.00", start=142),
]


def lines(budget):
    return [(x.code, x.description, int(x.amount)) for x in budget.lines]


def test_budgets_and_real_spending_are_told_apart():
    got = north_salem.read([[PAGE]], "2024-25")
    assert list(got) == ["2024-25", "2023-24"]
    assert lines(got["2024-25"]) == [("A 1310.150-01-0000", "Assistant Superintendent for Business", 210), ("A 1310.404-01-RESV", "Conference 2 Days", 50)]
    assert lines(got["2023-24"]) == [("A 1310.404-01-RESV", "Conference 2 Days", 80)]  # not the projected 70
    spent = north_salem.actuals([[PAGE]], "2024-25")
    assert list(spent) == ["2022-23"] and spent["2022-23"].total == 65


def test_printed_totals_are_kept_for_checking():
    budget = north_salem.read([[PAGE]], "2024-25")["2024-25"]
    assert budget.names == {"1310": "BUSINESS OFFICE"} and budget.stated == budget.total == 260 and not budget.notes()
    wrong = [r for r in PAGE if r[1][2] != "1310.150-01-0000"]
    assert north_salem.read([[wrong]], "2024-25")["2024-25"].notes()


def test_a_name_that_runs_on_to_the_next_page():
    first = [*HEADINGS, row("A 2855.401-31-0038", "100.00", "90.00", name="Fees - Varsity"), row("04/12/2024 11:00 AM Page 1/2")]
    after = [words("North Salem CSD", 19), *HEADINGS, words("Softball", 102), row("A 2855.402-31-0000", "5.00", "", name="Repairs")]
    assert [x[1] for x in lines(north_salem.read([[first, after]], "2024-25")["2024-25"])] == ["Fees - Varsity Softball", "Repairs"]


def test_a_book_with_two_years_only():
    page = [heading((241, "2016", "17"), (299, "2015", "16")), row("", "Proposed", "Budget"), row("A 1010.450-90-0000", "14.00", "13.00", name="Supplies")]
    assert {y: int(b.total) for y, b in north_salem.read([[page]], "2016-17").items()} == {"2016-17": 14, "2015-16": 13}
    assert north_salem.actuals([[page]], "2016-17") == {}
