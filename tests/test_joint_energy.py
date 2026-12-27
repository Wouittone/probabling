"""Conditional integration is checked independently by battery propagation."""

import math

import numpy as np
import pytest

from probabling.model import reliability

pytest.importorskip("scipy")
from probabling.continent.energy import (
    Inventory,
    cdf,
    limit,
    moments,
    probability,
    quantile,
)


def test_constant_weather_matches_the_scalar_lognormal_model():
    d = np.full(32, 25.0)
    for kwh in [0, 20, 25, 30]:
        assert probability(limit(kwh, d), 0.08) == pytest.approx(reliability(kwh, 25))
    assert probability(limit(0, d * 0), 0.08) == 1
    assert quantile(d * 0, 0.08, 0.999) == 0
    assert moments(d, 0.08) == pytest.approx((25, 25 * math.sqrt(math.expm1(0.08**2))))


def test_quantile_is_not_a_gaussian_sd_rule_for_a_skew_mixture():
    d = np.array([5.0, 6, 8, 24])
    mu, sd = moments(d, 0.08)
    need = quantile(d, 0.08, 0.999)
    assert probability(limit(need, d), 0.08) == pytest.approx(0.999, abs=1e-12)
    assert abs((need - mu) / sd - 3.09) > 0.2
    assert quantile(d, 0.08, 0.95) < need


def test_preserve_carry_and_joint_events_even_for_opposing_winds():
    first = np.array([8.0, 15])
    second = first[::-1]
    sigma = 0.1
    prefix = Inventory().advance(16, first)
    state = prefix.advance(10, second)
    # The first scenario carries 8 kWh at X=1. It fails on the second
    # leg unless X <= 16/23. In scenario two, first arrival is binding.
    assert state.safe == pytest.approx([16 / 23, 16 / 15])
    p = probability(state.safe, sigma)
    assert p < min(probability(prefix.leg, sigma), probability(state.leg, sigma))
    assert p != pytest.approx(
        probability(prefix.leg, sigma) * probability(state.leg, sigma)
    )


def test_energy_envelope_matches_every_simulated_inventory_and_reserve():
    rng = np.random.default_rng(2026)
    sigma = 0.08
    x = rng.lognormal(-(sigma**2) / 2, sigma, 30000)
    state = Inventory()
    inventory = np.zeros(len(x))
    arrived = np.ones(len(x), bool)
    safe = arrived.copy()
    for target in [12, 4, 8, 7, 9]:
        d = rng.uniform(1, 10, len(x))
        reserve = rng.uniform(0, 2)
        inventory = np.maximum(inventory, target) - d * x
        arrived &= inventory >= 0
        safe &= inventory >= reserve * x
        state = state.advance(target, d, reserve)
        assert np.array_equal(x <= state.arrival, arrived)
        assert np.array_equal(x <= state.safe, safe)
    assert abs(cdf(state.safe, sigma).mean() - safe.mean()) < 0.004
