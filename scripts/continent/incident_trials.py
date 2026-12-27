"""Replay a first-stop outage on the fixed intercity journeys."""

import argparse
import hashlib
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path
from time import perf_counter

import numpy as np
from benchmark import Checkpoint, inputs, model_identity

from probabling.charging import CURVES
from probabling.continent.clock import instant, localize
from probabling.continent.driving import BASE, ENERGY, Driving, Trip
from probabling.continent.graph import Network
from probabling.continent.planner import Planner
from probabling.continent.recovery import Incident, recover
from probabling.continent.search import Leg
from probabling.continent.simulate import Simulation


def at_junction(req, coords, battery, elapsed):
    """Advance the original instant, resolving the local hour at the outage."""
    if req.departure:
        when = instant(req.departure) + timedelta(minutes=elapsed)
        return localize(
            replace(req, battery=battery, departure=when.isoformat()), coords
        )
    return localize(
        replace(
            req,
            battery=battery,
            departure_hour=(req.departure_hour + elapsed / 60) % 24,
        ),
        coords,
    )


def conditions(network, req, winner):
    """Stop the clock at the first road junction, before either driveway."""
    failed = winner.legs[1].station
    first = winner["legs"][0]
    inbound = Driving(req).approach(failed.meters)
    elapsed = first["minutes"] - float(inbound[BASE])
    battery = req.battery - (first["kwh"] - float(inbound[ENERGY]))
    if elapsed < -1e-8 or not -1e-8 <= battery <= req.battery + 1e-8:
        raise ValueError("Invalid progress before the first driveway")
    elapsed = max(0.0, elapsed)
    battery = min(req.battery, max(0.0, battery))
    continuation = at_junction(req, network.coords[failed.node], battery, elapsed)
    driveway = Leg(None, battery, "normal", np.empty(0, dtype=np.uint32), failed)
    remaining = Simulation(network, Driving(continuation)).run(
        (driveway, *winner.legs[1:])
    )
    event = Incident(
        failed.name,
        battery,
        battery,
        elapsed,
        failed.meters / 1000,
        remaining["km"],
        remaining["minutes"],
        remaining["euros"],
    )
    return event, remaining


def verify(network, origin, destination, sites, req, event, ev):
    """Check each alternative independently of the recovery acceptance test."""
    if ev["status"] != "ok" or ev["stops"] < 1 or ev["stops"] != len(ev.legs) - 1:
        raise ValueError("Expected a complete replacement plan")
    node = origin
    for leg, step in zip(ev.legs, ev["legs"], strict=True):
        site = leg.destination
        target = site.node if site else destination
        network.check_path(node, target, leg.arcs)
        if site and (
            site.name == event.failed_site
            or sites.get(target) != site
            or site.plug not in (req.connector, req.ac_connector)
        ):
            raise ValueError("Unavailable or incompatible station")
        if not step["energy_confidence"] + 1e-12 >= req.reach:
            raise ValueError("Leg violates energy threshold")
        node = target
    extra = {
        "added_km": max(
            0, ev["km"] - event.remaining_km, ev["legs"][0]["km"] - event.to_stop_km
        ),
        "added_minutes": max(0, ev["minutes"] - event.remaining_minutes),
        "added_euros": max(0, ev["euros"] - event.remaining_euros),
    }
    if (
        extra != ev["deviation"]
        or extra["added_km"] > req.deviation_km + 1e-10
        or extra["added_minutes"] > req.deviation_minutes + 1e-10
        or extra["added_euros"] > req.deviation_euros + 1e-10
        or not ev["reach"] + 1e-12 >= req.reach
        or not math.isclose(
            ev["minutes"] + event.elapsed_minutes,
            ev["total_minutes_from_original_departure"],
        )
        or not math.isclose(ev["euros"] + req.vot * ev["minutes"], ev["score"])
    ):
        raise ValueError("Invalid replacement budgets or score")
    stops = [s["station"] for s in ev["legs"][1:]]
    return {
        "replacement": stops[0]["id"],
        "plug_probability": stops[0]["probability_of_charging"],
        "conditional_stops": sum(s["probability_of_charging"] < 1 for s in stops),
        "ac_stops": sum(s["connector"] == req.ac_connector for s in stops),
        "first_km": ev["legs"][0]["km"],
        **{
            k: ev[k]
            for k in (
                "km",
                "minutes",
                "euros",
                "score",
                "reach",
                "stops",
                "total_minutes_from_original_departure",
            )
        },
        **extra,
    }


def attempt(planner, origin, dest, req, event):
    result = recover(planner, origin, dest, req, event)
    if not result.alternatives:
        if (
            result.status != "alert"
            or result.diagnostics["reason"] != "no_permitted_replacement"
        ):
            raise ValueError("Unexpected alert reason")
        return []
    expected = at_junction(
        req, planner.network.coords[origin], event.battery, event.elapsed_minutes
    )
    if (
        result.status != "ok"
        or result.request.battery != event.battery
        or event.failed_site not in result.request.unavailable
        or result.request.departure_hour != expected.departure_hour
        or result.request.departure != expected.departure
    ):
        raise ValueError("Mismatched incident state")
    sites = planner._sites(result.request)
    return [
        verify(planner.network, origin, dest, sites, result.request, event, ev)
        for ev in result.alternatives
    ]


def replay(planner, outcome, ac_kw):
    req = outcome.request
    row = {"status": outcome.status}
    if not outcome.alternatives:
        return row
    winner = outcome.alternatives[0]
    row["planned_stops"] = winner["stops"]
    if not winner["stops"]:
        return row
    failed = winner.legs[1].station
    event, remaining = conditions(planner.network, req, winner)
    row.update(
        incident=asdict(event),
        continuation=remaining["status"],
        original_plug_probability=remaining["legs"][1]["station"][
            "probability_of_charging"
        ],
    )
    strict = replace(req, deviation_km=0, deviation_minutes=None, deviation_euros=None)
    alert = recover(planner, failed.node, outcome.destination, strict, event)
    if (
        alert.status != "alert"
        or alert.alternatives
        or alert.diagnostics["reason"] != "strict_fallback"
    ):
        raise ValueError("Strict mode did not alert")
    row["strict"] = alert.status
    if remaining["status"] == "ok":
        for key, request in (("dc", req), ("mixed", replace(req, ac_kw=ac_kw))):
            row[key] = attempt(
                planner, failed.node, outcome.destination, request, event
            )
    return row


def summarize(rows):
    both = [r for r in rows if r.get("dc") and r.get("mixed")]
    gaps = [r["mixed"][0]["score"] - r["dc"][0]["score"] for r in both]
    paired = [r for r in rows if "dc" in r]
    return {
        "requests": len(rows),
        "initial_statuses": dict(Counter(r["status"] for r in rows)),
        "direct": sum(r.get("planned_stops") == 0 for r in rows),
        "strict_alerts": sum(r.get("strict") == "alert" for r in rows),
        "continuations": dict(
            Counter(r["continuation"] for r in rows if "incident" in r)
        ),
        "both": len(both),
        "dc_only": sum(bool(r["dc"]) and not r["mixed"] for r in paired),
        "mixed_only": sum(bool(r["mixed"]) and not r["dc"] for r in paired),
        "neither": sum(not r["mixed"] and not r["dc"] for r in paired),
        "mixed_lower": sum(x < -0.01 for x in gaps),
        "mixed_higher": sum(x > 0.01 for x in gaps),
        "within_cent": sum(abs(x) <= 0.01 for x in gaps),
        "checked_alternatives": {
            key: sum(len(r[key]) for r in paired) for key in ("dc", "mixed")
        },
    }


def run(graph, output, resume):
    output.mkdir(parents=True, exist_ok=True)
    landmarks = graph / "landmarks"
    network = Network(graph, landmarks=landmarks, shortcuts=graph / "shortcuts")
    planner = Planner(network)
    cases = list(inputs(network, "trips", holdout=True))
    limits = {"deviation_km": 10, "deviation_minutes": 20, "deviation_euros": 5}
    options = {k: Trip(conditions=None, curve=k, **limits) for k in CURVES}
    report = {
        "graph": network.stats,
        "stations_sha256": hashlib.sha256(
            (graph / "stations.json").read_bytes()
        ).hexdigest(),
        "stations_ac_sha256": hashlib.sha256(
            (graph / "stations-ac.json").read_bytes()
        ).hexdigest(),
        "ac_kw": 6.6,
        "initial_soc": 0.8,
        "samples": Trip.samples,
        "seed": Trip.seed,
        "confidence": Trip.reach,
        "vot": Trip.vot,
        **limits,
    }
    config = {
        **model_identity(network, Path(__file__), landmarks=landmarks),
        **report,
        "cases": cases,
        "vehicles": {k: asdict(r) for k, r in options.items()},
    }
    rows = []

    def evaluate(start, end, request):
        return replay(planner, planner.plan(start, end, request), report["ac_kw"])

    with closing(sqlite3.connect(output / "incidents.sqlite")) as db:
        checkpoint = Checkpoint(db, config, resume, perf_counter())
        for name, _, start, end in cases:
            for curve, request in options.items():
                record = checkpoint.run(
                    f"{name}/{curve}", evaluate, start, end, request
                )
                rows.append(dict(id=name, curve=curve, **record))
                print(
                    name,
                    curve,
                    record["status"],
                    record.get("planned_stops"),
                    len(record.get("dc", [])),
                    len(record.get("mixed", [])),
                    flush=True,
                )
    report["summary"] = summarize(rows)
    report["results"] = rows
    (output / "incidents.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/incidents"))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    run(args.graph, args.output, args.resume)
