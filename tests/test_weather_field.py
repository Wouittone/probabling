"""Chronological calibration checks using only the published aggregates."""

import json
import math
import runpy
from pathlib import Path

import numpy as np
import pytest


@pytest.fixture
def study(monkeypatch):
    pytest.importorskip("scipy")
    pytest.importorskip("openpyxl")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/weather_field.py")


def test_log_moment_fit_deducts_known_variation(study):
    d = np.exp(np.tile([-0.1, 0.1], (3, 1)))
    obs = np.exp([0.3, 0.5, 0.7])
    fit = study["fit"](obs, d)
    assert fit["log_sd"] == pytest.approx(math.sqrt(0.03))
    assert fit["scale"] == pytest.approx(math.exp(0.515))
    assert fit["relative_sd"] == pytest.approx(math.sqrt(math.expm1(0.03)))
    with pytest.raises(ValueError):
        study["fit"]([1], d[:1])


def test_dispersion_is_distinct_from_one_sided_coverage(study):
    result = study["coverage"]([1, 3, 4], [[1, 1, 3, 4]] * 3)
    assert result["count"] == 3
    assert result["within_one_sd"] == 1
    assert result["below_p95"] == 2
    assert result["below_q999"] == 3


def test_frozen_holdouts_use_chronological_splits_and_report_misses():
    root = Path("benchmarks/north-america/weather")
    data = json.loads((root / "field.json").read_bytes())
    leaf = data["leaf_kwh"]
    assert leaf["fit_cases"] == 228 and leaf["default"]["count"] == 92
    assert leaf["default"]["below_q999"] == 84
    matched = leaf["within_10pct_distance"]["default"]
    assert matched["below_q999"] == 66 and matched["count"] == 69
    assert leaf["earlier_fit"]["mae"] > leaf["default"]["mae"]
    id4 = data["id4_plug_minutes"]
    assert id4["fit_cases"] == id4["default"]["count"] == 12
    assert id4["default"]["within_one_sd"] == 0
    assert id4["earlier_fit"]["within_one_sd"] == 6
    assert id4["earlier_fit"]["below_p95"] == 10
    assert id4["fitted"]["relative_sd"] > data["conditions"]["power_relative_sd"]
