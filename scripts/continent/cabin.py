"""Cross-check cabin power with the three EVs in the Michigan VED panel.

User and trip keys, coordinates and individual readings stay in memory.
Only aggregate diagnostics are written. See benchmarks/holdout/README.md.
"""

import argparse
import json
import math
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from field import (
    CUTOFF,
    SOURCE,
    battery_records,
    energy_report,
    integrate,
    route,
    sources,
)

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network, cost
from probabling.model import SIGMA


@dataclass(frozen=True)
class Drive:
    vehicle: bytes
    early: bool
    temperature: float
    cabin_kw: float
    battery_kwh: float
    observed_km: float
    routed_km: float
    hour: float
    roads: np.ndarray

    @property
    def band(self):
        return math.floor(self.temperature / 5)


def power(records):
    """Time-weight the two power signals in watts, including zero loads."""
    stamp, ac, heat = np.asarray(records).T[[1, 8, 9]]
    if not np.all(np.isfinite(ac) & np.isfinite(heat) & (ac >= 0) & (heat >= 0)):
        return None
    if len(stamp) < 2 or not (np.diff(stamp) > 0).all():
        raise ValueError("Invalid measurement times")
    watts = ac + heat
    return float(
        (watts[:-1] + watts[1:]) @ np.diff(stamp) / (2000 * (stamp[-1] - stamp[0]))
    )


def load(network):
    trips = []
    rejected = Counter()
    for vehicle, group in battery_records():
        fragment = integrate(group)
        if isinstance(fragment, str):
            rejected[fragment] += 1
            continue
        temperature = group[0][5]
        measured = power(group)
        if measured is None or not math.isfinite(temperature):
            rejected["missing_climate"] += 1
            continue
        outcome = route(network, fragment)
        if isinstance(outcome, str):
            rejected[outcome] += 1
            continue
        driving, ids, _ = outcome
        arcs = network.arcs[ids]
        trips.append(
            Drive(
                vehicle,
                fragment.when < CUTOFF,
                temperature,
                measured,
                fragment.kwh,
                fragment.km,
                float(arcs["dm"].sum() / 10000),
                driving.req.departure_hour,
                arcs,
            )
        )
    return trips, rejected


def estimate(trip, dataset):
    # Approximate steady values in Seo et al. Figure 9. Heat and A/C are off
    # at 22 degrees in the standard test. The interpolation is an assumption.
    lab = float(np.interp(trip.temperature, [-18, -7, 22, 35], [4.1, 2.2, 0, 1.1]))
    others = [
        r.cabin_kw
        for r in dataset
        if r.early and r.vehicle != trip.vehicle and r.band == trip.band
    ]
    local = (sum(others) + 10 * lab) / (len(others) + 10)
    return {
        "default": 0.0,
        "laboratory": lab,
        "other_vehicles": local,
        "observed_after_trip": trip.cabin_kw,
    }


def score(trips):

    records = []
    default = Trip(conditions=None, curve="leaf", battery=36)
    for trip in trips:
        predictions = {}
        for label, kw in estimate(trip, trips).items():
            driver = Driving(replace(default, departure_hour=trip.hour, hvac_kw=kw))
            kwh = float(cost(driver.energy["normal"], trip.roads).sum())
            predictions[label] = (kw, kwh)
        records.append((trip, predictions))
    return records


def metrics(records):
    if not records:
        raise ValueError("A required subgroup is empty")
    power = np.array([trip.cabin_kw for trip, _ in records])
    observed = np.array([trip.battery_kwh for trip, _ in records])
    summary = {}
    for label in records[0][1]:
        kw, kwh = np.array([pred[label] for _, pred in records]).T
        summary[label] = {
            "kw_mae": round(float(abs(power - kw).mean()), 4),
            "kw_bias": round(float((kw - power).mean()), 4),
            "kwh": energy_report(observed, kwh, 1, SIGMA),
        }
    return {
        "drives": len(records),
        "vehicles": len({trip.vehicle for trip, _ in records}),
        "observed_kw_mean": round(float(power.mean()), 4),
        "predictions": summary,
    }


def run(graph):
    sources()
    network = Network(graph)
    trips, excluded = load(network)
    scored = score(trips)
    return {
        "source": f"gsoh/VED@{SOURCE}",
        "steady_cabin_power": "https://doi.org/10.1016/j.enconman.2025.119493",
        "first_test_day": CUTOFF.date().isoformat(),
        "graph": network.stats,
        "terrain": network.terrain,
        "total": len(trips) + sum(excluded.values()),
        "excluded": dict(excluded),
        "all": metrics(scored),
        "at_or_below_freezing": metrics([r for r in scored if r[0].temperature <= 0]),
        "later": metrics([r for r in scored if not r[0].early]),
        "distance_within_10pct": metrics(
            [r for r in scored if abs(r[0].routed_km / r[0].observed_km - 1) <= 0.10]
        ),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--out", type=Path, default=Path("benchmarks/cabin.json"))
    args = p.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(run(args.graph), indent=2, allow_nan=False)
    args.out.write_text(data + "\n")
    print(data)
