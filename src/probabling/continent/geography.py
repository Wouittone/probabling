"""Clip optional Natural Earth context and OSM crossroads to a local viewport."""

import json
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path("data/raw/natural")
LAYERS = {
    "land": "50m_land",
    "lakes": "50m_lakes",
    "borders": "50m_admin_0_boundary_lines_land",
    "states": "50m_admin_1_states_provinces_lines",
}


@lru_cache(maxsize=4)
def _features(name):
    import shapely

    return shapely.from_geojson((ROOT / f"ne_{name}.geojson").read_bytes())


def _lines(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield np.asarray(geometry.exterior.coords).round(5).tolist()
        for ring in geometry.interiors:
            yield np.asarray(ring.coords).round(5).tolist()
    elif geometry.geom_type == "LineString":
        yield np.asarray(geometry.coords).round(5).tolist()
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from _lines(part)


@lru_cache(maxsize=1)
def _cities():
    path = ROOT / "ne_10m_populated_places_simple.geojson"
    places = []
    for f in json.loads(path.read_bytes())["features"]:
        props = f["properties"]
        x, y = f["geometry"]["coordinates"]
        places.append((x, y, props["name"], props["pop_max"] or 0))
    return sorted(places, key=lambda v: -v[-1])


def context(bounds):
    if not (ROOT / "ne_50m_land.geojson").exists():
        return {"cities": []}
    import shapely

    left, bottom, right, top = bounds
    result = {}
    for layer, name in LAYERS.items():
        clipped = shapely.clip_by_rect(_features(name), *bounds)
        simple = shapely.simplify(
            clipped, (right - left) / 6000, preserve_topology=False
        )
        result[layer] = list(_lines(simple))
    result["cities"] = [
        (x, y, label)
        for x, y, label, _ in _cities()
        if left <= x <= right and bottom <= y <= top
    ][:300]
    return result


def _tile(point):
    y, x = map(int, point)
    return (y + 900000000) // 500000 * 7201 + (x + 1800000000) // 500000


def roads(network, bounds):
    """Use the spatial ordering of the CSR. Restrict detail on long routes."""
    left, bottom, right, top = bounds
    if right - left > 14 or top - bottom > 12:
        return []
    points = network.coords[: network.stats["junctions"]]
    intervals = []
    for row in range(int((bottom + 90) * 20), int((top + 90) * 20) + 1):
        a = bisect_left(points, row * 7201 + int((left + 180) * 20), key=_tile)
        b = bisect_left(points, row * 7201 + int((right + 180) * 20) + 1, key=_tile)
        if a < b:
            intervals.append((a, b))
    n = sum(b - a for a, b in intervals)
    if n == 0:
        return []
    level = (
        6
        if n < 10000
        else 4
        if n < 65000
        else 3
        if n < 200000
        else 2
        if n < 700000
        else 1
        if n < 2000000
        else 0
    )
    links = []
    for a, b in intervals:
        offsets = network.offsets[a : b + 1]
        arcs = network.arcs[offsets[0] : offsets[-1]]
        keep = np.flatnonzero(arcs["road"] <= level)
        ids = np.searchsorted(offsets, keep + offsets[0], side="right") + a - 1
        targets = arcs["head"][keep]
        links.append(
            np.stack([np.minimum(ids, targets), np.maximum(ids, targets)], axis=1)
        )
    pairs = np.unique(np.vstack(links), axis=0)
    if len(pairs) > 65000:
        return []
    return (network.coords[pairs][:, :, ::-1] / 1e7).round(5).tolist()
