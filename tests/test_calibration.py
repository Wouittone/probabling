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
