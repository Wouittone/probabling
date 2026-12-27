"""Small real PBFs exercise the compiler and native search together."""

import math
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


def test_replacement_approaches_use_only_forward_paths(graph):
    metric = distance_table()
    nodes = range(len(graph.coords))
    for s in nodes:
        paths = graph.approaches(s, nodes, metric, 2.5)
        for t in nodes:
            baseline = graph.route(s, t, metric, astar=False)
            assert (t in paths) == (baseline.weight <= 2.5)
            if t in paths:
                arcs = np.asarray(paths[t], dtype=np.uint32)
                graph.check_path(s, t, arcs)
                assert cost(metric, graph.arcs[arcs]).sum() == pytest.approx(
                    baseline.weight
                )
    assert graph.approaches(0, nodes, metric, 0) == {0: []}
    for invalid in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            graph.approaches(0, nodes, metric, invalid)


def test_reverse_station_search_matches_point_to_point_routes(graph):
    metric = distance_table()
    nodes = range(len(graph.coords))
    for dest in nodes:
        for targets in ([], [dest, dest], [0], nodes):
            paths = graph.departures(dest, targets, metric, 2.5)
            assert paths.keys() <= set(targets)
            for site in targets:
                baseline = graph.route(site, dest, metric, astar=False)
                assert (site in paths) == (baseline.weight <= 2.5)
                if site in paths:
                    arcs = np.asarray(paths[site], dtype=np.uint32)
                    graph.check_path(site, dest, arcs)
                    actual = cost(metric, graph.arcs[arcs]).sum()
                    assert actual == pytest.approx(baseline.weight)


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


@pytest.mark.parametrize("restriction", ["no_straight_on", "only_straight_on"])
@pytest.mark.parametrize("split_way", [False, True])
def test_via_ways_remember_approach_only_when_sequence_matches(
    tmp_path, restriction, split_way
):
    source = tmp_path / "sequence.osm.pbf"
    with osmium.SimpleWriter(str(source)) as writer:
        for i in range(1, 8):
            writer.add_node(
                osmium.osm.mutable.Node(
                    id=i, location=(-100 + i * 0.01, 40 + (0.04 if i == 7 else 0))
                )
            )
        ways = {
            10: [1, 2],
            11: [2, 3, 4],
            12: [4, 5],
            14: [2, 7],
            15: [3, 7],
            16: [4, 7],
            17: [7, 5],
            18: [6, 2],
        }
        via = [11]
        if split_way:
            ways[11] = [2, 3]
            ways[13] = [3, 4]
            via.append(13)
        for key, nodes in sorted(ways.items()):
            writer.add_way(
                osmium.osm.mutable.Way(
                    id=key, nodes=nodes, tags={"highway": "primary", "oneway": "yes"}
                )
            )
        writer.add_relation(
            osmium.osm.mutable.Relation(
                id=1,
                members=[
                    ("w", 10, "from"),
                    *(("w", i, "via") for i in via),
                    ("w", 12, "to"),
                ],
                tags={"type": "restriction", "restriction": restriction},
            )
        )
    subprocess.run([COMPILER, tmp_path, source], check=True)
    net = Network(tmp_path)
    assert net.stats["via_way_rules"] == 1
    assert net.stats["turn_states"] == 3
    assert net.stats["unsupported_turns"] == 0

    def route(a, b):
        def node(i):
            return int(np.flatnonzero(net.coords[:, 1] == -1000000000 + i * 100000)[0])

        return net.route(node(a), node(b), distance_table())

    direct = [10, 11, 13 if split_way else 11, 12]
    assert list(net.arcs[route(6, 5).arcs]["way"]) == [18, *direct[1:]]
    if restriction.startswith("no"):
        assert list(net.arcs[route(1, 5).arcs]["way"]) != direct
        assert np.isfinite(route(1, 5).weight)
    else:
        assert list(net.arcs[route(1, 5).arcs]["way"]) == direct
        assert not np.isfinite(route(1, 7).weight)
        assert np.isfinite(route(6, 7).weight)


def test_grade_weights_match_python_and_dijkstra(graph, tmp_path):
    import os
    import shutil

    from probabling.continent.driving import Driving, Trip

    for source in graph.directory.glob("*.bin"):
        shutil.copyfile(source, tmp_path / source.name)
    shutil.copyfile(graph.directory / "graph.json", tmp_path / "graph.json")
    arcs = graph.arcs.copy()
    arcs.tofile(tmp_path / "fitted.bin")
    arcs["grade"] = np.resize([-127, -10, 0, 5, 50], len(arcs))
    arcs.tofile(tmp_path / "terrain.bin")
    for i, name in enumerate(("arcs", "fitted", "terrain")):
        os.utime(tmp_path / (name + ".bin"), (i + 1, i + 1))
    net = Network(tmp_path)
    assert net.terrain
    for table in Driving(Trip()).metrics().values():
        weights = cost(table, arcs)
        for u, v in [(0, 6), (0, 7), (6, 0), (2, 4)]:
            fast = net.route(u, v, table)
            ref = net.route(u, v, table, astar=False)
            assert fast.weight == pytest.approx(ref.weight)
            assert fast.weight == pytest.approx(weights[fast.arcs].sum())
    os.utime(tmp_path / "fitted.bin", (4, 4))
    assert not Network(tmp_path).terrain


def test_landmark_preprocessing_rounds_down_directed_costs(graph):
    from probabling.continent.landmarks import SCALE, lower_metrics

    for metric in lower_metrics().values():
        weights = cost(metric, graph.arcs)
        network = nx.MultiDiGraph()
        for u in range(len(graph.coords)):
            network.add_node(u)
            for i in range(graph.offsets[u], graph.offsets[u + 1]):
                network.add_edge(
                    u, int(graph.arcs[i]["head"]), weight=int(SCALE * weights[i])
                )
        for source in network:
            for reverse in (False, True):
                oracle = network.reverse(copy=False) if reverse else network
                expected = nx.single_source_dijkstra_path_length(oracle, source)
                distances = graph.engine.distances(source, metric, reverse, SCALE)
                assert [
                    expected.get(v, 2**32 - 1) for v in range(len(network))
                ] == distances.tolist()


def test_landmark_route_and_guard_against_mismatched_metrics(graph, tmp_path):
    import runpy

    from probabling.continent.driving import Driving, Trip
    from probabling.continent.landmarks import LandmarkIndex

    build = runpy.run_path("scripts/continent/landmarks.py")["build"]
    folder = tmp_path / "landmarks"
    build(graph, folder, [0, 1, 2], workers=2)
    adaptive = Network(graph.directory, landmarks=folder)
    assert adaptive.landmarks.is_local(0, 1)
    metric = Driving(Trip()).time
    assert adaptive.landmarks.select(0, 1, metric, (1, 0)) == []
    with pytest.raises(ValueError, match="minimum distance"):
        Network(graph.directory, landmarks=folder, landmark_min_km=-1)
    indexed = Network(graph.directory, landmarks=folder, landmark_min_km=0)
    assert indexed.landmarks.select(0, 1, metric, (1, 0))
    for req in (
        Trip(),
        Trip(curve="leaf", mode="averse", consumption_factor=1.3, vot=2),
        Trip(use_terrain=False),
    ):
        vehicle = Driving(req)
        for name, metric in vehicle.metrics().items():
            for a, b in [(0, 8), (2, 0), (4, 6), (1, 3), (8, 4)]:
                reference = graph.route(a, b, metric, astar=False)
                result = indexed.route(a, b, metric, bounds=vehicle.lower_weights(name))
                assert result.weight == pytest.approx(reference.weight)
                if math.isfinite(result.weight):
                    indexed.check_path(a, b, result.arcs)
    with pytest.raises(ValueError, match="exceed"):
        indexed.route(1, 2, metric, bounds=(2, 0))
    with pytest.raises(ValueError, match="coefficients"):
        indexed.route(1, 2, metric, bounds=(1, -1))
    (folder / "0-time-out.bin").write_bytes(b"partial")
    with pytest.raises(ValueError, match="Truncated"):
        LandmarkIndex(graph, folder)
    build(graph, folder, [0, 1, 2], workers=1)
    LandmarkIndex(graph, folder)
    (folder / "index.json").write_text('{"source": {}}')
    with pytest.raises(ValueError, match="different graph"):
        LandmarkIndex(graph, folder)


def test_nearest_with_distinct_access_costs_and_directed_paths(graph):
    metric = distance_table()
    roots = {0: 0.31, 2: 1.75, 4: 0.0}
    assert np.isinf(graph.nearest({}, metric)).all()
    rows = range(len(graph.coords))
    for backwards in (True, False):
        distances = graph.nearest(roots, metric, backwards=backwards)
        expected = []
        for u in rows:
            expected.append(
                min(
                    access
                    + graph.route(
                        *((u, v) if backwards else (v, u)), metric, astar=False
                    ).weight
                    for v, access in roots.items()
                )
            )
        np.testing.assert_allclose(distances, expected)
    for invalid in (-1, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            graph.nearest({0: invalid}, metric)
    with pytest.raises(IndexError):
        graph.nearest({len(graph.coords): 0}, metric)


def test_full_road_access_matches_walks_through_each_arc(graph, monkeypatch):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    coverage = runpy.run_path("scripts/continent/charger_access.py")["coverage"]
    table = distance_table()
    access = {0: 0.31, 4: 0.25}
    capacity = 3.0
    values = coverage(graph, table, access, capacity, 0.07)

    def total(name):
        return sum(row[name] for row in values.values())

    # Enumerate each origin station, road and destination station. Include
    # both driveways, even if a walk returns to the same charger.
    def distance(u, v):
        return graph.route(u, v, table, astar=False).weight

    demands = []
    for u in range(len(graph.coords)):
        for edge in graph.arcs[graph.offsets[u] : graph.offsets[u + 1]]:
            demands.append(
                min(
                    a
                    + distance(x, u)
                    + edge["dm"] / 10000
                    + distance(int(edge["head"]), y)
                    + b
                    for x, a in access.items()
                    for y, b in access.items()
                )
            )
    assert total("arcs") == len(demands)
    assert total("full_arcs") == sum(d <= capacity for d in demands)
    assert total("deviation_arcs") == sum(d + 0.70 <= capacity for d in demands)
    assert total("full_dm") == graph.arcs["dm"][np.array(demands) <= capacity].sum()
    assert total("junctions") == graph.stats["junctions"]
    assert total("reach_3") == 0
    assert total("reach_80") == sum(
        min(distance(u, v) + energy for v, energy in access.items()) <= capacity * 0.8
        for u in range(graph.stats["junctions"])
    )
    empty = coverage(graph, table, {}, capacity, 0.07)
    assert sum(row["connected_arcs"] for row in empty.values()) == 0
    assert sum(row["connected"] for row in empty.values()) == 0


def test_reentry_batch_matches_bounded_point_searches(graph):
    table = distance_table()
    pairs = [(i, j) for i in range(len(graph.coords)) for j in range(len(graph.coords))]
    pairs.extend(pairs[:3])
    for limit in (0, 2.5, 15):
        answers = graph.bounded_routes(pairs, table, limit)
        for (src, dst), answer in zip(pairs, answers, strict=True):
            expected = graph.route(src, dst, table, limit=limit)
            assert answer.weight == expected.weight
            assert answer.settled == expected.settled
            np.testing.assert_array_equal(answer.arcs, expected.arcs)
    assert graph.bounded_routes([], table, 10) == []
    with pytest.raises(IndexError):
        graph.bounded_routes([(0, len(graph.coords))], table, 10)
    with pytest.raises(ValueError):
        graph.bounded_routes([(0, 1)], -table, 10)
    for invalid in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            graph.bounded_routes([(0, 1)], table, invalid)


def test_native_path_sums_agree_with_scorer_for_grades_and_flags(graph, tmp_path):
    import os
    import shutil

    from probabling.continent.connections import SPEEDS
    from probabling.continent.driving import Driving, Trip

    shutil.copytree(graph.directory, tmp_path, dirs_exist_ok=True)
    arcs = graph.arcs.copy()
    arcs["grade"] = np.resize([-120, -5, 0, 3, 60], len(arcs))
    arcs["flags"] = np.resize([0, 1, 2, 4, 8, 16, 31], len(arcs))
    arcs["dm"] = np.arange(len(arcs)) * 217 + 12
    arcs.tofile(tmp_path / "terrain.bin")
    arcs.tofile(tmp_path / "fitted.bin")
    for i, name in enumerate(("arcs", "fitted", "terrain")):
        os.utime(tmp_path / (name + ".bin"), (i + 1, i + 1))
    net = Network(tmp_path)
    paths = [
        np.arange(len(arcs), dtype=np.uint32),
        np.empty(0, dtype=np.uint32),
        np.arange(5000, dtype=np.uint32) % len(arcs),
    ]
    for req in (Trip(), Trip(use_terrain=False, traffic_scale=0), Trip(eco_kmh=60)):
        d = Driving(req)
        d.range_metric()
        totals = d.path_totals(net, paths, SPEEDS)
        assert totals.shape == (len(paths), len(SPEEDS), 6)
        for i, ids in enumerate(paths):
            for j, mode in enumerate(SPEEDS):
                np.testing.assert_array_equal(
                    totals[i, j], d.summarize(arcs[ids], mode).sum(axis=0)
                )
        assert d.path_totals(net, [], SPEEDS).shape == (0, len(SPEEDS), 6)
    with pytest.raises(IndexError):
        net.path_sums([np.array([len(arcs)], dtype=np.uint32)], [distance_table()])
    with pytest.raises(ValueError):
        net.path_sums(paths, [np.zeros(1)])
