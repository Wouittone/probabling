"""Directed charging sequences that leave the original road between sites."""

from dataclasses import replace

import numpy as np
import pytest
from test_continental_energy import Line, station

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ENGINE

pytest.importorskip("scipy")
pytest.importorskip("tzfpy")
from probabling.continent.planner import Planner


class LinkedLine(Line):
    def departures(self, destination, sites, table, budget):
        return {
            u: path.arcs.tolist()
            for u in sites
            if u <= destination
            and (path := self.route(u, destination, table)).weight <= budget
        }


@pytest.mark.skipif(not ENGINE.exists(), reason="Build the optional road engine first")
def test_link_can_change_both_chargers_and_skip_corridor_detours(tmp_path):
    from test_range_search import graph

    # Going from the first fast site through the main road to the other
    # requires 40 km. A 25 km directed road connects them directly. Its
    # approaches add just enough time to keep it off the original road.
    net = graph(
        tmp_path,
        8,
        [
            (0, 1, 26),
            (1, 2, 26),
            (2, 3, 26),
            (1, 4, 1),
            (4, 1, 7),
            (2, 5, 7),
            (5, 2, 1),
            (1, 6, 1),
            (6, 1, 1),
            (2, 7, 1),
            (7, 2, 1),
            (4, 5, 25),
        ],
    )
    d = Driving(Trip())
    debit = d.required(d.energy["normal"][0, 50, 0, 0], 1)
    req = Trip(
        capacity=33 * debit,
        battery=28 * debit,
        queue=0,
        traffic_scale=0,
        samples=256,
        max_stops=2,
    )
    planner = Planner(net, [station(4), station(5), station(6, 12), station(7, 12)])
    before = planner.solve(0, 3, req)
    new = planner.solve(0, 3, replace(req, station_links=True))
    a, b = before.alternatives[0], new.alternatives[0]
    assert [leg.station.node for leg in a.legs[1:]] == [6, 7]
    assert [leg.station.node for leg in b.legs[1:]] == [4, 5]
    assert b["score"] < a["score"]
    assert b["reach"] >= req.reach - 1e-12
    assert b["km"] == pytest.approx(79)
    assert a["score"] == new.diagnostics["station_links"]["original_score"]
    assert b["stops"] == 2
    assert (
        planner.solve(0, 3, replace(req, station_links=True, max_stops=1)).status
        == "stop_limit"
    )


@pytest.mark.parametrize("cap", [None, 0, 1, 2, 7])
@pytest.mark.parametrize("risk", ["neutral", "averse", "deadline"])
def test_directed_search_keeps_feasible_scores_and_user_limits(cap, risk):
    net = LinkedLine([36] * 8, speed=120)
    sites = [station(i, 50 + 10 * i) for i in range(1, 8)]
    planner = Planner(net, sites)
    req = Trip(
        capacity=23,
        battery=16,
        mode=risk,
        deadline=360 if risk == "deadline" else None,
        max_stops=cap,
        samples=200,
        adaptive_speed=True,
    )
    before = planner.solve(0, 8, req)
    after = planner.solve(0, 8, replace(req, station_links=True))
    info = after.diagnostics["station_links"]
    if before.alternatives:
        assert after.alternatives
        assert info["original_score"] == before.alternatives[0]["score"]
        assert after.alternatives[0]["score"] <= info["original_score"]
    if cap == 0:
        assert not info["sites"] and not info["road_searches"]
    if cap is None:
        assert after.alternatives and info["direct_legs"] > 0
    for choice in after.alternatives:
        assert choice["reach"] >= req.reach - 1e-12
        assert cap is None or choice["stops"] <= cap
        if risk == "deadline":
            assert choice["on_time"] >= req.confidence
        assert np.array_equal(
            np.concatenate([l.arcs for l in choice.legs]), np.arange(8)
        )


@pytest.mark.skipif(not ENGINE.exists(), reason="Build the optional road engine first")
def test_whole_trip_allowance_can_find_a_station_on_a_parallel_road(tmp_path):
    from test_range_search import graph

    # At 50 km/h the road through 4 takes 1.2 extra minutes. Its driveway
    # requires another 0.8 minutes for the return trip. There is no short
    # branch connecting it to the main road. Site 5 is a dead end.
    net = graph(
        tmp_path,
        6,
        [(0, 1, 34), (1, 2, 34), (2, 3, 32), (0, 4, 51), (4, 3, 50), (0, 5, 5)],
    )
    d = Driving(Trip())
    debit = d.required(d.energy["normal"][0, 50, 0, 0], 1)
    req = Trip(
        capacity=70 * debit,
        battery=55 * debit,
        queue=0,
        traffic_scale=0,
        samples=256,
        max_stops=1,
        adaptive_speed=True,
        station_links=True,
        charge_step=1,
    )
    fast = replace(station(4, 150), meters=100)
    planner = Planner(net, [station(1, 10), fast, station(5)])
    control = planner.solve(0, 3, req)
    limited = planner.solve(0, 3, replace(req, via_minutes=1.999))
    included = planner.solve(0, 3, replace(req, via_minutes=2))
    old = control.alternatives[0]
    assert old.legs[1].station.node == 1
    assert limited.diagnostics["via"]["eligible"] == 1
    assert limited.alternatives[0]["score"] == old["score"]
    info = included.diagnostics["via"]
    assert info["eligible"] == info["sites"] == 2
    assert info["original_score"] == old["score"]
    best = included.alternatives[0]
    assert best.legs[1].station == fast
    assert best["score"] < old["score"] and best["stops"] == 1
    assert best["km"] == pytest.approx(101.2)
    assert best["reach"] + 1e-12 >= req.reach
    solo = planner.solve(0, 3, replace(req, station_links=False, via_minutes=2))
    assert solo.alternatives[0]["score"] == best["score"]
    failed = planner.solve(0, 3, replace(req, via_minutes=2, unavailable=(fast.name,)))
    assert failed.alternatives[0]["score"] == old["score"]
    none = planner.solve(0, 3, replace(req, via_minutes=2, max_stops=0))
    assert (
        none.status == "range_without_charging"
        and not none.diagnostics["via"]["road_searches"]
    )
