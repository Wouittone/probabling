"""Measure next-leg reach at each whole-percent departure charge, on replay draws."""

import argparse
import gzip
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from cruise_cases import CASES, experiment

from probabling.continent.cruise import Comparison
from probabling.continent.energy import Inventory, probability
from probabling.continent.graph import Network


def sweep(req, roads, record):
    names = ["start", *(s.name for s in roads.sites[1:-1]), "end"]
    result = {}
    for mph, speed in record["speeds"].items():
        check = replace(req, samples=speed["replay_samples"], seed=speed["replay_seed"])
        solver = Comparison(roads, check, int(mph))
        prefix = Inventory()
        steps = result[mph] = {}
        for step in speed["decisions"]:
            src = names.index(step["from"])
            selected = int(step["target_pct"])
            before = probability(prefix.safe, req.energy_sigma)
            rows = steps[step["from"]] = {}
            for o in step["options"]:
                if "reach" not in o:
                    continue
                demand = solver.demand((src, names.index(o["id"])))
                # Prior charging decisions stay frozen. A new floor cannot
                # remove surplus, or revive earlier failed journeys.
                values = [
                    probability(
                        prefix.advance(req.capacity * pct / 100, demand).safe,
                        req.energy_sigma,
                    )
                    / before
                    for pct in range(101)
                ]
                if (
                    abs(values[selected] - o["reach"]) > 1e-10
                    or min(np.diff(values)) < -1e-12
                ):
                    raise ValueError(
                        f"Different or nonmonotone reach for {step['from']}/{o['id']}"
                    )
                rows[o["id"]] = [round(p, 12) for p in values]
            (target,) = [o["id"] for o in step["options"] if o["chosen"]]
            prefix = prefix.advance(
                req.capacity * selected / 100, solver.demand((src, names.index(target)))
            )
        print(record["from"], mph, "mph", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument(
        "--folder", type=Path, default=Path("benchmarks/north-america/cruise")
    )
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/cruise/sweep.json.gz")
    )
    args = parser.parse_args()
    p = args.graph
    network = Network(p, landmarks=p / "landmarks", shortcuts=p / "shortcuts")
    out = {}
    for tag in CASES:
        req, roads = experiment(network, tag)
        record = json.loads((args.folder / f"{tag}.json").read_bytes())
        out[tag] = sweep(req, roads, record)
    raw = json.dumps(out, allow_nan=False, separators=(",", ":")).encode()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_bytes(gzip.compress(raw, mtime=0))


if __name__ == "__main__":
    main()
