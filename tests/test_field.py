"""Sensor integration and time-split calibration without recorded trips."""

import runpy
from datetime import datetime

import pytest


@pytest.fixture(scope="module")
def field():
    pytest.importorskip("openpyxl")
    pytest.importorskip("scipy")
    return runpy.run_path("scripts/continent/field.py")


def test_regeneration_and_units(field):
    # At 60 km/h, two minutes span 2 km. The terminals normally draw
    # 40 kW. Midway through, one 10 s sample regenerates 8 kW instead.
    readings = [
        (2.5, 10000 * i, 42, -83, 60, 10, 20 if i == 6 else -100, 400)
        for i in range(13)
    ]
    record = field["integrate"](readings)
    assert record.when == datetime(2017, 11, 2, 12)
    assert record.minutes == 2 and record.km == 2
    assert record.kwh == pytest.approx((40 * 120 - 48 * 10) / 3600)
    assert field["integrate"](readings[:10]) == "short"
    assert field["integrate"](readings[::2]) == "cadence"


def test_fit_does_not_read_future_observations(field):
    rows = [
        {
            "train": i < 3,
            "max_snap_m": 50,
            "temp": 10,
            "obs_min": 5,
            "obs_km": 4,
            "obs_kwh": kwh,
            "km": 4,
            "kwh": 0.5,
            "minutes": 4,
            "p95": 5,
        }
        for i, kwh in enumerate([0.4, 0.5, 0.6, 0.5])
    ]
    a = field["validate"](rows)
    rows[-1].update(obs_kwh=3, obs_min=6)
    b = field["validate"](rows)
    assert a["fit"] == b["fit"]
    assert a["fit"]["minutes_factor"] == pytest.approx(1.25)
    assert a["battery_kwh"]["default"]["q999_coverage"] == 1
    assert b["battery_kwh"]["default"]["q999_coverage"] == 0
    assert a["minutes"]["default"]["p95_coverage"] == 1
    assert b["minutes"]["default"]["p95_coverage"] == 0
