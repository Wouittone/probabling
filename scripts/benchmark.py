"""Small fixed workload. Re-evaluate the selected routes on fresh draws."""

from time import perf_counter

import numpy as np

from probabling.cli import END, START
from probabling.model import Request, Scenarios
from probabling.roads import Network
from probabling.search import Planner, frontier

TRIPS = [
    ("west-east", START, END, (1.5, 2.95, 5)),
    ("east-west", END, START, (1.8, 2.9, 5)),
    ("north-south", (51.381, 12.37), (51.302, 12.39), (1.4, 2, 5)),
    ("south-east", (51.312, 12.31), (51.365, 12.445), (1.6, 2.5, 5)),
]


def main():
    net = Network()
    planner = Planner(net)
    times = []
    holdout = Scenarios(2027, 16384)
    wins = ties = losses = rescued = misses = 0
    print(
        "Trip          kWh     ms   Dijkstra       A*      Eco      Via     Ours    Δ €"
    )
    for name, start, end, levels in TRIPS:
        for battery in levels:
            req = Request(battery=battery)
            tick = perf_counter()
            base, results, _ = planner.run(net.snap(start), net.snap(end), req)
            best = frontier(results)
            ms = 1000 * (perf_counter() - tick)
            times.append(ms)

            def score(r, req=req):
                if not r or r.status != "ok":
                    return float("inf")
                return holdout.evaluate(net, r.plan, req).generalized

            scores = [score(r) for r, _ in base.values()]
            ours = score(best[0] if best else None)
            diff = ours - min(scores)
            if np.isfinite(ours):
                if not np.isfinite(min(scores)):
                    rescued += 1
                elif abs(diff) < 0.005:
                    ties += 1
                elif diff < 0:
                    wins += 1
                else:
                    losses += 1
            else:
                misses += 1
            row = " ".join(
                f"{x:8.2f}" if np.isfinite(x) else "       —"
                for x in [*scores, ours, diff]
            )
            print(f"{name:12} {battery:4.2f} {ms:6.0f}   {row}", flush=True)
    print(
        f"vs best feasible baseline (within half a cent = tie): {wins} wins, {ties} ties, {losses} losses, {rescued} only ours feasible, {misses} no plan"
    )
    print(
        f"Warm graph: p50 {np.median(times):.0f} ms, p95 {np.percentile(times, 95):.0f} ms"
    )


if __name__ == "__main__":
    main()
