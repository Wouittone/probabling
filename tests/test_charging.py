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


@pytest.mark.parametrize("curve", list(CURVES.values()))
@pytest.mark.parametrize("limit", [2, 7.2, 39, 50, 124.8, 250, 500])
def test_session_curves_match_individually_scaled_analytic_integrals(curve, limit):
    from probabling.charging import SessionCurves

    rng = np.random.default_rng(42)
    scale = np.r_[0.28, 1, 1.05, rng.uniform(0.35, 1.25, 30)]
    arrival = np.r_[0, 0, 0, rng.uniform(0, 0.9, 30)]
    target = np.r_[1, 1, 1, rng.uniform(arrival[3:], 1)]
    pack = curve.usable_kwh
    scaled = SessionCurves(curve, limit, scale)
    # P = min(F × curve, limit) = F × min(curve, limit/F).
    expected = [
        curve.at(limit / f).minutes(a * pack, b * pack, pack) / f
        for f, a, b in zip(scale, arrival, target, strict=True)
    ]
    actual = scaled.minutes(arrival * pack, target * pack, pack)
    assert np.allclose(actual, expected, rtol=2e-12, atol=1e-12)
    assert np.all(scaled.power_kw(arrival) <= limit)
    assert np.allclose(scaled.minutes(0, pack, pack)[:3], expected[:3])
    assert np.allclose(scaled.minutes(10, 10, pack), 0)


def test_power_at_fixed_soc_is_variable_until_the_station_binds():
    from probabling.charging import SessionCurves

    curve = Curve("constant", 60, ((0, 40), (100, 40)))
    low = SessionCurves(curve, 30, [0.97, 1.03])
    high = SessionCurves(curve, 80, [0.97, 1.03])
    assert low.power_kw(0.5).std() == 0
    assert high.power_kw(0.5).mean() == pytest.approx(40)
    assert high.power_kw(0.5).std() == pytest.approx(1.2)
    assert low.minutes(5, 40, 60).std() == pytest.approx(0)
    assert high.minutes(5, 40, 60).std() > 0
    for factors in ([1, 0], [1, float("nan")], [], [[1]]):
        with pytest.raises(ValueError):
            SessionCurves(curve, 50, factors)
    with pytest.raises(ValueError):
        high.minutes(20, 19, 60)
    with pytest.raises(ValueError):
        high.minutes([5], [30], 60)
