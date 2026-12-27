"""Pair charging sequence searches with their controls and EV references."""

import argparse
import json
from pathlib import Path

import numpy as np
from speed_trials import SETTINGS, compare_reference, index, records, summarize

# The first three panels compare direct charger connections. The multi-leg
# panel keeps those connections on both sides and varies charge targets.
LINK_PANELS = {
    "intercity": ("intercity", "control", "links"),
    "named": ("trips", "named", "variant"),
    "prior": ("trips", "prior", "followup"),
}
PANELS = {**LINK_PANELS, "multileg": ("multileg", "control", "joint")}


def read_meta(stem):
    return json.loads(stem.with_suffix(".json").read_bytes())


def paired(control, variant, ref, original, *, joint=False):
    """Check that the two sets of draws refer to the same original plans."""
    baseline = index(original)
    method = "grid" if joint else "links"
    previous = method + "_original_score"
    for a, b in zip(control, variant, strict=True):
        if (a["id"], a["curve"]) != (b["id"], b["curve"]):
            raise ValueError("Charging trial order changed")
        if a["original_score"] != b["original_score"]:
            raise ValueError("Score before adaptive speed changed")
        if joint and any(a[k] != b[k] for k in a if k.startswith("links_")):
            raise ValueError("Station proposals changed before the charge grid")
        if a["status"] == "ok" and not b[previous]:
            raise ValueError("Missing pre-search score")
    info = summarize(control, [dict(r, original_score=r[previous]) for r in variant])

    def versus(rows):
        # The reference's planner_score is the control at the time it was
        # run. For previously published references, that is the original
        # unindexed planner without per-link speed refinement.
        return compare_reference(
            [
                dict(r, original_score=baseline[r["id"], r["curve"]]["score"])
                for r in rows
            ],
            ref,
        )

    def latency(rows):
        return (
            np.percentile([float(r["ms"]) for r in rows], [50, 95, 100])
            .round(3)
            .tolist()
        )

    count, feature = (
        ("requests_with_grid_seeds", "grid_seeds")
        if joint
        else ("requests_with_direct_legs", "links_direct_legs")
    )
    return {
        **info,
        count: sum(int(r[feature] or 0) > 0 for r in variant),
        "extra_evaluations": sum(
            int(r[method + "_extra_evaluations"] or 0) for r in variant
        ),
        "control_ms_p50_p95_max": latency(control),
        method + "_ms_p50_p95_max": latency(variant),
        "control_vs_battery_dijkstra": versus(control),
        method + "_vs_battery_dijkstra": versus(variant),
    }


def panel(runs, published, name):
    suite, before, after = PANELS[name]
    a, b = runs / before / suite, runs / after / suite
    meta, test = read_meta(a), read_meta(b)
    joint = name == "multileg"
    if name in ("intercity", "multileg"):
        ref = runs / f"reference/{name}-battery-dijkstra"
        original = a
    else:
        directory = published / "holdout" if name == "prior" else published
        original, ref = directory / suite, directory / "battery-dijkstra"
    source, comparison = read_meta(original), read_meta(ref)
    if (
        any(
            meta.get(k) != test.get(k) or meta.get(k) != source.get(k) for k in SETTINGS
        )
        or bool(meta.get("station_links")) != joint
        or meta.get("charge_step") is not None
        or test.get("charge_step") != (1 if joint else None)
        or any(data.get("hvac_kw", 0) for data in (meta, test, source, comparison))
        or not test["station_links"]
        or not meta["adaptive_speed"]
        or not test["adaptive_speed"]
        or not meta["shortcuts"]["tables"]
        or any(
            meta["shortcuts"][k] != test["shortcuts"][k]
            for k in ("tables", "degree", "vertices", "heads")
        )
        or meta["landmark_nodes"] != test["landmark_nodes"]
        or meta["suite"] != suite
        or meta["holdout"] != (name == "prior")
        or any(meta[k] != comparison[k] for k in SETTINGS if k in comparison)
    ):
        raise ValueError(f"Unmatched configuration for {name}")
    rows = [records(stem.with_suffix(".csv")) for stem in (a, b, ref, original)]
    if not all(len(group) == meta["requests"] == test["requests"] for group in rows):
        raise ValueError("Incomplete panel")
    return paired(*rows, joint=joint)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=Path, default=Path("artifacts/sequences"))
    p.add_argument("--published", type=Path, default=Path("benchmarks/north-america"))
    p.add_argument("--panels", nargs="+", choices=PANELS, default=list(LINK_PANELS))
    p.add_argument("--out", type=Path, default=Path("artifacts/sequences/paired.json"))
    args = p.parse_args()
    summary = {k: panel(args.runs, args.published, k) for k in args.panels}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(summary, indent=2, allow_nan=False)
    args.out.write_text(data + "\n")
    print(data)
