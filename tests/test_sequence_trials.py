"""Station-sequence comparisons must retain controls, failures and replays."""

import runpy

import pytest


@pytest.fixture
def sequence(monkeypatch):
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/sequence_trials.py")


def test_charger_comparison_pairs_each_score_with_the_correct_reference(sequence):
    initial = {
        "id": "test",
        "curve": "leaf",
        "status": "ok",
        "original_score": "14",
        "score": "13.9",
        "euros": "3.9",
        "drive": "5",
        "minutes": "12.5",
        "pause": "7.5",
        "stops": "2",
        "kwh": "8",
        "adaptive_legs": "1",
        "ms": "34",
        "replay_score_delta": "0.05",
    }
    linked = {
        **initial,
        "minutes": "12",
        "pause": "7",
        "score": "13.5",
        "links_original_score": "13.9",
        "links_direct_legs": "5",
        "links_extra_evaluations": "4",
        "stops": "1",
        "replay_score_delta": "0.6",
    }
    missing = {
        **linked,
        "id": "none",
        "score": "",
        "original_score": "",
        "links_original_score": "",
        "links_direct_legs": "0",
        "links_extra_evaluations": "0",
        "status": "range_unreachable",
    }
    ref = [
        dict(initial, planner_score="14", reference_score="13.8"),
        dict(missing, planner_score="", reference_score=""),
    ]

    def run(row):
        return sequence["paired"](
            [initial, missing],
            [row, missing],
            ref,
            [dict(initial, score="14"), missing],
        )

    result = run(linked)
    assert result["control_vs_battery_dijkstra"]["higher"] == 1
    assert result["links_vs_battery_dijkstra"]["lower"] == 1
    assert result["links_vs_battery_dijkstra"]["neither"] == 1
    assert result["change_in_stops"] == result["requests_with_direct_legs"] == 1
    assert result["original_draws"]["lower"] == result["replay"]["higher"] == 1
    assert result["extra_evaluations"] == 4
    for field in ("original_score", "links_original_score", "score"):
        with pytest.raises(ValueError):
            run(dict(linked, **{field: "99"}))
