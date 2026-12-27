"""Build or resume optional directed landmark distances for A*."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
from time import perf_counter

from probabling.continent.graph import Network
from probabling.continent.landmarks import (
    DIRECTIONS,
    SCALE,
    fingerprint,
    label,
    lower_metrics,
    manifest,
)

# Geographic coverage of the continental road component. Cities only
# select an anchor, never supply expected times or observed road weights.
PLACES = {
    "eureka": (40.8021, -124.1637),
    "san-diego": (32.7157, -117.1611),
    "portland-me": (43.6591, -70.2568),
    "pittsburgh": (40.4406, -79.9959),
    "tacoma": (47.2529, -122.4443),
    "miami": (25.7617, -80.1918),
    "winnipeg": (49.8951, -97.1384),
    "el-paso": (31.7619, -106.4850),
    "quebec": (46.8139, -71.2080),
    "brownsville": (25.9017, -97.4975),
    "edmonton": (53.5461, -113.4938),
    "panama": (8.982, -79.52),
    "salt-lake-city": (40.7608, -111.8910),
    "kansas-city": (39.0997, -94.5786),
    "oaxaca": (17.0732, -96.7266),
    "halifax": (44.6488, -63.5752),
}


def build(network, destination, nodes, workers):
    destination.mkdir(parents=True, exist_ok=True)
    metrics = lower_metrics()
    info = fingerprint(network, metrics)
    path = destination / "index.json"
    if path.exists():
        previous = manifest(destination)
        if previous["source"] != info:
            raise ValueError(
                "Graph or weight model changed. Build the index in a new directory."
            )
        nodes = list(dict.fromkeys([*previous["nodes"], *nodes]))
    elif list(destination.glob("*.bin")):
        raise ValueError("Use an empty directory for a new index")
    meta = destination / "index.tmp"
    meta.write_text(json.dumps({"source": info, "nodes": nodes}, indent=2) + "\n")
    meta.replace(path)
    started = perf_counter()
    tasks = list(product(nodes, metrics, DIRECTIONS))

    def process(task):
        node, name, direction = task
        target = destination / label(*task)
        if target.is_file() and target.stat().st_size == len(network.coords) * 4:
            print("Reuse", target.name, flush=True)
            return
        before = perf_counter()
        values = network.engine.distances(node, metrics[name], direction == "in", SCALE)
        temp = target.with_suffix(f".{os.getpid()}.part")
        values.tofile(temp)
        temp.replace(target)
        print(
            target.name,
            "seconds",
            round(perf_counter() - before, 2),
            "elapsed",
            round(perf_counter() - started, 2),
            flush=True,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(process, tasks))
    print("Completed", len(tasks), "tables in", round(perf_counter() - started, 2), "s")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    p.add_argument("--places", nargs="+", choices=PLACES, default=list(PLACES))
    args = p.parse_args()
    graph = Network(args.graph)
    points = []
    for place in args.places:
        node, _ = graph.snap(PLACES[place], radius=5000)
        if node not in points:
            points.append(node)
        print(place, node, int(graph.sizes[node]), flush=True)
    build(graph, args.out or args.graph / "landmarks", points, args.workers)
