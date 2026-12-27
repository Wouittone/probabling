"""Audit every directed edge and choose reproducible local pairs by degree cell."""

import argparse
import csv
import itertools
import json
from collections import Counter
from pathlib import Path

import numpy as np

from probabling.charging import CURVES
from probabling.continent.driving import MODES, Driving, Trip
from probabling.continent.graph import ARC, ASSUMED, CLASSES, TOLL, Network
from probabling.continent.stations import COMPATIBLE, compatible, load


def require(condition, detail):
    if not condition:
        raise ValueError(f"Network check failed for {detail}")


def great_circle(a, b):
    x, y = np.deg2rad(a * 1e-7), np.deg2rad(b * 1e-7)
    half = np.sin((y - x) / 2)
    h = half[:, 0] ** 2 + np.cos(x[:, 0]) * np.cos(y[:, 0]) * half[:, 1] ** 2
    return 12742000 * np.arcsin(np.sqrt(np.minimum(h, 1)))


def spans(ptr, step=150_000):
    require(ptr[0] == 0, "offset origin")
    for start in range(0, len(ptr) - 1, step):
        end = min(start + step, len(ptr) - 1)
        p = ptr[start : end + 1]
        require(np.all(p[1:] >= p[:-1]), "offset order")
        ids = np.repeat(np.arange(start, end, dtype=np.uint32), np.diff(p).astype(int))
        yield slice(p[0], p[-1]), ids


def isolated_vertices(net, first, stop):
    """Include sources and sinks. Only entirely unused graph slots are isolated."""
    forward = net.offsets[first : stop + 1]
    reverse = net.reverse_offsets[first : stop + 1]
    return (forward[:-1] == forward[1:]) & (reverse[:-1] == reverse[1:])


def junction_census(net):
    """Count turn states separately from physical road junctions."""
    count = net.stats["junctions"]
    isolated = 0
    missing = 0
    for i in range(0, count, 500_000):
        j = min(i + 500_000, count)
        mask = isolated_vertices(net, i, j)
        isolated += int(np.count_nonzero(mask))
        missing += int(np.count_nonzero(~net.coords[i:j][mask].any(axis=1)))
    return {
        "road_junctions": count - isolated,
        "isolated_junction_slots": isolated,
        "isolated_zero_coordinates": missing,
        "isolated_turn_states": int(
            np.count_nonzero(isolated_vertices(net, count, len(net.coords)))
        ),
    }


def tiles(network, output, first_edges):
    # For each occupied cell, use the biggest strongly connected network
    # represented there. Take the 25th and 75th percentiles in the compiler's
    # stable spatial order. Equal component sizes can still mean distinct
    # islands. Such disconnects are kept as benchmark outcomes.
    points = network.coords[: network.stats["junctions"]]
    cells = {}
    groups = []
    step = 500_000
    for start in range(0, len(points), step):
        selection = slice(start, min(start + step, len(points)))
        p = points[selection] // 10_000_000
        codes = (p[:, 0] + 90) * 361 + p[:, 1] + 180
        sizes = network.sizes[selection]
        # Mergesort is stable within a cell.
        ids = np.argsort(codes, kind="stable")
        codes = codes[ids]
        breaks = np.r_[0, np.flatnonzero(codes[1:] != codes[:-1]) + 1, len(ids)]
        for a, b in itertools.pairwise(breaks):
            group = ids[a:b]
            size = int(sizes[group].max())
            if size < 2:
                continue
            code = int(codes[a])
            subset = group[sizes[group] == size]
            cells.setdefault(code, []).append((size, start, len(subset)))
    for code, parts in sorted(cells.items()):
        largest = max(v[0] for v in parts)
        parts = [v for v in parts if v[0] == largest]
        count = sum(v[2] for v in parts)
        if count < 2:
            continue
        # Resolve the selected ranks on a second pass over coordinate blocks.
        for which, rank in enumerate((count // 4, 3 * count // 4)):
            for size, start, length in parts:
                if rank < length:
                    groups.append((start, code, rank, size, which))
                    break
                rank -= length
    selected = {}
    by_block = {}
    for start, code, rank, size, which in groups:
        by_block.setdefault(start, []).append((code, rank, size, which))
    for start, targets in by_block.items():
        selection = slice(start, min(start + step, len(points)))
        p = points[selection] // 10_000_000
        codes = (p[:, 0] + 90) * 361 + p[:, 1] + 180
        sizes = network.sizes[selection]
        ids = np.argsort(codes, kind="stable")
        codes = codes[ids]
        for code, rank, size, which in targets:
            a, b = np.searchsorted(codes, [code, code + 1])
            group = ids[a:b]
            v = start + int(group[sizes[group] == size][rank])
            selected.setdefault(code, [size, None, None])[1 + which] = v
    with output.open("w") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow(
            ["latitude", "longitude", "component_size", "origin", "destination", "kind"]
        )
        for code, (u, v) in first_edges.items():
            selected.setdefault(code, [int(network.sizes[v]), u, v, "arc"])
        for code, values in sorted(selected.items()):
            lat, lon = divmod(code, 361)
            w.writerow(
                [lat - 90, lon - 180, *values, *(["pair"] if len(values) == 3 else [])]
            )
    return len(selected)


def audit(n):
    count = len(n.arcs)
    require(n.calibrated, "fit missing limits first")
    require(n.offsets[-1] == count == n.reverse_offsets[-1], "offset endpoints")
    raw = np.memmap(n.directory / "arcs.bin", ARC, mode="r")
    require(len(raw) == count, "raw arc count")
    require(np.all(n.sizes > 0) and n.sizes.max() <= len(n.coords), "component sizes")
    km = np.zeros(len(CLASSES))
    no_limit = toll = 0
    first_edges = {}
    seen = np.zeros(count, dtype=bool)
    tables = {}
    for name in CURVES:
        driving = Driving(Trip(curve=name))
        for mode in MODES:
            target = driving.speed[mode][:, 1:, :]
            require(
                np.all(target <= np.arange(1, 151)[None, :, None]),
                "modeled speed ceiling",
            )
            coeff = driving.energy[mode]
            require(
                np.isfinite(coeff).all()
                and (coeff[..., 0] > 0).all()
                and (coeff[..., 1] >= 0).all(),
                "energy model",
            )
        tables[name] = driving.energy
    bins = np.zeros((len(CLASSES), 151, 32, 2))
    grade_km = np.zeros((*bins.shape[:-1], 255))
    for idx, tails in spans(n.offsets):
        arcs = n.arcs[idx]
        before = raw[idx]
        known = (arcs["flags"] & ASSUMED) == 0
        for key in ARC.names:
            if key not in ("speed", "grade"):
                require(np.array_equal(before[key], arcs[key]), f"immutable {key}")
        require(np.all(arcs["head"] < len(n.coords)), "head IDs")
        require(np.all(arcs["way"] > 0), "OSM way IDs")
        require(np.all(arcs["dm"] > 0), "positive lengths")
        require(
            np.all(arcs["road"] < len(CLASSES)) and np.all(arcs["flags"] < 32),
            "metric index",
        )
        require(
            np.all((arcs["speed"] >= 1) & (arcs["speed"] <= 150)), "valid speed range"
        )
        require(
            np.all(before["speed"] >= arcs["speed"]), "never increase assumed speed"
        )
        require(
            np.all(before["speed"][known] == arcs["speed"][known]),
            "posted speed unchanged",
        )
        start = n.coords[tails]
        end = n.coords[arcs["head"]]
        cells = end // 10_000_000
        codes = (cells[:, 0] + 90) * 361 + cells[:, 1] + 180
        # A boundary cell may contain just one junction or only a one-way
        # fragment. Exercise an incoming edge there instead of dropping it.
        for i in np.unique(codes, return_index=True)[1]:
            first_edges.setdefault(int(codes[i]), (int(tails[i]), int(arcs["head"][i])))
        require(np.all(start.any(axis=1)) and np.all(end.any(axis=1)), "coordinates")
        meters = arcs["dm"] / 10
        require(
            np.all(meters + 1e-5 >= great_circle(start, end)), "A* distance lower bound"
        )
        km += np.bincount(arcs["road"], meters / 1000, minlength=len(CLASSES))
        no_limit += float(meters[~known].sum()) / 1000
        toll += float(meters[(arcs["flags"] & TOLL) != 0].sum()) / 1000
        keys = (arcs["road"], arcs["speed"], arcs["flags"])
        np.add.at(bins[..., 0], keys, meters / 1000)
        np.add.at(bins[..., 1], keys, 1)
        require(np.all(arcs["grade"] > -128), "bounded grade")
        np.add.at(
            grade_km, (*keys, arcs["grade"].astype(np.int16) + 127), meters / 1000
        )
    for idx, heads in spans(n.reverse_offsets):
        tails, ids = n.reverse[idx].T
        require(np.all(tails < len(n.coords)) and np.all(ids < count), "reverse IDs")
        require(
            np.all((ids >= n.offsets[tails]) & (ids < n.offsets[tails + 1])),
            "reverse tails",
        )
        require(np.array_equal(heads, n.arcs["head"][ids]), "reverse heads")
        seen[ids] = True
    require(seen.all(), "one reverse arc per forward arc")
    index = np.nonzero(grade_km)
    grades = index[-1] - 127
    lengths = grade_km[index]

    def average(table):
        flat = (bins * table[..., :2]).sum()
        if table.shape[-1] == 5:
            params = table[index[:-1]]
            change = grades * np.where(grades > 0, params[:, 2], params[:, 3])
            flat += (lengths * np.maximum(-params[:, 4], change)).sum()
        return round(float(flat / km.sum() * 100), 4)

    consumption = {
        curve: {mode: average(table) for mode, table in modes.items()}
        for curve, modes in tables.items()
    }
    return {
        "checked_vertices": len(n.coords),
        **junction_census(n),
        "terrain": n.terrain,
        "checked_arcs": count,
        "max_strong_component": int(n.sizes.max()),
        "including_turn_copies_km": round(float(km.sum()), 1),
        "assumed_limit_km": round(no_limit, 1),
        "toll_tagged_km": round(toll, 1),
        "km_per_class": dict(zip(CLASSES, km.round(1).tolist(), strict=True)),
        "model_kwh_per_100_directed_km": consumption,
    }, first_edges


def chargers(n):
    stations = load(n.directory)
    require(
        all(
            0 <= s.node < len(n.coords) and 0 <= s.meters <= 600 and 10 <= s.kw <= 1000
            for s in stations
        ),
        "charger overlay",
    )
    return {
        "unique_source_ids": len({s.name for s in stations}),
        "connector_records": len(stations),
        "assumed_power": sum(s.estimated for s in stations),
        "by_region_and_plug": dict(
            sorted(Counter(f"{s.region}/{s.plug}" for s in stations).items())
        ),
        "usable_junctions": {
            plug: len(compatible(stations, plug, ()))
            for plug in sorted(set(COMPATIBLE.values()))
        },
        "access_m_p50_p95": np.percentile([s.meters for s in stations], [50, 95])
        .round(1)
        .tolist()
        if stations
        else [],
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    folder = p.parse_args().directory
    n = Network(folder)
    checks, first_edges = audit(n)
    report = {
        "graph": n.stats,
        "limits": json.loads((folder / "limits.json").read_text()),
        "audit": checks,
        "cells_with_pair": tiles(n, folder / "pairs.csv", first_edges),
        "stations": chargers(n),
    }
    (folder / "audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
