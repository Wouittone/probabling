"""Reproduce the compact aggregate priors and out-of-sample component checks."""

import csv
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from openpyxl import load_workbook

from probabling.charging import CURVES
from probabling.continent.calibration import bins as time_bins
from probabling.continent.calibration import (
    calibrated_cdf,
    posterior,
    ratio_bin,
    rolling_kwh_per_km,
)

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
    mass = {}
    for r in rows:
        key = r[header.index("Test Vehicle ID")]
        if key in matching and r[header.index("Test Veh Configuration #")] == 0:
            coeff[matching[key]] = [r[i] for i in columns]
            mass[matching[key]] = round(
                r[header.index("Equivalent Test Weight (lbs.)")] * 0.45359237, 2
            )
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
    return {
        "abc": coeff,
        "test_kg": mass,
        "offset": residual.mean(axis=0).round(8).tolist(),
    }, report


def local_histograms(ratio):
    """Preserve station columns when pooling observations by hour."""
    data = ratio.reshape(-1, 24, 12, 1026)
    hist = np.zeros((24, 1026, 65), dtype=np.int32)
    for hour in range(24):
        idx = ratio_bin(data[:, hour])
        np.add.at(hist[hour], (np.arange(1026), idx), 1)
    return hist


def choose_mass(speed):
    # All choices precede June. Estimate the reference pace on the first 15
    # weekdays as well, so it cannot leak the next eight days of speeds.
    reference = np.quantile(speed[: 15 * 288], 0.9, axis=0)
    ratio = np.maximum(1, reference / speed[: 23 * 288])
    early = local_histograms(ratio[: 15 * 288])
    later = local_histograms(ratio[15 * 288 :])
    global_counts = early.sum(axis=1)
    base = (global_counts.sum(axis=0) + 1) / (global_counts.sum() + 65)
    hourly = posterior(global_counts, base, 2 * 12 * 1026)
    empirical_cdf = later.cumsum(axis=2) / (8 * 12)
    # Differences in discrete ranked probability score equal differences
    # in mean squared errors against the empirical CDF at each cutoff.
    scores = {}
    for mass in (1, 3, 6, 12, 24, 48, 96, 192, 384):
        local = posterior(early, hourly[:, None, :], mass)
        scores[mass] = float(np.mean((local.cumsum(axis=2) - empirical_cdf) ** 2))
    mass = min(scores, key=scores.get)
    cdf = posterior(early, hourly[:, None, :], mass).cumsum(axis=2)
    bins = time_bins()
    weight = np.histogram(ratio[: 15 * 288], bins, weights=ratio[: 15 * 288])[0]
    means = np.divide(
        weight,
        global_counts.sum(axis=0),
        out=(bins[:-1] + bins[1:]) / 2,
        where=global_counts.sum(axis=0) > 0,
    )
    # F(y-) is the probability that a simulated ratio is below the observed
    # value. Its empirical 95th percentile gives a calibrated quantile level.
    validation = ratio[15 * 288 :].reshape(8, 24, 12, 1026)
    indices = np.searchsorted(means, validation)
    left = np.pad(cdf, ((0, 0), (0, 0), (1, 0)))
    ranks = left[np.arange(24)[:, None, None], np.arange(1026), indices]
    cutoff = float(np.quantile(ranks, 0.95, method="higher"))
    return mass, scores, float(np.nextafter(cutoff, 1.0))


def test_local(train, test, hourly, means, mass, cutoff):
    hist = local_histograms(train)
    local = posterior(hist, hourly[:, None, :], mass)
    cdf = local.cumsum(axis=2)
    median = means[np.argmax(cdf >= 0.5, axis=2)]
    p95 = means[np.argmax(cdf >= 0.95, axis=2)]
    prob = local[:, :, means <= 1.5].sum(axis=2)
    adjusted = calibrated_cdf(local, cutoff)
    adjusted_p95 = means[np.argmax(adjusted >= 0.95, axis=2)]
    adjusted_prob = adjusted[:, :, np.searchsorted(means, 1.5, side="right") - 1]
    data = test.reshape(-1, 24, 12, 1026)
    return {
        "per_station_hour_training_windows": int(hist[0, 0].sum()),
        "prior_mass": mass,
        "raw_cutoff_for_p95": cutoff,
        "adjusted_p95_coverage": float((data <= adjusted_p95[:, None, :]).mean()),
        "adjusted_brier_1.5": float(
            np.mean(((data <= 1.5) - adjusted_prob[:, None, :]) ** 2)
        ),
        "delay_ratio_mae": float(np.abs(data - median[:, None, :]).mean()),
        "p95_coverage": float((data <= p95[:, None, :]).mean()),
        "brier_1.5": float(np.mean(((data <= 1.5) - prob[:, None, :]) ** 2)),
    }


def traffic():
    # Caltrans PeMS District 7, weekdays May and June 2012. 12 five-minute
    # observations per hour. Relative delays avoid treating mph as km/h.
    with ZipFile(DATA / "pems.zip") as z, z.open("PeMSD7_V_1026.csv") as f:
        speed = np.loadtxt(f, delimiter=",")
    if speed.shape != (44 * 288, 1026) or np.any(speed <= 0):
        raise ValueError("Unexpected PeMS input")
    mass, scores, cutoff = choose_mass(speed)
    ff = np.quantile(speed[: 23 * 288], 0.9, axis=0)
    ratio = np.maximum(1, ff / speed).reshape(44, 24, -1)
    train, test = ratio[:23], ratio[23:]
    # 64 bins spaced evenly on log slowdown, plus a point mass at free flow.
    bins = time_bins()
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
        "validation_cdf_mse": scores,
        "station_hour": test_local(train, test, prob, means, mass, cutoff),
        "p95_coverage": float(np.mean(coverage)),
        "delay_ratio_mae": float(np.mean(mae)),
        "constant_mae": float(np.mean(flat)),
        "brier_1.5": float(np.mean(brier)),
        "constant_brier_1.5": float(np.mean(static)),
    }
    fit = {
        "prior_mass": mass,
        "tail_cutoff": cutoff,
        "ratios": means.round(6).tolist(),
        "probabilities": prob.round(10).tolist(),
    }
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
