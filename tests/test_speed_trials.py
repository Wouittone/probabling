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
