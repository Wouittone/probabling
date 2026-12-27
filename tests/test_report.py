"""Portable report exports for one plan or an offline settings comparison."""

import itertools
import json
import shutil
import subprocess
from pathlib import Path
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


def check_lab(data):
    assert data["lab"] == json.loads(json.dumps(report.charging_lab()))
    for key, curve in report.CURVES.items():
        battery = data["lab"][key]
        assert battery["cap"] == curve.usable_kwh
        assert battery["efficiency"] == report.EFFICIENCY
        assert battery["knots"] == [list(pair) for pair in curve.knots]


def test_offline_charge_integral_matches_planner(network, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Optional JavaScript check requires Node.js")
    page = tmp_path / "report.html"
    report.render_variants(network, [example()], page)
    lab = extract(page)["lab"]
    start = "function chargeProfile("
    body = page.read_text().split(start)[1].split("function showJourney(")[0]
    samples, expected = [], []
    rng = np.random.default_rng(42)
    for key, curve in report.CURVES.items():
        for limit, scale in itertools.product((25, 50, 100, 150, 350), (1, 0.626, 0.1)):
            integral = curve.at(limit, power_factor=scale)
            for a, b in [(0, 100), (10, 80), (99, 100), *rng.uniform(0, 100, (8, 2))]:
                low, high = sorted((a, b))
                samples.append([key, limit, scale, low, high])
                expected.append(
                    curve.usable_kwh
                    * (integral.cumulative(high / 100) - integral.cumulative(low / 100))
                )
    source = (
        start
        + body
        + f"const lab={json.dumps(lab)},tests={json.dumps(samples)};"
        + "console.log(JSON.stringify(tests.map(([id,...args])=>"
        + "chargeProfile(lab[id],...args).minutes)));"
    )
    output = subprocess.check_output([node, "-"], text=True, input=source)
    np.testing.assert_allclose(json.loads(output), expected, atol=1e-9, rtol=0)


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
    check_lab(data)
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


def test_demo_search_settings_and_checkpoint_identity(tmp_path, monkeypatch):
    import runpy

    pytest.importorskip("scipy")
    monkeypatch.syspath_prepend("scripts/continent")
    demo = runpy.run_path("scripts/continent/demo.py")
    args = demo["arguments"](
        [
            "--graph",
            str(tmp_path),
            "--output",
            str(tmp_path),
            "--caps",
            "0",
            "--adaptive-speed",
            "--station-links",
            "--charge-step",
            "1",
            "--via-minutes",
            "60",
            "--ac-kw",
            "6.6",
            "--eco-kmh",
            "80",
            "--hvac-kw",
            "2.2",
            "--shortcuts",
            str(tmp_path / "shortcuts"),
            "--resume",
        ]
    )
    (tmp_path / "stations.json").write_text("[]")
    level2 = tmp_path / "stations-ac.json"
    level2.write_text("[]")
    seen = []

    def network(path, *, landmarks, shortcuts):
        assert path == tmp_path
        assert landmarks is None and shortcuts == tmp_path / "shortcuts"
        return SimpleNamespace()

    def solve(planner, origin, destination, request):
        assert request.adaptive_speed and request.station_links
        assert request.via_minutes == 60
        assert request.charge_step == 1 and request.eco_kmh == 80
        assert request.ac_kw == 6.6 and request.hvac_kw == 2.2
        assert request.capacity == report.CURVES[request.curve].usable_kwh
        seen.append((request.curve, request.max_stops, request.vot))
        return {"alternatives": [], "status": "range_unreachable"}

    compute = demo["compute"]
    monkeypatch.setitem(compute.__globals__, "Network", network)
    monkeypatch.setitem(compute.__globals__, "Planner", lambda n: n)
    monkeypatch.setitem(compute.__globals__, "solve", solve)
    monkeypatch.setitem(
        demo["identity"].__globals__, "model_identity", lambda *a, **k: {}
    )
    first = compute(args)[1]
    assert first == compute(args)[1]
    assert seen == list(itertools.product(report.CURVES, [None, 0], demo["VOT"]))
    args.charge_step = 2
    with pytest.raises(ValueError, match="inputs changed"):
        compute(args)
    args.charge_step = 1
    args.via_minutes = 30
    with pytest.raises(ValueError, match="inputs changed"):
        compute(args)
    args.via_minutes = 60
    level2.write_text("[{}]")
    with pytest.raises(ValueError, match="inputs changed"):
        compute(args)


def test_offline_preview_requires_no_site_packages(tmp_path):
    import sys

    out = tmp_path / "offline.html"
    script = Path("scripts/preview.py").resolve()
    subprocess.run(
        [sys.executable, "-I", "-S", script, "--out", out], cwd=tmp_path, check=True
    )
    data = extract(out)
    check_lab(data)
    recorded = json.loads(Path("benchmarks/north-america/id4-field.json").read_text())
    fitted_pct = round(100 * recorded["charging"]["power_factor"], 1)
    assert f"ID.4 trip · {fitted_pct}%" in out.read_text()
    assert data["places"] == ["San Francisco", "Los Angeles"]
    directory = Path("benchmarks/north-america")
    check_saved_options(data, directory / "demo.csv")
    check_saved_options(data["expanded"], directory / "expanded/demo.csv")
    better = tied = changed = failed = 0
    for before, after in zip(
        data["variants"], data["expanded"]["variants"], strict=True
    ):
        assert before["status"] == after["status"]
        if before["status"] != "ok":
            failed += 1
            continue
        a = before["alternatives"][0]
        b = after["alternatives"][0]
        assert b["score"] <= a["score"] + 0.01
        better += a["score"] - b["score"] > 0.01
        tied += abs(b["score"] - a["score"]) <= 0.01
        changed += b["stops"] != a["stops"]
    assert (better, tied, changed, failed) == (27, 23, 8, 14)


def check_saved_options(data, path):
    import csv

    assert len(data["variants"]) == 64
    with path.open() as file:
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


def test_search_comparison_rejects_mismatched_trips():
    import runpy

    join = runpy.run_path("scripts/preview.py")["compare_searches"]
    a = {**example(), "connector": "ccs"}
    base = {"places": [], "lab": {}, "map": {}, "variants": [a], "paths": []}
    request = dict(
        a["request"],
        adaptive_speed=True,
        station_links=True,
        charge_step=1,
        ac_kw=None,
        ac_plug=None,
        eco_kmh=None,
        hvac_kw=0,
        deadline_validation=None,
    )
    b = dict(a, request=request)
    trial = dict(base, variants=[b])
    assert join(base, trial)["expanded"]["variants"] == [b]
    new = dict(b, request=dict(request, via_minutes=None))
    assert join(base, dict(trial, variants=[new]))["expanded"]["variants"] == [new]
    with pytest.raises(ValueError, match="standard"):
        join(trial, trial)
    with pytest.raises(ValueError, match="Incomplete"):
        join(base, dict(trial, variants=[]))
    with pytest.raises(ValueError, match="Different map"):
        join(base, dict(trial, map={"cities": []}))
    for change in (
        {"destination": 2},
        {"request": dict(request, vot=2)},
        {"request": dict(request, via_minutes=60)},
    ):
        with pytest.raises(ValueError, match="Different trip"):
            join(base, dict(trial, variants=[dict(b, **change)]))
