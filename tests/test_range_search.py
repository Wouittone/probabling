"""Directed range queries against explicit small charger graphs."""

import json
import math

import networkx as nx
import numpy as np
import pytest

from probabling.continent.graph import ARC, ENGINE, Network, distance_table

pytestmark = pytest.mark.skipif(
    not ENGINE.exists(), reason="Build the road engine first"
)


def graph(folder, n, edges):
    """Build CSR for tests, where a distance of 1 km costs exactly 1 kWh."""
    edges = sorted(edges)
    stats = {"version": 1, "junctions": n, "turn_states": 0, "arcs": len(edges)}
    (folder / "graph.json").write_text(json.dumps(stats))
    np.zeros((n, 2), dtype="i4").tofile(folder / "points.bin")
    np.full(n, n, dtype="u4").tofile(folder / "components.bin")
    np.array(
        [(v, w * 10000, i + 1, 0, 50, 0, 0) for i, (_, v, w) in enumerate(edges)],
        dtype=ARC,
    ).tofile(folder / "arcs.bin")
    rev = sorted((v, u, i) for i, (u, v, w) in enumerate(edges))
    np.array([(u, i) for _, u, i in rev], dtype="u4").tofile(folder / "reverse.bin")
    for rows, name in [(edges, "offsets"), (rev, "reverse_offsets")]:
        counts = np.bincount([r[0] for r in rows], minlength=n)
        np.r_[0, counts.cumsum()].astype("u4").tofile(folder / (name + ".bin"))
    return Network(folder)


def oracle(dist, origin, destination, budget, debt, access):
    # Every edge in this auxiliary graph is an independently feasible leg.
    # Source/destination copies distinguish a charge at the origin from a
    # zero-stop journey and never force a charge at the destination.
    if origin == destination:
        return 0
    aux = nx.DiGraph()
    aux.add_nodes_from(["start", "finish", *access])
    for u in ["start", *access]:
        current = origin if u == "start" else u
        used = debt if u == "start" else access[u]
        for v in [*access, "finish"]:
            target = destination if v == "finish" else v
            km = dist[current].get(target, math.inf)
            entry = access.get(v, 0)
            if u != v and (
                km + entry + used <= budget or (not km and not entry and u == "start")
            ):
                aux.add_edge(u, v)
    if nx.has_path(aux, "start", "finish"):
        return nx.shortest_path_length(aux, "start", "finish") - 1
    return None


def verify(net, result, u, v, access, budget, debt):
    points = [u, *result.stations, v]
    assert len(result.legs) == len(points) - 1
    assert len(result.stations) == len(set(result.stations))
    for j, path in enumerate(result.legs):
        start, end = points[j : j + 2]
        net.check_path(start, end, path)
        cost = float(net.arcs[path]["dm"].sum()) / 10000
        cost += access[start] if j else debt
        cost += access[end] if j + 1 < len(result.legs) else 0
        if not len(path) and not j and (not result.stations or not access[end]):
            continue
        assert cost <= budget + 1e-10


def test_repeated_recharge_and_access(tmp_path):
    net = graph(tmp_path, 15, [(i, i + 1, 4) for i in range(14)])
    table = distance_table()
    access = {i: 0.5 for i in range(1, 14)}
    result = net.energy_path(0, 14, table, 5, 0.5, access)
    assert result.stations == tuple(range(1, 14))
    verify(net, result, 0, 14, access, 5, 0.5)
    assert net.energy_path(0, 14, table, 5, 0.5, access, 12).status == "stop_limit"
    assert net.energy_path(0, 14, table, 5, 0.5, access, 13).status == "ok"
    assert net.energy_path(14, 0, table, 5, 0, access).status == "exhausted"
    assert net.energy_path(0, 14, table, 4.99, 0.5, access).status == "exhausted"
    at_start = net.energy_path(0, 1, table, 4, 5, {0: 0})
    assert at_start.stations == (0,)
    verify(net, at_start, 0, 1, {0: 0}, 4, 5)
    assert net.energy_path(0, 1, table, 4, 5, {0: 0.01}).status == "exhausted"
    assert net.energy_path(4, 4, table, 0, 10, {}, 0).status == "ok"
    for access in [{0: -1}, {0: math.nan}]:
        with pytest.raises(ValueError):
            net.energy_path(0, 1, table, 5, 0, access)


def test_random_directed_networks_against_explicit_charger_graph(tmp_path):
    rng = np.random.default_rng(7801)
    table = distance_table()
    for trial in range(12):
        n = 20
        edges = [
            (u, v, int(rng.integers(1, 8)))
            for u in range(n)
            for v in range(n)
            if u != v and rng.random() < 0.12
        ]
        folder = tmp_path / str(trial)
        folder.mkdir()
        net = graph(folder, n, edges)
        G = nx.DiGraph()
        G.add_nodes_from(range(n))
        G.add_weighted_edges_from(edges)
        dist = dict(nx.all_pairs_dijkstra_path_length(G))
        for _ in range(75):
            u, v = map(int, rng.integers(0, n, 2))
            access = {
                i: float(rng.integers(0, 4)) / 4 for i in range(n) if rng.random() < 0.6
            }
            budget = int(rng.integers(4, 13))
            debt = int(rng.integers(0, budget + 2))
            best = oracle(dist, u, v, budget, debt, access)
            limit = rng.choice([None, 0, 1, 2, 4])
            result = net.energy_path(u, v, table, budget, debt, access, limit)
            feasible = best is not None and (limit is None or best <= limit)
            assert (result.status == "ok") == feasible
            if feasible:
                assert len(result.stations) == best
                verify(net, result, u, v, access, budget, debt)
            else:
                assert not result.stations and not result.legs


@pytest.mark.parametrize("weather", [True, False])
def test_planner_recovers_charger_outside_corridor_budget(tmp_path, weather):
    pytest.importorskip("scipy")
    pytest.importorskip("tzfpy")
    from dataclasses import replace

    from probabling.continent.driving import Driving, Trip
    from probabling.continent.planner import Planner
    from probabling.continent.stations import Station

    # The only charger is 42 minutes off the direct route in each direction.
    net = graph(tmp_path, 4, [(0, 1, 50), (1, 2, 50), (1, 3, 35), (3, 1, 35)])
    site = Station("dc", 3, 100, 0, 0, 0, "ccs", "", "US")
    d = Driving(Trip())
    capacity = d.required(90 * d.range_metric()[0, 50, 0, 0], 90)
    req = Trip(capacity=capacity, battery=capacity, samples=128)
    if not weather:
        req = replace(req, conditions=None)
    planner = Planner(net, [site])
    result = planner.solve(0, 2, req)
    assert result.status == "ok"
    assert result.diagnostics["range_search"]["minimum_stops"] == 1
    assert all(
        r[1] == 0 for r in result.diagnostics["station_search_minutes_found_retained"]
    )
    choice = result.as_dict(net)["alternatives"][0]
    assert choice["stops"] == 1 and choice["km"] == pytest.approx(170)
    assert choice["reach"] == pytest.approx(req.reach)
    assert choice["legs"][1]["station"]["id"] == "dc"
    assert (
        planner.solve(0, 2, replace(req, max_stops=0)).status
        == "range_without_charging"
    )
    for extra in [
        {"unavailable": ("dc",)},
        {"deviation_minutes": 20, "deviation_km": 8},
    ]:
        assert planner.solve(0, 2, replace(req, **extra)).status == (
            "search_exhausted" if weather else "range_unreachable"
        )


def test_weather_can_force_an_extra_stop_outside_the_nominal_corridor(tmp_path):
    pytest.importorskip("scipy")
    pytest.importorskip("tzfpy")
    from dataclasses import replace

    from probabling.continent.driving import Driving, Trip
    from probabling.continent.planner import Planner
    from probabling.continent.stations import Station
    from probabling.continent.weather import Conditions

    net = graph(tmp_path, 4, [(0, 1, 50), (1, 2, 50), (1, 3, 35), (3, 1, 35)])
    site = Station("dc", 3, 100, 0, 0, 0, "ccs", "", "US")
    planner = Planner(net, [site])
    d = Driving(Trip())
    # Nominally the 100 km direct route fits. Under surface uncertainty
    # the only feasible option consists of two 85 km legs.
    cap = d.required(101 * d.range_metric()[0, 50, 0, 0], 101)
    req = Trip(
        capacity=cap,
        battery=cap,
        max_stops=1,
        conditions=Conditions(rolling_relative_sd=0.20),
        samples=512,
    )
    control = planner.solve(0, 2, replace(req, conditions=None))
    assert control.alternatives[0]["stops"] == 0
    result = planner.solve(0, 2, req)
    search = result.diagnostics["range_search"]
    assert search["minimum_stops"] == 0
    (retry,) = search["weather_retries"]
    assert retry["factor"] > d.factor and retry["stops"] == 1
    assert result.baselines["fastest_road"]["status"] == "range"
    winner = result.alternatives[0]
    assert winner["stops"] == 1 and winner["km"] == pytest.approx(170)
    assert winner["reach"] >= req.reach - 1e-12
    assert winner.legs[1].target <= cap
    assert not planner.solve(0, 2, replace(req, max_stops=0)).alternatives
    # If the detour is too risky as well, even a connected auxiliary
    # graph cannot override the weather-aware check.
    rough = replace(req, conditions=Conditions(rolling_relative_sd=0.30))
    rejected = planner.solve(0, 2, rough)
    log = rejected.diagnostics["range_search"]["weather_retries"]
    assert log[0]["status"] == "exhausted" and log[1]["status"] == "ok"
    assert d.factor < log[1]["factor"] < log[0]["factor"]
    assert not rejected.alternatives


def test_weighted_road_fits_between_slowest_and_out_of_range(tmp_path):
    pytest.importorskip("scipy")
    from probabling.continent.driving import Driving, Trip
    from probabling.continent.feasibility import find_witness, witness_plans
    from probabling.continent.simulate import Simulation

    # Three parallel 100 km roads. At this charge the fastest one is
    # infeasible even with the most efficient cruise policy.
    graph(tmp_path, 2, [(0, 1, 100)] * 3)
    arcs = np.fromfile(tmp_path / "arcs.bin", dtype=ARC)
    arcs["speed"] = [40, 80, 130]
    arcs.tofile(tmp_path / "arcs.bin")
    network = Network(tmp_path)
    driving = Driving(Trip(curve="leaf", battery=18, max_stops=0, samples=256))
    sim = Simulation(network, driving)
    w = find_witness(network, 0, 1, driving, {})
    assert w.status == "ok" and w.legs[0].tolist() == [0]
    assert network.route(0, 1, driving.time).arcs.tolist() == [2]
    choices = witness_plans(network, 0, 1, driving, {}, w)
    evaluations = [sim.run(legs) for legs in choices]
    best = min(evaluations, key=lambda ev: ev["score"])
    assert best["status"] == "ok" and best["stops"] == 0
    assert best.legs[0].arcs.tolist() == [1]
    assert best["minutes"] < evaluations[0]["minutes"] - 30
