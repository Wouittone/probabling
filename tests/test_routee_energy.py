"""Reproduce the external model inputs without requiring the optional forests."""

import json
import runpy
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ARC, SIGNAL, cost


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/routee_energy.py")


def roads():
    return np.array(
        [
            (0, 10000, 1, 0, 100, 0, -25),
            (1, 10000, 2, 0, 100, 0, -25),
            (2, 10000, 3, 0, 100, SIGNAL, -25),
            (2, 5000, 4, 0, 100, SIGNAL, 25),
            (3, 5000, 5, 6, 40, 0, 10),
        ],
        dtype=ARC,
    )


def test_unique_inputs_preserve_physical_units_and_signal_delays(study):
    d = Driving(Trip(curve="model3"))
    arcs = roads()
    subset, inverse = study["representatives"](arcs)
    assert len(subset) == 4 and inverse[0] == inverse[1]
    distance, speed, grade = study["features"](d, arcs, "normal")
    np.testing.assert_allclose(distance, np.array([1, 1, 1, 0.5, 0.5]) / 1.609344)
    np.testing.assert_allclose(grade, [-2.5, -2.5, -2.5, 2.5, 1.0])
    np.testing.assert_allclose(distance * 60 / speed, cost(d.time, arcs))
    assert speed[3] < speed[2] < speed[0] < 100 / 1.609344
    for actual, expected in zip(
        study["features"](d, subset, "normal"), (distance, speed, grade), strict=True
    ):
        np.testing.assert_array_equal(actual[inverse], expected)
    unique = arcs.copy()
    unique["dm"][1] = 2**32 - 1
    assert len(study["representatives"](unique)[0]) == len(arcs)


def test_grouped_network_includes_negative_values_and_repeated_roads(study, tmp_path):
    arcs = roads()
    network = SimpleNamespace(
        arcs=arcs,
        stats={"arcs": len(arcs)},
        coords=np.array([[39, -80], [40, -79], [40, -79], [39, -80]], dtype="i4")
        * 10_000_000,
    )
    drivers = {curve: Driving(Trip(curve=curve)) for curve in study["MODELS"]}
    sizes = []

    def estimate(distance, speed, grade):
        sizes.append(len(distance))
        return distance * np.where(grade < 0, -0.01, 2.0) - 0.0001 * speed

    parts = study["survey"](
        network, drivers, {k: estimate for k in drivers}, 0, len(arcs)
    )
    assert sizes == [4, 3, 4, 3]
    result = study["write"](tmp_path, network, parts, {})
    assert (tmp_path / "energy.csv.gz").exists()
    for curve, d in drivers.items():
        profile = result["profiles"][curve]
        total = profile["all"]
        assert total["arcs"] == 5 and total["dm"] == 40_000
        assert profile["cells"] == 2 and profile["classes"]["motorway"]["arcs"] == 4
        assert total["normal_negative_arcs"] == total["eco_negative_arcs"] == 3
        assert (
            total["normal_negative_dm"] == 30_000 and total["normal_above_dm"] == 10_000
        )
        assert (
            total["changed_arcs"] == 4
            and total["changed_dm"] == total["opposite_dm"] == 35000
        )
        expected = study["observations"](d, estimate, arcs)
        for column, values in expected.items():
            assert total[column] == pytest.approx(values.sum(), abs=1e-8)
    with pytest.raises(ValueError, match="Invalid RouteE"):
        study["observations"](d, lambda dist, *args: np.full(len(dist), np.nan), arcs)
    parts["leaf"]["roads"]["0"] = Counter(parts["leaf"]["roads"]["0"])
    parts["leaf"]["roads"]["0"]["dm"] -= 1
    with pytest.raises(ValueError, match="Inconsistent"):
        study["write"](tmp_path, network, parts, {})


@pytest.fixture
def field(monkeypatch):
    pytest.importorskip("scipy")
    pytest.importorskip("openpyxl")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/routee_field.py")


def test_field_models_share_trips_and_keep_regenerative_links(field, monkeypatch):
    from datetime import timedelta

    driver = Driving(Trip(curve="leaf", departure_hour=8))
    paths = iter([(driver, [0, 3], 8), "snap", (driver, [2], 4)])
    monkeypatch.setitem(
        field["measurements"].__globals__, "route", lambda *args: next(paths)
    )
    trips = [
        SimpleNamespace(when=field["CUTOFF"] + timedelta(days=i), km=3, kwh=0.4)
        for i in (-1, 0, 0)
    ]
    network = SimpleNamespace(arcs=roads())
    excluded = Counter()

    def predictor(miles, mph, grade):
        np.testing.assert_allclose(grade, [-2.5, 2.5, -2.5])
        np.testing.assert_allclose(
            miles * 60 / mph, cost(driver.time, network.arcs[[0, 3, 2]])
        )
        return np.array([-0.01, 0.1, 0.02])

    a, b = field["measurements"](network, trips, excluded, predictor)
    assert excluded == {"snap": 1}
    assert a["train"] and not b["train"]
    assert (a["km"], b["km"]) == (1.5, 1)
    assert (a["routee"], b["routee"]) == pytest.approx((0.09, 0.02))
    assert a["planner"] == cost(driver.energy["normal"], network.arcs[[0, 3]]).sum()


def test_scales_use_all_early_drives_and_no_late_measurements(field):
    records = [
        {
            "train": i < 2,
            "km": km,
            "obs_km": 5,
            "obs_kwh": kwh,
            "planner": 1,
            "routee": 2,
        }
        for i, (km, kwh) in enumerate([(5, 1), (10, 2), (5, 1), (7, 3)])
    ]
    result = field["evaluate"](records)
    assert result["fit"] == {
        "kwh_per_km": 0.3,
        "planner_factor": 1.5,
        "routee_factor": 0.75,
    }
    test = result["all_routed"]["predictions"]
    assert test["constant_rate"]["kwh"] == pytest.approx(3.6)
    assert test["routee_scaled"] == test["planner_scaled"]
    assert test["planner"]["mae"] == 1 and test["planner"]["bias"] == -1
    assert test["planner"]["p95_absolute"] == 1.9
    matched = result["distance_within_10pct"]
    assert (
        matched["test"] == 1 and matched["predictions"]["routee_scaled"]["bias"] == 0.5
    )
    records[-1]["obs_kwh"] = 100
    assert field["evaluate"](records)["fit"] == result["fit"]
    with pytest.raises(ValueError, match="Both fit"):
        field["evaluate"](records[:2])


def test_published_field_predictions_match_existing_paths_and_observations(study):
    root = Path("benchmarks")
    previous = json.loads((root / "field.json").read_bytes())
    report = json.loads((root / "north-america/routee/field.json").read_bytes())
    for key in ("source", "graph", "terrain", "total", "excluded", "first_test_day"):
        assert report[key] == previous[key]
    assert report["release"] == study["RELEASE"]
    assert report["library_revision"] == study["REVISION"]
    name, metadata, forest = study["MODELS"]["leaf"]
    assert report["model"] == name
    assert report["sha256"] == {"metadata.json": metadata, "model.onnx": forest}
    fit = report["fit"]
    assert report["train"] == previous["all_routed"]["train"] == 228
    assert round(fit["kwh_per_km"], 6) == previous["all_routed"]["fit"]["kwh_per_km"]
    for group in ("all_routed", "distance_within_10pct"):
        panel, old = report[group], previous[group]
        assert panel["test"] == old["test"]
        assert round(panel["measured_km"], 1) == old["test_measured_km"]
        predictions = panel["predictions"]
        assert predictions["constant_rate"]["kwh"] == pytest.approx(
            fit["kwh_per_km"] * panel["routed_km"], abs=4e-6
        )
        for key in ("planner", "routee"):
            assert predictions[key + "_scaled"]["kwh"] == pytest.approx(
                fit[key + "_factor"] * predictions[key]["kwh"], abs=2e-6
            )
        for p in predictions.values():
            difference = p["kwh"] - panel["measured_kwh"]
            assert p["bias"] == pytest.approx(difference / panel["test"], abs=6e-7)
            assert p["bias_pct"] == pytest.approx(
                100 * difference / panel["measured_kwh"], abs=6e-5
            )
            assert abs(p["bias"]) <= p["mae"] <= p["p95_absolute"]
        for field in ("mae", "bias_pct"):
            places = 4 if field == "mae" else 2
            assert (
                round(predictions["planner"][field], places)
                == old["battery_kwh"]["default"][field]
            )
    # The earlier sensitivity analysis refit a rate on a smaller subset.
    # Only the full population used the same reference rate in both studies.
    rate = report["all_routed"]["predictions"]["constant_rate"]
    assert (
        round(rate["mae"], 4)
        == previous["all_routed"]["battery_kwh"]["constant_rate"]["mae"]
    )


def test_published_road_energy_reconciles_every_vehicle_class_and_cell(study):
    import csv
    import gzip

    from probabling.continent.graph import CLASSES

    root = Path("benchmarks/north-america")
    data = root / "routee"
    report = json.loads((data / "energy.json").read_bytes())
    audit = json.loads((root / "audit.json").read_bytes())
    graph = audit["graph"]
    assert report["graph"] == graph and report["terrain"]
    assert report["library_revision"] == study["REVISION"]
    assert report["release"] == study["RELEASE"]
    assert report["models"] == {k: v[0] for k, v in study["MODELS"].items()}
    assert report["hour"] == 12 and report["reach"] == 0.999
    assert report["energy_multiplier"] == Driving(Trip(curve="leaf")).factor
    profiles = report["profiles"]
    assert profiles.keys() == study["MODELS"].keys()
    with gzip.open(root / "charger-access.csv.gz", "rt") as file:
        roads = {
            r["id"]: (int(r["arcs"]), int(r["dm"]))
            for r in csv.DictReader(file)
            if r["curve"] == "leaf" and r["mode"] == "normal"
        }
    cells = {curve: {} for curve in profiles}
    with gzip.open(data / "energy.csv.gz", "rt") as file:
        for record in csv.DictReader(file):
            curve, cell = record.pop("curve"), record.pop("id")
            assert cell not in cells[curve]
            row = {
                k: float(v) if k.endswith("_kwh") else int(v) for k, v in record.items()
            }
            assert (row["arcs"], row["dm"]) == roads[cell]
            cells[curve][cell] = row
    for name, profile in profiles.items():
        total = profile["all"]
        assert total["arcs"] == graph["arcs"]
        assert profile["cells"] == len(roads) == 2539
        assert cells[name].keys() == roads.keys()
        assert profile["classes"].keys() == set(CLASSES)
        for road, counts in profile["classes"].items():
            assert counts["dm"] / 10000 == pytest.approx(
                audit["audit"]["km_per_class"][road], abs=0.051
            )
        recorded = audit["audit"]["model_kwh_per_100_directed_km"][name]
        for mode in ("normal", "eco"):
            kwh_per_100 = total[mode + "_planner_kwh"] * 1_000_000 / total["dm"]
            assert kwh_per_100 == pytest.approx(recorded[mode], abs=0.000051)
        for group in (profile["classes"], cells[name]):
            summed = Counter()
            for row in group.values():
                summed.update(row)
                assert 0 <= row["opposite_dm"] <= row["changed_dm"] <= row["dm"]
                assert 0 <= row["changed_arcs"] <= row["arcs"]
                for mode in ("normal", "eco"):
                    assert 0 <= row[mode + "_negative_arcs"] <= row["arcs"]
                    assert 0 <= row[mode + "_negative_dm"] <= row["dm"]
                    assert (
                        0
                        <= row[mode + "_above_dm"]
                        <= row["dm"] - row[mode + "_negative_dm"]
                    )
                    planner = row[mode + "_planner_kwh"]
                    external = row[mode + "_routee_kwh"]
                    assert planner > 0
                    assert row[mode + "_absolute_kwh"] + 2e-8 >= abs(planner - external)
                for model in ("planner", "routee"):
                    delta = row[f"normal_{model}_kwh"] - row[f"eco_{model}_kwh"]
                    assert row[model + "_saving_kwh"] == pytest.approx(delta, abs=2e-8)
                    if row["changed_dm"] == 0:
                        assert delta == 0
            assert summed.keys() == total.keys()
            for key, value in total.items():
                if key.endswith("_kwh"):
                    assert summed[key] == pytest.approx(
                        value, rel=1e-12, abs=len(group) * 1e-8
                    )
                else:
                    assert summed[key] == value
    for cell in roads:
        for k in ("changed_dm", "changed_arcs"):
            assert cells["leaf"][cell][k] == cells["model3"][cell][k]
