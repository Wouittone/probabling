"""Measure label-pruning error against exhaustive short-corridor EV plans.

The oracle enumerates every subset of sites, speed per leg and target on a
specified SOC grid, plus each leg's exact minimum target. The stochastic
scorer is shared so differences isolate search on these road fixtures.
"""

import argparse
import itertools
import json
import math
import subprocess
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import osmium

from probabling.charging import CURVES
from probabling.continent.clock import localize
from probabling.continent.driving import MODES, Driving, Trip
from probabling.continent.graph import Network, cost
from probabling.continent.planner import Planner
from probabling.continent.search import Leg
from probabling.continent.simulate import Simulation
from probabling.continent.stations import Station

# Each distance is given as a fraction of full-pack nominal-speed range
# at the requested confidence, so both a Leaf and a Model 3 face two stops.
FIXTURES = {
    "fast_first": ((0.60, 0.62, 0.80), (250, 35), {}),
    "fast_last": ((0.60, 0.74, 0.58), (35, 250), {"mode": "averse"}),
    "low_vot": ((0.56, 0.66, 0.66), (100, 100), {"vot": 0.12}),
    "skip": ((0.30, 0.52, 0.40), (50, 180), {"max_stops": 1}),
    "cap": ((0.60, 0.73, 0.80), (180, 130), {"max_stops": 1}),
}


def fixture(folder, req, fractions, powers):
    # Three bidirectional motorway links in order, two compatible stops.
    d = Driving(req)
    length = req.capacity / d.required(d.energy["normal"][0, 115, 0, 0], 1)
    lat = 36 + np.r_[0, np.cumsum(fractions)] * length / 111.195
    file = folder / "test.osm.pbf"
    with osmium.SimpleWriter(str(file)) as writer:
        for i, y in enumerate(lat):
            writer.add_node(osmium.osm.mutable.Node(id=i + 1, location=(-97, y)))
        for i in range(1, 4):
            writer.add_way(
                osmium.osm.mutable.Way(
                    id=i,
                    nodes=[i, i + 1],
                    tags={"highway": "motorway", "maxspeed": "115", "oneway": "no"},
                )
            )
    subprocess.run(
        ["artifacts/native/compile", folder, file],
        check=True,
        stderr=subprocess.PIPE,
    )
    network = Network(folder)
    if len(network.coords) != 4 or np.any(np.diff(network.coords[:, 0]) <= 0):
        raise ValueError("Invalid fixture")
    stations = {
        i: Station(f"station{i}", i, power, 0, lat[i], -97, req.connector, "", "test")
        for i, power in enumerate(powers, 1)
    }
    return network, stations


def exhaustive(network, stations, req, grid):
    d = Driving(req)
    sim = Simulation(network, d)
    for count in range(3):
        if req.max_stops is not None and count > req.max_stops:
            break
        for seq in itertools.combinations(stations, count):
            choices = []
            for u, v in itertools.pairwise((0, *seq, 3)):
                ids = network.route(u, v, d.time).arcs
                arcs = network.arcs[ids]
                options = []
                for mode in MODES:
                    kwh = float(cost(d.energy[mode], arcs).sum())
                    needed = d.required(kwh, float(arcs["dm"].sum()) / 10_000)
                    if u:
                        targets = {needed, *(req.capacity * f for f in grid)}
                    else:
                        targets = {req.battery}
                    for target in sorted(targets):
                        if needed <= target + 1e-10 and target <= req.capacity:
                            options.append(
                                Leg(stations.get(u), target, mode, ids, stations.get(v))
                            )
                choices.append(options)
            for legs in itertools.product(*choices):
                ev = sim.run(legs)
                if ev["status"] == "ok":
                    yield ev


def compare(req, fractions, powers, grid):
    with TemporaryDirectory() as path:
        net, stations = fixture(Path(path), req, fractions, powers)
        req = localize(req, net.coords[0])
        outcome = Planner(net, list(stations.values())).solve(0, 3, req)
        count = 0
        best = math.inf
        for ev in exhaustive(net, stations, req, grid):
            count += 1
            best = min(best, ev["score"])
        winner = outcome.alternatives[0] if outcome.alternatives else None
        row = {
            "curve": req.curve,
            "status": outcome.status,
            "candidates": outcome.diagnostics["evaluations"],
            "feasible_enumerated": count,
            "reference_eur": round(best, 5) if count else None,
            "chosen_eur": round(winner["score"], 5) if winner else None,
            "stops": winner["stops"] if winner else None,
        }
        if winner and count:
            row["gap_percent"] = round(100 * (winner["score"] / best - 1), 5)
        return row


def cases(samples, holdout):
    rng = np.random.default_rng(20261227)
    for curve in CURVES:
        req = Trip(conditions=None, curve=curve, samples=samples)
        if not holdout:
            for case, (fractions, powers, options) in FIXTURES.items():
                yield case, replace(req, **options), fractions, powers
            continue
        # Freeze the independent workload before looking at its outcomes.
        for i in range(8):
            fractions = rng.uniform([0.24, 0.30, 0.30], [0.78, 0.97, 0.97])
            powers = rng.choice([25, 50, 62, 100, 150, 200, 300, 350], 2)
            trip = replace(
                req,
                seed=100 + i,
                queue=float(rng.uniform(0, 12)),
                power_factor=float(rng.uniform(0.55, 1.0)),
                public_price=float(rng.uniform(0.18, 0.98)),
                session_fee=float(rng.uniform(0, 5)),
                vot=float(rng.uniform(0.08, 2.2)),
                departure_hour=float(rng.uniform(5, 21)),
                mode="averse" if i % 2 else "neutral",
                max_stops=1 if i == 7 else None,
            )
            yield f"random-{i}", trip, fractions, powers.tolist()


def benchmark(grid, samples, holdout):
    rows = []
    for case, req, fractions, powers in cases(samples, holdout):
        row = compare(req, fractions, powers, grid)
        print(case, row, flush=True)
        rows.append({"case": case, **row})
    gaps = [r["gap_percent"] for r in rows if "gap_percent" in r]
    return {
        "grid": list(grid),
        "samples": samples,
        "requests": len(rows),
        "both_feasible": len(gaps),
        "missed_feasible": sum(
            r["feasible_enumerated"] > 0 and not r["chosen_eur"] for r in rows
        ),
        "within_0.01_percent_or_better": sum(g <= 0.01 for g in gaps),
        "gap_pct_p50_p95_max": np.percentile(gaps, [50, 95, 100]).round(5).tolist(),
        "details": rows,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dense", action="store_true", help="use 5%% SOC increments")
    p.add_argument(
        "--holdout", action="store_true", help="use 32 seeded independent cases"
    )
    p.add_argument("--samples", type=int, default=1024)
    p.add_argument("--output", type=Path, default=Path("benchmarks/enumeration.json"))
    args = p.parse_args()
    levels = (
        tuple(i / 20 for i in range(1, 21)) if args.dense else (0.4, 0.65, 0.8, 1.0)
    )
    report = benchmark(levels, args.samples, args.holdout)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
