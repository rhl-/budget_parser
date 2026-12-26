from westchester_budgets.books import village_of_tarrytown as tarrytown
from westchester_budgets.municipal_pdf import Line

EDGES = (260, 330, 400)


def row(label, *amounts, note=""):
    """The label at the left, amounts at the right edges of the columns, and what the book says about the line."""
    x, cells = 20, []
    for t in label.split():
        cells.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 3
    cells += [(edge - 5 * len(t), edge, t) for edge, t in zip(EDGES, amounts) if t is not None]
    return cells + ([(430, 430 + 4 * len(note), note)] if note else [])


def sheet(title, *rows, years=("2021-2022", "2022-2023", "2023-2024")):
    return [row("Village of Tarrytown"), row(title), row("ACCOUNT", *years), *rows]


def heading(name, number):
    return row(name, "ACTUAL", "ADOPTED", "ADOPTED"), row(number, "EXPENDED", "BUDGET", "BUDGET")


CLERK = (*heading("VILLAGE CLERK", "A-1410"), row("101 Personal services", "10", "20", "30,000", note="55%"), row("404 Telephone", "1", None, None),
         row("", None, "5", "500"), row("Total Village Clerk", "11", "25", "30,500"))
BONDS = (*heading("SERIAL BONDS", "A-9710"), row("600"), row("700 Principal", "1", "1", "4,000"), row("Interest", "1", "1", "500"), row("Total Serial Bonds", "2", "2", "4,500"))
REVENUE = (row("General Fund"), row("1001 Real Property Taxes", "1", "1", "34,000"), row("2,412 Rent from Government", "1", "1", "1,000"),
           row("Total General Fund Revenues", "2", "2", "35,000"))


def book(spending=(*CLERK, *BONDS), revenue=REVENUE, total="35,000"):
    return [(5, sheet("EXPENDITURE SUMMARY", row("1410 VILLAGE CLERK", "11", "25", "30,500"), row("Total General Fund", "13", "27", total))),
            (6, sheet("2023 - 2024 Adopted Budget", *spending)), (7, sheet("ESTIMATED REVENUE DETAIL", *revenue))]


def account(x):
    return x.fund, x.function, x.object, x.description, int(x.amount)


def test_the_worksheets_give_the_last_column():
    budget = tarrytown.read_sheets(book(), "2023-24")
    assert budget.problems() == []
    assert [account(x) for x in budget.lines if x.side == "expense"] == [
        ("A", "1410", "101", "Personal services", 30000), ("A", "1410", "404", "Telephone", 500),  # its amount stands lower
        ("A", "9710", "600", "Principal", 4000), ("A", "9710", "700", "Interest", 500)]  # both numbers stand above the names
    assert [account(x) for x in budget.lines if x.side == "revenue"] == [("A", "1001", "", "Real Property Taxes", 34000), ("A", "2412", "", "Rent from Government", 1000)]
    assert budget.names["1410"] == "VILLAGE CLERK"


def test_a_table_or_a_fund_that_does_not_add_up_is_a_problem():
    assert tarrytown.read_sheets(book(total="36,000"), "2023-24").problems()
    assert tarrytown.read_sheets(book((*CLERK[:-1], row("Total Village Clerk", "11", "25", "31,500"), *BONDS)), "2023-24").problems()


def test_the_book_of_another_year_is_not_read():
    assert tarrytown.read_sheets(book(), "2024-25").lines == []


def test_a_line_that_no_total_counts_is_left_out_and_said():
    odd = (REVENUE[0], row("2850 Transfer from Capital", "0", "0", "900"), *REVENUE[1:])
    budget = tarrytown.read_sheets(book(revenue=odd), "2023-24")
    assert budget.problems() == [] and not any(x.function == "2850" for x in budget.lines)
    assert "Transfer from Capital" in budget.remarks[0]


def test_a_change_at_the_adoption_comes_from_the_next_years_book():
    old = (*CLERK[:2], row("101 Personal services", "10", "20", "29,000"), *CLERK[3:])
    later = tarrytown.read_sheets([(n, [[(a, b, t) for a, b, t in r] for r in rows]) for n, rows in book()], "2023-24")
    assert tarrytown.read_sheets(book((*old, *BONDS)), "2023-24").problems()
    budget = tarrytown.read_sheets(book((*old, *BONDS)), "2023-24", later=later)
    assert budget.problems() == [] and [int(x.amount) for x in budget.lines if x.object == "101"] == [30000]
    assert "$30,000 and not $29,000" in budget.remarks[0]


def known():
    names = (("1410", "101", "Personal Services"), ("8320", "101", "Personal Services"), ("8320", "103", "Overtime"), ("9089", "800.1", "LOSAP - TVAC"))
    return tarrytown.Known([Line(1, "A", f, o, n, tarrytown.parse_amount("1"), "", "expense") for f, o, n in names])


def test_a_misread_account_of_a_scan_is_told_by_its_name():
    assert known().account("A", "8320", "108", "Overtime", False) == ("A", "8320", "103")
    assert known().account("A", "8320", "108", "Chemicals", False) is None
    assert known().account("A", "", "4.9089.1.80{", "LOSAP - TVAC", False) == ("A", "9089", "800.1")
    assert known().department("A-83260 EXPENDED") == ("A", "8320")


def online(*rows, year="FY2025"):
    """The rows of the online tool's tables, whose words carry a height too."""
    edges = (300, 370, 440, 510)
    out = [[(20, 40, "Name", 1), (180, 210, "Account", 1), *((e - 30, e, t, 1) for e, t in zip(edges, ("FY2023", "FY2024", year, "FY2024")))]]
    for name, code, *amounts in rows:
        out.append([(20, 20 + 4 * len(name), name, 1), *([(180, 210, code, 1)] if code else []), *((e - 30, e, t, 1) for e, t in zip(edges, amounts))])
    return out


SPENDING = (("PAY", "A.1010.101", "$1", "$2", "$3,000", "5%"), ("POST", "A.1010.450", "$1", "$2", "$500", "5%"), ("Total Expenditures:", "", "$2", "$4", "$3,501", "5%"))
FEES = (("TAXES", "A.1001", "$1", "$2", "$3,000", "5%"), ("Total Revenue Source:", "", "$2", "$4", "$3,500", "5%"))
SUMMARY = [[(e - 40, e, t, 1) for e, t in zip((80, 160, 240, 320, 400, 480), ("Appropriations", "$3,501", "$3,501", "$0", "$0", "$0"))]]


def test_the_online_book_takes_each_account_once_and_finds_the_lines_a_table_leaves_out():
    pages = [(2, SUMMARY), (3, online(*FEES)), (4, online(*SPENDING)), (8, online(("FINES", "A.2610", "$1", "$2", "$500", "5%"), FEES[0]))]
    budget = tarrytown.read_online(pages, "2024-25")
    assert budget.problems() == []
    assert [account(x) for x in budget.lines] == [("A", "1001", "", "TAXES", 3000), ("A", "1010", "101", "PAY", 3000), ("A", "1010", "450", "POST", 500), ("A", "2610", "", "FINES", 500)]
    assert "leaves out 1 lines that come to $500" in budget.remarks[0]


def test_an_account_printed_with_two_amounts_is_a_problem():
    pages = [(2, SUMMARY), (4, online(*SPENDING)), (8, online(("PAY", "A.1010.101", "$1", "$2", "$3,100", "5%")))]
    assert any("also printed as" in p for p in tarrytown.read_online(pages, "2024-25").problems())


def reading(*amounts, total):
    """One table as a program made it out of a scan."""
    rows = (*heading("WATER", "A-8320"), *(row(f"{o} {n}", "1", "1", a) for (o, n), a in zip((("101", "Pay"), ("103", "Overtime"), ("409", "Supplies")), amounts)), row("Total Water", "3", "3", total))
    return tarrytown.read_sheets([(4, sheet("2023 - 2024 Adopted Budget", *rows))], "2023-24")


def test_a_table_misread_in_every_way_is_put_together_from_the_readings():
    one, two, three = reading("8,000", "500", "3,000", total="6,500"), reading("3,000", "500", "8,000", total="6,500"), reading("3,000", "500", "8,000", total="6,500")
    found = tarrytown.many_readings(one, [two, three], one.totals[0])
    assert [int(x.amount) for x in found.lines] == [3000, 500, 3000]
    assert tarrytown.many_readings(two, [three], two.totals[0]) is None


def test_two_choices_that_come_to_the_total_are_no_proof():
    one, two = reading("8,000", "500", "3,000", total="11,500"), reading("3,000", "500", "8,000", total="11,500")
    one.totals[0].matches, one.totals[0].after = False, one.lines[-1]
    assert tarrytown.many_readings(one, [two], one.totals[0]) is None


def test_digits_that_look_alike_can_each_be_right_in_another_reading():
    assert 134832 in tarrytown.mixtures([184832, 134882]) and tarrytown.mixtures([134832, 124832]) == []


def test_one_digit_of_a_scanned_total_is_put_right_by_the_change_beside_it():
    def total(*amounts):
        return tarrytown.by_change(row("Total General Fund", *amounts), tarrytown.parse_amount(amounts[1]))

    assert total("23,000,000", "24,900,000", "1,500,000") == 24500000
    assert total("23,000,000", "24,500,000", "1,500,000") == 24500000
    assert total("23,000,000", "29,900,000", "1,500,000") == 29900000  # two digits are off, so it proves nothing


def test_property_tax_comes_from_the_levy_summary_where_the_revenue_has_none():
    def levy(*amounts):
        edges = (200, 270, 340, 410)
        return (9, [row("Levy Summary"), [*row("General Fund"), *((e - 40, e, a) for e, a in zip(edges, amounts))]])

    revenue = (REVENUE[0], row("1001 Real Property Taxes", "1", "1", "0"), REVENUE[2], row("Total General Fund Revenues", "2", "2", "1,000"))
    def tax(*amounts):
        budget = tarrytown.read_sheets([*book(revenue=revenue), levy(*amounts)], "2023-24")
        return next(int(x.amount) for x in budget.lines if x.function == "1001"), budget.remarks

    amount, remarks = tax("1,000", "0", "35,000", "34,000")
    assert amount == 34000 and "levy summary on page 9" in remarks[0]
    assert tax("900", "0", "35,000", "34,100")[0] == 0  # its other revenue is not what the list comes to


def test_letters_for_a_number_need_the_name_beside_them():
    names = tarrytown.Known([Line(1, "A", "1410", "447", "Training", tarrytown.parse_amount("1"), "", "expense")])
    assert names.account("A", "1410", "AAT", "Training", False) == ("A", "1410", "447")
    assert names.account("A", "1410", "AAT", "Travel", False) is None
    assert names.account("A", "1410", "THE", "Training", False) is None
