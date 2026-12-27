"""Offline field check using the three battery EVs in Michigan's VED panel.

Only aggregate diagnostics are written. Device keys and start/end coordinates
are used in memory for grouping and routing the public, cropped fragments.
"""

import argparse
import json
import math
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from statistics import NormalDist

import numpy as np
from openpyxl import load_workbook

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import Network
from probabling.continent.search import Leg
from probabling.continent.simulate import Simulation
from probabling.model import SIGMA

SOURCE = "6baa4963782d515a67d32a5490bd5d11f5d9bf0d"
FOLDER = Path("data/raw/ved")
FILES = {
    "cars.xlsx": (
        "VED_Static_Data_PHEV%26EV.xlsx",
        "e0f2b4d7a360074c17fd00068d8d8bf898f0e650f0cdda43c7e10883f6bf9340",
    ),
    "week1.7z": (
        "VED_DynamicData_Part1.7z",
        "44d53754fd39e196171ec09f123604375d0248d5c06a97d6695ef0e22a948c61",
    ),
    "week2.7z": (
        "VED_DynamicData_Part2.7z",
        "a235c894e619a9e06b6c28c6e68593e26f4b168265cd2c45a0f3a43e646bc701",
    ),
}
START = datetime(2017, 11, 1)
CUTOFF = datetime(2018, 7, 1)
Z95, Z999 = [NormalDist().inv_cdf(p) for p in (0.95, 0.999)]


@dataclass(frozen=True)
class Fragment:
    when: datetime
    origin: tuple
    destination: tuple
    minutes: float
    km: float
    kwh: float
    temp: float


def integrate(records):
    # VED logs voltage in V, charging current positive in A and time in ms.
    # Use net battery energy including regenerative braking and accessories.
    day, stamp, y, x, speed, temp, current, voltage = np.asarray(records).T[:8]
    if len(day) < 2:
        return "singleton"
    if not all(
        np.all(np.isfinite(v)) for v in (day, stamp, y, x, speed, current, voltage)
    ):
        return "missing"
    dt = np.diff(stamp) / 1000
    if np.any((dt <= 0) | (dt > 15)):
        return "cadence"
    if np.any((speed < 0) | (speed > 180) | (voltage <= 0)):
        return "invalid_sensor"
    km = float((speed[:-1] + speed[1:]) @ dt / 7200)
    if km < 2:
        return "short"
    power = -current * voltage / 1000
    kwh = float((power[:-1] + power[1:]) @ dt / 7200)
    if kwh <= 0:
        return "no_net_draw"
    return Fragment(
        START + timedelta(days=float(day[0] - 1)),
        (float(y[0]), float(x[0])),
        (float(y[-1]), float(x[-1])),
        float(dt.sum() / 60),
        km,
        kwh,
        float(np.nanmedian(temp)) if np.isfinite(temp).any() else math.nan,
    )


def battery_records():
    """Keep grouping keys and measurements in memory for local evaluation."""
    book = load_workbook(FOLDER / "cars.xlsx", read_only=True)
    ids = {str(r[0]).encode() for r in book.active.values if r[1] == "EV"}
    book.close()
    if len(ids) != 3:
        raise ValueError("Unexpected VED vehicle metadata")
    trips = defaultdict(list)
    for archive in ["week1.7z", "week2.7z"]:
        # Stream the two solid archives without writing uncompressed traces.
        with subprocess.Popen(
            ["7z", "x", "-so", FOLDER / archive], stdout=subprocess.PIPE
        ) as process:
            for line in process.stdout:
                if line.split(b",", 2)[1] not in ids:
                    continue
                row = line.split(b",")
                trips[row[1], row[2]].append(
                    tuple(float(row[j]) for j in (0, 3, 4, 5, 6, 10, 15, 17, 13, 14))
                )
            if process.wait():
                raise RuntimeError(f"Unable to decode {archive}")
    for (vehicle, _), group in trips.items():
        yield vehicle, sorted(group, key=lambda x: x[1])


def fragments():
    count = Counter()
    usable = []
    for _, group in battery_records():
        reading = integrate(group)
        if isinstance(reading, str):
            count[reading] += 1
        else:
            usable.append(reading)
    return usable, count


def sources():
    from observations import download

    FOLDER.mkdir(parents=True, exist_ok=True)
    for file, (item, digest) in FILES.items():
        link = f"https://raw.githubusercontent.com/gsoh/VED/{SOURCE}/Data/{item}"
        download(FOLDER / file, link, digest)


def route(network, fragment):
    try:
        u, d1 = network.snap(fragment.origin, radius=250)
        v, d2 = network.snap(fragment.destination, radius=250)
    except ValueError as exc:
        if "No suitable junction" not in str(exc):
            raise
        return "snap"
    if u == v:
        return "same_junction"
    t = fragment.when
    # The source supplies a fractional day. Treat its clock as local.
    req = Trip(
        conditions=None,
        curve="leaf",
        departure_hour=t.hour + t.minute / 60 + t.second / 3600,
        battery=36,
    )
    driving = Driving(req)
    path = network.route(u, v, driving.time)
    if not math.isfinite(path.weight):
        return "disconnected"
    network.check_path(u, v, path.arcs)
    return driving, path.arcs, max(d1, d2)


def predict(network, fragment):
    match = route(network, fragment)
    if isinstance(match, str):
        return match
    driving, arcs, snap = match
    req = driving.req
    leg = Leg(None, req.battery, "normal", arcs, None)
    ev = Simulation(network, driving).run((leg,))
    return {
        "train": fragment.when < CUTOFF,
        "max_snap_m": snap,
        "temp": fragment.temp,
        "obs_min": fragment.minutes,
        "obs_km": fragment.km,
        "obs_kwh": fragment.kwh,
        "km": ev["km"],
        "kwh": ev["kwh"],
        "minutes": ev["minutes"],
        "p95": ev["p95"],
    }


def errors(predicted, observed):
    diff = np.abs(predicted - observed)
    return {
        "mae": round(float(diff.mean()), 4),
        "abs_error_pct_median": round(float(100 * np.median(diff / observed)), 2),
        "sum_abs_error_pct": round(float(100 * diff.sum() / observed.sum()), 2),
        "bias_pct": round(float(100 * (predicted.sum() / observed.sum() - 1)), 2),
    }


def coverage(predicted, observed):
    return round(float(np.mean(observed <= predicted)), 4)


def energy_report(obs, mean, scale, sigma):
    scaled = mean * scale
    return {
        **errors(scaled, obs),
        "p95_coverage": coverage(scaled * np.exp(Z95 * sigma - sigma**2 / 2), obs),
        "q999_coverage": coverage(scaled * np.exp(Z999 * sigma - sigma**2 / 2), obs),
    }


def validate(records):
    a = {name: np.array([r[name] for r in records]) for name in records[0]}
    train = a["train"]
    test = ~train
    if train.sum() < 2 or not test.any():
        raise ValueError("Both fit and evaluation periods need usable fragments")
    # Fit log(observed / predicted) using only pre-July measurements.
    # Convert the fitted log mean into an arithmetic mean multiplier.
    log_ratio = np.log(a["obs_kwh"][train] / a["kwh"][train])
    sigma = float(log_ratio.std())
    scale = math.exp(float(log_ratio.mean()) + sigma**2 / 2)
    # A local travel-time benchmark. Estimate minutes per km on the
    # calibration period, then multiply by the routed distance in evaluation.
    minutes_km = a["obs_min"][train].sum() / a["obs_km"][train].sum()
    energy_km = a["obs_kwh"][train].sum() / a["obs_km"][train].sum()
    delay_ratio = a["obs_min"][train] / a["minutes"][train]
    time_scale = float(delay_ratio.mean())
    tail_scale = float(np.quantile(delay_ratio, 0.95, method="higher"))
    km = a["km"][test]
    actual = a["obs_min"][test]
    energy = a["obs_kwh"][test]
    predicted = a["kwh"][test]
    minutes = a["minutes"][test]
    return {
        "train": int(train.sum()),
        "test": int(test.sum()),
        "test_measured_km": round(float(a["obs_km"][test].sum()), 1),
        "test_max_snap_m_p95": round(
            float(np.quantile(a["max_snap_m"][test], 0.95)), 1
        ),
        "temp_median_c_train_test": [
            round(float(np.nanmedian(a["temp"][mask])), 1) for mask in [train, test]
        ],
        "distance_km": errors(km, a["obs_km"][test]),
        "fit": {
            "consumption_factor": round(scale, 6),
            "energy_sigma": round(sigma, 6),
            "minutes_factor": round(time_scale, 6),
            "minutes_p95_factor": round(tail_scale, 6),
            "minutes_per_km": round(float(minutes_km), 6),
            "kwh_per_km": round(float(energy_km), 6),
        },
        "minutes": {
            "constant_pace": errors(km * minutes_km, actual),
            "default": {
                **errors(minutes, actual),
                "p95_coverage": coverage(a["p95"][test], actual),
            },
            "local_fit": {
                **errors(minutes * time_scale, actual),
                "p95_coverage": coverage(minutes * tail_scale, actual),
            },
        },
        "battery_kwh": {
            "constant_rate": errors(km * energy_km, energy),
            "default": energy_report(energy, predicted, 1, SIGMA),
            "local_fit": energy_report(energy, predicted, scale, sigma),
        },
    }


def run(graph):
    sources()
    trips, excluded = fragments()
    n = Network(graph)
    routed = []
    for fragment in trips:
        result = predict(n, fragment)
        if isinstance(result, str):
            excluded[result] += 1
        else:
            routed.append(result)
    # Agreement on distance is a sensitivity check, not a way to remove
    # errors from the primary result. Recorded path choice is unknown.
    similar = [r for r in routed if abs(r["km"] / r["obs_km"] - 1) <= 0.10]
    return {
        "source": f"gsoh/VED@{SOURCE}",
        "graph": n.stats,
        "terrain": n.terrain,
        "vehicle": "2013 Nissan Leaf fragments compared to Leaf 40 kWh preset",
        "first_test_day": CUTOFF.date().isoformat(),
        "total": len(routed) + sum(excluded.values()),
        "excluded": dict(excluded),
        "all_routed": validate(routed),
        "distance_within_10pct": validate(similar),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    parser.add_argument("--output", type=Path, default=Path("benchmarks/field.json"))
    args = parser.parse_args()
    summary = json.dumps(run(args.graph), indent=2, allow_nan=False)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(summary + "\n")
    print(summary)
