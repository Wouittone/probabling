"""Chronological checks of EV energy and charging-time distributions."""

import argparse
import csv
import json
import math
import sys
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from pathlib import Path

import field
import id4_field
import numpy as np
from observations import download

from probabling.charging import SessionCurves
from probabling.continent.driving import Driving
from probabling.continent.energy import moments, quantile
from probabling.continent.graph import Network
from probabling.continent.search import Leg
from probabling.continent.weather import Conditions, Weather, acceptance, mean_one
from probabling.model import SIGMA

SEED = 17819
SAMPLES = 4096


def fit(observed, modeled):
    """Match log moments after deducting modeled within-case variation."""
    y = np.log(np.asarray(observed))
    x = np.log(np.asarray(modeled))
    if len(y) < 2 or x.ndim != 2 or len(x) != len(y):
        raise ValueError("Expected multiple training cases with one distribution each")
    residual = y - x.mean(axis=1)
    variance = max(0.0, float(residual.var(ddof=1) - x.var(axis=1).mean()))
    return {
        "scale": math.exp(float(residual.mean()) + variance / 2),
        "log_sd": math.sqrt(variance),
        "relative_sd": math.sqrt(math.expm1(variance)),
    }


def coverage(observed, predictions):
    """Report dispersion in physical units and observed coverage separately."""
    obs = np.asarray(observed)
    mean, sd, high, upper = np.asarray(predictions).T
    if not len(obs) or len(mean) != len(obs) or np.any(sd <= 0):
        raise ValueError("Expected positive SD for every observation")
    errors = obs - mean
    z = errors / sd
    return {
        "count": len(obs),
        "mean_observed": float(obs.mean()),
        "mean_prediction": float(mean.mean()),
        "mean_sd": float(sd.mean()),
        "mae": float(abs(errors).mean()),
        "standardized_error_mean": float(z.mean()),
        "standardized_error_sd": float(z.std()),
        "median_abs_standardized_error": float(np.median(abs(z))),
        "within_one_sd": int((abs(z) <= 1).sum()),
        "below_p95": int((obs <= high).sum()),
        "below_q999": int((obs <= upper).sum()),
    }


def battery(network):
    field.sources()
    trips, excluded = field.fragments()
    early, late = [], []
    similar = []
    for trip in trips:
        match = field.route(network, trip)
        if isinstance(match, str):
            excluded[match] += 1
            continue
        driving, arcs, _ = match
        req = replace(driving.req, seed=SEED, conditions=Conditions(), samples=SAMPLES)
        leg = Leg(None, req.battery, "normal", arcs, None)
        demand = Weather(network, Driving(req)).demand(leg)
        # Keep the weather prior fixed. The median observed air temperature
        # on a trip is only available after driving and is excluded here.
        group = early if trip.when < field.CUTOFF else late
        group.append((trip.kwh, demand))
        if group is late:
            routed = int(network.arcs["dm"][arcs].sum()) / 10000
            similar.append(abs(routed / trip.km - 1) <= 0.1)

    params = fit(*zip(*early, strict=True))
    observed, demands = zip(*late, strict=True)

    def evaluate(scale=1.0, sigma=SIGMA, *, matched=False):
        rows = []
        for v in demands:
            d = v * scale
            rows.append(
                (
                    *moments(d, sigma),
                    quantile(d, sigma, 0.95),
                    quantile(d, sigma, 0.999),
                )
            )
        if matched:
            return coverage(np.asarray(observed)[similar], np.asarray(rows)[similar])
        return coverage(observed, rows)

    return {
        "source": f"gsoh/VED@{field.SOURCE}",
        "cutoff": field.CUTOFF.date().isoformat(),
        "fit_cases": len(early),
        "excluded": dict(excluded),
        "fitted": params,
        "default": evaluate(),
        "earlier_fit": evaluate(params["scale"], params["log_sd"]),
        "within_10pct_distance": {
            "default": evaluate(matched=True),
            "earlier_fit": evaluate(params["scale"], params["log_sd"], matched=True),
        },
    }


def charging(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, (file, digest) in id4_field.FILES.items():
        download(folder / name, id4_field.URL + file + "/content", digest)
    with (folder / "trip.csv").open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    dates = [r["Date of charge"] for r in rows]
    if dates != sorted(dates):
        raise ValueError("Expected chronological charging records")
    sessions = [
        s for row in rows if isinstance(s := id4_field.session(row), id4_field.Session)
    ]
    half = len(sessions) // 2
    early, late = sessions[:half], sessions[half:]
    c = Conditions()
    rng = np.random.default_rng(SEED)
    factor = acceptance(rng.normal(c.temperature_c, c.temperature_sd_c, 32768))
    noise = rng.standard_normal(len(factor))
    # Session duration and transferred kWh identify an *effective* power
    # scale. No telemetry separates temperature, equipment and pack limits.
    params = fit(
        [s.warm() / s.minutes for s in early], np.tile(factor, (len(early), 1))
    )

    def evaluate(relative_sd, scale=1.0):
        curves = SessionCurves(
            id4_field.CAR, 350, scale * factor * mean_one(noise, relative_sd)
        )
        predictions = []
        for s in late:
            minutes = curves.minutes(s.initial, s.target, id4_field.PACK)
            predictions.append(
                (minutes.mean(), minutes.std(), *np.quantile(minutes, [0.95, 0.999]))
            )
        return coverage([s.minutes for s in late], predictions)

    return {
        "doi": id4_field.DOI,
        "fit_cases": len(early),
        "draws": len(factor),
        "fitted": params,
        "default": evaluate(c.power_relative_sd),
        "earlier_scale": evaluate(c.power_relative_sd, params["scale"]),
        "earlier_fit": evaluate(params["relative_sd"], params["scale"]),
    }


def run(graph):
    network = Network(graph)
    if not network.calibrated or not network.terrain:
        raise ValueError("Expected calibrated road speeds and terrain")
    return {
        "seed": SEED,
        "weather_draws": SAMPLES,
        "conditions": asdict(Conditions()),
        "energy_sigma": SIGMA,
        "graph": network.stats,
        "leaf_kwh": battery(network),
        "id4_plug_minutes": charging(Path("data/raw/id4")),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    args = parser.parse_args()
    with redirect_stdout(sys.stderr):
        report = run(args.graph)
    print(json.dumps(report, indent=2, allow_nan=False))
