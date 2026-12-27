"""Check the units and group anchoring in the published speed comparison."""

import json
import runpy
from pathlib import Path

import numpy as np
import pytest

from probabling.continent.calibration import consumption


def test_arizona_range_comparison():
    track = runpy.run_path("scripts/continent/track.py")
    report = track["compare"]()
    assert report == json.loads(Path("benchmarks/track.json").read_bytes())
    for i, ranges in enumerate(track["RANGES"].values()):
        vehicles = track["TRACK"]["50000_miles"][2 * i : 2 * i + 2]
        assert round(np.mean([miles for miles, _ in vehicles])) == ranges[0]
    rows = report["range_at_50000_miles"]
    assert len(rows) == 4
    for row in rows:

        def rate(mph):
            return consumption("leaf", mph * 1.609344, 0)

        assert row["constant_mi"] * rate(45) == pytest.approx(
            row["modeled_mi"] * rate(row["mph"]), abs=2e-5
        )
        assert row["observed_mi"] < row["modeled_mi"] < row["constant_mi"]
    assert report["speed_dependent"]["overpredictions"] == 4
