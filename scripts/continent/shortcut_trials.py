"""Compare complete EV workloads with and without the optional shortcut index."""

import argparse
import json
from collections import Counter
from pathlib import Path

from speed_trials import SETTINGS, compare, index, records

PANELS = {
    "grid": ("grid", "reduced/grid"),
    "urban": ("urban", "reduced/urban"),
    "depleted": ("low-soc/urban", "depleted/urban"),
    "named": ("trips", "reduced/trips"),
    "long": ("long", "reduced/long"),
}


def evaluate(base, trial):
    """Report differences in both directions. Equal road optima can use different links."""
    old, new = index(base), index(trial)
    if old.keys() != new.keys():
        raise ValueError("Unpaired EV workloads")
    changes = Counter()
    references = Counter()
    gains = []
    replay = []
    for key, row in new.items():
        first = old[key]
        if any(
            first.get(k) != row.get(k)
            for k in ("region", "origin_snap_m", "destination_snap_m")
        ):
            raise ValueError(f"Different endpoints on {key}")
        if first["status"] != row["status"]:
            changes[first["status"] + "_to_" + row["status"]] += 1
        for field in (
            "road_km",
            "road_kwh",
            "road_minutes",
            "normal_score",
            "full_score",
            "fixed80_score",
        ):
            if first.get(field) != row.get(field):
                references[field] += 1
        if first["status"] != "ok" or row["status"] != "ok":
            continue
        saving = round(float(first["score"]) - float(row["score"]), 6)
        gains.append(saving)
        replay.append(
            round(
                saving
                + float(first["replay_score_delta"])
                - float(row["replay_score_delta"]),
                6,
            )
        )
        for name in ("stops", "minutes", "km", "score", "kwh", "euros"):
            if first[name] != row[name]:
                changes[name] += 1
    return {
        "requests": len(new),
        "both": len(gains),
        "statuses": dict(Counter(r["status"] for r in trial)),
        "differences": dict(changes),
        "reference_differences": dict(references),
        "original_draws": compare(gains),
        "replay": compare(replay),
    }


def panel(runs, published, name):
    previous, indexed = PANELS[name]
    a, b = published / previous, runs / indexed
    first, second = (json.loads(p.with_suffix(".json").read_bytes()) for p in (a, b))
    if (
        any(first.get(k) != second.get(k) for k in SETTINGS)
        or any(m.get("via_minutes") is not None for m in (first, second))
        or any(
            m.get(k)
            for m in (first, second)
            for k in ("adaptive_speed", "station_links", "charge_step", "hvac_kw")
        )
        or first.get("shortcuts")
        or not second["shortcuts"]["tables"]
    ):
        raise ValueError("Mismatched parameters for " + name)
    rows = records(b.with_suffix(".csv"))
    result = evaluate(records(a.with_suffix(".csv")), rows)
    checks = records(b.with_name(b.name + "-roads.csv"))
    old = records(a.with_name(a.name + "-roads.csv"))
    if (
        len(rows) != first["requests"]
        or len(rows) != second["requests"]
        or len(checks) != second["pairs"]
        or {r["id"]: r["road_check"] for r in checks}
        != {r["id"]: r["road_check"] for r in old}
        or Counter(r["road_check"] for r in checks) != second["road_checks"]
        or not all(r["used_shortcut"] == "True" for r in checks)
        or len(checks) != second["shortcuts"]["road_checks"]
        or sum(int(r["shortcut_queries"]) for r in rows)
        != second["shortcuts"]["planner_queries"]
    ):
        raise ValueError("Incomplete shortcut checks for " + name)
    return {
        **result,
        "road_checks": second["road_checks"],
        "planner_queries": second["shortcuts"]["planner_queries"],
        "road_settled": {
            method: sum(int(r[method + "_settled"]) for r in checks)
            for method in ("indexed", "dijkstra")
        },
        "ms_p50_p95_max_including_failures": second[
            "ms_p50_p95_max_including_failures"
        ],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=Path, default=Path("artifacts/shortcuts"))
    p.add_argument("--published", type=Path, default=Path("benchmarks/north-america"))
    p.add_argument("--panels", nargs="+", choices=PANELS, default=list(PANELS))
    args = p.parse_args()
    data = {k: panel(args.runs, args.published, k) for k in args.panels}
    out = args.runs / "paired.json"
    out.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(out)
