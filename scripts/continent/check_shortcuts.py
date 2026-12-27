"""Audit shortcut paths and charging access against direct road searches."""

import argparse
import csv
import math
from pathlib import Path
from time import perf_counter

import numpy as np
from benchmark import inputs

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network, cost
from probabling.continent.stations import compatible, load


def weight(network, table, u, v, arcs):
    ids = np.asarray(arcs, dtype=np.uint32)
    network.check_path(u, v, ids)
    return float(cost(table, network.arcs[ids]).sum())


def check(a, b):
    if not math.isfinite(a) or not math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError(f"Different or missing road costs {a}, {b}")
    return abs(a - b)


def timed(network, query, *, indexed):
    before = network.shortcuts.queries
    tick = perf_counter()
    result = query()
    ms = round((perf_counter() - tick) * 1000, 3)
    if network.shortcuts.queries - before != int(indexed):
        raise ValueError("Unexpected fallback or use of shortcut weights")
    return result, ms


def road(network, u, v, table, reference):
    """Use published Dijkstra weights when available and recompute otherwise."""
    path, ms = timed(network, lambda: network.route(u, v, table), indexed=True)
    actual = weight(network, table, u, v, path.arcs)
    check(actual, path.weight)
    if reference is None:
        baseline, direct_ms = timed(
            network, lambda: network.route(u, v, table, astar=False), indexed=False
        )
        expected = baseline.weight
        check(weight(network, table, u, v, baseline.arcs), expected)
        direct_settled = baseline.settled
    else:
        expected = float(reference["weight"])
        direct_ms = float(reference["dijkstra_ms"])
        direct_settled = int(reference["dijkstra_settled"])
    return path, {
        "weight": round(actual, 8),
        "error": check(actual, expected),
        "links": len(path.arcs),
        "settled": path.settled,
        "ms": ms,
        "dijkstra_settled": direct_settled,
        "dijkstra_ms": direct_ms,
    }


def stations(network, vertices, sites, table, budget, method, indexed_first):
    """Compare each direction separately, including the two halves of a detour."""
    targets = list(sites)

    def query(indexed):
        if method == "access":
            if indexed:
                return network.access(vertices, targets, table, budget)
            return network.engine.access(vertices.tolist(), targets, table, budget)
        backwards = method == "departures"
        end = int(vertices[-1] if backwards else vertices[0])
        if indexed:
            return getattr(network, method)(end, targets, table, budget)
        return network.engine.approaches(end, targets, table, budget, backwards)

    def checked(paths):
        output = {}
        if method == "access":
            for node, start, end, total, into, out in paths:
                a = weight(network, table, vertices[start], node, into)
                b = weight(network, table, node, vertices[end], out)
                check(a + b, total)
                output[node] = (a, b)
        else:
            for node, ids in paths.items():
                pair = (
                    (node, vertices[-1])
                    if method == "departures"
                    else (vertices[0], node)
                )
                output[node] = (weight(network, table, *pair, ids),)
        if len(output) != len(paths) or any(
            max(values) > budget + 1e-8 for values in output.values()
        ):
            raise ValueError("Duplicate or over-budget station")
        return output

    results = {}
    elapsed = {}
    for indexed in (indexed_first, not indexed_first):
        paths, elapsed[indexed] = timed(
            network, lambda indexed=indexed: query(indexed), indexed=indexed
        )
        results[indexed] = checked(paths)
    if results[False].keys() != results[True].keys():
        raise ValueError("Station sets differ")
    errors = [
        check(a, b)
        for node, values in results[True].items()
        for a, b in zip(values, results[False][node], strict=True)
    ]
    return {
        "stations": len(results[True]),
        "error": max(errors, default=0.0),
        "indexed_first": indexed_first,
        "ms": elapsed[True],
        "dijkstra_ms": elapsed[False],
    }


def run(network, suites, reference, output):
    with reference.open() as stream:
        known = {(r["suite"], r["id"], r["metric"]): r for r in csv.DictReader(stream)}
    data = load(network.directory)
    output.parent.mkdir(exist_ok=True, parents=True)
    count = 0
    with output.open("w") as stream:
        writer = csv.DictWriter(
            stream,
            [
                "suite",
                "id",
                "curve",
                "metric",
                "weight",
                "error",
                "links",
                "stations",
                "indexed_first",
                "settled",
                "ms",
                "dijkstra_settled",
                "dijkstra_ms",
            ],
            lineterminator="\n",
        )
        writer.writeheader()
        for suite in suites:
            for name, _, start, end in inputs(network, suite):
                u, v = network.snap(start)[0], network.snap(end)[0]
                curve = known[suite, name, "time"]["curve"]
                driving = Driving(Trip(curve=curve))
                prefix = {"suite": suite, "id": name, "curve": curve}
                metrics = driving.metrics()
                metrics["avoid_tolls"] = driving.time + 100 * driving.tolls
                metrics["range"] = driving.range_metric()
                for metric, table in metrics.items():
                    ref = None if metric == "range" else known[suite, name, metric]
                    if ref and ref["curve"] != curve:
                        raise ValueError("Reference profile changed")
                    path, row = road(network, u, v, table, ref)
                    writer.writerow({**prefix, "metric": metric, **row})
                    if metric == "time":
                        vertices = network.vertices(u, path.arcs)
                sites = compatible(data, driving.req.connector, ())
                for method in ("access", "approaches", "departures"):
                    row = stations(
                        network,
                        vertices,
                        sites,
                        driving.time,
                        12,
                        method,
                        count % 2 == 0,
                    )
                    writer.writerow({**prefix, "metric": method, **row})
                stream.flush()
                count += 1
                print(count, suite, name, network.shortcuts.queries, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--shortcuts", type=Path)
    p.add_argument(
        "--reference", type=Path, default=Path("benchmarks/north-america/landmarks.csv")
    )
    p.add_argument("--out", type=Path, default=Path("artifacts/shortcuts/checks.csv"))
    suites = ["urban", "trips", "long"]
    p.add_argument("--suites", nargs="+", choices=suites, default=suites)
    args = p.parse_args()
    network = Network(args.graph, shortcuts=args.shortcuts or args.graph / "shortcuts")
    run(network, args.suites, args.reference, args.out)
