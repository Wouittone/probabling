"""Local travel-time calibration on independent vehicles in Michigan's VED.

Use only times, speeds and cropped endpoints for the traffic sample.
Coordinates and grouping keys stay in memory and never enter the results.
The EV panel is reserved for evaluation, including all of its later trips.
"""

import argparse
import json
import math
import subprocess
import zlib
from array import array
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from field import CUTOFF, FOLDER, SOURCE, START, Fragment, fragments, predict, sources
from openpyxl import load_workbook

from probabling.continent.graph import Network

CALIBRATE = datetime(2018, 5, 1)


def traffic_fragment(samples):
    readings = np.frombuffer(samples, dtype=np.float64).reshape(-1, 5)
    if len(readings) < 2 or not np.isfinite(readings).all():
        return "missing"
    readings = readings[readings[:, 1].argsort(kind="stable")]
    day, stamp, y, x, speed = readings.T
    dt = np.diff(stamp) / 1000
    if np.any((dt <= 0) | (dt > 15)):
        return "cadence"
    if np.any((speed < 0) | (speed > 180)):
        return "invalid_speed"
    km = float((speed[:-1] + speed[1:]) @ dt / 7200)
    if km < 2:
        return "short"
    return Fragment(
        START + timedelta(days=float(day[0] - 1)),
        (float(y[0]), float(x[0])),
        (float(y[-1]), float(x[-1])),
        float(dt.sum() / 60),
        km,
        math.nan,
        math.nan,
    )


def partition(vehicle, when):
    # Hold out complete vehicles, then test only on their later drives.
    if zlib.crc32(vehicle) % 5 == 0:
        return "unseen" if when >= CUTOFF else None
    if when < CALIBRATE:
        return "fit"
    return "calibrate" if when < CUTOFF else None


def records():
    book = load_workbook(FOLDER / "cars.xlsx", read_only=True)
    electric = {str(r[0]).encode() for r in book.active.values if r[1] == "EV"}
    book.close()
    if len(electric) != 3:
        raise ValueError("Unexpected battery EV count")
    trips = defaultdict(lambda: array("d"))
    for archive in ["week1.7z", "week2.7z"]:
        with subprocess.Popen(
            ["7z", "x", "-so", FOLDER / archive], stdout=subprocess.PIPE
        ) as proc:
            for line in proc.stdout:
                day, vehicle, key, time, y, x, speed, _ = line.split(b",", 7)
                if vehicle in electric or day == b"DayNum":
                    continue
                # A deterministic quarter sample of trip keys bounds route
                # computation without sampling individual sensor readings.
                if zlib.crc32(vehicle + b"/" + key) % 4:
                    continue
                trips[vehicle, key].extend(map(float, (day, time, y, x, speed)))
            if proc.wait():
                raise RuntimeError(f"Unable to decode {archive}")
    excluded = Counter()
    groups = defaultdict(list)
    vehicles = defaultdict(set)
    for (vehicle, _), row in trips.items():
        trip = traffic_fragment(row)
        if isinstance(trip, str):
            excluded[trip] += 1
            continue
        subset = partition(vehicle, trip.when)
        if subset is None:
            excluded["outside_partition"] += 1
            continue
        vehicles[subset].add(vehicle)
        groups[subset].append(trip)
    if vehicles["unseen"] & (vehicles["fit"] | vehicles["calibrate"]):
        raise ValueError("Vehicle leakage")
    return groups, {k: len(v) for k, v in vehicles.items()}, dict(excluded)


def stratum(row):
    # Only quantities known at prediction time. Use modeled route pace,
    # modeled duration, and broad commuting hours on weekdays.
    pace = 60 * row["km"] / row["minutes"]
    speed = int(np.searchsorted([30, 50, 75], pace))
    duration = int(np.searchsorted([5, 10, 20], row["minutes"]))
    return (speed, duration, row["peak"])


def calibration(fit, calibration_rows):
    """Fit robust local scales, then calibrate a one-sided upper bound."""
    if not fit:
        raise ValueError("No matching traffic observations in the fit period")
    ratios = defaultdict(list)
    global_ratio = float(np.median([r["obs_min"] / r["minutes"] for r in fit]))
    for r in fit:
        ratios[stratum(r)].append(r["obs_min"] / r["minutes"])
    # Pool sparse strata with the equivalent of 20 global observations.
    scales = {
        key: (
            (len(values) * float(np.median(values)) + 20 * global_ratio)
            / (len(values) + 20)
        )
        for key, values in ratios.items()
    }

    def factor(row):
        return scales.get(stratum(row), global_ratio)

    scores = sorted(r["obs_min"] / (r["p95"] * factor(r)) for r in calibration_rows)
    rank = math.ceil(0.95 * (len(scores) + 1))
    if rank > len(scores):
        raise ValueError("At least 19 calibration drives are required")
    return (
        factor,
        scores[rank - 1],
        {
            "pooled_ratio": round(global_ratio, 6),
            "upper_multiplier": round(scores[rank - 1], 6),
            "rank": rank,
            "strata": len(scales),
        },
    )


def score(rows, factor, upper):
    y = np.array([r["obs_min"] for r in rows])
    point = np.array([r["minutes"] * factor(r) for r in rows])
    bound = np.array([r["p95"] * factor(r) * upper for r in rows])
    return {
        "mae_minutes": round(float(np.abs(point - y).mean()), 4),
        "bias_minutes": round(float((point - y).mean()), 4),
        "mean_p95_minutes": round(float(bound.mean()), 4),
        "p95_coverage": round(float((bound >= y).mean()), 4),
        "p95_pinball_minutes": round(
            float(np.maximum(0.95 * (y - bound), 0.05 * (bound - y)).mean()), 4
        ),
    }


def run(graph):
    sources()
    groups, vehicles, excluded = records()
    print("Traffic sample", {k: len(v) for k, v in groups.items()}, flush=True)
    ev, _ = fragments()
    groups["ev"] = [trip for trip in ev if trip.when >= CUTOFF]
    net = Network(graph)
    routed = defaultdict(list)
    failures = Counter()
    for subset in ["fit", "calibrate", "unseen", "ev"]:
        for i, trip in enumerate(groups[subset]):
            if i % 500 == 0:
                print(subset, i, len(groups[subset]), flush=True)
            row = predict(net, trip)
            if isinstance(row, str):
                failures[(subset + "/" + row)] += 1
                continue
            t = trip.when
            row["peak"] = t.weekday() < 5 and (7 <= t.hour < 10 or 15 <= t.hour < 19)
            routed[subset].append(row)
    factor, upper, params = calibration(routed["fit"], routed["calibrate"])
    result = {
        "source": f"gsoh/VED@{SOURCE}",
        "graph": net.stats,
        "terrain": net.terrain,
        "first_calibration_day": CALIBRATE.date().isoformat(),
        "first_test_day": CUTOFF.date().isoformat(),
        "traffic_vehicles_before_matching": vehicles,
        "excluded_traffic_fragments": excluded,
        "routing_exclusions": dict(failures),
        "routed": {k: len(v) for k, v in routed.items()},
        "fit": params,
    }
    for key in ["unseen", "ev"]:
        rows = routed[key]
        result[key] = {
            "observed_km": round(sum(r["obs_km"] for r in rows), 1),
            "observed_mean_minutes": round(
                float(np.mean([r["obs_min"] for r in rows])), 4
            ),
            "default": score(rows, lambda r: 1, 1),
            "local": score(rows, factor, upper),
        }
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--output", type=Path, default=Path("benchmarks/local-traffic.json"))
    args = p.parse_args()
    result = json.dumps(run(args.graph), indent=2, allow_nan=False)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(result + "\n")
    print(result)
