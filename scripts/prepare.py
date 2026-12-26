"""Rebuild the local Leipzig demonstration network from a pinned OSM snapshot."""

import itertools
import json
import subprocess
import tempfile
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

import osmium

from probabling.roads import distance

REV = "772ddedf264eea2f11d046e94c88236af807ee1c"
DIGEST = "8e4dc5895a02fe738da257406c88db49ceb63be81ffcf8599a3619bc885b69a2"
PBF = Path("data/raw/leipzig.osm.pbf")
OUTPUT = Path("data/processed/leipzig.json")
DEFAULTS = {
    "residential": 30,
    "unclassified": 30,
    "tertiary": 40,
    "secondary": 50,
    "primary": 50,
    "trunk": 60,
    "motorway": 100,
}


def fetch():
    if not PBF.exists():
        PBF.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as repo:

            def git(*args, **kwargs):
                subprocess.run(["git", "-C", repo, *args], check=True, **kwargs)

            git("init", "-q")
            git(
                "fetch",
                "--depth=1",
                "--filter=blob:none",
                "https://github.com/graphhopper/graphhopper.git",
                REV,
            )
            with PBF.open("wb") as file:
                git(
                    "show",
                    REV + ":map-matching/files/leipzig_germany.osm.pbf",
                    stdout=file,
                )
    if sha256(PBF.read_bytes()).hexdigest() != DIGEST:
        raise ValueError(f"Bad OSM checksum. Remove {PBF} and retry.")


def compile_graph():
    # Keep road vertices for rendering, but search only between junctions.
    ways = []
    counts = Counter()
    blocked = set()
    stations = []
    restrictions = defaultdict(list)
    for obj in osmium.FileProcessor(str(PBF)).with_locations():
        t = obj.tags
        if obj.is_node():
            if t.get("amenity") == "charging_station":
                stations.append((obj.location.lat, obj.location.lon))
            if t.get("barrier") in {
                "bollard",
                "block",
                "gate",
                "lift_gate",
                "bus_trap",
            }:
                blocked.add(obj.id)
        elif obj.is_relation() and t.get("type") == "restriction":
            members = {m.role: m for m in obj.members}
            if {"from", "to", "via"} <= members.keys() and members["via"].type == "n":
                restrictions[members["via"].ref].append(
                    (members["from"].ref, members["to"].ref, t.get("restriction", ""))
                )
        elif obj.is_way():
            kind = t.get("highway", "")
            road = kind.removesuffix("_link")
            access = next(
                (
                    t[k]
                    for k in ("motorcar", "motor_vehicle", "vehicle", "access")
                    if k in t
                ),
                "yes",
            )
            if (
                road not in DEFAULTS
                or access not in {"yes", "permissive", "designated"}
                or t.get("area") == "yes"
            ):
                continue
            if any(k.k.endswith(":conditional") for k in t):
                continue
            oneway = t.get(
                "oneway",
                "yes"
                if t.get("junction") == "roundabout" or road == "motorway"
                else "no",
            )
            if oneway not in {"yes", "true", "1", "-1", "no", "false", "0"}:
                continue
            points = [(n.ref, n.lat, n.lon) for n in obj.nodes if n.location.valid()]
            if len(points) != len(obj.nodes):
                continue
            counts.update(p[0] for p in points)
            directions = []
            for reverse in [False, True]:
                if (reverse and oneway in ("yes", "true", "1")) or (
                    not reverse and oneway == "-1"
                ):
                    continue
                tag = t.get(
                    "maxspeed:backward" if reverse else "maxspeed:forward",
                    t.get("maxspeed", ""),
                )
                limit = (
                    int(tag)
                    if tag.isdecimal()
                    else min(DEFAULTS[road], 30 if kind.endswith("_link") else 100)
                )
                if limit > 0:
                    directions.append((reverse, min(limit, 110), not tag.isdecimal()))
            ways.append((obj.id, points, directions, road))
    edges = []
    for wid, points, directions, road in ways:
        start = 0
        for i, (node, lat, lon) in enumerate(points):
            inside = (
                51.295 <= lat <= 51.39 and 12.27 <= lon <= 12.48 and node not in blocked
            )
            if not inside:
                start = i + 1
                continue
            if i <= start or (
                counts[node] < 2 and node not in restrictions and i < len(points) - 1
            ):
                continue
            section = points[start : i + 1]
            start = i
            coords = [p[1:] for p in section]
            km = sum(distance(a, b) for a, b in itertools.pairwise(coords))
            if km <= 0 or section[0][0] == node:
                continue
            for reverse, limit, estimated in directions:
                a, b = (node, section[0][0]) if reverse else (section[0][0], node)
                edges.append(
                    (
                        a,
                        b,
                        wid,
                        km,
                        limit,
                        estimated,
                        road,
                        coords[::-1] if reverse else coords,
                    )
                )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(
            {"edges": edges, "stations": stations, "restrictions": restrictions},
            separators=(",", ":"),
        )
    )
    print(
        f"{len(edges)} directed segments, {len(stations)} charging markers → {OUTPUT}"
    )


if __name__ == "__main__":
    fetch()
    compile_graph()
