"""Directed continental road graph. Read-only maps are shared across queries."""

import importlib.util
import json
import sysconfig
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CLASSES = (
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "living_street",
    "service",
    "road",
    "track",
)
ASSUMED, TOLL, SIGNAL, LOCAL, LINK = 1, 2, 4, 8, 16
INVALID = 2**32 - 1
ARC = np.dtype(
    [
        ("head", "<u4"),
        ("dm", "<u4"),
        ("way", "<u4"),
        ("road", "u1"),
        ("speed", "u1"),
        ("flags", "u1"),
        ("grade", "i1"),
    ]
)
TABLE_SHAPE = (len(CLASSES), 151, 32, 2)
ENGINE = Path("artifacts/native") / (
    "_evroads" + sysconfig.get_config_var("EXT_SUFFIX")
)


def _load():
    if not ENGINE.exists():
        raise FileNotFoundError(
            "Run uv run --group continent python scripts/continent/build.py first"
        )
    spec = importlib.util.spec_from_file_location("_evroads", ENGINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cost(table, arcs):
    coefficients = table[arcs["road"], arcs["speed"], arcs["flags"]]
    per_km = coefficients[:, 0]
    if coefficients.shape[-1] == 5:
        g = arcs["grade"]
        per_km = per_km + np.maximum(
            -coefficients[:, 4],
            g * np.where(g > 0, coefficients[:, 2], coefficients[:, 3]),
        )
    return per_km * (arcs["dm"] * 0.0001) + coefficients[:, 1]


def distance_table():
    table = np.zeros(TABLE_SHAPE)
    table[..., 0] = 1.0
    return table


@dataclass(frozen=True)
class PathResult:
    arcs: np.ndarray
    weight: float
    settled: int


@dataclass(frozen=True)
class RangeResult:
    status: str
    legs: tuple[np.ndarray, ...]
    stations: tuple[int, ...]
    settled: int


class Network:
    """One reusable query workspace per instance. Arc lengths are decimeters."""

    def __init__(
        self, directory, *, landmarks=None, landmark_min_km=30, shortcuts=None
    ):
        self.directory = Path(directory)
        self.stats = json.loads((self.directory / "graph.json").read_text())
        if self.stats["version"] != 1 or not np.little_endian:
            raise ValueError("Expected graph version 1 and a little-endian host")
        vertices = self.stats["junctions"] + self.stats["turn_states"]
        edges = self.stats["arcs"]

        def read(name, dtype, shape):
            path = self.directory / (name + ".bin")
            if path.stat().st_size != np.dtype(dtype).itemsize * np.prod(shape):
                raise ValueError(f"Truncated or mismatched graph component {name}")
            return np.memmap(path, dtype, mode="r", shape=shape)

        self.coords = read("points", np.int32, (vertices, 2))
        raw = self.directory / "arcs.bin"
        fitted = self.directory / "fitted.bin"
        self.calibrated = (
            fitted.exists() and fitted.stat().st_mtime_ns > raw.stat().st_mtime_ns
        )
        enriched = self.directory / "terrain.bin"
        self.terrain = (
            self.calibrated
            and enriched.exists()
            and enriched.stat().st_mtime_ns > fitted.stat().st_mtime_ns
        )
        name = "terrain" if self.terrain else ("fitted" if self.calibrated else "arcs")
        self.arcs = read(name, ARC, (edges,))
        self.offsets = read("offsets", np.uint32, (vertices + 1,))
        self.reverse = read("reverse", np.uint32, (edges, 2))
        self.reverse_offsets = read("reverse_offsets", np.uint32, (vertices + 1,))
        self.sizes = read("components", np.uint32, (vertices,))
        self.engine = _load().Graph(
            self.coords,
            self.offsets,
            self.arcs.view(np.uint32),
            self.reverse_offsets,
            self.reverse,
            self.sizes,
            self.stats["junctions"],
        )
        self.landmarks = None
        if landmarks is not None:
            from .landmarks import LandmarkIndex

            self.landmarks = LandmarkIndex(self, landmarks, landmark_min_km)
        self.shortcuts = None
        if shortcuts is not None:
            from .shortcuts import ShortcutIndex

            self.shortcuts = ShortcutIndex(self, shortcuts)

    def snap(self, point, radius=2000, min_component=100):
        """Return road node and straight-line access distance in meters."""
        node, meters = self.engine.snap(*point, radius, min_component)
        if node == INVALID:
            raise ValueError(f"No suitable junction within {radius:g} m of {point}")
        return node, meters

    def route(
        self,
        origin,
        destination,
        table,
        *,
        astar=True,
        limit=float("inf"),
        penalties=None,
        bounds=None,
    ):
        if astar and self.shortcuts and not penalties and limit == float("inf"):
            result = self.shortcuts.query("route", origin, destination, table)
            if result is not None:
                path, weight, visited = result
                return PathResult(np.asarray(path, dtype=np.uint32), weight, visited)
        tables = []
        if astar and self.landmarks and bounds and any(bounds):
            tables = self.landmarks.select(origin, destination, table, bounds)
        args = (origin, destination, table, astar, limit, penalties or {})
        if tables:
            path, weight, visited = self.engine.route(*args, tables)
        else:
            path, weight, visited = self.engine.route(*args)
        return PathResult(np.asarray(path, dtype=np.uint32), weight, visited)

    def path_sums(self, paths, tables):
        """Return total, tolled and assumed km, followed by each table's sum."""
        return self.engine.path_sums(paths, tables)

    def bounded_routes(self, pairs, table, limit):
        """Geographic A* for directed searches with a shared weight limit."""
        return [
            PathResult(np.asarray(path, dtype=np.uint32), weight, visited)
            for path, weight, visited in self.engine.bounded_routes(pairs, table, limit)
        ]

    def vertices(self, origin, arc_ids):
        return np.r_[np.uint32(origin), self.arcs["head"][arc_ids]]

    def energy_path(
        self, origin, destination, table, budget, initial_debt, access, max_stops=None
    ):
        """Find a minimum-stop witness or exhaust the compatible chargers.

        All energy values are in identical units. Budget covers one full
        leg, initial debt subtracts the starting shortfall, and access maps
        a charging junction to one direction of driveway energy.
        """
        args = (
            origin,
            destination,
            table,
            budget,
            initial_debt,
            sorted(access.items()),
            max_stops,
        )
        result = self.shortcuts.query("energy_path", *args) if self.shortcuts else None
        if result is None:
            result = self.engine.energy_path(*args)
        status, legs, stops, settled = result
        return RangeResult(
            status,
            tuple(np.asarray(ids, dtype=np.uint32) for ids in legs),
            tuple(stops),
            settled,
        )

    def check_path(self, origin, destination, arc_ids):
        vertices = self.vertices(origin, arc_ids)
        if (
            vertices[-1] != destination
            or np.any(arc_ids < self.offsets[vertices[:-1]])
            or np.any(arc_ids >= self.offsets[vertices[:-1] + 1])
        ):
            raise ValueError("Discontinuous or forbidden road movement")

    def access(self, vertices, station_nodes, table, budget):
        return self._connections(vertices.tolist(), station_nodes, table, budget, None)

    def via(self, origin, destination, station_nodes, table, limit):
        """Directed costs from the origin to each site and from it to the destination.

        Each column is independently bounded by limit. Missing or more
        expensive paths have infinite cost. No paths are reconstructed.
        """
        targets = list(station_nodes)
        if self.shortcuts:
            costs = self.shortcuts.query(
                "via", origin, destination, table, targets, limit
            )
            if costs is not None:
                return costs
        return self.engine.via(origin, destination, table, targets, limit)

    def approaches(self, origin, station_nodes, table, limit):
        """One directed, bounded search from the origin to candidate sites."""
        return self._connections([origin], station_nodes, table, limit, False)

    def departures(self, destination, station_nodes, table, limit):
        """One reverse search for directed paths from sites to the destination."""
        return self._connections([destination], station_nodes, table, limit, True)

    def _connections(self, nodes, stations, table, limit, backwards):
        targets = list(stations)
        if self.shortcuts and np.isfinite(limit):
            paths = self.shortcuts.query(
                "connections", nodes, targets, table, limit, backwards
            )
            if paths is not None:
                return paths
        if backwards is None:
            return self.engine.access(nodes, targets, table, limit)
        return self.engine.approaches(nodes[0], targets, table, limit, backwards)

    def nearest(self, access, table, *, backwards=False):
        """Minimize access plus path cost from a site, or to one in reverse."""
        return self.engine.nearest(list(access.items()), table, backwards)
