"""Rescore the two-stop California example using practical dashboard targets."""

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network
from probabling.continent.planner import Planner
from probabling.continent.simulate import Simulation

START = (37.7749, -122.4194)
END = (34.0522, -118.2437)
VISITS = ("afdc-391134", "afdc-164459")


def dashboard(legs, capacity):
    """Raise departure targets to the next whole percent, leaving origin alone."""

    def rounded(leg):
        percent = math.ceil(100 * leg.target / capacity - 1e-10)
        return replace(leg, target=max(leg.target, capacity * percent / 100))

    return (legs[0], *(rounded(leg) for leg in legs[1:]))


def replay(network, req, legs):
    ev = Simulation(network, Driving(req)).run(legs)
    if ev["status"] != "ok" or ev["reach"] + 1e-12 < req.reach:
        raise ValueError("This itinerary failed the EV checks")
    return {
        k: ev[k]
        for k in (
            "km",
            "minutes",
            "drive",
            "pause",
            "p50",
            "p95",
            "euros",
            "score",
            "reach",
            "on_time",
            "on_time_hits",
            "kwh",
            "charge",
            "assumed_limit_km",
        )
    } | {"legs": ev["legs"]}


def compute(graph):
    network = Network(
        graph, landmarks=graph / "landmarks", shortcuts=graph / "shortcuts"
    )
    planner = Planner(network)
    settings = Trip(
        curve="id4",
        max_stops=2,
        departure="2026-12-28T08:00:00-08:00",
        adaptive_speed=True,
        station_links=True,
        charge_step=1,
        via_minutes=60,
    )
    out = planner.plan(START, END, settings)
    req = out.request
    best = out.alternatives[0]
    legs = best.legs
    if tuple(leg.station.name for leg in legs[1:]) != VISITS:
        raise ValueError(
            "Charger choices changed. The online waypoint results no longer match."
        )
    rounded = dashboard(legs, req.capacity)
    check = replace(req, deadline=480, seed=17819, samples=32768)
    road = out.baselines["fastest_road"]
    fixed = out.baselines["fixed80"]

    def summary(ev):
        return {
            k: ev[k]
            for k in ("km", "minutes", "drive", "pause", "kwh", "status", "stops")
        }

    scenarios = {
        "optimized": replay(network, req, legs),
        "dashboard": replay(network, req, rounded),
        "slower": replay(network, replace(req, power_factor=0.62609), rounded),
        "queue": replay(network, replace(req, queue=12.0), rounded),
        "independent": replay(network, check, rounded),
    }
    if abs(scenarios["optimized"]["score"] - best["score"]) > 1e-8:
        raise ValueError("Replay does not reproduce the original plan")
    return {
        "start": START,
        "end": END,
        "departure": req.departure,
        "capacity": req.capacity,
        "samples": req.samples,
        "seed": req.seed,
        "replay_samples": check.samples,
        "replay_seed": check.seed,
        "deadline_minutes": check.deadline,
        "direct": summary(road),
        "fixed80": summary(fixed),
        "scenarios": scenarios,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    args = parser.parse_args()
    print(json.dumps(compute(args.graph), indent=2, allow_nan=False))
