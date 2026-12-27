"""Measure the cost of sharing station paths on depleted urban requests."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from benchmark import inputs, percentiles

from probabling.charging import CURVES
from probabling.continent.driving import Trip
from probabling.continent.graph import Network
from probabling.continent.planner import Planner


class Separate(Planner):
    """Keep both candidate sets, repeating the station searches."""

    def _dc_paths(self, req, sites):
        return None


class Counted(Network):
    """Count bounded road sweeps independently of their elapsed time."""

    def _connections(self, nodes, stations, table, limit, backwards):
        self.sweeps += 2 if backwards is None else 1
        return super()._connections(nodes, stations, table, limit, backwards)

    def bounded_routes(self, pairs, table, limit):
        self.returns += len(pairs)
        return super().bounded_routes(pairs, table, limit)


def measure(planner, origin, destination, req):
    network = planner.network
    network.sweeps = network.returns = 0
    start = perf_counter()
    result = planner.plan(origin, destination, req)
    result.as_dict(network, paths=False)
    ms = round(1000 * (perf_counter() - start), 6)
    # Include every alternative's actual road geometry outside the timer.
    complete = json.dumps(result.as_dict(network), sort_keys=True, allow_nan=False)
    counts = {"ms": ms, "sweeps": network.sweeps, "returns": network.returns}
    best = result.alternatives[0] if result.alternatives else None
    outcome = {
        "status": result.status,
        "score": round(best["score"], 6) if best is not None else None,
        "alternatives": len(result.alternatives),
        "sha256": hashlib.sha256(complete.encode()).hexdigest(),
    }
    return counts, outcome


def compare(planners, origin, destination, req, order):
    """Alternate the first method and repeat the pair in reverse order."""
    row = {}
    common = None
    for name in order:
        counts, outcome = measure(planners[name], origin, destination, req)
        if common is not None and outcome != common:
            raise ValueError("Sharing station searches changed a recommendation")
        common = outcome
        row.update({name + "_" + k: v for k, v in counts.items()})
    return {**common, **row}


def summarize(rows):
    return {
        "requests": len(rows),
        "statuses": dict(Counter(r["status"] for r in rows)),
        **{
            name: {
                "ms_p50_p95_max": percentiles([r[name + "_ms"] for r in rows]),
                "sweeps": sum(r[name + "_sweeps"] for r in rows),
                "returns": sum(r[name + "_returns"] for r in rows),
            }
            for name in ("separate", "shared")
        },
    }


def run(graph, output):
    network = Counted(graph)
    planners = {"separate": Separate(network), "shared": Planner(network)}
    requests = {
        name: Trip(
            conditions=None, curve=name, ac_kw=6.6, battery=0.03 * curve.usable_kwh
        )
        for name, curve in CURVES.items()
    }
    # Reuse the loaded road and station indexes for all measurements.
    for planner in planners.values():
        for req in requests.values():
            sites = planner._sites(req)
            planner._sites(req, dc_only=True)
            planner._dc_paths(req, sites)
    report = {
        "graph": network.stats,
        "stations_sha256": hashlib.sha256(
            (graph / "stations.json").read_bytes()
        ).hexdigest(),
        "stations_ac_sha256": hashlib.sha256(
            (graph / "stations-ac.json").read_bytes()
        ).hexdigest(),
        "initial_soc": 0.03,
        "ac_kw": 6.6,
        "samples": Trip.samples,
        "seed": Trip.seed,
    }
    rows = []
    for panel in ("urban", "holdout"):
        cases = list(inputs(network, "urban", holdout=panel == "holdout"))
        panel_rows = []
        previous = {}
        for repeat in range(2):
            for name, _, origin, dest in cases:
                for curve, request in requests.items():
                    order = list(planners)
                    if (len(rows) + repeat) % 2:
                        order.reverse()
                    result = compare(planners, origin, dest, request, order)
                    if (
                        previous.setdefault((name, curve), result["sha256"])
                        != result["sha256"]
                    ):
                        raise ValueError("Repeated requests disagree")
                    row = {
                        "panel": panel,
                        "id": name,
                        "curve": curve,
                        "repeat": repeat,
                        "first": order[0],
                        **result,
                    }
                    rows.append(row)
                    panel_rows.append(row)
                print(panel, repeat, name, len(rows), flush=True)
        report[panel] = summarize(panel_rows)
    output.mkdir(exist_ok=True, parents=True)
    with (output / "inventory.csv").open("w") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "inventory.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--output", type=Path, default=Path("artifacts/inventory"))
    args = p.parse_args()
    run(args.graph, args.output)
