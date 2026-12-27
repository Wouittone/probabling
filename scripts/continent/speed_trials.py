"""Pair adaptive cruise trials with frozen outcomes and independent simulations."""

import argparse
import csv
import gzip
import io
import json
from collections import Counter
from pathlib import Path
from statistics import median

# A trial is evaluated with the exact settings of its original workload.
# We also keep an unrefined score from the same process, before trying speeds.
SUITES = {
    "named": "trips",
    "check": "holdout/trips",
    "urban": "low-soc/urban",
    "check-urban": "holdout/low-soc/urban",
    "grid": "grid",
    "long": "long",
}
SETTINGS = (
    "suite",
    "holdout",
    "pairs",
    "curves",
    "initial_soc",
    "samples",
    "seed",
    "departure_hour",
    "ac_kw",
    "ac_plug",
    "eco_kmh",
    "stations_ac_sha256",
    "power_factor",
    "consumption_factor",
    "energy_sigma",
    "stop_limit",
    "risk",
    "vot",
    "uses_terrain",
    "graph",
    "stations_sha256",
    "road_checks",
)
FIELDS = (
    "id",
    "curve",
    "status",
    "stops",
    "minimum_stops",
    "adaptive_legs",
    "speed_evaluations",
    "km",
    "minutes",
    "drive",
    "pause",
    "kwh",
    "charge",
    "p50",
    "p95",
    "euros",
    "penalty",
    "reach",
    "score",
    "original_score",
    "replay_on_time_at_p95",
    "replay_score_delta",
    "ms",
)


def records(path):
    if path.exists():
        with path.open() as f:
            return list(csv.DictReader(f))
    with gzip.open(str(path) + ".gz", "rt") as f:
        return list(csv.DictReader(f))


def index(rows):
    by_key = {(r["id"], r["curve"]): r for r in rows}
    if not rows or len(by_key) != len(rows):
        raise ValueError("Empty or duplicate speed trial")
    return by_key


def pair(base, trial):
    old, new = index(base), index(trial)
    if old.keys() != new.keys():
        raise ValueError("Unpaired speed trials")
    for key, row in new.items():
        initial = old[key]
        if initial["score"] != row.get("original_score", ""):
            raise ValueError(f"Original score changed on {key}")
        if initial["status"] == "ok" and (
            row["status"] != "ok" or float(row["score"]) > float(initial["score"])
        ):
            raise ValueError(f"Lost a feasible plan on {key}")
        yield initial, row


def compare(values):
    """Report the score comparison in euros, treating a cent or less as a tie."""
    return {
        "lower": sum(v > 0.01 for v in values),
        "tied": sum(abs(v) <= 0.01 for v in values),
        "higher": sum(v < -0.01 for v in values),
        "best_saving": round(max(values), 6) if values else None,
        "worst_saving": round(min(values), 6) if values else None,
    }


def summarize(base, trial):
    pairs = list(pair(base, trial))
    common = [(a, b) for a, b in pairs if a["status"] == b["status"] == "ok"]
    gain = [round(float(a["score"]) - float(b["score"]), 6) for a, b in common]
    repeat = [
        round(v + float(a["replay_score_delta"]) - float(b["replay_score_delta"]), 6)
        for v, (a, b) in zip(gain, common, strict=True)
    ]
    better = [(a, b) for v, (a, b) in zip(gain, common, strict=True) if v > 0.01]
    return {
        "requests": len(pairs),
        "statuses": dict(Counter(b["status"] for a, b in pairs)),
        "newly_feasible": sum(
            a["status"] != "ok" and b["status"] == "ok" for a, b in pairs
        ),
        "adaptive_winners": sum(
            int(b["adaptive_legs"]) > 0 for a, b in pairs if b["status"] == "ok"
        ),
        "change_in_stops": sum(a["stops"] != b["stops"] for a, b in common),
        "original_draws": compare(gain),
        "replay": compare(repeat),
        "median_saving_when_lower": {
            field: round(
                median([float(a[field]) - float(b[field]) for a, b in better]), 6
            )
            if better
            else None
            for field in ("minutes", "drive", "pause", "kwh", "euros", "score")
        },
    }


def compare_reference(rows, reference):
    """Compare with the independent road-aware solver for the same requests."""
    planner, other = index(rows), index(reference)
    if planner.keys() != other.keys():
        raise ValueError("Unpaired EV reference results")
    gaps, savings = [], []
    counts = Counter()
    for key, row in planner.items():
        ref = other[key]
        if row.get("original_score", "") != ref["planner_score"]:
            raise ValueError(f"Different control in EV reference on {key}")
        candidate, baseline = row["score"], ref["reference_score"]
        if candidate and baseline:
            savings.append(round(float(baseline) - float(candidate), 6))
            if float(baseline) > 0:
                gaps.append(100 * (float(candidate) / float(baseline) - 1))
        elif candidate:
            counts["planner_only"] += 1
        elif baseline:
            counts["reference_only"] += 1
        else:
            counts["neither"] += 1
    return {
        **compare(savings),
        "planner_only": counts["planner_only"],
        "reference_only": counts["reference_only"],
        "neither": counts["neither"],
        "max_gap_pct": round(max(gaps), 4) if gaps else None,
    }


def collect(baseline, runs, output, suites):
    contents = io.StringIO()
    writer = csv.DictWriter(
        contents, ("trial", *FIELDS), lineterminator="\n", extrasaction="ignore"
    )
    writer.writeheader()
    reports = {}
    for trial in suites:
        base = baseline / SUITES[trial]
        result = runs / trial / base.name
        meta = json.loads(base.with_suffix(".json").read_bytes())
        options = json.loads(result.with_suffix(".json").read_bytes())
        if (
            meta.get("adaptive_speed")
            or not options["adaptive_speed"]
            or any(
                item.get("station_links")
                or item.get("charge_step") is not None
                or item.get("via_minutes") is not None
                for item in (meta, options)
            )
            or meta.get("hvac_kw", 0) != options.get("hvac_kw", 0)
            or any(meta.get(k) != options.get(k) for k in SETTINGS)
        ):
            raise ValueError(f"Different parameters on {trial}")
        before = records(base.with_suffix(".csv"))
        after = records(result.with_suffix(".csv"))
        result_summary = summarize(before, after)
        if (
            result_summary["requests"] != options["requests"]
            or result_summary["statuses"] != options["statuses"]
        ):
            raise ValueError(f"Incomplete results on {trial}")
        reports[trial] = {
            "baseline": SUITES[trial],
            "landmark_nodes": options["landmark_nodes"],
            "ms_p50_p95_max_including_failures": options[
                "ms_p50_p95_max_including_failures"
            ],
            **result_summary,
        }
        if meta["suite"] in ("trips", "urban"):
            method = "one-stop" if meta["suite"] == "urban" else "battery-dijkstra"
            directory = baseline / "holdout" if meta["holdout"] else baseline
            reports[trial][method] = compare_reference(
                after, records(directory / (method + ".csv"))
            )
        writer.writerows({"trial": trial, **r} for r in after)
    output.mkdir(exist_ok=True, parents=True)
    (output / "adaptive.csv.gz").write_bytes(
        gzip.compress(contents.getvalue().encode(), mtime=0)
    )
    (output / "adaptive.json").write_text(
        json.dumps(reports, indent=2, allow_nan=False) + "\n"
    )
    return reports


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", type=Path, default=Path("benchmarks/north-america"))
    p.add_argument("--runs", type=Path, default=Path("artifacts/speeds"))
    p.add_argument("--output", type=Path, default=Path("artifacts/speeds"))
    p.add_argument("--suites", nargs="+", choices=SUITES, default=list(SUITES))
    args = p.parse_args()
    print(
        json.dumps(
            collect(args.baseline, args.runs, args.output, args.suites), indent=2
        )
    )
