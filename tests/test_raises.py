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


def test_a_list_of_school_years():
    assert short("The salary schedule(s) shall be revised as follows: 2023-2024 2.0% 2024-2025 1.75% 2025-2026 1.75%")[0] == [
        ("2023-07-01", 2.0, 1), ("2024-07-01", 1.75, 1), ("2025-07-01", 1.75, 1)]
    scanned = "WAGE INCREASE 2024/25 0.00% 2025126 1.50% (retroactive to 7/ /125) + $750 as a one-time payment 2026127 1. 75% (effective 7/1/26)"
    assert short(scanned)[0] == [("2024-07-01", 0.0, 1), ("2025-07-01", 1.5, 1), ("2026-07-01", 1.75, 1)]
    assert short("Members pay toward the premium for health insurance: 2023-24 9% 2024-25 10%")[0] == []


def test_raises_given_in_turn():
    text = "The steps of the salary schedule shall be increased by 1.79%, effective July 1, 2025; by 1.80%, effective July 1, 2026; and by 2.00%, effective July 1, 2027"
    assert short(text)[0] == [("2025-07-01", 1.79, 1), ("2026-07-01", 1.8, 1), ("2027-07-01", 2.0, 1)]


def test_a_date_at_the_foot_of_a_page():
    assert short("2. For the 2026-2027 school year, effective July 1, 2026:", "24 a. 2.25% increase shall be applied to all steps of salary schedules I and II.")[0] == [
        ("2026-07-01", 2.25, 2)]
