"""Partial contraction on directed road graphs with parallel and missing arcs."""

import json
import math
import runpy

import networkx as nx
import numpy as np
import pytest
from test_range_search import graph

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ENGINE, Network, _load, cost, distance_table
from probabling.continent.shortcuts import digest

pytestmark = pytest.mark.skipif(
    not ENGINE.exists(), reason="Build the optional road engine first"
)


def sample(tmp_path):
    rng = np.random.default_rng(216488)
    # A disconnected island and an isolated vertex. Parallel arcs include
    # a one-way return that is more expensive than the outbound direction.
    edges = [(0, 1, 21), (0, 1, 2), (1, 0, 7), (0, 0, 2), (18, 19, 3)]
    for u in range(18):
        for v in range(18):
            if rng.random() < 0.125:
                edges.append((u, v, int(rng.integers(1, 14))))
    net = graph(tmp_path, 21, edges)
    oracle = nx.MultiDiGraph()
    oracle.add_nodes_from(range(21))
    oracle.add_weighted_edges_from(edges)
    return net, oracle


@pytest.mark.parametrize(
    ("degree", "pinned"),
    [(0, []), (2, [11, 18]), (4, [11, 16]), (24, []), (24, [0, 6, 12, 19])],
)
def test_all_directed_pairs_against_networkx(tmp_path, degree, pinned):
    net, oracle = sample(tmp_path)
    cls = _load().Shortcuts
    nodes, ptr, head = cls.partition(net.engine, degree, pinned)
    assert set(pinned) <= set(nodes)
    engine = cls(net.engine, nodes, ptr, head)
    table = distance_table()
    weights = engine.weights(table, 0, len(nodes))
    for u in oracle:
        dist = nx.single_source_dijkstra_path_length(oracle, u)
        for v in oracle:
            path, weight, _ = engine.route(u, v, table, weights)
            assert weight == pytest.approx(dist.get(v, math.inf))
            if v in dist:
                ids = np.asarray(path, dtype=np.uint32)
                net.check_path(u, v, ids)
                assert weight == pytest.approx(cost(table, net.arcs[ids]).sum())
            else:
                assert not path


def test_index_reuse_integrity_and_metric_selection(tmp_path):
    net, _ = sample(tmp_path)
    folder = tmp_path / "shortcuts"
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    tables = list(Driving(Trip(mode="averse")).metrics().items())
    build(net, folder, 3, tables[:2], 2, pinned=[0, 6, 12])
    build(net, folder, 3, tables, 1)
    with pytest.raises(ValueError, match="degree"):
        build(net, folder, 4, tables, 1)
    with pytest.raises(ValueError, match="charging junction"):
        build(net, folder, 3, tables, 1, pinned=[20])
    indexed = Network(tmp_path, shortcuts=folder)
    assert indexed.shortcuts.covers([12, 0, 6, 0])
    assert not indexed.shortcuts.covers([0, 20])
    assert not indexed.shortcuts.covers([0, len(net.coords)])
    for i, (_, table) in enumerate(tables, start=1):
        path = indexed.route(0, 1, table.copy())
        expected = indexed.route(0, 1, table, astar=False)
        assert indexed.shortcuts.queries == i
        assert path.weight == pytest.approx(expected.weight)
        assert path.weight == pytest.approx(cost(table, indexed.arcs[path.arcs]).sum())
        # No precomputed path should be used with a changed cost, limit or penalty.
        doubled = indexed.route(0, 1, 2 * table)
        assert doubled.weight == pytest.approx(expected.weight * 2)
        assert not math.isfinite(indexed.route(0, 1, table, limit=0).weight)
        blocked = {int(path.arcs[0]): 100}
        other = indexed.route(0, 1, table, penalties=blocked)
        assert other.weight == pytest.approx(
            net.route(0, 1, table, astar=False, penalties=blocked).weight
        )
        assert indexed.shortcuts.queries == i
    name = digest(table)
    file = folder / (name + ".npy")
    values = np.load(file)
    values[0] = 100
    np.save(file, values)
    with pytest.raises(ValueError, match="Incorrect shortcut data"):
        Network(tmp_path, shortcuts=folder).route(0, 1, table)
    manifest = folder / "shortcuts.json"
    data = json.loads(manifest.read_bytes())
    data["source"]["graph"]["junctions"] -= 1
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="different graph"):
        Network(tmp_path, shortcuts=folder)


def test_range_with_virtual_endpoints_preserves_minimum_stops(tmp_path):
    from test_range_search import oracle, verify

    net, network = sample(tmp_path)
    folder = tmp_path / "shortcuts"
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    table = distance_table()
    sites = [0, 3, 5, 6, 9, 17, 18]
    build(net, folder, 24, [("energy", table)], 2, pinned=sites)
    fast = Network(tmp_path, shortcuts=folder)
    dist = dict(nx.all_pairs_dijkstra_path_length(network))
    rng = np.random.default_rng(1326)
    for _ in range(300):
        u, v = map(int, rng.integers(0, 21, size=2))
        budget = int(rng.integers(3, 30))
        debt = int(rng.integers(0, budget + 1))
        access = {i: int(rng.integers(0, 3)) / 2 for i in sites if rng.random() < 0.8}
        best = oracle(dist, u, v, budget, debt, access)
        limit = rng.choice([None, 0, 1, 3])
        actual = fast.energy_path(u, v, table, budget, debt, access, limit)
        feasible = best is not None and (limit is None or best <= limit)
        assert (actual.status == "ok") == feasible
        if feasible:
            assert len(actual.stations) == best
            verify(fast, actual, u, v, access, budget, debt)
    assert fast.shortcuts.queries == 300
    # A new charging site inside a reduced region must trigger the ordinary
    # road search, even if it is not needed in a successful plan.
    assert fast.energy_path(0, 1, table, 10, 0, {1: 0}).status == "ok"
    assert fast.shortcuts.queries == 300


def test_recharge_at_origin_and_multiple_legs_on_a_one_way_chain(tmp_path):
    from test_range_search import verify

    net = graph(tmp_path, 31, [(i, i + 1, 1) for i in range(30)])
    folder = tmp_path / "shortcuts"
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    table = distance_table()
    sites = {i: 0.0 for i in range(0, 30, 3)}
    build(net, folder, 4, [("energy", table)], 2, pinned=sorted(sites))
    fast = Network(tmp_path, shortcuts=folder)
    exact = fast.energy_path(0, 30, table, 3, 4, sites, 10)
    assert exact.stations == tuple(sites)
    verify(fast, exact, 0, 30, sites, 3, 4)
    assert fast.energy_path(0, 30, table, 3, 4, sites, 9).status == "stop_limit"
    assert fast.energy_path(2, 29, table, 3, 0, sites).stations == tuple(sites)[1:]
    assert fast.energy_path(29, 1, table, 3, 0, sites).status == "exhausted"
    assert fast.shortcuts.queries == 4


def test_directed_station_approaches_and_reentry_match_all_pairs(tmp_path):
    net, network = sample(tmp_path)
    folder = tmp_path / "shortcuts"
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    table = distance_table()
    sites = [0, 3, 5, 6, 9, 17, 18, 19, 20]
    build(net, folder, 24, [("energy", table)], 2, pinned=sites)
    fast = Network(tmp_path, shortcuts=folder)
    dist = dict(nx.all_pairs_dijkstra_path_length(network))

    def verify(u, v, path):
        ids = np.asarray(path, dtype=np.uint32)
        fast.check_path(u, v, ids)
        assert cost(table, fast.arcs[ids]).sum() == pytest.approx(dist[u][v])

    total = 0
    for limit in [0, 5, 20, 200]:
        for u in network:
            for back in (False, True):
                search = fast.departures if back else fast.approaches
                paths = search(u, sites, table, limit)
                total += 1
                for s in sites:
                    a, b = (s, u) if back else (u, s)
                    assert (s in paths) == (dist[a].get(b, math.inf) <= limit)
                    if s in paths:
                        verify(a, b, paths[s])
        for roots in [[0, 7, 17], [7, 9, 7], [18, 5, 19], [6], [20]]:
            links = fast.access(np.array(roots), sites, table, limit)
            total += 1
            inbound = {s: min(dist[u].get(s, math.inf) for u in roots) for s in sites}
            outbound = {s: min(dist[s].get(u, math.inf) for u in roots) for s in sites}
            assert {row[0] for row in links} == {
                s for s in sites if max(inbound[s], outbound[s]) <= limit
            }
            for s, i, j, weight, into, out in links:
                verify(roots[i], s, into)
                verify(s, roots[j], out)
                assert dist[roots[i]][s] == inbound[s]
                assert dist[s][roots[j]] == outbound[s]
                assert weight == pytest.approx(inbound[s] + outbound[s])
    assert fast.shortcuts.queries == total
    # A new unretained station must still be found on both approaches.
    assert fast.approaches(1, [1], table, 0) == {1: []}
    assert fast.departures(1, [1], table, 0) == {1: []}
    assert fast.access(np.array([1]), [1], table, 0) == [(1, 0, 0, 0, [], [])]
    assert fast.shortcuts.queries == total


def test_shortcuts_settle_the_last_distinct_site_before_stopping(tmp_path):
    # The expensive direct arc discovers the target first in both directions.
    # An early exit on discovery would hide the cheaper path through 1.
    net = graph(tmp_path, 6, [(0, 2, 20), (0, 1, 2), (1, 2, 3), (2, 3, 5), (3, 4, 3)])
    table = distance_table()
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    folder = tmp_path / "shortcuts"
    build(net, folder, 24, [("energy", table)], 1, pinned=list(range(6)))
    fast = Network(tmp_path, shortcuts=folder)
    queries = 0
    for mode, start, end in [("approaches", 0, 2), ("departures", 2, 0)]:
        for targets in ([end, end], [start, end], [end, 5], [], [start], [0, 3, 4]):
            for limit in (4, 5, 50):
                args = start, targets, table, limit
                assert getattr(fast, mode)(*args) == getattr(net, mode)(*args)
                queries += 1
    assert fast.shortcuts.queries == queries


def test_cost_through_each_charger_agrees_with_two_directed_searches(tmp_path):
    net, network = sample(tmp_path)
    folder = tmp_path / "shortcuts"
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    table = distance_table()
    sites = [17, 18, 19, 20, 3, 0, 3]
    build(net, folder, 24, [("time", table)], 1, pinned=sites)
    fast = Network(tmp_path, shortcuts=folder)
    dist = dict(nx.all_pairs_dijkstra_path_length(network))

    def bounded(u, v, limit):
        x = dist[u].get(v, math.inf)
        return x if x <= limit else math.inf

    calls = 0
    for limit in [0, 7, 1000]:
        for u in network:
            for v in network:
                costs = [[bounded(u, s, limit), bounded(s, v, limit)] for s in sites]
                for engine in (net, fast):
                    actual = engine.via(u, v, sites, table, limit)
                    np.testing.assert_array_equal(actual, costs)
                calls += 1
    assert fast.shortcuts.queries == calls
    # A newly added charger may have been eliminated from the shortcut graph.
    fallback = fast.via(0, 0, [1], table, 10)
    np.testing.assert_array_equal(fallback, net.via(0, 0, [1], table, 10))
    assert fast.shortcuts.queries == calls
    for engine in (net, fast):
        assert engine.via(0, 0, [], table, 0).shape == (0, 2)
        for invalid in (-1, float("nan"), math.inf):
            with pytest.raises(ValueError):
                engine.via(0, 0, sites, table, invalid)
        with pytest.raises(IndexError):
            engine.via(0, 0, [21], table, 1)


def test_shortcut_audit_checks_paths_directions_and_fallbacks(tmp_path, monkeypatch):
    net, _ = sample(tmp_path)
    folder = tmp_path / "shortcuts"
    table = distance_table()
    sites = [0, 3, 5, 6, 9, 17, 18, 19, 20]
    build = runpy.run_path("scripts/continent/shortcuts.py")["build"]
    build(net, folder, 24, [("energy", table)], 2, pinned=sites)
    fast = Network(tmp_path, shortcuts=folder)
    monkeypatch.syspath_prepend("scripts/continent")
    audit = runpy.run_path("scripts/continent/check_shortcuts.py")
    path, ref = audit["road"](fast, 0, 1, table, None)
    _, observed = audit["road"](fast, 0, 1, table, ref)
    assert ref["weight"] == observed["weight"] == 2
    assert ref["error"] == observed["error"] == 0
    with pytest.raises(ValueError, match="missing road costs"):
        audit["road"](fast, 0, 1, table, dict(ref, weight=3))
    with pytest.raises(ValueError, match="fallback"):
        audit["road"](fast, 0, 1, 2 * table, None)
    roots = fast.vertices(0, path.arcs)
    for method in ("access", "approaches", "departures"):
        result = audit["stations"](fast, roots, sites, table, 15, method, False)
        assert result["error"] == 0
        assert 0 < result["stations"] < len(sites)
        with pytest.raises(ValueError, match="fallback"):
            audit["stations"](fast, roots, [1], table, 15, method, True)
