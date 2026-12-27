"""Independent checks for per-link time and energy choices."""

import itertools
from dataclasses import replace

import numpy as np
import pytest

from probabling.continent.driving import Driving, Trip
from probabling.continent.pace import upgrades


def test_supported_speed_choices_match_exhaustive_weighted_sums():
    # Allow equal time and equal energy, non-monotone energy, and a
    # middle speed on, above or below the line through both extremes.
    rng = np.random.default_rng(42)
    assignments = np.array(list(itertools.product(range(3), repeat=5)))
    rows = np.arange(5)
    for _ in range(120):
        minutes = np.sort(rng.integers(1, 10, (3, 5)), axis=0).astype(float)
        energy = rng.integers(1, 10, (3, 5)).astype(float)
        start, links, targets, extra, saved = upgrades(minutes, energy)
        assert np.all(extra > 0) and np.all(saved >= 0)
        assert np.all(np.diff(saved / extra) <= 0)
        selected = start.copy()
        kwh = [energy[selected, rows].sum()]
        time = [minutes[selected, rows].sum()]
        for arc, choice in zip(links, targets, strict=True):
            selected[arc] = choice
            kwh.append(energy[selected, rows].sum())
            time.append(minutes[selected, rows].sum())
        assert np.array_equal(np.diff(kwh), extra)
        assert np.array_equal(-np.diff(time), saved)
        for rate in (0, 0.125, 0.35, 0.9, 1, 2.5, 10, 200):
            scores = minutes + rate * energy
            oracle = scores[assignments, rows].sum(axis=1).min()
            assert np.min(np.array(time) + rate * np.array(kwh)) == pytest.approx(
                oracle
            )


@pytest.fixture
def planner():
    pytest.importorskip("scipy")
    pytest.importorskip("tzfpy")
    from probabling.continent.planner import Planner

    return Planner


def test_adaptation_meets_a_deadline_that_no_uniform_speed_can_meet(planner):
    from test_continental_energy import Line

    network = Line([50, 50], speed=120)
    d = Driving(Trip(conditions=None))
    # One steady and one eco link exactly fill the risk-adjusted budget.
    battery = 50 * d.factor * sum(d.energy[m][0, 120, 0, 0] for m in ("steady", "eco"))
    request = Trip(
        conditions=None,
        battery=battery,
        traffic_scale=0,
        mode="deadline",
        deadline=59,
        deadline_validation=0.95,
        max_stops=0,
        samples=512,
    )
    plan = planner(network, [])
    assert plan.solve(0, 2, request).status == "deadline"
    mixed = plan.solve(0, 2, replace(request, adaptive_speed=True))
    assert mixed.status == "ok"
    best = mixed.alternatives[0]
    assert best.legs[0].mode == "adaptive"
    assert sorted(best.legs[0].cruise) == [1, 2]
    assert best["stops"] == 0 and best["reach"] == pytest.approx(0.999)
    assert best["minutes"] < request.deadline
    assert best["deadline_check"]["lower"] >= request.confidence
    assert mixed.diagnostics["adaptive_speed"]["original_score"] is None
    assert mixed.diagnostics["adaptive_speed"]["extra_evaluations"] == 1
    summary = mixed.as_dict(network)["alternatives"][0]["legs"][0]["speed_effect"]
    assert summary["road_km"] == summary["reduced_km"] == 100
    assert summary["reduced_on_assumed_km"] == 0
    assert summary["extra_base_minutes"] == pytest.approx(best["drive"] - 50)
    normal = 100 * d.energy["normal"][0, 120, 0, 0]
    assert summary["saved_kwh"] == pytest.approx(normal - best["kwh"])
    # Five km held for diversion uses the same energy that would buy speed.
    reserved = replace(
        request, adaptive_speed=True, deviation_minutes=10, deviation_km=5
    )
    assert plan.solve(0, 2, reserved).status != "ok"


@pytest.mark.parametrize("curve", ("id4", "model3", "ioniq5", "leaf"))
@pytest.mark.parametrize("mode", ("averse", "neutral"))
def test_adaptation_preserves_the_original_scores_and_rechecks_charging(
    planner, curve, mode
):
    from test_continental_energy import Line, station

    request = Trip(
        curve=curve,
        mode=mode,
        battery=4,
        capacity=19,
        ac_kw=6.6,
        max_stops=3,
        samples=256,
        deviation_minutes=15,
        deviation_km=3,
    )
    network = Line([8, 24, 28, 29, 34, 18, 30], 110)
    network.arcs["speed"] = [45, 80, 120, 115, 100, 120, 90]
    sites = [
        replace(station(1, 25), plug=request.connector, meters=33),
        replace(station(3, 7), plug=request.ac_connector, meters=46),
        replace(station(5, 110), plug=request.connector, meters=58),
    ]
    route = planner(network, sites)
    original = route.solve(0, len(network.arcs), request)
    assert original.status == "ok"
    req = replace(request, adaptive_speed=True)
    mixed = route.solve(0, len(network.arcs), req)
    diag = mixed.diagnostics["adaptive_speed"]
    assert diag["original_score"] == original.alternatives[0]["score"]
    assert mixed.alternatives[0]["score"] <= diag["original_score"] + 1e-8
    for option in mixed.as_dict(network)["alternatives"]:
        assert option["stops"] == 3 and option["reach"] >= request.reach - 1e-12
        assert option["legs"][2]["station"]["connector"] == request.ac_connector
        for leg in option["legs"]:
            assert leg["deviation_kwh_at_q"] > 0
            assert np.all(np.array(leg["modeled_kmh"]) <= leg["posted_kmh"])
            assert leg["target_kwh"] <= request.capacity
            effect = leg["speed_effect"]
            assert 0 <= effect["reduced_km"] <= effect["road_km"] <= leg["km"] + 1e-8
            assert effect["extra_base_minutes"] >= 0
            assert effect["road_km"] == pytest.approx(
                network.arcs[leg["arc_ids"]]["dm"].sum() / 10000
            )


def test_adaptation_handles_stopped_origin_and_station_at_origin(planner):
    from test_continental_energy import Line, station

    route = planner(Line([10, 12], 120), [station(0)])
    req = Trip(battery=0, adaptive_speed=True, samples=128)
    same = route.solve(0, 0, req)
    assert same.alternatives[0]["minutes"] == 0
    assert same.diagnostics["adaptive_speed"]["extra_evaluations"] == 0
    trip = route.solve(0, 2, req)
    assert trip.alternatives[0]["stops"] == 1
    assert trip.alternatives[0]["legs"][0]["km"] == 0
    origin = trip.as_dict(route.network)["alternatives"][0]["legs"][0]
    assert not any(origin["speed_effect"].values())
    assert (
        route.solve(0, 2, replace(req, max_stops=0)).status == "range_without_charging"
    )


def test_speed_effect_separates_assumed_and_posted_caps_and_extra_heater_demand():
    from test_continental_energy import Line

    from probabling.continent.graph import ASSUMED
    from probabling.continent.pace import speed_effect
    from probabling.continent.search import Leg

    network = Line([10, 20, 15, 41], speed=60)
    network.arcs["flags"] = [0, ASSUMED, ASSUMED, 0]
    driving = Driving(Trip(hvac_kw=6.0))
    leg = Leg(None, 70, "adaptive", np.arange(4), None, bytes((0, 1, 0, 2)))
    targets = np.array([60.0, 54.6, 60.0, 50.0])
    result = speed_effect(leg, driving, network.arcs, targets)
    assert result["road_km"] == 86
    assert result["reduced_km"] == 61
    assert result["reduced_on_assumed_km"] == 20
    assert result["extra_base_minutes"] > 0
    assert result["saved_kwh"] < 0
    with pytest.raises(ValueError, match="exceeds"):
        speed_effect(leg, driving, network.arcs, targets + 1)
