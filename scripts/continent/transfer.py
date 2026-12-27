"""Test the frozen 2024 energy model on later US and Canadian EV labels."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from observations import FILES, VALIDATION, download
from openpyxl import load_workbook

from probabling.continent.calibration import model, rolling_kwh_per_km
from probabling.continent.driving import AC_EFFICIENCY

SOURCES = {
    "2025.xlsx": (
        "https://www.epa.gov/system/files/documents/2026-01/25-testcar-2026-01-21.xlsx",
        "f131cbb353d0737874e9d61215ba8055b47e4df845f34072bf77faaf780e9dbc",
    ),
    "2026.xlsx": (
        "https://www.epa.gov/system/files/documents/2026-11/26-testcar-2026-11-24.xlsx",
        "0e2777c9aa98131076d46c6ea2943a0315c904f1b2f28dce2c88765a4baa5d89",
    ),
    "nrc.csv": FILES["nrc.csv"],
}
CYCLES = ("city", "highway")
SPEEDS = np.array([40.0, 100.0])
COEFFICIENTS = (
    "Target Coef A (lbf)",
    "Target Coef B (lbf/mph)",
    "Target Coef C (lbf/mph**2)",
)


def key(year, make, name):
    """Match spelling and trim. Keep '+' because it can change the version."""

    def clean(s):
        return "".join(c for c in s.casefold() if c.isalnum() or c == "+")

    return int(year), clean(make), clean(name)


def road_loads(sources=SOURCES, *, include_mass=False, paired_tests=False):
    loads = defaultdict(set)
    if paired_tests:
        procedures = {"Charge Depleting UDDS", "Charge Depleting Highway"}
    else:
        procedures = {"Multi-Cycle Test (MCT)"}
    available = defaultdict(set)
    for name in sources:
        if not name.endswith(".xlsx"):
            continue
        wb = load_workbook(VALIDATION / name, read_only=True)
        try:
            rows = wb.active.values
            names = next(rows)
            columns = [names.index(c) for c in COEFFICIENTS]
            if include_mass:
                columns.append(names.index("Equivalent Test Weight (lbs.)"))
            for row in rows:
                procedure = row[names.index("Test Procedure Description")]
                if (
                    row[names.index("Test Fuel Type Description")] == "Electricity"
                    and procedure in procedures
                    and row[names.index("Analytically Derived FE?")] == "No"
                ):
                    k = key(
                        row[names.index("Model Year")],
                        row[names.index("Represented Test Veh Make")],
                        row[names.index("Represented Test Veh Model")],
                    )
                    loads[k].add(tuple(row[i] for i in columns))
                    available[k].add(procedure)
        finally:
            wb.close()
    return {k: values for k, values in loads.items() if available[k] == procedures}


def labels(years=("2025", "2026")):
    results = defaultdict(list)
    with (VALIDATION / "nrc.csv").open(encoding="latin-1") as stream:
        for row in csv.reader(stream):
            if row and row[0] in years:
                results[key(*row[:3])].append(
                    (row[1], row[2], float(row[7]), float(row[8]))
                )
    return results


def predict(abc, fit):
    """Predict grid kWh/100 km from the two fixed proxy speeds."""
    moving = rolling_kwh_per_km(abc, SPEEDS)
    return (moving + fit["offset"]) * (100 / AC_EFFICIENCY)


def match(loads, ratings):
    rows = []
    fit = model()["energy"]
    for k in sorted(loads.keys() & ratings.keys()):
        if len(loads[k]) != 1 or len(ratings[k]) != 1:
            continue
        abc = next(iter(loads[k]))
        if any(c is None or not np.isfinite(c) for c in abc):
            continue
        make, name, city, highway = ratings[k][0]
        estimated = predict(abc, fit)
        rows.append(
            {
                "year": k[0],
                "make": make.strip(),
                "model": name.strip(),
                "a": abc[0],
                "b": abc[1],
                "c": abc[2],
                "city": city,
                "highway": highway,
                "estimated_city": round(float(estimated[0]), 6),
                "estimated_highway": round(float(estimated[1]), 6),
            }
        )
    return rows


def metrics(rows, baseline):
    target = np.array([[r[c] for c in CYCLES] for r in rows])
    estimate = np.array([[r["estimated_" + c] for c in CYCLES] for r in rows])

    def errors(values):
        diff = values - target
        return {
            "mae": np.abs(diff).mean(axis=0).round(4).tolist(),
            "mape_pct": (100 * np.abs(diff / target).mean(axis=0)).round(4).tolist(),
            "bias": diff.mean(axis=0).round(4).tolist(),
            "worst_abs_pct": (100 * np.abs(diff / target).max(axis=0))
            .round(4)
            .tolist(),
        }

    return {
        "rows": len(rows),
        "constant": errors(baseline),
        "road_load": errors(estimate),
        "closer_with_road_load": (np.abs(estimate - target) < np.abs(baseline - target))
        .sum(axis=0)
        .tolist(),
    }


def run(output):
    VALIDATION.mkdir(exist_ok=True, parents=True)
    for name, (url, digest) in SOURCES.items():
        download(VALIDATION / name, url, digest)
    loads, ratings = road_loads(), labels()
    rows = match(loads, ratings)
    fit = model()["energy"]
    # The mean of the four fitted 2024 profiles is a fixed comparator.
    baseline = np.mean([predict(abc, fit) for abc in fit["abc"].values()], axis=0)
    latest = {key(r["year"], r["make"], r["model"])[1:]: r for r in rows}
    summary = {
        "unit": "grid kWh/100 km",
        "columns": list(CYCLES),
        "proxy_kmh": SPEEDS.tolist(),
        "baseline": baseline.tolist(),
        "us_model_years": len(loads),
        "canadian_model_years": len(ratings),
        "common_names_and_years": len(loads.keys() & ratings.keys()),
        "all": metrics(rows, baseline),
        "latest_per_name": metrics(list(latest.values()), baseline),
        "by_year": {
            year: metrics([r for r in rows if r["year"] == year], baseline)
            for year in sorted({r["year"] for r in rows})
        },
    }
    output.mkdir(exist_ok=True, parents=True)
    with (output / "transfer.csv").open("w") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    text = json.dumps(summary, indent=2, allow_nan=False) + "\n"
    (output / "transfer.json").write_text(text)
    print(text)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=Path("benchmarks"))
    run(p.parse_args().out)
