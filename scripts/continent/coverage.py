"""Generate an offline, interactive geographical overview of the grid benchmark."""

import argparse
import csv
import gzip
import json
from pathlib import Path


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


def collect(folder, names=None):
    summary = json.loads((folder / "grid.json").read_text())
    curves = summary["curves"]
    if names is None:
        from probabling.charging import CURVES

        names = {key: CURVES[key].name for key in curves}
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
        "curves": {c: names[c] for c in curves},
        "samples": summary["samples"],
        "arcs": graph.get("arcs"),
        "terrain": summary.get("uses_terrain", False),
    }


def background():
    """Public-domain Natural Earth context and vehicle labels for offline use."""
    from probabling.charging import CURVES
    from probabling.continent.geography import context

    layers = context((-180, 0, -5, 85))
    if "land" not in layers:
        raise FileNotFoundError("Run scripts/continent/geography.py first")
    payload = {"curves": {name: curve.name for name, curve in CURVES.items()}}
    payload["map"] = {name: layers[name] for name in ("land", "lakes", "borders")}
    # Place names help orient the reader even when browsing from a phone.
    payload["cities"] = [
        [round(x, 3), round(y, 3), name] for x, y, name in layers["cities"] if x < -50
    ]
    return payload


def render(folder, out, *, refresh=False):
    cache = folder / "background.json.gz"
    if refresh or not cache.exists():
        backdrop = background()
        if refresh:
            compact = json.dumps(backdrop, ensure_ascii=False, separators=(",", ":"))
            cache.write_bytes(gzip.compress(compact.encode(), mtime=0))
    else:
        with gzip.open(cache, "rt", encoding="utf-8") as file:
            backdrop = json.load(file)
    payload = collect(folder, backdrop["curves"])
    for key in ("map", "cities"):
        payload[key] = backdrop[key]
    text = json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    html = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        html.replace("__RESULTS__", text.replace("<", "\\u003c")), encoding="utf-8"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--out", type=Path, default=Path("artifacts/coverage.html"))
    p.add_argument(
        "--refresh-background",
        action="store_true",
        help="save fresh map context and vehicle labels in the input directory",
    )
    args = p.parse_args()
    render(args.directory, args.out, refresh=args.refresh_background)
    print(args.out)
