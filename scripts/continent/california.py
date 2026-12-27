"""Rescore the two-stop California example using practical dashboard targets."""

import argparse
import json
import math
from dataclasses import asdict, replace
from pathlib import Path

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network
from probabling.continent.planner import Planner
from probabling.continent.simulate import Simulation
from probabling.continent.weather import Conditions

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


def itinerary(graph, conditions=None):
    network = Network(
        graph, landmarks=graph / "landmarks", shortcuts=graph / "shortcuts"
    )
    planner = Planner(network)
    settings = Trip(
        curve="id4",
        conditions=conditions,
        max_stops=2,
        departure="2026-12-28T08:00:00-08:00",
        adaptive_speed=True,
        station_links=True,
        charge_step=1,
        via_minutes=60,
    )
    out = planner.plan(START, END, settings)
    legs = out.alternatives[0].legs
    if tuple(leg.station.name for leg in legs[1:]) != VISITS:
        raise ValueError(
            "Charger choices changed. The online waypoint results no longer match."
        )
    return network, out


def compute(graph):
    network, out = itinerary(graph)
    req = out.request
    best = out.alternatives[0]
    legs = best.legs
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


def compute_weather(graph):
    """Repeat the speed and charge search, then freeze targets for sensitivity."""
    network, out = itinerary(graph, Conditions())
    req = out.request
    winner = out.alternatives[0]
    legs = dashboard(winner.legs, req.capacity)
    check = replace(req, samples=32768, seed=17819, deadline=480)
    training = json.loads(
        Path("benchmarks/north-america/weather/field.json").read_bytes()
    )
    profile = training["id4_plug_minutes"]["fitted"]
    settings = {
        "dashboard": check,
        "sd_1": replace(
            check, conditions=replace(check.conditions, power_relative_sd=0.01)
        ),
        "sd_5": replace(
            check, conditions=replace(check.conditions, power_relative_sd=0.05)
        ),
        "field": replace(
            check,
            power_factor=profile["scale"],
            conditions=replace(
                check.conditions, power_relative_sd=profile["relative_sd"]
            ),
        ),
    }
    scenarios = {}
    for name, run in settings.items():
        evaluation = Simulation(network, Driving(run)).run(legs)
        if evaluation["status"] != "ok":
            raise ValueError(f"{name} missed the energy requirement on replay")
        scenarios[name] = evaluation.data
    return {
        "request": asdict(check),
        "field_fit": profile,
        "search": {k: winner[k] for k in ("minutes", "minutes_sd", "reach", "score")},
        "scenarios": scenarios,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--weather", action="store_true")
    args = parser.parse_args()
    run = compute_weather if args.weather else compute
    print(json.dumps(run(args.graph), indent=2, allow_nan=False))
