from westchester_budgets.books import village_of_pelham as pelham

EDGES = (240, 310, 380, 450, 520)
ONLINE = (300, 370, 450, 540)


def row(label, *amounts, edges=EDGES):
    """The label at the left and amounts at the right edges of the columns; None leaves a cell out."""
    x, cells = 20, []
    for t in label.split():
        if edges is ONLINE and t.startswith("A."):
            x = 180  # these books have a column for the account
        cells.append((x, x + 4 * len(t), t))
        x += 4 * len(t) + 3
    return cells + [(edge - 4 * len(t), edge, t) for edge, t in zip(edges, amounts) if t is not None]


def report(*rows, adopted="2022"):
    return [row("Account Table: A"), row("", "2019", "2020", "2021", "2022", adopted), row("", None, None, None, "TENTATIVE", "ADOPTED"),
            row("Account Description", "Actual", "Actual", "Budget", "Stage", "Stage"), *rows]


INCOME = (row("Item 1001 REAL PROPERTY TAXES"), row("A.1001 REAL PROPERTY TAXES"), row("", "1.00", "2.00", "3.00", "90.00", "80.00"),
          row("Total Group"), row("", "1.00", "2.00", "3.00", "90.00", "80.00"), row("Total Type R"), row("Revenue"), row("", "1.00", "2.00", "3.00", "90.00", "80.00"))
MAYOR = (row("Total Item 1210"), row("MAYOR", "1.00", "2.00", "3.00", "90.00", "80.00"), row("Total Type E"), row("Expense"), row("", "1.00", "2.00", "3.00", "90.00", "80.00"),
         row("Grand Total", "0.00", "0.00", "0.00", "0.00", "0.00"), row("", None, "12"))


def spending(pay="50.00"):
    # The first account goes on overleaf. A line that it is made of has amounts in the last columns only.
    return [(12, report(*INCOME, row("Group 1 PERSONNEL SERVICES"), row("A.1210.101 MAYOR.PERSONNEL SERVICES"), row("", None, "11"))),
            (13, report(row("A.1210.101 MAYOR.PERSONNEL SERVICES"), row("1 MAYOR", None, None, None, "60.00", "50.00"), row("", "1.00", "2.00", "3.00", "60.00", pay),
                        row("A.1210.440.1 MAYOR.SUPPLIES"), row("", "0.00", "0.00", "0.00", "30.00", "30.00"), row("", None, "12"))),
            (14, report(row("A.1210.440.1 MAYOR.SUPPLIES"), *MAYOR))]


def test_the_report_gives_the_adopted_column_and_the_sides():
    budget = pelham.read_report(spending(), "2021-22")
    assert budget.problems() == [] and budget.skipped == []
    assert [(x.side, x.function, x.object, x.description, int(x.amount)) for x in budget.lines] == [
        ("revenue", "1001", "", "REAL PROPERTY TAXES", 80), ("expense", "1210", "101", "PERSONNEL SERVICES", 50), ("expense", "1210", "440.1", "SUPPLIES", 30)]
    assert budget.names["1210"] == "MAYOR"


def test_an_amount_of_the_report_that_does_not_add_up_is_a_problem():
    assert pelham.read_report(spending("51.00"), "2021-22").problems()


def test_the_report_of_another_year_is_not_read():
    budget = pelham.read_report(spending(), "2020-21")
    assert budget.lines == [] and budget.skipped == [12, 13, 14]


def words(*rows):
    """Words as a page gives them, from (height, label, amounts)."""
    return [(x0, y, x1, y + 8, text) for y, label, *amounts in rows for x0, x1, text in row(label, *amounts, edges=ONLINE)]


def table(*rows, heading="FY2024"):
    return words((30, "Name Account ID", "FY2023", "FY2023", heading, "FY2023"), (40, "", "Adopted", "Actual", "Budgeted", "vs."), (50, "", None, None, None, "Change)"), *rows)


def online(fee="$30", total="100"):
    return [(n, pelham.online_rows(page)) for n, page in enumerate((
        table((70, "Revenue Source"), (85, "Real Property Taxes"), (100, "TAXES A.1001", "$1", "$2", "$70", "0%"), (115, "COUNTY TAX"), (120, "A.1170.1", "$1", None, "$30", "0%"), (125, "SHARE"),
              (140, "Total Revenue Source:", "$2", "$2", "$100", "0%"), (155, "", None, "$100", "$5")),
        table((70, "Expenditures"), (85, "Mayor")),  # the table starts on the last lines of a page
        table((70, "MAYOR.PAY A.1210.101", "$1", "$2", "$70", "0%"), (85, "MAYOR.TRAVEL A.1210.440", "$1", "$2", "$30", "0%"),
              (100, "Total Mayor:", "$2", "$4", "$100", "0%"), (115, "Total Expenditures:", "$2", "$4", "$100", "0%")),
        table((70, "Expense Objects"), (85, "MAYOR.TRAVEL A.1210.440", "$1", "$2", fee, "0%"), (100, "Total Expense Objects:", "$1", "$2", fee, "0%")),
        words((30, "Calculation of Village Tax Rate"), (50, "", None, "2022-23", "2023-24"), (62, "", None, "ADOPTED", "ADOPTED"),
              (74, "Total Appropriations", None, "90", total), (86, "Total Revenues & Surplus", None, "90", total)),
    ), 1)]


def test_an_online_book_counts_each_account_once():
    budget = pelham.read_online(online(), "2023-24")
    assert budget.problems() == []
    assert [(x.side, x.function, x.object, x.description, int(x.amount)) for x in budget.lines] == [
        ("revenue", "1001", "", "TAXES", 70), ("revenue", "1170", "1", "COUNTY TAX SHARE", 30),
        ("expense", "1210", "101", "PAY", 70), ("expense", "1210", "440", "TRAVEL", 30)]
    assert budget.names == {"1210": "MAYOR"}


def test_an_online_book_must_agree_with_itself_and_with_its_stated_total():
    assert any("also printed as 30" in p for p in pelham.read_online(online(fee="$31"), "2023-24").problems())
    assert len(pelham.read_online(online(total="101"), "2023-24").problems()) == 2


def test_an_online_column_must_name_the_year():
    budget = pelham.read_online(online(), "2024-25")
    assert budget.lines == [] and budget.skipped == [1, 3, 4]


def test_a_heading_printed_twice_is_read_once():
    [cells] = pelham.online_rows([(10, 50, 40, 58, "Adopted"), (10, 50.5, 40, 58.5, "Adopted"), (45, 50, 60, 58, "Budget")])
    assert [w[2] for w in cells] == ["Adopted", "Budget"]


def test_a_misread_account_or_amount_of_a_scan_is_mended():
    assert pelham.mended(row("A.1230,101 PAY"))[0][2] == "A.1230.101"
    assert pelham.mended(row("i 4.9030.935 PAY"))[0][2] == "A.9030.935"
    assert [w[2] for w in pelham.mended(row("", "§,000.00", "($69,838.00)", "3,455,810,00"))] == ["5,000.00", "($69,838.00)", "3,455,810.00"]


def test_an_account_whose_start_is_lost_belongs_to_the_department_beside_it():
    rows = pelham.restored([row("A.8170.103 PAY"), row("i 70,120 STREET CLEANING"), row("70,120 GRATUITY", "1.00")])
    assert [r[0][2] for r in rows] == ["A.8170.103", "A.8170.120", "70,120"]


def test_readings_of_a_page_vote_on_every_word():
    good = [row("A.1210.101 PAY"), row("", "1.00", "15.00")]
    bad = [[(5, 12, "oS"), *row("A.1210.101 PAY")], row("", "1.00", "45.00")]
    assert pelham.voted([bad, good, [row("dirt"), *good]]) == good


def test_a_digit_known_to_be_misread_is_put_right_where_that_explains_a_total():
    def scan(pay, travel="30.00", total="80.00"):
        pages = [(1, report(*INCOME, row("A.1210.101 MAYOR.PAY"), row("", "1.00", "2.00", "3.00", "50.00", pay), row("A.1240.440 MAYOR.TRAVEL"), row("", "1.00", "2.00", "3.00", "30.00", travel),
                            row("Totat Item 1210"), row("MAYOR", "1.00", "2.00", "3.00", "80.00", total), row("Total Type E", "1.00", "2.00", "3.00", "80.00", "80.00")))]
        return pelham.read_report(pages, "2021-22", pelham.NEAR_SCAN)

    assert scan("50.00").problems() == [] and {x.function for x in scan("50.00").lines[1:]} == {"1210"}
    assert scan("50.00", total="60.00").totals[-2].amount == 80  # an 8 read as a 6
    assert scan("52.00").problems()  # nothing known makes a 0 look like a 2
