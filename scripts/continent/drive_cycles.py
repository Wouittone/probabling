"""Audit transient energy on public EPA cycles and North American EV labels."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from calibrate import VEHICLES
from observations import VALIDATION, download
from transfer import CYCLES, SOURCES, key, labels, predict, road_loads

from probabling.continent.calibration import model
from probabling.continent.driving import AC_EFFICIENCY

SCHEDULES = {
    "uddscol.txt": (
        "https://www.epa.gov/sites/default/files/2015-10/uddscol.txt",
        "cc9f3edf2f0626976a6552d9f5c88867e1805ed3f321df9ec943a3e0353687b6",
    ),
    "hwycol.txt": (
        "https://www.epa.gov/sites/default/files/2015-10/hwycol.txt",
        "e48e278a40312dfe84d31b5f448b601e7046c72487a6a20d3db1d4f85fb3e10a",
    ),
}
PAIRED = {
    "2022.xlsx": (
        "https://www.epa.gov/system/files/documents/2023-06/22-testcar-2023-06-13.xlsx",
        "857edfa5d344660f9f401afbe68d9007f0102bd3292a735d2ba3b0750ad62111",
    ),
    "2023.xlsx": (
        "https://www.epa.gov/system/files/documents/2024-05/23-testcar-2024-05-17_0.xlsx",
        "985fc3090c1e913168ab8147b9173735e25b7bc5b086ea4df60dd659de9c030e",
    ),
}
UNSEEN = {
    "2027.xlsx": (
        "https://www.epa.gov/system/files/documents/2026-11/27-testcar-2026-11-24.xlsx",
        "7269b6bae4ca58bddd2d805a46408d034e70523ca81257d5daa065bbdc69e454",
    ),
}
MPS_PER_MPH = 0.44704
NEWTON_PER_LBF = 4.448221615


def schedule(path):
    t, mph = np.loadtxt(path, skiprows=2, unpack=True)
    if (
        not np.array_equal(t, np.arange(len(t)))
        or not np.isfinite(mph).all()
        or np.any(mph < 0)
        or mph[0] != 0
        or mph[-1] != 0
        or not np.any(mph)
    ):
        raise ValueError(
            f"Expected a one-second driving cycle starting and ending at rest in {path}"
        )
    return mph


def distance_km(mph):
    return float(np.trapezoid(mph) * MPS_PER_MPH / 1000)


def work(mph, abc, kg):
    """Return wheel joules per second including changes in kinetic energy."""
    a, b, c = abc

    def power(v):
        return (a + v * (b + c * v)) * NEWTON_PER_LBF * v * MPS_PER_MPH

    start, end = mph[:-1], mph[1:]
    # With linear interpolation over one second, road-load power is a
    # cubic polynomial. Simpson's rule integrates it exactly.
    resistance = (power(start) + 4 * power((start + end) / 2) + power(end)) / 6
    kinetic = 0.5 * kg * MPS_PER_MPH**2 * (end**2 - start**2)
    return resistance + kinetic


def cycle_energy(mph, abc, kg):
    """Grid kWh/100 km. Include auxiliary power at rest and during braking."""
    joules = work(mph, abc, kg)
    traction = np.where(joules < 0, 0.60 * joules, joules / 0.90)
    pack = float((traction + 700).sum()) / 3_600_000
    return 100 * pack / distance_km(mph) / AC_EFFICIENCY


def calibrate(cycles, fit):
    """One scale per schedule, fit only to the same four 2024 vehicles."""
    rows = labels(("2024",))
    observed = {}
    raw = {}
    for car, (_, name) in VEHICLES.items():
        (rating,) = [r for group in rows.values() for r in group if r[1] == name]
        observed[car] = list(rating[2:])
        raw[car] = [
            cycle_energy(mph, fit["abc"][car], fit["test_kg"][car]) for mph in cycles
        ]
    truth = np.array(list(observed.values()))
    values = np.array(list(raw.values()))
    ratios = truth / values
    factors = ratios.mean(axis=0)
    loo = values * (ratios.sum(axis=0) - ratios) / (len(ratios) - 1)
    return {
        "labels": observed,
        "raw": raw,
        "scale": factors.tolist(),
        "leave_one_out_mape_pct": (100 * abs(loo / truth - 1).mean(axis=0)).tolist(),
    }


def match(cycles, fit, scales, loads, ratings):
    rows = []
    for k in sorted(loads.keys() & ratings.keys()):
        if len(loads[k]) != 1 or len(ratings[k]) != 1:
            continue
        us = next(iter(loads[k]))
        if any(c is None or not np.isfinite(c) for c in us) or us[3] <= 0:
            continue
        abc, kg = us[:3], us[3] * 0.45359237
        make, name, city, highway = ratings[k][0]
        row = {
            "year": k[0],
            "make": make.strip(),
            "model": name.strip(),
            "a": abc[0],
            "b": abc[1],
            "c": abc[2],
            "kg": round(kg, 6),
            "city": city,
            "highway": highway,
        }
        raw = np.array([cycle_energy(mph, abc, kg) for mph in cycles])
        for method, estimate in [
            ("proxy", predict(abc, fit)),
            ("raw", raw),
            ("adjusted", raw * scales),
        ]:
            for label, amount in zip(CYCLES, estimate, strict=True):
                row[method + "_" + label] = round(float(amount), 6)
        rows.append(row)
    return rows


def metrics(rows):
    if not rows:
        return {"rows": 0}
    names = [key(r["year"], r["make"], r["model"])[1:] for r in rows]
    distinct = sorted(set(names))
    groups = np.array([distinct.index(name) for name in names])
    report = {"rows": len(rows), "names": len(distinct)}
    actual = np.array([[r[k] for k in CYCLES] for r in rows])
    errors = {}
    for method in ("proxy", "raw", "adjusted"):
        estimate = np.array([[r[method + "_" + k] for k in CYCLES] for r in rows])
        residual = estimate - actual
        errors[method] = 100 * np.abs(residual / actual)
        report[method] = {
            "bias": residual.mean(axis=0).round(4).tolist(),
            "mae": np.abs(residual).mean(axis=0).round(4).tolist(),
            "mape_pct": errors[method].mean(axis=0).round(4).tolist(),
            "worst_abs_pct": errors[method].max(axis=0).round(4).tolist(),
        }
    diff = errors["adjusted"] - errors["proxy"]
    report["closer_with_adjustment"] = (diff < 0).sum(axis=0).tolist()
    # Resample entire nameplates to keep observations across years together.
    n = len(distinct)
    rng = np.random.default_rng(20261227)
    selection = rng.integers(0, n, size=(10000, n))
    by_name = np.zeros((n, 2))
    np.add.at(by_name, groups, diff)
    reps = (
        by_name[selection].sum(axis=1)
        / np.bincount(groups)[selection].sum(axis=1)[:, None]
    )
    report["paired_mape_delta_p025_p975"] = (
        np.percentile(reps, [2.5, 97.5], axis=0).round(4).tolist()
    )
    return report


def run(output):
    VALIDATION.mkdir(exist_ok=True, parents=True)
    for name, (url, digest) in (SOURCES | UNSEEN | PAIRED | SCHEDULES).items():
        download(VALIDATION / name, url, digest)
    cycles = [schedule(VALIDATION / path) for path in SCHEDULES]
    fit = model()["energy"]
    calibration = calibrate(cycles, fit)
    fresh_years = {int(Path(f).stem) for f in UNSEEN}
    earlier = {int(Path(f).stem) for f in PAIRED}
    years = fresh_years | {2025, 2026} | earlier
    loads = road_loads(SOURCES | UNSEEN, include_mass=True)
    loads.update(road_loads(PAIRED, include_mass=True, paired_tests=True))
    ratings = labels({str(y) for y in years})
    rows = match(cycles, fit, calibration["scale"], loads, ratings)
    old = [r for r in rows if r["year"] in (2025, 2026)]
    fresh = [r for r in rows if r["year"] in fresh_years]
    familiar = {key(r["year"], r["make"], r["model"])[1:] for r in old}
    for group in labels(("2024",)).values():
        for make, name, *_ in group:
            if name in {model_name for _, model_name in VEHICLES.values()}:
                familiar.add(key(2024, make, name)[1:])
    other = [
        r for r in fresh if key(r["year"], r["make"], r["model"])[1:] not in familiar
    ]
    report = {
        "unit": "grid kWh/100 km",
        "columns": list(CYCLES),
        "cycle_seconds": [len(mph) - 1 for mph in cycles],
        "cycle_km": [distance_km(mph) for mph in cycles],
        "calibration_2024": calibration,
        "previously_evaluated_years": metrics(old),
        "additional_years": metrics(fresh),
        "additional_years_excluding_familiar_names": metrics(other),
        "earlier_paired_tests": metrics([r for r in rows if r["year"] in earlier]),
        "by_year": {
            year: metrics([r for r in rows if r["year"] == year])
            for year in sorted(years)
        },
    }
    output.mkdir(exist_ok=True, parents=True)
    with (output / "cycles.csv").open("w") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    text = json.dumps(report, indent=2, allow_nan=False) + "\n"
    (output / "cycles.json").write_text(text)
    print(text)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=Path("benchmarks"))
    run(p.parse_args().out)
