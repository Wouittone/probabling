"""Aggregate charging and between-stop checks on a published US/Canada ID.4 trip."""

import argparse
import csv
import json
import math
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from itertools import pairwise
from pathlib import Path

import numpy as np
from observations import download

from probabling.charging import CURVES, EFFICIENCY
from probabling.continent.clock import localize, zone
from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network, cost
from probabling.continent.search import Leg
from probabling.continent.simulate import Simulation

DOI = "10.5281/zenodo.10373452"
URL = "https://zenodo.org/api/records/10373452/files/"
FILES = {
    "notes.txt": (
        "2023%20Data%20from%20EV%20travel.txt",
        "5d85ee86984ae948db8f3279cfb889696d24aaa97cb8405d9f46ce7b134e2303",
    ),
    "trip.csv": (
        "2023%20DJC%20EV%20trip.csv",
        "ecbb699673d53dcc2379ce6645ca850c8ae484ca3caf2658fa7d70cf64499147",
    ),
}
CAR = CURVES["id4"]
PACK = CAR.usable_kwh
PEAK = max(rate for _, rate in CAR.knots)
HEATING = 2.2


def public(row):
    return row["Vendor / Source"].strip().casefold() not in ("", "private")


@dataclass(frozen=True)
class Session:
    minutes: float
    maximum: float
    delivered: float
    target: float

    @property
    def initial(self):
        return self.target - self.delivered * EFFICIENCY

    def warm(self, cap=350, factor=1.0):
        integral = CAR.at(cap, power_factor=factor)
        return float(integral.minutes(self.initial, self.target, PACK))

    def constant(self, cap=350):
        return self.delivered * 60 / min(PEAK, cap)


def session(row):
    if not public(row):
        return "non_public"
    # Carlson's notes define each variable. The two unit labels are reversed.
    fields = (
        "Vendor duration",
        "Max charge, kWh",
        "Energy dispensed, kW",
        "Vendor target (%)",
    )
    if not all(row[k] for k in fields):
        return "incomplete"
    minutes, maximum, delivered, soc = (float(row[k]) for k in fields)
    if not all(0 < x < math.inf for x in (minutes, maximum, delivered, soc)):
        return "invalid"
    result = Session(minutes, maximum, delivered, PACK * soc / 100)
    if soc > 100 or result.initial < 0:
        return "inventory"
    return result


def error(actual, predictions):
    delta = np.asarray(predictions) - np.asarray(actual)
    return {
        "sum": round(float(np.sum(predictions)), 6),
        "bias": round(float(delta.mean()), 6),
        "mae": round(float(abs(delta).mean()), 6),
        "p95_absolute": round(float(np.percentile(abs(delta), 95)), 6),
    }


def comparison(records, *, fitted=None):
    minutes = np.array([s.minutes for s in records])
    estimated = {
        "constant": [s.constant() for s in records],
        "warm": [s.warm() for s in records],
    }
    if fitted is None:
        estimated["constant_capped"] = [s.constant(s.maximum) for s in records]
        estimated["warm_capped"] = [s.warm(s.maximum) for s in records]
        pairs = (("warm", "constant"), ("warm_capped", "constant_capped"))
    else:
        estimated["fitted"] = [s.warm(factor=fitted) for s in records]
        pairs = (("warm", "constant"), ("fitted", "warm"), ("fitted", "constant"))
    outcomes = {}
    for trial, control in pairs:
        diff = abs(minutes - estimated[trial]) - abs(minutes - estimated[control])
        outcomes[f"{trial}_vs_{control}"] = {
            "closer": int((diff < -1e-8).sum()),
            "tied": int((abs(diff) <= 1e-8).sum()),
            "farther": int((diff > 1e-8).sum()),
        }
    return {
        "sessions": len(records),
        "observed_minutes": float(minutes.sum()),
        "delivered_kwh": round(sum(s.delivered for s in records), 6),
        "predictions": {k: error(minutes, v) for k, v in estimated.items()},
        "paired": outcomes,
    }


def charging(parsed):
    excluded = Counter(x for x in parsed if isinstance(x, str))
    usable = [x for x in parsed if isinstance(x, Session)]
    split = len(usable) // 2
    if not split:
        raise ValueError("Both earlier and later sessions are required")
    fit = min(1.0, float(np.median([s.warm() / s.minutes for s in usable[:split]])))
    return {
        "excluded": dict(excluded),
        "all": comparison(usable),
        "fit_sessions": split,
        "power_factor": fit,
        "later": comparison(usable[split:], fitted=fit),
    }


def point(row):
    return float(row["Address latitude"]), float(row["Address longitude"])


def timestamp(row, key):
    day = date.fromisoformat(row["Date of charge"])
    hour, minute = divmod(int(row[key]), 100)
    tz = zone(*(round(x * 1e7) for x in point(row)))
    local = datetime.combine(day, time(hour, minute), tzinfo=tz)
    # A local timestamp during the seasonal transition can be missing or ambiguous.
    if local.utcoffset() != local.replace(fold=1).utcoffset():
        return None
    return local.astimezone(UTC)


def journey(network, left, right):
    if not (public(left) and public(right)):
        return "non_public"
    if left["Date of charge"] != right["Date of charge"]:
        return "other_day"
    if not left["Vendor finish"] or not right["Vendor start"]:
        return "missing_time"
    when, end = timestamp(left, "Vendor finish"), timestamp(right, "Vendor start")
    if not when or not end or end <= when:
        return "ambiguous_or_unordered_time"
    try:
        u, a = network.snap(point(left), radius=600)
        v, b = network.snap(point(right), radius=600)
    except ValueError as exc:
        if "No suitable junction" not in str(exc):
            raise
        return "snap"
    req = localize(
        Trip(conditions=None, curve="id4", battery=PACK, departure=when.isoformat()),
        network.coords[u],
    )
    driver = Driving(req)
    path = network.route(u, v, driver.time, bounds=driver.lower_weights("time"))
    if not math.isfinite(path.weight):
        return "disconnected"
    network.check_path(u, v, path.arcs)
    arcs = network.arcs[path.arcs]
    if arcs["dm"].sum() < 50000:
        return "under_5_km"
    # Hold the selected roads fixed. The station-to-station check excludes
    # charging and connector access. Starting full isolates the drive.
    plan = (Leg(None, PACK, "normal", path.arcs, None),)
    result = Simulation(network, driver).run(plan)
    heating = Driving(replace(req, hvac_kw=HEATING))
    return {
        "gap": (end - when).total_seconds() / 60,
        "minutes": result["minutes"],
        "p95": result["p95"],
        "km": result["km"],
        "max_snap_m": max(a, b),
        "kwh": result["kwh"],
        "heating_kwh": float(cost(heating.energy["normal"], arcs).sum()),
        "nominal_kwh": result["km"] * PACK / (250 * 1.609344),
        "factor": driver.factor,
    }


def driving(network, rows, sessions):
    times, energy = [], []
    excluded, without_energy = Counter(), Counter()
    for (a, b), (first, last) in zip(pairwise(rows), pairwise(sessions), strict=True):
        info = journey(network, a, b)
        if isinstance(info, str):
            excluded[info] += 1
            continue
        times.append(info)
        if not (isinstance(first, Session) and isinstance(last, Session)):
            without_energy["missing_session"] += 1
            continue
        demand = first.target - last.initial
        if demand <= 0:
            without_energy["nonpositive"] += 1
            continue
        energy.append(dict(info, implied_kwh=demand))
    if not times or not energy:
        raise ValueError("No matching time or energy observations")
    return {
        "excluded": dict(excluded),
        "between_stops": {
            "pairs": len(times),
            "routed_km": round(sum(r["km"] for r in times), 4),
            "max_snap_m": round(max(r["max_snap_m"] for r in times), 3),
            "gap_minutes": sum(r["gap"] for r in times),
            "minutes": error([r["gap"] for r in times], [r["minutes"] for r in times]),
            "within_p95": sum(r["gap"] <= r["p95"] for r in times),
        },
        "energy": {
            "excluded": dict(without_energy),
            "pairs": len(energy),
            "routed_km": round(sum(r["km"] for r in energy), 4),
            "implied_kwh": round(sum(r["implied_kwh"] for r in energy), 6),
            "predictions": {
                k: error([r["implied_kwh"] for r in energy], [r[k] for r in energy])
                for k in ("nominal_kwh", "kwh", "heating_kwh")
            },
            "within_q": sum(r["implied_kwh"] <= r["kwh"] * r["factor"] for r in energy),
        },
    }


def run(graph, output):
    folder = Path("data/raw/id4")
    folder.mkdir(parents=True, exist_ok=True)
    for name, (file, digest) in FILES.items():
        download(folder / name, URL + file + "/content", digest)
    with (folder / "trip.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if [r["Date of charge"] for r in rows] != sorted(r["Date of charge"] for r in rows):
        raise ValueError("Expected source in date order")
    sessions = [session(r) for r in rows]
    network = Network(graph, landmarks=graph / "landmarks")
    if not network.terrain or not network.calibrated:
        raise ValueError("Require calibrated road graph with terrain")
    report = {
        "doi": DOI,
        "sha256": {k: v[1] for k, v in FILES.items()},
        "rows": len(rows),
        "graph": network.stats,
        "curve": "id4",
        "pack_kwh": PACK,
        "efficiency": EFFICIENCY,
        "peak_kw": PEAK,
        "hvac_kw": HEATING,
        "reach": Trip.reach,
        "seed": Trip.seed,
        "samples": Trip.samples,
        "charging": charging(sessions),
        **driving(network, rows, sessions),
    }
    output.parent.mkdir(exist_ok=True, parents=True)
    text = json.dumps(report, indent=2, allow_nan=False)
    output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/id4-field.json"))
    args = parser.parse_args()
    run(args.graph, args.output)
