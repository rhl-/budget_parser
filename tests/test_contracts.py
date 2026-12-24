import json

import pytest

from westchester_budgets import contracts


@pytest.mark.parametrize("text, url, on_page, wanted", [
    ("BTA 2024-2028", "https://x.org/BTA_2024_-_2028_CBA.pdf", False, True),
    ("Current Hastings Police Benevolent Association Agreement", "https://portal.laserfiche.com/Portal/DocView.aspx?id=1", True, True),
    ("PAES Agreement", "https://x.org/paes_agreement_2020-2026.pdf", True, True),
    ("PAES", "https://x.org/a.pdf", False, False),
    ("Superintendent's Contract", "https://x.org/a.pdf", True, False),
    ("Agenda: PBA contract", "https://x.org/a.pdf", False, False),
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


def test_link_words():
    assert contracts.describe("BTA contract", "https://x.org/BTA_Teachers_Association_2024-2028_CBA.pdf", "") == {
        "union": "teachers", "kind": "contract", "starts": "2024", "ends": "2028"}
    assert contracts.describe("MOA, one year extension", "https://x.org/a.pdf", "Custodians")["kind"] == "amendment"


@pytest.mark.parametrize("name, kind, title, wanted", [
    ("City of New Rochelle", "city", "New Rochelle, City of and New Rochelle Unit, CSEA (2008)", True),
    ("City of New Rochelle", "city", "New Rochelle City School District and FUSE (1998)", False),
    ("New Rochelle City School District", "school district", "New Rochelle City School District and FUSE (1998)", True),
    ("Town of Mount Pleasant", "town", "Mt. Pleasant, Town of and PBA (2005)", True),
    ("Village of Pelham", "village", "Pelham Manor, Village of and PBA (2005)", False),
])
def test_library_titles(name, kind, title, wanted):
    assert bool(contracts._title_place({"name": name, "kind": kind}).search(title)) is wanted


def test_library_lists_only_the_place_asked_for():
    def item(title, uuid):
        return {"_embedded": {"indexableObject": {"name": title, "uuid": uuid, "handle": f"1813/{uuid}"}}}

    class Library:
        def get(self, url, limit=0):
            return url, "application/json", json.dumps({"_embedded": {"searchResult": {
                "page": {"totalPages": 1}, "_embedded": {"objects": [
                    item("Rye, City of and Rye PBA (2009)", "1"), item("Rye Brook, Village of and PBA (2009)", "2")]}}}}).encode()

    found, note = contracts.library([{"place": "city-of-rye", "name": "City of Rye", "kind": "city"}], Library())
    assert note == "" and [(d["union"], d["starts"], d["url"]) for d in found] == [("police", "2009", "https://hdl.handle.net/1813/1")]
