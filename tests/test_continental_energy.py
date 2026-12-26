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
