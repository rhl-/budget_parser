import pytest

from westchester_budgets import contracts


@pytest.mark.parametrize("text, url, on_page, wanted", [
    ("BTA 2024-2028", "https://x.org/BTA_2024_-_2028_CBA.pdf", False, True),
    ("Current Hastings Police Benevolent Association Agreement", "https://portal.laserfiche.com/Portal/DocView.aspx?id=1", True, True),
    ("PAES Agreement", "https://x.org/paes_agreement_2020-2026.pdf", True, True),
    ("PAES", "https://x.org/a.pdf", False, False),
    ("Superintendent's Contract", "https://x.org/a.pdf", True, False),
    ("Agenda: PBA contract", "https://x.org/a.pdf", False, False),
    ("2022 to 2023 Refuse Collection Schedule", "https://x.org/a.pdf", True, False),
    ("Paving contract 2016-18", "https://x.org/a.pdf", False, False),
])
def test_names_contract(text, url, on_page, wanted):
    assert contracts.names_contract(text, url, on_page) is wanted


@pytest.mark.parametrize("text, wanted", [
    ("shall be effective July 1, 2024 through\nJune 30, 2028.", ("2024-07-01", "2028-06-30")),
    ("signed March 1, 2024 to March 4, 2024; term January 1st, 2022 to and including December 31, 2025", ("2022-01-01", "2025-12-31")),
    ("the period 6/1/22 - 5/31/26", ("2022-06-01", "2026-05-31")),
    ("no term here", ("", "")),
])
def test_term(text, wanted):
    assert contracts.term(text) == wanted


def test_an_earlier_contract_named_in_the_text_is_not_its_term():
    text = "The agreement of January 1, 2019 to December 31, 2021 is replaced from January 1, 2022 through December 31, 2025."
    assert contracts.term(text) == ("2022-01-01", "2025-12-31")
    assert contracts.term("in force January 1, 2019 to December 31, 2021", "2025") == ("", "")


def test_a_year_of_raises_is_not_the_term():
    text = "July 1, 2022 through June 30, 2026. Raises: July 1, 2025 to June 30, 2026, 2%."
    assert contracts.term(text) == ("2022-07-01", "2026-06-30")


def test_a_heading_can_make_it_a_contract():
    assert contracts.names_contract("PHTA - Teachers", "https://x.org/a.pdf", False, "Contracts")
    assert not contracts.names_contract("PHTA - Teachers", "https://x.org/a.pdf", False, "Forms")


def test_link_words():
    assert contracts.describe("CSEA Agreement 1.1.2021-12.31.2027 (PDF)", "https://x.org/a.pdf", "")["ends"] == "2027-12-31"
    assert contracts.describe("BTA contract", "https://x.org/BTA_Teachers_Association_2024-2028_CBA.pdf", "") == {
        "union": "teachers", "kind": "contract", "starts": "2024", "ends": "2028"}
    assert contracts.describe("MOA, one year extension", "https://x.org/a.pdf", "Custodians")["kind"] == "amendment"
    assert contracts.describe("TAA MOA through 6 30 25", "https://x.org/a.pdf", "")["ends"] == "2025-06-30"
