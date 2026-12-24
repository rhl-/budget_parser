import shutil
from pathlib import Path

import pytest

from westchester_budgets import site, verify

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("web") / "site"
    site.build(ROOT / "data", ROOT / "documents.csv", out, "https://example.org/")
    return out


@pytest.fixture
def data(tmp_path):
    shutil.copytree(ROOT / "reference", tmp_path / "reference")
    tmp_path = tmp_path / "data"
    tmp_path.mkdir()
    for name in ("places.csv", "filings.csv", "finances.csv", "tax_levies.csv", "enrollment.csv", "staff.csv", "school_headcount.csv", "tax_cap.csv", "public_health_costs.csv", "accounts/spending.csv", "accounts/statewide.csv"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copy(ROOT / "data" / name, tmp_path / name)
    return tmp_path


def test_published_figures_agree(built):
    assert verify.check_data(ROOT / "data")[0] == []
    errors, count = verify.check_pages(ROOT / "data", built)
    assert errors == [] and count > 5000


def test_a_wrong_figure_on_a_page_is_caught(built, tmp_path):
    pages = shutil.copytree(built, tmp_path / "pages")
    page = pages / "new-rochelle.html"
    text = page.read_text()
    assert "$267.4M" in text
    page.write_text(text.replace("$267.4M", "$277.4M"))
    errors, _ = verify.check_pages(ROOT / "data", pages)
    assert len(errors) == 1 and "spending|city-of-new-rochelle|2025 shows $277.4M" in errors[0]


def test_a_changed_category_is_caught(data):
    path = data / "finances.csv"
    lines = path.read_text().splitlines()
    i = next(i for i, l in enumerate(lines) if l.startswith("550233000000,2025,expenditures"))
    path.write_text("\n".join(lines[:i] + lines[i + 1:]) + "\n")
    errors, _ = verify.check_data(data)
    assert len(errors) == 1 and errors[0].startswith("city-of-new-rochelle 2025: expenditures add to")


@pytest.mark.parametrize("text, value, slack", [("$359.5 million", 359.5e6, 51_000), ("$3,847", 3847, 0.51), ("-$1.2M", -1.2e6, 51_000)])
def test_reading_a_printed_figure(text, value, slack):
    assert verify.shown(text) == pytest.approx((value, slack))
