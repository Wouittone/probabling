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
