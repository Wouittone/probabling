"""Generate an offline, interactive geographical overview of the grid benchmark."""

import argparse
import csv
import gzip
import json
from pathlib import Path

from probabling.charging import CURVES
from probabling.continent.geography import context


def read(folder, name):
    path = folder / name
    if path.exists():
        with path.open() as stream:
            return list(csv.DictReader(stream))
    with gzip.open(path.with_suffix(".csv.gz"), "rt") as stream:
        return list(csv.DictReader(stream))


def metrics(row):
    def number(key):
        return round(float(row[key]), 2) if row.get(key) else None

    return [
        row["status"],
        number("km"),
        number("minutes"),
        number("score"),
        number("stops"),
        number("ms"),
        row.get("range_status"),
        number("minimum_stops"),
    ]


def collect(folder):
    summary = json.loads((folder / "grid.json").read_text())
    curves = summary["curves"]
    roads = {r["id"]: r["road_check"] for r in read(folder, "grid-roads.csv")}
    cells = {}
    for row in read(folder, "grid.csv"):
        key = row["id"]
        lat, lon = map(int, key.split("/"))
        entry = cells.setdefault(key, [lat, lon, row["region"], roads[key], {}])
        if row["curve"] in entry[-1]:
            raise ValueError(f"Duplicate vehicle in {key}")
        entry[-1][row["curve"]] = metrics(row)
    if (
        len(cells) != len(roads)
        or len(cells) != summary["pairs"]
        or sum(len(c[-1]) for c in cells.values()) != summary["requests"]
        or any(set(c[-1]) != set(curves) for c in cells.values())
    ):
        raise ValueError("Incomplete grid results")
    limits = {}
    if (folder / "limit-cells.csv").exists() or (
        folder / "limit-cells.csv.gz"
    ).exists():
        for row in read(folder, "limit-cells.csv"):
            train, test, unknown = (int(row[k]) for k in ("train", "test", "unknown"))
            if train + test + unknown != int(row["arcs"]):
                raise ValueError(f"Incorrect speed counts for {row['id']}")
            limits[row["id"]] = [
                train,
                test,
                unknown,
                round(float(row["capped_mae_kmh"]), 1) if test else None,
                round(float(row["capped_above_limit_rate"]) * 100, 1) if test else None,
            ]
        if not limits.keys() <= cells.keys():
            raise ValueError("Missing tests for calibrated road cells")
    graph = summary.get("graph", {})
    return {
        "cells": list(cells.values()),
        "limits": limits,
        "curves": {c: CURVES[c].name for c in curves},
        "samples": summary["samples"],
        "arcs": graph.get("arcs"),
        "terrain": summary.get("uses_terrain", False),
    }


def render(folder, out):
    payload = collect(folder)
    layers = context((-180, 0, -5, 85))
    if "land" not in layers:
        raise FileNotFoundError("Run scripts/continent/geography.py first")
    payload["map"] = {name: layers[name] for name in ("land", "lakes", "borders")}
    # Place names help orient the reader even when browsing from a phone.
    payload["cities"] = [
        [round(x, 3), round(y, 3), name] for x, y, name in layers["cities"] if x < -50
    ]
    text = json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    html = Path(__file__).with_suffix(".html").read_text()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html.replace("__RESULTS__", text.replace("<", "\\u003c")))
    print(out, len(payload["cells"]), "cells")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--out", type=Path, default=Path("artifacts/coverage.html"))
    args = p.parse_args()
    render(args.directory, args.out)
