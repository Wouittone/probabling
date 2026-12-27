"""Transfer the Leaf speed model to published Arizona constant-speed tests."""

import json
from pathlib import Path

import numpy as np

from probabling.continent.calibration import consumption

# Shirk and Wishart (2015), SAE 2015-01-1190, Table 2 and Figure 18.
# Each group contains two 2012 Leafs. The group mean ranges in Figure 18
# are rounded to whole miles. Use that precision at all three speeds.
RANGES = {"ACL2": [82, 55, 44], "DCFC": [70, 51, 41]}
# Individual 45 mph observations (range in miles, energy in kWh).
TRACK = {
    "new": [(105.9, 21.3), (102.6, 20.8), (104.3, 21.4), (100.0, 20.8)],
    "50000_miles": [(80.9, 15.4), (82.4, 15.4), (68.9, 14.2), (71.4, 14.0)],
}


def compare():
    mph = np.array([45, 60, 70])
    mi_km = 1.609344
    rates = consumption("leaf", mph * mi_km, 0) * mi_km
    observations = []
    for group, ranges in RANGES.items():
        # Anchoring to measured 45 mph range cancels pack size. This assumes
        # the same energy is available for discharge at each tested speed.
        for i in [1, 2]:
            observations.append(
                {
                    "group": group,
                    "mph": int(mph[i]),
                    "observed_mi": ranges[i],
                    "constant_mi": ranges[0],
                    "modeled_mi": round(float(ranges[0] * rates[0] / rates[i]), 4),
                }
            )

    def error(key):
        actual = np.array([r["observed_mi"] for r in observations])
        diff = np.array([r[key] for r in observations]) - actual
        return {
            "mae_mi": round(float(abs(diff).mean()), 4),
            "mape_pct": round(float(100 * (abs(diff) / actual).mean()), 2),
            "overpredictions": int((diff > 0).sum()),
            "max_overestimate_mi": round(float(diff.max()), 4),
        }

    return {
        "source": "https://doi.org/10.4271/2015-01-1190",
        "leaf_preset_45mph_wh_per_mile": round(float(1000 * rates[0]), 2),
        "observed_45mph_wh_per_mile": {
            name: [round(1000 * e / miles, 2) for miles, e in rows]
            for name, rows in TRACK.items()
        },
        "range_at_50000_miles": observations,
        "constant_rate": error("constant_mi"),
        "speed_dependent": error("modeled_mi"),
    }


if __name__ == "__main__":
    report = json.dumps(compare(), indent=2, allow_nan=False)
    Path("benchmarks/track.json").write_text(report + "\n")
    print(report)
