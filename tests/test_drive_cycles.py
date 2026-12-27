"""Conservation checks independent of measured ratings or network access."""

import runpy

import numpy as np
import pytest


@pytest.fixture
def cycles(monkeypatch):
    pytest.importorskip("openpyxl")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/drive_cycles.py")


def test_work_over_acceleration_and_regeneration(cycles):
    # 0, 10, 10, 0 m/s. Wheel energy is kinetic energy on the first
    # second and is partly recovered on braking. Include the idle second.
    mph = np.array([0, 10, 10, 0, 0]) / 0.44704
    assert cycles["distance_km"](mph) == pytest.approx(0.020)
    wheel = cycles["work"](mph, [0, 0, 0], 2000)
    np.testing.assert_allclose(wheel, [100000, 0, -100000, 0])
    grid = (100000 / 0.90 - 60000 + 4 * 700) / 3600000 / 0.9
    assert cycles["cycle_energy"](mph, [0, 0, 0], 2000) == pytest.approx(grid * 5000)


def test_integrates_polynomial_force_with_linear_speed(cycles):
    # One second from 0 to 20 mph, then another second back to rest.
    # Integrate v, v² and v³ independently over each linear ramp.
    mph = np.array([0.0, 20.0, 0.0])
    wheel = cycles["work"](mph, (16, 2, 0.1), 1000)
    joules = 4.448221615 * 0.44704 * (16 * 10 + 2 * 20**2 / 3 + 0.1 * 20**3 / 4)
    assert wheel.sum() == pytest.approx(2 * joules)


def test_cycle_requires_seconds_and_zero_at_both_ends(cycles, tmp_path):
    path = tmp_path / "drive.txt"
    for data in (
        "0 0\n2 5\n3 0",
        "0 1\n1 0",
        "0 0\n1 2",
        "0 0\n1 nan\n2 0",
        "0 0\n1 0",
    ):
        path.write_text("Title\nHeader\n" + data)
        with pytest.raises(ValueError):
            cycles["schedule"](path)
    path.write_text("Title\nHeader\n0 0\n1 7\n2 0")
    assert cycles["schedule"](path).tolist() == [0, 7, 0]


def test_test_weight_is_part_of_cycle_match(cycles):
    k = (2023, "ev", "a")
    rating = ("EV", "A", 18, 19)
    schedule = np.array([0, 20, 0])
    abc = (25, 0.04, 0.01)
    match = cycles["match"]
    args = [schedule, schedule], {"offset": [0.02, 0.02]}, [0.95, 1.15]
    assert not match(*args, {k: {(*abc, 4000), (*abc, 4500)}}, {k: [rating]})
    (row,) = match(*args, {k: {(*abc, 4000)}}, {k: [rating]})
    assert row["kg"] == pytest.approx(4000 * 0.45359237)
    assert row["adjusted_city"] == pytest.approx(row["raw_city"] * 0.95)


def test_published_cycle_groups_and_scales(cycles):
    import csv
    import json
    from pathlib import Path

    from probabling.continent.calibration import model

    result = json.loads(Path("benchmarks/cycles.json").read_text())
    with Path("benchmarks/cycles.csv").open() as stream:
        values = list(csv.DictReader(stream))
    assert result["cycle_seconds"] == [1369, 765]
    np.testing.assert_allclose(result["cycle_km"], [11.99024, 16.50655], atol=1e-5)
    fit = model()["energy"]
    reference = result["calibration_2024"]
    ratios = [
        np.divide(reference["labels"][car], reference["raw"][car]) for car in fit["abc"]
    ]
    np.testing.assert_allclose(np.mean(ratios, axis=0), reference["scale"])
    seen = set()
    for row in values:
        name = cycles["key"](row["year"], row["make"], row["model"])
        assert name not in seen and name[0] != 2024
        seen.add(name)
        for key in row:
            if key not in ("year", "make", "model"):
                row[key] = float(row[key])
        proxy = cycles["predict"]([row[k] for k in ("a", "b", "c")], fit)
        for col, label in enumerate(("city", "highway")):
            assert row["proxy_" + label] == pytest.approx(proxy[col], abs=5.1e-7)
            assert row["adjusted_" + label] == pytest.approx(
                row["raw_" + label] * reference["scale"][col], abs=1.2e-6
            )
    metrics = cycles["metrics"]
    for year, group in result["by_year"].items():
        assert metrics([r for r in values if r["year"] == year]) == group
    for years, group in [
        ({"2022", "2023"}, "earlier_paired_tests"),
        ({"2025", "2026"}, "previously_evaluated_years"),
        ({"2027"}, "additional_years"),
    ]:
        assert metrics([r for r in values if r["year"] in years]) == result[group]
