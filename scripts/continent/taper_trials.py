"""Recompute the curve-shortlist comparisons from the two published panels."""

import argparse
import json
from pathlib import Path

from speed_trials import SETTINGS, compare_reference, index, records, summarize


def compare(directory, panel):
    if panel == "taper":
        root = directory / "taper"
        initial = root / "control"
        base = initial
    elif panel == "via":
        root = directory / "via"
        initial = root / "wide"
        base = root / "control"
    else:
        raise ValueError("Unknown curve comparison panel")
    final = directory / "taper" / "expanded"
    reference = root / "reference" / (panel + "-battery-dijkstra")
    configs = [
        json.loads((path / (panel + ".json")).read_bytes())
        for path in (initial, final, base)
    ]
    ref = json.loads(reference.with_suffix(".json").read_bytes())
    for key in (*SETTINGS, "landmark_nodes", "hvac_kw"):
        value = configs[0].get(key)
        if any(c.get(key) != value for c in configs) or (
            key in ref and ref[key] != value
        ):
            raise ValueError("Mismatched inputs for " + key)
    for c in configs[:2]:
        if not (
            c["adaptive_speed"]
            and c["station_links"]
            and c["charge_step"] == 1
            and c["via_minutes"] == 60
        ):
            raise ValueError("Expected the same expanded planner settings")
    before, after, baseline = [
        records(path / (panel + ".csv")) for path in (initial, final, base)
    ]
    reference_rows = records(reference.with_suffix(".csv"))
    if not all(
        len(group) == configs[0]["requests"]
        for group in (before, after, baseline, reference_rows)
    ):
        raise ValueError("Incomplete panel")
    added = []
    for a, b in zip(before, after, strict=True):
        if (a["id"], a["curve"]) != (b["id"], b["curve"]):
            raise ValueError("Different case order")
        for key in (
            "via_eligible",
            "via_original_score",
            "road_km",
            "road_kwh",
            "direct_status",
        ):
            if a[key] != b[key]:
                raise ValueError("Changed road or upstream comparison for " + a["id"])
        widened = int(b["via_sites"] or 0) - int(a["via_sites"] or 0)
        if widened < 0 or int(b["via_sites"] or 0) > int(b["via_eligible"] or 0):
            raise ValueError("Invalid curve shortlist")
        if widened:
            if a["via_sites"] != b["via_initial_sites"]:
                raise ValueError("Changed primary shortlist")
            initial_score = b["via_initial_score"]
        else:
            initial_score = b["score"]
        b["original_score"] = initial_score
        added.append(widened)
    matched = index(baseline)

    def versus(rows):
        return compare_reference(
            [
                dict(r, original_score=matched[r["id"], r["curve"]]["score"])
                for r in rows
            ],
            reference_rows,
        )

    return {
        **summarize(before, after),
        "requests_with_extra_sites": sum(n > 0 for n in added),
        "extra_sites": sum(added),
        "control_vs_battery_dijkstra": versus(before),
        "expanded_vs_battery_dijkstra": versus(after),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("benchmarks/north-america"))
    args = parser.parse_args()
    print(
        json.dumps(
            {key: compare(args.root, key) for key in ("taper", "via")},
            indent=2,
            allow_nan=False,
        )
    )
