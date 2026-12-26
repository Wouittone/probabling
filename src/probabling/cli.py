"""Command-line EV route comparison."""

import argparse
import math
from pathlib import Path
from time import perf_counter

from .charging import CURVES
from .model import Request
from .report import render
from .roads import Network
from .search import Planner, frontier

START = (51.327, 12.285)
END = (51.35, 12.45)


def point(s):
    try:
        lat, lon = map(float, s.split(","))
        if math.isfinite(lat) and math.isfinite(lon):
            return lat, lon
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Use latitude,longitude")


def main():
    parser = argparse.ArgumentParser(
        description="Compare EV plans on the historical Leipzig demo map."
    )
    parser.add_argument("--from", type=point, dest="origin", default=START)
    parser.add_argument("--to", type=point, default=END)
    parser.add_argument("--battery", type=float, default=1.5, help="initial usable kWh")
    parser.add_argument(
        "--max-stops",
        type=int,
        help="maximum charging stops (default unlimited, 0 disables charging)",
    )
    parser.add_argument(
        "--capacity",
        type=float,
        default=60.0,
        help="usable pack capacity in kWh (default 60)",
    )
    parser.add_argument(
        "--curve",
        choices=CURVES,
        default="id4",
        help="DC charge profile, applied to the configured capacity",
    )
    parser.add_argument(
        "--charger-kw", type=float, default=50, help="DC station output in kW"
    )
    parser.add_argument("--vot", type=float, default=0.8, help="euros per minute")
    parser.add_argument(
        "--risk", choices=["neutral", "averse", "deadline"], default="neutral"
    )
    parser.add_argument("--deadline", type=float, help="minutes from departure")
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--reach", type=float, default=0.999)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=Path("artifacts/leipzig.html"))
    args = parser.parse_args()
    try:
        req = Request(
            args.battery,
            args.vot,
            args.risk,
            args.deadline,
            args.confidence,
            args.reach,
            args.seed,
            max_stops=args.max_stops,
            capacity=args.capacity,
            curve=args.curve,
            charger_kw=args.charger_kw,
        )
        net = Network()
        planner = Planner(net)
        tick = perf_counter()
        start, end = net.snap(args.origin), net.snap(args.to)
        baselines, results, _ = planner.run(start, end, req)
        choices = frontier(results)
        ms = 1000 * (perf_counter() - tick)
    except FileNotFoundError:
        parser.error("Build the Leipzig network with uv run python scripts/prepare.py")
    except ValueError as exc:
        parser.error(str(exc))
    print("Leipzig EV • Historical OSM • Synthetic priors, no live data")
    print(
        f"{len(results)} plans in {ms:.0f} ms (warm graph) | {req.battery:g} kWh | {req.curve} at ≤{req.charger_kw:g} kW | €{req.vot:.2f}/min | {req.mode}"
    )
    print(
        "Plan             min    p95    kWh   +kWh    cash    E[G]    score   on time   reach   status"
    )

    def show(name, r):
        prob = "—" if r.on_time is None else f"{r.on_time:.1%}"
        print(
            f"{name:<15} {r.minutes:5.1f} {r.p95:6.1f} {r.kwh:6.2f} {r.charge:6.2f} {r.euros:7.2f} {r.generalized:7.2f} {r.score:8.2f} {prob:>9} {r.reach:8.3%}  {r.status}"
        )

    for name, (result, _) in baselines.items():
        show(name, result)
    for i, result in enumerate(choices):
        show(f"{'ABC'[i]} • {result.plan.profile}", result)
    if not choices:
        print("No feasible plan found in this candidate set. No report written.")
        return 2
    for number, s in enumerate(choices[0].sessions, 1):
        lat, lon = net.coords[s.node]
        print(
            f"Stop {number} • {lat:.5f},{lon:.5f} • +{s.charge:.2f} kWh • {s.minutes:.1f} min"
        )
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(
        render(net, start, end, req, baselines, choices), encoding="utf-8"
    )
    print(
        f"Recommended A • {choices[0].drive:.1f} min driving + {choices[0].pause:.1f} min charging break • {args.output}"
    )
    return 0
