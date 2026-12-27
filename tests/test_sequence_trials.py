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


def test_charge_grid_pairs_cannot_change_the_upstream_search(sequence):
    initial = {
        "id": "a",
        "curve": "id4",
        "status": "ok",
        "score": "27",
        "original_score": "33",
        "links_original_score": "30",
        "links_extra_evaluations": "3",
        "adaptive_legs": "1",
        "minutes": "24",
        "drive": "21",
        "pause": "3",
        "stops": "2",
        "kwh": "3",
        "euros": "7.80",
        "replay_score_delta": "0.02",
        "ms": "45",
    }
    changed = {
        **initial,
        "grid_original_score": "27",
        "grid_seeds": "1",
        "grid_extra_evaluations": "1",
        "score": "26.50",
    }
    reference = [dict(initial, planner_score="27", reference_score="26.75")]

    def run(row):
        return sequence["paired"]([initial], [row], reference, [initial], method="grid")

    result = run(changed)
    assert result["control_vs_battery_dijkstra"]["higher"] == 1
    assert result["grid_vs_battery_dijkstra"]["lower"] == 1
    assert result["requests_with_grid_seeds"] == result["extra_evaluations"] == 1
    for field in (
        "links_original_score",
        "original_score",
        "grid_original_score",
        "links_extra_evaluations",
    ):
        with pytest.raises(ValueError):
            run(dict(changed, **{field: "100"}))

    wide = {
        **changed,
        "via_original_score": changed["score"],
        "via_extra_evaluations": "4",
        "via_sites": "2",
        "via_eligible": "5",
        "via_direct_legs": "4",
        "score": "25.70",
    }

    def compare(row):
        baseline = [dict(reference[0], planner_score=changed["score"])]
        return sequence["paired"]([changed], [row], baseline, [changed], method="via")

    stats = compare(wide)
    assert stats["via_vs_battery_dijkstra"]["lower"] == 1
    assert (
        stats["requests_with_eligible_sites"] == stats["requests_with_direct_legs"] == 1
    )
    assert stats["extra_evaluations"] == 4
    for field in (
        "links_original_score",
        "grid_seeds",
        "grid_original_score",
        "via_sites",
        "via_direct_legs",
        "via_original_score",
    ):
        with pytest.raises(ValueError):
            compare(dict(wide, **{field: "100"}))
