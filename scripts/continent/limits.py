"""Fit cold-start speed caps and test on whole held-out OSM ways.

These are assumed driving caps for a research simulation. Explicit speed
limits always take precedence. No raw road graph files are modified.
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from probabling.continent.graph import ARC, ASSUMED, CLASSES, LINK

STRATA = 2 * len(CLASSES)
DEFAULTS = np.array([100, 80, 65, 55, 50, 45, 35, 10, 20, 30, 20])
DEFAULTS = np.r_[DEFAULTS, np.minimum(DEFAULTS, 45)]


def blocks(arcs, points, step=500000):
    for start in range(0, len(arcs), step):
        idx = slice(start, start + step)
        rows = arcs[idx]
        latlon = points[rows["head"]] // 10_000_000
        cell = (latlon[:, 0] + 90) * 361 + latlon[:, 1] + 180
        kind = rows["road"] + len(CLASSES) * ((rows["flags"] & LINK) > 0)
        yield idx, rows, cell * STRATA + kind


def quantiles(hist):
    """Fit class priors and local quantiles to a flat cell-by-stratum array."""
    prior = hist.reshape(-1, STRATA, 151).sum(axis=0).astype(float)
    prior[np.arange(STRATA), DEFAULTS] += 1
    prior /= prior.sum(axis=1, keepdims=True)
    # Shrink sparse cells towards their continental road type.
    groups = np.flatnonzero(hist.sum(axis=1))
    medians = np.tile(
        np.argmax(prior.cumsum(axis=1) >= 0.5, axis=1), len(hist) // STRATA
    )
    low = np.tile(np.argmax(prior.cumsum(axis=1) >= 0.10, axis=1), len(hist) // STRATA)
    if len(groups):
        counts = hist[groups] + 50 * prior[groups % STRATA]
        cdf = counts.cumsum(axis=1) / counts.sum(axis=1, keepdims=True)
        medians[groups] = np.argmax(cdf >= 0.5, axis=1)
        low[groups] = np.argmax(cdf >= 0.10, axis=1)
    return medians, low


def fit(arcs, points, target, cell_output=None):
    # Histograms use one-degree cells, road class and ramp status. All
    # directions and turn-state copies of a way belong to the same fold.
    hist = np.zeros((181 * 361 * STRATA, 151), dtype=np.uint32)
    total = np.zeros(181 * 361, dtype=np.int64)
    trained = np.zeros_like(total)
    km = unknown = training = 0
    for _, rows, keys in blocks(arcs, points):
        known = (rows["flags"] & ASSUMED) == 0
        train = known & (rows["way"] % 5 != 0)
        np.add.at(hist, (keys[train], rows["speed"][train]), 1)
        total += np.bincount(keys // STRATA, minlength=len(total))
        trained += np.bincount(keys[train] // STRATA, minlength=len(total))
        km += float(rows["dm"].sum()) / 10000
        unknown += int((~known).sum())
        training += int(train.sum())
    medians, low = quantiles(hist)
    del hist
    out = np.memmap(target, ARC, mode="w+", shape=arcs.shape)
    metric_names = [
        "default_mae_kmh",
        "median_mae_kmh",
        "capped_mae_kmh",
        "default_above_limit_rate",
        "capped_above_limit_rate",
    ]
    errors = np.zeros(len(metric_names))
    class_stats = np.zeros((len(CLASSES), len(metric_names) + 1))
    cell_stats = np.zeros((181 * 361, len(metric_names) + 1))
    n = 0
    changed = 0
    for idx, rows, keys in blocks(arcs, points):
        mask = (rows["flags"] & ASSUMED) != 0
        test = ~mask & (rows["way"] % 5 == 0)
        val = rows["speed"][test]
        k = keys[test]
        defaults = DEFAULTS[k % STRATA]
        caps = np.minimum(low[k], defaults)
        n += len(val)
        measures = [
            np.abs(val - defaults),
            np.abs(val - medians[k]),
            np.abs(val - caps),
            defaults > val,
            caps > val,
        ]
        for j, values in enumerate(measures):
            errors[j] += values.sum()
        for j, values in enumerate([np.ones(len(k)), *measures]):
            class_stats[:, j] += np.bincount(
                k % len(CLASSES), values, minlength=len(CLASSES)
            )
            cell_stats[:, j] += np.bincount(
                k // STRATA, values, minlength=len(cell_stats)
            )
        out[idx] = rows
        inferred = np.minimum(rows["speed"][mask], low[keys[mask]])
        changed += int(np.sum(inferred != rows["speed"][mask]))
        out[idx]["speed"][mask] = inferred
    out.flush()
    metrics = dict(
        zip(
            metric_names,
            (errors / n).tolist() if n else [None] * len(errors),
            strict=True,
        )
    )
    if cell_output is not None:
        with cell_output.open("w") as file:
            csv_out = csv.writer(file, lineterminator="\n")
            csv_out.writerow(["id", "arcs", "train", "test", "unknown", *metric_names])
            for cell in np.flatnonzero(total):
                lat, lon = divmod(int(cell), 361)
                test = int(cell_stats[cell, 0])
                stats = (
                    (cell_stats[cell, 1:] / test).round(6).tolist()
                    if test
                    else [None] * len(metric_names)
                )
                csv_out.writerow(
                    [
                        f"{lat - 90}/{lon - 180}",
                        total[cell],
                        trained[cell],
                        test,
                        total[cell] - trained[cell] - test,
                        *stats,
                    ]
                )
    represented = cell_stats[cell_stats[:, 0] > 0]
    by_class = {
        road: {
            "test": int(row[0]),
            **dict(zip(metric_names, (row[1:] / row[0]).tolist(), strict=True)),
        }
        for road, row in zip(CLASSES, class_stats, strict=True)
        if row[0]
    }
    return {
        "directed_arcs": len(arcs),
        "directed_km_including_turn_copies": round(km, 1),
        "one_degree_cells": int(np.count_nonzero(total)),
        "training": training,
        "test": n,
        "no_numeric_limit": unknown,
        "assumed_caps_reduced": changed,
        **metrics,
        "cells_with_holdout": len(represented),
        "cells_median_mae_below_default": int(
            np.count_nonzero(represented[:, 2] < represented[:, 1])
        ),
        "cells_capped_mae_below_default": int(
            np.count_nonzero(represented[:, 3] < represented[:, 1])
        ),
        "by_road_class": by_class,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    folder = p.parse_args().directory
    arcs = np.memmap(folder / "arcs.bin", ARC, mode="r")
    points = np.memmap(folder / "points.bin", np.int32, mode="r").reshape(-1, 2)
    result = fit(arcs, points, folder / "fitted.tmp", folder / "limit-cells.csv")
    (folder / "fitted.tmp").replace(folder / "fitted.bin")
    (folder / "limits.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result)
