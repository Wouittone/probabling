"""Generate an offline, interactive geographical overview of the grid benchmark."""

import argparse
import csv
import gzip
import json
import math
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


def charging(folder, summary, cells):
    """Keep junction-only cells separate from the sampled journey grid."""
    path = folder / "charger-access.json"
    if not path.exists():
        return None
    meta = json.loads(path.read_text())
    base = _access(folder, meta, summary, cells)
    heating = folder / "heating" / path.name
    if not heating.exists():
        return base
    warm = json.loads(heating.read_text())
    kw = warm.get("hvac_kw", 0)
    if not base["hvac_kw"] < kw < math.inf or any(
        meta.get(k) != warm.get(k)
        for k in (meta.keys() | warm.keys()) - {"profiles", "hvac_kw"}
    ):
        raise ValueError(
            "Heating comparison requires matching inputs except cabin load"
        )
    other = _access(heating.parent, warm, summary, cells)
    if other["cells"].keys() != base["cells"].keys():
        raise ValueError("Heating comparison requires the same cells")
    for key, records in other["cells"].items():
        for curve, values in records.items():
            for mode, counts in values.items():
                control = base["cells"][key][curve][mode]
                for field, i in base["fields"].items():
                    if field in {"junctions", "arcs", "dm", "connected"}:
                        if counts[i] != control[i]:
                            raise ValueError(f"Heating changed connectivity in {key}")
                    elif not 0 <= counts[i] <= control[i]:
                        raise ValueError(f"Invalid heating coverage in {key}")
    base["heating"] = other
    return base


def _access(folder, meta, summary, cells):
    if (
        meta["graph"] != summary["graph"]
        or meta["stations_sha256"] != summary["stations_sha256"]
        or meta["terrain"] != summary["uses_terrain"]
    ):
        raise ValueError("Charger survey and journey grid use different inputs")
    fields = [
        "junctions",
        "reach_3",
        "reach_20",
        "reach_80",
        "reach_100",
        "reach_80_deviation",
        "connected",
        "arcs",
        "full_arcs",
        "deviation_arcs",
        "dm",
        "full_dm",
        "deviation_dm",
    ]
    modes = ("normal", "range")
    curves = summary["curves"]
    results = {}
    totals = {(curve, mode): [0] * len(fields) for curve in curves for mode in modes}
    for row in read(folder, "charger-access.csv"):
        key, curve, mode = row["id"], row["curve"], row["mode"]
        if (curve, mode) not in totals:
            raise ValueError("Unknown vehicle or mode in charger survey")
        entry = results.setdefault(key, {}).setdefault(curve, {})
        if mode in entry:
            raise ValueError(f"Duplicate charger survey in {key}")
        values = [int(row[name]) for name in fields]
        entry[mode] = values
        total = totals[curve, mode]
        for i, count in enumerate(values):
            total[i] += count
    for key, records in results.items():
        if set(records) != set(curves) or any(
            set(r) != set(modes) for r in records.values()
        ):
            raise ValueError(f"Incomplete charger survey in {key}")
    if not cells.keys() <= results.keys():
        raise ValueError("Charger survey is missing grid cells")
    for (curve, mode), counts in totals.items():
        expected = meta["profiles"][curve][mode]
        if counts != [expected[name] for name in fields]:
            raise ValueError("Charger survey totals disagree with the summary")
    return {
        "fields": {name: i for i, name in enumerate(fields)},
        "cells": results,
        "confidence": meta["confidence"],
        "deviation_km": meta["deviation_km"],
        "hvac_kw": meta.get("hvac_kw", 0),
    }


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
        "charging": charging(folder, summary, cells),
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
