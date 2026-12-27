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


def powertrains(folder, summary, cells):
    """Compare two sets of model predictions on matching directed roads."""
    root = folder / "routee"
    if not (root / "energy.json").exists():
        return None
    meta = json.loads((root / "energy.json").read_bytes())
    if (
        meta["graph"] != summary["graph"]
        or meta["terrain"] != summary["uses_terrain"]
        or set(meta["profiles"]) != {"leaf", "model3"}
    ):
        raise ValueError("Energy comparison uses different inputs")

    def rates(row):
        dm = float(row["dm"])
        if not dm > 0:
            raise ValueError("Missing road distance in energy comparison")
        values = {"km": dm / 10000}
        for mode in ("normal", "eco"):
            values[mode] = {
                name: round(10_000_000 * float(row[f"{mode}_{name}_kwh"]) / dm, 4)
                for name in ("planner", "routee", "absolute")
            }
            values[mode]["above"] = round(float(row[mode + "_above_dm"]) / dm, 8)
        return values

    results = {key: {} for key in cells}
    profiles = meta["profiles"]
    totals = {name: {} for name in profiles}
    for row in read(root, "energy.csv"):
        key, name = row.pop("id"), row.pop("curve")
        if name not in profiles or key not in results or name in results[key]:
            raise ValueError("Unexpected cell or profile in energy comparison")
        results[key][name] = rates(row)
        for field, value in row.items():
            totals[name][field] = totals[name].get(field, 0) + float(value)
    if any(
        row.keys() != profiles.keys() or row["leaf"]["km"] != row["model3"]["km"]
        for row in results.values()
    ):
        raise ValueError("Incomplete geographical energy comparison")
    for name, profile in profiles.items():
        if any(
            not math.isclose(totals[name][k], value, rel_tol=1e-12, abs_tol=0.00005)
            for k, value in profile["all"].items()
        ):
            raise ValueError("Energy totals disagree with the summary")
    return {
        "cells": results,
        "all": {k: rates(v["all"]) for k, v in profiles.items()},
        "reach": meta["reach"],
        "hour": meta["hour"],
    }


def charging(folder, summary, cells):
    """Keep junction-only cells separate from the sampled journey grid."""
    if not (folder / "charger-access.json").exists():
        return None
    metadata = {}
    layers = {}
    for label in ("", "heating", "ac", "ac-heating"):
        path = folder / label / "charger-access.json"
        if path.exists():
            metadata[label] = json.loads(path.read_text())
            layers[label] = _access(path.parent, metadata[label], summary, cells)

    def verify(left, right, *, heat=False):
        if right not in layers:
            return
        if left not in layers:
            raise ValueError(f"{right} requires a matching {left} comparison")
        first, second = metadata[left], metadata[right]
        if heat:
            changes = {"profiles", "hvac_kw"}
            valid = first.get("hvac_kw", 0) < second.get("hvac_kw", 0) < math.inf
            label = "Heating"
        else:
            changes = {"profiles", "ac_kw", "ac_connectors", "stations_ac_sha256"}
            plugs = second.get("ac_connectors", {})
            valid = (
                first.get("ac_kw") is None
                and 0 < second.get("ac_kw", 0) <= 19.2
                and second.get("stations_ac_sha256")
                and set(plugs) == set(summary["curves"])
                and set(plugs.values()) <= {"j1772", "nacs-ac"}
            )
            label = "Level 2"
        if not valid or any(
            first.get(k) != second.get(k)
            for k in (first.keys() | second.keys()) - changes
        ):
            raise ValueError(f"{label} comparison requires matching inputs")
        # Heating may only lower counts. Additional charging sites may
        # only raise counts, including the reachable connected components.
        small, large = (right, left) if heat else (left, right)
        _compare_cells(layers[small], layers[large], label, same_sites=heat)

    verify("", "heating", heat=True)
    verify("", "ac")
    verify("ac", "ac-heating", heat=True)
    verify("heating", "ac-heating")
    if "ac-heating" in layers:
        layers["ac"]["heating"] = layers["ac-heating"]
    for key in ("ac", "heating"):
        if key in layers:
            layers[""][key] = layers[key]
    return layers[""]


def _compare_cells(small, large, label, *, same_sites):
    if small["cells"].keys() != large["cells"].keys():
        raise ValueError(f"{label} comparison requires the same cells")
    fixed = {"junctions", "arcs", "dm"}
    if same_sites:
        fixed.add("connected")
    for key, records in small["cells"].items():
        for curve, values in records.items():
            for mode, counts in values.items():
                upper = large["cells"][key][curve][mode]
                for field, i in small["fields"].items():
                    if field in fixed and counts[i] != upper[i]:
                        raise ValueError(f"{label} changed connectivity in {key}")
                    if counts[i] > upper[i]:
                        raise ValueError(f"Invalid {label} coverage in {key}")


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
        if min(values) < 0:
            raise ValueError(f"Negative coverage in {key}")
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
        "ac_kw": meta.get("ac_kw"),
        "ac_connectors": meta.get("ac_connectors"),
    }


def depleted_trips(folder, summary, cells):
    """Attach the same road pairs at lower starting charge, aligned by cell ID."""
    root = folder / "depleted"
    if not root.exists():
        return None
    ac = json.loads((folder / "ac/charger-access.json").read_text())
    result = {}
    for label, kw in (("dc", None), ("ac", 6.6)):
        base = root / label
        meta = json.loads((base / "grid.json").read_text())
        common = (
            "graph",
            "curves",
            "stations_sha256",
            "samples",
            "seed",
            "departure_hour",
            "energy_sigma",
            "stop_limit",
            "vot",
            "risk",
            "uses_terrain",
            "power_factor",
            "consumption_factor",
            "pairs",
            "requests",
        )
        if (
            any(meta[k] != summary[k] for k in common)
            or summary["initial_soc"] != 0.8
            or summary.get("ac_kw") is not None
            or meta["initial_soc"] != 0.2
            or meta["ac_kw"] != kw
            or meta["stations_ac_sha256"] != (ac["stations_ac_sha256"] if kw else None)
            or any(meta.get(k) for k in ("adaptive_speed", "station_links", "hvac_kw"))
            or any(
                meta.get(k) is not None
                for k in ("via_minutes", "charge_step", "eco_kmh", "ac_plug")
            )
        ):
            raise ValueError("Different settings for the depleted trip comparison")
        layer = result[label] = {}
        for row in read(base, "grid.csv"):
            key, car = row["id"], row["curve"]
            if key not in cells or cells[key][2] != row["region"]:
                raise ValueError("Mismatched trip cell")
            group = layer.setdefault(key, {})
            if car in group:
                raise ValueError("Duplicate depleted trip")
            count = int(row.get("ac_stops") or 0)
            if not 0 <= count <= int(row["stops"] or 0) or (count and kw is None):
                raise ValueError("Invalid Level 2 visit count")
            group[car] = [*metrics(row), count]
        if layer.keys() != cells.keys() or any(
            set(r) != set(summary["curves"]) for r in layer.values()
        ):
            raise ValueError("Incomplete depleted trip comparison")
    return result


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
        "depleted": depleted_trips(folder, summary, cells),
        "limits": limits,
        "charging": charging(folder, summary, cells),
        "energy": powertrains(folder, summary, cells),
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
