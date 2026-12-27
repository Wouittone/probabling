"""Publish a grid map only when every tested pair has all requested profiles."""

import gzip
import json
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


def test_offline_grid_preview_from_outside_checkout(tmp_path):
    script = Path("scripts/preview.py").resolve()
    out = tmp_path / "report" / "map.html"
    subprocess.run(
        [sys.executable, "-I", "-S", script, "--coverage", "--out", out],
        cwd=tmp_path,
        check=True,
    )
    page = out.read_text(encoding="utf-8")
    assert "__RESULTS__" not in page
    data = json.loads(page.split('id="results">')[1].split("</script>")[0])
    summary = json.loads(Path("benchmarks/north-america/grid.json").read_bytes())
    assert len(data["cells"]) == len(data["limits"]) == summary["pairs"]
    assert data["arcs"] == summary["graph"]["arcs"]
    assert set(data["curves"]) == set(summary["curves"])
    assert data["cities"] and all(data["map"][k] for k in ("land", "lakes", "borders"))
    assert set(data["charging"]["cells"]) == set(data["limits"])
    assert "0/0" not in data["charging"]["cells"]
    dc = data["charging"]
    for layer, kw in [(dc, None), (dc["ac"], 6.6)]:
        for case, cabin in [(layer, 0), (layer["heating"], 2.2)]:
            assert case["hvac_kw"] == cabin
            assert case["ac_kw"] == kw
            assert case["cells"].keys() == dc["cells"].keys()
            assert case["fields"] == dc["fields"]
            if kw:
                assert case["ac_connectors"] == {
                    "ioniq5": "j1772",
                    "model3": "nacs-ac",
                    "id4": "j1772",
                    "leaf": "j1772",
                }
            else:
                assert case["ac_connectors"] is None
    energy = data["energy"]
    assert set(energy["cells"]) == set(data["limits"])
    assert set(energy["all"]) == {"model3", "leaf"}
    assert energy["reach"] == 0.999 and energy["hour"] == 12
    for curve, total in energy["all"].items():
        rows = [r[curve] for r in energy["cells"].values()]
        assert sum(r["km"] for r in rows) == pytest.approx(total["km"])
        for mode in ("normal", "eco"):
            for name in ("planner", "routee", "absolute", "above"):
                average = sum(r[mode][name] * r["km"] for r in rows) / total["km"]
                assert average == pytest.approx(total[mode][name], abs=0.00011)


def test_energy_comparison_uses_wh_per_km_and_requires_identical_inputs(tmp_path):
    import csv

    read = runpy.run_path("scripts/continent/coverage.py")["powertrains"]
    summary = {"graph": {"arcs": 2}, "uses_terrain": True}
    folder = tmp_path / "routee"
    folder.mkdir()
    counts = {"dm": 20_000}
    for mode in ("normal", "eco"):
        counts[mode + "_planner_kwh"] = 0.4
        counts[mode + "_routee_kwh"] = 0.3
        counts[mode + "_absolute_kwh"] = 0.18
        counts[mode + "_above_dm"] = 5000
    meta = {
        "graph": summary["graph"],
        "terrain": True,
        "reach": 0.999,
        "hour": 12,
        "profiles": {c: {"all": counts} for c in ("leaf", "model3")},
    }
    (folder / "energy.json").write_text(json.dumps(meta))
    with (folder / "energy.csv").open("w") as stream:
        writer = csv.DictWriter(stream, ["id", "curve", *counts])
        writer.writeheader()
        for curve in meta["profiles"]:
            writer.writerow({"id": "40/-82", "curve": curve, **counts})
    data = read(tmp_path, summary, {"40/-82"})
    assert data["cells"]["40/-82"]["leaf"]["eco"] == {
        "planner": 200,
        "routee": 150,
        "absolute": 90,
        "above": 0.25,
    }
    with pytest.raises(ValueError, match="Incomplete"):
        read(tmp_path, summary, {"40/-82", "41/-82"})
    with pytest.raises(ValueError, match="different inputs"):
        read(tmp_path, {**summary, "uses_terrain": False}, {"40/-82"})
    counts["dm"] += 1
    (folder / "energy.json").write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="totals disagree"):
        read(tmp_path, summary, {"40/-82"})


def test_survey_keeps_one_way_sources_and_sinks_without_counting_unused_slots(
    monkeypatch,
):
    from probabling.continent.graph import ARC, distance_table

    monkeypatch.syspath_prepend("scripts/continent")
    survey = runpy.run_path("scripts/continent/charger_access.py")
    # One directed link, two unused junction slots and an isolated turn state.
    graph = SimpleNamespace(
        stats={"junctions": 4, "arcs": 1},
        coords=np.array([[40, -100], [40, -101], [40, -100], [0, 0], [40, -101]])
        * 10_000_000,
        offsets=np.array([0, 1, 1, 1, 1, 1]),
        reverse_offsets=np.array([0, 0, 1, 1, 1, 1]),
        arcs=np.array([(1, 10000, 1, 0, 60, 0, 0)], dtype=ARC),
    )
    graph.nearest = lambda access, metric, backwards=False: np.array(
        [1 if backwards else np.inf, 0, np.inf, np.inf, np.inf]
    )
    census = survey["junction_census"](graph)
    assert json.loads(json.dumps(census)) == {
        "road_junctions": 2,
        "isolated_junction_slots": 2,
        "isolated_zero_coordinates": 1,
        "isolated_turn_states": 1,
    }
    counts = survey["coverage"](graph, distance_table(), {1: 0}, 10, 0.1)
    assert counts["40/-100"]["isolated_slots"] == counts["0/0"]["isolated_slots"] == 1
    assert counts["40/-100"]["reach_20"] == counts["40/-101"]["reach_20"] == 1
    assert counts["40/-100"]["junctions"] == counts["40/-101"]["junctions"] == 1
    assert counts["0/0"]["junctions"] == 0
    graph.nearest = lambda *a, **k: np.array([np.inf, np.inf, 0, np.inf, np.inf])
    with pytest.raises(ValueError, match="isolated charger"):
        survey["coverage"](graph, distance_table(), {2: 0}, 10, 0.1)


def test_survey_counts_compatible_ac_and_shortest_driveway(monkeypatch):
    from probabling.continent.stations import Station

    monkeypatch.syspath_prepend("scripts/continent")
    evaluate = runpy.run_path("scripts/continent/charger_access.py")["evaluate"]
    monkeypatch.setitem(
        evaluate.__globals__, "coverage", lambda graph, table, access, *rest: access
    )
    sites = [
        Station(
            str(node),
            node,
            7 if plug in ("nacs-ac", "j1772") else 50,
            meters,
            0,
            0,
            plug,
            "",
            "US",
        )
        for node, meters, plug in (
            (0, 100, "ccs"),
            (1, 200, "nacs"),
            (2, 300, "chademo"),
            (3, 10, "j1772"),
            (4, 10, "nacs-ac"),
            (0, 20, "j1772"),
        )
    ]
    for mode in ("normal", "range"):
        dc = evaluate(None, sites, "id4", mode)
        mixed = evaluate(None, sites, "id4", mode, ac_kw=6.6)
        assert set(dc) == {0} and set(mixed) == {0, 3}
        assert mixed[0] == pytest.approx(dc[0] / 5)
        assert evaluate(None, sites, "id4", mode, ac_kw=11) == mixed
        assert set(evaluate(None, sites, "model3", mode, ac_kw=6.6)) == {1, 4}
        assert set(evaluate(None, sites, "leaf", mode, ac_kw=6.6)) == {0, 2, 3}
        heated = evaluate(None, sites, "id4", mode, hvac_kw=2.2, ac_kw=6.6)
        assert heated.keys() == mixed.keys()
        assert all(heated[node] > mixed[node] for node in mixed)
    with pytest.raises(ValueError, match="Level 2"):
        evaluate(None, sites, "id4", "range", ac_kw=0)


def test_results_join_and_compressed_inputs(tmp_path):
    module = runpy.run_path("scripts/continent/coverage.py")
    summary = {"curves": ["id4", "leaf"], "samples": 512, "pairs": 1, "requests": 2}
    (tmp_path / "grid.json").write_text(json.dumps(summary))
    with gzip.open(tmp_path / "grid-roads.csv.gz", "wt") as roads:
        roads.write("id,road_check\n49/-120,equal\n")
    grid = tmp_path / "grid.csv"
    grid.write_text(
        "id,region,curve,status,ms,km,minutes,score,stops\n"
        "49/-120,pair,id4,ok,89.345,45,38,33.2,0\n"
    )
    with pytest.raises(ValueError, match="Incomplete"):
        module["collect"](tmp_path)
    with grid.open("a") as out:
        out.write("49/-120,pair,leaf,search_exhausted,96,,,,\n")
    (tmp_path / "limit-cells.csv").write_text(
        "id,arcs,train,test,unknown,capped_mae_kmh,capped_above_limit_rate\n"
        "49/-120,150,80,20,50,5.1,0.12\n"
    )
    data = module["collect"](tmp_path)
    assert data["limits"]["49/-120"] == [80, 20, 50, 5.1, 12.0]
    y, x, kind, check, rows = data["cells"][0]
    assert (y, x, kind, check) == (49, -120, "pair", "equal")
    assert rows["id4"][1:5] == [45, 38, 33.2, 0]
    assert rows["leaf"][1:5] == [None] * 4
    with grid.open("a") as out:
        out.write("49/-120,pair,leaf,ok,111,100,100,88,0\n")
    with pytest.raises(ValueError, match="Duplicate"):
        module["collect"](tmp_path)


def test_access_can_have_junctions_with_no_incoming_roads(tmp_path, monkeypatch):
    from probabling.charging import CURVES

    monkeypatch.syspath_prepend("scripts/continent")
    writer = runpy.run_path("scripts/continent/charger_access.py")["write_results"]
    collect = runpy.run_path("scripts/continent/coverage.py")["charging"]
    meta = {
        "graph": {"arcs": 1, "junctions": 2},
        "stations_sha256": "digest",
        "terrain": True,
        "confidence": 0.999,
        "deviation_km": 10,
    }
    summary = {**meta, "uses_terrain": True, "curves": list(CURVES)}
    node = {
        "junctions": 1,
        "connected": 1,
        "reach_3": 0,
        "reach_20": 1,
        "reach_80": 1,
        "reach_100": 1,
        "reach_80_deviation": 0,
        "arcs": 0,
        "full_arcs": 0,
        "deviation_arcs": 0,
        "dm": 0,
        "full_dm": 0,
        "deviation_dm": 0,
    }
    link = {**node, "arcs": 1, "full_arcs": 1, "dm": 100, "full_dm": 100}
    rows = {
        (car, mode): {"40/-100": node, "40/-101": link}
        for car in CURVES
        for mode in ("normal", "range")
    }
    writer(tmp_path, rows, meta)
    info = collect(tmp_path, summary, {"40/-101": None})
    assert info["confidence"] == 0.999
    cells, fields = info["cells"], info["fields"]
    assert cells["40/-100"]["leaf"]["range"][fields["arcs"]] == 0
    assert cells["40/-101"]["id4"]["normal"][fields["dm"]] == 100
    heated = tmp_path / "heating"
    heated.mkdir()
    less = {
        key: {k: dict(v, reach_20=0) for k, v in records.items()}
        for key, records in rows.items()
    }
    writer(heated, less, dict(meta, hvac_kw=2.2))
    both = collect(tmp_path, summary, {"40/-101": None})
    assert both["hvac_kw"] == 0 and both["heating"]["hvac_kw"] == 2.2
    for data, n in [(both, 1), (both["heating"], 0)]:
        assert data["cells"]["40/-100"]["leaf"]["normal"][fields["reach_20"]] == n
    for change in ({"confidence": 0.98}, {"hvac_kw": 0}):
        writer(heated, less, {**meta, "hvac_kw": 2.2, **change})
        with pytest.raises(ValueError, match="matching inputs"):
            collect(tmp_path, summary, {})
    for field, number, message in [
        ("connected", 0, "connectivity"),
        ("reach_3", 1, "coverage"),
    ]:
        for records in less.values():
            records["40/-100"][field] = number
        writer(heated, less, dict(meta, hvac_kw=2.2))
        with pytest.raises(ValueError, match=message):
            collect(tmp_path, summary, {})
        for records in less.values():
            records["40/-100"][field] = node[field]
    writer(heated, less, dict(meta, hvac_kw=2.2))
    ac = tmp_path / "ac"
    ac_heating = tmp_path / "ac-heating"
    ac.mkdir()
    ac_heating.mkdir()
    plugs = {k: "nacs-ac" if k == "model3" else "j1772" for k in CURVES}
    supply = dict(meta, ac_kw=6.6, stations_ac_sha256="ac-digest", ac_connectors=plugs)
    more = {
        key: {k: dict(v, reach_3=1) for k, v in records.items()}
        for key, records in rows.items()
    }
    writer(ac, more, supply)
    writer(ac_heating, rows, dict(supply, hvac_kw=2.2))
    combined = collect(tmp_path, summary, {})["ac"]
    assert combined["ac_connectors"] == plugs == combined["heating"]["ac_connectors"]
    for data, n in [(combined, 1), (combined["heating"], 0)]:
        assert data["ac_kw"] == 6.6
        assert data["cells"]["40/-100"]["leaf"]["range"][fields["reach_3"]] == n
    for change in (
        {"ac_kw": 8},
        {"ac_connectors": {}},
        {"stations_ac_sha256": "wrong"},
        {"hvac_kw": 3},
    ):
        writer(ac_heating, rows, {**supply, "hvac_kw": 2.2, **change})
        with pytest.raises(ValueError, match="matching inputs"):
            collect(tmp_path, summary, {})
    writer(ac_heating, rows, dict(supply, hvac_kw=2.2))
    writer(ac, less, supply)
    with pytest.raises(ValueError, match="Level 2 coverage"):
        collect(tmp_path, summary, {})
    writer(ac, more, supply)
    with pytest.raises(ValueError, match="different inputs"):
        collect(tmp_path, dict(summary, stations_sha256="changed"), {})
    with pytest.raises(ValueError, match="missing grid cells"):
        collect(tmp_path, summary, {"40/-110": None})
    csv_path = tmp_path / "charger-access.csv.gz"
    lines = gzip.decompress(csv_path.read_bytes()).splitlines(keepends=True)
    for replacement, error in [
        (lines[:-1], "Incomplete"),
        ([*lines, lines[-1]], "Duplicate"),
        ([lines[0], *(line for line in lines[1:] if b"40/-101" in line)], "totals"),
    ]:
        csv_path.write_bytes(gzip.compress(b"".join(replacement)))
        with pytest.raises(ValueError, match=error):
            collect(tmp_path, summary, {})


def test_depleted_trips_require_the_same_pairs_and_charging_inputs(tmp_path):
    read = runpy.run_path("scripts/continent/coverage.py")["depleted_trips"]
    summary = json.loads(Path("benchmarks/north-america/grid.json").read_bytes())
    summary.update(curves=["leaf"], pairs=1, requests=1)
    cells = {"42/-83": [42, -83, "pair"]}
    assert read(tmp_path, summary, cells) is None
    (tmp_path / "ac").mkdir()
    (tmp_path / "ac/charger-access.json").write_text('{"stations_ac_sha256":"ac"}')
    header = "id,region,curve,status,ms,km,minutes,score,stops,ac_stops\n"
    for label, kw, row in [
        ("dc", None, "42/-83,pair,leaf,range_unreachable,20,,,,,\n"),
        ("ac", 6.6, "42/-83,pair,leaf,ok,76,80,150,130,2,1\n"),
    ]:
        root = tmp_path / "depleted" / label
        root.mkdir(parents=True)
        meta = dict(
            summary, initial_soc=0.2, ac_kw=kw, stations_ac_sha256="ac" if kw else None
        )
        (root / "grid.json").write_text(json.dumps(meta))
        (root / "grid.csv").write_text(header + row)
    data = read(tmp_path, summary, cells)
    assert data["ac"]["42/-83"]["leaf"][8] == 1
    assert data["dc"]["42/-83"]["leaf"][0] == "range_unreachable"
    for changed in (
        "",
        row + row,
        row.replace("pair", "arc"),
        row.replace("leaf", "id4"),
        row.replace(",2,1", ",0,1"),
    ):
        (root / "grid.csv").write_text(header + changed)
        with pytest.raises(ValueError):
            read(tmp_path, summary, cells)
    (root / "grid.csv").write_text(header + row)
    for change in (
        {"seed": 0},
        {"ac_kw": 11},
        {"stations_ac_sha256": "changed"},
        {"initial_soc": 0.8},
        {"via_minutes": 0},
    ):
        (root / "grid.json").write_text(json.dumps({**meta, **change}))
        with pytest.raises(ValueError, match="Different settings"):
            read(tmp_path, summary, cells)
