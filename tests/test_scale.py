import pytest

from backroom.scale import run_scale


@pytest.mark.scale
def test_fifty_thousand_rows_stay_searchable():
    report = run_scale(50_000, repeats=12)
    assert report["plant_rank"] >= 1
    assert report["plant_rank"] <= 5
    assert report["index_seconds"] < 40
    assert report["p95_seconds"] < 0.25
