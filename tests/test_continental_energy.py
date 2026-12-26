"""Small deterministic tests for road weights and charging transitions."""

from dataclasses import replace

import numpy as np
import pytest

from probabling.charging import CURVES
from probabling.continent.driving import MODES, Driving, Trip
from probabling.continent.graph import ARC
from probabling.continent.search import Corridor
from probabling.continent.stations import Station


class Line:
    """Straight road with independently switchable stations at junctions."""

    def __init__(self, lengths, speed=100):
        self.arcs = np.array(
            [
                (i, round(km * 10000), i, 0, speed, 0, 0)
                for i, km in enumerate(lengths, 1)
            ],
            dtype=ARC,
        )
        self.coords = np.zeros((len(lengths) + 1, 2), dtype=np.int32)
        self.coords[:, 1] = np.arange(len(lengths) + 1) * 2_000_000

    def vertices(self, origin, path):
        return np.r_[origin, self.arcs["head"][path]]

    def access(self, vertices, sites, table, budget):
        return [(v, i, i, 0, [], []) for i, v in enumerate(vertices) if v in sites]


def station(node, kw=150, name=None):
    return Station(name or str(node), node, kw, 0, 0, node * 0.2, "ccs", "", "US")


def corridor(req, lengths, sites, speed=100):
    net = Line(lengths, speed)
    return Corridor(
        net, 0, np.arange(len(lengths), dtype=np.uint32), Driving(req), sites
    )


@pytest.mark.parametrize("curve", CURVES)
def test_profile_defaults_and_speed_caps(curve):
    req = Trip(curve=curve)
    assert req.capacity == CURVES[curve].usable_kwh
    assert req.battery == 0.8 * req.capacity
    d = Driving(req)
    for mode in MODES:
        assert np.all(d.speed[mode][:, 1:, :] <= np.arange(1, 151)[None, :, None])
        assert (d.energy[mode][..., 0] > 0).all()
    assert d.energy["eco"][0, 120, 0, 0] < d.energy["normal"][0, 120, 0, 0]


@pytest.mark.parametrize(
    "options",
    [
        {"curve": "bad"},
        {"plug": "chad"},
        {"battery": 78},
        {"samples": 1.5},
        {"departure_hour": 24},
        {"public_price": float("nan")},
        {"max_stops": -1},
        {"deviation_km": 10},
        {"deviation_minutes": -1},
        {"queue": -1},
    ],
)
def test_bad_request(options):
    with pytest.raises(ValueError):
        Trip(**options)


def test_seven_stops_and_bounded_search():
    req = Trip(capacity=10, battery=10)
    step = (
        0.73
        * req.capacity
        / Driving(req).required(Driving(req).energy["eco"][0, 100, 0, 0], 1)
    )
    sites = {i: station(i) for i in range(1, 8)}
    run = corridor(req, [step] * 8, sites)
    route = run.solve()[0]
    assert [leg.station.node for leg in route[1:]] == list(range(1, 8))
    assert np.array_equal(np.concatenate([leg.arcs for leg in route]), run.path)
    assert all(0 < leg.target <= req.capacity for leg in route)
    assert any(leg.target < req.capacity for leg in route[1:])
    for limit in (0, 6, 7):
        assert bool(
            corridor(replace(req, max_stops=limit), [step] * 8, sites).solve()
        ) == (limit == 7)
    del sites[4]
    assert not corridor(req, [step] * 8, sites).solve()


def test_zero_battery_can_charge_only_at_origin():
    req = Trip(battery=0)
    assert corridor(req, [30], {0: station(0)}).solve()[0][1].station.node == 0
    assert not corridor(req, [30], {0: replace(station(0), meters=2)}).solve()
    assert not corridor(req, [30], {}).solve()


def test_energy_quantile_and_flexible_allowance():
    d = Driving(Trip(deviation_minutes=10, deviation_km=15))
    assert d.required(0.2 * 185, 185) == pytest.approx(
        (37 + 15 * d.deviation_rate) * d.factor
    )
    assert d.required(0, 0) == 0
    assert Driving(Trip()).required(37, 185) == pytest.approx(37 * d.factor)


@pytest.fixture
def simulate():
    pytest.importorskip("scipy")
    from probabling.continent.simulate import Simulation

    return Simulation


def test_common_draws_and_cost_identity(simulate):
    req = Trip(capacity=19, battery=8, deadline=300, mode="averse")
    c = corridor(req, [25, 45, 50], {1: station(1), 2: station(2)})
    legs = c.solve()[0]
    sim = simulate(c.network, c.driving)
    result = sim.run(legs)
    assert result.data == sim.run(legs).data
    assert result["status"] == "ok" and result["stops"] >= 1
    assert result["pause"] > 0
    assert result["drive"] + result["pause"] == pytest.approx(result["minutes"])
    assert result["euros"] == pytest.approx(
        sum(result[k] for k in ("initial_eur", "tolls_eur", "charging_eur"))
    )
    assert result["euros"] + result["minutes"] * req.vot == pytest.approx(
        result["generalized"]
    )
    assert result["score"] > result["generalized"]
    assert result["p50"] <= result["p90"] <= result["p95"]
    assert result["reach"] == pytest.approx(req.reach)
    assert 0 < result["on_time"] <= result["arrival_probability"]
    assert result["purchased_remaining_kwh"] <= result["charge"]
    stop = result["legs"][1]["station"]
    assert stop["arrival_kwh"] + stop["added_kwh"] == pytest.approx(
        legs[1].target, abs=1e-6
    )
    assert sum(x["minutes"] for x in result["legs"]) == pytest.approx(result["drive"])


def test_analytic_range_includes_carry_and_unpriced_failures(simulate):
    from probabling.model import reliability

    req = Trip(capacity=25, battery=15, samples=1, deadline=10000)
    c = corridor(req, [25, 75], {1: station(1)})
    a, b = c.solve()[0]
    result = simulate(c.network, c.driving).run((a, replace(b, target=1)))
    # A low target must not throw away energy already on board.
    assert result["reach"] == pytest.approx(reliability(15, result["kwh"]))
    assert result["on_time"] == result["reach"]
    assert result["status"] == "range"
    assert result["charge"] == pytest.approx(0)
    with pytest.raises(ValueError):
        simulate(c.network, c.driving).run((a, replace(b, target=26)))


def test_simulation_respects_station_limits_and_connector(simulate):
    c = corridor(Trip(capacity=19, battery=8), [25, 45], {1: station(1)})
    a, b = c.solve()[0]
    sim = simulate(c.network, c.driving)
    normal = sim.run((a, b))
    slow = replace(b.station, kw=20)
    capped = sim.run((replace(a, destination=slow), replace(b, station=slow)))
    assert capped["pause"] > normal["pause"]
    assert capped["charge"] == pytest.approx(normal["charge"])
    bad = replace(slow, plug="nacs")
    with pytest.raises(ValueError):
        sim.run((replace(a, destination=bad), replace(b, station=bad)))


def test_deadline_inclusive_and_zero_distance(simulate):
    req = Trip(battery=0, deadline=0, mode="deadline")
    c = corridor(req, [], {})
    ev = simulate(c.network, c.driving).run(c.direct("normal"))
    assert ev["minutes"] == ev["euros"] == ev["km"] == 0
    assert ev["on_time"] == ev["reach"] == 1
    assert ev["status"] == "ok"
    req = replace(req, battery=50)
    c = corridor(req, [100], {})
    ev = simulate(c.network, c.driving).run(c.direct("normal"))
    assert ev["status"] == "late" and ev["on_time"] == 0
