import pymupdf

from westchester_budgets import council


def short(text, starts="2020-01-01", ends="2028-12-31"):
    rows, problem = council.raises([(4, council.tidy(text))], starts, ends)
    return [(r["effective"], r["raise_percent"]) for r in rows], problem


def test_a_list_of_salary_increases():
    text = "Increased Salaries as follows: Effective 1/1/21, increase annual salaries by 1.75% Effective 1/1/22, increase annual salaries by 2.0%, 2) Longevity"
    assert short(text) == ([("2021-01-01", 1.75), ("2022-01-01", 2.0)], "")


def test_steps_of_the_schedule_with_a_scanned_date():
    text = "Effective July 1,2021, each step on the relevant salary schedule will be increased by 2.25%. Effective July I, 2022, each step on both salary schedules will be increased by an additional 2.5%."
    assert short(text)[0] == [("2021-07-01", 2.25), ("2022-07-01", 2.5)]


def test_percent_signs_garbled_by_scanning():
    text = "Effective January 1, 2020, a 3o/o wage increase. Effective January 1, 2021, a loA wage increase. Effective January 1, 2022, a 4oA wage increase. Effective January 1, 2023, a 1 .75% wage increase."
    assert short(text)[0] == [("2020-01-01", 3.0), ("2021-01-01", 1.0), ("2022-01-01", 4.0), ("2023-01-01", 1.75)]


def test_raises_above_a_pay_table():
    assert short("(1.75%) (2.0%) 1/1/20 1/1/21 Police Sergeant $123,634 $125,798")[0] == [("2020-01-01", 1.75), ("2021-01-01", 2.0)]


def test_other_increases_and_other_years_are_left_out():
    text = ("Effective July 1, 2024, the contribution will be increased by $25. Effective January 1, 2024, the longevity on the salary schedule rises 3%. "
            "Effective January 1, 2019, a 2% wage increase.")
    assert short(text) == ([], "no raises found in the wording")


def test_two_raises_for_one_date_are_not_guessed_at():
    assert short("Effective 1/1/24, a 2% wage increase. Effective 1/1/24, a 3% wage increase.")[0] == []


def test_a_sentence_that_runs_on_to_the_next_page():
    pages = [(1, "Effective June 1, 2021, each step on the 2020-2021 salary schedule will be increased by 2.5%. Effective June 1, 2022, each step on the"),
             (2, "6/9/21 2 2021-2022 salary schedule will be increased by an additional 2.25%.")]
    rows, _ = council.raises(pages, "2020-06-01", "2024-05-31")
    assert [(r["effective"], r["raise_percent"], r["page"]) for r in rows] == [("2021-06-01", 2.5, 1), ("2022-06-01", 2.25, 2)]


def test_raises_given_before_their_dates():
    text = "a. Starting salary increase of 9% effective June 1, 2021 b. Salary increase of 2.65 % effective June 1, 2021 c. Salary increase of 2.9% effective June 1, 2022"
    assert short(text)[0] == [("2021-06-01", 2.65), ("2022-06-01", 2.9)]
    assert short("three percent (3%) salary increases effective June 1, 2021, June 1, 2022 and June 1, 2023")[0] == [
        ("2021-06-01", 3.0), ("2022-06-01", 3.0), ("2023-06-01", 3.0)]


def test_raises_listed_in_minutes():
    text = "• Effective January 1, 2025 salary increase of 2.75%. • Effective January 1, 2026 salary increase of 3.0%. • Increase longevity"
    assert short(text)[0] == [("2025-01-01", 2.75), ("2026-01-01", 3.0)]


def test_fiscal_years_start_when_the_deal_does():
    text = "Contractual increase as follows: 2020/2021 0% 2021/2022 2% The total retro per year"
    assert short(text, "2020-06-01", "2022-05-31")[0] == [("2020-06-01", 0.0), ("2021-06-01", 2.0)]


LISTING = """
<div class="listing listingCollapse" id="cat3"><h2 onclick="x()">Village Board of Trustees</h2>
<a href="/AgendaCenter/ViewFile/Agenda/_03042025-717">Agenda</a><a href="/AgendaCenter/ViewFile/Agenda/_03042025-717?packet=true">Packet</a>
<a href="/AgendaCenter/ViewFile/Minutes/_02182025-712">Minutes</a></div>
<div class="listing listingCollapse" id="cat4"><h2>Planning Board</h2><a href="/AgendaCenter/ViewFile/Agenda/_03052025-718">Agenda</a></div>
"""


def test_only_the_governing_boards_records_are_listed():
    assert [(d["date"], d["kind"], d["url"]) for d in council.documents(LISTING, "https://www.example.gov/")] == [
        ("2025-02-18", "minutes", "https://www.example.gov/AgendaCenter/ViewFile/Minutes/_02182025-712"),
        ("2025-03-04", "agenda", "https://www.example.gov/AgendaCenter/ViewFile/Agenda/_03042025-717?packet=true")]


def test_linked_records_are_picked_by_board_and_year():
    page = """<a href="minutes/22-08-02.pdf">August 2</a><a href="/May 6, 2025 Town Board Minutes.pdf?t=2025">May</a>
              <a href="/2025-01-02 Planning Board.pdf">x</a><a href="/2018-01-02 Town Board.pdf">x</a>"""
    assert [d["url"] for d in council.linked(page, "https://www.example.gov/a/", "town board", 2019)] == [
        "https://www.example.gov/May%206,%202025%20Town%20Board%20Minutes.pdf?t=2025"]
    assert [d["date"] for d in council.linked(page, "https://www.example.gov/a/", r"minutes/\d", 2019)] == ["2022"]


def test_mentions_find_settled_deals_and_skip_standard_clauses():
    pdf = pymupdf.open()
    for text in ("RESOLVED, that the Board ratifies the Memorandum of Agreement with the CSEA.\nEffective June 1, 2024, a 3% wage increase.",
                 "each employment agency, labor union, or representative of workers\nwith which it has a collective bargaining agreement, approved"):
        pdf.new_page().insert_text((50, 72), text + "\n" + "word " * 12, fontsize=9)
    assert [(m["page"], m["raises"]) for m in council.mentions(pdf.tobytes())] == [(1, "2024-06-01 3.0%")]
