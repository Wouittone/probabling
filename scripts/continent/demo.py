"""Precompute an offline, switchable EV journey for drivers without the road graph."""

import argparse
import csv
import gzip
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
from probabling.continent.planner import Planner, explain, frontier
from probabling.continent.report import render_variants, validate_variants

VOT = (0.8, 2.0)


def solve(planner, origin, destination, request):
    outcome = planner.plan(origin, destination, request)
    result = outcome.as_dict(planner.network)
    for option in result["alternatives"]:
        if option["status"] != "ok" or option["reach"] + 1e-12 < request.reach:
            raise ValueError("An infeasible option entered the report")
        if request.max_stops is not None and option["stops"] > request.max_stops:
            raise ValueError("The stop count exceeds the requested limit")
    return result


def compute(args):
    started = perf_counter()
    if any(n < 0 for n in args.caps):
        raise ValueError("Caps must be nonnegative")
    options = {
        "conditions": None,
        "adaptive_speed": args.adaptive_speed,
        "station_links": args.station_links,
        "charge_step": args.charge_step,
        "via_minutes": args.via_minutes,
        "ac_kw": args.ac_kw,
        "hvac_kw": args.hvac_kw,
        "eco_kmh": args.eco_kmh,
    }
    defaults = Trip(**options)
    network = Network(args.graph, landmarks=args.landmarks, shortcuts=args.shortcuts)
    planner = Planner(network)
    cases = list(itertools.product(CURVES, (None, *sorted(set(args.caps))), VOT))
    stations = hashlib.sha256((args.graph / "stations.json").read_bytes()).hexdigest()
    settings = identity(args, network, cases, defaults, stations)
    if defaults.ac_kw is not None:
        settings["stations_ac_sha256"] = hashlib.sha256(
            (args.graph / "stations-ac.json").read_bytes()
        ).hexdigest()
    settings["endpoints"] = [args.origin, args.to]
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    with closing(sqlite3.connect(args.output / "demo.sqlite")) as db:
        checkpoint = Checkpoint(db, settings, args.resume, started)
        for curve, cap, vot in cases:
            key = f"{curve}/{cap}/{vot}"
            request = Trip(curve=curve, max_stops=cap, vot=vot, **options)
            row = checkpoint.run(key, solve, planner, args.origin, args.to, request)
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


def share_options(records):
    """Compare every eligible saved option across otherwise identical queries.

    At neutral risk, time and cash are sufficient for changing the time
    value. A stop ceiling only filters the finished plans. Preserve the
    raw runs and each query's original references separately.
    """
    validate_variants(records)
    pools = {}
    for row in records:
        req = row["request"]
        if req["mode"] != "neutral":
            raise ValueError("Repricing requires risk-neutral queries")
        key = req["curve"]
        settings = {k: v for k, v in req.items() if k not in ("vot", "max_stops")}
        previous, options = pools.setdefault(key, (settings, []))
        if previous != settings:
            raise ValueError("Comparison settings disagree for the same vehicle")
        options.extend(row["alternatives"])
    result = []
    for row in records:
        req = row["request"]
        cap = req["max_stops"]
        candidates = []
        for plan in pools[req["curve"]][1]:
            if cap is not None and plan["stops"] > cap:
                continue
            score = plan["euros"] + req["vot"] * plan["minutes"]
            copy = {**plan, "score": score, "generalized": score}
            copy.pop("trade_off", None)
            candidates.append(copy)
        choices = frontier(candidates, for_display=True)
        for plan in choices[1:]:
            plan["trade_off"] = explain(plan, choices[0])
        if choices and row["status"] in (
            "range_unreachable",
            "range_without_charging",
            "stop_limit",
            "disconnected",
        ):
            raise ValueError("An energy or road failure contradicts another run")
        result.append(
            {
                **row,
                "alternatives": choices,
                "status": "ok" if choices else row["status"],
            }
        )
    return result


def report(network, raw, output):
    records = share_options(raw)
    payload = render_variants(network, records, output / "compare.html")
    (output / "demo.json.gz").write_bytes(gzip.compress(payload.encode(), mtime=0))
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
        writer.writerow(
            ["curve", "vot", "max_stops", "status", *metrics, "single_run_score"]
        )
        for case, original in zip(records, raw, strict=True):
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
                    round(original["alternatives"][0]["score"], 6)
                    if original["alternatives"]
                    else None,
                ]
            )


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--landmarks", type=Path)
    p.add_argument("--shortcuts", type=Path)
    p.add_argument("--adaptive-speed", action="store_true")
    p.add_argument("--station-links", action="store_true")
    p.add_argument("--charge-step", type=int)
    p.add_argument("--via-minutes", type=float)
    p.add_argument("--ac-kw", type=float)
    p.add_argument("--hvac-kw", type=float, default=Trip.hvac_kw)
    p.add_argument("--eco-kmh", type=float)
    p.add_argument("--from", type=point, dest="origin", default=(37.7749, -122.4194))
    p.add_argument("--to", type=point, default=(34.0522, -118.2437))
    p.add_argument("--caps", nargs="+", type=int, default=[0, 1, 2, 3, 4, 5, 7])
    p.add_argument("--output", type=Path, default=Path("artifacts/demo"))
    p.add_argument("--resume", action="store_true")
    p.add_argument(
        "--report-only", action="store_true", help="reuse the local cases.json"
    )
    p.set_defaults(curves=list(CURVES), skip_road_check=True)
    return p.parse_args(argv)


if __name__ == "__main__":
    args = arguments()
    if args.report_only:
        network = Network(args.graph)
        records = json.loads((args.output / "cases.json").read_bytes())
    else:
        network, records = compute(args)
    report(network, records, args.output)
