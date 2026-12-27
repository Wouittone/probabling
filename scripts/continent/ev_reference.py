"""Independent charging decisions on the same roads, vehicle model and scorer.

No corridor, charging label, range witness or score from the planner is
used to construct an itinerary. Only the final comparison reads its scores.
"""

import argparse
import csv
import hashlib
import heapq
import json
import math
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from time import perf_counter

import numpy as np
from benchmark import Checkpoint, identity, inputs

from probabling.charging import CURVES, EFFICIENCY
from probabling.continent.clock import localize
from probabling.continent.driving import (
    BASE,
    DELAY,
    ENERGY,
    KM,
    MODES,
    TOLLED,
    Driving,
    Trip,
)
from probabling.continent.graph import Network
from probabling.continent.search import Leg
from probabling.continent.simulate import Simulation
from probabling.continent.stations import compatible, load
from probabling.continent.weather import Conditions

ROOT = Path("benchmarks/north-america")


@dataclass(frozen=True)
class Road:
    arcs: np.ndarray
    mode: str
    required: float
    cost: float


def options(network, driving, ids, start=None, end=None, modes=MODES):
    """Fixed paths at a choice of speeds, including both station approaches."""
    req = driving.req
    arcs = network.arcs[ids]
    access = driving.approach(sum(s.meters for s in (start, end) if s))
    distinct = set()
    for mode in modes:
        row = driving.summarize(arcs, mode).sum(axis=0) + access
        if row.tobytes() in distinct:
            continue
        distinct.add(row.tobytes())
        minimum = float(driving.required(row[ENERGY], row[KM]))
        minutes = row[BASE] + row[DELAY] * driving.slowdown[int(req.departure_hour)]
        cost = float(minutes * req.vot + row[TOLLED] * req.toll_per_km)
        if minimum <= req.capacity + 1e-10:
            yield Road(ids, mode, min(req.capacity, minimum), cost)


def urban(network, origin, destination, driving, sites):
    """Enumerate one-stop plans over all reachable first charging junctions."""
    req = driving.req
    sim = Simulation(network, driving)
    energy = driving.range_metric()
    reachable = network.approaches(origin, sites, energy, req.battery / driving.factor)
    best = None
    tested = count = 0

    def consider(*legs):
        nonlocal best, tested
        ev = sim.run(sim.adjust_targets(legs))
        tested += 1
        if req.conditions and ev["status"] == "range":
            return
        if ev["status"] != "ok":
            raise ValueError("Reference violated an energy constraint")
        if best is None or ev["score"] < best["score"]:
            best = ev

    def roads(start, end, path=None):
        u = origin if not start else start.node
        v = destination if not end else end.node
        seen = set()
        for metric in (driving.time, energy):
            if metric is energy and path is not None:
                ids = np.asarray(path, dtype=np.uint32)
            else:
                result = network.route(u, v, metric)
                if not math.isfinite(result.weight):
                    continue
                ids = result.arcs
            key = ids.tobytes()
            if key in seen:
                continue
            seen.add(key)
            network.check_path(u, v, ids)
            for road in options(network, driving, ids, start, end, (*MODES, "range")):
                if start or road.required <= req.battery + 1e-10:
                    yield Leg(
                        start,
                        road.required if start else req.battery,
                        road.mode,
                        ids,
                        end,
                    )

    for leg in roads(None, None):
        consider(leg)
    for node, ids in sorted(reachable.items()):
        site = sites[node]
        inbound = list(roads(None, site, ids))
        if not inbound:
            continue
        count += 1
        for second in roads(site, None):
            for first in inbound:
                consider(first, second)
    return best, {"sites": count, "evaluations": tested}


def shortlist(network, origin, path, sites):
    """Select chargers by distance to evenly spaced points on the fastest road."""
    if not sites:
        return ()
    distance = np.r_[0, np.cumsum(network.arcs[path]["dm"], dtype=float) / 10000]
    intervals = min(12, max(2, math.ceil(distance[-1] / 35)))
    steps = np.linspace(0, distance[-1], intervals + 1)
    right = np.searchsorted(distance, steps)
    left = np.maximum(0, right - 1)
    idx = np.where(steps - distance[left] < distance[right] - steps, left, right)
    anchors = network.coords[network.vertices(origin, path)[idx]] * 1e-7
    nodes = np.array(sorted(sites))
    points = network.coords[nodes] * 1e-7
    chosen = {}
    for y, x in anchors:
        # Local equirectangular distance in km, used only for site screening.
        dy = points[:, 0] - y
        dx = ((points[:, 1] - x + 180) % 360 - 180) * math.cos(math.radians(y))
        km = 111.195 * np.hypot(dy, dx)
        for k in np.argsort(km, kind="stable")[:2]:
            if km[k] <= 25:
                chosen[int(nodes[k])] = sites[nodes[k]]
    return tuple(chosen.values())


def battery_dijkstra(req, stations, outgoing, levels=100):
    """Exact on a restricted directed graph with conservative SOC debits.

    A state (u, k) can depart a charging junction u with k ticks. Drive to
    any other site, round the quantile debit up, then purchase the first
    tick and pay the setup cost. Buying additional ticks incurs only their
    marginal price and plug time. No purchase occurs at the destination.
    Initial electricity is sunk for this static surrogate. The common
    simulator prices initial energy actually used when it scores the path.
    """
    cap = req.capacity
    tick = cap / levels
    source = (0, math.floor(req.battery / tick + 1e-10))
    sink = (len(stations) + 1, 0)
    fees = req.session_fee + req.vot * (req.queue + req.connect)
    increments = {}
    for u, station in enumerate(stations, 1):
        times = cap * req.charging(station).cumulative(np.linspace(0, 1, levels + 1))
        increments[u] = (
            np.diff(times) * req.vot + tick * req.public_price / EFFICIENCY
        ).tolist()
    dist, parent = {source: 0.0}, {}
    queue = [(0.0, source)]
    settled = 0
    links = {}

    def relax(state, cost, previous, road=None):
        if cost < dist.get(state, math.inf):
            dist[state] = cost
            parent[state] = (previous, road)
            heapq.heappush(queue, (cost, state))

    while queue:
        price, state = heapq.heappop(queue)
        if price > dist[state]:
            continue
        settled += 1
        if state == sink:
            break
        u, k = state
        if u and k < levels:
            relax((u, k + 1), price + increments[u][k], state)
        if u not in links:
            links[u] = [
                (v, math.ceil(road.required / tick - 1e-10), road)
                for v, road in outgoing(u)
            ]
        for v, debit, road in links[u]:
            remaining = k - debit
            if remaining < 0:
                continue
            new = price + road.cost
            if v == sink[0]:
                relax(sink, new, state, road)
            elif remaining < levels:
                value = new + fees + increments[v][remaining]
                relax((v, remaining + 1), value, state, road)
    if sink not in parent:
        return (), None, settled
    visits = (None, *stations, None)
    legs = []
    state = sink
    while state != source:
        previous, road = parent[state]
        if road is not None:
            u, k = previous
            target = min(cap, k * tick) if u else req.battery
            legs.append(Leg(visits[u], target, road.mode, road.arcs, visits[state[0]]))
        state = previous
    return tuple(reversed(legs)), dist[sink], settled


def trips(network, origin, destination, driving, sites):
    """Optimize partial charges, stops and speeds over direct fastest legs."""
    req = driving.req

    @cache
    def fastest(u, v):
        path = network.route(u, v, driving.time, bounds=(1, 0))
        if not math.isfinite(path.weight):
            return None
        network.check_path(u, v, path.arcs)
        return path.arcs

    path = fastest(origin, destination)
    if path is None:
        return None, {"sites": 0, "settled": 0, "road_queries": 1}
    stations = shortlist(network, origin, path, sites)

    def outgoing(u):
        start = stations[u - 1] if u else None
        for v, end in enumerate((*stations, None), 1):
            if v == u:
                continue
            ids = fastest(
                start.node if start else origin, end.node if end else destination
            )
            if ids is not None:
                for road in options(network, driving, ids, start, end):
                    yield v, road

    legs, optimum, settled = battery_dijkstra(req, stations, outgoing)
    sim = Simulation(network, driving)
    best = sim.run(sim.adjust_targets(legs)) if legs else None
    # Dijkstra's static graph uses nominal risk-adjusted energy and a
    # temperature-specific acceptance curve. As for the main planner, test
    # the proposed stops and speeds with the full stochastic evaluator.
    missed = bool(best and req.conditions and best["status"] == "range")
    if missed:
        best = None
    if best and best["status"] != "ok":
        raise ValueError("Infeasible battery-state path")
    return best, {
        "sites": len(stations),
        "settled": settled,
        "road_queries": fastest.cache_info().misses,
        "static_cost": optimum,
        **({"weather_rejected": missed} if req.conditions else {}),
    }


def compare(rows):
    paired = [
        r
        for r in rows
        if r["reference_score"] is not None and r["planner_score"] is not None
    ]
    gaps = [100 * (r["planner_score"] / r["reference_score"] - 1) for r in paired]
    return {
        "requests": len(rows),
        "both": len(paired),
        "neither": sum(
            r["reference_score"] is None and r["planner_score"] is None for r in rows
        ),
        "reference_only": sum(
            r["reference_score"] is not None and r["planner_score"] is None
            for r in rows
        ),
        "planner_only": sum(
            r["reference_score"] is None and r["planner_score"] is not None
            for r in rows
        ),
        "planner_lower_over_one_cent": sum(
            r["reference_score"] - r["planner_score"] > 0.01 for r in paired
        ),
        "reference_lower_over_one_cent": sum(
            r["planner_score"] - r["reference_score"] > 0.01 for r in paired
        ),
        "within_one_cent": sum(
            abs(r["planner_score"] - r["reference_score"]) <= 0.01 for r in paired
        ),
        "planner_gap_pct_p0_p50_p95_max": np.percentile(gaps, [0, 50, 95, 100])
        .round(4)
        .tolist()
        if gaps
        else None,
    }


def evaluate(method, network, positions, request, sites):
    start = perf_counter()
    (u, _), (v, _) = map(network.snap, positions)
    driving = Driving(localize(request, network.coords[u]))
    result, info = method(network, u, v, driving, sites)
    if result:
        for leg in result.legs:
            network.check_path(
                leg.station.node if leg.station else u,
                leg.destination.node if leg.destination else v,
                leg.arcs,
            )
    elapsed = 1000 * (perf_counter() - start)
    if result and request.conditions:
        check = replace(driving.req, seed=request.seed + 17777)
        replay = Simulation(network, Driving(check)).run(result.legs)
        info.update(
            reference_minutes_sd=result["minutes_sd"],
            reference_reach_mc_se=result["reach_mc_se"],
            replay_reach=replay["reach"],
            replay_score=replay["score"],
            replay_passed=replay["status"] == "ok",
        )
    return {
        "reference_score": round(result["score"], 6) if result else None,
        "reference_minutes": round(result["minutes"], 6) if result else None,
        "reference_cash": round(result["euros"], 6) if result else None,
        "reference_stops": result["stops"] if result else None,
        "reference_reach": round(result["reach"], 8) if result else None,
        "reference_ms": round(elapsed, 3),
        "stations": " ".join(leg.station.name for leg in result.legs[1:])
        if result
        else "",
        **info,
    }


def run(args):
    low = args.suite == "urban"
    stem = "one-stop" if low else "battery-dijkstra"
    if args.suite in ("intercity", "multileg", "via", "taper"):
        stem = f"{args.suite}-battery-dijkstra"
    root = args.results or (ROOT / "holdout" if args.holdout else ROOT)
    source = (root / "low-soc" if low else root) / args.suite
    metadata = json.loads(source.with_suffix(".json").read_bytes())
    with source.with_suffix(".csv").open() as file:
        observed = {(row["id"], row["curve"]): row for row in csv.DictReader(file)}
    network = Network(args.graph, landmarks=args.landmarks, shortcuts=args.shortcuts)
    data = load(network.directory)
    plugs = {name: compatible(data, Trip(curve=name).connector, ()) for name in CURVES}
    sha = hashlib.sha256((network.directory / "stations.json").read_bytes()).hexdigest()
    soc = 0.03 if low else 0.80
    expected = {
        "holdout": args.holdout,
        "graph": network.stats,
        "stations_sha256": sha,
        "initial_soc": soc,
        "seed": 42,
        "samples": 4096,
        "curves": list(CURVES),
        "uses_terrain": network.terrain,
        "departure_hour": 12,
        "risk": "neutral",
        "vot": 0.8,
        "energy_sigma": 0.08,
        "power_factor": 1,
        "consumption_factor": 1,
        "stop_limit": None,
    }
    metadata.setdefault("holdout", False)
    if metadata["suite"] != args.suite:
        raise ValueError("Reference and planner workloads differ")
    if (
        metadata.get("hvac_kw", 0)
        or metadata.get("reach_margin_se", 0)
        or any(metadata.get(k) is not None for k in ("ac_kw", "ac_plug", "eco_kmh"))
        or any(metadata[k] != v for k, v in expected.items())
    ):
        raise ValueError("Reference inputs differ from the published workload")
    rows = []
    cases = list(inputs(network, args.suite, holdout=args.holdout))
    if set(observed) != {(name, c) for name, *_ in cases for c in CURVES}:
        raise ValueError("Missing or unexpected planner results")
    args.skip_road_check = True
    args.curves = list(CURVES)
    conditions = None
    if metadata.get("conditions") is not None:
        expected["conditions"] = metadata["conditions"]
        conditions = Conditions(**metadata["conditions"])
    cfg = identity(args, network, cases, Trip(conditions=conditions), sha)
    cfg.update(soc=soc, script=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    directory = args.output or Path("artifacts/ev-reference") / (
        "holdout" if args.holdout else ""
    )
    directory.mkdir(exist_ok=True, parents=True)
    prefix = directory / stem
    with closing(sqlite3.connect(prefix.with_suffix(".sqlite"))) as db:
        checkpoint = Checkpoint(db, cfg, args.resume, perf_counter())
        for name, _, src, dst in cases:
            for profile, curve in CURVES.items():
                req = Trip(
                    conditions=conditions, curve=profile, battery=curve.usable_kwh * soc
                )
                result = checkpoint.run(
                    f"{name}/{profile}",
                    evaluate,
                    urban if low else trips,
                    network,
                    (src, dst),
                    req,
                    plugs[profile],
                )
                actual = observed[name, profile]
                score = float(actual["score"]) if actual["score"] else None
                row = dict(
                    id=name,
                    curve=profile,
                    direct_status=actual["direct_status"],
                    planner_score=score,
                    **result,
                )
                rows.append(row)
                print(
                    name,
                    profile,
                    score,
                    result["reference_score"],
                    result["sites"],
                    round(result["reference_ms"]),
                    flush=True,
                )
    with prefix.with_suffix(".csv").open("w") as file:
        fields = list(dict.fromkeys(k for r in rows for k in r))
        writer = csv.DictWriter(file, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report = {
        "method": stem,
        "suite": args.suite,
        **expected,
        "all": compare(rows),
        "beyond_direct_range": compare(
            [r for r in rows if r["direct_status"] == "range"]
        ),
        "total_sites": sum(r["sites"] for r in rows),
        "evaluations" if low else "road_queries": sum(
            r["evaluations" if low else "road_queries"] for r in rows
        ),
        "reference_ms_p50_p95_max": np.percentile(
            [r["reference_ms"] for r in rows], [50, 95, 100]
        )
        .round(3)
        .tolist(),
    }
    if conditions:
        report["weather_rejected"] = sum(bool(r.get("weather_rejected")) for r in rows)
        report["replay_below_reach"] = sum(
            r.get("replay_passed") is False for r in rows
        )
    if network.shortcuts:
        report["shortcuts"] = {
            k: network.shortcuts.info[k]
            for k in ("degree", "vertices", "heads", "tables")
        }
    prefix.with_suffix(".json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    print(json.dumps(report, indent=2))


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "suite", choices=["urban", "trips", "intercity", "multileg", "via", "taper"]
    )
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--landmarks", type=Path)
    parser.add_argument("--shortcuts", type=Path)
    parser.add_argument(
        "--holdout", action="store_true", help="use the frozen additional pairs"
    )
    parser.add_argument(
        "--results", type=Path, help="directory with corresponding planner results"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    run(arguments())
