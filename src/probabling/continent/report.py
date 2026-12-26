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


def render(network, outcome, output):
    if not outcome.alternatives:
        raise ValueError("No feasible plan for a map")
    data = outcome.as_dict(network)
    coords = []
    for result in data["alternatives"]:
        for leg in result["legs"]:
            xy = np.asarray(leg.pop("junctions_lat_lon"))[:, ::-1]
            coords.append(xy)
            leg["xy"] = xy.round(5).tolist()
            for key in ("arc_ids", "osm_ways", "posted_kmh", "modeled_kmh"):
                del leg[key]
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
        _place(network.coords[v] / 1e7, base["cities"])
        for v in (outcome.origin, outcome.destination)
    ]
    data["places"] = (
        ["Start", "Destination"]
        if data["places"][0] == data["places"][1]
        else data["places"]
    )
    for row in data["baselines"].values():
        if row:
            del row["legs"]
    template = files(__package__).joinpath("route.html").read_text()
    raw = json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).replace("<", "\\u003c")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(template.replace("__JOURNEY__", raw))
