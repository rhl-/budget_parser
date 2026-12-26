"""Budgets that are not adopted yet: which ones are used, what they are called, and the layouts only drafts have had so far."""
import json
from decimal import Decimal
from pathlib import Path

import polars as pl
import pymupdf

from westchester_budgets import site
from westchester_budgets.__main__ import _draft_stage, _drafts
from westchester_budgets.books import city_of_new_rochelle, town_of_bedford, town_of_new_castle
from westchester_budgets.model import Model
from westchester_budgets.municipal_pdf import MunicipalBudget

DATA = Path(__file__).parent.parent / "data"
KINDS = {"county": "county", "town": "town", "village": "village"}


def write(path, *pages):
    """Pages of rows, each a height and its words as (right or left edge, text)."""
    doc = pymupdf.open()
    for rows in pages:
        page = doc.new_page(width=800, height=800)
        for y, *words in rows:
            for x, text in words:
                page.insert_text((x - pymupdf.get_text_length(text, fontsize=7) if x > 250 else x, y), text, fontsize=7)
    doc.save(path)
    return path


def listing(*rows):
    return pl.DataFrame([dict(zip(("place", "budget_year", "stage", "result"), r)) for r in rows])


def test_a_draft_is_used_only_until_a_budget_is_adopted():
    kept = _drafts(listing(
        ("town", "2026", "adopted", "ok"), ("town", "2027", "tentative", "ok"), ("town", "2026", "proposed", "ok"),
        ("village", "2026-27", "adopted", "ok"), ("village", "2027", "tentative", "ok"), ("village", "2027-28", "proposed", "ok"),
        ("county", "2026-27", "adopted", "ok"), ("county", "2027", "proposed", "ok"), ("county", "2028", "proposed", "not a PDF"),
        ("county", None, "proposed", "ok")), KINDS, 2026)
    assert sorted(zip(kept["place"], kept["budget_year"])) == [("county", "2027"), ("town", "2027"), ("village", "2027-28")]


def test_a_draft_of_a_year_gone_by_is_not_used():
    assert _drafts(listing(("town", "2025", "tentative", "ok")), KINDS, 2026).is_empty()


def test_a_draft_is_called_what_its_own_pages_call_it(tmp_path):
    path = write(tmp_path / "a.pdf", [(40, (30, "TOWN OF X"))], [(40, (30, "2027")), (52, (30, "PRELIMINARY BUDGET"))])
    assert _draft_stage(path, "tentative") == "preliminary"
    assert _draft_stage(write(tmp_path / "b.pdf", [(40, (30, "TOWN OF X"))]), "tentative") == "tentative"


def test_published_drafts_carry_their_stage():
    reports = json.loads((DATA / "municipal/report.json").read_text())
    model = Model(DATA, DATA.parent / "reference")
    for r in (r for r in reports if r["verified"] and "stage" in r):
        assert r["stage"] in ("proposed", "tentative", "preliminary")
        period = model.budget_period(r["place"], r["budget_year"])
        assert {s.basis for s in model.statements if s.government == r["place"] and s.period == period and s.source.endswith("budget book")} == {r["stage"]}
        assert period not in {s.period for s in model.adopted(r["place"])}
        assert site.municipal_budget(model, DATA, r["place"], reports)["stage"] == r["stage"]


FOOTER = (780, (30, "2027 Proposed Budget | City of New Rochelle"), (240, "Page 1"))


def online(y, name, code, *amounts):
    return (y, (30, name), (170, code), *zip((300, 365, 430, 495, 564), amounts))


def new_rochelle(path, copier="300", taxes="400"):
    revenue = [(40, (30, "Revenues by Revenue Source")), (60, (30, "REAL PROPERTY TAXES")), online(80, "PROP TAXES-CURR", "1330-1001", "1", "2", "3", "4", "400"),
               online(100, "Total REAL PROPERTY TAXES", "", "1", "2", "3", "4", "400"),
               online(120, "USE OF RESERVES", "7620-9878-1129", "-", "-", "-", "-", "600"), online(140, "Total Revenues", "", "1", "2", "3", "4", "1,000"), FOOTER]
    spending = [(40, (30, "SUMMARY OF EXPENDITURES")), (55, (30, "1230 - CITY MANAGER"), (300, "$1,000"), (365, "100%")), (75, (30, "CONTRACTUAL EXPENSES")),
                (95, (170, "1230-41350-")), online(100, "NOT FOR PROFIT GRANT", "", "-", "7", "7", "7", "700"), (105, (190, "2613A")),
                (125, (30, "OFFICE SUPPLIES &")), online(130, "", "1230-41000", "$5.10", "-", "-", "-", f"${copier}.00"), (135, (30, "EXPENSE")),
                (155, (30, "Total CONTRACTUAL")), online(160, "", "", "5", "7", "7", "7", "1,000"), (165, (30, "EXPENSES")),
                online(185, "Total Expenditures", "", "5", "7", "7", "7", "1,000"), FOOTER]
    again = [(40, (30, "SUMMARY OF REVENUES")), online(80, "PROP TAXES-CURR", "1330-1001", "1", "2", "3", "4", taxes),
             online(120, "USE OF RESERVES", "7620-9878-1129", "-", "-", "-", "-", "600"), FOOTER]
    others = [(40, (30, "INTERNAL SERVICE FUNDS")), online(80, "NOT READ", "1710-2801", "1", "2", "3", "4", "5"), FOOTER]
    return write(path, revenue, spending, again, others)


def test_new_rochelle_puts_wrapped_names_and_numbers_together(tmp_path):
    budget = city_of_new_rochelle.read(new_rochelle(tmp_path / "a.pdf"), "2027", None)
    assert budget.problems() == []
    assert [(x.side, x.function, x.object, x.description, x.amount) for x in budget.lines] == [
        ("revenue", "1330", "1001", "PROP TAXES-CURR", 400), ("revenue", "7620", "9878.1129", "USE OF RESERVES", 600),
        ("expense", "1230", "41350.2613A", "NOT FOR PROFIT GRANT", 700), ("expense", "1230", "41000", "OFFICE SUPPLIES & EXPENSE", 300)]
    assert budget.names == {"1230": "CITY MANAGER"} and budget.lines[1].group == "Savings from earlier years"


def test_new_rochelle_must_add_up_and_print_its_revenue_the_same_twice(tmp_path):
    wrong = city_of_new_rochelle.read(new_rochelle(tmp_path / "a.pdf", copier="200"), "2027", None).problems()
    assert any("revenue of 1,000 against spending of 900" in p for p in wrong) and any("Total Expenditures" in p for p in wrong)
    assert any("1330-1001" in p for p in city_of_new_rochelle.read(new_rochelle(tmp_path / "b.pdf", taxes="401"), "2027", None).problems())


EDGES = [129 + 65 * i for i in range(9)] + [763]
HEADS = ("Actual", "Actual", "Original", "Adjusted", "Current", "Per 1-12", "DEPT", "ADMIN", "TOWNBD", "TOWNBD")


def castle_row(label, *amounts, edges=EDGES):
    words, x = [], 20
    for word in label.split():
        words.append((x, x + 5 * len(word), word))
        x += 5 * len(word) + 3
    return words + [(edge - 5 * len(t), edge, t) for edge, t in zip(edges, amounts) if t]


def castle_page(side, *rows):
    return [castle_row("", "2024", "2025", "2026", "2026", "2026", "Actual", "2027", "2027", "2027", "2027"), castle_row("Account", *HEADS),
            castle_row("", *["Stage"] * 9, "Change"), castle_row("Fund A GENERAL FUND"), castle_row(f"Type {side}"), *rows]


def castle_total(name, amount):
    return [castle_row(f"Total {name}"), castle_row("ITS NAME"), castle_row("", *[amount] * 9, "0.00%")]


def new_castle(gap="0.00"):
    budget = MunicipalBudget("budget-publication", "2027")
    town_of_new_castle.add_report(budget, [
        (1, castle_page("R Revenue", castle_row("A.0000.1001 PROPERTY TAXES...."), castle_row("", *["900.00"] * 9, "1.00%"),
                        castle_row("A.0000.2701 REFUND"), castle_row("", "5.00", "6.00", "", "", "", "", "", "", "", "0.00%"), *castle_total("Type R", "(900.00)"))),
        (2, castle_page("E Expense", castle_row("Dept 1010 TOWN BOARD"), castle_row("A.1010.0101 SALARIES...."), castle_row("", *["800.00"] * 8, "900.00", "1.00%"),
                        *castle_total("Type E", "900.00"), castle_row("Grand", *["1.00"] * 8, gap, "0.00%"), castle_row("Total")))])
    return budget


def test_new_castle_names_an_account_beside_its_code_since_2027():
    budget = new_castle()
    assert budget.problems() == []
    assert [(x.side, x.description, x.amount) for x in budget.lines] == [
        ("revenue", "PROPERTY TAXES", 900), ("revenue", "REFUND", 0), ("expense", "SALARIES", 900)]


def test_new_castles_grand_total_takes_spending_from_revenue():
    assert any("the lines come to 0" in p for p in new_castle(gap="50.00").problems())


def bedford(path, stage="Tentative"):
    head = [(40, (30, "TOWN OF BEDFORD")), (60, (30, "EXPENDITURES")), (75, (430, "2027"), (560, "2026"), (640, "2025"), (720, "2024")),
            (90, (30, "Organization Object"), (400, "Requested Budget"), (480, f"{stage} Budget"), (560, "Original Budget"), (640, "Actuals"), (720, "Actuals"))]
    lines = [(110 + 14 * i, (30, f"0011010 604{i:02} Supplies"), (290, "BUDGET"), (400, "$9.00"), (480, "$10.00"), (560, "$8.00"), (640, "$7.00"), (720, "$6.00"))
             for i in range(6)]
    total = (200, (30, "Dept Total"), (290, stage.upper()), (400, "$54.00"), (480, "$60.00"), (560, "$48.00"), (640, "$42.00"), (720, "$36.00"))
    return write(path, [(40, (30, f"2027 {stage} Budget"))], [*head, *lines, total])


def test_bedfords_draft_is_read_through_its_watermark(tmp_path):
    budget = town_of_bedford.read(bedford(tmp_path / "a.pdf"), "2027")
    assert budget.problems() == [] and budget.tentative == 0
    assert [x.amount for x in budget.lines] == [Decimal(10)] * 6
    assert {x.description for x in budget.lines} == {"Supplies"}


def test_bedfords_adopted_budget_is_left_to_the_shared_reader(tmp_path):
    assert town_of_bedford.read(bedford(tmp_path / "a.pdf", "Adopted"), "2027") is None
