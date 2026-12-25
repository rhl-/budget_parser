from decimal import Decimal

from westchester_budgets.books import city_of_new_rochelle as reader
from westchester_budgets.municipal_pdf import read_department_pages

EDGES = (300, 400, 500)


def row(label, *figures):
    """A printed row, with its figures right-aligned under the three columns."""
    words, x = [], 20
    for word in label.split():
        words.append((x, x + 5 * len(word), word))
        x += 5 * len(word) + 3
    return words + [(edge - 5 * len(t), edge, t) for edge, t in zip(EDGES, figures)]


def page(title, *rows, last="ADOPTED", year="2016"):
    return [row("CITY OF NEW ROCHELLE"), row(f"{year} BUDGET - {title}"), row("", "2014", "2015", year), row("", "ACTUALS", "PROJECTED", last), *rows]


SPENDING = page(
    "APPROPRIATIONS - GENERAL FUND", row("003"), row("CC - CITY COUNCIL"), row("CC 110 SALARIES", "1", "2", "30"), row("1 PERSONAL SERVICES", "1", "2", "30"),
    row("CC 462.17 CODES", "0", "0", "5"), row("CC850 WORKERS COMPENSATION", "0", "0", "7"), row("4 CONTRACTUAL EXPENSES", "0", "0", "12"),
    row("Total 003", "1", "2", "42"))
REVENUE = page("REVENUES - GENERAL FUND", row("7878 S-TATE AID"), row("S01 PER CAPITA", "9", "9", "42"), row("TOTAL REVENUES -"), row("GENERAL FUND", "9", "9", "42"))


def old(*pages):
    return reader._read_old(list(pages), "2016")


def test_older_books_are_read_by_department_and_source():
    budget = old(REVENUE, SPENDING)
    assert budget.problems() == []
    assert [(x.side, x.function, x.object, x.description, x.amount, x.group) for x in budget.lines] == [
        ("revenue", "", "S01", "PER CAPITA", 42, "State aid"), ("expense", "003", "110", "SALARIES", 30, ""),
        ("expense", "003", "462.17", "CODES", 5, ""), ("expense", "003", "850", "WORKERS COMPENSATION", 7, "")]
    reader._with_state_codes(budget)
    assert budget.names["1010"] == "CITY COUNCIL" and {x.function for x in budget.lines if x.side == "expense"} == {"1010"}


def test_a_total_that_its_lines_do_not_add_up_to_is_a_problem():
    wrong = [row("Total 003", "1", "2", "43") if r[0][2] == "Total" else r for r in SPENDING]
    assert len(old(wrong).problems()) == 1


def test_a_department_printed_twice_counts_once():
    budget = old(SPENDING, SPENDING)
    assert budget.problems() == [] and sum(x.amount for x in budget.lines) == 42 and len(budget.repeated) == 1


def test_a_code_that_runs_into_the_name_is_taken_apart():
    budget = old(page("APPROPRIATIONS - GENERAL FUND", row("051 PD - POLICE"), row("PD 148.3OVERTIME", "0", "0", "4"), row("PD 220.1E7QUIPMENT", "0", "0", "6"), row("Total 051", "0", "0", "10")))
    assert [(x.object, x.description) for x in budget.lines] == [("148.3", "OVERTIME"), ("220.17", "EQUIPMENT")]


def test_a_page_headed_with_another_word_is_read_and_reported():
    rows, word = reader._relabel(page("APPROPRIATIONS - HOME PROGRAM FUND", last="RECOMMEND"), "2016")
    assert word == "RECOMMEND" and reader._adopted(rows, "2016")
    assert reader._relabel(SPENDING, "2016") == (SPENDING, "")


def test_letters_printed_four_times_are_read_once():
    class Page:
        def get_text(self, kind):
            chars = [{"c": c, "origin": (x + d, 50 + d), "bbox": (x + d, 40, x + d + 5, 52)} for d in (0, .24, .48, .72 - .24) for c, x in zip("AAB7", (10, 15, 20, 60))]
            return {"blocks": [{"lines": [{"spans": [{"chars": chars}]}]}]}

    assert [[w[2] for w in r] for r in reader._once(Page())] == [["AAB", "7"]]
    assert [w[2] for w in reader._apart(0, 90, "410006006")] == ["41000", "6006"]


def marina(total="50"):
    """A later book: the marina's spending, and its revenue with the department on every line."""
    return [page("APPROPRIATIONS - MARINA FUND", row("7989 - MARINA"), row("41000 SUPPLIES", "1", "1", "50"), row("4 CONTRACTUAL EXPENSES", "1", "1", "50"), year="2022"),
            page("REVENUES - MARINA FUND", row("7989EN - 2410 DOCK RENT", "1", "1", "20"), row("7989EN - 2411 WINTER STORAGE", "1", "1", "30"),
                 row("TOTAL REVENUES", "1", "1", total), year="2022")]


def with_revenue(pages):
    budget = read_department_pages(None, "2022", pages)
    reader._with_own_revenue(budget, pages)
    return [(x.function, x.object, x.amount) for x in budget.lines if x.side == "revenue"]


def test_revenue_of_a_fund_is_added_only_where_its_total_proves_it():
    assert with_revenue(marina()) == [("7989EN", "2410", Decimal(20)), ("7989EN", "2411", Decimal(30))]
    assert with_revenue(marina("60")) == []


def test_the_year_is_the_one_most_pages_carry():
    pages = [*marina(), page("APPROPRIATIONS - MARINA FUND", year="2023")]
    assert read_department_pages(None, "2022", pages).year == "2022"
