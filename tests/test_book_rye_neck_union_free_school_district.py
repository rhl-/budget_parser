from westchester_budgets.books.rye_neck_union_free_school_district import actuals, read, read_book

HEADINGS = [
    [(348, 395, "BUDGET"), (427, 479, "Proposed")],
    [(22, 37, "APC"), (39, 58, "Code"), (102, 167, "Expenditure"), (324, 339, "FY"), (342, 395, "2021-2022"), (408, 422, "FY"), (425, 479, "2022-2023"), (521, 552, "Notes")]]


def _row(code, name, *amounts, note=None):
    """A row of the table with two years; the code stands left of the names, and a note right of the amounts."""
    words = [(22 + 40 * i, 50 + 40 * i, w) for i, w in enumerate(code.split())] + ([(102, 200, name)] if name else [])
    words += [(x - 40, x, a) for x, a in zip((393, 477), amounts) if a is not None]
    return words + ([(483, 560, note)] if note else [])


def _lines(*rows):
    book = read_book([HEADINGS + list(rows)])
    return [(x.code, x.function, x.object, x.description, *map(int, x.amounts.values())) for x in book.lines], book


END = _row("GRAND TOTAL:", "", "$300", "$400")


def test_totals_without_a_name_are_not_lines_and_notes_are_left_out():
    lines, book = _lines(
        _row("TEACHING", ""), _row("", "High School"),
        _row("2110 150", "Salaries", "$100", "$150", note="$5 more"), _row("2110 200", "Books", "$200", "$250"), _row("", "", "$300", "$400"), END)
    assert lines == [("2110 150", "2110", "150", "High School: Salaries", 100, 150), ("2110 200", "2110", "200", "High School: Books", 200, 250)]
    assert book.off == []


def test_a_total_that_adds_up_nothing_is_a_line_of_the_functions_around_it():
    lines, _ = _lines(
        _row("SPECIAL SERVICES", ""), _row("", "SUBTOTAL: BOCES PLACEMENTS", "$70", "$90"), _row("2250 400", "Therapy", "$30", "$10"),
        _row("", "SUBTOTAL: THERAPY", "$30", "$10"), _row("", "SUBTOTAL: PRIVATE PLACEMENTS", "$200", "$300"),
        _row("*estimates", ""), _row("GRAND TOTAL: SPECIAL", "", "$300", "$400"), END)
    assert lines == [("", "2250", "490", "BOCES PLACEMENTS", 70, 90), ("2250 400", "2250", "400", "Therapy", 30, 10),
                     ("", "2250", "", "PRIVATE PLACEMENTS", 200, 300)]


def test_a_total_that_does_not_add_up_is_reported_and_not_read_as_a_line():
    lines, book = _lines(_row("2110 150", "Salaries", "$100", "$150"), _row("2110 200", "Books", "$200", "$250"), _row("", "SUBTOTAL: X", "$300", "$999"), END)
    assert len(lines) == 2
    [(total, missing)] = book.off
    assert total.description == "X" and missing == {1: 599}


def test_principal_and_interest_that_repeat_the_debt_service():
    debt, principal = _row("9711 600/700", "Debt Service", "$300", "$400"), _row("9711 600", "Principal", "$200", "$250")
    lines, _ = _lines(debt, principal, _row("9711 700", "Interest", "$100", "$150"), END)
    assert [x[2] for x in lines] == ["600", "700"]
    lines, _ = _lines(debt, principal, _row("9711 700", "Interest", "$20", "$150"), END)  # last year's do not add up to it
    assert lines == [("9711 600/700", "9711", "", "Debt Service", 300, 400)]


def test_codes_and_names_on_other_rows_than_the_amounts():
    lines, _ = _lines(
        _row("1620 421", "Oil"), _row("", "All schools,", "$100", "$100"),
        _row("", "BOCES Admin.", "$100", "$100"), _row("1981 490", ""),
        _row("", "Medical"), _row("", "(with new staff"), _row("9060 800", "positions)", "$50", "$100"),
        _row("9901.95", "Transfer$50", None, "$100Late"), END)
    assert lines[0] == ("1620 421", "1620", "421", "Oil: All schools", 100, 100)
    assert lines[1] == ("1981 490", "1981", "490", "BOCES Admin.", 100, 100)
    assert lines[2] == ("9060 800", "9060", "800", "Medical", 50, 100)
    assert lines[3][:3] == ("9901.95", "9901", "950")


def test_words_printed_against_an_amount():
    row = [(22, 41, "2630"), (68, 82, "150"), (102, 393, "Director$300"), (442, 520, "$400New")]
    assert _lines(row, END)[0] == [("2630 150", "2630", "150", "Director", 300, 400)]


def test_actual_spending_and_budgets_of_the_same_year():
    names = ("ACTUAL", "2023-2024"), ("BUDGET", "2024-2025"), ("ACTUAL", "2024-2025"), ("ESTIMATED", "2025-2026"), ("BUDGET", "2026-2027")
    edges = (270, 312, 352, 454, 501)
    page = [[(x - 30, x, kind) for x, (kind, _) in zip(edges, names)], [(122, 149, "Expenditure")] + [(x - 34, x, year) for x, (_, year) in zip(edges, names)]]
    page.append([(31, 43, "2110"), (95, 104, "150"), (122, 142, "Salaries")] + [(x - 20, x - 2, f"${i}00") for i, x in enumerate(edges, 1)])
    page.append([(31, 53, "GRAND"), (54, 77, "TOTAL:")] + [(x - 20, x - 2, f"${i}00") for i, x in enumerate(edges, 1)])
    assert {y: int(b.total) for y, b in read([[page]], "2026-27").items()} == {"2024-25": 200, "2026-27": 500}
    assert {y: int(b.total) for y, b in actuals([[page]], "2026-27").items()} == {"2023-24": 100, "2024-25": 300}


def test_a_deck_without_the_table():
    assert read([[[[(10, 60, "Expenditure"), (70, 90, "Total")]]]], "2025-26") == {}
