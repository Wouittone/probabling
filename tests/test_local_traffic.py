"""Reproduce the sample split and one-sided travel-time checks without VED."""

import runpy
from array import array
from datetime import datetime

import pytest


@pytest.fixture
def traffic(monkeypatch):
    pytest.importorskip("openpyxl")
    pytest.importorskip("scipy")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/local_traffic.py")


def test_vehicle_and_time_exclusions(traffic):
    dates = [datetime(2018, month, 1) for month in (4, 5, 6, 7)]
    groups = {
        tuple(traffic["partition"](str(i).encode(), day) for day in dates)
        for i in range(100)
    }
    assert groups == {
        ("fit", "calibrate", "calibrate", None),
        (None, None, None, "unseen"),
    }


def test_traffic_cadence_order_and_units(traffic):
    records = array("d")
    for i in reversed(range(13)):
        records.extend([1.5, 10_000 * i, 42, -83, 60])
    read = traffic["traffic_fragment"]
    fragment = read(records)
    assert fragment.when == datetime(2017, 11, 1, 12)
    assert fragment.minutes == fragment.km == 2
    assert read(records[5:]) == "short"
    records[1] += 6000
    assert read(records) == "cadence"


def test_calibration_rank_and_separation(traffic):
    # 39 calibration scores give rank 38, leaving the outlier above it.
    row = {"km": 8, "minutes": 10, "p95": 12, "obs_min": 12, "peak": True}
    later = [dict(row, obs_min=12 * 1.2 * i) for i in range(1, 40)]
    fit = traffic["calibration"]
    factor, upper, params = fit([row], later)
    assert params["rank"] == 38
    assert upper == pytest.approx(38)
    assert factor(dict(row, peak=False)) == pytest.approx(1.2)
    # Neither the observed test duration nor calibration scores enter the
    # fitted point forecast. Changes to calibration affect its upper bound.
    altered = [dict(r, obs_min=2 * r["obs_min"]) for r in later]
    new_factor, new_upper, _ = fit([row], altered)
    assert new_factor(dict(row, obs_min=999)) == factor(row)
    assert new_upper == pytest.approx(2 * upper)
    with pytest.raises(ValueError, match="19 calibration"):
        fit([row], later[:18])


def test_quantile_loss_penalizes_late_arrival(traffic):
    rows = [{"minutes": 8, "p95": 10, "obs_min": y} for y in [6, 10, 12]]
    result = traffic["score"](rows, lambda row: 1, 1)
    assert result["p95_coverage"] == 0.6667
    assert result["p95_pinball_minutes"] == pytest.approx((4 * 0.05 + 2 * 0.95) / 3)
