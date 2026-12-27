"""Cross-check warm-pack charging against El Prix sessions on the NAF model pages."""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path
from statistics import median

import numpy as np
from observations import VALIDATION, download

from probabling.charging import CURVES, EFFICIENCY

SITE = "https://www.naf.no/bilguiden/bilmodell/"
FAMILIES = {
    "ioniq5": ("hyundai-ioniq-5", "IONIQ 5 LR"),
    "model3": ("tesla-model-3", "Model 3 Long Range"),
    "id4": ("volkswagen-id-4", "77kWh"),
    "leaf": ("nissan-leaf", "40kWh"),
}
# The pages include a new nonce on each request. Pin the extracted measurements.
DIGEST = "31c52ad6e7f4668968e9663170929ddfc83317db10a68a953e4ef0f79ccaa70d"


def sessions(html, family):
    key = '"chargeTests":'
    offset = html.index(key) + len(key)
    tests, _ = json.JSONDecoder().raw_decode(html[offset:].lstrip())
    for test in tests:
        info = test["context"]
        when = date.fromisoformat(info["testDate"])
        name = " ".join(test["vehicleModelReference"]["name"].split())
        if when.year > 2025 or FAMILIES[family][1] not in name:
            continue
        low, high = test["startPercent"], test["endPercent"]
        minutes = test["measuredTimeTo80PercentMinutes"]
        if not 0 <= low < high == 80 or (minutes is not None and minutes <= 0):
            raise ValueError(f"Unexpected charging window for {name}")
        readings = [
            (soc, test["readings"].get(f"reading{soc:03}"))
            for soc in range(10, 81, 5)
            if low <= soc <= high
        ]
        yield {
            "date": when.isoformat(),
            "id": test["id"],
            "season": info["season"],
            "variant": name,
            "curve": family,
            "from_pct": low,
            "to_pct": high,
            "observed_minutes": minutes,
            "readings": readings,
        }


def source(cache):
    cache.mkdir(parents=True, exist_ok=True)
    records = []
    for family, (slug, _) in FAMILIES.items():
        path = cache / f"{slug}.html"
        download(path, SITE + slug, timeout=60)
        records.extend(sessions(path.read_text(encoding="utf-8"), family))
    records.sort(key=lambda t: (t["date"], t["curve"], t["id"]))
    canonical = json.dumps(
        records, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    found = hashlib.sha256(canonical.encode()).hexdigest()
    if found != DIGEST:
        raise ValueError(
            f"NAF charging data changed. Review measurements first ({found})"
        )
    return records


def error(residuals):
    delta = np.asarray(residuals)
    return {
        "n": len(delta),
        "mae": round(float(abs(delta).mean()), 4),
        "bias": round(float(delta.mean()), 4),
        "max_abs": round(float(abs(delta).max()), 4),
    }


def predict(record):
    curve = CURVES[record["curve"]]
    size = curve.usable_kwh
    low, high = (size * record[f] / 100 for f in ("from_pct", "to_pct"))
    soc, kw = np.asarray(curve.knots).T
    peak = kw.max()
    time = float(curve.at(350).minutes(low, high, size))
    flat = float(60 * (high - low) / (peak * EFFICIENCY))
    valid = [(s, p) for s, p in record["readings"] if p is not None and p > 0]
    x, observed = np.asarray(valid).T
    return {
        **{k: v for k, v in record.items() if k != "readings"},
        "expected_points": len(record["readings"]),
        "peak_minutes": flat,
        "curve_minutes": time,
        "peak_errors": peak - observed,
        "curve_errors": np.interp(x, soc, kw) - observed,
    }


def prior_factor(sample, runs):
    ratios = [
        r["curve_minutes"] / r["observed_minutes"]
        for r in runs
        if r["curve"] == sample["curve"]
        and r["date"] < sample["date"]
        and r["observed_minutes"] is not None
    ]
    return min(1.0, median(ratios)) if ratios else None


def timing(runs, methods=("peak", "curve")):
    return {
        name: error([r[name + "_minutes"] - r["observed_minutes"] for r in runs])
        for name in methods
    }


def measures(runs):
    timed = [r for r in runs if r["observed_minutes"] is not None]
    return {
        "sessions": len(runs),
        "missing_time": len(runs) - len(timed),
        "minutes": timing(timed),
        "expected_points": sum(r["expected_points"] for r in runs),
        "power_kw": {
            name: error(np.concatenate([r[name + "_errors"] for r in runs]))
            for name in ("peak", "curve")
        },
    }


def evaluate(records):
    runs = [predict(r) for r in records]
    compared = []
    rows = []
    for r in runs:
        factor = prior_factor(r, runs)
        if factor is not None and r["observed_minutes"] is not None:
            curve = CURVES[r["curve"]]
            cap = curve.usable_kwh
            r["adjusted_minutes"] = float(
                curve.at(350, power_factor=factor).minutes(
                    cap * r["from_pct"] / 100, cap * r["to_pct"] / 100, cap
                )
            )
            r["prior_power_factor"] = factor
            compared.append(r)
        row = {
            k: round(v, 5) if isinstance(v, float) else v
            for k, v in r.items()
            if not k.endswith("_errors")
        }
        row["curve_kw"] = error(r["curve_errors"])
        rows.append(row)
    return {
        "measurements_sha256": DIGEST,
        "sources": {k: SITE + v[0] for k, v in FAMILIES.items()},
        "all": measures(runs),
        "families": {
            k: measures([r for r in runs if r["curve"] == k]) for k in FAMILIES
        },
        "exact_10_to_80": measures([r for r in runs if r["from_pct"] == 10]),
        "with_prior_minutes": timing(compared, ("peak", "curve", "adjusted")),
        "sessions": rows,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, default=VALIDATION / "naf")
    p.add_argument("--out", type=Path, default=Path("benchmarks/elprix.json"))
    args = p.parse_args()
    report = evaluate(source(args.cache))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(report["all"])
