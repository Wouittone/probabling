"""Reproduce the Leaf speed comparison, stop decisions and paired replays."""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from probabling.continent.cruise import Comparison, Roads
from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ASSUMED, Network
from probabling.continent.simulate import Simulation
from probabling.continent.stations import compatible, load
from probabling.continent.weather import Conditions

CASES = {
    "az": {
        "from": "Tucson airport access road",
        "to": "Downtown Phoenix",
        "start": (32.1197091, -110.935865),
        "end": (33.4484, -112.074),
        "departure": "2026-12-28T08:00:00-07:00",
        "compare_mph": 70,
    },
    "ok": {
        "from": "Downtown Tulsa",
        "to": "Oklahoma City",
        "start": (36.154, -95.9928),
        "end": (35.4676, -97.5164),
        "departure": "2026-12-28T08:00:00-06:00",
        "compare_mph": 75,
    },
}
SPEEDS = (60, 65, 70, 75)
ALLOWANCE = 25.0
REPLAY_SAMPLES = 32768


def experiment(network, tag):
    case = CASES[tag]
    req = Trip(
        curve="leaf",
        max_stops=2,
        departure=case["departure"],
        departure_hour=8,
        conditions=Conditions(),
    )
    sites = compatible(
        [
            s
            for s in load(network.directory)
            if s.region == "US" and s.verified and s.hours == "24 hours daily"
        ],
        req.connector,
        (),
    )
    roads = Roads.build(network, case["start"], case["end"], req, sites, ALLOWANCE)
    return req, roads


def describe_sites(roads, afdc):
    sites = {s.name: s for s in roads.sites if s}
    out = {}
    for row in json.loads(afdc.read_bytes())["fuel_stations"]:
        key = f"afdc-{row['id']}"
        if key not in sites:
            continue
        station = sites[key]
        if (
            max(abs(row["latitude"] - station.lat), abs(row["longitude"] - station.lon))
            > 1e-5
        ):
            raise ValueError(f"{key} location differs from the graph snapshot")
        out[key] = asdict(station) | {
            "detour_minutes": roads.detours[key],
            "name": row["station_name"],
            "street": row["street_address"],
            "city": row["city"],
            "state": row["state"],
            "network": row["ev_network"],
        }
    if sites.keys() != out.keys():
        raise ValueError("Missing AFDC records for the selected corridor")
    return out


def describe_speed(comparison, legs):
    g = comparison.roads.network
    arcs = g.arcs[np.concatenate([leg.arcs for leg in legs])]
    legal = arcs["speed"]
    applied = comparison.driver.speed["normal"][arcs["road"], legal, arcs["flags"]]
    if np.any(applied > legal):
        raise ValueError("Higher than modeled speed limit")
    km = arcs["dm"] / 10000
    return {
        "max_ceiling_mph": float(applied.max() / 1.609344),
        "at_least_60_mph_km": float(km[legal > 60 * 1.609344].sum()),
        "reduced_from_legal_km": float(km[applied < legal].sum()),
        "assumed_limit_km": float(km[arcs["flags"] & ASSUMED != 0].sum()),
    }


def compact(ev):
    return {
        **{
            k: ev[k]
            for k in ("minutes", "drive", "pause", "kwh", "reach", "score", "status")
        },
        "minutes_sd": ev.data.get("minutes_sd"),
        "pause_sd": ev.data.get("pause_sd"),
        "stops": [
            {
                "id": s["id"],
                "target_kwh": s["target_kwh"],
                "probability_of_charging": s["probability_of_charging"],
                "power_50_kw": s.get("power_50_kw"),
                "power_50_kw_sd": s.get("power_50_kw_sd"),
            }
            for step in ev["legs"]
            if (s := step["station"])
        ],
    }


def replay(roads, req, mph):
    return Simulation(
        roads.network,
        Driving(
            replace(req, seed=req.seed + 17777, samples=REPLAY_SAMPLES), cruise_mph=mph
        ),
    )


def compare(tag, req, roads, afdc):
    case = CASES[tag]
    speeds, winners, search = {}, {}, {}
    for mph in SPEEDS:
        solver = Comparison(roads, req, mph)
        winner = solver.search()
        if winner is None:
            raise ValueError(f"No feasible plan for {tag}/{mph}")
        summary = solver.summary(winner, replay_samples=REPLAY_SAMPLES)
        summary["speed"] = describe_speed(solver, winner.legs)
        if summary["replay"]["status"] != "ok":
            raise ValueError(
                "Selected route did not meet the threshold on independent replay"
            )
        speeds[mph], winners[mph], search[mph] = summary, winner, solver
        print(
            tag,
            mph,
            "replay",
            summary["replay"]["minutes"],
            summary["replay"]["reach"],
            flush=True,
        )

    slow = replay(roads, req, 60)
    pairs = {}
    for mph in SPEEDS[1:]:
        fast = replay(roads, req, mph)
        legs = winners[mph].legs
        stations = tuple(roads.sites.index(leg.station) for leg in legs[1:])
        slower = search[60].finals.get(stations)
        pairs[mph] = fast.paired_minutes(legs, slow, winners[60].legs) | {
            "slow_same_visits_and_targets": compact(slow.run(legs)),
            "slow_same_visits_reoptimized": compact(slow.run(slower.legs))
            if slower
            else None,
        }
    return {
        **case,
        "request": asdict(req),
        "graph": roads.network.stats,
        "afdc_sha256": hashlib.sha256(afdc.read_bytes()).hexdigest(),
        "snap_m": roads.snap_m,
        "allowance_minutes": ALLOWANCE,
        "sites": describe_sites(roads, afdc),
        "directed_paths": len(roads.paths),
        "speeds": speeds,
        "paired_vs_60": pairs,
    }


def sensitivity(tag, req, roads):
    """Repeat the entire search, then check each selected itinerary on fresh draws."""
    cases = {
        "sd_1": replace(req.conditions, power_relative_sd=0.01),
        "sd_5": replace(req.conditions, power_relative_sd=0.05),
        "cold": replace(req.conditions, temperature_c=-7),
        "warm": replace(req.conditions, temperature_c=23),
        "legacy": None,
    }
    out = {}
    for name, cfg in cases.items():
        settings = replace(req, conditions=cfg)
        out[name] = {"conditions": asdict(cfg) if cfg else None, "speeds": {}}
        for mph in (CASES[tag]["compare_mph"], 60):
            winner = Comparison(roads, settings, mph).search()
            if winner is not None:
                run = replay(roads, settings, mph).run(winner.legs)
                result = compact(run)
            else:
                result = {"status": "no_feasible_candidate"}
            out[name]["speeds"][mph] = result
            print(tag, name, mph, result["status"], result.get("minutes"), flush=True)
    return out


def path_records(roads):
    """Directed way IDs and endpoints needed to recover the full OSM polylines."""
    names = ["start", *(s.name for s in roads.sites[1:-1]), "end"]
    g = roads.network
    records = {}
    for (i, j), arcs in roads.paths.items():
        vertices = g.vertices(roads.nodes[i], arcs)
        records[names[i] + "/" + names[j]] = {
            "osm_ways": g.arcs["way"][arcs].tolist(),
            "junctions_lat_lon": (g.coords[vertices] / 1e7).tolist(),
        }
    return records


def write(folder, name, values):
    folder.mkdir(exist_ok=True, parents=True)
    (folder / f"{name}.json").write_text(
        json.dumps(values, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--afdc", type=Path, default=Path("data/raw/afdc.json"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/cruise"))
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--sensitivity", action="store_true")
    args = parser.parse_args()
    p = args.graph
    network = Network(p, landmarks=p / "landmarks", shortcuts=p / "shortcuts")
    for tag in args.case or CASES:
        req, roads = experiment(network, tag)
        if args.sensitivity:
            write(args.output, f"{tag}-sensitivity", sensitivity(tag, req, roads))
        else:
            write(args.output, f"{tag}-roads", path_records(roads))
            write(args.output, tag, compare(tag, req, roads, args.afdc))


if __name__ == "__main__":
    main()
