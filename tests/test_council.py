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
