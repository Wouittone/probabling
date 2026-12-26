"""Small height fixtures with no external data dependencies."""

from types import SimpleNamespace

import numpy as np
import pytest

from probabling.continent.graph import ARC
from probabling.continent.terrain import annotate, heights, interpolate


def test_pixel_interpolation():
    xy = np.array([[0, 100], [200, 300]])
    h = interpolate(xy, np.array([0, 0.1, 0.5, 1, 2]), np.array([-1, 0.5, 0.5, 0.6, 3]))
    np.testing.assert_allclose(h, [0, 70, 150, 260, 300])


def test_georeferencing_includes_half_pixel_and_excludes_seafloor():
    # Coordinates span one cell, off Greenwich and the equator. Vary only
    # height at one corner to expose accidental row/column interchanges.
    def read(band, window):
        assert band == 1
        assert window == ((5999, 6002), (9599, 9602))
        return np.array([[-600, 20, 0], [30, 70, 0], [0, 0, 0]], dtype=float)

    dataset = SimpleNamespace(
        shape=(21600, 43200),
        crs=SimpleNamespace(to_epsg=lambda: 9518),
        transform=(1 / 120, 0, -180, 0, -1 / 120, 90),
        nodata=-99999,
        read=read,
    )
    pts = np.array([[40, -100], [40 - 0.25 / 120, -100], [40, -100 + 0.25 / 120]])
    observed = heights(dataset, np.rint(pts * 1e7).astype(np.int32), block=1)
    np.testing.assert_allclose(observed, [30, 40, 37.5], atol=0.001)
    dataset.nodata = -600
    with pytest.raises(ValueError, match="Missing"):
        heights(dataset, np.rint(pts * 1e7).astype(np.int32))


def test_directional_grade_and_zero_degree_vertex():
    arcs = np.zeros(4, dtype=ARC)
    arcs["head"] = [2, 0, 3, 2]
    arcs["dm"] = [10_000, 10_000, 500, 500]
    out = arcs.copy()
    report = annotate(
        np.array([0, 0, 42, 500]), np.array([0, 1, 1, 3, 4]), arcs, out, block=1
    )
    assert report["clipped_arcs"] == 2
    assert report["nonzero_grade_km"] == pytest.approx(2.1)
    assert report["km_weighted_abs_grade_per_mille_p50_p95_p99"] == [42, 42, 127]
    assert out["grade"].tolist() == [42, -42, 127, -127]
    assert not arcs["grade"].any()
