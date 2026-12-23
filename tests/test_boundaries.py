import polars as pl
import pytest
from shapely.geometry import box

from westchester_budgets import boundaries

PLACES = pl.DataFrame({
    "place": ["village-of-rye-brook", "port-chester-school-district", "harrison-central-school-district"],
    "name": ["Village of Rye Brook", "Port Chester School District", "Harrison Central School District"],
    "kind": ["village", "school", "school"],
})


def test_villages_get_the_districts_they_overlap():
    districts = {"Port Chester": box(0, 0, 8, 10), "Harrison": box(8, 0, 20, 10)}
    found = boundaries.match({"Rye Brook Village": box(0, 0, 10, 10)}, districts, PLACES)
    assert found.rows() == [
        ("village-of-rye-brook", "port-chester-school-district", 0.8),
        ("village-of-rye-brook", "harrison-central-school-district", 0.2),
    ]
    with pytest.raises(ValueError, match="not on the county map"):
        boundaries.match({}, districts, PLACES)
