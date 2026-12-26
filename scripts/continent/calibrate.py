"""Reproduce the compact aggregate priors and out-of-sample component checks."""

import csv
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from openpyxl import load_workbook

from probabling.charging import CURVES
from probabling.continent.calibration import posterior, rolling_kwh_per_km

DATA = Path("data/raw/validation")
VEHICLES = {
    "ioniq5": ("NE-U267EA136R", "IONIQ 5 Long Range"),
    "model3": ("3D224-649671", "Model 3 Long Range AWD"),
    "id4": ("VW316640473", "ID.4 Pro"),
    "leaf": ("KWB115", "LEAF SV"),
}
# EVKX times from the SOC table, in seconds since plug-in. Fit to sparse
# power breakpoints only, then evaluate time differences.
TIMES = {
    "ioniq5": [138, 1111, 2274],
    "model3": [198, 2146, 4085],
    "id4": [231, 1888, 3751],
    "leaf": [367, 3708, 14751],
}


def charge():
    errors = {}
    for name, c in CURVES.items():
        times = TIMES[name]
        predicted = c.at(350).cumulative([0.1, 0.8, 1]) * c.usable_kwh
        errors[name] = {
            "minutes": np.diff(predicted).round(3).tolist(),
            "reference_seconds": np.diff(times).tolist(),
            "error_seconds": (60 * np.diff(predicted) - np.diff(times))
            .round(2)
            .tolist(),
        }
    return errors


def energy():
    wb = load_workbook(DATA / "2024.xlsx", read_only=True)
    rows = wb.active.values
    header = next(rows)
    columns = [
        header.index(c)
        for c in (
            "Target Coef A (lbf)",
            "Target Coef B (lbf/mph)",
            "Target Coef C (lbf/mph**2)",
        )
    ]
    matching = {key: v for v, (key, _) in VEHICLES.items()}
    coeff = {}
    for r in rows:
        key = r[header.index("Test Vehicle ID")]
        if key in matching and r[header.index("Test Veh Configuration #")] == 0:
            coeff[matching[key]] = [r[i] for i in columns]
    wb.close()
    with (DATA / "nrc.csv").open(encoding="latin-1") as file:
        ratings = {
            r[2]: [float(r[7]), float(r[8])] for r in csv.reader(file) if r[0] == "2024"
        }
    # Ratings are wall kWh/100 km. Assume 90% AC grid-to-pack efficiency.
    observed = np.array([ratings[model] for _, model in VEHICLES.values()]) * 0.009
    cost = np.stack(
        [rolling_kwh_per_km(coeff[v], np.array([40.0, 100.0])) for v in VEHICLES]
    )
    residual = observed - cost
    loo = cost + (residual.sum(axis=0) - residual) / (len(observed) - 1)
    errors = abs(loo - observed) / observed
    report = {
        "leave_one_car_out_mape_percent": (100 * errors.mean(axis=0)).round(3).tolist(),
        "worst_percent": round(float(100 * errors.max()), 2),
        "cars": list(VEHICLES),
    }
    return {"abc": coeff, "offset": residual.mean(axis=0).round(8).tolist()}, report


def traffic():
    # Caltrans PeMS District 7, weekdays May and June 2012. 12 five-minute
    # observations per hour. Relative delays avoid treating mph as km/h.
    with ZipFile(DATA / "pems.zip") as z, z.open("PeMSD7_V_1026.csv") as f:
        speed = np.loadtxt(f, delimiter=",")
    if speed.shape != (44 * 288, 1026) or np.any(speed <= 0):
        raise ValueError("Unexpected PeMS input")
    ff = np.quantile(speed[: 23 * 288], 0.9, axis=0)
    ratio = np.maximum(1, ff / speed).reshape(44, 24, -1)
    train, test = ratio[:23], ratio[23:]
    # 64 bins spaced evenly on log slowdown, plus a point mass at free flow.
    bins = np.r_[1, np.geomspace(1.00001, 32, 65)]
    counts = np.array([np.histogram(train[:, h], bins)[0] for h in range(24)])
    base = (counts.sum(axis=0) + 1) / (counts.sum() + counts.shape[1])
    prob = posterior(counts, base, 2 * 12 * 1026)
    weight = np.histogram(train, bins, weights=train)[0]
    means = np.divide(
        weight,
        counts.sum(axis=0),
        out=(bins[:-1] + bins[1:]) / 2,
        where=counts.sum(axis=0) > 0,
    )
    mae = []
    flat = []
    brier = []
    coverage = []
    static = []
    for h in range(24):
        sample = test[:, h]
        cdf = prob[h].cumsum()
        mae.append(abs(sample - means[np.searchsorted(cdf, 0.5)]).mean())
        flat.append(abs(sample - means[np.searchsorted(base.cumsum(), 0.5)]).mean())
        coverage.append((sample <= means[np.searchsorted(cdf, 0.95)]).mean())
        event = sample <= 1.5
        brier.append(np.mean((event - prob[h, means <= 1.5].sum()) ** 2))
        static.append(np.mean((event - base[means <= 1.5].sum()) ** 2))
    report = {
        "training_windows": train.size,
        "test_windows": test.size,
        "stations": len(ff),
        "p95_coverage": float(np.mean(coverage)),
        "delay_ratio_mae": float(np.mean(mae)),
        "constant_mae": float(np.mean(flat)),
        "brier_1.5": float(np.mean(brier)),
        "constant_brier_1.5": float(np.mean(static)),
    }
    fit = {"ratios": means.round(6).tolist(), "probabilities": prob.round(10).tolist()}
    return fit, report


if __name__ == "__main__":
    fit = {}
    report = {"charging": charge()}
    fit["energy"], report["energy"] = energy()
    fit["traffic"], report["traffic"] = traffic()
    Path("src/probabling/continent/coefficients.json").write_text(
        json.dumps(fit, separators=(",", ":")) + "\n"
    )
    output = json.dumps(report, indent=2) + "\n"
    Path("benchmarks/calibration.json").write_text(output)
    print(output)
