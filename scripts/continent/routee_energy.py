"""Cross-check link energy with RouteE-Powertrain on the same roads and speeds."""

import argparse
import csv
import gzip
import io
import json
import sqlite3
from collections import Counter
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

import numpy as np
from observations import download

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import CLASSES, Network, cost

REVISION = "4fcbf7ddacb80a4fa7c1407d37157859887a401f"
RELEASE = "2.2.0"
BASE = f"https://huggingface.co/NatLabRockies/routee-powertrain-model-library/resolve/{REVISION}/v2"
MODELS = {
    # Registry path and SHA-256 of metadata and ONNX forest respectively.
    "leaf": (
        "nissan/leaf_24_kwh_bev/2016/rf_c3326385/v1",
        "d365eaa90e74075615d410ff553f4a4be82caad2ac8e87f69b55826dfc4f5973",
        "b572be25e0bce731c29e296a77052764620d25979cdf912ff4c769c3729d8949",
    ),
    "model3": (
        "tesla/model_3_bev/2022/rf_c3326385/v1",
        "7c32bec62a5feb64aa814948ed6c00948114842a6fc246dc9e707428f7f842bc",
        "f48ca35fc1c3a39c1fa41a74f011b178051e68e2356d00dce2513c93778cd175",
    ),
}
MILE_KM = 1.609344
BATCH = 500_000


def external_model(curve, raw):
    """Use the package predictor including its physical bound and adjustment."""
    import pandas as pd
    from routee.powertrain import Model

    if version("routee.powertrain") != RELEASE:
        raise ValueError(f"Expected RouteE-Powertrain {RELEASE}")
    name, metadata, forest = MODELS[curve]
    folder = raw / REVISION / curve
    folder.mkdir(parents=True, exist_ok=True)
    for file, digest in (("metadata.json", metadata), ("model.onnx", forest)):
        download(folder / file, f"{BASE}/{name}/{file}", digest)
    model = Model.from_file(folder, allow_pickle=False)

    def predict(distance, mph, grade):
        links = pd.DataFrame(
            {"distance": distance, "speed_mph": mph, "grade_percent": grade}
        )
        return model.predict(links)["kwh"].to_numpy(dtype=float)

    return predict


def features(driver, arcs, mode):
    """Express nominal mean pace as speed, including fixed turn and signal time."""
    minutes = (
        driver.base[mode]
        + driver.delay * driver.slowdown[int(driver.req.departure_hour)]
    )
    distance = arcs["dm"].astype(float) / (10_000 * MILE_KM)
    mph = distance * 60 / cost(minutes, arcs)
    grade = arcs["grade"].astype(float) / 10
    if not (
        np.all(distance > 0)
        and np.all((mph > 0) & (mph <= 120))
        and np.all(abs(grade) <= 20)
    ):
        raise ValueError("Invalid distance, speed or grade for the RouteE models")
    return distance, mph, grade


def representatives(arcs):
    """Group identical costs without rounding speeds, grades or lengths."""
    key = arcs["dm"].astype(np.uint64)
    for field in ("road", "speed", "flags", "grade"):
        key <<= 8
        key |= arcs[field].astype(np.uint8)
    _, keep, inverse = np.unique(key, return_index=True, return_inverse=True)
    return arcs[keep], inverse


def observations(driver, predict, arcs):
    """Return additive measurements in decimetres and kWh for one vehicle."""
    dm = arcs["dm"].astype(np.int64)
    rows = {"arcs": np.ones(len(arcs), dtype=np.int64), "dm": dm}
    normal = features(driver, arcs, "normal")
    eco = features(driver, arcs, "eco")
    changed = normal[1] != eco[1]
    reference = predict(*normal)
    slower = reference.copy()
    if changed.any():
        slower[changed] = predict(*(x[changed] for x in eco))
    for mode, value in (("normal", reference), ("eco", slower)):
        modeled = cost(driver.energy[mode], arcs)
        if value.shape != dm.shape or not np.isfinite(value).all():
            raise ValueError("Invalid RouteE prediction")
        rows[mode + "_planner_kwh"] = modeled
        rows[mode + "_routee_kwh"] = value
        rows[mode + "_absolute_kwh"] = abs(modeled - value)
        rows[mode + "_above_dm"] = dm * (value > driver.factor * modeled)
        rows[mode + "_negative_arcs"] = value < 0
        rows[mode + "_negative_dm"] = dm * (value < 0)
    saving = rows["normal_planner_kwh"] - rows["eco_planner_kwh"]
    external = reference - slower
    if np.any(saving[~changed] != 0):
        raise ValueError("Identical speeds have inconsistent energy")
    rows["changed_dm"] = dm * changed
    rows["changed_arcs"] = changed
    rows["opposite_dm"] = dm * (saving * external < 0)
    rows["planner_saving_kwh"] = saving
    rows["routee_saving_kwh"] = external
    return rows


def group(labels, inverse, values):
    """Restore multiplicities, assigning each road to its own class or head cell."""
    unique, selected = np.unique(labels, return_inverse=True)
    output = {int(i): {} for i in unique}
    for key, data in values.items():
        numbers = np.bincount(selected, weights=data[inverse])
        convert = float if key.endswith("_kwh") else int
        for row, value in zip(output.values(), numbers, strict=True):
            row[key] = convert(value)
    # Checkpoint JSON needs string keys even in the initial run.
    return {str(k): v for k, v in output.items()}


def survey(network, drivers, models, first, stop):
    arcs = network.arcs[first:stop]
    rows, inverse = representatives(arcs)
    y, x = (network.coords[arcs["head"]] // 10_000_000).T
    cell = (y + 90) * 361 + x + 180
    output = {}
    for curve, driver in drivers.items():
        values = observations(driver, models[curve], rows)
        output[curve] = {
            "roads": group(arcs["road"], inverse, values),
            "cells": group(cell, inverse, values),
        }
    return output


def compact(data):
    return {k: round(v, 8) if isinstance(v, float) else v for k, v in data.items()}


def write(output, network, totals, settings):
    buf = io.StringIO()
    writer = None
    profiles = {}
    for curve in MODELS:
        cells, roads = totals[curve]["cells"], totals[curve]["roads"]
        counts = Counter()
        for code, values in sorted(cells.items(), key=lambda item: int(item[0])):
            y, x = divmod(int(code), 361)
            counts.update(values)
            if writer is None:
                writer = csv.DictWriter(
                    buf, ["id", "curve", *values], lineterminator="\n"
                )
                writer.writeheader()
            writer.writerow(
                dict(id=f"{y - 90}/{x - 180}", curve=curve, **compact(values))
            )
        if counts["arcs"] != network.stats["arcs"]:
            raise ValueError("Incomplete road survey")
        for field, value in counts.items():
            total = sum(v[field] for v in roads.values())
            if not np.isclose(total, value, rtol=1e-12, atol=1e-7):
                raise ValueError(f"Inconsistent class and cell totals for {field}")
        profiles[curve] = {
            "all": compact(counts),
            "classes": {CLASSES[int(k)]: compact(v) for k, v in roads.items()},
            "cells": len(cells),
        }
    (output / "energy.csv.gz").write_bytes(
        gzip.compress(buf.getvalue().encode(), mtime=0)
    )
    return {**settings, "profiles": profiles}


def road_survey(network, output, models, settings, resume):
    from benchmark import Checkpoint, model_identity

    drivers = {curve: Driving(Trip(curve=curve)) for curve in models}
    settings = {
        **settings,
        "hour": 12,
        "reach": Trip.reach,
        "energy_multiplier": drivers["leaf"].factor,
    }
    identity = {**model_identity(network, Path(__file__)), "survey": settings}
    totals = {c: {"cells": {}, "roads": {}} for c in drivers}
    with closing(sqlite3.connect(output / "energy.sqlite")) as db:
        checkpoint = Checkpoint(db, identity, resume, perf_counter())
        for first in range(0, len(network.arcs), BATCH):
            stop = min(first + BATCH, len(network.arcs))
            part = checkpoint.run(
                str(first), survey, network, drivers, models, first, stop
            )
            for curve, categories in part.items():
                for label, rows in categories.items():
                    for name, counts in rows.items():
                        totals[curve][label].setdefault(name, Counter()).update(counts)
            print(
                f"{stop:,}/{len(network.arcs):,} directed links, {checkpoint.elapsed():.1f} s",
                flush=True,
            )
    return write(output, network, totals, settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--raw", type=Path, default=Path("data/raw/routee"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/routee"))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    network = Network(args.graph)
    if not network.terrain:
        raise ValueError("Prepare the calibrated graph and terrain first")
    args.output.mkdir(parents=True, exist_ok=True)
    models = {curve: external_model(curve, args.raw) for curve in MODELS}
    settings = {
        "graph": network.stats,
        "terrain": network.terrain,
        "release": RELEASE,
        "library_revision": REVISION,
        "models": {k: v[0] for k, v in MODELS.items()},
        "dependencies": {
            k: version(k) for k in ("numpy", "pandas", "onnx", "onnxruntime")
        },
    }
    result = road_survey(network, args.output, models, settings, args.resume)
    report = json.dumps(result, indent=2, allow_nan=False)
    (args.output / "energy.json").write_text(report + "\n")


if __name__ == "__main__":
    main()
