"""Measure directed access to charging over every road, including small islands.

For each incoming arc, distances from and to compatible charging junctions
give the least energy of a station-to-station walk containing that arc.
These are possibility checks under the energy model. They do not predict
whether any particular customer can drive a complete trip.
"""

import argparse
import csv
import gzip
import hashlib
import io
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

import numpy as np
from audit import isolated_vertices, junction_census, require, spans

from probabling.charging import CURVES
from probabling.continent.driving import ENERGY, Driving, Trip
from probabling.continent.graph import Network, cost
from probabling.continent.stations import compatible, load

SIZE = 181 * 361
MODES = ("normal", "range")
LEVELS = (3, 20, 80, 100)


def cells(points):
    grid = points // 10_000_000
    return (grid[:, 0] + 90) * 361 + grid[:, 1] + 180


def cell_name(key):
    y, x = divmod(int(key), 361)
    return f"{y - 90}/{x - 180}"


def coverage(net, metric, access, capacity, rate):
    """Check all shortest-distance labels and aggregate exact integer totals.

    Capacity and the 10 km deviation are in mean energy units. The caller
    has already divided usable capacity by the quantile multiplier.
    """
    incoming = net.nearest(access, metric)
    onward = net.nearest(access, metric, backwards=True)
    tight_in, tight_out = (np.zeros(len(net.coords), dtype=bool) for _ in range(2))
    epsilon = 1e-8
    for node, kwh in access.items():
        for dist, seen in ((incoming, tight_in), (onward, tight_out)):
            require(dist[node] <= kwh + epsilon, "source cost")
            seen[node] = abs(dist[node] - kwh) <= epsilon
    totals = {}

    def add(name, key, weights=None):
        if name not in totals:
            totals[name] = np.zeros(SIZE, dtype=np.int64)
        totals[name] += np.bincount(key, weights=weights, minlength=SIZE).astype(
            np.int64
        )

    for i in range(0, net.stats["junctions"], 500000):
        stop = min(i + 500000, net.stats["junctions"])
        key = cells(net.coords[i:stop])
        isolated = isolated_vertices(net, i, stop)
        # A filtered road can leave its declared restriction or barrier
        # junction in the index. It has no road access in either direction.
        require(np.isinf(onward[i:stop][isolated]).all(), "isolated charger")
        add("isolated_slots", key[isolated])
        key = key[~isolated]
        remaining = onward[i:stop][~isolated]
        add("junctions", key)
        add("connected", key[np.isfinite(remaining)])
        for soc in LEVELS:
            add(f"reach_{soc}", key[remaining <= capacity * soc / 100])
        add("reach_80_deviation", key[remaining + 10 * rate <= capacity * 0.8])

    for index, tails in spans(net.offsets):
        arcs = net.arcs[index]
        heads = arcs["head"]
        key = cells(net.coords[heads])
        energy = cost(metric, arcs)
        # Both sets of labels must satisfy the triangle inequalities.
        # Every finite non-source must have a tight incoming/outgoing
        # edge, so positive weights trace back to a real source.
        into = incoming[tails] + energy
        out = energy + onward[heads]
        require(
            np.all(incoming[heads] <= into + epsilon), "forward triangle inequality"
        )
        require(np.all(onward[tails] <= out + epsilon), "reverse triangle inequality")
        tight_in[heads[incoming[heads] >= into - epsilon]] = True
        tight_out[tails[onward[tails] >= out - epsilon]] = True
        need = into + onward[heads]
        dm = arcs["dm"]
        add("arcs", key)
        add("dm", key, dm)
        for label, valid in [
            ("connected", np.isfinite(need)),
            ("full", need <= capacity),
            ("deviation", need + 10 * rate <= capacity),
        ]:
            add(label + "_arcs", key[valid])
            add(label + "_dm", key[valid], dm[valid])
    require(np.all(tight_in | np.isinf(incoming)), "forward path certificate")
    require(np.all(tight_out | np.isinf(onward)), "reverse path certificate")
    require(totals["arcs"].sum() == net.stats["arcs"], "arc total")
    require(
        totals["junctions"].sum() + totals["isolated_slots"].sum()
        == net.stats["junctions"],
        "junction total",
    )
    keys = np.flatnonzero(
        totals["junctions"] + totals["arcs"] + totals["isolated_slots"]
    )
    return {
        cell_name(k): {name: int(row[k]) for name, row in totals.items()} for k in keys
    }


def evaluate(net, stations, curve, mode, hvac_kw=0, ac_kw=None):
    req = Trip(curve=curve, hvac_kw=hvac_kw, ac_kw=ac_kw)
    driving = Driving(req)
    # Any positive onboard power allows refilling for this energy-only
    # survey. A trip must separately account for the duration of a stop.
    available = compatible(
        stations, req.connector, (), shortest_access=True, ac_plug=req.ac_connector
    )
    rate = float(driving.approach(1000)[ENERGY]) / 1000
    table = driving.range_metric() if mode == "range" else driving.energy["normal"]
    return coverage(
        net,
        table,
        {node: station.meters * rate for node, station in available.items()},
        req.capacity / driving.factor,
        driving.deviation_rate,
    )


def write_results(dest, data, settings):
    buf = io.StringIO()
    writer = None
    profiles = {}
    outside = None
    for curve in CURVES:
        info = profiles[curve] = {}
        for mode in MODES:
            records = {}
            excluded = {}
            for key, row in data[curve, mode].items():
                if row["junctions"] or row["arcs"]:
                    records[key] = row
                else:
                    excluded[key] = row["isolated_slots"]
            if outside is None:
                outside = excluded
            require(outside == excluded, "same unused slots outside road cells")
            info[mode] = {
                k: sum(r[k] for r in records.values())
                for k in next(iter(records.values()))
            }
            if "census" in settings:
                require(
                    info[mode]["isolated_slots"] + sum(excluded.values())
                    == settings["census"]["isolated_junction_slots"],
                    "all isolated junction slots counted",
                )
                require(
                    info[mode]["junctions"] == settings["census"]["road_junctions"],
                    "all road junctions counted",
                )
            if writer is None:
                writer = csv.DictWriter(
                    buf, ["curve", "mode", "id", *info[mode]], lineterminator="\n"
                )
                writer.writeheader()
            for cell, row in sorted(records.items()):
                writer.writerow(dict(curve=curve, mode=mode, id=cell, **row))
        ordinary, minimum = (data[curve, m] for m in MODES)
        require(ordinary.keys() == minimum.keys(), "same cells")
        for cell, values in ordinary.items():
            for field, value in values.items():
                improved = minimum[cell][field]
                require(
                    improved >= value, "using more speed choices cannot reduce coverage"
                )
                if field in (
                    "junctions",
                    "isolated_slots",
                    "connected",
                    "arcs",
                    "dm",
                    "connected_arcs",
                    "connected_dm",
                ):
                    require(improved == value, "connectivity invariant")
    report = {**settings, "outside_road_cells": outside, "profiles": profiles}
    summary = json.dumps(report, indent=2, allow_nan=False) + "\n"
    (dest / "charger-access.csv.gz").write_bytes(
        gzip.compress(buf.getvalue().encode(), mtime=0)
    )
    (dest / "charger-access.json").write_text(summary)
    return report


def run(graph, output, workers, hvac_kw=0, resume=False, ac_kw=None):
    from benchmark import Checkpoint, model_identity

    net = Network(graph)
    stations = load(graph)
    req = Trip(hvac_kw=hvac_kw, ac_kw=ac_kw)
    settings = {
        "graph": net.stats,
        "census": junction_census(net),
        "terrain": net.terrain,
        "calibrated_limits": net.calibrated,
        "stations_sha256": hashlib.sha256(
            (graph / "stations.json").read_bytes()
        ).hexdigest(),
        "energy_sigma": req.energy_sigma,
        "confidence": req.reach,
        "energy_multiplier": Driving(req).factor,
        "deviation_km": 10,
        "unit": "dm denotes directed decimetres including turn copies",
    }
    if hvac_kw:
        settings["hvac_kw"] = hvac_kw
    if ac_kw is not None:
        stations += load(graph, level2=True)
        settings["ac_kw"] = ac_kw
        settings["stations_ac_sha256"] = hashlib.sha256(
            (graph / "stations-ac.json").read_bytes()
        ).hexdigest()
        settings["ac_connectors"] = {
            curve: Trip(curve=curve, ac_kw=ac_kw).ac_connector for curve in CURVES
        }
    output.mkdir(exist_ok=True, parents=True)
    t = perf_counter()

    def survey(job):
        curve, mode = job
        print("Starting", curve, mode, flush=True)
        result = evaluate(net, stations, curve, mode, hvac_kw, ac_kw)
        print(
            "Finished",
            curve,
            mode,
            round(perf_counter() - t, 1),
            "s elapsed",
            flush=True,
        )
        return result

    jobs = {f"{curve}/{mode}": (curve, mode) for curve in CURVES for mode in MODES}
    config = {
        **model_identity(net, Path(__file__), Path(__file__).with_name("audit.py")),
        "survey": settings,
        "jobs": jobs,
    }
    with closing(sqlite3.connect(output / "charger-access.sqlite")) as db:
        checkpoint = Checkpoint(db, config, resume, t)
        results = checkpoint.parallel(jobs, survey, workers)
        print(f"Reused {checkpoint.reused} of {len(jobs)} surveys", flush=True)
    return write_results(output, results, settings)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--output", type=Path, default=Path("artifacts/charger-access"))
    p.add_argument("--workers", type=int, default=1)
    p.add_argument(
        "--resume",
        action="store_true",
        help="reuse completed vehicle and speed combinations",
    )
    p.add_argument("--hvac-kw", type=float, default=Trip.hvac_kw)
    p.add_argument(
        "--ac-kw",
        type=float,
        help="include compatible Level 2 stations with this onboard limit",
    )
    args = p.parse_args()
    print(
        json.dumps(
            run(
                args.graph,
                args.output,
                args.workers,
                args.hvac_kw,
                args.resume,
                args.ac_kw,
            ),
            indent=2,
        )
    )
