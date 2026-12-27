"""Cross-check per-link decisions against the corresponding control run."""

import runpy

import pytest


@pytest.fixture
def trial():
    return runpy.run_path("scripts/continent/speed_trials.py")


def test_pairing_preserves_the_original_scores_and_replays_both_sides(trial):
    base = {
        "id": "road",
        "curve": "id4",
        "status": "ok",
        "stops": "1",
        "score": "43",
        "euros": "3",
        "drive": "44",
        "pause": "6",
        "minutes": "50",
        "kwh": "9",
        "replay_score_delta": "0.4",
    }
    variant = {
        **base,
        "original_score": "43",
        "score": "42.9",
        "minutes": "49.875",
        "pause": "5.875",
        "adaptive_legs": "1",
        "replay_score_delta": "0.6",
    }
    missing = {"id": "island", "curve": "id4", "status": "disconnected", "score": ""}
    info = trial["summarize"]([base, missing], [missing, variant])
    assert info["requests"] == 2 and info["adaptive_winners"] == 1
    assert info["original_draws"]["lower"] == info["replay"]["higher"] == 1
    assert info["median_saving_when_lower"]["pause"] == 0.125
    for new, message in (
        ([variant, variant], "duplicate"),
        ([missing], "Unpaired"),
        ([dict(variant, original_score="42")], "Original score changed"),
        ([dict(variant, score="43.01")], "Lost a feasible plan"),
        ([dict(variant, status="range")], "Lost a feasible plan"),
    ):
        with pytest.raises(ValueError, match=message):
            trial["summarize"]([base], new)


def test_cent_boundaries_and_empty_comparisons(trial):
    assert trial["compare"]([-5.0, -0.01, 0, 0.01, 0.02]) == {
        "lower": 1,
        "higher": 1,
        "tied": 3,
        "best_saving": 0.02,
        "worst_saving": -5.0,
    }
    assert trial["compare"]([])["best_saving"] is None


def test_reference_uses_the_same_control_and_counts_failures_separately(trial):
    def result(i, **fields):
        return {"id": str(i), "curve": "leaf", **fields}

    rows, reference = [], []
    for i, (score, alternative) in enumerate(
        [("49", "50"), ("52", "50"), ("50.01", "50"), ("50", ""), ("", "50"), ("", "")]
    ):
        rows.append(result(i, original_score=score, score=score))
        reference.append(result(i, planner_score=score, reference_score=alternative))
    assert trial["compare_reference"](rows, reference[::-1]) == {
        "lower": 1,
        "higher": 1,
        "tied": 1,
        "best_saving": 1.0,
        "worst_saving": -2.0,
        "max_gap_pct": 4.0,
        "planner_only": 1,
        "reference_only": 1,
        "neither": 1,
    }
    with pytest.raises(ValueError, match="Unpaired"):
        trial["compare_reference"](rows, reference[:-1])
    reference[0]["planner_score"] = "51"
    with pytest.raises(ValueError, match="Different control"):
        trial["compare_reference"](rows, reference)


def test_all_published_speed_trials_match_controls_and_references(trial):
    import json
    from collections import defaultdict
    from pathlib import Path

    import numpy as np

    root = Path("benchmarks/north-america")
    summaries = json.loads((root / "adaptive.json").read_bytes())
    grouped = defaultdict(list)
    read = trial["records"]
    for row in read(root / "adaptive.csv"):
        grouped[row.pop("trial")].append(row)
    assert grouped.keys() == summaries.keys() == trial["SUITES"].keys()
    for name, rows in grouped.items():
        report = summaries[name].copy()
        baseline = report.pop("baseline")
        assert baseline == trial["SUITES"][name]
        meta = json.loads((root / f"{baseline}.json").read_bytes())
        assert len(rows) == meta["requests"]
        assert report.pop("landmark_nodes") == summaries["named"]["landmark_nodes"]
        ms = np.percentile([float(r["ms"]) for r in rows], [50, 95, 100])
        np.testing.assert_allclose(
            ms, report.pop("ms_p50_p95_max_including_failures"), rtol=0, atol=0.000501
        )
        if meta["suite"] in ("urban", "trips"):
            directory = root / "holdout" if meta["holdout"] else root
            key = "one-stop" if meta["suite"] == "urban" else "battery-dijkstra"
            reference = read(directory / f"{key}.csv")
            assert report.pop(key) == trial["compare_reference"](rows, reference)
        control = read(root / f"{baseline}.csv")
        assert trial["summarize"](control, rows) == report
        for a, b in trial["pair"](control, rows):
            assert b["status"] == a["status"]
            if b["status"] != "ok":
                assert not b["score"] and not b["reach"] and not b["stops"]
                continue
            assert 0.999 <= float(b["reach"]) <= 1
            assert 0 <= float(b["p50"]) <= float(b["p95"])
            assert 0 <= float(b["replay_on_time_at_p95"]) <= 1
            assert int(b["speed_evaluations"]) >= 0
            stops = int(b["stops"])
            assert 0 <= int(b["adaptive_legs"]) <= 1 + stops
            assert int(b["minimum_stops"] or 0) <= stops
            if meta["stop_limit"] is not None:
                assert stops <= meta["stop_limit"]
            if not stops:
                assert float(b["pause"]) == float(b["charge"]) == 0
            for key in ("km", "minutes", "drive", "pause", "kwh", "charge", "euros"):
                assert float(b[key]) >= 0
            assert float(b["drive"]) + float(b["pause"]) == pytest.approx(
                float(b["minutes"]), abs=2e-6
            )
            assert meta["risk"] == "neutral" and float(b["penalty"]) == 0
            assert float(b["euros"]) + meta["vot"] * float(
                b["minutes"]
            ) == pytest.approx(float(b["score"]), abs=2e-6)
            if not int(b["speed_evaluations"]):
                for key in (
                    "score",
                    "reach",
                    "stops",
                    "minutes",
                    "euros",
                    "kwh",
                    "km",
                    "replay_score_delta",
                ):
                    assert a[key] == b[key]
