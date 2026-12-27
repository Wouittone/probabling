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


@pytest.fixture
def climate(field, monkeypatch):
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/cabin.py")


def test_time_weighted_heating_and_cooling_power(climate):
    records = [
        (2, t, 42, -83, 60, 10, -1, 400, ac, heat)
        for t, ac, heat in [(0, 100, 500), (1000, 200, 2000), (5000, 100, 1500)]
    ]
    assert climate["power"](records) == pytest.approx((1.4 + 4 * 1.9) / 5)
    assert climate["power"]([records[0][:-1] + (float("nan"),), *records[1:]]) is None
    with pytest.raises(ValueError):
        climate["power"](records[::-1])


def test_local_cabin_estimate_holds_out_vehicle_and_time(climate):
    from dataclasses import replace

    import numpy as np

    target = climate["Drive"](b"A", False, -7, 5, 1, 5, 5, 12, np.array([]))
    others = [
        replace(target, early=True, cabin_kw=7),
        replace(target, vehicle=b"B", early=True, temperature=-9, cabin_kw=0.5),
        replace(target, vehicle=b"B", early=True, temperature=-4, cabin_kw=6),
        replace(target, vehicle=b"C", early=False, temperature=-7, cabin_kw=1.5),
    ]
    result = climate["estimate"](target, others)
    assert result["laboratory"] == 2.2
    assert result["other_vehicles"] == pytest.approx(22.5 / 11)
    assert result["observed_after_trip"] == 5
    assert (
        climate["estimate"](replace(target, temperature=-20), others)["other_vehicles"]
        == 4.1
    )
    assert (
        climate["estimate"](replace(target, temperature=40), others)["laboratory"]
        == 1.1
    )


def test_published_cabin_load_comparison_preserves_field_population():
    import json
    from pathlib import Path

    root = Path("benchmarks")
    field = json.loads((root / "field.json").read_bytes())
    cabin = json.loads((root / "cabin.json").read_bytes())
    for key in ("source", "graph", "terrain", "total", "excluded", "first_test_day"):
        assert cabin[key] == field[key]
    assert cabin["all"]["drives"] == cabin["total"] - sum(cabin["excluded"].values())
    assert cabin["all"]["vehicles"] == 3
    assert cabin["later"]["drives"] == field["all_routed"]["test"]
    assert (
        cabin["later"]["predictions"]["default"]["kwh"]
        == field["all_routed"]["battery_kwh"]["default"]
    )
    matched = field["distance_within_10pct"]
    assert (
        cabin["distance_within_10pct"]["drives"] == matched["train"] + matched["test"]
    )
    winter = cabin["at_or_below_freezing"]
    assert (winter["drives"], winter["vehicles"]) == (54, 2)
    for group in ("all", "later", "distance_within_10pct", "at_or_below_freezing"):
        panel = cabin[group]
        results = panel["predictions"]
        assert results["default"]["kw_mae"] == panel["observed_kw_mean"]
        assert results["observed_after_trip"]["kw_mae"] == 0
        for row in results.values():
            kwh = row["kwh"]
            assert 0 <= kwh["p95_coverage"] <= kwh["q999_coverage"] <= 1
            for metric in ("p95_coverage", "q999_coverage"):
                hits = kwh[metric] * panel["drives"]
                assert hits == pytest.approx(
                    round(hits), abs=panel["drives"] * 0.000051
                )
        for label in ("laboratory", "other_vehicles"):
            kwh = results[label]["kwh"]
            assert (kwh["mae"] < results["default"]["kwh"]["mae"]) == (panel is winter)
            assert (
                results["default"]["kwh"]["q999_coverage"]
                < kwh["q999_coverage"]
                < 0.999
            )
