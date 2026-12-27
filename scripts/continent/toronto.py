"""Week-ahead forecasts of Toronto's public five-minute median travel times."""

import argparse
import json
import math
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import shapefile
from observations import download
from scipy.spatial import cKDTree
from shapely import LineString

from probabling.continent.aggregates import HALF_LIFE_DAYS, MIN_COUNT
from probabling.continent.calibration import (
    local_distribution,
    model,
    posterior,
    ratio_bin,
)
from probabling.continent.driving import Driving, Trip
from probabling.continent.geography import _tile
from probabling.continent.graph import Network
from probabling.continent.search import Leg
from probabling.continent.simulate import Simulation

DATA = Path("data/raw/toronto")
SOURCE = "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/61321d76-a02f-459f-bcc9-d4c4d9b86395/resource"
GEOMETRY = "bluetooth-routes-wgs84.zip"
EPOCH = date(2013, 12, 30)
CUTOFF = date(2015, 1, 5)
FILES = {
    "travel-time-2014.zip": (
        "a4a8df49-39f3-4632-a622-a49756ed5d3a",
        "15dc955ea36ff30f94e7def4566a4bd8247b3a4ea3c7f6536b060da8efb1c7bd",
    ),
    "travel-time-2015.zip": (
        "88d4b0b5-f28b-4605-9cd3-45bc0d3e3f66",
        "3c820a73731e23b126549c06254437befdeded52aaeeff30622fa1ed407bedd4",
    ),
    "travel-time-2016.zip": (
        "a44f75bf-bd05-4a6d-a355-8e9fef8bf3c8",
        "63faf595da18190ceace242f5d5c08f7529a9fb5a5ee0c11366f7a2c83ebadb9",
    ),
    "travel-time-readme.xlsx": (
        "c516fa21-731e-4c94-a903-2d4e01383b68",
        "e98669fd7f322e7395917db32d35290abc1d08591bf8742e7788a84685f4ca72",
    ),
    "travel-time-2017.zip": (
        "02e78a5e-cf4f-40b2-91dd-3a454675c3bf",
        "f2e509b6a2cc039e5ee8b6eec69333d563fb4ac1ddd02dec6637c58bd41bbeb3",
    ),
    "bluetooth-routes-wgs84.zip": (
        "f24bd6d6-5333-47ad-b20c-93167489550a",
        "d0282c8f04de46f05fd43ecf03746b46cce112caa329fd1fba2a45aa4a3f97c1",
    ),
}


def sources():
    DATA.mkdir(parents=True, exist_ok=True)
    for name, (resource, digest) in FILES.items():
        download(DATA / name, f"{SOURCE}/{resource}/download/{name}", digest)


def routes():
    with shapefile.Reader(str(DATA / GEOMETRY)) as source:
        for record in source.iterShapeRecords():
            name, seconds, meters = record.record
            if len(record.shape.parts) != 1 or min(seconds, meters) <= 0:
                raise ValueError(f"Unexpected segment geometry {name}")
            yield name, (seconds, meters, np.array(record.shape.points))


def spatial_index(network, xy):
    """Local coordinates in metres for short published polylines.

    Include highway junctions. The ordinary endpoint snap favors local
    streets and would put many fixed expressway detectors on access roads.
    """
    center = xy.mean(axis=0)
    scale = np.array([111200 * math.cos(math.radians(center[1])), 111200])
    points = network.coords[: network.stats["junctions"]]
    left, bottom = np.floor((xy.min(axis=0) + [180, 90]) * 20).astype(int) - 1
    right, top = np.floor((xy.max(axis=0) + [180, 90]) * 20).astype(int) + 1
    rows = []
    for y in range(bottom, top + 1):
        a = bisect_left(points, y * 7201 + left, key=_tile)
        b = bisect_left(points, y * 7201 + right + 1, key=_tile)
        rows.extend(np.flatnonzero(network.sizes[a:b] >= 100) + a)
    nodes = np.asarray(rows)

    def project(p):
        return (p - center) * scale

    tree = cKDTree(project(points[nodes, ::-1] / 1e7))

    def near(point):
        distance, ids = tree.query(point, k=8, distance_upper_bound=150)
        return nodes[ids[np.isfinite(distance)]]

    return project, near


def match(network, points, meters, index, weights):
    """Select solely on route geometry. Never inspect measured times."""
    project, near = index
    xy = project(points)
    shape = LineString(xy)
    best = None
    for u in near(xy[0]):
        for v in near(xy[-1]):
            if u == v:
                continue
            path = network.route(int(u), int(v), weights, limit=20)
            if not math.isfinite(path.weight):
                continue
            length = float(network.arcs[path.arcs]["dm"].sum()) / 10
            if abs(length / meters - 1) > 0.2:
                continue
            coords = network.coords[network.vertices(u, path.arcs), ::-1] / 1e7
            error = shape.hausdorff_distance(LineString(project(coords)))
            score = error + abs(length - meters)
            if error <= 150 and (not best or score < best[0]):
                network.check_path(u, v, path.arcs)
                best = (score, error, length, path.arcs)
    return best


def graph_forecasts(network, segments):
    """Fixed matched road path, queried at the start of each local hour."""
    index = spatial_index(network, np.vstack([r[2] for r in segments.values()]))
    weights = Driving(Trip()).time
    predictions = np.full((len(segments), 24, 3), np.nan)
    results = {}
    for i, (name, (seconds, meters, xy)) in enumerate(segments.items()):
        matched = match(network, xy, meters, index, weights)
        if not matched:
            continue
        _, error, length, arcs = matched
        results[name] = {
            "city_m": meters,
            "road_m": round(length, 1),
            "hausdorff_m": round(error, 1),
        }
        for h in range(24):
            req = Trip(conditions=None, departure_hour=h, deadline=1.5 * seconds / 60)
            leg = Leg(None, req.battery, "normal", arcs, None)
            ev = Simulation(network, Driving(req)).run((leg,))
            predictions[i, h] = [ev["p50"] * 60, ev["p95"] * 60, ev["on_time"]]
    return predictions, results


def windows(segments):
    """The city provides aggregate windows, not vehicle records."""
    ids = {key.encode(): i for i, key in enumerate(segments)}
    by_week = defaultdict(lambda: array("I"))
    excluded = Counter()
    for year in range(2014, 2018):
        stem = f"travel-time-{year}"
        with (
            ZipFile(DATA / (stem + ".zip")) as archive,
            archive.open(stem + ".csv") as stream,
        ):
            if next(stream).strip() != b"resultId,timeInSeconds,count,updated":
                raise ValueError(f"Unknown schema for {year}")
            for line in stream:
                key, time, count, stamp = line.split(b",")
                # Use the published local date including any year-boundary rows.
                if int(time) <= 0:
                    excluded["nonpositive_seconds"] += 1
                elif int(count) < 5:
                    excluded["fewer_than_five_detections"] += 1
                else:
                    day = date.fromisoformat(stamp[:10].decode())
                    week = (day - EPOCH).days // 7
                    by_week[week].extend((ids[key], int(stamp[11:13]), int(time)))
    return {i: np.asarray(v).reshape(-1, 3) for i, v in by_week.items()}, dict(excluded)


def update(previous, samples, normal):
    """Advance to next Monday. Sparse segment-hour groups are suppressed."""
    counts = np.zeros_like(previous)
    if len(samples):
        idx, h, seconds = samples.T
        bins = ratio_bin(np.maximum(1, seconds / normal[idx]))
        np.add.at(counts, (idx, h, bins), 1)
        counts[counts.sum(axis=-1) < MIN_COUNT] = 0
    return (previous + counts) * 2 ** (-7 / HALF_LIFE_DAYS)


def forecasts(weighted, normal):
    """Use the city's normal driving seconds as the reference for ratios."""
    spec = model()["traffic"]
    prior = np.broadcast_to(spec["probabilities"], weighted.shape)
    ratios = np.array(spec["ratios"])
    raw = posterior(weighted, prior, spec["prior_mass"])
    _, adjusted = local_distribution(weighted, prior)

    def convert(cdf):
        mid = ratios[np.argmax(cdf >= 0.5, axis=-1)] * normal[:, None]
        high = ratios[np.argmax(cdf >= 0.95, axis=-1)] * normal[:, None]
        event = cdf[..., np.searchsorted(ratios, 1.5, side="right") - 1]
        return np.stack((mid, high, event), axis=-1)

    baseline = np.broadcast_to(normal[:, None], weighted.shape[:-1])
    return {
        "city_normal": np.stack((baseline, baseline, np.ones_like(baseline)), axis=-1),
        "hourly_prior": convert(prior.cumsum(axis=-1)),
        "recent_local": convert(raw.cumsum(axis=-1)),
        "recent_local_adjusted": convert(adjusted),
    }


def scores(samples, normal, predicted):
    """Sums over individual five-minute windows. No vehicle-count weights."""
    i, h, actual = samples.T
    med, upper, prob = predicted[i, h].T
    error = actual - upper
    event = actual <= normal[i] * 1.5
    return np.array(
        [
            len(samples),
            actual.sum(),
            np.abs(actual - med).sum(),
            upper.sum(),
            (error <= 0).sum(),
            np.maximum(0.95 * error, -0.05 * error).sum(),
            ((event - prob) ** 2).sum(),
        ],
        dtype=float,
    )


def summarize(total):
    return {
        "windows": int(total[0]),
        **{
            name: round(float(n / total[0]), 6)
            for name, n in zip(
                (
                    "observed_mean_s",
                    "median_mae_s",
                    "mean_p95_s",
                    "p95_coverage",
                    "p95_pinball_s",
                    "brier_1.5",
                ),
                total[1:],
                strict=True,
            )
        },
    }


def evaluate(segments, groups, osm):
    normal = np.asarray([s[0] for s in segments.values()])
    express = np.asarray([3.6 * m / t >= 90 for t, m, _ in segments.values()])
    matched = np.isfinite(osm[:, 0, 0])
    weighted = np.zeros((len(normal), 24, len(model()["traffic"]["ratios"])))
    totals = defaultdict(lambda: defaultdict(lambda: np.zeros(7)))
    warmup = weeks = 0
    empty = np.empty((0, 3), dtype=int)
    for week in range(max(groups) + 1):
        data = groups.get(week, empty)
        if week < (CUTOFF - EPOCH).days // 7:
            warmup += len(data)
        elif len(data):
            weeks += 1
            models = forecasts(weighted, normal)
            for name, keep in [
                ("all", np.ones(len(normal), dtype=bool)),
                ("expressway", express),
                ("other", ~express),
                ("matched", matched),
            ]:
                selected = data[keep[data[:, 0]]]
                if not len(selected):
                    continue
                for estimator, values in models.items():
                    totals[name][estimator] += scores(selected, normal, values)
                if name == "matched":
                    totals[name]["osm_default"] += scores(selected, normal, osm)
        # No information from the evaluation week enters that week's forecasts.
        weighted = update(weighted, data, normal)
    result = {
        k: {m: summarize(t) for m, t in rows.items()} for k, rows in totals.items()
    }
    return {"warmup_windows": warmup, "evaluation_weeks": weeks, "scores": result}


def run(graph, output):
    sources()
    segments = dict(routes())
    groups, excluded = windows(segments)
    network = Network(graph)
    predictions, matches = graph_forecasts(network, segments)
    result = {
        "source": "City of Toronto, Travel Times - Bluetooth, 2014 through January 2017",
        "unit": "five-minute median travel time with at least five detections",
        "first_test_monday": CUTOFF.isoformat(),
        "segments": len(segments),
        "matched": len(matches),
        "excluded": excluded,
        "graph": network.stats,
        **evaluate(segments, groups, predictions),
        "osm_matches": matches,
    }
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps(result["scores"], indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument("--output", type=Path, default=Path("benchmarks/toronto.json"))
    args = p.parse_args()
    run(args.graph, args.output)
