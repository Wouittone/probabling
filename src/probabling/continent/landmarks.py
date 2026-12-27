"""Optional directed landmark lower bounds for continental A* searches."""

import hashlib
import json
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
