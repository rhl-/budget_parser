from westchester_budgets import statements

PLACES = [{"place": "city-of-yonkers", "name": "City of Yonkers"}, {"place": "village-of-rye-brook", "name": "Village of Rye Brook"},
          {"place": "city-of-rye", "name": "City of Rye"}, {"place": "rye-neck", "name": "Rye Neck Union Free School District"},
          {"place": "tarrytowns", "name": "Union Free School District Of The Tarrytowns"}, {"place": "village-of-tarrytown", "name": "Village of Tarrytown"},
          {"place": "city-of-white-plains", "name": "City of White Plains"}, {"place": "wp-schools", "name": "White Plains City School District"}]


def short(text):
    found, problem = statements.rows(text)
    return [(r["union"], r["employees"], r["expires"], r["status"]) for r in found], problem


def test_a_table_with_the_count_first_and_a_note_after_the_source():
    text = "Employees\nThe District employs 90.\nUnion\nExpiration\nDate\n1,350\nTeachers Association\n06/30/26*\n80\nAides\n6/30/2027\nSource: District.\n*Contracts under negotiation.\n"
    assert short(text) == ([("Teachers Association", 1350, "2026-06-30", "in negotiation"), ("Aides", 80, "2027-06-30", "")], "")


def test_a_table_with_the_count_last():
    text = "Employees\nUnion\nExpiration Date\nEmployees\nPolice\nDecember 31, 2026\n145\nFire\nDecember 31, 2027\n169\nNon-Union\nN/A\n9\n"
    assert short(text)[0] == [("Police", 145, "2026-12-31", ""), ("Fire", 169, "2027-12-31", ""), ("Non-Union", 9, "", "no union contract")]


def test_a_note_applies_only_to_the_marked_row():
    text = "Employees\nUnion\nContract Expiration\nPolice\n18\n12/31/25(1)\nMunicipal Workers\n12\n12/31/28\n(1)\nCurrently in negotiations.\n"
    assert [r[3] for r in short(text)[0]] == ["in negotiation", ""]
    text = "Employees\nUnion\nContract Expiration\nPolice\n18\n12/31/25\n(1)\nParks\n12\n12/31/28\n(1)\nCurrently in negotiations.\n"
    assert [r[3] for r in short(text)[0]] == ["in negotiation", ""]


def test_a_table_not_understood_is_not_used():
    found, problem = short("Employees\nUnion\nExpiration\nPolice\n12/31/25\nFire\n12\n12/31/28\n")
    assert found == [] and "Police" in problem


def test_whose_statement_it_is():
    lawyers = "In the opinion of Bond Counsel, exempt from taxes of New York State, including the City of Yonkers. "
    who = lambda cover, file: statements.issuer(lawyers + cover, PLACES, f"https://x.org/{file}.pdf")
    assert who("CITY OF RYE", "POS-Rye-City-2022") == "city-of-rye"
    assert who("RYE NECK UNION FREE SCHOOL DISTRICT", "POS-Rye-Neck-UFSD") == "rye-neck"
    assert who("UNION FREE SCHOOL DISTRICT OF THE TARRYTOWNS", "POS-Tarrytown-UFSD") == "tarrytowns"
    assert who("CITY SCHOOL DISTRICT OF THE CITY OF WHITE PLAINS", "POS-White-Plains-CSD") == "wp-schools"
    assert who("CITY OF YONKERS", "POS-Yonkers") == "city-of-yonkers"


class Site:
    def __init__(self, urls):
        self.urls, self.opened = urls, []

    def get(self, url, limit=0):
        import json
        if url.startswith(statements.LISTING):
            return url, "", json.dumps([{"date": d, "source_url": u} for u, d in self.urls.items()]).encode()
        self.opened.append(url)
        return url, "", url.encode()


def test_only_statements_newer_than_the_one_on_file_are_opened(monkeypatch):
    site = Site({"https://x.org/POS-Rye-City-2026.pdf": "2026-05-01", "https://x.org/POS-Rye-City-2024.pdf": "2024-05-01",
                 "https://x.org/POS-Rye-City-2022.pdf": "2022-05-01", "https://x.org/POS-Buffalo.pdf": "2026-06-01"})
    monkeypatch.setattr(statements, "read", lambda body, places, url: {"place": "city-of-rye", "as_of": "", "page": 1, "problem": "", "rows": [{"union": "Police"}]})
    found, _ = statements.collect(PLACES, site, {"https://x.org/POS-Rye-City-2024.pdf": "city-of-rye"})
    assert site.opened == ["https://x.org/POS-Rye-City-2026.pdf"] and found[0]["as_of"] == "2026-05-01"
