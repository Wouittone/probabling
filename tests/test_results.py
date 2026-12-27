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
