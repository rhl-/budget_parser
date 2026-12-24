import csv
import io
import json
import zipfile

import pytest

from westchester_budgets import headcount as h

HEAD = ["SCHOOL_YEAR", "ST", "ST_LEAID", "STAFF", "STAFF_COUNT"]


def file(path, rows, year="2023-2024"):
    text = io.StringIO()
    out = csv.writer(text)
    out.writerow(HEAD)
    out.writerows([[year, "NY", f"NY-{100000 + i}010000", h.TOTAL, "10"] for i in range(600)])
    out.writerows(rows)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("a.csv", text.getvalue())
    return path


def test_counts_only_the_districts_own_total(tmp_path):
    rows = [["2023-2024", "NY", "NY-661100010000", h.TOTAL, "1643.24"], ["2023-2024", "NY", "NY-661100010000", "Teachers", "700"],
            ["2023-2024", "NY", "NY-661100860001", h.TOTAL, "50"], ["2023-2024", "NJ", "NJ-661100010000", h.TOTAL, "9"]]
    wanted = {"661100", *(str(100000 + i) for i in range(600))}
    found = h.read(file(tmp_path / "a.zip", rows), "2023-24", wanted)
    assert [r["fte"] for r in found if r["beds_code"] == "661100"] == [1643.24]
    with pytest.raises(ValueError, match="2023-2024"):
        h.read(file(tmp_path / "a.zip", []), "2024-25", wanted)


def test_the_link_must_be_for_the_year():
    text = json.dumps({"files": [{"fileURL": "https://nces.ed.gov/ccd/Data/zip/ccd_lea_059_2324_l_1a_073124.zip"},
                                 {"fileURL": "https://nces.ed.gov/ccd/Data/zip/ccd_lea_052_2324_l_1a_073124.zip"}]})
    assert h.link(text, 2024).endswith("059_2324_l_1a_073124.zip") and h.link(text, 2025) is None


def test_a_year_out_of_line_with_both_neighbours_is_left_out():
    assert set(h.steady({2021: 1636, 2022: 1604, 2023: 1053, 2024: 1643})) == {2021, 2022, 2024}
    assert set(h.steady({2021: 1000, 2022: 1200, 2023: 1210})) == {2021, 2022, 2023}  # growth that lasts is kept
    assert set(h.steady({2021: 0, 2022: 900})) == {2022}
