"""Conditional integration is checked independently by battery propagation."""

import math

import numpy as np
import pytest

from probabling.model import reliability

pytest.importorskip("scipy")
from probabling.continent.energy import (
    Inventory,
    cdf,
    conditional_se,
    leg_budget,
    limit,
    moments,
    probability,
    quantile,
)


def test_constant_weather_matches_the_scalar_lognormal_model():
    d = np.full(32, 25.0)
    for kwh in [0, 20, 25, 30]:
        assert probability(limit(kwh, d), 0.08) == pytest.approx(reliability(kwh, 25))
    assert probability(limit(0, d * 0), 0.08) == 1
    assert quantile(d * 0, 0.08, 0.999) == 0
    assert moments(d, 0.08) == pytest.approx((25, 25 * math.sqrt(math.expm1(0.08**2))))


def test_quantile_is_not_a_gaussian_sd_rule_for_a_skew_mixture():
    d = np.array([5.0, 6, 8, 24])
    mu, sd = moments(d, 0.08)
    need = quantile(d, 0.08, 0.999)
    assert probability(limit(need, d), 0.08) == pytest.approx(0.999, abs=1e-12)
    assert abs((need - mu) / sd - 3.09) > 0.2
    assert quantile(d, 0.08, 0.95) < need


def test_floor_and_required_margin_use_the_same_distribution_with_diversion():
    demand = np.array([4.0, 5, 6, 9])
    budget = leg_budget(demand, 2, 10, 0.08, 0.999)
    mu, sd = moments(demand + 2, 0.08)
    assert budget["mean_kwh"] == mu
    assert budget["sd_kwh"] == sd
    assert budget["allowance_mean_kwh"] == 2
    assert budget["floor_margin_sd"] == pytest.approx((10 - mu) / sd)
    kwh = budget["standalone_required_kwh"]
    assert probability(limit(kwh, demand + 2), 0.08) == pytest.approx(0.999)
    assert budget["standalone_required_sd"] == pytest.approx((kwh - mu) / sd)
    empty = leg_budget(demand * 0, 0, 10, 0.08, 0.999)
    assert empty["standalone_required_kwh"] == 0
    assert empty["standalone_required_sd"] is empty["floor_margin_sd"] is None


def test_weather_search_multiplier_covers_the_worst_leg_in_each_draw():
    from probabling.continent.energy import screened_reach
    from probabling.continent.feasibility import weather_factor

    sim, legs = journey(reach_margin_se=3, deviation_km=5, deviation_minutes=10)
    factor = weather_factor(sim, legs)
    exposures = []
    for leg in legs:
        demand, extra = sim.exposure(leg)
        arcs = sim.network.arcs[leg.arcs]
        # The test station sits directly at the road junction.
        nominal = sim.driving.summarize(arcs, leg.mode)[:, 3].sum() + extra
        exposures.append(limit(nominal * factor, demand + extra))
    p = cdf(np.minimum(*exposures), sim.sigma)
    assert screened_reach(p, 3) == pytest.approx(sim.req.reach, abs=1e-9)


def test_conditional_reach_se_uses_paired_prefix_probabilities():
    prefix = np.array([0.75, 0.95, 0.80, 0.60])
    assert conditional_se(prefix, 0.5 * prefix) == pytest.approx(0)
    assert conditional_se(1.0, prefix) == pytest.approx(prefix.std(ddof=1) / 2)
    assert conditional_se(prefix * 0, prefix * 0) is None
    assert conditional_se(1.0, prefix[:1]) is None


def test_preserve_carry_and_joint_events_even_for_opposing_winds():
    first = np.array([8.0, 15])
    second = first[::-1]
    sigma = 0.1
    prefix = Inventory().advance(16, first)
    state = prefix.advance(10, second)
    # The first scenario carries 8 kWh at X=1. It fails on the second
    # leg unless X <= 16/23. In scenario two, first arrival is binding.
    assert state.safe == pytest.approx([16 / 23, 16 / 15])
    p = probability(state.safe, sigma)
    assert p < min(probability(prefix.leg, sigma), probability(state.leg, sigma))
    assert p != pytest.approx(
        probability(prefix.leg, sigma) * probability(state.leg, sigma)
    )


def test_energy_envelope_matches_every_simulated_inventory_and_reserve():
    rng = np.random.default_rng(2026)
    sigma = 0.08
    x = rng.lognormal(-(sigma**2) / 2, sigma, 30000)
    state = Inventory()
    inventory = np.zeros(len(x))
    arrived = np.ones(len(x), bool)
    safe = arrived.copy()
    for target in [12, 4, 8, 7, 9]:
        d = rng.uniform(1, 10, len(x))
        reserve = rng.uniform(0, 2)
        inventory = np.maximum(inventory, target) - d * x
        arrived &= inventory >= 0
        safe &= inventory >= reserve * x
        state = state.advance(target, d, reserve)
        assert np.array_equal(x <= state.arrival, arrived)
        assert np.array_equal(x <= state.safe, safe)
    assert abs(cdf(state.safe, sigma).mean() - safe.mean()) < 0.004


def journey(*, site_kw=90, **kwargs):
    from dataclasses import replace

    from test_continental_energy import station
    from test_weather import Road

    from probabling.continent.driving import Driving, Trip
    from probabling.continent.search import Leg
    from probabling.continent.simulate import Simulation
    from probabling.continent.weather import Conditions

    opts = {"conditions": Conditions(), "curve": "leaf", "samples": 4096, "battery": 20}
    req = Trip(**(opts | kwargs))
    site = replace(station(1, site_kw), plug=req.connector)
    first = Leg(None, req.battery, "normal", np.array([0]), site)
    second = Leg(site, 25, "normal", np.array([1]), None)
    return Simulation(Road([60, 75]), Driving(req)), (first, second)


def test_weighted_timing_energy_and_power_with_independent_validation():
    from probabling.continent.simulate import deadline_lower_bound

    sim, legs = journey(
        mode="deadline",
        deadline=10000,
        reach=0.8,
        confidence=0.8,
        deadline_validation=0.95,
    )
    result = sim.run(legs)
    assert result.data == sim.run(legs).data
    assert result["status"] == "ok"
    assert 0.8 < result["on_time"] == result["reach"] < 1
    assert result["reach"] == pytest.approx(
        math.prod(step["energy_confidence"] for step in result["legs"])
    )
    assert result["minutes"] == pytest.approx(result["drive"] + result["pause"])
    assert result["minutes_sd"] ** 2 == pytest.approx(
        result["drive_sd"] ** 2
        + result["pause_sd"] ** 2
        + 2 * result["drive_pause_cov_min2"]
    )
    assert result["kwh_sd"] ** 2 > sum(step["kwh_sd"] ** 2 for step in result["legs"])
    assert result["reach_mc_se"] > 0
    stop = result["legs"][1]["station"]
    assert 33 < stop["power_50_kw"] < 35 and 0.85 < stop["power_50_kw_sd"] < 1.5
    assert 0 < stop["session_kw"] <= stop["kw"]
    assert stop["minutes_sd"] > stop["plug_minutes_sd"] > 0
    assert result["pause_sd"] == stop["minutes_sd"]
    assert sim.validate_deadlines([result])["passed"] == 1
    check = result["deadline_check"]
    assert check["lower"] == pytest.approx(
        deadline_lower_bound(check["hits"], sim.req.samples, 1, 0.05)
    )


def test_power_uncertainty_changes_eta_and_risk_at_fixed_arrival_inventory():
    from dataclasses import replace

    from test_weather import CALM

    cases = []
    for sd in (0, 0.03, 0.05):
        sim, legs = journey(
            conditions=replace(CALM, power_relative_sd=sd),
            mode="averse",
            queue=0,
            traffic_scale=0,
            energy_sigma=1e-8,
        )
        result = sim.run(legs)
        assert result["penalty"] == pytest.approx(result["generalized_sd"] / 2)
        assert result["kwh_sd"] < 1e-5
        cases.append(result["minutes_sd"])
    assert cases[0] < 1e-5 < cases[1] < cases[2]


def test_ac_limit_is_enforced_at_connector_even_with_variable_acceptance():
    from dataclasses import replace

    sim, (a, b) = journey(site_kw=10, ac_kw=6.6)
    ac = replace(b.station, plug="j1772")
    result = sim.run((replace(a, destination=ac), replace(b, station=ac)))
    stop = result["legs"][1]["station"]
    assert stop["power_50_kw"] == pytest.approx(6.6)
    assert stop["power_50_kw_sd"] == pytest.approx(0)
    assert stop["session_kw"] == pytest.approx(6.6)
    assert stop["input_kwh"] == pytest.approx(stop["added_kwh"] / 0.9)


def test_deviation_only_changes_reserve_and_infeasible_diagnostics_remain_finite():
    import json

    sim, legs = journey()
    base = sim.run(legs)
    sim, legs = journey(deviation_km=8, deviation_minutes=15)
    changed = sim.run(legs)
    assert changed["reach"] < base["reach"] == changed["arrival_probability"]
    assert base["minutes"] == changed["minutes"]
    sim, legs = journey(battery=0, samples=1, deadline=10000)
    failed = sim.run(legs)
    assert failed["status"] == "range"
    assert failed["reach"] == failed["on_time"] == 0
    json.dumps(failed.data, allow_nan=False)


def test_charging_floors_solve_for_a_common_sd_margin_under_shared_weather():
    from probabling.continent.energy import joint_floors

    x = np.linspace(0, 1, 1000)
    demands = [10 + x, 12 + 6 * x, 10 - 2 * x]
    targets = [30, 13, 9]
    amounts = joint_floors(demands, targets, 35, 0.08, 0.999)
    assert amounts[0] == 30
    margins = []
    inv = Inventory()
    for t, d in zip(amounts, demands, strict=True):
        inv = inv.advance(t, d)
        mu, sd = moments(d, 0.08)
        margins.append((t - mu) / sd)
    assert margins[1] == pytest.approx(margins[2])
    assert probability(inv.safe, 0.08) == pytest.approx(0.999, abs=1e-10)
    assert joint_floors(demands, amounts, 35, 0.08, 0.999) == amounts
    assert joint_floors(demands, targets, 16, 0.08, 0.999) == targets


def test_numerical_reach_margin_raises_targets_without_changing_demand():
    from dataclasses import replace

    ordinary, (first, second) = journey(battery=29, samples=1024)
    buffered, _ = journey(battery=29, samples=1024, reach_margin_se=3)
    proposal = (first, replace(second, target=10))
    control = ordinary.run(ordinary.adjust_targets(proposal))
    assert control["reach"] == pytest.approx(0.999)
    assert buffered.run(control.legs)["status"] == "range"
    result = buffered.run(buffered.adjust_targets(proposal))
    assert result["status"] == "ok"
    assert result.legs[0].target == control.legs[0].target
    assert result.legs[1].target > control.legs[1].target
    assert result["reach_after_margin"] == pytest.approx(
        result["reach"] - 3 * result["reach_mc_se"]
    )
    assert result["reach_after_margin"] == pytest.approx(0.999)
    assert result["kwh_sd"] == control["kwh_sd"]
    assert result["kwh"] == control["kwh"]


def test_sampling_margin_on_constant_weather_does_not_add_a_reserve():
    from probabling.continent.energy import joint_floors, screened_reach

    draws = np.full(512, 0.97)
    assert screened_reach(draws, 3) == pytest.approx(0.97)
    assert screened_reach(draws[:1], 0) == 0.97
    constant = [np.full(512, 10.0), np.full(512, 20.0)]
    args = constant, [30, 20], 50, 0.08, 0.999
    assert joint_floors(*args) == pytest.approx(joint_floors(*args, margin_se=3))


def test_planner_increases_targets_and_respects_maximum_stops_with_conditions():
    from dataclasses import replace

    from test_continental_energy import station
    from test_weather import Road

    from probabling.continent.driving import Trip
    from probabling.continent.planner import Planner
    from probabling.continent.weather import Conditions

    req = Trip(
        capacity=15,
        battery=14,
        conditions=Conditions(wind_east_mps=-1),
        samples=512,
        max_stops=5,
    )
    net = Road([40] * 6, speed=110)
    planner = Planner(net, [station(i) for i in range(1, 6)])
    result = planner.solve(0, 6, req)
    assert result.status == "ok"
    best = result.alternatives[0]
    assert best["stops"] == 5
    assert best["reach"] >= 0.999 - 1e-12
    assert best["minutes_sd"] > 0
    assert all(leg["kwh_sd"] > 0 for leg in best["legs"])
    assert all(leg["station"]["power_50_kw_sd"] > 0 for leg in best["legs"][1:])
    for option in result.alternatives:
        prefix = 1.0
        for leg in option["legs"]:
            prefix *= leg["energy_confidence"]
            assert leg["cumulative_reach"] == pytest.approx(prefix)
            assert leg["reach_mc_se"] >= 0
            budget = leg["energy_budget"]
            assert budget["floor_margin_sd"] == pytest.approx(
                (leg["target_kwh"] - leg["kwh"]) / leg["kwh_sd"]
            )
        assert prefix == pytest.approx(option["reach"])
    fixed = result.baselines["fixed80"]
    if fixed:
        assert all(leg.target == 0.8 * req.capacity for leg in fixed.legs[1:])
    assert not planner.solve(0, 6, replace(req, max_stops=4)).alternatives


def test_inventory_discards_dominated_floors_on_long_routes():
    state = Inventory()
    for _ in range(50):
        state = state.advance(15, np.array([3, 10]))
        assert len(state.stocks) == 1
        assert np.allclose(state.safe, [5, 1.5])


def test_paired_eta_uses_identical_draws_and_joint_success_envelope():
    from dataclasses import replace

    from probabling.continent.driving import Driving
    from probabling.continent.simulate import Simulation

    sim, legs = journey()
    matched = sim.paired_minutes(legs, sim, legs)
    assert matched["minutes_saved"] == matched["minutes_saved_sd"] == 0
    assert matched["probability_faster"] == 0
    assert matched["both_finish"] == pytest.approx(sim.run(legs)["arrival_probability"])
    slow = Simulation(sim.network, Driving(sim.req, cruise_mph=60))
    result = sim.paired_minutes(legs, slow, legs)
    reverse = slow.paired_minutes(legs, sim, legs)
    assert result["minutes_saved"] == pytest.approx(-reverse["minutes_saved"])
    assert result["minutes_saved_sd"] == pytest.approx(reverse["minutes_saved_sd"])
    assert result["probability_faster"] + reverse[
        "probability_faster"
    ] == pytest.approx(1)
    assert result["both_finish"] <= sim.run(legs)["arrival_probability"]
    assert result["p05"] < result["p50"] < result["p95"]
    with pytest.raises(ValueError):
        sim.paired_minutes(
            legs, Simulation(sim.network, Driving(replace(sim.req, seed=2))), legs
        )
