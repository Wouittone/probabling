"""Cross-validate assumed speeds on all OSM ways with numeric caps.

Read the raw graph without touching its fitted data or the landmark index.
Turn copies and opposing directions stay in the same validation fold.
"""

import argparse
import csv
import gzip
import io
import json
from pathlib import Path

import numpy as np
from limits import DEFAULTS, STRATA, blocks, quantiles

from probabling.continent.graph import ARC, ASSUMED

FOLDS = 5
NAMES = ("default", "median", "local_p10", "capped", "no_local")
MEASURES = ("mae_kmh", "above_limit_rate", "over_10_kmh_rate", "p10_loss_kmh")


def histogram(arcs, points, cells):
    # Allocate histograms only for actual cells. The length counts retain
    # integer decimetres and never influence the fitted arc frequencies.
    lookup = np.full(181 * 361, -1, dtype=int)
    lookup[cells] = np.arange(len(cells))
    size = (FOLDS, len(cells) * STRATA, 151)
    counts, lengths = np.zeros(size, np.uint32), np.zeros(size, np.uint64)
    totals = np.zeros(len(cells), np.int64)
    for _, rows, keys in blocks(arcs, points):
        cell = lookup[keys // STRATA]
        if (cell < 0).any():
            raise ValueError("The speed calibration is missing road cells")
        totals += np.bincount(cell, minlength=len(cells))
        known = (rows["flags"] & ASSUMED) == 0
        selected = rows[known]
        group = cell[known] * STRATA + keys[known] % STRATA
        index = (selected["way"] % FOLDS, group, selected["speed"])
        np.add.at(counts, index, 1)
        np.add.at(lengths, index, selected["dm"])
    return totals, counts, lengths


def forecasts(training):
    # Withhold the entire way before estimating even the global prior.
    # The cold estimate additionally excludes every training row in the
    # test cell. Only that cell's road classes and ramp flags are visible.
    med, low = quantiles(training)
    by_class = training.reshape(-1, STRATA, 151).sum(axis=0)
    by_class[np.arange(STRATA), DEFAULTS] += 1
    other = by_class[None, :, :] - training.reshape(-1, STRATA, 151)
    other = other.reshape(-1, 151)
    cold = np.argmax(other.cumsum(axis=1) * 10 >= other.sum(axis=1)[:, None], axis=1)
    defaults = np.tile(DEFAULTS, len(training) // STRATA)
    return {
        "default": defaults,
        "median": med,
        "local_p10": low,
        "capped": np.minimum(low, defaults),
        "no_local": np.minimum(cold, defaults),
    }


def evaluate(counts, lengths):
    full = counts.sum(axis=0, dtype=np.uint32)
    cells = len(full) // STRATA
    # columns: total weight, absolute error, over-limit, >10 km/h over,
    # and ten times the loss at the 10th percentile.
    totals = np.zeros((cells, len(NAMES), 2, 1 + len(MEASURES)), np.int64)
    folds = []
    for fold, test in enumerate(counts):
        group, speed = np.nonzero(test)
        preds = forecasts(full - test)
        fold_totals = np.zeros_like(totals)
        for i, method in enumerate(NAMES):
            excess = preds[method][group] - speed
            values = np.column_stack(
                (
                    np.ones_like(speed),
                    np.abs(excess),
                    excess > 0,
                    excess > 10,
                    np.maximum(9 * excess, -excess),
                )
            )
            for j, weights in enumerate((test, lengths[fold])):
                contributions = values * weights[group, speed].astype(np.int64)[:, None]
                np.add.at(fold_totals[:, i, j], group // STRATA, contributions)
        folds.append(fold_totals.sum(axis=0))
        totals += fold_totals
    return totals, folds


def rates(row):
    weight = int(row[0])
    errors = [int(x) / weight for x in row[1:]] if weight else [None] * len(MEASURES)
    if weight:
        errors[-1] /= 10
    return dict(zip(MEASURES, errors, strict=True))


def summary(totals):
    return {
        "known_arcs": int(totals[0, 0, 0]),
        "known_dm": int(totals[0, 1, 0]),
        **{
            method: {"arc": rates(arc), "distance": rates(distance)}
            for method, (arc, distance) in zip(NAMES, totals, strict=True)
        },
    }


def run(graph, output):
    arcs = np.memmap(graph / "arcs.bin", ARC, mode="r")
    points = np.memmap(graph / "points.bin", np.int32, mode="r").reshape(-1, 2)
    with (graph / "limit-cells.csv").open() as stream:
        regions = list(csv.DictReader(stream))
    cells = []
    for r in regions:
        y, x = map(int, r["id"].split("/"))
        cells.append((y + 90) * 361 + x + 180)
    total, counts, lengths = histogram(arcs, points, cells)
    results, folds = evaluate(counts, lengths)
    report = {
        "arcs": len(arcs),
        "cells": len(cells),
        "cells_with_labels": int(np.count_nonzero(results[:, 0, 0, 0])),
        "all": summary(results.sum(axis=0)),
        "folds": [summary(f) for f in folds],
    }
    # The first fold is exactly the original calibration's validation set.
    fitted = json.loads((graph / "limits.json").read_bytes())
    for method in ("default", "median", "capped"):
        for metric in ("mae_kmh", "above_limit_rate"):
            key = f"{method}_{metric}"
            if (
                key in fitted
                and report["folds"][0][method]["arc"][metric] != fitted[key]
            ):
                raise ValueError(f"Original holdout did not reproduce for {key}")
    buf = io.StringIO()
    fields = [
        "id",
        "method",
        "arcs",
        "known",
        "known_dm",
        *MEASURES,
        *("distance_" + k for k in MEASURES),
    ]
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(fields)
    for i, cell in enumerate(regions):
        known = int(results[i, 0, 0, 0])
        if (
            int(total[i]) != int(cell["arcs"])
            or known != int(cell["test"]) + int(cell["train"])
            or int(counts[0, i * STRATA : (i + 1) * STRATA].sum()) != int(cell["test"])
        ):
            raise ValueError(f"Cell counts disagree for {cell['id']}")
        for method, (arc, distance) in zip(NAMES, results[i], strict=True):
            metrics = [v for row in (arc, distance) for v in rates(row).values()]
            writer.writerow(
                [
                    cell["id"],
                    method,
                    total[i],
                    known,
                    distance[0],
                    *(round(v, 8) if v is not None else "" for v in metrics),
                ]
            )
    output.mkdir(exist_ok=True, parents=True)
    (output / "limit-folds.csv.gz").write_bytes(
        gzip.compress(buf.getvalue().encode(), mtime=0)
    )
    (output / "limit-folds.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--output", type=Path, default=Path("artifacts/limits"))
    args = p.parse_args()
    print(json.dumps(run(args.graph, args.output)["all"], indent=2))
