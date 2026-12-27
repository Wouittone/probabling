"""Pair directed landmark, great-circle and zero-potential searches offline."""

import argparse
import csv
import itertools
import math
from pathlib import Path
from time import perf_counter

from benchmark import inputs

from probabling.charging import CURVES
from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network, cost


def compare(network, start, end, table, bounds, order, penalties):
    """Recompute every weight on the returned arcs, allowing for equal paths."""
    searches = {
        "index": {"bounds": bounds},
        "geographic": {},
        "dijkstra": {"astar": False},
    }
    results = {}
    for method in order:
        tick = perf_counter()
        path = network.route(start, end, table, penalties=penalties, **searches[method])
        elapsed = (perf_counter() - tick) * 1000
        if not math.isfinite(path.weight):
            raise ValueError(f"No {method} path for {start} to {end}")
        network.check_path(start, end, path.arcs)
        actual = cost(table, network.arcs[path.arcs]).sum()
        if penalties:
            actual += sum(penalties.get(arc, 0) for arc in path.arcs)
        if not math.isclose(actual, path.weight, abs_tol=1e-8, rel_tol=1e-10):
            raise ValueError(f"Incorrect {method} path weight at {start}, {end}")
        results[method] = (path.weight, path.settled, elapsed)
    reference = results["dijkstra"][0]
    row = {"order": "/".join(order), "weight": round(reference, 8)}
    for label in searches:
        weight, settled, ms = results[label]
        if not math.isclose(weight, reference, abs_tol=1e-8, rel_tol=1e-10):
            raise ValueError(f"{label} differs from Dijkstra at {start}, {end}")
        row[label + "_settled"] = settled
        row[label + "_ms"] = round(ms, 3)
    return row


def run(network, suites, out):
    if not network.landmarks:
        raise ValueError("Provide the landmark index for this graph")
    orders = itertools.cycle(
        itertools.permutations(["geographic", "index", "dijkstra"])
    )
    cases = itertools.cycle(CURVES)
    out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with out.open("w") as file:
        for suite in suites:
            for name, _, start, end in inputs(network, suite):
                source = network.snap(start)[0]
                target = network.snap(end)[0]
                curve = next(cases)
                driving = Driving(Trip(curve=curve, mode="averse"))
                metrics = driving.metrics()
                metrics["avoid_tolls"] = driving.time + 100 * driving.tolls
                metrics["local_delay"] = driving.time
                for key, table in metrics.items():
                    # Approximate an observed delay with a fixed one-minute
                    # penalty on the first outbound arc of the origin.
                    penalties = (
                        {int(network.offsets[source]): 1}
                        if key == "local_delay"
                        else {}
                    )
                    row = {"suite": suite, "id": name, "curve": curve, "metric": key}
                    row.update(
                        compare(
                            network,
                            source,
                            target,
                            table,
                            driving.lower_weights(key),
                            next(orders),
                            penalties,
                        )
                    )
                    if not total:
                        writer = csv.DictWriter(
                            file, fieldnames=row, lineterminator="\n"
                        )
                        writer.writeheader()
                    writer.writerow(row)
                    file.flush()
                    total += 1
                    print(
                        total,
                        name,
                        key,
                        row["index_ms"],
                        row["geographic_ms"],
                        flush=True,
                    )
                # With six metrics and six permutations, shift the order
                # once per trip so each metric occupies each position.
                next(orders)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--landmarks", type=Path)
    parser.add_argument(
        "--suites",
        nargs="+",
        choices=["urban", "trips", "long"],
        default=["urban", "trips", "long"],
    )
    parser.add_argument("--out", type=Path, default=Path("artifacts/landmarks.csv"))
    args = parser.parse_args()
    # Measure the index even below the planner's local-trip cutoff.
    graph = Network(
        args.graph,
        landmarks=args.landmarks or args.graph / "landmarks",
        landmark_min_km=0,
    )
    run(graph, args.suites, args.out)
