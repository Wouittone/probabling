"""Optional directed landmark lower bounds for continental A* searches."""

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from ..charging import CURVES
from .driving import Driving, Trip

SCALE = 100_000
DIRECTIONS = ("out", "in")


def lower_metrics():
    """Common time and energy lower bounds for the four supported vehicles."""
    bounds = None
    for vehicle in CURVES:
        driving = Driving(Trip(curve=vehicle))
        demand = driving.range_metric()
        if bounds is None:
            bounds = demand.copy()
        else:
            # For negative grade the largest regeneration coefficient
            # gives the smallest possible battery consumption. The maximum
            # credit is 75% of each profile's own flat-road demand.
            downhill = np.maximum(bounds[..., 3], demand[..., 3])
            np.minimum(bounds, demand, out=bounds)
            bounds[..., 3] = downhill
    return {"time": driving.base["normal"], "energy": bounds}


def fingerprint(net, metrics):
    # Indexes are tied to the local immutable graph and model. Avoid reading
    # several gigabytes just to check the file identity on a local query.
    return {
        "version": 1,
        "scale": SCALE,
        "graph": net.stats,
        "inputs": {
            Path(a.filename).name: [a.nbytes, Path(a.filename).stat().st_mtime_ns]
            for a in (
                net.coords,
                net.arcs,
                net.offsets,
                net.reverse,
                net.reverse_offsets,
            )
        },
        "metrics": {
            name: hashlib.sha256(table.tobytes()).hexdigest()
            for name, table in metrics.items()
        },
    }


def label(node, metric, direction):
    return f"{node}-{metric}-{direction}.bin"


def manifest(directory):
    return json.loads((directory / "index.json").read_text())


def validate_weights(table, metrics, weights):
    """Check a sufficient arc-wise lower bound at all possible grades."""
    t, e = weights
    if not (0 <= t < np.inf and 0 <= e < np.inf):
        raise ValueError("Invalid landmark coefficients")
    time, energy = metrics["time"], metrics["energy"]
    lower = t * time + e * energy[..., :2]

    def above(a, b):
        return np.all(a >= (1 - 1e-12) * b)

    if table.shape[-1] == 2:
        valid = e == 0 and above(table, lower)
    elif table.shape[-1] == 5:
        # A clipped downhill cost is the maximum of a line and a floor.
        # Both dominate their counterparts in the base metric. For e=0
        # only the floor needs checking against the time component.
        valid = (
            above(table[..., :2], lower)
            and above(table[..., 2], e * energy[..., 2])
            and (not e or above(e * energy[..., 3], table[..., 3]))
            and above(table[..., 0] - table[..., 4], lower[..., 0] - e * energy[..., 4])
        )
    else:
        valid = False
    if not valid:
        raise ValueError("Landmark weights exceed the query metric")


class LandmarkIndex:
    """Map all tables once. Touch only the most useful rows during search."""

    def __init__(self, net, directory, minimum_km=30):
        path = Path(directory)
        if not 0 <= minimum_km < math.inf:
            raise ValueError("Invalid minimum distance for the landmark index")
        self.minimum_km = minimum_km
        self.metrics = lower_metrics()
        info = manifest(path)
        if info["source"] != fingerprint(net, self.metrics):
            raise ValueError("Landmarks belong to a different graph or model")
        self.coords = net.coords
        self.nodes = info["nodes"]
        self.tables = {}
        for name in self.metrics:
            for direction in DIRECTIONS:
                rows = []
                for node in self.nodes:
                    f = path / label(node, name, direction)
                    if f.stat().st_size != len(net.coords) * 4:
                        raise ValueError(f"Truncated landmark distances in {f}")
                    rows.append(np.memmap(f, dtype="<u4", mode="r"))
                if not rows:
                    raise ValueError("Empty landmark table")
                self.tables[name, direction] = rows

    def is_local(self, start, end):
        """Avoid touching all landmark tables on short, inexpensive trips."""
        if not self.minimum_km:
            return False
        scale = math.pi / 1_800_000_000
        a, b = self.coords[start], self.coords[end]
        y1, y2 = a[0] * scale, b[0] * scale
        dx = (int(b[1]) - int(a[1])) * scale
        h = (
            math.sin((y2 - y1) / 2) ** 2
            + math.cos(y1) * math.cos(y2) * math.sin(dx / 2) ** 2
        )
        return 12_742 * math.asin(math.sqrt(min(1.0, h))) < self.minimum_km

    def select(self, start, end, table, weights):
        if self.is_local(start, end):
            return []
        groups = []
        for name, weight in zip(self.metrics, weights, strict=True):
            if not weight:
                continue
            pair = []
            for direction in DIRECTIONS:
                a, b = (start, end) if direction == "out" else (end, start)

                # Select one strong triangle inequality per direction.
                def gain(row, a=a, b=b):
                    l, r = int(row[a]), int(row[b])
                    if max(l, r) == 2**32 - 1:
                        return -np.inf
                    return r - l

                pair.append(max(self.tables[name, direction], key=gain))
            if all(max(row[start], row[end]) < 2**32 - 1 for row in pair):
                # Leave margin for round-off after summing many small arcs.
                groups.append((weight * (1 - 1e-10) / SCALE, pair))
        if groups:
            validate_weights(table, self.metrics, weights)
        return groups
