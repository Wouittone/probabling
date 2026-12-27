"""Pair named EV outcomes across terrain, time, risk, power and demand changes."""

import argparse
import csv
import gzip
import io
import json
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path

CASES = {
    "default": ([], {}),
    "flat": (["--flat"], {"uses_terrain": False}),
    "cold": (["--power-factor", "0.62"], {"power_factor": 0.62}),
    "peak": (["--hour", "17"], {"departure_hour": 17}),
    "averse": (["--risk", "averse"], {"risk": "averse"}),
    "higher-demand": (
        ["--consumption-factor", "1.2", "--energy-sigma", "0.12"],
        {"consumption_factor": 1.2, "energy_sigma": 0.12},
    ),
}
FIELDS = [
    "id",
    "curve",
    "status",
    "km",
    "minutes",
    "p95",
    "drive",
    "pause",
    "kwh",
    "stops",
    "euros",
    "generalized",
    "penalty",
    "score",
    "reach",
]
SETTINGS = {
    "suite": "trips",
    "departure_hour": 12,
    "uses_terrain": True,
    "power_factor": 1,
    "consumption_factor": 1,
    "energy_sigma": 0.08,
    "risk": "neutral",
    "vot": 0.8,
    "stop_limit": None,
}


def directory(root, case):
    return root if case == "default" else root / case


def collect(root):
    metadata = {}
    all_rows = {}
    for case, (_, changes) in CASES.items():
        path = directory(root, case)
        info = json.loads((path / "trips.json").read_bytes())
        if case == "default":
            metadata = {
                k: info[k]
                for k in (
                    "graph",
                    "stations_sha256",
                    "pairs",
                    "curves",
                    "seed",
                    "samples",
                    "landmark_nodes",
                )
            }
        expected = {**metadata, **SETTINGS, **changes}
        if (
            info.get("hvac_kw", 0)
            or info.get("adaptive_speed")
            or info.get("station_links")
            or any(
                info.get(k) is not None
                for k in ("ac_kw", "ac_plug", "eco_kmh", "charge_step", "via_minutes")
            )
            or any(info[k] != value for k, value in expected.items())
        ):
            raise ValueError(f"{case} settings disagree with the experiment")
        with (path / "trips.csv").open() as file:
            rows = list(csv.DictReader(file))
        index = {(r["id"], r["curve"]): r for r in rows}
        if (
            len(index) != len(rows)
            or len(index) != info["pairs"] * len(info["curves"])
            or Counter(r["status"] for r in rows) != info["statuses"]
            or (all_rows and index.keys() != all_rows["default"].keys())
        ):
            raise ValueError(f"{case} contains inconsistent or missing requests")
        all_rows[case] = index
    return metadata, all_rows


def contrast(base, trial):
    if base.keys() != trial.keys():
        raise ValueError("Unpaired requests")
    paired = [
        (base[k], trial[k])
        for k in base
        if base[k]["status"] == trial[k]["status"] == "ok"
    ]
    charged = [(a, b) for a, b in paired if int(a["stops"]) > 0]

    def median(values):
        return round(statistics.median(values), 4) if values else None

    def deltas(pairs):
        return {
            "count": len(pairs),
            "stop_count_changed": sum(
                int(a["stops"]) != int(b["stops"]) for a, b in pairs
            ),
            "median_kwh_change_pct": median(
                [
                    100 * (float(b["kwh"]) / float(a["kwh"]) - 1)
                    for a, b in pairs
                    if float(a["kwh"]) > 0
                ]
            ),
            "median_change": {
                key: median([float(b[key]) - float(a[key]) for a, b in pairs])
                for key in ("minutes", "p95", "pause", "euros", "generalized")
            },
        }

    return {
        "statuses": dict(Counter(r["status"] for r in trial.values())),
        "with_charging": sum(
            r["status"] == "ok" and int(r["stops"]) > 0 for r in trial.values()
        ),
        "lost": [
            "/".join(k)
            for k in base
            if base[k]["status"] == "ok" and trial[k]["status"] != "ok"
        ],
        "gained": [
            "/".join(k)
            for k in base
            if base[k]["status"] != "ok" and trial[k]["status"] == "ok"
        ],
        "paired": deltas(paired),
        "paired_with_default_charging": deltas(charged),
    }


def publish(root, output):
    metadata, rows = collect(root)
    raw = io.StringIO()
    writer = csv.DictWriter(
        raw, ["case", *FIELDS], lineterminator="\n", extrasaction="ignore"
    )
    writer.writeheader()
    report = {**metadata, "defaults": SETTINGS, "experiments": {}}
    for case, index in rows.items():
        writer.writerows({"case": case, **r} for r in index.values())
        report["experiments"][case] = {
            "changes": CASES[case][1],
            **contrast(rows["default"], index),
        }
    output.mkdir(parents=True, exist_ok=True)
    (output / "sensitivity.csv.gz").write_bytes(
        gzip.compress(raw.getvalue().encode(), mtime=0)
    )
    (output / "sensitivity.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--landmarks", type=Path)
    p.add_argument("--runs", type=Path, default=Path("artifacts/sensitivity"))
    p.add_argument("--output", type=Path, default=Path("artifacts/sensitivity"))
    p.add_argument("--collect-only", action="store_true")
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    if not args.collect_only:
        for case, (options, _) in CASES.items():
            command = [
                sys.executable,
                Path(__file__).with_name("benchmark.py"),
                "trips",
                "--graph",
                args.graph,
                "--output",
                directory(args.runs, case),
                *options,
            ]
            if args.landmarks:
                command.extend(["--landmarks", args.landmarks])
            if case != "default":
                command.append("--skip-road-check")
            if args.resume:
                command.append("--resume")
            subprocess.run(command, check=True)
    publish(args.runs, args.output)
