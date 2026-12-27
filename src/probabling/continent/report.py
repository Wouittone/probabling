"""Portable offline EV journey report. Inputs stay on this machine."""

import json
import math
from importlib.resources import files

import numpy as np

from ..charging import CURVES
from .geography import context, roads


def charging_lab():
    soc = np.arange(101)
    presets = {}
    for key, curve in CURVES.items():
        x, p = np.asarray(curve.knots).T
        presets[key] = {
            "name": curve.name,
            "cap": curve.usable_kwh,
            "power": np.interp(soc, x, p).round(2).tolist(),
            "time": {
                kw: (curve.at(kw).cumulative(soc / 100) * curve.usable_kwh)
                .round(5)
                .tolist()
                for kw in (50, 100, 150, 250, 350)
            },
        }
    return presets


def _place(point, cities):
    y, x = point

    def km(row):
        return 111.2 * math.hypot((row[0] - x) * math.cos(math.radians(y)), row[1] - y)

    if cities:
        nearby = min(cities, key=km)
        if km(nearby) < 9:
            return nearby[2]
    return f"{y:.3f}, {x:.3f}"


def _compact(case, paths):
    """Keep summary metrics and an index into shared road geometry."""
    alternatives = []
    for option in case["alternatives"]:
        legs = []
        for leg in option["legs"]:
            xy = np.asarray(leg["junctions_lat_lon"])[:, ::-1].round(5)
            if not len(xy) or not np.isfinite(xy).all():
                raise ValueError("Invalid journey geometry")
            key = xy.tobytes()
            paths.setdefault(key, (len(paths), xy))
            trimmed = {
                k: v
                for k, v in leg.items()
                if k
                not in (
                    "arc_ids",
                    "osm_ways",
                    "posted_kmh",
                    "modeled_kmh",
                    "junctions_lat_lon",
                )
            }
            legs.append({**trimmed, "path": paths[key][0]})
        alternatives.append({**option, "legs": legs})
    baselines = {
        label: {k: v for k, v in row.items() if k != "legs"} if row else None
        for label, row in case["baselines"].items()
    }
    return {**case, "alternatives": alternatives, "baselines": baselines}


def validate_variants(cases):
    """Reject missing combinations and mismatched settings before export."""
    keys = set()
    points = set()
    for case in cases:
        req = case["request"]
        cap = req["max_stops"]
        key = (req["curve"], req["vot"], cap)
        if key in keys:
            raise ValueError("Duplicate case in the comparison")
        keys.add(key)
        points.add((case["origin"], case["destination"]))
        if (case["status"] == "ok") != bool(case["alternatives"]):
            raise ValueError("Status does not match the available options")
        for plan in case["alternatives"]:
            if (
                plan["status"] != "ok"
                or plan["reach"] + 1e-12 < req["reach"]
                or (cap is not None and plan["stops"] > cap)
            ):
                raise ValueError("Infeasible plan in the comparison")
    if len(points) != 1:
        raise ValueError("Expected a single pair of endpoints")
    if len(keys) != math.prod(len(set(values)) for values in zip(*keys, strict=True)):
        raise ValueError("Missing case in the comparison")


def render(network, outcome, output):
    if not outcome.alternatives:
        raise ValueError("No feasible plan for a map")
    _render(network, [outcome.as_dict(network)], output, interactive=False)


def render_variants(network, cases, output):
    """Render the report and return its portable, HTML-safe JSON payload."""
    validate_variants(cases)
    return _render(network, cases, output, interactive=True)


def _render(network, cases, output, *, interactive):
    paths = {}
    choices = [_compact(case, paths) for case in cases]
    coords = [xy for _, xy in paths.values()]
    origin, destination = cases[0]["origin"], cases[0]["destination"]
    if not coords:
        coords.append(network.coords[[origin, destination], ::-1] / 1e7)
    if interactive:
        data = {"variants": choices, "paths": [xy.tolist() for xy in coords]}
    else:
        data = choices[0]
        for plan in data["alternatives"]:
            for leg in plan["legs"]:
                leg["xy"] = coords[leg.pop("path")].tolist()
    xy = np.concatenate(coords)
    center = xy.min(axis=0) + np.ptp(xy, axis=0) / 2
    x, y = center
    cos = math.cos(math.radians(y))
    width, height = np.ptp(xy, axis=0)
    span = max(0.05, width * cos, height)
    limits = [
        float(x - 1.6 * span / cos),
        float(y - 1.3 * span),
        float(x + 1.6 * span / cos),
        float(y + 1.3 * span),
    ]
    base = context(limits)
    base["roads"] = roads(network, limits)
    data["map"] = base
    data["lab"] = charging_lab()
    data["places"] = [
        _place(network.coords[v] / 1e7, base["cities"]) for v in (origin, destination)
    ]
    data["places"] = (
        ["Start", "Destination"]
        if data["places"][0] == data["places"][1]
        else data["places"]
    )
    template = files(__package__).joinpath("route.html").read_text()
    raw = json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).replace("<", "\\u003c")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(template.replace("__JOURNEY__", raw), encoding="utf-8")
    return raw
