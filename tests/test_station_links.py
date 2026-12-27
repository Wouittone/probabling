"""Directed charging sequences that leave the original road between sites."""

from dataclasses import replace

import numpy as np
import pytest
from test_continental_energy import Line, station

from probabling.continent.driving import Driving, Trip
from probabling.continent.graph import ENGINE
from probabling.continent.weather import Conditions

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
@pytest.mark.parametrize("conditions", [None, Conditions()])
def test_link_can_change_both_chargers_and_skip_corridor_detours(tmp_path, conditions):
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
        conditions=conditions,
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
    assert planner.solve(
        0, 3, replace(req, station_links=True, max_stops=1)
    ).status == ("search_exhausted" if conditions else "stop_limit")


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


def test_curve_selection_distinguishes_vehicle_acceptance_from_station_power():
    from probabling.continent.links import Position, select
    from probabling.continent.search import Branch

    choices = [
        Position(Branch(station(i, power), 0, 0, access_minutes=access), i, 0)
        for i, (power, access) in enumerate([(350, 8), (150, 5), (50, 4), (5, 0)])
    ]
    driver = Driving(Trip(curve="leaf", plug="ccs"))
    narrow, primary = select(driver, choices)
    wider, original = select(driver, choices, compare_curves=True)
    assert original == primary == {0, 3}
    assert [p.branch.station.node for p in narrow] == [0, 3]
    # The Leaf can draw at most 46 kW. Both 50 and 150 kW stations
    # therefore beat the 350 kW detour for the same amount of energy.
    assert [p.branch.station.node for p in wider] == [0, 1, 2, 3]
    fast_pack = Driving(Trip(curve="ioniq5"))
    wider, _ = select(fast_pack, choices, compare_curves=True)
    assert 2 not in [p.branch.station.node for p in wider]


@pytest.mark.skipif(not ENGINE.exists(), reason="Build the optional road engine first")
def test_curve_shortlist_preserves_prior_paths_and_reduces_high_soc_time(tmp_path):
    from test_range_search import graph

    from probabling.continent.links import StationLinks
    from probabling.continent.search import Corridor
    from probabling.continent.simulate import Simulation

    net = graph(
        tmp_path, 4, [(0, 3, 129), (0, 1, 41), (1, 3, 89), (0, 2, 48), (2, 3, 83)]
    )
    req = Trip(
        curve="leaf", plug="ccs", via_minutes=5, traffic_scale=0, queue=0, max_stops=1
    )
    base = Driving(req)
    debit = base.required(base.energy["normal"][0, 50, 0, 0], 1)
    driving = Driving(replace(req, capacity=100 * debit, battery=55 * debit))
    path = net.route(0, 3, driving.time).arcs
    route = Corridor(net, 0, path, driving, {})
    first, second = station(1, 100), station(2, 62.5)
    narrow = StationLinks(route, via_sites={1: first})
    both = StationLinks(route, via_sites={1: first, 2: second})
    assert both.original_sites == 1 and both.eligible == 2
    assert both.searches == narrow.searches == 2
    sim = Simulation(net, driving)
    before = sim.run(sim.adjust_targets(narrow.solve()[0]))
    original = sim.run(
        sim.adjust_targets(both.solve(predecessors=both.original_predecessors)[0])
    )
    assert before.data == original.data
    options = [sim.run(sim.adjust_targets(legs)) for legs in both.solve()]
    winner = min(options, key=lambda x: x["score"])
    assert winner.legs[1].station == second
    assert winner["km"] > original["km"]
    assert winner["pause"] < original["pause"]
    assert winner["score"] < original["score"]
    assert winner["stops"] == 1 and winner["status"] == "ok"


def test_unrestricted_station_links_preserve_different_visit_counts():
    # A four-stop prefix wins the ordinary SOC bucket before the speed and
    # charging refinements can make the shorter visit list competitive.
    net = LinkedLine([44, 25, 54, 33, 45, 53, 73, 39], speed=110)
    powers = [50, 120, 250, 250, 150, 120, 150]
    planner = Planner(net, [station(i, kw) for i, kw in enumerate(powers, 1)])
    req = Trip(
        conditions=None,
        capacity=38,
        battery=30,
        samples=200,
        adaptive_speed=True,
        station_links=True,
        charge_step=1,
    )
    out = planner.solve(0, 8, req)
    best = out.alternatives[0]
    control = out.diagnostics["stop_counts"]
    assert best["score"] < control["original_score"] - 0.5
    assert [leg.station.node for leg in best.legs[1:]] == [3, 5, 7]
    assert control["extra_evaluations"] > 0
    assert best["reach"] >= req.reach - 1e-12
    capped = planner.solve(0, 8, replace(req, max_stops=2))
    assert "stop_counts" not in capped.diagnostics
    assert all(ev["stops"] <= 2 for ev in capped.alternatives)
