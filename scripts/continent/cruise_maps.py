"""Collect OSM line geometry and recorded driving-only OSRM/Valhalla routes."""

import argparse
import gzip
import hashlib
import json
from itertools import pairwise
from pathlib import Path

from probabling.continent.geography import context, roads
from probabling.continent.graph import Network

WAYPOINTS = {
    "az": {
        "one": ["afdc-228612"],
        "two": ["afdc-322314", "afdc-228612"],
        "uptown": ["afdc-461383", "afdc-228612"],
    },
    "ok": {
        "one": ["afdc-156531"],
        "two": ["afdc-190413", "afdc-156531"],
        "early": ["afdc-154669", "afdc-156531"],
    },
}


def read(path):
    return json.loads(path.read_bytes())


def decode(polyline):
    """Valhalla's encoded polyline has six decimal places, latitude first."""
    it = iter(polyline)
    x = y = 0
    points = []

    def delta(code):
        value = shift = 0
        while True:
            byte = ord(code) - 63
            value |= (byte & 31) << shift
            if byte < 32:
                return ~(value >> 1) if value & 1 else value >> 1
            shift += 5
            code = next(it)

    for code in it:
        y += delta(code)
        x += delta(next(it))
        points.append([x / 1e6, y / 1e6])
    return points


def clean(points):
    out = []
    for x, y in points:
        p = [round(x, 6), round(y, 6)]
        if not out or p != out[-1]:
            out.append(p)
    return out


def lines(path):
    return {
        f["properties"]["@id"]: f["geometry"]["coordinates"]
        for f in read(path)["features"]
        if f["geometry"]["type"] == "LineString"
    }


def shape(leg, ways):
    """Expand directed graph arcs, including reversed portions of OSM ways."""
    corners = [p[::-1] for p in leg["junctions_lat_lon"]]
    result = [corners[0]]
    for way, (a, b) in zip(leg["osm_ways"], pairwise(corners), strict=True):
        pts = ways[way]
        starts = [i for i, p in enumerate(pts) if p == a]
        ends = [i for i, p in enumerate(pts) if p == b]
        # An intersection can occur twice on a loop. Consecutive graph
        # vertices delimit the local portion of that way.
        _, i, j = min((abs(i - j), i, j) for i in starts for j in ends if i != j)
        result.extend(pts[i + 1 : j + 1] if i < j else reversed(pts[j:i]))
    if result[-1] != corners[-1]:
        raise ValueError("Incomplete directed shape")
    return clean(result)


def snapshot(folder, provider, suffix):
    key = f"{provider}-{suffix}"
    record = read(folder / f"{key}.source")
    body = (folder / f"{key}.raw").read_bytes()
    if record["code"] != "200" or hashlib.sha256(body).hexdigest() != record["sha256"]:
        raise ValueError(f"Invalid driving reference for {key}")
    payload = json.loads(body)
    if provider == "osrm":
        route = payload["routes"][0]
        record["snap_m"] = [w["distance"] for w in payload["waypoints"]]
        paths = [
            clean(p for s in leg["steps"] for p in s["geometry"]["coordinates"])
            for leg in route["legs"]
        ]

        def metrics(segment):
            return {
                "km": round(segment["distance"] / 1000, 5),
                "seconds": segment["duration"],
            }

    else:
        route = payload["trip"]
        paths = [clean(decode(leg["shape"])) for leg in route["legs"]]

        def metrics(segment):
            return {
                "km": segment["summary"]["length"],
                "seconds": segment["summary"]["time"],
            }

    record.update(metrics(route), legs=[metrics(leg) for leg in route["legs"]])
    return record, paths


def local_context(network, points):
    x, y = zip(*points, strict=True)
    midx, midy = (min(x) + max(x)) / 2, (min(y) + max(y)) / 2
    span = 0.85 * max(max(x) - min(x), max(y) - min(y))
    bounds = (midx - span, midy - span, midx + span, midy + span)
    layers = context(bounds)
    layers["roads"] = roads(network, bounds)
    return layers


def pack(path, data):
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    path.write_bytes(gzip.compress(raw.encode(), mtime=0))


def speed_maps(folder, geojson, online, graph, output):
    network = Network(graph)
    ways = lines(geojson)
    maps, measurements = {}, {}
    for tag, options in WAYPOINTS.items():
        trip = read(folder / f"{tag}.json")
        records = read(folder / f"{tag}-roads.json")
        wanted = {
            d["from"] + "/" + o["id"]
            for speed in trip["speeds"].values()
            for d in speed["decisions"]
            for o in d["options"]
            if "reach" in o
        }
        local = {key: shape(records[key], ways) for key in sorted(wanted)}
        points = [trip["start"][::-1], trip["end"][::-1]]
        points.extend([s["lon"], s["lat"]] for s in trip["sites"].values())
        maps[tag] = {
            "paths": local,
            "map": local_context(network, points),
            "online": {},
        }
        measurements[tag] = {}
        for suffix, stops in options.items():
            maps[tag]["online"][suffix] = {}
            rows = {"stops": stops}
            for service in ("osrm", "valhalla"):
                row, paths = snapshot(online, service, f"{tag}-{suffix}")
                rows[service] = row
                maps[tag]["online"][suffix][service] = paths
            measurements[tag][suffix] = rows
    output.mkdir(exist_ok=True, parents=True)
    pack(output / "paths.json.gz", maps)
    (output / "online.json").write_text(json.dumps(measurements, indent=2) + "\n")


def california(folder, output):
    local = read(folder / "two.json")["alternatives"][0]["legs"]
    ways = lines(folder / "corridor.geojson")
    maps = {"via": {"Probabling": [shape(leg, ways) for leg in local]}, "direct": {}}
    for key, suffix in (("via", "two"), ("direct", "direct")):
        for provider in ("osrm", "valhalla"):
            _, paths = snapshot(folder, provider, suffix)
            maps[key][{"osrm": "OSRM", "valhalla": "Valhalla"}[provider]] = paths
    html = (folder / "two.html").read_text()
    geo = json.JSONDecoder().raw_decode(html.split('id="journey">')[1])[0]["map"]
    maps.update({k: geo[k] for k in ("land", "states", "lakes")})
    pack(output / "paths.json.gz", maps)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=Path("artifacts/cruise"))
    p.add_argument("--online", type=Path, default=Path("artifacts/sf-la-review"))
    p.add_argument(
        "--geojson", type=Path, default=Path("artifacts/speedcase/corridor.geojson")
    )
    p.add_argument("--graph", type=Path, default=Path("data/processed/america"))
    p.add_argument(
        "--output", type=Path, default=Path("benchmarks/north-america/cruise")
    )
    p.add_argument("--california", action="store_true")
    p.add_argument("--way-ids", action="store_true")
    args = p.parse_args()
    if args.way_ids:
        ways = {
            way
            for tag in WAYPOINTS
            for leg in read(args.folder / f"{tag}-roads.json").values()
            for way in leg["osm_ways"]
        }
        for way in sorted(ways):
            print(f"w{way}")
    elif args.california:
        california(args.online, args.output)
    else:
        speed_maps(args.folder, args.geojson, args.online, args.graph, args.output)
