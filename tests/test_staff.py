import csv
from collections import defaultdict
from pathlib import Path

import openpyxl
import pytest

from westchester_budgets import staff

DATA = Path(__file__).parent.parent / "data"
HEAD = ["REPORT_SCHOOL_YEAR", "STATE_DISTRICT_ID", "STAFF_IND_CD", "STAFF_IND_DESC", "TOTAL_STAFF_COUNT", "AVG_SAL", "TOTAL_FTE", "AVG_SAL_FOR_FTE"]


def workbook(path, head=HEAD, year="2024-25"):
    book = openpyxl.Workbook()
    book.active.title = "AVG_SALARY"
    book.active.append(head)
    book.active.append([year, "661100010000", "13", "Classroom Teacher", 10, 100.0, 9.5, 105.26])
    book.active.append([year, "010100010000", "13", "Classroom Teacher", 7, 90.0, 7, 90.0])
    book.active.append([year, "661100861000", "13", "Classroom Teacher", 3, 80.0, 3, 80.0])  # a charter school
    book.save(path)
    return path


def test_reads_only_the_districts_wanted(tmp_path):
    rows = staff.read(workbook(tmp_path / "a.xlsx"), "2024-25", {"661100"})
    assert [(r["beds_code"], r["group"], r["staff"], r["fte"]) for r in rows] == [("661100", "Classroom Teachers", 10, 9.5)]


def test_a_changed_heading_or_year_stops_the_run(tmp_path):
    with pytest.raises(ValueError, match="column for fte"):
        staff.read(workbook(tmp_path / "a.xlsx", [h.replace("TOTAL_FTE", "FTES") for h in HEAD]), "2024-25", {"661100"})
    with pytest.raises(ValueError, match="row for 2023-24"):
        staff.read(workbook(tmp_path / "b.xlsx", year="2023-24"), "2024-25", {"661100"})


def test_links_of_both_spellings():
    page = '<a href="personnel-master-file-statistical-run-2024-25.xlsx"><a href="https://www.p12.nysed.gov/irs/pmf/PersonnelMasterFileStatisticalRuns2016-17.xlsx">'
    assert list(staff.links(page)) == ["2024-25", "2016-17"]


def test_every_year_covers_nearly_every_district():
    seen = defaultdict(set)
    with (DATA / "staff.csv").open() as handle:
        for row in csv.DictReader(handle):
            assert float(row["fte"]) <= int(row["staff"]) + 0.01
            if row["group"] == "Classroom Teachers":
                seen[row["school_year"]].add(row["beds_code"])
    assert len(seen) >= 9 and all(len(v) >= 39 for v in seen.values())
