"""Portable report exports for one plan or an offline settings comparison."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from probabling.continent import report


def example(curve="id4", cap=None):
    req = {"curve": curve, "vot": 0.8, "max_stops": cap, "reach": 0.999}
    segment = {
        "junctions_lat_lon": [[38, -122], [36, -120]],
        "arc_ids": [1],
        "station": "</script><script>unexpected()",
    }
    option = {"legs": [segment], "status": "ok", "stops": 1, "reach": 0.999}
    return {
        "request": req,
        "status": "ok" if cap != 0 else "range_without_charging",
        "origin": 0,
        "destination": 1,
        "baselines": {"fast": option},
        "alternatives": [option] if cap != 0 else [],
    }


@pytest.fixture
def network(monkeypatch):
    monkeypatch.setattr(report, "context", lambda _: {"cities": []})
    monkeypatch.setattr(report, "roads", lambda *_: [])
    return SimpleNamespace(coords=np.array([[38, -122], [36, -120]]) * 1e7)


def extract(file):
    html = file.read_text()
    assert "<script>unexpected()" not in html
    assert "__JOURNEY__" not in html
    return json.loads(html.split('id="journey">')[1].split("</script>")[0])


def test_repeated_roads_share_geometry_without_mutating_sources(network, tmp_path):
    cases = [example(car, n) for car in ["id4", "leaf"] for n in [None, 0]]
    saved = json.dumps(cases)
    file = tmp_path / "demo.html"
    report.render_variants(network, cases, file)
    payload = extract(file)
    assert payload["paths"] == [[[-122, 38], [-120, 36]]]
    assert len(payload["variants"]) == 4
    for case in payload["variants"]:
        assert "legs" not in case["baselines"]["fast"]
        for plan in case["alternatives"]:
            assert plan["legs"][0]["path"] == 0
            assert "arc_ids" not in plan["legs"][0]
    assert saved == json.dumps(cases)
    assert list(payload["lab"]) == list(report.CURVES)


def test_single_export_and_infeasible_comparisons(network, tmp_path):
    case = example()
    output = tmp_path / "route.html"
    single = SimpleNamespace(alternatives=[1], as_dict=lambda network: case)
    report.render(network, single, output)
    data = extract(output)
    assert data["alternatives"][0]["legs"][0]["xy"] == [[-122, 38], [-120, 36]]
    report.render_variants(network, [example(cap=0)], output)
    assert not extract(output)["variants"][0]["alternatives"]


def test_reject_duplicate_missing_or_infeasible_cases():
    with pytest.raises(ValueError, match="Duplicate case"):
        report.validate_variants([example(), example()])
    with pytest.raises(ValueError, match="Missing case"):
        report.validate_variants([example(), example("leaf"), example("leaf", 0)])
    with pytest.raises(ValueError, match="endpoints"):
        report.validate_variants([example(), dict(example("leaf"), origin=3)])
    case = example()
    case["request"]["max_stops"] = 0
    with pytest.raises(ValueError, match="Infeasible"):
        report.validate_variants([case])
    with pytest.raises(ValueError, match="Status"):
        report.validate_variants([dict(example(), alternatives=[])])
