"""Small controlled corridors for the speed and charger comparison."""

from dataclasses import replace

import numpy as np
import pytest
from test_continental_energy import Line, station

from probabling.continent.driving import Driving, Trip

pytest.importorskip("scipy")
from probabling.continent.cruise import Comparison, Roads


def test_speed_ceiling_preserves_lower_limits_and_landmark_validity():
    driver = Driving(Trip(), cruise_mph=60)
    assert driver.speed["normal"][0, 120, 0] == pytest.approx(96.56064)
    assert driver.speed["normal"][0, 50, 0] == 50
    assert driver.lower_weights("energy") == (0, 0)
    assert driver.lower_weights("generalized") == (driver.req.vot, 0)
    for speed in [0, -1, float("nan"), float("inf")]:
        with pytest.raises(ValueError):
            Driving(Trip(), cruise_mph=speed)


class Corridor(Line):
    def snap(self, point):
        return point, 0.0

    def via(self, origin, destination, sites, table, limit):
        return [
            (
                self.route(origin, i, table).weight,
                self.route(i, destination, table).weight,
            )
            for i in sites
        ]

    def departures(self, destination, sources, table, limit):
        return {i: self.route(i, destination, table).arcs.tolist() for i in sources}


def setup_trip():
    req = Trip(curve="leaf", max_stops=2, samples=128, traffic_scale=0, queue=0)
    g = Corridor([55, 55, 80], speed=120)
    sites = {i: replace(station(i, 50), plug=req.connector) for i in (1, 2)}
    roads = Roads.build(g, 0, 3, req, sites, 0)
    return req, roads


def test_stop_choices_use_same_roads_and_keep_prefix_inventory():
    req, roads = setup_trip()
    count = []
    for speed in (75, 60):
        compare = Comparison(roads, req, speed)
        winner = compare.search()
        assert winner["status"] == "ok"
        count.append(winner["stops"])
        assert np.array_equal(
            np.concatenate([leg.arcs for leg in winner.legs]), [0, 1, 2]
        )
        decisions = compare.choices(winner)
        assert len(decisions) == len(winner.legs)
        assert [x["id"] for x in decisions[0]["options"]] == ["1", "2", "end"]
        assert decisions[0]["options"][-1]["reason"] == "insufficient_range"
        chosen = [next(x for x in d["options"] if x["chosen"]) for d in decisions]
        assert all(x["reason"] == "selected" for x in chosen)
        assert np.prod([x["reach"] for x in chosen]) == pytest.approx(winner["reach"])
        assert chosen[-1]["id"] == "end"
        assert chosen[-1]["score"] == pytest.approx(winner["score"])
        assert all(
            x["required_pct"] <= d["target_pct"]
            for x, d in zip(chosen, decisions, strict=True)
        )
    assert count == [2, 1]


def test_cruise_comparison_restricts_only_its_own_controlled_experiment():
    req, roads = setup_trip()
    for changed in (
        replace(req, max_stops=None),
        replace(req, mode="averse"),
        replace(req, deviation_km=5, deviation_minutes=5),
    ):
        with pytest.raises(ValueError):
            Comparison(roads, changed, 65)
    assert Comparison(roads, replace(req, battery=0), 75).search() is None


def test_replay_preserves_station_choices_and_accounts_for_all_correlations():
    from probabling.continent.weather import Conditions

    req, roads = setup_trip()
    roads.network.offsets = np.array([0, 1, 2, 3, 3], dtype=np.uint32)
    req = replace(req, conditions=Conditions(), samples=512)
    comparison = Comparison(roads, req, 75)
    winner = comparison.search()
    assert winner["stops"] == 2
    summary = comparison.summary(winner, replay_samples=2048)
    assert summary["replay_seed"] != req.seed
    check = summary["replay"]
    assert check["minutes_sd"] > 0
    chosen = [
        next(x for x in d["options"] if x["chosen"]) for d in summary["decisions"]
    ]
    assert np.prod([o["reach"] for o in chosen]) == pytest.approx(check["reach"])
    for decision, selected, step in zip(
        summary["decisions"], chosen, check["legs"], strict=True
    ):
        assert selected["search_score"] == winner["score"]
        assert selected["reach_mc_se"] >= 0
        assert selected["kwh_sd"] == pytest.approx(step["kwh_sd"])
        assert selected["margin_sd"] == pytest.approx(
            (decision["target_pct"] * req.capacity / 100 - step["kwh"]) / step["kwh_sd"]
        )
    with pytest.raises(ValueError):
        comparison.choices(winner, replay=Comparison(roads, req, 60))
