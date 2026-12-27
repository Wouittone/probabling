"""Optional shortcuts for exact, static road-weight tables."""

import hashlib
import json
from pathlib import Path

import numpy as np

from .graph import _load

TOPOLOGY = ("vertices", "offsets", "heads")


def identity(network, degree):
    return {
        "version": 1,
        "degree": degree,
        "graph": network.stats,
        "inputs": {
            Path(a.filename).name: [a.nbytes, Path(a.filename).stat().st_mtime_ns]
            for a in (
                network.coords,
                network.arcs,
                network.offsets,
                network.reverse,
                network.reverse_offsets,
            )
        },
    }


def digest(array):
    return hashlib.sha256(np.ascontiguousarray(array)).hexdigest()


class ShortcutIndex:
    """Only reuse paths for byte-identical coefficients on the same road graph."""

    def __init__(self, network, directory):
        self.directory = Path(directory)
        self.info = json.loads((self.directory / "shortcuts.json").read_bytes())
        self.degree = self.info["degree"]
        if self.info["source"] != identity(network, self.degree):
            raise ValueError("Shortcuts belong to a different graph")
        topology = [self.read(name, np.uint32) for name in TOPOLOGY]
        self.engine = _load().Shortcuts(network.engine, *topology)
        self.vertices = topology[0]  # sorted and validated by the native constructor
        self.weights = {}
        self.queries = 0

    def covers(self, sites):
        """Can a station sweep and all of its subsets use the same graph?"""
        nodes = np.fromiter(sites, dtype=np.int64)
        positions = np.searchsorted(self.vertices, nodes)
        return bool(
            np.all(positions < self.vertices.size)
            and np.array_equal(self.vertices[positions], nodes)
        )

    def read(self, name, dtype):
        array = np.load(self.directory / (name + ".npy"), mmap_mode="r")
        if (
            array.ndim != 1
            or array.dtype != dtype
            or digest(array) != self.info["checksums"][name]
        ):
            raise ValueError(f"Incorrect shortcut data in {name}")
        return array

    def lookup(self, table):
        if table.dtype != np.float64:
            return None
        key = digest(table)
        if key not in self.info["tables"]:
            return None
        if key not in self.weights:
            self.weights[key] = self.read(key, np.float64)
        return self.weights[key]

    def query(self, method, source, target, table, *args):
        """Return None if the road weights or station set require a full search."""
        weights = self.lookup(table)
        if weights is None:
            return None
        outcome = getattr(self.engine, method)(source, target, table, weights, *args)
        if outcome is not None:
            self.queries += 1
        return outcome
