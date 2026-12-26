"""Sensor priors and dynamometer force curves, independent of graph storage."""

import json
from functools import lru_cache
from importlib.resources import files

import numpy as np


@lru_cache(maxsize=1)
def model():
    return json.loads(files(__package__).joinpath("coefficients.json").read_text())


def rolling_kwh_per_km(abc, speed):
    """Flat-road traction and auxiliary energy from EPA A/B/C coefficients."""
    mph = speed / 1.609344
    force_n = (abc[0] + mph * (abc[1] + mph * abc[2])) * 4.448221615
    return force_n / (3600 * 0.9) + 0.7 / np.maximum(speed, 10)


def consumption(vehicle, speed, city_fraction):
    fit = model()["energy"]
    city, highway = fit["offset"]
    return (
        rolling_kwh_per_km(fit["abc"][vehicle], speed)
        + city * city_fraction
        + highway * (1 - city_fraction)
    )


def posterior(counts, prior, prior_mass):
    """Dirichlet posterior predictive probabilities from aggregate bin counts."""
    counts = np.asarray(counts, dtype=float)
    prior = np.asarray(prior, dtype=float)
    if (
        not np.all(np.isfinite(counts) & (counts >= 0))
        or not np.all(np.isfinite(prior) & (prior >= 0))
        or not np.allclose(prior.sum(axis=-1), 1)
        or not 0 < prior_mass < np.inf
    ):
        raise ValueError("Invalid histograms or prior")
    return (counts + prior_mass * prior) / (
        counts.sum(axis=-1, keepdims=True) + prior_mass
    )
