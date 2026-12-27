"""Precompute an offline, switchable EV journey for drivers without the road graph."""

import argparse
import csv
import hashlib
import itertools
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

from benchmark import Checkpoint, identity

from probabling.charging import CURVES
from probabling.cli import point
from probabling.continent.driving import Trip
from probabling.continent.graph import Network
from probabling.continent.planner import Planner
from probabling.continent.report import render_variants

VOT = (0.8, 2.0)


def solve(planner, origin, destination, curve, cap, vot):
    request = Trip(curve=curve, max_stops=cap, vot=vot)
    outcome = planner.plan(origin, destination, request)
    result = outcome.as_dict(planner.network)
    for option in result["alternatives"]:
        if option["status"] != "ok" or option["reach"] + 1e-12 < request.reach:
            raise ValueError("An infeasible option entered the report")
        if cap is not None and option["stops"] > cap:
            raise ValueError("The stop count exceeds the requested limit")
    return result


def compute(args):
    started = perf_counter()
    network = Network(args.graph, landmarks=args.landmarks)
    planner = Planner(network)
    if any(n < 0 for n in args.caps):
        raise ValueError("Caps must be nonnegative")
    cases = list(itertools.product(CURVES, (None, *sorted(set(args.caps))), VOT))
    stations = hashlib.sha256((args.graph / "stations.json").read_bytes()).hexdigest()
    settings = identity(args, network, cases, Trip(), stations)
    settings["endpoints"] = [args.origin, args.to]
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    with closing(sqlite3.connect(args.output / "demo.sqlite")) as db:
        checkpoint = Checkpoint(db, settings, args.resume, started)
        for curve, cap, vot in cases:
            key = f"{curve}/{cap}/{vot}"
            row = checkpoint.run(
                key, solve, planner, args.origin, args.to, curve, cap, vot
            )
            records.append(row)
            winner = row["alternatives"][0] if row["alternatives"] else {}
            print(
                key,
                row["status"],
                winner.get("stops"),
                round(winner.get("score", 0), 2),
                flush=True,
            )
    (args.output / "cases.json").write_text(
        json.dumps(records, ensure_ascii=False, allow_nan=False)
    )
    print(len(records), "queries,", checkpoint.reused, "reused")
    return network, records


def report(network, records, output):
    render_variants(network, records, output / "compare.html")
    metrics = [
        "km",
        "minutes",
        "drive",
        "pause",
        "stops",
        "p95",
        "euros",
        "score",
        "reach",
    ]
    with (output / "demo.csv").open("w") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["curve", "vot", "max_stops", "status", *metrics])
        for case in records:
            request = case["request"]
            options = case["alternatives"]
            values = (
                [round(options[0][m], 6) for m in metrics]
                if options
                else [None] * len(metrics)
            )
            writer.writerow(
                [
                    request["curve"],
                    request["vot"],
                    request["max_stops"],
                    case["status"],
                    *values,
                ]
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--landmarks", type=Path)
    p.add_argument("--from", type=point, dest="origin", default=(37.7749, -122.4194))
    p.add_argument("--to", type=point, default=(34.0522, -118.2437))
    p.add_argument("--caps", nargs="+", type=int, default=[0, 1, 2, 3, 4, 5, 7])
    p.add_argument("--output", type=Path, default=Path("artifacts/demo"))
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--report-only", action="store_true", help="reuse the local cases.json"
    )
    p.set_defaults(curves=list(CURVES), skip_road_check=True)
    args = p.parse_args()
    if args.report_only:
        network = Network(args.graph)
        records = json.loads((args.output / "cases.json").read_bytes())
    else:
        network, records = compute(args)
    report(network, records, args.output)
