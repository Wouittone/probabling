"""A different tie in a static road optimum can change either EV outcome."""

import runpy

import pytest


@pytest.fixture
def trials(monkeypatch):
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/shortcut_trials.py")


def test_report_both_directions_and_different_replay_winner(trials):
    base = [
        {
            "id": name,
            "curve": "id4",
            "region": "X",
            "status": "ok",
            "score": "30.0",
            "stops": "2",
            "minutes": "35",
            "kwh": "14",
            "km": "110",
            "euros": "2",
            "replay_score_delta": "0.1",
        }
        for name in "ABCD"
    ]
    new = [
        dict(base[0], score="30.3", replay_score_delta="-0.4"),
        dict(base[1], score="29.7", stops="1"),
        dict(base[2], score="30.01"),
        dict(base[3], status="deadline", score=""),
    ]
    result = trials["evaluate"](base, new[::-1])
    assert result["requests"] == 4 and result["both"] == 3
    assert result["differences"] == {"ok_to_deadline": 1, "stops": 1, "score": 3}
    assert result["original_draws"] == {
        "higher": 1,
        "lower": 1,
        "tied": 1,
        "worst_saving": -0.3,
        "best_saving": 0.3,
    }
    assert result["replay"]["lower"] == 2
    with pytest.raises(ValueError, match="Unpaired"):
        trials["evaluate"](base, new[:-1])
    with pytest.raises(ValueError, match="endpoints"):
        trials["evaluate"](base, [*new[:-1], dict(new[-1], origin_snap_m="100")])
