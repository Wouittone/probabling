"""Cross-check the independent road-aware charging benchmarks."""

import math
import runpy

import networkx as nx
import numpy as np
import pytest

from probabling.charging import EFFICIENCY
from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ARC, PathResult, cost
from probabling.continent.stations import Station


@pytest.fixture
def reference(monkeypatch):
    pytest.importorskip("scipy")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/ev_reference.py")


def site(node, kw=50, meters=0):
    return Station(str(node), node, kw, meters, 0, node * 0.1, "ccs", "", "US")


def test_reference_parser_exposes_both_optional_indexes(reference, tmp_path):
    parse = reference["arguments"]
    for suite in ("intercity", "urban", "trips", "multileg", "via"):
        ordinary = parse([suite])
        assert ordinary.landmarks is None and ordinary.shortcuts is None
        opts = parse([suite, "--shortcuts", str(tmp_path), "--landmarks", "table"])
        assert opts.shortcuts == tmp_path
        assert opts.landmarks.name == "table"


def test_battery_dijkstra_matches_explicit_every_target_graph(reference):
    # A separate graph connects every incoming state directly to every
    # higher permitted departure state, with one full integrated session.
    rng = np.random.default_rng(10837)
    levels = 10
    trials = 0
    for _ in range(60):
        start = int(rng.integers(1, levels + 1))
        req = Trip(capacity=10, battery=start, vot=float(rng.choice([0, 0.8, 2])))
        sites = tuple(site(n, float(rng.choice([20, 75, 180]))) for n in range(1, 5))
        net = nx.DiGraph()
        net.add_nodes_from([(0, start), (5, 0)])
        edges = {u: [] for u in range(5)}
        for u in range(5):
            for v in range(1, 6):
                if u == v or rng.random() < 0.4:
                    continue
                need = float(rng.uniform(0.1, 9.99))
                cost = float(rng.uniform(0, 20))
                road = reference["Road"](np.array([u, v]), "normal", need, cost)
                edges[u].append((v, road))
                for k in range(math.ceil(need), levels + 1):
                    if v == 5:
                        net.add_edge((u, k), (5, 0), weight=cost)
                        continue
                    left = k - math.ceil(need)
                    curve = req.charging(sites[v - 1])
                    for new in range(left + 1, levels + 1):
                        time = (
                            req.connect + req.queue + curve.minutes(left, new, levels)
                        )
                        cash = (
                            req.session_fee
                            + (new - left) * req.public_price / EFFICIENCY
                        )
                        net.add_edge(
                            (u, k), (v, new), weight=float(cost + cash + req.vot * time)
                        )
        legs, value, _ = reference["battery_dijkstra"](
            req, sites, edges.get, levels=levels
        )
        try:
            expected = nx.shortest_path_length(net, (0, start), (5, 0), weight="weight")
        except nx.NetworkXNoPath:
            assert not legs and value is None
            continue
        assert value == pytest.approx(expected)
        expected_node = 0
        for leg in legs:
            u, v = leg.arcs
            assert u == expected_node == (leg.station.node if leg.station else 0)
            assert v == (leg.destination.node if leg.destination else 5)
            assert leg.target >= next(r.required for j, r in edges[u] if j == v)
            expected_node = v
        assert expected_node == 5
        trials += 1
    assert 0 < trials < 60


class RoadLine:
    coords = np.array([[0, 0], [0, 1000000], [0, 2000000], [0, 3000000]])
    arcs = np.array([(i, 100000, i, 0, 90, 0, 0) for i in range(1, 4)], dtype=ARC)
    offsets = np.array([0, 1, 2, 3, 3])

    def snap(self, position):
        return position, 0

    def vertices(self, origin, ids):
        return np.r_[origin, self.arcs["head"][ids]]

    def check_path(self, u, v, ids):
        assert np.array_equal(ids, np.arange(u, v))

    def route(self, u, v, table, **kw):
        ids = np.arange(u, v, dtype=np.uint32)
        return PathResult(
            ids,
            float(cost(table, self.arcs[ids]).sum()) if u <= v else math.inf,
            len(ids),
        )

    def approaches(self, origin, sites, metric, limit):
        return {
            v: p.arcs.tolist()
            for v in sites
            if (p := self.route(origin, v, metric)).weight <= limit
        }


def test_one_stop_checks_driveway_energy_and_replays_candidates(reference):
    req = Trip(conditions=None, samples=64)
    network = RoadLine()
    d = Driving(req)
    kwh = float(cost(d.range_metric(), network.arcs[:1])[0])
    req = Trip(conditions=None, battery=kwh * d.factor + 0.001, samples=64)
    d = Driving(req)
    for meters in [0, 500]:
        ev, stats = reference["urban"](
            network, 0, 3, d, {1: site(1, meters=meters), 2: site(2)}
        )
        assert stats["sites"] == int(meters == 0)
        if meters:
            assert not ev and stats["evaluations"] == 0
        else:
            assert ev["stops"] == 1 and ev["reach"] == pytest.approx(req.reach)
            assert stats["evaluations"] > 1


def test_battery_search_replays_partial_targets(reference):
    req = Trip(conditions=None, battery=2.8, capacity=10, samples=64)
    ev, stats = reference["trips"](RoadLine(), 0, 3, Driving(req), {1: site(1)})
    assert stats["sites"] == 1
    assert ev["status"] == "ok"
    assert ev["stops"] == 1 and ev["reach"] >= req.reach
    assert 0 < ev.legs[1].target < req.capacity


@pytest.mark.parametrize("method", ["urban", "trips"])
def test_weather_references_adjust_charges_and_reject_infeasible_first_legs(
    reference, method
):
    from dataclasses import replace

    from probabling.continent.weather import Conditions

    req = Trip(battery=2.8, capacity=10, samples=128)
    network = RoadLine()
    sites = {1: site(1)}
    plan = reference[method]
    legacy, _ = plan(network, 0, 3, Driving(replace(req, conditions=None)), sites)
    current, _ = plan(network, 0, 3, Driving(req), sites)
    assert current.legs[1].target > legacy.legs[1].target
    assert current["reach"] == pytest.approx(req.reach)
    windy = replace(req, conditions=Conditions(wind_east_mps=-15))
    rejected, info = plan(network, 0, 3, Driving(windy), sites)
    assert rejected is None
    assert info["weather_rejected"] if method == "trips" else info["evaluations"] > 0


def test_weather_reference_replays_frozen_route_on_new_scenarios(reference):
    pytest.importorskip("tzfpy")
    from dataclasses import replace

    from probabling.continent.clock import localize
    from probabling.continent.simulate import Simulation

    req = Trip(battery=2.8, capacity=10, samples=128)
    network = RoadLine()
    sites = {1: site(1)}
    row = reference["evaluate"](reference["trips"], network, (0, 3), req, sites)
    req = localize(req, network.coords[0])
    selected, _ = reference["trips"](network, 0, 3, Driving(req), sites)
    replay = Simulation(network, Driving(replace(req, seed=req.seed + 17777)))
    frozen = replay.run(selected.legs)
    assert row["reference_minutes_sd"] == selected["minutes_sd"] > 0
    assert row["reference_reach_mc_se"] == selected["reach_mc_se"] > 0
    assert row["replay_score"] == frozen["score"]
    assert row["replay_reach"] == frozen["reach"] != selected["reach"]
    assert row["replay_passed"] == (frozen["status"] == "ok")
