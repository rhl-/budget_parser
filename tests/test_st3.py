import json
import zipfile
from pathlib import Path

import openpyxl
import polars as pl

from westchester_budgets import st3

ACCOUNTS = Path(__file__).parent.parent / "data/accounts"


def test_links_pair_each_year():
    page = ('<a href="st3data/Raw_2024-2025_School_Year_2025-2026_SAMS_ST-3 Data.zip">'
            '<a href="st3data/2024-2025_School_Year_2025-2026_SAMS ST-3.xlsx">'
            '<a href="st3data/st3-2012.zip"><a href="st3data/public1112st3.xlsx"><a href="st3data/st3-2011.zip">')
    found = st3.links(page)
    assert list(found) == [2012, 2025]
    assert found[2025]["data"].endswith("SAMS_ST-3%20Data.zip")


def test_lines_sharing_an_account_code_are_both_kept(tmp_path):
    book = openpyxl.Workbook()
    book.active.title = "SFList"
    for row in [["Legacy Code", "Account Code", "Account Description"],
                ["49:162", "A2110.12", "Teacher Salaries, K-3"], ["49:466", "A2110.12", "Teacher Salaries, 4-6"],
                ["49:966", "A2110.12", "Teacher Salaries, 4-6"], ["49:174", "A2110.0", "Total Teaching"],
                ["49:459", "AT9999.0", "TOTAL"], ["48:162", "A1001", "Taxes"]]:
        book.active.append(row)
    book.save(tmp_path / "codes.xlsx")
    with zipfile.ZipFile(tmp_path / "data.zip", "w") as archive:
        archive.writestr("data.txt", "\r\n".join(f"661100,49,{i},{v}" for i, v in
                         [(162, 60), (466, "40.00"), (966, 50), (174, 100), (459, 100)]) + "\r\n661100,48,162,9\r\n010100,49,162,7\r\n")
    codes = st3.dictionary(tmp_path / "codes.xlsx")
    rows, problems = st3.read(tmp_path / "data.zip", codes, 2025, {"661100"})
    assert [(r["item"], r["amount"]) for r in rows] == [(162, 60), (466, 40)]
    assert problems == []
    assert "no report" in st3.read(tmp_path / "data.zip", codes, 2025, {"661500"})[1][0]


def test_published_accounts():
    problems = json.loads((ACCOUNTS / "problems.json").read_text())
    assert not [p for p in problems if p.startswith("661100")]
    spending = pl.read_csv(ACCOUNTS / "spending.csv", schema_overrides={"beds_code": pl.String, "account": pl.String})
    ours = spending.filter((pl.col("beds_code") == "661100") & (pl.col("year") == 2025))
    assert ours["amount"].sum() == 361_449_055
    codes = pl.read_csv(ACCOUNTS / "codes.csv", schema_overrides={"account": pl.String})
    assert spending.join(codes, on=["item", "account"], how="anti").is_empty()


def test_function_names():
    assert st3.function_name("GENERAL SUPPORT - Legal - Total Legal (Line 62, A1420.0) - Actual Column") == "Legal"
    assert st3.function_name("TOTAL STAFF") == "Staff"
    assert st3.function_name("INSTRUCTION - TEACHING - Equipment") is None
