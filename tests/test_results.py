"""Audit the published results from the small files shipped in a checkout."""

import csv
import gzip
import json
from collections import Counter
from itertools import product
from pathlib import Path

import numpy as np
import pytest

from probabling.charging import CURVES

DATA = Path("benchmarks/north-america")


def read(path):
    with path.open() if path.exists() else gzip.open(str(path) + ".gz", "rt") as stream:
        return list(csv.DictReader(stream))


def load(path):
    return json.loads(path.read_bytes())


def test_calibration_partition_and_audit_cover_same_graph():
    audit = load(DATA / "audit.json")
    graph = audit["graph"]
    fit = audit["limits"]
    terrain = load(DATA / "terrain.json")
    cells = read(DATA / "limit-cells.csv")
    pairs = read(DATA / "pairs.csv")
    assert (
        len(cells) == fit["one_degree_cells"] == len(pairs) == audit["cells_with_pair"]
    )
    assert {r["id"] for r in cells} == {
        f"{r['latitude']}/{r['longitude']}" for r in pairs
    }
    assert graph["arcs"] == audit["audit"]["checked_arcs"] == terrain["arcs"]
    assert (
        graph["junctions"] + graph["turn_states"]
        == audit["audit"]["checked_vertices"]
        == terrain["vertices"]
    )
    assert graph["missing_refs"] == 0
    assert sum(int(r["arcs"]) for r in cells) == graph["arcs"] == fit["directed_arcs"]
    for column, summary in [
        ("train", "training"),
        ("test", "test"),
        ("unknown", "no_numeric_limit"),
    ]:
        assert sum(int(r[column]) for r in cells) == fit[summary]
    for r in cells:
        assert sum(int(r[x]) for x in ("train", "test", "unknown")) == int(r["arcs"])
    held_out = [r for r in cells if int(r["test"])]
    assert len(held_out) == fit["cells_with_holdout"]
    for metric in (
        "default_mae_kmh",
        "median_mae_kmh",
        "capped_mae_kmh",
        "default_above_limit_rate",
        "capped_above_limit_rate",
    ):
        avg = sum(float(r[metric]) * int(r["test"]) for r in held_out) / fit["test"]
        assert avg == pytest.approx(fit[metric], abs=1e-6)


def check_summary(summary, rows):
    ok = [r for r in rows if r["status"] == "ok"]
    assert len(rows) == summary["requests"]
    assert Counter(r["status"] for r in rows) == summary["statuses"]
    assert (
        Counter(r["range_status"] for r in rows if r.get("range_status"))
        == summary["range_search"]
    )
    assert sum(int(r["stops"]) > 0 for r in ok) == summary["with_charging"]
    assert max((int(r["stops"]) for r in ok), default=None) == summary["max_stops"]
    beyond = [r for r in ok if r["direct_status"] == "range"]
    assert len(beyond) == summary["recovered_beyond_direct_range"]
    assert sum(int(r["stops"]) > 0 for r in beyond) == summary["stopped_for_range"]
    ms = np.percentile([float(r["ms"]) for r in rows], [50, 95, 100])
    np.testing.assert_allclose(
        ms, summary["ms_p50_p95_max_including_failures"], rtol=0, atol=0.000501
    )
    if ok:
        replay = np.mean([float(r["replay_on_time_at_p95"]) for r in ok])
        assert replay == pytest.approx(
            summary["mean_replay_on_time_at_p95"], abs=1.1e-6
        )
    if "weather" in summary:
        stats = summary["weather"]
        assert stats["independent_replays"] == len(ok)
        p = [float(r["replay_reach"]) for r in ok]
        assert min(p) == pytest.approx(stats["lowest_replay_reach"], abs=5.1e-7)
        assert np.mean(p) == pytest.approx(stats["mean_replay_reach"], abs=5.1e-7)
        assert stats["below_requested_reach_on_replay"] == sum(
            r["replay_passed"] == "False" for r in ok
        )
        for field in ("minutes_sd", "kwh_sd"):
            np.testing.assert_allclose(
                np.percentile([float(r[field]) for r in ok], [50, 95, 100]),
                stats[field + "_p50_p95_max"],
                atol=0.000501,
                rtol=0,
            )
    for name in ("normal", "full", "fixed80"):
        result = summary["comparisons"][name]
        col = name + "_score"
        gains = [float(r[col]) - float(r["score"]) for r in beyond if r.get(col)]
        assert len(gains) == result["jointly_feasible_beyond_direct_range"]
        # Rows round costs to six decimals. Borderline wins are ambiguous.
        assert (
            sum(v > 0.010001 for v in gains)
            <= result["lower_by_over_one_cent"]
            <= sum(v > 0.009999 for v in gains)
        )
        if gains:
            assert min(gains) >= -1.1e-6
            assert np.median(gains) == pytest.approx(
                result["median_eur_saved"], abs=0.000502
            )
        else:
            assert result["median_eur_saved"] is None


@pytest.mark.parametrize(
    "suite",
    [
        "urban",
        "low-soc/urban",
        "trips",
        "grid",
        "long",
        "holdout/low-soc/urban",
        "holdout/trips",
        "weather/grid",
        "weather/urban",
        "weather/holdout/urban",
        "weather/low-soc/urban",
        "weather/holdout/low-soc/urban",
        "weather/trips",
        "weather/holdout/trips",
        "weather/long",
        "weather/guard/urban",
        "weather/guard/holdout/urban",
        "weather/guard/low-soc/urban",
    ],
)
def test_results_match_each_measurement_and_endpoint(suite):
    prefix = DATA / suite
    meta = load(prefix.with_suffix(".json"))
    rows = read(prefix.with_suffix(".csv"))
    roads = read(prefix.with_name(prefix.name + "-roads.csv"))
    assert meta["graph"] == load(DATA / "audit.json")["graph"]
    assert meta["stations_sha256"] == load(DATA / "urban.json")["stations_sha256"]
    assert meta["samples"] == 4096 and meta["seed"] == 42
    weather = suite.startswith("weather/")
    if weather:
        from dataclasses import asdict

        from probabling.continent.weather import Conditions

        assert meta["conditions"] == asdict(Conditions())
        assert "weather" in meta
        suite = suite.removeprefix("weather/")
        if suite.startswith("guard/"):
            assert meta["reach_margin_se"] == 3
            suite = suite.removeprefix("guard/")
    held_out = suite.startswith("holdout/")
    assert meta.get("holdout", False) == held_out
    assert meta.get("initial_soc", 0.8) == (0.03 if "low-soc" in suite else 0.8)
    if suite == "grid":
        pairs = read(DATA / "pairs.csv")
        keys = {f"{r['latitude']}/{r['longitude']}": r["kind"] for r in pairs}
    else:
        directory = DATA.parent / "holdout" if held_out else DATA.parent
        pairs = read(directory / (prefix.name + ".csv"))
        keys = {r["id"]: r["region"] for r in pairs}
    assert meta["pairs"] == len(keys) == len(pairs) == len(roads)
    assert {r["id"] for r in roads} == set(keys)
    assert Counter(r["road_check"] for r in roads) == meta["road_checks"]
    assert all(r["road_check"] in ("equal", "disconnected") for r in roads)
    disconnected = {r["id"] for r in roads if r["road_check"] == "disconnected"}
    assert len(rows) == len(keys) * len(CURVES)
    assert {(r["id"], r["curve"]) for r in rows} == set(product(keys, CURVES))
    check_summary(meta, rows)
    for curve in CURVES:
        check_summary(meta["profiles"][curve], [r for r in rows if r["curve"] == curve])
    for r in rows:
        assert keys[r["id"]] == r["region"]
        assert (r["id"] in disconnected) == (r["status"] == "disconnected")
        if r["status"] != "ok":
            assert not r["score"] and not r["reach"] and not r["stops"]
            assert not int(r["frontier"])
            continue
        assert 1 <= int(r["frontier"]) <= 3
        assert 0.999 <= float(r["reach"]) <= 1
        if weather:
            if meta.get("reach_margin_se"):
                assert 0.999 <= float(r["reach_after_margin"]) <= float(r["reach"])
            assert r["replay_passed"] in ("True", "False")
            if float(r["replay_reach"]) != 0.999:  # CSV rounds to six decimals.
                assert (float(r["replay_reach"]) > 0.999) == (
                    r["replay_passed"] == "True"
                )
            for name in (
                "reach_mc_se",
                "replay_reach_mc_se",
                "minutes_sd",
                "kwh_sd",
                "generalized_sd",
                "euros_sd",
            ):
                assert 0 <= float(r[name]) < np.inf
            drive, pause, total = (
                float(r[key]) for key in ("drive_sd", "pause_sd", "minutes_sd")
            )
            assert abs(drive - pause) - 2e-6 <= total <= drive + pause + 2e-6
        assert 0 <= float(r["p50"]) <= float(r["p95"])
        assert 0 <= float(r["assumed_limit_km"]) <= float(r["km"]) + 1e-6
        if r.get("minimum_stops"):
            assert int(r["stops"]) >= int(r["minimum_stops"])
        for name in (
            "km",
            "minutes",
            "drive",
            "pause",
            "kwh",
            "charge",
            "stops",
            "euros",
        ):
            assert float(r[name]) >= 0
        assert float(r["drive"]) + float(r["pause"]) == pytest.approx(
            float(r["minutes"]), abs=2e-6
        )
        total = float(r["euros"]) + meta["vot"] * float(r["minutes"])
        assert total == pytest.approx(float(r["generalized"]), abs=2e-6)
        assert total + float(r["penalty"]) == pytest.approx(float(r["score"]), abs=3e-6)
        if int(r["stops"]) == 0:
            assert float(r["pause"]) == float(r["charge"]) == 0


def verify_reference_scores(rows, report):
    assert report["requests"] == len(rows)
    outcomes = Counter(
        (bool(r["planner_score"]), bool(r["reference_score"])) for r in rows
    )
    for key, name in [
        ((True, True), "both"),
        ((False, False), "neither"),
        ((True, False), "planner_only"),
        ((False, True), "reference_only"),
    ]:
        assert outcomes[key] == report[name]
    deltas, gaps = [], []
    for r in rows:
        if not (r["planner_score"] and r["reference_score"]):
            continue
        left, right = float(r["planner_score"]), float(r["reference_score"])
        deltas.append(round(left - right, 6))
        gaps.append(100 * (left / right - 1))
    assert sum(x < -0.01 for x in deltas) == report["planner_lower_over_one_cent"]
    assert sum(x > 0.01 for x in deltas) == report["reference_lower_over_one_cent"]
    assert sum(abs(x) <= 0.01 for x in deltas) == report["within_one_cent"]
    if gaps:
        np.testing.assert_allclose(
            np.percentile(gaps, [0, 50, 95, 100]),
            report["planner_gap_pct_p0_p50_p95_max"],
            atol=0.000051,
            rtol=0,
        )
    else:
        assert report["planner_gap_pct_p0_p50_p95_max"] is None


@pytest.mark.parametrize(
    ("folder", "method"),
    [
        ("", "one-stop"),
        ("holdout", "one-stop"),
        ("", "battery-dijkstra"),
        ("holdout", "battery-dijkstra"),
        ("weather", "battery-dijkstra"),
        ("weather", "one-stop"),
        ("weather/holdout", "battery-dijkstra"),
    ],
)
def test_independent_ev_references_match_frozen_requests(folder, method):
    root = DATA / folder
    source = "low-soc/urban" if method == "one-stop" else "trips"
    meta = load(root / f"{source}.json")
    report = load(root / f"{method}.json")
    rows = read(root / f"{method}.csv")
    planned = {(r["id"], r["curve"]): r for r in read(root / f"{source}.csv")}
    assert report["method"] == method
    assert report.get("conditions") == meta.get("conditions")
    if "conditions" in report:
        assert report["replay_below_reach"] == sum(
            r["replay_passed"] == "False" for r in rows
        )
        assert report["weather_rejected"] == sum(
            r.get("weather_rejected") == "True" for r in rows
        )
    for key in (
        "holdout",
        "graph",
        "stations_sha256",
        "initial_soc",
        "samples",
        "curves",
        "seed",
        "vot",
        "departure_hour",
        "risk",
        "uses_terrain",
        "stop_limit",
        "power_factor",
        "consumption_factor",
        "energy_sigma",
    ):
        assert report[key] == meta[key]
    assert len(rows) == len(planned) == meta["requests"]
    assert {(r["id"], r["curve"]) for r in rows} == set(planned)
    for r in rows:
        original = planned[r["id"], r["curve"]]
        assert original["score"] == r["planner_score"]
        assert original["direct_status"] == r["direct_status"]
        if not r["reference_score"]:
            assert not r["reference_reach"] and not r["stations"]
            continue
        assert int(r["reference_stops"]) == len(r["stations"].split())
        if method == "one-stop":
            assert int(r["reference_stops"]) <= 1
        assert 0.999 <= float(r["reference_reach"]) <= 1
        if "conditions" in report:
            assert 0 <= float(r["reference_minutes_sd"]) < np.inf
            assert 0 <= float(r["reference_reach_mc_se"]) <= 1
            assert (float(r["replay_reach"]) + 1e-12 >= 0.999) == (
                r["replay_passed"] == "True"
            )
            assert 0 <= float(r["replay_score"]) < np.inf
        generalized = float(r["reference_cash"]) + meta["vot"] * float(
            r["reference_minutes"]
        )
        assert abs(float(r["reference_score"]) - generalized) <= 1.5e-6
    verify_reference_scores(rows, report["all"])
    verify_reference_scores(
        [r for r in rows if r["direct_status"] == "range"],
        report["beyond_direct_range"],
    )
    assert report["total_sites"] == sum(int(r["sites"]) for r in rows)


def test_five_folds_and_distance_weighting_reproduce_every_labeled_cell():
    audit = load(DATA / "audit.json")["limits"]
    report = load(DATA / "limit-folds.json")
    rows = read(DATA / "limit-folds.csv")
    cells = {r["id"]: r for r in read(DATA / "limit-cells.csv")}
    folds = report["folds"]
    assert report["arcs"] == audit["directed_arcs"]
    assert report["cells"] == len(cells)
    assert len(folds) == 5 and folds[0]["known_arcs"] == audit["test"]
    assert report["all"]["known_arcs"] == audit["training"] + audit["test"]
    assert report["cells_with_labels"] == sum(
        int(c["train"]) + int(c["test"]) > 0 for c in cells.values()
    )
    for k in ("known_arcs", "known_dm"):
        assert report["all"][k] == sum(fold[k] for fold in folds)
    methods = {"default", "median", "local_p10", "capped", "no_local"}
    assert len(rows) == len(methods) * len(cells)
    for name in methods:
        selected = [r for r in rows if r["method"] == name]
        assert (
            len(selected) == len(cells) and {r["id"] for r in selected} == cells.keys()
        )
        for r in selected:
            c = cells[r["id"]]
            assert int(r["arcs"]) == int(c["arcs"])
            assert int(r["known"]) == int(c["train"]) + int(c["test"])
            assert bool(r["mae_kmh"]) == bool(int(r["known"]))
        for weight, key, column, prefix in [
            ("arc", "known_arcs", "known", ""),
            ("distance", "known_dm", "known_dm", "distance_"),
        ]:
            n = sum(int(r[column]) for r in selected)
            assert n == report["all"][key]
            for metric, actual in report["all"][name][weight].items():
                by_cell = (
                    sum(
                        int(r[column]) * float(r[prefix + metric] or 0)
                        for r in selected
                    )
                    / n
                )
                by_fold = sum(f[key] * f[name][weight][metric] for f in folds) / n
                assert abs(actual - by_cell) < 5.1e-9
                assert abs(actual - by_fold) < 1e-10
    for name in ("default", "median", "capped"):
        for key in ("mae_kmh", "above_limit_rate"):
            if name + "_" + key in audit:
                assert folds[0][name]["arc"][key] == audit[name + "_" + key]


def verify_options(name, baseline, curves, *, ac=False, eco=False):
    """Check that the requested hardware/speed change is the only intervention."""
    source = DATA / baseline
    path = DATA / "options" / name
    reference = load(source.with_suffix(".json"))
    report = load(path.with_suffix(".json"))
    for field in (
        "suite",
        "holdout",
        "graph",
        "stations_sha256",
        "pairs",
        "initial_soc",
        "samples",
        "seed",
        "vot",
        "departure_hour",
        "risk",
        "uses_terrain",
        "landmark_nodes",
        "stop_limit",
        "power_factor",
        "consumption_factor",
        "energy_sigma",
    ):
        assert report[field] == reference[field]
    assert report["curves"] == list(curves)
    assert report["ac_kw"] == (6.6 if ac else None)
    assert report["ac_plug"] is None
    assert report["eco_kmh"] == (80 if eco else None)
    checksum = load(DATA / "options/leaf-ac.json")["stations_ac_sha256"]
    assert checksum and report["stations_ac_sha256"] == (checksum if ac else None)
    rows = read(path.with_suffix(".csv"))
    originals = {
        (r["id"], r["curve"]): r
        for r in read(source.with_suffix(".csv"))
        if r["curve"] in curves
    }
    assert len(rows) == len(originals) == report["pairs"] * len(curves)
    check_summary(report, rows)
    for curve in curves:
        check_summary(
            report["profiles"][curve], [r for r in rows if r["curve"] == curve]
        )
    counts = Counter()
    for r in rows:
        other = originals.pop((r["id"], r["curve"]))
        assert r["road_km"] == other["road_km"]
        if r["status"] != "ok":
            counts["lost" if other["status"] == "ok" else "neither"] += 1
            assert not r["score"]
            continue
        assert float(r["reach"]) >= 0.999
        if ac:
            assert 0 <= int(r["ac_stops"]) <= int(r["stops"])
            assert 0 <= float(r["ac_minutes"]) <= float(r["pause"])
            assert 0 <= float(r["ac_input_kwh"]) * 0.90 <= float(r["charge"]) + 1e-6
            if int(r["ac_stops"]):
                counts["ac"] += 1
            else:
                assert float(r["ac_input_kwh"]) == float(r["ac_minutes"]) == 0
        if other["status"] != "ok":
            counts["gained"] += 1
        else:
            gap = round(float(r["score"]) - float(other["score"]), 6)
            counts["win" if gap < -0.01 else "loss" if gap > 0.01 else "tie"] += 1
    assert not originals
    return counts


def test_changing_speed_or_adding_ac_can_change_the_best_leaf_itinerary():
    assert verify_options("leaf-ac", "trips", ["leaf"], ac=True) == {
        "win": 3,
        "tie": 30,
        "gained": 1,
        "neither": 1,
        "ac": 4,
    }
    assert verify_options("leaf-eco", "trips", ["leaf"], eco=True) == {
        "win": 4,
        "tie": 24,
        "loss": 5,
        "neither": 2,
    }
    assert verify_options("leaf-both", "trips", ["leaf"], ac=True, eco=True) == {
        "win": 5,
        "tie": 24,
        "loss": 4,
        "gained": 1,
        "neither": 1,
        "ac": 3,
    }


def test_level2_urban_outcomes_and_road_checks_on_both_workloads():
    for label, root, expected in [
        ("urban-ac", "", {"win": 5, "tie": 63, "gained": 2, "neither": 10, "ac": 7}),
        (
            "holdout-urban-ac",
            "holdout/",
            {"win": 10, "tie": 64, "gained": 4, "neither": 2, "ac": 14},
        ),
    ]:
        baseline = root + "low-soc/urban"
        assert verify_options(label, baseline, CURVES, ac=True) == expected
        roads = read(DATA / f"options/{label}-roads.csv")
        assert {r["id"]: r["road_check"] for r in roads} == {
            r["id"]: r["road_check"] for r in read(DATA / (baseline + "-roads.csv"))
        }
        assert (
            Counter(r["road_check"] for r in roads)
            == load(DATA / f"options/{label}.json")["road_checks"]
        )


@pytest.mark.parametrize("folder", ["", "heating", "ac", "ac-heating"])
def test_every_road_and_junction_in_the_directed_access_survey(folder):
    report = load(DATA / folder / "charger-access.json")
    assert report.get("hvac_kw", 0) == (2.2 if "heating" in folder else 0)
    mixed = folder.startswith("ac")
    assert report.get("ac_kw") == (6.6 if mixed else None)
    reference = load(DATA / "replacements.json")
    for field in ("ac_connectors", "stations_ac_sha256"):
        assert report.get(field) == (reference[field] if mixed else None)
    audit = load(DATA / "audit.json")
    grid = load(DATA / "grid.json")
    assert report["graph"] == audit["graph"] == grid["graph"]
    assert report["stations_sha256"] == grid["stations_sha256"]
    assert report["confidence"] == 0.999 and report["energy_sigma"] == 0.08
    assert report["terrain"] and report["calibrated_limits"]
    assert report["deviation_km"] == 10
    census = report["census"]
    assert all(v == audit["audit"][k] for k, v in census.items())
    assert (
        census["road_junctions"] + census["isolated_junction_slots"]
        == grid["graph"]["junctions"]
    )
    assert report["outside_road_cells"] == {"0/0": census["isolated_zero_coordinates"]}
    roads = {row["id"]: int(row["arcs"]) for row in read(DATA / "limit-cells.csv")}
    grouped = {}
    areas = {}
    for row in read(DATA / folder / "charger-access.csv"):
        key = row.pop("id")
        series = row.pop("curve"), row.pop("mode")
        values = {k: int(v) for k, v in row.items()}
        totals = grouped.setdefault(series, {})
        assert key not in totals
        totals[key] = values
        assert min(values.values()) >= 0
        assert values["arcs"] == roads.get(key, 0)
        sizes = tuple(values[k] for k in ("arcs", "junctions", "dm", "isolated_slots"))
        assert values["arcs"] or values["junctions"]
        assert sizes == areas.setdefault(key, sizes)
        assert values["reach_3"] <= values["reach_20"] <= values["reach_80"]
        assert values["reach_80_deviation"] <= values["reach_80"] <= values["reach_100"]
        assert values["reach_100"] <= values["connected"] <= values["junctions"]
        for unit in ("arcs", "dm"):
            assert (
                values["deviation_" + unit]
                <= values["full_" + unit]
                <= values["connected_" + unit]
                <= values[unit]
            )
    assert grouped.keys() == set(product(CURVES, ("normal", "range")))
    assert roads.keys() == areas.keys()
    for (curve, mode), records in grouped.items():
        assert records.keys() == areas.keys()
        total = Counter()
        for cell, row in records.items():
            total.update(row)
            other = grouped[curve, "range"][cell]
            for k, v in row.items():
                assert other[k] >= v
                if k.startswith("connected"):
                    assert other[k] == v
        assert dict(total) == report["profiles"][curve][mode]
        assert total["junctions"] == census["road_junctions"]
        assert (
            total["isolated_slots"] + sum(report["outside_road_cells"].values())
            == census["isolated_junction_slots"]
        )
        assert total["arcs"] == grid["graph"]["arcs"]
        assert total["dm"] / 10000 == pytest.approx(
            audit["limits"]["directed_km_including_turn_copies"], abs=0.051
        )
    for mode in ("normal", "range"):
        # These vehicles both use CCS1. Reach depends on the battery
        # and consumption, physical network connectivity does not.
        for cell, counts in grouped["ioniq5", mode].items():
            for field in ("connected", "connected_arcs", "connected_dm"):
                assert counts[field] == grouped["id4", mode][cell][field]


@pytest.mark.parametrize(
    "smaller,larger,same_sites",
    [
        ("heating", "", True),
        ("ac-heating", "ac", True),
        ("", "ac", False),
        ("heating", "ac-heating", False),
    ],
)
def test_paired_coverage_at_each_road_cell(smaller, larger, same_sites):
    left = read(DATA / smaller / "charger-access.csv")
    right = read(DATA / larger / "charger-access.csv")
    fixed = {"curve", "mode", "id", "junctions", "arcs", "dm", "isolated_slots"}
    for a, b in zip(left, right, strict=True):
        assert a.keys() == b.keys()
        for field in a:
            if field in fixed or (same_sites and field.startswith("connected")):
                assert a[field] == b[field]
            else:
                assert int(a[field]) <= int(b[field])


def test_published_shortcut_paths_and_station_sweeps_cover_all_road_workloads():
    rows = read(DATA / "shortcuts/checks.csv")
    known = {
        (r["suite"], r["id"], r["metric"]): r for r in read(DATA / "landmarks.csv")
    }
    keys = {(suite, case) for (suite, case, _) in known}
    roads = ["time", "energy", "generalized", "avoid_tolls", "range"]
    methods = ["access", "approaches", "departures"]
    assert len(rows) == len(keys) * (len(roads) + len(methods))
    assert {(r["suite"], r["id"], r["metric"]) for r in rows} == {
        (suite, case, metric)
        for (suite, case), metric in product(keys, roads + methods)
    }
    for r in rows:
        key = (r["suite"], r["id"])
        assert r["curve"] == known[*key, "time"]["curve"]
        assert float(r["ms"]) >= 0 and float(r["dijkstra_ms"]) >= 0
        assert 0 <= float(r["error"]) <= 1e-8
        if r["metric"] in methods:
            assert int(r["stations"]) >= 0 and r["indexed_first"] in ("True", "False")
            assert not r["weight"]
        else:
            assert int(r["links"]) > 0 and int(r["settled"]) > 0
            assert float(r["weight"]) > 0 and int(r["dijkstra_settled"]) > 0
            if r["metric"] != "range":
                ref = known[*key, r["metric"]]
                assert r["dijkstra_settled"] == ref["dijkstra_settled"]
                assert r["dijkstra_ms"] == ref["dijkstra_ms"]
                assert float(r["weight"]) == pytest.approx(
                    float(ref["weight"]), abs=1.1e-8
                )


def test_indexed_grid_preserves_ev_choices_including_the_repeat_simulation(monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    compare = runpy.run_path("scripts/continent/shortcut_trials.py")
    root = DATA / "shortcuts"
    result = compare["panel"](root, DATA, "grid")
    assert result == load(root / "paired.json")["grid"]
    assert not result["differences"]
    assert result["reference_differences"] == {
        "road_kwh": 8,
        "normal_score": 8,
        "fixed80_score": 8,
        "full_score": 8,
    }
    assert result["both"] == result["replay"]["tied"] == 10049
    rows = read(root / "reduced/grid.csv")
    metadata = load(root / "reduced/grid.json")
    check_summary(metadata, rows)
    first = read(DATA / "grid.csv")
    changed = set()
    for a, b in zip(first, rows, strict=True):
        assert a["id"] == b["id"] and a["curve"] == b["curve"]
        if a["road_kwh"] != b["road_kwh"]:
            changed.add(a["id"])
            assert abs(float(a["normal_score"]) - float(b["normal_score"])) < 0.001
        for field in a:
            if field not in {
                "ms",
                "range_settled",
                "evaluations",
                *result["reference_differences"],
            }:
                assert a[field] == b[field]
    assert changed == {"56/-121", "64/-166"}


@pytest.mark.parametrize("name", ["urban", "depleted", "named", "long"])
def test_indexed_journeys_match_baseline_to_one_cent(name, monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    compare = runpy.run_path("scripts/continent/shortcut_trials.py")
    root = DATA / "shortcuts"
    original, indexed = compare["PANELS"][name]
    result = compare["panel"](root, DATA, name)
    assert result == load(root / "paired.json")[name]
    assert not result["reference_differences"]
    assert result["both"] == result["statuses"]["ok"]
    assert (
        result["original_draws"]["tied"] == result["replay"]["tied"] == result["both"]
    )
    baseline = read(DATA / f"{original}.csv")
    rows = read(root / f"{indexed}.csv")
    meta = load(root / f"{indexed}.json")
    check_summary(meta, rows)
    for curve in CURVES:
        check_summary(meta["profiles"][curve], [r for r in rows if r["curve"] == curve])
    changed = set()
    for first, second in zip(baseline, rows, strict=True):
        diff = {k for k in first if first[k] != second[k]} - {"ms", "range_settled"}
        if diff:
            changed.add((first["id"], first["curve"]))
            assert diff <= {
                "minutes",
                "p95",
                "pause",
                "kwh",
                "charge",
                "euros",
                "generalized",
                "score",
                "ascent_m",
                "descent_m",
                "replay_score_delta",
            }
            for key in diff - {"ascent_m", "descent_m"}:
                assert abs(float(first[key]) - float(second[key])) < 0.001
    assert changed == ({("sf-sunset", "id4")} if name == "depleted" else set())


@pytest.mark.parametrize("cap", [41, 42])
def test_indexed_coast_to_coast_stop_limit_matches_full_search(cap):
    prefix = DATA / f"shortcuts/ceiling{cap}/long"
    meta = load(prefix.with_suffix(".json"))
    leaf = load(DATA / "leaf-cases.json")
    control = leaf["examples"][f"leaf-coast-{cap}"]
    assert meta["stop_limit"] == cap
    assert meta["graph"] == leaf["graph"]
    assert meta["landmark_nodes"] == leaf["landmarks"]
    assert meta["curves"] == ["leaf"] and meta["initial_soc"] == 0.8
    assert meta["stations_sha256"] == leaf["stations_sha256"]
    assert meta["shortcuts"]["planner_queries"] > 0
    rows = read(prefix.with_suffix(".csv"))
    check_summary(meta, rows)
    (row,) = rows
    assert row["id"] == "sf-new-york" and row["curve"] == "leaf"
    assert row["status"] == control["status"]
    assert row["range_status"] == control["range_search"]["status"]
    assert int(row["range_settled"]) < control["range_search"]["settled"]
    if cap == 41:
        assert row["status"] == "stop_limit"
        assert not row["minimum_stops"] and not row.get("score")
    else:
        assert int(row["minimum_stops"]) == int(row["stops"]) == cap
        for field in (
            "km",
            "minutes",
            "drive",
            "pause",
            "euros",
            "score",
            "p95",
            "reach",
        ):
            assert float(row[field]) == control[field]


def verify_sequence_panel(root, name, monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    mod = runpy.run_path("scripts/continent/sequence_trials.py")
    suite, first, second = mod["PANELS"][name]
    assert mod["panel"](root, DATA, name) == load(root / "paired.json")[name]
    inputs = DATA.parent / ("holdout" if name == "prior" else "") / f"{suite}.csv"
    keys = {r["id"] for r in read(inputs)}
    for directory in (first, second):
        prefix = root / directory / suite
        rows = read(prefix.with_suffix(".csv"))
        meta = load(prefix.with_suffix(".json"))
        assert {(r["id"], r["curve"]) for r in rows} == set(product(keys, CURVES))
        assert meta["stations_sha256"] == load(DATA / "grid.json")["stations_sha256"]
        assert meta["graph"] == load(DATA / "grid.json")["graph"]
        assert meta["samples"] == 4096 and meta["seed"] == 42
        assert meta["risk"] == "neutral" and meta["vot"] == 0.8
        assert meta["stop_limit"] is None and meta["initial_soc"] == 0.8
        assert meta["adaptive_speed"] and meta["uses_terrain"]
        check_summary(meta, rows)
        for curve in CURVES:
            check_summary(
                meta["profiles"][curve], [r for r in rows if r["curve"] == curve]
            )
        roads = read(prefix.with_name(suite + "-roads.csv"))
        assert {r["id"] for r in roads} == keys
        assert all(r["used_shortcut"] == "True" for r in roads)
        assert Counter(r["road_check"] for r in roads) == meta["road_checks"]
        assert meta["shortcuts"]["road_checks"] == len(keys)
        assert (
            sum(int(r["shortcut_queries"]) for r in rows)
            == meta["shortcuts"]["planner_queries"]
        )
        for r in rows:
            if r["status"] != "ok":
                assert not r["score"] and not r["reach"] and not r["stops"]
                continue
            assert 0.999 <= float(r["reach"]) <= 1
            assert int(r["minimum_stops"] or 0) <= int(r["stops"])
            assert 0 <= int(r["adaptive_legs"]) <= 1 + int(r["stops"])
            assert float(r["drive"]) + float(r["pause"]) == pytest.approx(
                float(r["minutes"]), abs=2e-6
            )
            assert float(r["euros"]) + meta["vot"] * float(
                r["minutes"]
            ) == pytest.approx(float(r["score"]), abs=2e-6)
            assert 0 <= float(r["replay_on_time_at_p95"]) <= 1
    if name in ("intercity", "multileg", "via"):
        ref = root / "reference" / f"{suite}-battery-dijkstra"
        expected = load(ref.with_suffix(".json"))
        rows = read(ref.with_suffix(".csv"))
        verify_reference_scores(rows, expected["all"])
        verify_reference_scores(
            [r for r in rows if r["direct_status"] == "range"],
            expected["beyond_direct_range"],
        )
        assert expected["road_queries"] == sum(int(r["road_queries"]) for r in rows)


@pytest.mark.parametrize("name", ["intercity", "named", "prior"])
def test_direct_connection_results_match_controls_replay_and_reference(
    name, monkeypatch
):
    verify_sequence_panel(DATA / "sequences", name, monkeypatch)


def test_joint_charge_grid_and_independent_reference_on_all_multileg_trips(monkeypatch):
    root = DATA / "multileg"
    verify_sequence_panel(root, "multileg", monkeypatch)
    totals = load(root / "paired.json")["multileg"]
    assert totals["requests_with_grid_seeds"] == totals["statuses"]["ok"] == 73
    assert totals["extra_evaluations"] == 133
    assert totals["change_in_stops"] == 0
    for population in ("original_draws", "replay"):
        assert totals[population]["lower"] == 9
        assert totals[population]["tied"] == 64
        assert totals[population]["higher"] == 0
    losses = set()
    for control, trial, ref in zip(
        read(root / "control/multileg.csv"),
        read(root / "joint/multileg.csv"),
        read(root / "reference/multileg-battery-dijkstra.csv"),
        strict=True,
    ):
        for k in ("id", "curve", "direct_status"):
            assert control[k] == trial[k] == ref[k]
        assert control["score"] == ref["planner_score"]
        assert control["status"] == trial["status"]
        assert control["stops"] == trial["stops"]
        assert trial["grid_original_score"] == control["score"]
        assert int(trial["grid_extra_evaluations"]) <= int(trial["grid_seeds"])
        if trial["status"] == "ok":
            assert int(trial["stops"]) > 0 and int(trial["grid_seeds"]) > 0
            assert float(trial["score"]) <= float(control["score"])
        else:
            assert trial["range_status"] == "exhausted" and not ref["reference_score"]
        if ref["reference_score"]:
            assert 0.999 <= float(ref["reference_reach"]) <= 1
            assert len(ref["stations"].split()) == int(ref["reference_stops"])
            if float(ref["reference_score"]) + 0.01 < float(trial["score"]):
                losses.add((trial["id"], trial["curve"]))
    assert losses == {("detroit-louisville", "leaf"), ("puebla-guadalajara", "model3")}


@pytest.mark.parametrize("folder", ["mixed", "preserved"])
def test_level_two_sensitivity_preserves_inputs_and_counts_every_outcome(folder):
    root = DATA / "multileg"
    dc = load(root / "joint/multileg.json")
    meta = load(root / folder / "multileg.json")
    for field in (
        "suite",
        "curves",
        "initial_soc",
        "graph",
        "stations_sha256",
        "uses_terrain",
        "seed",
        "samples",
        "risk",
        "vot",
        "stop_limit",
        "energy_sigma",
        "consumption_factor",
        "power_factor",
        "departure_hour",
        "eco_kmh",
        "hvac_kw",
        "adaptive_speed",
        "station_links",
        "charge_step",
        "via_minutes",
        "landmark_nodes",
        "road_checks",
    ):
        assert dc.get(field) == meta.get(field)
    assert dc["ac_kw"] is None and meta["ac_kw"] == 6.6 and meta["ac_plug"] is None
    assert (
        meta["stations_ac_sha256"]
        == load(DATA / "options/leaf-ac.json")["stations_ac_sha256"]
    )
    assert meta["shortcuts"]["tables"] == dc["shortcuts"]["tables"]
    rows = read(root / folder / "multileg.csv")
    check_summary(meta, rows)
    for curve in CURVES:
        check_summary(meta["profiles"][curve], [r for r in rows if r["curve"] == curve])
    roads = read(root / folder / "multileg-roads.csv")
    assert len(roads) == 20
    assert {r["id"] for r in roads} == {r["id"] for r in rows}
    assert all(
        r["road_check"] == "equal" and r["used_shortcut"] == "True" for r in roads
    )
    gained, changed = set(), 0
    outcomes, replay = Counter(), Counter()
    for a, b in zip(read(root / "joint/multileg.csv"), rows, strict=True):
        for k in (
            "id",
            "curve",
            "road_km",
            "road_minutes",
            "road_kwh",
            "direct_status",
        ):
            assert a[k] == b[k]
        if b["status"] != "ok":
            assert a["status"] == b["status"] == "range_unreachable"
            assert not b["score"] and not b["ac_stops"]
            continue
        assert 0.999 <= float(b["reach"]) <= 1
        assert 0 <= int(b["ac_stops"]) <= int(b["stops"])
        assert 0 <= float(b["ac_minutes"]) <= float(b["pause"])
        assert bool(int(b["ac_stops"])) == bool(float(b["ac_input_kwh"]))
        if a["status"] != "ok":
            gained.add((b["id"], b["curve"]))
            continue
        changed += a["stops"] != b["stops"]
        saving = float(a["score"]) - float(b["score"])
        repeat = (
            saving + float(a["replay_score_delta"]) - float(b["replay_score_delta"])
        )
        for counts, diff in ((outcomes, saving), (replay, repeat)):
            counts["tie" if abs(diff) <= 0.01 else "win" if diff > 0 else "loss"] += 1
    assert gained == {("casper-rapid-city", "leaf")}
    ac = [int(r["ac_stops"] or 0) for r in rows]
    if folder == "mixed":
        assert changed == 12 and sum(ac) == 40 and sum(map(bool, ac)) == 15
        assert outcomes == replay == {"win": 10, "tie": 57, "loss": 6}
    else:
        assert changed == 9 and sum(ac) == 30 and sum(map(bool, ac)) == 11
        assert outcomes == replay == {"win": 10, "tie": 63}


def test_level_two_search_keeps_the_best_of_both_inventories():
    root = DATA / "multileg"
    panels = [
        read(root / name / "multileg.csv") for name in ("joint", "mixed", "preserved")
    ]
    for dc, mixed, kept in zip(*panels, strict=True):
        for field in ("id", "curve", "road_km", "road_minutes", "road_kwh"):
            assert kept[field] == dc[field] == mixed[field]
        assert kept["inventory_dc_score"] == dc["score"]
        assert kept["inventory_mixed_score"] == mixed["score"]
        extra = int(kept["inventory_extra_evaluations"] or 0)
        reused = int(kept["inventory_reused_evaluations"] or 0)
        assert int(kept["evaluations"]) == int(mixed["evaluations"]) + extra
        if kept["inventory_extra_evaluations"]:
            assert int(dc["evaluations"]) == extra + reused
        if kept["status"] != "ok":
            assert not dc["score"] and not mixed["score"]
            continue
        best = min((dc, mixed), key=lambda row: float(row["score"] or "inf"))
        for field in (
            "score",
            "km",
            "minutes",
            "charge",
            "stops",
            "replay_score_delta",
        ):
            assert kept[field] == best[field]
    assert sum(int(r["inventory_extra_evaluations"] or 0) for r in panels[2]) == 667
    assert sum(int(r["inventory_reused_evaluations"] or 0) for r in panels[2]) == 3113


def test_replacements_are_paired_at_every_dc_junction_and_connector():
    from math import ceil

    from probabling.continent.stations import COMPATIBLE

    meta = load(DATA / "replacements.json")
    audit = load(DATA / "audit.json")
    stations = load(DATA / "options/leaf-ac.json")
    assert meta["dc_junctions"] == audit["stations"]["usable_junctions"]
    assert meta["graph"] == stations["graph"] == audit["graph"]
    assert meta["terrain"] and meta["calibrated_limits"]
    for field in ("stations_sha256", "stations_ac_sha256", "ac_kw", "energy_sigma"):
        assert meta[field] == stations[field]
    assert meta["ac_kw"] == 6.6 and meta["reserve_km"] == 10
    assert meta["km"] == [2, 5, 10, 20]
    assert meta["confidence"] == 0.999 and meta["verification_stride"] == 250
    roads = {r["id"] for r in read(DATA / "limit-cells.csv")}
    grouped = {}
    for r in read(DATA / "replacements.csv"):
        key, car, inventory = r.pop("id"), r.pop("curve"), r.pop("inventory")
        assert key in roads and r.pop("connector") == COMPATIBLE[car]
        series = grouped.setdefault((car, inventory), {})
        assert key not in series
        row = {k: int(v) for k, v in r.items()}
        series[key] = row
        assert min(row.values()) >= 0 and 0 < row["origins"] >= row["verified"]
        previous = ac = 0
        for km in meta["km"]:
            total, level2 = row[f"within_{km}"], row[f"ac_{km}"]
            assert previous <= total <= row["origins"]
            assert ac <= level2 <= total
            assert previous - ac <= total - level2
            assert inventory == "mixed" or level2 == 0
            previous, ac = total, level2
        assert row["normal_10"] <= row["range_10"] <= row["within_10"]
    assert grouped.keys() == set(product(CURVES, ("dc", "mixed")))
    for (car, inventory), cells in grouped.items():
        total = Counter()
        for row in cells.values():
            total.update(row)
        assert dict(total) == meta["profiles"][car][inventory]
        assert total["origins"] == meta["dc_junctions"][COMPATIBLE[car]]
        assert total["verified"] == ceil(total["origins"] / meta["verification_stride"])
        mixed = grouped[car, "mixed"]
        assert cells.keys() == mixed.keys()
        for key, row in cells.items():
            for field in ("origins", "verified"):
                assert row[field] == mixed[key][field]
            for km in meta["km"]:
                assert row[f"within_{km}"] <= mixed[key][f"within_{km}"]
            if car == "id4":
                same_plug = grouped["ioniq5", inventory][key]
                for field in row.keys() - {"normal_10", "range_10"}:
                    assert row[field] == same_plug[field]


def test_other_road_search_scores_and_losses_are_reproducible(monkeypatch):
    root = DATA / "via"
    verify_sequence_panel(root, "via", monkeypatch)
    totals = load(root / "paired.json")["via"]
    assert totals["requests"] == 96
    assert totals["statuses"] == {"ok": 84, "range_unreachable": 12}
    assert totals["change_in_stops"] == 5
    for population in ("original_draws", "replay"):
        counts = totals[population]
        assert (counts["lower"], counts["tied"], counts["higher"]) == (11, 73, 0)
    for name in ("control", "via"):
        ref = totals[name + "_vs_battery_dijkstra"]
        assert (ref["lower"], ref["tied"], ref["higher"]) == (64, 6, 0)
        assert (ref["planner_only"], ref["reference_only"], ref["neither"]) == (
            14,
            0,
            12,
        )
    for a, b in zip(
        read(root / "control/via.csv"), read(root / "wide/via.csv"), strict=True
    ):
        assert a["status"] == b["status"]
        assert b["via_original_score"] == a["score"]
        if a["status"] == "ok":
            assert float(b["score"]) <= float(a["score"]) + 1e-6
        else:
            assert b["range_status"] == a["range_status"] == "exhausted"
    # The four earlier losses are separate from the 96 preselected requests.
    sources = {
        "trips": "holdout/battery-dijkstra.csv",
        "intercity": "sequences/reference/intercity-battery-dijkstra.csv",
        "multileg": "multileg/reference/multileg-battery-dijkstra.csv",
    }
    old = read(root / "development.csv")
    assert len({r["id"] for r in old}) == len(old) == 4
    losses = []
    for case in old:
        (ref,) = (
            r
            for r in read(DATA / sources[case["panel"]])
            if r["id"] == case["id"] and r["curve"] == case["curve"]
        )
        assert case["reference_score"] == ref["reference_score"]
        score = float(case["score"])
        assert score == pytest.approx(
            float(case["euros"]) + 0.8 * float(case["minutes"]), abs=2e-6
        )
        assert score < float(case["via_original_score"])
        assert float(case["via_original_score"]) > float(ref["reference_score"]) + 0.01
        if score > float(ref["reference_score"]) + 0.01:
            losses.append(case["id"])
    assert losses == ["detroit-louisville"]


def test_every_first_outage_respects_both_distances_and_all_three_limits():
    study = load(DATA / "incidents.json")
    inventory = load(DATA / "replacements.json")
    for field in (
        "graph",
        "stations_sha256",
        "stations_ac_sha256",
        "confidence",
        "ac_kw",
    ):
        assert study[field] == inventory[field]
    assert (
        study["deviation_km"],
        study["deviation_minutes"],
        study["deviation_euros"],
    ) == (10, 20, 5)
    assert study["initial_soc"] == study["vot"] == 0.8
    rows = study["results"]
    keys = {r["id"] for r in read(DATA.parent / "holdout/trips.csv")}
    assert len(rows) == len(keys) * len(CURVES)
    assert {(r["id"], r["curve"]) for r in rows} == set(product(keys, CURVES))
    totals = study["summary"]
    assert totals["initial_statuses"] == Counter(r["status"] for r in rows)
    assert totals["direct"] == sum(r.get("planned_stops") == 0 for r in rows) == 12
    cases = [r for r in rows if "incident" in r]
    assert totals["strict_alerts"] == len(cases) == 65
    assert totals["continuations"] == {"ok": len(cases)}
    paired = Counter()
    checks = Counter()
    for r in cases:
        assert r["strict"] == "alert" and r["continuation"] == "ok"
        assert r["planned_stops"] >= 1 and 0 <= r["original_plug_probability"] <= 1
        event = r["incident"]
        assert event["initial_stock"] == event["battery"]
        assert 0 <= event["battery"] <= 0.8 * CURVES[r["curve"]].usable_kwh
        assert event["elapsed_minutes"] >= 0 and event["completed_stops"] == 0
        for key in ("dc", "mixed"):
            choices = r[key]
            assert len(choices) <= 3
            checks[key] += len(choices)
            for ev in choices:
                assert ev["score"] >= choices[0]["score"] - 1e-8
                assert ev["score"] == pytest.approx(
                    ev["minutes"] * study["vot"] + ev["euros"]
                )
                assert ev["replacement"] != event["failed_site"]
                assert ev["reach"] + 1e-12 >= study["confidence"]
                assert 0 <= ev["plug_probability"] <= 1
                assert 0 <= ev["conditional_stops"] <= ev["stops"]
                assert 0 <= ev["ac_stops"] <= ev["stops"]
                assert key == "mixed" or ev["ac_stops"] == 0
                assert ev["total_minutes_from_original_departure"] == pytest.approx(
                    ev["minutes"] + event["elapsed_minutes"]
                )
                for unit in ("km", "minutes", "euros"):
                    extra = max(0, ev[unit] - event["remaining_" + unit])
                    if unit == "km":
                        extra = max(extra, ev["first_km"] - event["to_stop_km"])
                    assert extra == pytest.approx(ev["added_" + unit])
                    assert extra <= study["deviation_" + unit] + 1e-10
        if r["dc"] and r["mixed"]:
            paired["both"] += 1
            delta = r["mixed"][0]["score"] - r["dc"][0]["score"]
            paired[
                "mixed_lower"
                if delta < -0.01
                else "mixed_higher"
                if delta > 0.01
                else "within_cent"
            ] += 1
        else:
            paired[
                "dc_only" if r["dc"] else "mixed_only" if r["mixed"] else "neither"
            ] += 1
    assert totals["checked_alternatives"] == checks == {"dc": 78, "mixed": 82}
    for key in (
        "both",
        "dc_only",
        "mixed_only",
        "neither",
        "mixed_lower",
        "mixed_higher",
        "within_cent",
    ):
        assert totals[key] == paired[key]


def test_urban_station_path_reuse():
    root = DATA / "options"
    info = load(root / "inventory.json")
    rows = read(root / "inventory.csv")
    assert len(rows) == 320
    assert info["initial_soc"] == 0.03 and info["ac_kw"] == 6.6
    assert info["samples"] == 4096 and info["seed"] == 42
    survey = load(DATA / "ac/charger-access.json")
    for field in ("graph", "stations_sha256", "stations_ac_sha256"):
        assert info[field] == survey[field]
    for panel, filename in [("urban", "urban-ac"), ("holdout", "holdout-urban-ac")]:
        result = info[panel]
        trials = [r for r in rows if r["panel"] == panel]
        assert result["requests"] == len(trials) == 160
        assert Counter(r["status"] for r in trials) == result["statuses"]
        for before, a, b in zip(
            read(root / f"{filename}.csv"), trials[:80], trials[80:], strict=True
        ):
            assert (a["repeat"], b["repeat"]) == ("0", "1")
            assert {a["first"], b["first"]} == {"shared", "separate"}
            assert len(bytes.fromhex(a["sha256"])) == 32
            for key in ("id", "curve", "status", "score", "alternatives", "sha256"):
                assert a[key] == b[key]
            for key in ("id", "curve", "status"):
                assert a[key] == before[key]
            if before["status"] == "ok":
                assert 1 <= int(a["alternatives"]) <= 3
                assert float(a["score"]) <= float(before["score"]) + 1e-6
            else:
                assert a["alternatives"] == "0" and not a["score"]
        for method in ("separate", "shared"):
            ms = [float(r[method + "_ms"]) for r in trials]
            assert min(ms) > 0
            assert (
                np.percentile(ms, [50, 95, 100]).round(3).tolist()
                == result[method]["ms_p50_p95_max"]
            )
            for field in ("sweeps", "returns"):
                counts = [int(r[method + "_" + field]) for r in trials]
                assert min(counts) >= 0
                assert counts[:80] == counts[80:]
                assert sum(counts) == result[method][field]
        assert result["shared"]["sweeps"] < result["separate"]["sweeps"]
        assert result["shared"]["returns"] <= result["separate"]["returns"]


@pytest.mark.parametrize(
    "first,second",
    [
        ("urban", "options/standard/urban"),
        ("multileg/preserved/multileg", "multileg/shared/multileg"),
    ],
)
def test_reruns_preserve_every_recommendation(first, second):
    before, after = (load(DATA / f"{stem}.json") for stem in (first, second))
    for k in ("graph", "stations_sha256", "stations_ac_sha256", "initial_soc", "ac_kw"):
        assert before.get(k) == after.get(k)
    for suffix in (".csv", "-roads.csv"):
        prior, current = (read(DATA / (stem + suffix)) for stem in (first, second))
        if suffix == ".csv":
            check_summary(after, current)
        for a, b in zip(prior, current, strict=True):
            assert a.keys() == b.keys()
            for field in a:
                if field == "shortcut_queries":
                    assert int(a[field]) >= int(b[field])
                elif field != "ms" and not field.endswith("_ms"):
                    assert a[field] == b[field]


def test_curve_selection_matches_prior_shortlist_and_frozen_reference(monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    compare = runpy.run_path("scripts/continent/taper_trials.py")["compare"]
    root = DATA / "taper"
    for name in ("taper", "via"):
        assert compare(DATA, name) == load(root / "paired.json")[name]
        keys = {r["id"] for r in read(DATA.parent / f"{name}.csv")}
        for folder in ["control", "expanded"] if name == "taper" else ["expanded"]:
            rows = read(root / folder / f"{name}.csv")
            meta = load(root / folder / f"{name}.json")
            assert meta["graph"] == load(DATA / "grid.json")["graph"]
            assert {(r["id"], r["curve"]) for r in rows} == set(product(keys, CURVES))
            check_summary(meta, rows)
            assert all(float(r["reach"]) >= 0.999 for r in rows if r["status"] == "ok")
            assert {r["id"] for r in read(root / folder / f"{name}-roads.csv")} == keys
    ref = root / "reference/taper-battery-dijkstra"
    verify_reference_scores(
        read(ref.with_suffix(".csv")), load(ref.with_suffix(".json"))["all"]
    )
    for a, b in zip(
        read(DATA / "via/development.csv"), read(root / "development.csv"), strict=True
    ):
        assert all(a[k] == b[k] for k in ("panel", "id", "curve", "reference_score"))
        assert float(b["score"]) < float(a["reference_score"])


def test_gradient_trials_reproduce_expanded_plans_and_replay_selection(monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    summarize = runpy.run_path("scripts/continent/gradient_trials.py")["summarize"]
    root = DATA / "taper"
    rows = read(root / "gradient.csv")
    assert summarize(rows) == load(root / "gradient.json")
    for r, prior in zip(rows, read(root / "expanded/taper.csv"), strict=True):
        assert all(r[k] == prior[k] for k in ("id", "curve", "status", "stops"))
        if r["status"] != "ok":
            assert not r["score"]
            continue
        assert round(float(r["score"]), 6) == float(prior["score"])
        if int(r["stops"]) < 2:
            assert not r["gradient_ms"]
            continue
        assert round(float(r["replay"]) - float(r["score"]), 6) == float(
            prior["replay_score_delta"]
        )
        base = json.loads(r["baseline_targets"])
        assert len(base) == 1 + int(r["stops"])
        for label in ("continuous", "rounded"):
            targets = json.loads(r[label + "_targets"])
            assert len(targets) == len(base) and targets[0] == base[0]
            assert min(targets) >= 0 and max(targets) <= CURVES[r["curve"]].usable_kwh
            assert float(r[label + "_reach"]) >= 0.999 - 1e-12
            assert r[label + "_status"] == "ok"
            if float(r[label + "_score"]) >= float(r["score"]):
                assert r[label + "_selected_replay"] == r["replay"]


def test_depleted_scenarios_cover_whole_grid_and_keep_dc_control(monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    report = runpy.run_path("scripts/continent/depleted_trials.py")["report"]
    root = DATA / "depleted"
    paired = report(DATA)
    assert paired == load(root / "paired.json")
    assert paired["all"]["requests"] == 10156
    original = load(DATA / "grid.json")
    for folder in ("dc", "ac"):
        rows = read(root / folder / "grid.csv")
        meta = load(root / folder / "grid.json")
        check_summary(meta, rows)
        assert meta["initial_soc"] == 0.2 and meta["ac_kw"] == (
            6.6 if folder == "ac" else None
        )
        for key in (
            "graph",
            "stations_sha256",
            "samples",
            "seed",
            "risk",
            "vot",
            "uses_terrain",
            "energy_sigma",
            "stop_limit",
        ):
            assert meta[key] == original[key]
        for name in CURVES:
            check_summary(
                meta["profiles"][name], [r for r in rows if r["curve"] == name]
            )
        for r in rows:
            if r["status"] == "ok":
                assert 0.999 <= float(r["reach"]) <= 1
                assert int(r.get("ac_stops") or 0) <= int(r["stops"])
                if r.get("inventory_dc_score"):
                    assert float(r["score"]) <= float(r["inventory_dc_score"])
            else:
                assert not r["score"]
