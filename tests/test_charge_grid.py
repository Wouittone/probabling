"""Joint charge-target planning against explicit transitions and complete enumeration."""

from dataclasses import replace
from itertools import product

import numpy as np
import pytest
from test_continental_energy import Line, station

from probabling.charging import CURVES
from probabling.continent.driving import Driving, Trip
from probabling.continent.search import Leg


@pytest.fixture(scope="module")
def grid():
    pytest.importorskip("scipy")
    from probabling.continent import charge_grid

    return charge_grid


def direct_cost(req, site, arrivals, targets):
    """Use connector time directly at each draw without the prefix-sum formula."""
    before = arrivals[:, None, :]
    after = np.maximum(before, targets[None, :, None])
    bought = after - before
    plug = req.charging(site).minutes(before, after, req.capacity)
    overhead = req.session_fee + req.vot * (req.queue + req.connect)
    return (
        bought * req.public_price / req.efficiency(site)
        + req.vot * plug
        + (bought > 1e-8) * overhead
    ).mean(axis=2)


@pytest.mark.parametrize("curve", CURVES)
@pytest.mark.parametrize("kw", [6.6, 50, 350])
def test_session_prices_include_zero_partial_and_complete_fills(grid, curve, kw):
    req = Trip(curve=curve, ac_kw=6.6, power_factor=0.73, queue=7)
    site = replace(station(1, kw), plug=req.ac_connector if kw < 10 else req.connector)
    rng = np.random.default_rng(42)
    arrivals = req.capacity * np.sort(rng.random((8, 32)), axis=1)
    arrivals[0] = 0
    arrivals[1] = req.capacity
    arrivals[2] = 7
    targets = np.r_[0, 7, 7 + 1e-10, 7 + 2e-8, arrivals[3], req.capacity]
    prices = grid.session_prices(req, site, arrivals, targets)
    assert np.all(prices >= 0)
    assert np.all(prices[1] == 0) and np.all(prices[:, 0] == 0)
    np.testing.assert_allclose(
        prices, direct_cost(req, site, arrivals, targets), atol=1e-10
    )


@pytest.mark.parametrize("step", [0, -1, 101, 2.5, True])
def test_invalid_grid_spacing(step):
    with pytest.raises(ValueError, match="Charge step"):
        Trip(charge_step=step)


def test_backward_reconstruction_matches_enumerating_three_chargers(grid):
    from probabling.continent.simulate import Simulation

    req = Trip(
        charge_step=50,
        ac_kw=6.6,
        samples=512,
        deviation_km=5,
        deviation_minutes=15,
        battery=36,
        power_factor=0.85,
        hvac_kw=1.5,
    )
    network = Line([77, 59, 53, 105, 88], speed=113)
    sites = [
        None,
        replace(station(1, 230), meters=50),
        replace(station(3, 10), plug=req.ac_connector, meters=200),
        station(4, 45),
        None,
    ]
    edges = [np.array([0]), np.array([1, 2]), np.array([3]), np.array([4])]
    legs = (
        Leg(None, req.battery, "normal", edges[0], sites[1]),
        Leg(sites[1], 50, "adaptive", edges[1], sites[2], bytes([0, 2])),
        Leg(sites[2], 40, "steady", edges[2], sites[3]),
        Leg(sites[3], 45, "eco", edges[3], None),
    )
    d = Driving(req)
    layers = [
        grid.options(network, d, x, np.array([req.capacity / 2, req.capacity]))
        for x in legs
    ]
    assert len(layers[1].choices) == 4
    draws = np.array([0.75, 0.96, 1, 1.07, 1.2])
    plan, score = grid.solve(req, layers, draws)
    costs = []
    for i, layer in enumerate(layers[1:]):
        old = layers[i]
        arrivals = np.maximum(0, old.target[:, None] - old.demand[:, None] * draws)
        costs.append(direct_cost(req, sites[i + 1], arrivals, layer.target))

    def total(indices):
        price = sum(a.road_price[j] for a, j in zip(layers, indices, strict=True))
        return price + sum(c[indices[i], indices[i + 1]] for i, c in enumerate(costs))

    best = min(product(*(range(len(layer.target)) for layer in layers)), key=total)
    assert score == pytest.approx(total(best))
    assert [(leg.mode, leg.target) for leg in plan] == [
        (l.leg(i).mode, l.target[i]) for l, i in zip(layers, best, strict=True)
    ]
    assert all(leg.arcs is old.arcs for leg, old in zip(plan, legs, strict=True))
    sim = Simulation(network, d)
    result = sim.run(sim.adjust_targets(plan))
    assert result["status"] == "ok" and result["stops"] == 3
    assert result["reach"] >= req.reach - 1e-12


@pytest.mark.parametrize("curve", CURVES)
@pytest.mark.parametrize("risk", ("neutral", "averse"))
def test_full_planner_retains_original_options_and_stops(grid, curve, risk):
    pytest.importorskip("tzfpy")
    from probabling.continent.planner import Planner

    req = Trip(
        curve=curve,
        battery=4,
        capacity=19,
        mode=risk,
        adaptive_speed=True,
        max_stops=3,
        samples=128,
        deviation_km=3,
        deviation_minutes=15,
        ac_kw=6.6,
    )
    network = Line([8, 24, 28, 29, 34, 18, 30], 110)
    network.arcs["speed"] = [45, 80, 120, 115, 100, 120, 90]
    sites = [
        replace(
            station(i, kw),
            plug=req.ac_connector if kw == 7 else req.connector,
            meters=50,
        )
        for i, kw in [(1, 25), (3, 7), (5, 110)]
    ]
    planner = Planner(network, sites)
    original = planner.solve(0, 7, req)
    active = planner.solve(0, 7, replace(req, charge_step=1))
    stats = active.diagnostics["charge_grid"]
    assert stats["seeds"] > 0
    assert stats["original_score"] == original.alternatives[0]["score"]
    assert active.alternatives[0]["score"] <= stats["original_score"]
    for row in active.alternatives:
        assert row["reach"] >= req.reach - 1e-12
        assert row["stops"] == 3
        assert all(leg.target <= req.capacity for leg in row.legs)
    stopped = planner.solve(0, 7, replace(req, charge_step=1, max_stops=0))
    assert not stopped.alternatives and stopped.diagnostics["charge_grid"]["seeds"] == 0


def test_deadline_validation_happens_after_the_charge_proposals(grid):
    pytest.importorskip("tzfpy")
    from probabling.continent.planner import Planner

    net = Line([35, 55, 50], speed=95)
    req = Trip(
        capacity=17,
        battery=0,
        charge_step=1,
        mode="deadline",
        deadline=350,
        deadline_validation=0.95,
        samples=1024,
    )
    outcome = Planner(net, [station(0), station(1), station(2)]).solve(0, 3, req)
    assert outcome.status == "ok" and outcome.diagnostics["charge_grid"]["seeds"] >= 1
    assert all(
        row["deadline_check"]["lower"] >= req.confidence for row in outcome.alternatives
    )
    assert all(not row.legs[0].arcs.size for row in outcome.alternatives)
