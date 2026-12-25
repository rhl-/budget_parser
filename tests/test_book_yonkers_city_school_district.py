from collections import Counter
from decimal import Decimal

from westchester_budgets import books
from westchester_budgets.books import yonkers_city_school_district as yonkers


def words(*cells):
    return [(x1 - 4 * len(t), x1, t) for x1, t in cells]


RIGHT = (484, 536, 588, 640, 692)


def row(label, *amounts, account=""):
    """The label at the left, the account with its name in the middle, amounts at the right; None leaves a cell out."""
    x, cells = 100, []
    for t in label.split():
        x += 4 * len(t) + 3
        cells.append((x, t))
    x = max(x, 260) if account else x
    for t in account.split():
        x += 4 * len(t) + 3
        cells.append((x, t))
    return words(*cells, *((x, t) for x, t in zip(RIGHT, amounts) if t is not None))


HEAD = [row("Consolidated Expense By Activity"),
        words((478, "FY2022-23"), (530, "FY23-24"), (582, "FY23-24"), (634, "FY24.25"), (686, "FY24-25")),
        words((473, "Actuals"), (527, "Adopted"), (581, "Amended"), (632, "Proposed"), (683, "Adopted"))]
BOOK = [
    [*HEAD, row("2110 Teaching - Regular Schools", "70", "80", "80", "90", "100", account="B1300 Instruc. Salary 7 - 12"),
     row("", None, None, None, "5", "-", account="B2520 Materials & Supplies")],
    [*HEAD, row("2110 Teaching - Regular Schools Total", "70", "80", "80", "95", "100"),
     row("2870 Psychological Services", "7", "8", "8", "9", "10", account="B1500 Cert Staff"),
     row("2870 Psychological Services Total", "7", "8", "8", "9", "10"),
     row("Grand Total", "77", "88", "88", "104", "110")]]


def test_lines_get_the_states_codes_and_keep_the_citys_names():
    assert books.reader_for("yonkers-city-school-district") is yonkers
    read = yonkers.read([BOOK], "2024-25")
    now = read["2024-25"]
    assert [(x.function, x.object, x.amount, x.code) for x in now.lines] == [
        ("2110", "130", 100, "2110 B1300"), ("2110", "450", 0, "2110 B2520"), ("2820", "150", 10, "2870 B1500")]
    assert now.lines[0].description == "Instruc. Salary 7 - 12" and now.lines[2].description == "Cert Staff (Psychological Services)"
    assert now.stated == 110 and now.problems(None) == [] and now.notes() == []
    assert read["2023-24"].total == 88
    assert yonkers.actuals([BOOK], "2024-25")["2022-23"].total == 77


def test_a_function_that_misses_its_total_is_reported():
    wrong = [[*BOOK[0]], [*BOOK[1][:3], row("2110 Teaching - Regular Schools Total", "70", "80", "80", "95", "900"), *BOOK[1][4:]]]
    [note] = yonkers.read([wrong], "2024-25")["2024-25"].notes()
    assert "lines add up to 100, printed as 900" in note


def test_the_longest_beginning_of_an_account_decides_its_object():
    assert [yonkers.object_code(a) for a in ("1590", "1600", "1701", "2044", "2307", "2522", "2570", "2590", "2800", "9999")] == [
        "140", "160", "160", "400", "400", "450", "473", "490", "800", ""]


def test_the_reading_that_adds_up_to_the_printed_total_wins():
    seen = lambda *amounts: Counter([Decimal(a) for a in amounts])
    assert yonkers._settle([seen(10), seen(80, 80, 30)], seen(40)) == ([10, 30], 40)
    assert yonkers._settle([seen(10), seen(80, 30)], seen(77)) == ([10, 80], 77)  # nothing fits, so the miss stays


def scanned(label, *amounts):
    x, cells = 10, []
    for t in label.split():
        x += 4 * len(t) + 3
        cells.append((x, t))
    return words(*cells, *((x, t) for x, t in zip((400, 460, 520, 580, 640, 700), amounts) if t is not None))


def test_a_scan_is_read_by_department_with_its_misread_codes_mended():
    def reading(salary, supplies):
        return [[scanned("Consolidated Expense Details"), scanned("Account Description"),
                 scanned(f"0505 - P. S. 5 2417 Arts Education {salary} Non-Instructional Salaries", "1,100", "1,200", "1,300", "1,400", "1,500", "$,600"),
                 scanned("B2520 _Materials Supplies", None, "200", "300", "400", "500", supplies),
                 scanned("0505 - P. S. 5 Total", "1,100", "1,400", "1,600", "1,800", "2,000", "6,200")],
                [scanned("Consolidated Expense By Department"), scanned("Grand Total", "1,100", "1,400", "1,600", "1,800", "2,000", "6,200")]]

    book = yonkers.load_scan([reading("4600", "800"), reading("B1S600", "800"), reading("1600", "600")], "2016-17")
    now = book.budget("2016-17")
    assert [(x.function, x.object, x.amount, x.code) for x in now.lines] == [("2110", "160", 5600, "2117 B1600"), ("2110", "450", 600, "2117 B2520")]
    assert now.lines[0].description == "Non-Instructional Salaries (Arts Education, P. S. 5)"
    assert now.stated == now.total == 6200 and now.notes() == []
    assert book.budget("2015-16").total == 1400


def test_a_cell_that_came_out_blank_is_mended_when_a_department_and_an_account_miss_it_alike():
    column = ("2016-17", "adopted")
    make = lambda amount: yonkers.Row(1, 1, "2830", "1600", "", {column: Decimal(amount)})
    a, blank, other, elsewhere = make(217840), make(0), make(300), make(50)
    departments = [("Cedar", {column: Decimal(217840 + 74786 + 300)}, [a, blank, other])]
    accounts = [("1600", {column: Decimal(217840 + 74786 + 50)}, [a, blank, elsewhere])]
    yonkers._cross(departments, accounts, column)
    assert [x.amounts[column] for x in (a, blank, other)] == [217840, 74786, 300]
