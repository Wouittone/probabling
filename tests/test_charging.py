import math

import numpy as np
import pytest

from probabling.charging import CURVES, EFFICIENCY, Curve


@pytest.mark.parametrize(
    ("key", "seconds"),
    [("ioniq5", 973), ("id4", 1657), ("model3", 1948), ("leaf", 3341)],
)
def test_reference_window(key, seconds):
    c = CURVES[key]
    cap = c.usable_kwh
    assert 60 * c.at(350).minutes(0.1 * cap, 0.8 * cap, cap) == pytest.approx(
        seconds, rel=0.01
    )


def test_integrates_both_station_crossings_exactly():
    curve = Curve("test", 100, ((0, 50), (50, 150), (100, 50)))
    expected = (math.log(2) / 100 + 0.5 / 100) * 6000 / EFFICIENCY
    assert curve.at(100).minutes(0, 100, 100) == pytest.approx(expected)


@pytest.mark.parametrize("curve", list(CURVES.values()))
def test_station_limit_within_one_rounding_unit_of_a_knot(curve):
    with np.errstate(all="raise"):
        for _, power in curve.knots:
            reference = curve.at(power).cumulative(1)
            for limit in (math.nextafter(power, 0), math.nextafter(power, math.inf)):
                battery = curve.at(limit)
                assert np.all(np.diff(battery.x) > 0)
                assert battery.cumulative(1) == pytest.approx(reference, rel=1e-12)


def test_decimal_derating_equal_to_seven_kw_at_model3_knot():
    # 0.28 * 25 rounds to 7.000000000000001 on binary64.
    curve = CURVES["model3"]
    clipped = curve.at(7, power_factor=0.28)
    full = curve.at(25)
    assert clipped.cumulative(1) == pytest.approx(full.cumulative(1) / 0.28)


@pytest.mark.parametrize("curve", list(CURVES.values()))
def test_taper_additivity_power_cap_and_vectorization(curve):
    cap = curve.usable_kwh
    grid = np.linspace(0, cap, 101)
    full = curve.at(500)
    t = full.minutes(grid[:-1], grid[1:], cap)
    assert np.all(t > 0)
    assert t.sum() == pytest.approx(full.minutes(0, cap, cap))
    assert t[-1] > t[20]
    assert np.all(curve.at(50).minutes(grid[:-1], grid[1:], cap) >= t - 1e-10)
    assert curve.at(10).minutes(0, 0, cap) == 0
    with pytest.raises(ValueError):
        full.minutes(0, cap + 1, cap)
    with pytest.raises(ValueError):
        full.minutes(cap, 0, cap)
    with pytest.raises(ValueError):
        curve.at(float("nan"))


@pytest.mark.parametrize(
    ("key", "seconds"),
    [("ioniq5", 1163), ("model3", 1939), ("id4", 1863), ("leaf", 11043)],
)
def test_high_soc_reference_window(key, seconds):
    c = CURVES[key]
    cap = c.usable_kwh
    assert 60 * c.at(350).minutes(0.8 * cap, cap, cap) == pytest.approx(
        seconds, rel=0.01
    )


def test_pack_derating_precedes_station_clipping():
    curve = Curve("test", 100, ((0, 100), (100, 100)))
    slow = curve.at(50, power_factor=0.62)
    assert slow.minutes(10, 80, 100) == pytest.approx(70 * 60 / (50 * EFFICIENCY))
    high = curve.at(150, power_factor=0.62)
    assert high.minutes(10, 80, 100) == pytest.approx(70 * 60 / (62 * EFFICIENCY))
    for factor in (0, 1.1, float("nan")):
        with pytest.raises(ValueError):
            curve.at(100, power_factor=factor)
