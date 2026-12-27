"""Verify the frozen online references and map layers, without making requests."""

import gzip
import json
import math
import re
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path("benchmarks/north-america")


def load(name):
    data = (ROOT / name).read_bytes()
    return json.loads(gzip.decompress(data) if name.endswith(".gz") else data)


def points(record, name):
    url = urlsplit(record["url"])
    assert url.scheme == "https" and record["code"] == "200"
    assert re.fullmatch("[0-9a-f]{64}", record["sha256"])
    if name == "osrm":
        assert url.netloc == "router.project-osrm.org"
        route = url.path.split("/route/v1/driving/")[1]
        return [list(map(float, p.split(",")))[::-1] for p in route.split(";")]
    assert url.netloc == "valhalla1.openstreetmap.de"
    query = json.loads(parse_qs(url.query)["json"][0])
    assert query["costing"] == "auto" and query["units"] == "kilometers"
    return [[p["lat"], p["lon"]] for p in query["locations"]]


def check_leg(a, b, line):
    assert len(line) > 10
    assert math.dist(line[0], a[::-1]) < 0.0015
    assert math.dist(line[-1], b[::-1]) < 0.0015


def check_reference(record, name, expected, paths):
    assert points(record, name) == expected
    assert len(record["legs"]) == len(paths) == len(expected) - 1
    for field in ("km", "seconds"):
        assert sum(r[field] for r in record["legs"]) == pytest.approx(
            record[field], abs=0.002
        )
    for (a, b), line in zip(pairwise(expected), paths, strict=True):
        check_leg(a, b, line)


def test_limited_request_rate_across_both_services_and_all_three_corridors():
    online = load("cruise/online.json")
    records = list(load("sf-la/online.json").values())
    for c in online.values():
        for row in c.values():
            records.extend((row["osrm"], row["valhalla"]))
    times = sorted(datetime.fromisoformat(r["requested"]) for r in records)
    assert len(times) == 16
    assert all((b - a).total_seconds() >= 15 for a, b in pairwise(times))


def test_california_endpoints_and_stations_match_the_online_geometry():
    layers = load("sf-la/paths.json.gz")
    local = load("sf-la/journey.json")
    via = [
        local["start"],
        *(
            l["station"]["coordinates"]
            for l in local["scenarios"]["dashboard"]["legs"][1:]
        ),
        local["end"],
    ]
    for (a, b), line in zip(pairwise(via), layers["via"]["Probabling"], strict=True):
        check_leg(a, b, line)
    for key, record in load("sf-la/online.json").items():
        name, stops = key.split("-")
        case = "via" if stops == "two" else "direct"
        waypoints = via if stops == "two" else [via[0], via[-1]]
        paths = layers[case][{"osrm": "OSRM", "valhalla": "Valhalla"}[name]]
        check_reference(record, name, waypoints, paths)


def test_online_responses_cover_every_selected_itinerary():
    layers = load("cruise/paths.json.gz")
    for tag, rows in load("cruise/online.json").items():
        case = load(f"cruise/{tag}.json")
        sites = case["sites"]
        itineraries = {
            tuple(l["station"]["id"] for l in v["replay"]["legs"][1:])
            for v in case["speeds"].values()
        }
        assert {tuple(row["stops"]) for row in rows.values()} == itineraries
        for key, row in rows.items():
            waypoints = [
                case["start"],
                *([sites[s]["lat"], sites[s]["lon"]] for s in row["stops"]),
                case["end"],
            ]
            for name in ("osrm", "valhalla"):
                check_reference(
                    row[name], name, waypoints, layers[tag]["online"][key][name]
                )


def test_every_audited_option_has_a_full_directed_road_shape():
    for tag, layers in load("cruise/paths.json.gz").items():
        case = load(f"cruise/{tag}.json")
        locations = {key: case[key] for key in ("start", "end")}
        sites = case["sites"]
        locations.update({k: [s["lat"], s["lon"]] for k, s in sites.items()})
        lengths = {}
        for speed in case["speeds"].values():
            for d in speed["decisions"]:
                for o in d["options"]:
                    key = d["from"] + "/" + o["id"]
                    assert o["km"] == pytest.approx(lengths.setdefault(key, o["km"]))
        assert lengths.keys() == layers["paths"].keys()
        for key, line in layers["paths"].items():
            a, b = key.split("/")
            check_leg(locations[a], locations[b], line)
            # Routing stores decimetres and adds straight access spurs separately.
            spurs = sum(sites[s]["meters"] / 1000 for s in (a, b) if s in sites)
            km = sum(
                math.hypot((x - u) * math.cos(math.radians((y + v) / 2)), y - v)
                * math.pi
                * 6371
                / 180
                for (x, y), (u, v) in pairwise(line)
            )
            assert km + spurs == pytest.approx(lengths[key], abs=0.03)
