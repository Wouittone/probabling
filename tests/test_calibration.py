import numpy as np
import pytest

from probabling.charging import CURVES
from probabling.continent.calibration import consumption, model, posterior


def test_posterior_smoothing():
    prior = [0.6, 0.4]
    fit = posterior([[0, 0], [0, 2], [0, 200]], prior, 2)
    assert fit[0] == pytest.approx(prior)
    assert fit[1] == pytest.approx([0.3, 0.7])
    assert fit[2, 1] > 0.99
    with pytest.raises(ValueError):
        posterior([-1, 1], prior, 1)


def test_fitted_traffic_and_energy():
    traffic = model()["traffic"]
    p = np.asarray(traffic["probabilities"])
    assert np.allclose(p.sum(axis=1), 1)
    assert p.shape[0] == 24
    delays = p @ np.array(traffic["ratios"])
    assert delays[17] > delays[1]
    for key in CURVES:
        assert 0 < consumption(key, 85, 0) < consumption(key, 120, 0) < 0.4


def test_tail_calibration_preserves_lower_quantiles():
    from probabling.continent.calibration import bins, calibrated_cdf, ratio_bin

    fit = model()["traffic"]
    assert np.array_equal(
        ratio_bin(np.array(fit["ratios"])), np.arange(len(bins()) - 1)
    )
    assert ratio_bin(1) == 0 and ratio_bin(200) == 64
    mass, q = fit["prior_mass"], fit["tail_cutoff"]
    assert mass > 0 and 0.95 < q < 1
    v = np.diff([0, 0.5, 0.8, 0.95, q, 1])
    cdf = calibrated_cdf(v, q)
    assert cdf[:2] == pytest.approx([0.5, 0.8])
    assert cdf[2] < 0.95
    assert cdf[3:] == pytest.approx([0.95, 1])
    assert (np.diff(cdf) > 0).all()
