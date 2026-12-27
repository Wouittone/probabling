"""Compare two Leaf models on identical routes in the Michigan VED study."""

import argparse
import json
from pathlib import Path

import numpy as np
from field import CUTOFF, SOURCE, fragments, route, sources
from routee_energy import MODELS, RELEASE, REVISION, external_model, features

from probabling.continent.graph import Network, cost


def measurements(network, trips, excluded, predict):
    """Batch link predictions, then sum each trip including regeneration."""
    links = []
    records = []
    for trip in trips:
        match = route(network, trip)
        if isinstance(match, str):
            excluded[match] += 1
            continue
        driver, indices, _ = match
        arcs = network.arcs[indices]
        links.append(features(driver, arcs, "normal"))
        records.append(
            {
                "train": trip.when < CUTOFF,
                "obs_km": trip.km,
                "obs_kwh": trip.kwh,
                "km": arcs["dm"].sum() / 10000,
                "planner": cost(driver.energy["normal"], arcs).sum(),
            }
        )
    if not links:
        raise ValueError("No matching drives")
    offsets = np.cumsum([0, *(len(row[0]) for row in links)])
    energy = predict(*(np.concatenate(x) for x in zip(*links, strict=True)))
    if energy.shape != (offsets[-1],) or not np.isfinite(energy).all():
        raise ValueError("Invalid RouteE prediction")
    for row, total in zip(records, np.add.reduceat(energy, offsets[:-1]), strict=True):
        row["routee"] = total
    return records


def score(predicted, measured):
    diff = predicted - measured
    return {
        "kwh": round(float(predicted.sum()), 6),
        "mae": round(float(abs(diff).mean()), 6),
        "bias": round(float(diff.mean()), 6),
        "bias_pct": round(float(100 * diff.sum() / measured.sum()), 4),
        "p95_absolute": round(float(np.quantile(abs(diff), 0.95)), 6),
    }


def evaluate(records):
    """Fit once on all earlier drives, even for the distance sensitivity check."""
    a = {name: np.array([r[name] for r in records]) for name in records[0]}
    train = a["train"]
    test = ~train
    matched = test & (abs(a["km"] / a["obs_km"] - 1) <= 0.10)
    if not train.any() or not matched.any():
        raise ValueError("Both fit and evaluation periods need usable fragments")
    observed = a["obs_kwh"]
    early = observed[train].sum()
    rate = early / a["obs_km"][train].sum()
    predictions = {"constant_rate": a["km"] * rate}
    fit = {"kwh_per_km": round(float(rate), 8)}
    for name in ("planner", "routee"):
        total = a[name][train].sum()
        if not total > 0:
            raise ValueError(f"Cannot fit a scale to {name} energy")
        factor = early / total
        fit[name + "_factor"] = round(float(factor), 8)
        predictions[name] = a[name]
        predictions[name + "_scaled"] = a[name] * factor
    results = {"train": int(train.sum()), "fit": fit}
    for label, mask in (("all_routed", test), ("distance_within_10pct", matched)):
        results[label] = {
            "test": int(mask.sum()),
            "measured_km": round(float(a["obs_km"][mask].sum()), 6),
            "routed_km": round(float(a["km"][mask].sum()), 6),
            "measured_kwh": round(float(observed[mask].sum()), 6),
            "predictions": {
                name: score(values[mask], observed[mask])
                for name, values in predictions.items()
            },
        }
    return results


def run(graph, raw):
    sources()
    trips, excluded = fragments()
    network = Network(graph)
    if not network.terrain:
        raise ValueError("Prepare the calibrated graph and terrain first")
    records = measurements(network, trips, excluded, external_model("leaf", raw))
    name, metadata, forest = MODELS["leaf"]
    return {
        "source": f"gsoh/VED@{SOURCE}",
        "graph": network.stats,
        "terrain": network.terrain,
        "first_test_day": CUTOFF.date().isoformat(),
        "total": len(records) + sum(excluded.values()),
        "excluded": dict(excluded),
        "release": RELEASE,
        "library_revision": REVISION,
        "model": name,
        "sha256": {"metadata.json": metadata, "model.onnx": forest},
        **evaluate(records),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--raw", type=Path, default=Path("data/raw/routee"))
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/routee/field.json")
    )
    args = parser.parse_args()
    result = run(args.graph, args.raw)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
