"""Enrich an existing speed-calibrated graph with approximate ETOPO slopes."""

import argparse
import json
from pathlib import Path

import numpy as np
import rasterio

from probabling.continent.graph import ARC
from probabling.continent.terrain import annotate, heights

GRID = Path("data/raw/terrain/etopo.tif")
URL = (
    "https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/30s/"
    "30s_surface_elev_gtif/ETOPO_2022_v1_30s_N90W180_surface.tif"
)
SHA256 = "8630abc401cc6bdd30b507a68d3eb9eda5b65f5636f7199e4b1eefd476b5a9e2"


def enrich(folder, raster):
    fitted = folder / "fitted.bin"
    if (
        not fitted.exists()
        or fitted.stat().st_mtime_ns <= (folder / "arcs.bin").stat().st_mtime_ns
    ):
        raise ValueError("Run scripts/continent/limits.py on this graph first")
    points = np.memmap(folder / "points.bin", np.int32, mode="r").reshape(-1, 2)
    ptr = np.memmap(folder / "offsets.bin", np.uint32, mode="r")
    arcs = np.memmap(fitted, ARC, mode="r")
    with rasterio.open(raster) as dataset:
        elevation = heights(dataset, points)
    target = folder / "terrain.tmp"
    out = np.memmap(target, ARC, mode="w+", shape=arcs.shape)
    report = annotate(elevation, ptr, arcs, out)
    out.flush()
    del out
    target.replace(folder / "terrain.bin")
    (folder / "terrain.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--raster", type=Path, default=GRID)
    args = parser.parse_args()
    from observations import download

    args.raster.parent.mkdir(exist_ok=True, parents=True)
    download(args.raster, URL, SHA256, timeout=3600)
    enrich(args.directory, args.raster)
