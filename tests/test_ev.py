from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from probabling.cli import END, START
from probabling.model import Plan, Request, Scenarios, reliability, segment
from probabling.roads import Edge, Network, allowed
from probabling.search import Planner, frontier

EDGE = Edge(1, 2, 100, 5, 50, False, "primary", [[51.33, 12.33], [51.33, 12.40]])
NEXT = replace(EDGE, start=2, end=3, way=101)
TINY = SimpleNamespace(edges=[EDGE, NEXT], stations=[2])


def test_turn_history():
    assert allowed(EDGE, NEXT, [])
    assert not allowed(EDGE, NEXT, [(100, 101, "no_left_turn")])
    assert not allowed(EDGE, NEXT, [(100, 102, "only_straight_on")])
    assert not allowed(EDGE, replace(NEXT, end=1), [])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"battery": -1},
        {"vot": float("nan")},
        {"mode": "deadline"},
        {"confidence": 1.1},
        {"reach": 1},
    ],
)
def test_bad_request(kwargs):
    with pytest.raises(ValueError):
        Request(**kwargs)


def test_profile_limits():
    for limit in [10, 30, 50, 90]:
        for profile in ["normal", "eco"]:
            free, _, _ = segment(replace(EDGE, limit=limit), profile)
            assert free >= 60 * EDGE.km / limit


def test_charge_and_prefix():
    scenarios = Scenarios(42)
    req = Request(battery=1.1)
    direct = scenarios.evaluate(TINY, Plan((0, 1), "normal"), req)
    plan = Plan((0, 1), "normal", (1,))
    stop = scenarios.evaluate(TINY, plan, req)
    assert direct.status == "range" and stop.status == "ok"
    assert stop.charge > 0 and stop.pause > 3
    assert stop.drive == direct.drive
    assert stop.generalized == pytest.approx(stop.euros + req.vot * stop.minutes)
    assert reliability(req.battery + stop.charge - 0.01, stop.kwh) < req.reach
    assert scenarios.evaluate(TINY, plan, replace(req, battery=0.1)).status == "range"


def test_deadline_and_risk():
    req = Request(mode="deadline", deadline=0)
    s = Scenarios(42)
    plan = Plan((0,), "normal")
    late = s.evaluate(TINY, plan, req)
    assert late.status == "late" and late.on_time == 0
    assert s.evaluate(TINY, Plan((), "normal"), req).on_time == 1
    risky = s.evaluate(TINY, plan, replace(req, mode="averse"))
    assert risky.status == "ok" and risky.score > risky.generalized
    assert risky.kwh == late.kwh


def test_frontier():
    base = Scenarios(1).evaluate(TINY, Plan((0,), "normal"), Request())
    worse = replace(
        base,
        euros=base.euros + 1,
        generalized=base.generalized + 1,
        score=base.score + 1,
    )
    cheaper = replace(
        base,
        minutes=base.minutes + 5,
        euros=0,
        score=base.score + 3,
        generalized=base.generalized + 3,
    )
    assert frontier([worse, base, cheaper, base, replace(base, status="late")]) == [
        base,
        cheaper,
    ]


@pytest.fixture(scope="module")
def planner():
    if not Path("data/processed/leipzig.json").exists():
        pytest.skip("Run scripts/prepare.py to enable OSM integration tests")
    return Planner(Network())


@pytest.mark.parametrize("battery", [1.5, 2.95, 5])
def test_leipzig(planner, battery):
    net = planner.net
    start, end = net.snap(START), net.snap(END)
    req = Request(battery=battery)
    refs, results, _ = planner.run(start, end, req)

    def weight(r):
        return sum(planner.weights[i]["time"] for i in r.plan.path)

    assert weight(refs["A*"][0]) == pytest.approx(weight(refs["Dijkstra"][0]))
    best = frontier(results)[0]
    assert best.score <= min(r.score for r, _ in refs.values() if r.status == "ok")
    assert best.reach >= req.reach
    assert (best.charge > 0) == (battery == 1.5)
    assert net.edges[best.plan.path[0]].start == start
    assert net.edges[best.plan.path[-1]].end == end
    assert -1 not in net.graph and -2 not in net.graph


def test_same_node(planner):
    start = planner.net.snap(START)
    _, results, _ = planner.run(start, start, Request(battery=0))
    assert frontier(results)[0].minutes == 0


def corridor(count):
    """Directed road with a station at every junction."""
    import networkx as nx

    return SimpleNamespace(
        edges=[replace(EDGE, start=i, end=i + 1) for i in range(count)],
        graph=nx.path_graph(count, create_using=nx.DiGraph),
        stations=list(range(1, count)),
        coords={i: [51.33, 12.33 + i * 0.01] for i in range(count + 1)},
        out={i: [i] for i in range(count)},
    )


@pytest.mark.parametrize("limit", [None, 6, 9, 5, 0])
def test_six_stop_corridor(limit):
    req = Request(battery=1.1, capacity=1.1, max_stops=limit)
    net = corridor(7)
    refs, results, _ = Planner(net).run(0, 7, req)
    assert all(limit is None or len(r.sessions) <= limit for r in results)
    if limit is not None and limit < 6:
        assert not frontier(results)
        return
    best = frontier(results)[0]
    assert best.plan.stops == (1, 2, 3, 4, 5, 6)
    assert len(refs["Via Dijkstra"][0].sessions) == 6
    assert best.reach >= req.reach
    assert best.charge > req.capacity
    assert best.pause == pytest.approx(sum(s.minutes for s in best.sessions))
    assert best.euros >= 6 + 0.32 * best.kwh
    assert best.charge == pytest.approx(sum(s.charge for s in best.sessions))
    assert all(0 < s.charge <= req.capacity for s in best.sessions)
    assert (
        Scenarios(42).evaluate(net, best.plan, replace(req, max_stops=5)).status
        == "stops"
    )


def test_chargers_cannot_bridge_overlong_middle_leg():
    net = corridor(3)
    net.edges[1] = replace(EDGE, start=1, end=2, km=10)
    r = Scenarios(42).evaluate(
        net, Plan((0, 1, 2), "normal", (1, 2)), Request(battery=1.1, capacity=1.1)
    )
    assert r.status == "range"
    assert r.reach <= reliability(1.1, segment(net.edges[1], "normal")[2])


def test_skip_chargers_and_reject_invalid_settings():
    net = corridor(3)
    req = Request(battery=4, capacity=4, max_stops=0)
    r = Scenarios(42).evaluate(net, Plan((0, 1, 2), "normal", (1, 2)), req)
    assert r.status == "ok" and not r.sessions and not r.plan.stops
    assert r.pause == 0 and r.charge == 0
    for kwargs in (
        {"max_stops": -1},
        {"max_stops": 0.5},
        {"capacity": 0},
        {"capacity": 2, "battery": 3},
    ):
        with pytest.raises(ValueError):
            Request(**kwargs)


def test_two_stops_in_leipzig(planner):
    start = planner.net.snap(START)
    end = planner.net.snap((51.343, 12.42))
    req = Request(battery=1.15, capacity=1.25, max_stops=2)
    _, results, _ = planner.run(start, end, req)
    best = frontier(results)[0]
    assert len(best.sessions) == 2
    assert best.charge > req.capacity
    _, limited, _ = planner.run(start, end, replace(req, max_stops=1))
    assert not frontier(limited)
