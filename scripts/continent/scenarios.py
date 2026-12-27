"""Reproduce the stop cap, arrival deadline and missed-station examples offline."""

import argparse
import hashlib
import json
from pathlib import Path

from probabling.continent.cli import parser, request
from probabling.continent.graph import Network
from probabling.continent.planner import Planner
from probabling.continent.recovery import Incident, recover
from probabling.continent.report import render

CALIFORNIA = "--from 37.7749,-122.4194 --to 34.0522,-118.2437 --curve id4 --soc 0.8"
CANADA = (
    "--from 43.6532,-79.3832 --to 45.5017,-73.5673 --curve model3 "
    "--depart 2026-06-17T08:00:00-04:00 --risk deadline --confidence 0.95 "
    "--max-stops 3 --professional"
)
SEATTLE = "--from 47.6062,-122.3321 --to 45.5152,-122.6784 --risk averse --curve ioniq5"
KELSO = (
    "--from 46.13988,-122.90126 --to 45.5152,-122.6784 --risk averse "
    "--curve ioniq5 --incident benchmarks/kelso.json"
)
TOLERANCE = " --deviation-minutes 20 --deviation-euros 5 --deviation-km "
CASES = {
    "california": CALIFORNIA,
    "no-charge": CALIFORNIA + " --max-stops 0",
    "one-stop": CALIFORNIA + " --max-stops 1",
    "two-stops": CALIFORNIA + " --max-stops 2",
    "toronto": CANADA + " --arrive-by 2026-06-17T18:00:00-04:00",
    "toronto-tight": CANADA + " --arrive-by 2026-06-17T12:00:00-04:00",
    "seattle": SEATTLE + TOLERANCE + "10",
    "strict": KELSO,
    "replacement": KELSO + TOLERANCE + "10",
    "five-km": KELSO + TOLERANCE + "5",
    "too-far": KELSO + TOLERANCE + "0.1",
    "too-late": KELSO + " --deviation-minutes 1 --deviation-km 10",
    "vancouver": "--from 49.2827,-123.1207 --to 51.0447,-114.0719 --curve leaf",
}


def summarize(outcome):
    info = {"status": outcome.status}
    for key in ("reason", "replaces", "range_search", "nearby_replacements"):
        if key in outcome.diagnostics:
            info[key] = outcome.diagnostics[key]
    if not outcome.alternatives:
        return info
    best = outcome.alternatives[0]
    for key in (
        "km",
        "minutes",
        "drive",
        "pause",
        "euros",
        "score",
        "p95",
        "reach",
        "on_time",
    ):
        if best[key] is not None:
            info[key] = round(best[key], 6)
    stops = [leg["station"] for leg in best["legs"] if leg["station"]]
    info["stops"] = len(stops)
    info["expected_sessions"] = round(
        sum(s["probability_of_charging"] for s in stops), 4
    )
    info["sites"] = [s["id"] for s in stops]
    if "deviation" in best.data:
        info["deviation"] = {k: round(v, 6) for k, v in best["deviation"].items()}
        info["total_minutes_from_original_departure"] = round(
            best["total_minutes_from_original_departure"], 6
        )
    return info


def solve(planner, options):
    args = parser().parse_args(options.split())
    req = request(args)
    if not args.incident:
        return planner.plan(args.origin, args.to, req)
    event = Incident(**json.loads(args.incident.read_text()))
    u, a = planner.network.snap(args.origin)
    v, b = planner.network.snap(args.to)
    result = recover(planner, u, v, req, event)
    result.diagnostics["snap_m"] = [a, b]
    for ev in result.alternatives:
        if not event.accepts(ev, req) or event.failed_site in [
            l.station.name for l in ev.legs[1:]
        ]:
            raise ValueError("A recovered plan violated the fallback policy")
    return result


def run(graph, output, landmarks, reports):
    network = Network(graph, landmarks=landmarks)
    planner = Planner(network)
    data = {
        "graph": network.stats,
        "stations_sha256": hashlib.sha256(
            (graph / "stations.json").read_bytes()
        ).hexdigest(),
        "landmarks": network.landmarks.nodes if network.landmarks else [],
        "examples": {},
    }
    output.mkdir(exist_ok=True, parents=True)
    for name, options in CASES.items():
        outcome = solve(planner, options)
        info = summarize(outcome)
        data["examples"][name] = {"options": options, **info}
        print(name, info["status"], info.get("stops"), flush=True)
        if reports:
            (output / (name + ".json")).write_text(
                json.dumps(
                    outcome.as_dict(network), ensure_ascii=False, allow_nan=False
                )
                + "\n"
            )
            if outcome.alternatives:
                render(network, outcome, output / (name + ".html"))
    (output / "scenarios.json").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--landmarks", type=Path)
    p.add_argument("--output", type=Path, default=Path("artifacts/examples"))
    p.add_argument(
        "--reports", action="store_true", help="also export HTML and JSON per example"
    )
    args = p.parse_args()
    run(args.graph, args.output, args.landmarks, args.reports)
