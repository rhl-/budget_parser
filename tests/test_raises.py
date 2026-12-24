from westchester_budgets import raises


def short(*texts):
    rows, problem = raises.raises(list(texts))
    return [(r["effective"], r["raise_percent"], r["page"]) for r in rows], problem


def test_a_raise_for_each_date():
    text = """Effective January 1, 2023, and retroactive to that date, each step of the salary schedule in effect on December 31, 2022
    shall be increased by two and three-quarters percent (2.75%). Effective January 1, 2024, there shall be a 0% salary increase."""
    assert short("", text) == ([("2023-01-01", 2.75, 2), ("2024-01-01", 0.0, 2)], "")


def test_a_list_under_the_name_of_the_pay_scale():
    text = "The Base Wage schedule shall be amended: Retroactive to January 1, 2022, increase by 2.50%. Effective on January 1, 2023, increase by 3%."
    assert short(text)[0] == [("2022-01-01", 2.5, 1), ("2023-01-01", 3.0, 1)]


def test_raises_by_school_year():
    assert short("1) 2014/2015 1% added to the 2013/2014 salary schedule 2) 2015/2016 1.25% added to 2014/2015 salary schedule")[0] == [
        ("2014-07-01", 1.0, 1), ("2015-07-01", 1.25, 1)]


def test_a_pay_table_with_a_raise_above_each_year():
    text = "Effective January 1, 2023 the annual wages shall be increased as follows: Title 1/1/2023 1/1/2024 11112025 (2.90%) (2,90%) (3%) Officer $77,764.76"
    assert short(text)[0] == [("2023-01-01", 2.9, 1), ("2024-01-01", 2.9, 1), ("2025-01-01", 3.0, 1)]
    unclear = "Effective January 1, 2023 the annual wages shall be increased as follows: Title 1/1/2023 7/1/2023 (2%) (1%) (3%)"
    assert short(unclear) == ([], "a pay table whose years are not clear")


def test_other_percentages_are_left_out():
    assert short("Effective July 1, 2022, the hourly rates for summer school will increase by 2%.",
                 "Effective July 1, 2022, personnel shall receive an increase of 2% on the differentials above the salary schedule.",
                 "Effective January 1, 2018, members shall contribute 15% of the premium.") == ([], "no raises found in the wording")


def test_two_raises_for_one_date_are_not_guessed_at():
    assert short("Effective July 1, 2022, a 2% salary increase.", "Effective July 1, 2022, a 3% salary increase.")[0] == []
