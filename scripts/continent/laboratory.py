"""External plausibility checks against ANL/TAPS-25/5, Table 8 and appendix."""

import csv
import json
from pathlib import Path

import numpy as np

from probabling.charging import CURVES, EFFICIENCY


def compare():
    with Path("benchmarks/argonne.csv").open() as source:
        lab = list(csv.DictReader(source))
    paired = [r for r in lab if r["min_10_80"]]
    observed = np.array([float(r["min_10_80"]) for r in paired])
    energy = np.array([float(r["dc_kwh_10_80"]) for r in paired])
    peak = np.array([float(r["appendix_peak_kw"]) for r in paired])
    constant = 60 * energy / peak
    cold = np.array(
        [
            float(r["cold_soak_avg_kw_10_80"]) / float(r["avg_kw_10_80"])
            for r in paired
            if r["cold_soak_avg_kw_10_80"]
        ]
    )
    profiles = {}
    for key, curve in CURVES.items():
        limit = max(power for _, power in curve.knots)
        capacity = curve.usable_kwh
        minutes = np.diff(curve.at(500).cumulative([0.1, 0.8, 1])) * capacity
        profiles[key] = {
            "peak_kw": limit,
            "average_over_peak_10_80": 60
            * 0.7
            * capacity
            / (EFFICIENCY * minutes[0] * limit),
            "average_over_peak_10_100": 60
            * 0.9
            * capacity
            / (EFFICIENCY * minutes.sum() * limit),
            "minutes_10_100": float(minutes.sum()),
        }
    # Transfer a shape statistic only. No matches between anonymous lab IDs
    # and makes or trims, no fitting on the Argonne nominal measurements.
    taper = float(np.median([v["average_over_peak_10_80"] for v in profiles.values()]))
    predicted = constant / taper

    def error(minutes):
        return {
            "mae_minutes": float(np.mean(abs(minutes - observed))),
            "mape_percent": float(100 * np.mean(abs(minutes - observed) / observed)),
            "worst_minutes": float(max(abs(minutes - observed))),
        }

    def span(values):
        return [float(min(values)), float(np.median(values)), float(max(values))]

    return {
        "source": "Vartak and Thurston (2025), ANL/TAPS-25/5, DOI 10.2172/3012171",
        "profiles": profiles,
        "lab_10_100": {
            "vehicles": len(lab),
            "minutes_min_median_max": span([float(r["table8_min"]) for r in lab]),
            "average_over_midpoint_peak_min_median_max": span(
                [
                    2
                    * float(r["table8_avg_kw"])
                    / (float(r["table8_peak_low_kw"]) + float(r["table8_peak_high_kw"]))
                    for r in lab
                ]
            ),
        },
        "lab_10_80": {
            "vehicles": len(paired),
            "average_over_peak_assumed": taper,
            "minutes_min_median_max": span(observed),
            "constant_peak": error(constant),
            "median_shape": error(predicted),
            "median_shape_closer": int(
                (abs(predicted - observed) < abs(constant - observed)).sum()
            ),
        },
        "cold_soak": {
            "pairs": len(cold),
            "cold_over_nominal_power_min_median_max": span(cold),
        },
    }


if __name__ == "__main__":
    report = json.dumps(compare(), indent=2, allow_nan=False)
    Path("benchmarks/laboratory.json").write_text(report + "\n")
    print(report)
