"""Reproducible conditions, physical directions, exact caps and uncertainty."""

import csv
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from test_continental_energy import Line, station

from probabling.charging import CURVES
from probabling.continent.driving import ENERGY, Driving, Trip
from probabling.continent.search import Leg
from probabling.continent.weather import Conditions, Weather, acceptance

CALM = Conditions(
    wind_sd_mps=0,
    pressure_sd_kpa=0,
    temperature_sd_c=0,
    rolling_relative_sd=0,
    power_relative_sd=0,
)


class Road(Line):
    def __init__(self, lengths, speed=120):
        super().__init__(lengths, speed)
        self.offsets = np.arange(len(lengths) + 2, dtype=np.uint32)
        self.offsets[-1] -= 1


def field(conditions=CALM, lengths=(5, 5), **settings):
    req = Trip(conditions=conditions, **settings)
    return Weather(Road(lengths), Driving(req))


def leg(*arcs, mode="normal", cruise=b""):
    return Leg(None, 0, mode, np.asarray(arcs, dtype=np.uint32), None, cruise)


@pytest.mark.parametrize("option", list(Conditions.__dataclass_fields__))
def test_uncertainty_inputs_are_bounded_and_finite(option):
    for value in (float("inf"), float("nan"), -100):
        with pytest.raises(ValueError):
            Conditions(**{option: value})


@pytest.mark.parametrize("vehicle", CURVES)
@pytest.mark.parametrize("terrain", [True, False])
def test_calm_reference_recovers_nominal_arc_cost_for_every_speed(vehicle, terrain):
    f = field(curve=vehicle, hvac_kw=2, consumption_factor=1.2, use_terrain=terrain)
    f.network.arcs["grade"] = [-90, 45]
    f.network.arcs["flags"] = [4, 17]
    f.network.arcs["road"] = [0, 3]
    for mode in ("normal", "eco", "steady", "range", "adaptive"):
        segments = leg(
            0, 1, mode=mode, cruise=b"\x00\x02" if mode == "adaptive" else b""
        )
        actual = f.demand(segments)
        nominal = segments.select(lambda m: f.driving.summarize(f.network.arcs, m))
        assert np.allclose(actual, nominal[:, ENERGY].sum(), atol=1e-12, rtol=0)


def test_same_arc_same_speed_responds_to_wind_direction_temperature_and_pressure():
    def energy(**kwargs):
        return field(replace(CALM, **kwargs)).demand(leg(0))[0]

    base = energy()
    assert energy(wind_east_mps=4) < base < energy(wind_east_mps=-4)
    assert base < energy(wind_north_mps=4) < energy(wind_east_mps=-4)
    assert energy(pressure_kpa=90) < base < energy(pressure_kpa=104)
    assert energy(temperature_c=24) < base < energy(temperature_c=-10)
    west = field(replace(CALM, wind_east_mps=4))
    west.network.coords[:, 1] *= -1
    assert west.demand(leg(0))[0] == pytest.approx(energy(wind_east_mps=-4))


def test_road_draws_are_additive_correlated_and_order_independent():
    f = field(Conditions())
    a, b = f.demand(leg(0)), f.demand(leg(1))
    assert np.all(a > 0) and a.std() > 0
    assert 0.5 < np.corrcoef(a, b)[0, 1] < 0.95
    assert np.allclose(a + b, f.demand(leg(0, 1)))
    other = field(Conditions())
    assert np.array_equal(b, other.demand(leg(1)))
    assert np.array_equal(a, other.demand(leg(0)))
    assert not np.array_equal(a, field(Conditions(), seed=99).demand(leg(0)))
    check = Weather(f.network, f.driving, validation=True)
    assert not np.array_equal(a, check.demand(leg(0)))
    assert f.demand(leg()).max() == 0


def test_surface_variation_survives_without_wind_and_differs_by_road_class():
    f = field(replace(CALM, rolling_relative_sd=0.07))
    f.network.coords[2] = f.network.coords[1]
    f.network.arcs["road"][1] = 2
    a, b = f.demand(leg(0)), f.demand(leg(1))
    assert a.std() > 0
    assert 0.15 < np.corrcoef(a, b)[0, 1] < 0.35


def test_reference_temperature_and_paired_cold_tests():
    with Path("benchmarks/argonne.csv").open() as source:
        values = [
            float(row["cold_soak_avg_kw_10_80"]) / float(row["avg_kw_10_80"])
            for row in csv.DictReader(source)
            if row["cold_soak_avg_kw_10_80"]
        ]
    assert len(values) == 7
    assert acceptance(-7) == pytest.approx(np.median(values))
    assert acceptance(23) == acceptance(27) == 1
    warm = field(replace(CALM, temperature_c=23))
    cold = field(replace(CALM, temperature_c=-7))
    preheated = field(replace(CALM, temperature_c=-7, pack_warming_c=30))
    s = station(1, 350)
    assert warm.session(s).power_kw(0.5)[0] == preheated.session(s).power_kw(0.5)[0]
    assert warm.session(s).minutes(10, 50, 77)[0] == pytest.approx(
        cold.session(s).minutes(10, 50, 77)[0] * np.median(values)
    )


def test_power_sd_is_relative_to_the_conditional_arithmetic_mean():
    f = field(
        replace(CALM, temperature_c=23, power_relative_sd=0.03),
        curve="leaf",
        samples=32768,
    )
    site = replace(station(1, 150), plug="chademo")
    rate = f.session(site).power_kw(0.5)
    assert rate.mean() == pytest.approx(39, abs=0.025)
    assert rate.std() == pytest.approx(39 * 0.03, rel=0.02)
    assert np.allclose(f.session(site).power_kw(0.6) / 28, rate / 39)
    assert abs(np.corrcoef(rate, f.session(site, 1).power_kw(0.5))[0, 1]) < 0.03
    assert f.session(replace(site, kw=20)).power_kw(0.5).std() == 0


def test_shared_temperature_couples_charging_to_consumption():
    f = field(replace(CALM, temperature_sd_c=1))
    a = f.demand(leg(0))
    kw = f.session(station(1, 350)).power_kw(0.5)
    assert np.corrcoef(a, kw)[0, 1] < -0.99


def test_request_caches_do_not_retain_completed_routes():
    import weakref

    env = field(Conditions())
    env.demand(leg(0))
    env.session(station(1))
    handle = weakref.ref(env)
    del env
    assert handle() is None
    assert field(Conditions()).session(station(1)).power_kw(0.5).std() > 0


def test_python_and_cli_enable_identical_uncertainty_by_default():
    from probabling.continent.cli import parser, request

    for vehicle in CURVES:
        options = ["--curve", vehicle]
        current = Trip(curve=vehicle)
        assert current == request(parser().parse_args(options))
        assert current.conditions == Conditions()
        legacy = request(parser().parse_args([*options, "--legacy-model"]))
        assert legacy == replace(current, conditions=None)
        assert legacy.conditions is None
