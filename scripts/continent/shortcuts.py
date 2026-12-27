"""Prepare the optional partial contraction and exact shortcut weights."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from pathlib import Path
from time import perf_counter

import numpy as np

from probabling.charging import CURVES
from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network, _load
from probabling.continent.shortcuts import (
    TOPOLOGY,
    ShortcutIndex,
    digest,
    identity,
)
from probabling.continent.stations import load


def metrics(curves, hour, vot, hvac_kw=0):
    for i, curve in enumerate(curves):
        d = Driving(Trip(curve=curve, departure_hour=hour, vot=vot, hvac_kw=hvac_kw))
        tables = d.metrics()
        if not i:
            yield "time", d.time
            yield "avoid_tolls", d.time + 100 * d.tolls
        for key in ("energy", "generalized"):
            yield f"{curve}-{key}", tables[key]
        yield f"{curve}-range", d.range_metric()


def build(network, directory, degree, tables, workers, *, pinned=()):
    directory.mkdir(exist_ok=True, parents=True)
    metadata = directory / "shortcuts.json"
    started = perf_counter()

    def save(name, array):
        path = directory / (name + ".npy")
        temp = path.with_suffix(f".{os.getpid()}.part")
        with temp.open("wb") as stream:
            np.save(stream, array, allow_pickle=False)
        temp.replace(path)
        info["checksums"][name] = digest(array)

    def commit():
        temp = metadata.with_suffix(f".{os.getpid()}.part")
        temp.write_text(json.dumps(info, indent=2) + "\n")
        temp.replace(metadata)

    if not metadata.exists():
        info = {
            "source": identity(network, degree),
            "degree": degree,
            "checksums": {},
            "tables": {},
        }
        print("Computing shortcut topology", flush=True)
        structure = _load().Shortcuts.partition(network.engine, degree, pinned)
        for label, array in zip(TOPOLOGY, structure, strict=True):
            info[label] = len(array)
            save(label, array)
        del structure
        commit()
    index = ShortcutIndex(network, directory)
    if index.degree != degree:
        raise ValueError("Build shortcuts with a new degree in a new directory")
    info = index.info
    print(
        f"{info['vertices']} retained vertices, {info['heads']} oriented slots, "
        f"{perf_counter() - started:.2f} s to prepare",
        flush=True,
    )
    bounds = np.linspace(0, info["vertices"], 8 * workers + 1, dtype=int)
    parts = [(int(a), int(b)) for a, b in pairwise(bounds) if b > a]
    offsets = index.read("offsets", np.uint32)
    if not np.all(np.isin(list(pinned), index.read("vertices", np.uint32))):
        raise ValueError("Build with the new charging junctions in a new directory")

    def compute(rows):
        a, b = rows
        weights[offsets[a] : offsets[b]] = index.engine.weights(table, a, b)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for label, table in tables:
            key = digest(table)
            if key in info["tables"]:
                index.read(key, np.float64)
                print("Reuse", label, flush=True)
                continue
            tick = perf_counter()
            weights = np.empty(info["heads"], dtype=np.float64)
            for i, _ in enumerate(pool.map(compute, parts), 1):
                if i % workers == 0:
                    print(label, i, "/", len(parts), flush=True)
            if not np.all(weights > 0):
                raise ValueError("Invalid shortcut cost")
            save(key, weights)
            info["tables"][key] = label
            commit()
            print(label, round(perf_counter() - tick, 2), "s", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    p.add_argument("--degree", type=int, default=24)
    p.add_argument("--hour", type=float, default=12)
    p.add_argument("--vot", type=float, default=Trip.vot)
    p.add_argument("--hvac-kw", type=float, default=Trip.hvac_kw)
    p.add_argument("--curves", nargs="+", choices=CURVES, default=list(CURVES))
    args = p.parse_args()
    sites = load(args.graph)
    if (args.graph / "stations-ac.json").is_file():
        sites.extend(load(args.graph, level2=True))
    build(
        Network(args.graph),
        args.out or args.graph / "shortcuts",
        args.degree,
        metrics(args.curves, args.hour, args.vot, args.hvac_kw),
        args.workers,
        pinned=sorted({station.node for station in sites}),
    )
