"""A stopped multi-hour workload can be resumed under identical conditions."""

import runpy
import sqlite3
from contextlib import closing
from time import perf_counter

import pytest


def test_inventory_experiment_requires_identical_alternative_paths(monkeypatch):
    from types import SimpleNamespace

    pytest.importorskip("scipy")
    monkeypatch.syspath_prepend("scripts/continent")
    trial = runpy.run_path("scripts/continent/inventory_trials.py")
    log = []

    class Case:
        def __init__(self, arc):
            self.network = SimpleNamespace()
            self.arc = arc

        def plan(self, *args):
            log.append(self.arc)
            self.network.sweeps += 1
            return SimpleNamespace(
                status="ok",
                alternatives=[{"score": 5}],
                as_dict=lambda net, paths=True: {"arcs": [self.arc] if paths else []},
            )

    planners = {"shared": Case(2), "separate": Case(2)}
    order = ["separate", "shared"]
    row = trial["compare"](planners, 0, 3, object(), order)
    assert row["shared_sweeps"] == row["separate_sweeps"] == 1
    assert row["score"] == 5 and len(row["sha256"]) == 64
    report = trial["summarize"]([row])
    assert report["statuses"] == {"ok": 1}
    planners["shared"].arc = 1
    with pytest.raises(ValueError, match="changed a recommendation"):
        trial["compare"](planners, 0, 3, object(), reversed(order))
    assert log == [2, 2, 1, 2]


@pytest.mark.parametrize(
    "extra", [{"via_minutes": 0}, {"charge_step": 1}, {"station_links": True}]
)
def test_older_trials_reject_additional_charger_searches(tmp_path, monkeypatch, extra):
    """Zero driving allowance still enables the via-site algorithm."""
    import json
    from pathlib import Path

    monkeypatch.syspath_prepend("scripts/continent")
    meta = json.loads(Path("benchmarks/north-america/trips.json").read_bytes())
    (tmp_path / "trips.json").write_text(json.dumps({**meta, **extra}))
    contrast = runpy.run_path("scripts/continent/sensitivity.py")
    with pytest.raises(ValueError, match="settings disagree"):
        contrast["collect"](tmp_path)
    for folder, options in [
        ("named", {"adaptive_speed": True}),
        ("reduced", {"shortcuts": {"tables": 14}}),
    ]:
        target = tmp_path / folder
        target.mkdir()
        (target / "trips.json").write_text(json.dumps({**meta, **options}))
    speed = runpy.run_path("scripts/continent/speed_trials.py")
    with pytest.raises(ValueError, match="Different parameters"):
        speed["collect"](tmp_path, tmp_path, tmp_path, ["named"])
    shortcuts = runpy.run_path("scripts/continent/shortcut_trials.py")
    with pytest.raises(ValueError, match="Mismatched parameters"):
        shortcuts["panel"](tmp_path, tmp_path, "named")


def test_resume_preserves_completed_road_and_ev_queries(tmp_path):
    pytest.importorskip("scipy")
    checkpoint = runpy.run_path("scripts/continent/benchmark.py")["Checkpoint"]
    database = tmp_path / "long.sqlite"
    settings = {"vehicles": ["leaf"], "samples": 1024}
    old = {"status": "ok", "stops": 6, "ms": 300.0}

    def interrupt():
        raise InterruptedError

    with closing(sqlite3.connect(database)) as conn:
        first = checkpoint(conn, settings, False, perf_counter() - 3)
        first.run("a/leaf", lambda: (old, (12, 14)))
        first.run("a/roads", lambda: {"road_check": "equal"})
        with pytest.raises(InterruptedError):
            first.run("b/leaf", interrupt)
    with closing(sqlite3.connect(database)) as conn:
        with pytest.raises(ValueError, match="inputs changed"):
            checkpoint(conn, {**settings, "samples": 128}, True, perf_counter())
        second = checkpoint(conn, settings, True, perf_counter())
        assert second.elapsed() >= 3
        assert second.run("a/leaf", pytest.fail) == [old, [12, 14]]
        assert second.run("a/roads", pytest.fail) == {"road_check": "equal"}
        assert second.run("b/leaf", lambda: "new") == "new"
        assert second.reused == 2
        clean = checkpoint(conn, settings, False, perf_counter())
        assert clean.run("a/leaf", lambda: "fresh") == "fresh"
        assert clean.reused == 0


def test_published_requests_and_outage_results():
    import json
    from pathlib import Path

    pytest.importorskip("scipy")
    scenarios = runpy.run_path("scripts/continent/scenarios.py")
    report = json.loads(Path("benchmarks/north-america/scenarios.json").read_text())
    cases = report["examples"]
    assert {k: v["options"] for k, v in cases.items()} == scenarios["CASES"]
    assert cases["no-charge"]["status"] == "range_without_charging"
    for name, count in (("one-stop", 1), ("two-stops", 2)):
        assert cases[name]["stops"] == count
    assert cases["california"]["score"] <= cases["two-stops"]["score"]
    assert cases["toronto"]["on_time"] >= 0.95
    assert cases["toronto-tight"]["status"] == "deadline"
    assert cases["toronto-tight"]["range_search"]["status"] == "ok"
    small = cases["toronto-409-small"]
    uncertain = cases["toronto-409-small-checked"]
    assert small["on_time"] >= 0.95 and uncertain["status"] == "deadline_uncertain"
    assert "sites" not in uncertain
    bounds = uncertain["deadline_validation"]
    assert bounds["samples"] == 256 and bounds["best_lower"] < 0.95
    assert bounds["passed"] == 0 < bounds["candidates"]
    validated = cases["toronto-409-default-checked"]
    point = cases["toronto-409-default"]
    assert point["sites"] == validated["sites"]
    assert validated["on_time"] == point["on_time"] >= 0.95
    bounds = validated["deadline_validation"]
    check = validated["deadline_check"]
    assert bounds["level"] == 0.95 and bounds["samples"] == 4096
    assert 0 < bounds["passed"] <= bounds["candidates"]
    assert check["estimate"] >= check["lower"] >= 0.95
    assert check["estimate"] == pytest.approx(
        validated["reach"] * check["hits"] / bounds["samples"]
    )
    assert cases["vancouver"]["stops"] > 10
    for name in ("strict", "too-far", "too-late"):
        assert cases[name]["status"] == "alert"
        assert "sites" not in cases[name]
    failed = json.loads(Path("benchmarks/kelso.json").read_text())
    assert cases["seattle"]["sites"] == [failed["failed_site"]]
    for name, distance in (("replacement", 10), ("five-km", 5)):
        route = cases[name]
        assert route["replaces"] == failed["failed_site"]
        assert route["replaces"] not in route["sites"]
        assert route["deviation"]["added_km"] <= distance
        assert route["deviation"]["added_euros"] <= 5
        assert route["deviation"]["added_minutes"] <= 20
        assert route["total_minutes_from_original_departure"] == pytest.approx(
            failed["elapsed_minutes"] + route["minutes"]
        )


def test_published_road_comparisons_cover_all_weights():
    import csv
    from itertools import permutations
    from pathlib import Path

    root = Path("benchmarks")
    with (root / "north-america/landmarks.csv").open() as file:
        trials = list(csv.DictReader(file))
    methods = ["geographic", "index", "dijkstra"]
    metrics = {
        "time",
        "energy",
        "generalized",
        "reliable",
        "avoid_tolls",
        "local_delay",
    }
    for suite in ["urban", "trips", "long"]:
        with (root / f"{suite}.csv").open() as file:
            names = [row["id"] for row in csv.DictReader(file)]
        for name in names:
            rows = [r for r in trials if r["suite"] == suite and r["id"] == name]
            assert len(rows) == len(metrics)
            assert {r["metric"] for r in rows} == metrics
            assert {r["order"] for r in rows} == {
                "/".join(p) for p in permutations(methods)
            }
            assert all(float(r["weight"]) > 0 for r in rows)
            for method in methods:
                assert all(int(r[method + "_settled"]) > 0 for r in rows)


def test_sensitivity_reconstructs_every_paired_contrast():
    import csv
    import gzip
    import json
    from pathlib import Path

    sensitivity = runpy.run_path("scripts/continent/sensitivity.py")
    root = Path("benchmarks/north-america")
    data = json.loads((root / "sensitivity.json").read_bytes())
    indexed = {label: {} for label in sensitivity["CASES"]}
    with gzip.open(root / "sensitivity.csv.gz", "rt") as file:
        for record in csv.DictReader(file):
            rows = indexed[record["case"]]
            key = record["id"], record["curve"]
            assert key not in rows
            rows[key] = record
    assert len(indexed["default"]) == data["pairs"] * len(data["curves"])
    with (root / "trips.csv").open() as file:
        published = {
            (r["id"], r["curve"]): {k: r[k] for k in sensitivity["FIELDS"]}
            for r in csv.DictReader(file)
        }
    assert indexed["default"] == {
        key: {"case": "default", **row} for key, row in published.items()
    }
    for case, rows in indexed.items():
        result = sensitivity["contrast"](indexed["default"], rows)
        report = data["experiments"][case]
        assert report == {"changes": sensitivity["CASES"][case][1], **result}
    with pytest.raises(ValueError, match="Unpaired"):
        sensitivity["contrast"](indexed["default"], {})


def test_saved_vehicle_comparisons_choose_best_eligible_routes():
    import csv

    with open("benchmarks/north-america/demo.csv") as f:
        rows = list(csv.DictReader(f))
    assert (
        len({(r["curve"], r["vot"], r["max_stops"]) for r in rows}) == len(rows) == 64
    )
    for row in rows:
        eligible = [
            opt
            for opt in rows
            if row["curve"] == opt["curve"]
            and opt["status"] == "ok"
            and (not row["max_stops"] or int(opt["stops"]) <= int(row["max_stops"]))
        ]
        if row["status"] != "ok":
            assert not eligible and not row["score"]
            continue
        score = float(row["score"])
        assert float(row["reach"]) >= 0.999
        assert not row["max_stops"] or int(row["stops"]) <= int(row["max_stops"])
        assert score <= float(row["single_run_score"]) + 1e-5
        assert score == pytest.approx(
            min(
                float(opt["euros"]) + float(row["vot"]) * float(opt["minutes"])
                for opt in eligible
            ),
            abs=3e-6,
        )


def test_held_out_pairs_are_distinct_and_local():
    pytest.importorskip("scipy")
    cases = runpy.run_path("scripts/continent/benchmark.py")["inputs"]
    sample = [
        entry for suite in ("urban", "trips", "long") for entry in cases(None, suite)
    ]
    additional = [
        entry
        for suite in ("urban", "trips")
        for entry in cases(None, suite, holdout=True)
    ]
    assert len(additional) == 40
    all_pairs = sample + additional
    assert len(all_pairs) == len({r[0] for r in all_pairs})
    assert len(all_pairs) == len({r[2:] for r in all_pairs})
    with pytest.raises(ValueError, match="urban and trips"):
        list(cases(None, "long", holdout=True))


def test_extended_leaf_examples_respect_limits_and_replay_the_long_trip():
    import csv
    import json
    from pathlib import Path

    pytest.importorskip("scipy")
    scenarios = runpy.run_path("scripts/continent/scenarios.py")
    root = Path("benchmarks/north-america")
    data = json.loads((root / "leaf-cases.json").read_text())
    reference = json.loads((root / "options/leaf-both.json").read_text())
    for key in ("graph", "stations_sha256", "stations_ac_sha256"):
        assert data[key] == reference[key]
    assert data["landmarks"] == reference["landmark_nodes"]
    cases = data["examples"]
    assert {name: r["options"] for name, r in cases.items()} == scenarios["LEAF_CASES"]
    assert cases["leaf-coast-41"]["status"] == "stop_limit"
    assert cases["leaf-coast-42"]["stops"] == 42
    assert cases["leaf-coast"]["range_search"]["minimum_stops"] == 42
    assert cases["leaf-coast"]["score"] < cases["leaf-coast-42"]["score"]
    with (root / "long.csv").open() as stream:
        coast = next(
            r
            for r in csv.DictReader(stream)
            if r["id"] == "sf-new-york" and r["curve"] == "leaf"
        )
    for field in ("km", "minutes", "kwh", "stops", "charge", "p95", "score", "reach"):
        assert cases["leaf-coast"][field] == float(coast[field])
    for name, r in cases.items():
        args = scenarios["parser"]().parse_args(r["options"].split())
        req = scenarios["request"](args)
        assert req.curve == "leaf" and req.capacity == 36
        assert (
            r["road_km"]
            == cases["vegas" if name.startswith("vegas") else "leaf-coast"]["road_km"]
        )
        if req.max_stops == 41:
            assert r["range_search"]["status"] == "stop_limit" and "sites" not in r
            continue
        assert r["status"] == "ok"
        assert r["stops"] == len(r["sites"])
        assert req.max_stops is None or r["stops"] <= req.max_stops
        if "range_search" in r:
            assert r["stops"] >= r["range_search"]["minimum_stops"]
        assert req.reach <= r["reach"] <= 1
        assert r["minutes"] == pytest.approx(r["drive"] + r["pause"], abs=2e-6)
        assert r["score"] == pytest.approx(
            r["euros"] + req.vot * r["minutes"], abs=2e-6
        )
        assert 0 < r["charge"] <= req.capacity * r["stops"]
        assert 0 < r["kwh"] and 0 < r["expected_sessions"] <= r["stops"]
        assert 0 <= r["ac_stops"] <= r["stops"]
        assert 0 <= r["ac_minutes"] <= r["pause"]
        assert bool(r["ac_minutes"]) == bool(r["ac_stops"]) == bool(req.ac_kw)
    assert cases["vegas-both"]["km"] < 1.02 * cases["vegas"]["road_km"]
    assert cases["vegas"]["km"] > 4 * cases["vegas"]["road_km"]
    for prefix in ("leaf-coast", "vegas"):
        assert all(
            cases[prefix + "-both"]["score"] < cases[prefix + suffix]["score"]
            for suffix in ("", "-ac", "-eco")
        )


def test_intercity_pairs_are_distinct_and_separate_from_prior_workloads():
    import csv
    from collections import Counter
    from pathlib import Path

    def pairs(file):
        with (Path("benchmarks") / file).open() as stream:
            return [
                tuple(
                    float(r[p + "_" + d])
                    for p in ("origin", "destination")
                    for d in ("lat", "lon")
                )
                for r in csv.DictReader(stream)
            ]

    known = set()
    for file in ("trips.csv", "holdout/trips.csv", "long.csv"):
        known.update(pairs(file))
    new = pairs("intercity.csv")
    assert len(set(new)) == len(new) == 28 and known.isdisjoint(new)
    extra = pairs("multileg.csv")
    assert len(set(extra)) == len(extra) == 20
    assert (known | set(new)).isdisjoint(extra)
    via = pairs("via.csv")
    assert len(set(via)) == len(via) == 24
    assert (known | set(new) | set(extra)).isdisjoint(via)
    with Path("benchmarks/via.csv").open() as stream:
        assert Counter(r["region"].split("-")[0] for r in csv.DictReader(stream)) == {
            "US": 10,
            "CA": 6,
            "MX": 5,
            "CR": 1,
            "PA": 1,
            "DO": 1,
        }
    with Path("benchmarks/multileg.csv").open() as stream:
        assert Counter(r["region"].split("-")[0] for r in csv.DictReader(stream)) == {
            "US": 12,
            "CA": 5,
            "MX": 3,
        }
    with Path("benchmarks/intercity.csv").open() as stream:
        assert Counter(r["region"].split("-")[0] for r in csv.DictReader(stream)) == {
            "US": 18,
            "CA": 7,
            "MX": 3,
        }


def test_parallel_surveys_resume_by_vehicle_and_cruise_policy(tmp_path):
    pytest.importorskip("scipy")
    checkpoint = runpy.run_path("scripts/continent/benchmark.py")["Checkpoint"]
    database = tmp_path / "charger-access.sqlite"
    config = {"hvac_kw": 2.2}
    jobs = {"leaf/normal": ("leaf", "normal"), "leaf/range": ("leaf", "range")}
    saved = {"43/-81": {"reach_20": 2}}
    other = {"43/-81": {"reach_20": 3}}

    def measure(job):
        if job == ("leaf", "normal"):
            pytest.fail("A completed survey was repeated")
        return other

    with closing(sqlite3.connect(database)) as conn:
        first = checkpoint(conn, config, False, perf_counter())
        first.run("leaf/normal", lambda: saved)
    with closing(sqlite3.connect(database)) as conn:
        resumed = checkpoint(conn, config, True, perf_counter())
        results = resumed.parallel(jobs, measure, 2)
        assert results == {("leaf", "normal"): saved, ("leaf", "range"): other}
        assert resumed.reused == 1
        again = checkpoint(conn, config, True, perf_counter())
        assert again.parallel(jobs, pytest.fail, 1) == results
        assert again.reused == 2
        with pytest.raises(ValueError, match="inputs changed"):
            checkpoint(conn, {"hvac_kw": 0.0}, True, perf_counter())


def test_weather_replay_separates_sampling_variation_from_trip_dispersion():
    pytest.importorskip("scipy")
    from test_joint_energy import journey

    trial = runpy.run_path("scripts/continent/benchmark.py")
    sim, legs = journey(reach=0.8)
    winner = sim.run(legs)
    check = trial["independent_check"](sim.network, winner, sim.req)
    assert check["replay_passed"]
    assert check["replay_reach"] != winner["reach"]
    assert check["replay_reach_mc_se"] > 0
    row = {**winner.data, **check, "ms": 100, "direct_status": "range"}
    summary = trial["summarize"]([row], [])["weather"]
    assert summary["independent_replays"] == 1
    assert summary["below_requested_reach_on_replay"] == 0
    assert summary["kwh_sd_p50_p95_max"] == [round(row["kwh_sd"], 3)] * 3
