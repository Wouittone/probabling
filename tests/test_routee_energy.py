"""Reproduce the external model inputs without requiring the optional forests."""

import runpy
from collections import Counter
from types import SimpleNamespace

import numpy as np
import pytest

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ARC, SIGNAL, cost


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/routee_energy.py")


def roads():
    return np.array(
        [
            (0, 10000, 1, 0, 100, 0, -25),
            (1, 10000, 2, 0, 100, 0, -25),
            (2, 10000, 3, 0, 100, SIGNAL, -25),
            (2, 5000, 4, 0, 100, SIGNAL, 25),
            (3, 5000, 5, 6, 40, 0, 10),
        ],
        dtype=ARC,
    )


def test_unique_inputs_preserve_physical_units_and_signal_delays(study):
    d = Driving(Trip(curve="model3"))
    arcs = roads()
    subset, inverse = study["representatives"](arcs)
    assert len(subset) == 4 and inverse[0] == inverse[1]
    distance, speed, grade = study["features"](d, arcs, "normal")
    np.testing.assert_allclose(distance, np.array([1, 1, 1, 0.5, 0.5]) / 1.609344)
    np.testing.assert_allclose(grade, [-2.5, -2.5, -2.5, 2.5, 1.0])
    np.testing.assert_allclose(distance * 60 / speed, cost(d.time, arcs))
    assert speed[3] < speed[2] < speed[0] < 100 / 1.609344
    for actual, expected in zip(
        study["features"](d, subset, "normal"), (distance, speed, grade), strict=True
    ):
        np.testing.assert_array_equal(actual[inverse], expected)
    unique = arcs.copy()
    unique["dm"][1] = 2**32 - 1
    assert len(study["representatives"](unique)[0]) == len(arcs)


def test_grouped_network_includes_negative_values_and_repeated_roads(study, tmp_path):
    arcs = roads()
    network = SimpleNamespace(
        arcs=arcs,
        stats={"arcs": len(arcs)},
        coords=np.array([[39, -80], [40, -79], [40, -79], [39, -80]], dtype="i4")
        * 10_000_000,
    )
    drivers = {curve: Driving(Trip(curve=curve)) for curve in study["MODELS"]}
    sizes = []

    def estimate(distance, speed, grade):
        sizes.append(len(distance))
        return distance * np.where(grade < 0, -0.01, 2.0) - 0.0001 * speed

    parts = study["survey"](
        network, drivers, {k: estimate for k in drivers}, 0, len(arcs)
    )
    assert sizes == [4, 3, 4, 3]
    result = study["write"](tmp_path, network, parts, {})
    assert (tmp_path / "energy.csv.gz").exists()
    for curve, d in drivers.items():
        profile = result["profiles"][curve]
        total = profile["all"]
        assert total["arcs"] == 5 and total["dm"] == 40_000
        assert profile["cells"] == 2 and profile["classes"]["motorway"]["arcs"] == 4
        assert total["normal_negative_arcs"] == total["eco_negative_arcs"] == 3
        assert (
            total["normal_negative_dm"] == 30_000 and total["normal_above_dm"] == 10_000
        )
        assert (
            total["changed_arcs"] == 4
            and total["changed_dm"] == total["opposite_dm"] == 35000
        )
        expected = study["observations"](d, estimate, arcs)
        for column, values in expected.items():
            assert total[column] == pytest.approx(values.sum(), abs=1e-8)
    with pytest.raises(ValueError, match="Invalid RouteE"):
        study["observations"](d, lambda dist, *args: np.full(len(dist), np.nan), arcs)
    parts["leaf"]["roads"]["0"] = Counter(parts["leaf"]["roads"]["0"])
    parts["leaf"]["roads"]["0"]["dm"] -= 1
    with pytest.raises(ValueError, match="Inconsistent"):
        study["write"](tmp_path, network, parts, {})
