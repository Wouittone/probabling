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


def test_speed_fit_holds_out_whole_ways_and_marks_empty_cells(tmp_path):
    import csv
    import runpy

    from probabling.continent.graph import ARC, ASSUMED

    fit = runpy.run_path("scripts/continent/limits.py")["fit"]
    # One training way duplicated, both directions of a held-out way and
    # a neighboring cell with no known limits.
    arcs = np.zeros(5, dtype=ARC)
    arcs["head"] = [0, 0, 0, 0, 1]
    arcs["way"] = [1, 1, 5, 5, 2]
    arcs["speed"] = [80, 80, 50, 50, 100]
    arcs["flags"][-1] = ASSUMED
    points = np.array(
        [[410000000, -930000000], [420000000, -930000000]], dtype=np.int32
    )
    table = tmp_path / "cells.csv"
    output = tmp_path / "fitted.bin"
    report = fit(arcs, points, output, table)
    with table.open() as stream:
        measured, unknown = csv.DictReader(stream)
    assert report["training"] == 2 and report["test"] == 2
    assert report["cells_with_holdout"] == 1
    assert measured["id"] == "41/-93" and measured["test"] == "2"
    assert float(measured["median_mae_kmh"]) == pytest.approx(30)
    assert float(measured["capped_above_limit_rate"]) == 1
    assert unknown["unknown"] == "1" and unknown["median_mae_kmh"] == ""
    fitted = np.fromfile(output, ARC)
    np.testing.assert_array_equal(fitted["speed"], [80, 80, 50, 50, 80])


def test_batch_and_single_local_distributions_match_piecewise_interpolation():
    from probabling.continent.calibration import calibrated_cdf, local_distribution

    spec = model()["traffic"]
    prior = np.array(spec["probabilities"])
    rng = np.random.default_rng(591)
    counts = rng.uniform(0, 3, size=(3, *prior.shape))
    counts[0] = 0
    counts[2] *= 100
    weight, adjusted = local_distribution(counts, prior)
    assert adjusted.shape == counts.shape
    assert np.all(adjusted[..., -1] == 1)
    assert np.all(np.diff(adjusted, axis=-1) >= 0)
    mass = spec["prior_mass"]
    raw = posterior(counts, prior, mass).cumsum(axis=-1)
    for i, h in np.ndindex(*weight.shape):
        w, cdf = local_distribution(counts[i, h], prior[h])
        assert w == pytest.approx(weight[i, h])
        strength = min(1.0, w * (276 + mass) / 276)
        cutoff = 0.95 + strength * (spec["tail_cutoff"] - 0.95)
        expected = np.interp(raw[i, h], [0, 0.8, cutoff, 1], [0, 0.8, 0.95, 1])
        expected[-1] = 1
        np.testing.assert_allclose(adjusted[i, h], expected, atol=1e-14)
        np.testing.assert_array_equal(adjusted[i, h], cdf)
    with pytest.raises(ValueError):
        calibrated_cdf(prior, 1)


def test_cross_validation_keeps_way_copies_together_and_weights_distances(monkeypatch):
    import runpy

    from probabling.continent.graph import ARC, ASSUMED

    monkeypatch.syspath_prepend("scripts/continent")
    mod = runpy.run_path("scripts/continent/check_limits.py")
    roads = np.zeros(5, dtype=ARC)
    roads["head"] = [0, 0, 1, 1, 1]
    roads["way"] = [7, 7, 7, 1, 3]
    roads["speed"] = [30, 30, 50, 80, 111]
    roads["dm"] = [10, 10, 80, 100, 900]
    roads["flags"][-1] = ASSUMED
    coords = np.array([[0, 0], [1, 0]], dtype=np.int32) * 10_000_000
    cells = [90 * 361 + 180, 91 * 361 + 180]
    with pytest.raises(ValueError, match="missing road cells"):
        mod["histogram"](roads, coords, cells[:1])
    totals, counts, lengths = mod["histogram"](roads, coords, cells)
    assert totals.tolist() == [2, 3]
    assert counts.sum(axis=(1, 2)).tolist() == [0, 1, 3, 0, 0]
    full, folds = mod["evaluate"](counts, lengths)
    held = mod["summary"](folds[2])
    assert held["known_arcs"] == 3 and held["known_dm"] == 100
    # Defaults for motorways are 100, so errors = 70, 70, 50 km/h.
    assert held["default"]["arc"]["mae_kmh"] == pytest.approx(190 / 3)
    assert held["default"]["distance"]["mae_kmh"] == pytest.approx(54)
    assert held["default"]["distance"]["p10_loss_kmh"] == pytest.approx(48.6)
    assert held["median"]["arc"]["mae_kmh"] == pytest.approx(130 / 3)
    # No training data exists outside the second cell for its test row.
    assert held["no_local"]["arc"]["mae_kmh"] == pytest.approx(50)
    assert mod["summary"](folds[0])["median"]["arc"]["mae_kmh"] is None
    np.testing.assert_array_equal(full.sum(axis=0), sum(folds))
