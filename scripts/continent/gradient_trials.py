"""Reproduce the expanded panel before optimizing any departure target."""

import csv
import json
from dataclasses import replace
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from benchmark import CURVES, Network, Planner, Trip, inputs

from probabling.continent.charge_gradient import Targets
from probabling.continent.driving import Driving
from probabling.continent.simulate import Simulation

ROOT = Path("benchmarks/north-america/taper")


def reproduce(graph):
    network = Network(
        graph, landmarks=graph / "landmarks", shortcuts=graph / "shortcuts"
    )
    planner = Planner(network)
    with (ROOT / "expanded/taper.csv").open() as f:
        baseline = list(csv.DictReader(f))
    cases = [
        (name, src, dst, curve)
        for name, _, src, dst in inputs(network, "taper")
        for curve in CURVES
    ]
    for (name, src, dst, curve), row in zip(cases, baseline, strict=True):
        req = Trip(
            conditions=None,
            curve=curve,
            adaptive_speed=True,
            station_links=True,
            charge_step=1,
            via_minutes=60,
        )
        start = perf_counter()
        out = planner.plan(src, dst, req)
        ms = 1000 * (perf_counter() - start)
        best = out.alternatives[0] if out.alternatives else None
        if (row["id"], row["curve"], row["status"], row["score"]) != (
            name,
            curve,
            out.status,
            str(round(best["score"], 6)) if best else "",
        ):
            raise ValueError(
                f"Cannot reproduce {name} {curve} {out.status} {row['score']}"
            )
        yield (
            network,
            {"id": name, "curve": curve, "status": out.status, "planning_ms": ms},
            out.request,
            best,
        )


def trial(network, row, req, best):
    if best is None:
        return row
    row.update(stops=best["stops"], score=best["score"], pause=best["pause"])
    if len(best.legs) < 3:
        return row
    start = perf_counter()
    problem = Targets(req, best)
    levels = problem.solve()
    row["gradient_ms"] = 1000 * (perf_counter() - start)
    row["baseline_targets"] = json.dumps(problem.initial.tolist())
    row["replay"] = Simulation(network, Driving(replace(req, seed=17819))).run(
        best.legs
    )["score"]
    for label in ("continuous", "rounded"):
        legs = problem.proposal(levels, rounded=label == "rounded")
        ev = Simulation(network, Driving(req)).run(legs)
        row[label + "_targets"] = json.dumps([leg.target for leg in legs])
        row[label + "_status"] = ev["status"]
        row[label + "_score"] = ev["score"]
        row[label + "_pause"] = ev["pause"]
        row[label + "_reach"] = ev["reach"]
        chosen = (
            legs if ev["status"] == "ok" and ev["score"] < best["score"] else best.legs
        )
        replay = Simulation(network, Driving(replace(req, seed=17819))).run(chosen)
        row[label + "_selected_replay"] = replay["score"]
    return row


def summarize(rows):
    eligible = [r for r in rows if r.get("gradient_ms")]

    def stats(values):
        return {
            "lower": sum(v < -0.01 for v in values),
            "higher": sum(v > 0.01 for v in values),
            "tied": sum(abs(v) <= 0.01 for v in values),
            "mean_delta": mean(values),
            "min_delta": min(values),
            "max_delta": max(values),
        }

    result = {
        "requests": len(rows),
        "failed": sum(r["status"] != "ok" for r in rows),
        "eligible": len(eligible),
        "fewer_than_two": len(rows)
        - len(eligible)
        - sum(r["status"] != "ok" for r in rows),
        "median_gradient_ms": median(float(r["gradient_ms"]) for r in eligible),
        "median_planning_ms": median(float(r["planning_ms"]) for r in eligible),
    }
    for label in ("continuous", "rounded"):
        valid = [r for r in eligible if r[label + "_status"] == "ok"]
        result[label] = {
            "failed": len(eligible) - len(valid),
            "raw": stats(
                [float(r[label + "_score"]) - float(r["score"]) for r in valid]
            ),
            "selected_replay": stats(
                [
                    float(r[label + "_selected_replay"]) - float(r["replay"])
                    for r in eligible
                ]
            ),
            "mean_pause_delta": mean(
                float(r[label + "_pause"]) - float(r["pause"]) for r in valid
            ),
        }
    result["continuous_minus_rounded"] = stats(
        [
            float(r["continuous_score"]) - float(r["rounded_score"])
            for r in eligible
            if r["continuous_status"] == r["rounded_status"] == "ok"
        ]
    )
    return result


def publish(rows):
    with (ROOT / "gradient.csv").open("w") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for r in rows for k in r))
        )
        writer.writeheader()
        writer.writerows(rows)
    (ROOT / "gradient.json").write_text(
        json.dumps(summarize(rows), indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    publish([trial(*args) for args in reproduce(Path("data/processed/america"))])
