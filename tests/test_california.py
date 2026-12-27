"""Cross-check the online snapshots and dashboard itinerary without network I/O."""

import importlib.util
import json
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path("benchmarks/north-america/sf-la")


def load(name):
    return json.loads((ROOT / f"{name}.json").read_bytes())


def test_each_online_query_uses_the_same_places_in_order():
    local = load("journey")
    online = load("online")
    stations = [
        leg["station"]["coordinates"]
        for leg in local["scenarios"]["dashboard"]["legs"][1:]
    ]
    assert len(online) == 4
    for name in ("osrm", "valhalla"):
        for via in ("direct", "two"):
            expected = [
                local["start"],
                *(stations if via == "two" else []),
                local["end"],
            ]
            result = online[name + "-" + via]
            url = urlsplit(result["url"])
            assert url.scheme == "https" and result["code"] == "200"
            assert len(result["sha256"]) == 64
            if name == "osrm":
                assert url.netloc == "router.project-osrm.org"
                route = url.path.split("/route/v1/driving/")[1]
                points = [
                    list(map(float, p.split(",")))[::-1] for p in route.split(";")
                ]
                assert max(result["snap_m"]) < 20
            else:
                assert url.netloc == "valhalla1.openstreetmap.de"
                query = json.loads(parse_qs(url.query)["json"][0])
                assert query["costing"] == "auto" and query["units"] == "kilometers"
                points = [[p["lat"], p["lon"]] for p in query["locations"]]
            assert points == expected
            assert len(result["legs"]) == len(expected) - 1
            for field in ("km", "seconds"):
                assert sum(r[field] for r in result["legs"]) == pytest.approx(
                    result[field], abs=0.002
                )
    times = sorted(datetime.fromisoformat(r["requested"]) for r in online.values())
    assert all((b - a).total_seconds() >= 15 for a, b in pairwise(times))


def test_two_stop_itinerary_and_shared_charging_adjustment():
    local = load("journey")
    runs = local["scenarios"]
    base = runs["dashboard"]
    assert local["direct"]["status"] == "range"
    assert local["fixed80"]["minutes"] - base["minutes"] == pytest.approx(
        16.58, abs=0.01
    )
    assert base["minutes"] - runs["optimized"]["minutes"] == pytest.approx(
        0.28, abs=0.01
    )
    for r in runs.values():
        legs = r["legs"]
        sites = [leg["station"] for leg in legs[1:]]
        assert [s["id"] for s in sites] == ["afdc-391134", "afdc-164459"]
        assert sum(l["minutes"] for l in legs) == pytest.approx(r["drive"])
        assert sum(l["km"] for l in legs) == pytest.approx(r["km"])
        assert sum(s["minutes"] for s in sites) == pytest.approx(r["pause"])
        assert r["drive"] + r["pause"] == pytest.approx(r["minutes"])
        assert r["reach"] >= 0.999 - 1e-12
        if r is not runs["optimized"]:
            assert [
                100 * l["target_kwh"] / local["capacity"] for l in legs
            ] == pytest.approx([80, 68, 66])
        elapsed = 0
        for leg in legs:
            if site := leg["station"]:
                assert elapsed == pytest.approx(site["arrival_min"])
                assert site["connector"] == "ccs"
                elapsed += site["minutes"]
            elapsed += leg["minutes"]
        assert elapsed == pytest.approx(r["minutes"])
    replay = runs["independent"]
    assert replay["on_time"] == pytest.approx(
        replay["on_time_hits"] / local["replay_samples"] * replay["reach"]
    )
    for name, expected in [("osrm-two", 480), ("valhalla-two", 428)]:
        online = load("online")[name]
        assert round(online["seconds"] / 60 + base["pause"]) == expected


@pytest.mark.skipif(
    importlib.util.find_spec("scipy") is None, reason="continental planner extras"
)
def test_integer_targets_never_round_down():
    import runpy

    from probabling.continent.search import Leg

    dashboard = runpy.run_path("scripts/continent/california.py")["dashboard"]
    legs = [
        Leg(None, level, "normal", (), None)
        for level in (61.6, 51.63576, 50.46493, 52.36, 77)
    ]
    result = dashboard(legs, 77)
    assert result[0] is legs[0]
    assert [l.target for l in result] == pytest.approx([61.6, 52.36, 50.82, 52.36, 77])
    assert all(new.target >= old.target for old, new in zip(legs, result, strict=True))


def test_weather_replay_and_effective_field_power_use_the_same_two_stops():
    newer = load("weather")
    default = newer["scenarios"]["dashboard"]
    original = load("journey")["scenarios"]["dashboard"]
    assert newer["request"]["samples"] == 32768
    assert [100 * l["target_kwh"] / 77 for l in default["legs"]] == pytest.approx(
        [80, 71, 68]
    )
    assert [l["km"] for l in default["legs"]] == pytest.approx(
        [l["km"] for l in original["legs"]]
    )
    for name, run in newer["scenarios"].items():
        assert run["status"] == "ok" and run["reach"] >= 0.999
        assert run["reach"] == default["reach"]
        assert run["kwh_sd"] == default["kwh_sd"]
        assert all(l["minutes_sd"] > 0 for l in run["legs"])
        for leg, base in zip(run["legs"][1:], original["legs"][1:], strict=True):
            station = leg["station"]
            assert station["id"] == base["station"]["id"]
            assert station["power_50_kw_sd"] > 0
            assert station["session_kw_sd"] > 0
        if name == "field":
            assert run["minutes"] > default["minutes"] + 15
            assert run["on_time"] < 0.9 < default["on_time"]
    sd = [
        newer["scenarios"][key]["minutes_sd"] for key in ["sd_1", "dashboard", "sd_5"]
    ]
    assert sd[0] < sd[1] < sd[2]
