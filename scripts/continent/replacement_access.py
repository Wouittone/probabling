"""Directed distance to a different charger after an outage at a DC junction."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import numpy as np
from scipy.spatial import cKDTree

from probabling.charging import CURVES
from probabling.continent.driving import ENERGY, Driving, Trip
from probabling.continent.graph import Network, cost, distance_table
from probabling.continent.stations import COMPATIBLE, Station, compatible, load

KM = (2, 5, 10, 20)
DM_PER_KM = 10000
LIMIT = KM[-1] * DM_PER_KM
DISTANCE = distance_table()
CHECK_EVERY = 250
CHUNK = 100


def sphere(coords):
    """3-D coordinates in km. Chord length bounds directed distance below."""
    lat, lon = np.deg2rad(coords * 1e-7).T
    return 6371 * np.column_stack(
        (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
    )


@dataclass(frozen=True)
class Replacement:
    station: Station
    dm: int
    path: np.ndarray

    @property
    def key(self):
        return self.dm, self.station.node


def driveway(site):
    return round(site.meters * 10)


def nearest(network, origin, sites, lower, paths):
    """Use admissible lower bounds, then the actual shortest directed paths."""
    best = None
    limit = LIMIT
    for node in sorted(sites, key=lambda v: lower[v] + driveway(sites[v])):
        site = sites[node]
        if lower[node] + driveway(site) > limit:
            break
        if node not in paths:
            # Cache by junction across inventories, independent of driveways.
            result = network.route(origin, node, DISTANCE, limit=KM[-1] + 1e-8)
            paths[node] = result
        result = paths[node]
        if not math.isfinite(result.weight):
            continue
        dm = int(network.arcs[result.arcs]["dm"].sum())
        if abs(dm / DM_PER_KM - result.weight) > 1e-8:
            raise ValueError("Inconsistent shortest path length")
        candidate = Replacement(site, dm + driveway(site), result.arcs)
        if candidate.dm <= limit and (best is None or candidate.key < best.key):
            best, limit = candidate, candidate.dm
    if best:
        network.check_path(origin, best.station.node, best.path)
    return best


def verify(network, origin, sites, best):
    """Unfiltered, bounded Dijkstra independent of the geographical screening."""
    paths = network.approaches(origin, sites, DISTANCE, KM[-1] + 1e-8)
    distances = [
        (int(network.arcs[ids]["dm"].sum()) + driveway(sites[node]), node)
        for node, ids in paths.items()
    ]
    expected = min((pair for pair in distances if pair[0] <= LIMIT), default=None)
    if expected != (best.key if best else None):
        raise ValueError("Nearest replacement differs from full-inventory Dijkstra")


class Inventory:
    def __init__(self, network, dc, ac):
        self.network = network
        self.records = [*dc, *ac]
        self.dc_count = len(dc)
        self.aliases = defaultdict(list)
        for i, site in enumerate(self.records):
            self.aliases[site.name].append(i)
        self.nodes = np.array([s.node for s in self.records], dtype=np.uint32)
        self.xyz = sphere(network.coords[self.nodes])
        self.tree = cKDTree(self.xyz)

    def replacements(self, failed, ac_plug, check):
        node = failed.node
        point = sphere(self.network.coords[[node]])[0]
        hits = self.tree.query_ball_point(point, KM[-1] + 1e-6)
        chord = np.linalg.norm(self.xyz[hits] - point, axis=1)
        # Round down and allow another decimetre for floating point.
        lower = dict(
            zip(
                self.nodes[hits].tolist(),
                ((chord * DM_PER_KM).astype(int) - 1).tolist(),
                strict=True,
            )
        )
        # Include every occurrence of the failed ID so the ordinary
        # alias and duplicate-junction exclusions see the same records.
        indices = sorted(set(hits).union(self.aliases[failed.name]))
        paths = {}
        for label, stop, plug in (
            ("dc", self.dc_count, None),
            ("mixed", len(self.records), ac_plug),
        ):

            def choices(records, plug=plug):
                return compatible(records, failed.plug, (failed.name,), ac_plug=plug)

            sites = choices([self.records[i] for i in indices if i < stop])
            best = nearest(self.network, node, sites, lower, paths)
            if check:
                verify(self.network, node, choices(self.records[:stop]), best)
            yield label, best


def counts(network, driver, best, check):
    dm = best.dm if best else LIMIT + 1
    data = {"origins": 1, "verified": int(check)}
    for km in KM:
        inside = dm <= km * DM_PER_KM
        data[f"within_{km}"] = int(inside)
        data[f"ac_{km}"] = int(inside and best.station.is_ac)
    for mode in ("normal", "range"):
        passed = False
        if dm <= 10 * DM_PER_KM:
            # All the allowance is still available at the failed junction.
            # Keep the unused distance reserved on arrival at the replacement.
            budget = 10 * driver.deviation_rate * driver.factor
            access = driver.approach(best.station.meters)[ENERGY]
            demand = cost(driver.energy[mode], network.arcs[best.path]).sum() + access
            reserve = (10 - dm / DM_PER_KM) * driver.deviation_rate
            passed = (demand + reserve) * driver.factor <= budget + 1e-10
        data[f"{mode}_10"] = int(passed)
    return data


def batch(inventory, drivers, origins, first):
    """Keep only integer counts by origin cell and vehicle."""
    network = inventory.network
    ac_plug = next(iter(drivers.values())).req.ac_connector
    if any(d.req.ac_connector != ac_plug for d in drivers.values()):
        raise ValueError("Profiles require different AC connectors")
    output = defaultdict(Counter)
    for i, failed in enumerate(origins, first):
        check = i % CHECK_EVERY == 0
        y, x = network.coords[failed.node] // 10_000_000
        for label, best in inventory.replacements(failed, ac_plug, check):
            for curve, driver in drivers.items():
                key = f"{curve},{label},{y}/{x}"
                output[key].update(counts(network, driver, best, check))
    return dict(output)


def write(output, rows, settings):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    fields = list(next(iter(rows.values())))
    writer.writerow(["curve", "connector", "inventory", "id", *fields])
    totals = {curve: {"dc": Counter(), "mixed": Counter()} for curve in CURVES}
    for key, row in sorted(rows.items()):
        curve, label, cell = key.split(",")
        writer.writerow(
            [curve, COMPATIBLE[curve], label, cell, *(row[k] for k in fields)]
        )
        totals[curve][label].update(row)
    for curve, surveys in totals.items():
        n = settings["dc_junctions"][COMPATIBLE[curve]]
        for name, result in surveys.items():
            if result["origins"] != n or result["verified"] != math.ceil(
                n / CHECK_EVERY
            ):
                raise ValueError(f"Incomplete {curve} {name} replacement survey")
    (output / "replacements.csv.gz").write_bytes(
        gzip.compress(buf.getvalue().encode(), mtime=0)
    )
    report = {**settings, "profiles": totals}
    (output / "replacements.json").write_text(json.dumps(report, indent=2) + "\n")


def run(graph, output, resume):
    from benchmark import Checkpoint, model_identity

    network = Network(graph)
    if not network.terrain or not network.calibrated:
        raise ValueError("Prepare the calibrated road graph and terrain first")
    dc = load(graph)
    inventory = Inventory(network, dc, load(graph, level2=True))
    drivers = {curve: Driving(Trip(curve=curve, ac_kw=6.6)) for curve in CURVES}
    for driver in drivers.values():
        driver.range_metric()
    groups = {}
    for connector in sorted(set(COMPATIBLE.values())):
        groups[connector] = sorted(
            compatible(dc, connector, ()).values(), key=lambda s: s.node
        )

    def digest(name):
        return hashlib.sha256((graph / name).read_bytes()).hexdigest()

    settings = {
        "graph": network.stats,
        "terrain": network.terrain,
        "calibrated_limits": network.calibrated,
        "stations_sha256": digest("stations.json"),
        "stations_ac_sha256": digest("stations-ac.json"),
        "dc_junctions": {plug: len(sites) for plug, sites in groups.items()},
        "ac_kw": 6.6,
        "ac_connectors": {name: d.req.ac_connector for name, d in drivers.items()},
        "km": list(KM),
        "reserve_km": 10,
        "confidence": Trip.reach,
        "energy_sigma": Trip.energy_sigma,
        "verification_stride": CHECK_EVERY,
    }
    output.mkdir(exist_ok=True, parents=True)
    identity = {**model_identity(network, Path(__file__)), "survey": settings}
    rows = defaultdict(Counter)
    with closing(sqlite3.connect(output / "replacements.sqlite")) as db:
        checkpoint = Checkpoint(db, identity, resume, perf_counter())
        for plug, origins in groups.items():
            selected = {c: d for c, d in drivers.items() if d.req.connector == plug}
            for first in range(0, len(origins), CHUNK):
                subset = origins[first : first + CHUNK]
                part = checkpoint.run(
                    f"{plug}/{first}", batch, inventory, selected, subset, first
                )
                for key, data in part.items():
                    rows[key].update(data)
                print(
                    f"{plug} {first + len(subset):,}/{len(origins):,} in {checkpoint.elapsed():.1f} s",
                    flush=True,
                )
    write(output, rows, settings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/replacements"))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    run(args.graph, args.output, args.resume)
