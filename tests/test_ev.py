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
