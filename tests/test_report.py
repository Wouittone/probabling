"""Portable report exports for one plan or an offline settings comparison."""

import itertools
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


def test_compare_uses_every_eligible_route_and_recomputes_tradeoffs(monkeypatch):
    import runpy

    pytest.importorskip("scipy")
    monkeypatch.syspath_prepend("scripts/continent")
    share = runpy.run_path("scripts/continent/demo.py")["share_options"]
    rows = []
    for vot in [0.8, 2.0]:
        for cap in [1, None]:
            case = example(cap=cap)
            case["request"].update(mode="neutral", vot=vot)
            # Cheapest and fastest options are found by different runs.
            minutes, euros, stops = {
                (0.8, 1): (108, 12, 1),
                (0.8, None): (90, 20, 2),
                (2.0, 1): (100, 8, 1),
                (2.0, None): (98, 18, 2),
            }[vot, cap]
            case["alternatives"][0].update(
                minutes=minutes, euros=euros, stops=stops, penalty=0, trade_off="old"
            )
            rows.append(case)
    limited, personal, _, work = share(rows)
    assert limited["alternatives"][0]["minutes"] == 100
    assert len(limited["alternatives"]) == 1
    assert personal["alternatives"][0]["score"] == 88
    assert work["alternatives"][0]["score"] == 200
    assert work["alternatives"][0]["minutes"] == 90
    assert "trade_off" not in work["alternatives"][0]
    assert "below €1.20/min" in work["alternatives"][1]["trade_off"]
    assert rows[-1]["alternatives"][0]["trade_off"] == "old"
    rows[-1]["request"]["mode"] = "averse"
    with pytest.raises(ValueError, match="risk-neutral"):
        share(rows)
    rows[-1]["request"].update(mode="neutral", seed=10)
    with pytest.raises(ValueError, match="settings disagree"):
        share(rows)


def test_offline_preview_requires_no_site_packages(tmp_path):
    import csv
    import subprocess
    import sys
    from pathlib import Path

    out = tmp_path / "offline.html"
    script = Path("scripts/preview.py").resolve()
    subprocess.run(
        [sys.executable, "-I", "-S", script, "--out", out], cwd=tmp_path, check=True
    )
    data = extract(out)
    assert data["places"] == ["San Francisco", "Los Angeles"]
    with Path("benchmarks/north-america/demo.csv").open() as file:
        for record, case in zip(csv.DictReader(file), data["variants"], strict=True):
            req = case["request"]
            assert req["curve"] == record["curve"]
            assert req["vot"] == float(record["vot"])
            assert req["max_stops"] == (
                int(record["max_stops"]) if record["max_stops"] else None
            )
            assert case["status"] == record["status"]
            if case["alternatives"]:
                assert case["alternatives"][0]["score"] == pytest.approx(
                    float(record["score"]), abs=1e-6
                )
            for option in case["alternatives"]:
                paths = [data["paths"][leg["path"]] for leg in option["legs"]]
                assert len(paths) == option["stops"] + 1
                for a, b in itertools.pairwise(paths):
                    assert a[-1] == b[0]
                for leg in option["legs"]:
                    delta = leg["speed_effect"]
                    assert 0 <= delta["reduced_on_assumed_km"] <= delta["reduced_km"]
                    assert delta["reduced_km"] <= delta["road_km"] <= leg["km"] + 1e-8
                    assert 0 <= delta["extra_base_minutes"] <= leg["minutes"]
                    if not delta["reduced_km"]:
                        assert delta["extra_base_minutes"] == delta["saved_kwh"] == 0
                    if leg["profile"] == "normal":
                        assert delta["reduced_km"] == 0
