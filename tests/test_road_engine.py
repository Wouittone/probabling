"""Small real PBFs exercise the compiler and native search together."""

import subprocess
from pathlib import Path

import networkx as nx
import numpy as np
import osmium
import pytest

from probabling.continent.graph import ENGINE, Network, cost, distance_table

COMPILER = Path("artifacts/native/compile")
pytestmark = pytest.mark.skipif(
    not (ENGINE.exists() and COMPILER.exists()),
    reason="Build the optional continental engine first",
)


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    folder = tmp_path_factory.mktemp("roads")
    file = folder / "roads.osm.pbf"
    with osmium.SimpleWriter(str(file)) as writer:
        for i in range(1, 11):
            x, y = divmod(i - 1, 3)
            writer.add_node(
                osmium.osm.mutable.Node(id=i, location=(-100 + x * 0.01, 40 + y * 0.01))
            )
        for i, (a, b) in enumerate(
            [
                (1, 2),
                (2, 3),
                (2, 5),
                (5, 6),
                (6, 3),
                (1, 4),
                (4, 5),
                (4, 7),
                (7, 8),
                (8, 9),
                (9, 6),
                (5, 8),
                (8, 10),
                (10, 9),
            ],
            1,
        ):
            tags = {"highway": "residential", "maxspeed": "35 mph"}
            if i == 1:
                tags["oneway"] = "yes"
            if i == 13:
                tags["access"] = "private"
            writer.add_way(osmium.osm.mutable.Way(id=i, nodes=[a, b], tags=tags))
        writer.add_relation(
            osmium.osm.mutable.Relation(
                id=1,
                members=[("w", 1, "from"), ("n", 2, "via"), ("w", 2, "to")],
                tags={"type": "restriction", "restriction": "no_straight_on"},
            )
        )
    subprocess.run([COMPILER, folder, file], check=True)
    return Network(folder)


def test_osm_rules(graph):
    assert graph.stats["turn_states"] == 1
    assert 13 not in graph.arcs["way"]
    assert np.all(graph.arcs["speed"] == 56)
    assert np.count_nonzero(graph.arcs["way"] == 1) == 1
    a = graph.snap((40, -100), min_component=1)[0]
    b = graph.snap((40.02, -100), min_component=1)[0]
    result = graph.route(a, b, distance_table())
    graph.check_path(a, b, result.arcs)
    assert result.weight > 3.0
    assert list(graph.arcs[result.arcs]["way"]) != [1, 2]
    assert not np.isfinite(graph.route(a, b, distance_table(), limit=0.1).weight)


def test_bidirectional_astar_and_dijkstra_match_independent_oracle(graph):
    table = distance_table()
    table[6, :, 0, 1] = 0.005
    weights = cost(table, graph.arcs)
    oracle = nx.MultiDiGraph()
    for u in range(len(graph.coords)):
        oracle.add_node(u)
        for i in range(graph.offsets[u], graph.offsets[u + 1]):
            oracle.add_edge(u, int(graph.arcs[i]["head"]), weight=weights[i])
    for s in oracle:
        expected = nx.single_source_dijkstra_path_length(oracle, s)
        for t in oracle:
            for astar in (False, True):
                path = graph.route(s, t, table, astar=astar)
                assert path.weight == pytest.approx(expected.get(t, float("inf")))
                if t in expected:
                    graph.check_path(s, t, path.arcs)
                    assert weights[path.arcs].sum() == pytest.approx(path.weight)


def test_access_paths_are_directed(graph):
    s = graph.snap((40, -100), min_component=1)[0]
    t = graph.snap((40.02, -100), min_component=1)[0]
    table = distance_table()
    vertices = graph.vertices(s, graph.route(s, t, table).arcs)
    for node, i, j, km, inbound, outbound in graph.access(
        vertices, range(len(graph.coords)), table, 10
    ):
        graph.check_path(vertices[i], node, np.asarray(inbound, dtype=np.uint32))
        graph.check_path(node, vertices[j], np.asarray(outbound, dtype=np.uint32))
        assert km == pytest.approx(sum(graph.arcs["dm"][inbound + outbound]) / 1e4)


def test_sparse_congestion_penalty_has_same_cost_in_both_searches(graph):
    a = graph.snap((40, -100), min_component=1)[0]
    b = graph.snap((40.02, -100), min_component=1)[0]
    table = distance_table()
    edge = int(graph.route(a, b, table).arcs[0])
    x = graph.route(a, b, table, penalties={edge: 100})
    y = graph.route(a, b, table, astar=False, penalties={edge: 100})
    assert x.weight == pytest.approx(y.weight)
    assert edge not in x.arcs
    for extra in (-1, float("nan")):
        with pytest.raises(ValueError):
            graph.route(a, b, table, penalties={edge: extra})


def test_conditional_speeds_and_directional_access(tmp_path):
    source = tmp_path / "conditional.osm.pbf"
    with osmium.SimpleWriter(str(source)) as writer:
        for i in range(1, 5):
            writer.add_node(
                osmium.osm.mutable.Node(id=i, location=(-100, 40 + i * 0.01))
            )
        for i, tags in enumerate(
            [
                {
                    "maxspeed": "65 mph",
                    "maxspeed:conditional": "50 mph @ (rain); 30 mph @ (snow)",
                    "maxspeed:backward": "40",
                },
                {"motorcar:backward": "no", "maxspeed": "walk"},
                {"access": "destination"},
            ],
            1,
        ):
            writer.add_way(
                osmium.osm.mutable.Way(
                    id=i, nodes=[i, i + 1], tags={"highway": "primary", **tags}
                )
            )
    subprocess.run([COMPILER, tmp_path, source], check=True)
    net = Network(tmp_path)
    assert sorted(net.arcs["speed"].tolist()) == [5, 40, 48]
    assert 3 not in net.arcs["way"]
