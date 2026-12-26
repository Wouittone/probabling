"""Interpolate ETOPO heights once per vertex and encode signed road slopes."""

import numpy as np


def interpolate(grid, row, col):
    """Fractional indices refer to pixel centers. Clamp at the grid edges."""
    y = np.clip(row, 0, grid.shape[0] - 1)
    x = np.clip(col, 0, grid.shape[1] - 1)
    i = np.minimum(y.astype(int), grid.shape[0] - 2)
    j = np.minimum(x.astype(int), grid.shape[1] - 2)
    fy, fx = y - i, x - j
    a = grid[i, j] * (1 - fx) + grid[i, j + 1] * fx
    b = grid[i + 1, j] * (1 - fx) + grid[i + 1, j + 1] * fx
    return a * (1 - fy) + b * fy


def heights(dataset, points, block=500_000):
    """Read the smallest grid covering these junctions and a one-cell halo."""
    # The NOAA surface grid includes the ocean floor. Clamp negative grid
    # cells before interpolation to avoid artificial coastal cliffs. This
    # also flattens below-sea-level land, including parts of Death Valley.
    if dataset.shape != (21600, 43200) or dataset.crs.to_epsg() != 9518:
        raise ValueError("Expected the WGS84 + EGM2008 ETOPO 2022 30s surface grid")
    if not np.allclose(
        tuple(dataset.transform)[:6], (1 / 120, 0, -180, 0, -1 / 120, 90)
    ):
        raise ValueError("Unsupported grid transform")
    scale = 120 / 1e7
    lat, lon = points.T
    south = min(21600, int(10800 - lat.min() * scale) + 2)
    north = max(0, int(10800 - lat.max() * scale) - 1)
    west = max(0, int(21600 + lon.min() * scale) - 1)
    east = min(43200, int(21600 + lon.max() * scale) + 2)
    grid = dataset.read(1, window=((north, south), (west, east)))
    if not np.isfinite(grid).all() or np.any(grid == dataset.nodata):
        raise ValueError("Missing or non-finite terrain samples")
    np.maximum(0, grid, out=grid)
    elevation = np.empty(len(points), dtype=np.float32)
    for start in range(0, len(points), block):
        s = slice(start, start + block)
        rows = (10800 - north - 0.5) - lat[s] * scale
        cols = (21600 - west - 0.5) + lon[s] * scale
        elevation[s] = interpolate(grid, rows, cols)
    return elevation


def annotate(elevation, offsets, arcs, out, block=250_000):
    """Store rise in m/km, rounded symmetrically in both directions."""
    if len(offsets) != len(elevation) + 1 or offsets[-1] != len(arcs):
        raise ValueError("Graph and height arrays do not match")
    clipped = 0
    histogram = np.zeros(128, dtype=np.float64)
    for start in range(0, len(elevation), block):
        ptr = offsets[start : start + block + 1]
        selected = slice(ptr[0], ptr[-1])
        tails = np.repeat(elevation[start : start + block], np.diff(ptr).astype(int))
        before = arcs[selected]
        km = before["dm"] * 0.0001
        grade = np.rint((elevation[before["head"]] - tails) / km)
        clipped += np.count_nonzero(np.abs(grade) > 127)
        grade = np.clip(grade, -127, 127).astype(np.int8)
        out[selected] = before
        out[selected]["grade"] = grade
        histogram += np.bincount(np.abs(grade), weights=km, minlength=128)
    cdf = histogram.cumsum() / histogram.sum()
    return {
        "source": "NOAA ETOPO 2022 v1 30 arc-second surface (EGM2008)",
        "vertices": len(elevation),
        "arcs": len(arcs),
        "min_height_m": round(float(elevation.min()), 1),
        "max_height_m": round(float(elevation.max()), 1),
        "clipped_arcs": int(clipped),
        "nonzero_grade_km": round(float(histogram[1:].sum()), 1),
        "km_weighted_abs_grade_per_mille_p50_p95_p99": np.searchsorted(
            cdf, [0.50, 0.95, 0.99]
        ).tolist(),
    }
