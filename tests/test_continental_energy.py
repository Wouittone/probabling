"""Small deterministic tests for road weights and charging transitions."""

from dataclasses import replace

import numpy as np
import pytest

from probabling.charging import CURVES
from probabling.continent.driving import MODES, Driving, Trip
from probabling.continent.graph import ARC
from probabling.continent.search import Corridor
from probabling.continent.stations import Station


class Line:
    """Straight road with independently switchable stations at junctions."""

    def __init__(self, lengths, speed=100):
        self.arcs = np.array(
            [
                (i, round(km * 10000), i, 0, speed, 0, 0)
                for i, km in enumerate(lengths, 1)
            ],
            dtype=ARC,
        )
        self.offsets = np.arange(len(lengths) + 2, dtype=np.uint32)
        self.offsets[-1] -= 1
        self.coords = np.zeros((len(lengths) + 1, 2), dtype=np.int32)
        self.coords[:, 1] = np.arange(len(lengths) + 1) * 2_000_000

    calibrated = False

    def route(self, origin, destination, table, **kwargs):
        from probabling.continent.graph import PathResult, cost

        path = np.arange(origin, destination, dtype=np.uint32)
        return PathResult(path, float(cost(table, self.arcs[path]).sum()), len(path))

    def check_path(self, origin, destination, path):
        assert np.array_equal(path, np.arange(origin, destination))

    def vertices(self, origin, path):
        return np.r_[origin, self.arcs["head"][path]]

    def access(self, vertices, sites, table, budget):
        return [(v, i, i, 0, [], []) for i, v in enumerate(vertices) if v in sites]

    def approaches(self, origin, sites, table, budget):
        return {
            v: path.arcs.tolist()
            for v in sites
            if v >= origin and (path := self.route(origin, v, table)).weight <= budget
        }


def station(node, kw=150, name=None):
    return Station(name or str(node), node, kw, 0, 0, node * 0.2, "ccs", "", "US")


def corridor(req, lengths, sites, speed=100):
    net = Line(lengths, speed)
    return Corridor(
        net, 0, np.arange(len(lengths), dtype=np.uint32), Driving(req), sites
    )


@pytest.mark.parametrize("curve", CURVES)
def test_profile_defaults_and_speed_caps(curve):
    req = Trip(curve=curve)
    assert req.capacity == CURVES[curve].usable_kwh
    assert req.battery == 0.8 * req.capacity
    d = Driving(req)
    for mode in MODES:
        assert np.all(d.speed[mode][:, 1:, :] <= np.arange(1, 151)[None, :, None])
        assert (d.energy[mode][..., 0] > 0).all()
    assert d.energy["eco"][0, 120, 0, 0] < d.energy["normal"][0, 120, 0, 0]


@pytest.mark.parametrize(
    "options",
    [
        {"curve": "bad"},
        {"plug": "chad"},
        {"battery": 78},
        {"samples": 1.5},
        {"departure_hour": 24},
        {"public_price": float("nan")},
        {"hvac_kw": -1},
        {"hvac_kw": float("inf")},
        {"hvac_kw": float("nan")},
        {"max_stops": -1},
        {"deviation_km": 10},
        {"deviation_minutes": -1},
        {"queue": -1},
    ],
)
def test_bad_request(options):
    with pytest.raises(ValueError):
        Trip(**options)


def test_seven_stops_and_bounded_search():
    req = Trip(capacity=10, battery=10)
    step = (
        0.73
        * req.capacity
        / Driving(req).required(Driving(req).energy["eco"][0, 100, 0, 0], 1)
    )
    sites = {i: station(i) for i in range(1, 8)}
    run = corridor(req, [step] * 8, sites)
    route = run.solve()[0]
    assert [leg.station.node for leg in route[1:]] == list(range(1, 8))
    assert np.array_equal(np.concatenate([leg.arcs for leg in route]), run.path)
    assert all(0 < leg.target <= req.capacity for leg in route)
    assert any(leg.target < req.capacity for leg in route[1:])
    for limit in (0, 6, 7):
        assert bool(
            corridor(replace(req, max_stops=limit), [step] * 8, sites).solve()
        ) == (limit == 7)
    del sites[4]
    assert not corridor(req, [step] * 8, sites).solve()


def test_zero_battery_can_charge_only_at_origin():
    req = Trip(battery=0)
    assert corridor(req, [30], {0: station(0)}).solve()[0][1].station.node == 0
    assert not corridor(req, [30], {0: replace(station(0), meters=2)}).solve()
    assert not corridor(req, [30], {}).solve()


def test_loose_stop_limit_retains_eligible_uncapped_labels(simulate):
    # Stratifying the beam by stops alone lost an eligible, cheaper plan
    # on this corridor with four different station power levels.
    lengths = [23, 45, 50, 22, 46, 36, 54, 12]
    powers = [150, 50, 30, 150, 50, 150, 200]
    sites = {i: station(i, kw) for i, kw in enumerate(powers, 1)}
    req = Trip(conditions=None, capacity=23, battery=16, max_stops=5, samples=256)
    capped = corridor(req, lengths, sites, 120)
    free = corridor(replace(req, max_stops=None), lengths, sites, 120)
    sim = simulate(capped.network, capped.driving)
    eligible = [sim.run(p)["score"] for p in free.solve() if len(p) <= 6]
    candidates = [sim.run(p) for p in capped.solve()]
    assert all(v["status"] == "ok" and v["stops"] <= 5 for v in candidates)
    assert min(v["score"] for v in candidates) <= min(eligible)


def test_shared_departures_preserve_policy_and_incoming_inventory():
    # Each station can be reached with different purchases and arrival
    # times. Only departures from the same incoming label are reusable.
    # Freeze the decisions of the original, uncached transition loop.
    lengths = [23, 45, 50, 22, 46, 36, 54, 12]
    powers = [150, 50, 30, 150, 50, 150, 200]
    sites = {i: station(i, kw) for i, kw in enumerate(powers, 1)}
    req = Trip(conditions=None, capacity=23, battery=16, departure_hour=15.3)
    run = corridor(req, lengths, sites, 120)
    for policy, visits, targets in (
        ("fixed80", [1, 2, 3, 4, 5, 6, 7], [18.4] * 7),
        ("full", [1, 2, 4, 5, 6], [23] * 5),
        ("normal", [1, 2, 4, 5, 6], [18.4, 20.48650, 18.4, 10.24325, 18.77929]),
        ("mixed", [1, 3, 4, 6], [21.23589, 4.91778, 18.32992, 18.77929]),
    ):
        legs = run.solve(policy)[0]
        assert [leg.station.node for leg in legs[1:]] == visits
        assert [leg.target for leg in legs[1:]] == pytest.approx(targets, abs=5.1e-6)
        if policy == "mixed":
            assert [leg.mode for leg in legs] == [
                "normal",
                "eco",
                "eco",
                "eco",
                "normal",
            ]
        else:
            assert all(leg.mode == "normal" for leg in legs)


def test_energy_quantile_and_flexible_allowance():
    d = Driving(Trip(deviation_minutes=10, deviation_km=15))
    assert d.required(0.2 * 185, 185) == pytest.approx(
        (37 + 15 * d.deviation_rate) * d.factor
    )
    assert d.required(0, 0) == 0
    assert Driving(Trip()).required(37, 185) == pytest.approx(37 * d.factor)


@pytest.fixture
def simulate():
    pytest.importorskip("scipy")
    from probabling.continent.simulate import Simulation

    return Simulation


def test_common_draws_and_cost_identity(simulate):
    req = Trip(conditions=None, capacity=19, battery=8, deadline=300, mode="averse")
    c = corridor(req, [25, 45, 50], {1: station(1), 2: station(2)})
    legs = c.solve()[0]
    sim = simulate(c.network, c.driving)
    result = sim.run(legs)
    assert result.data == sim.run(legs).data
    assert result["status"] == "ok" and result["stops"] >= 1
    assert result["pause"] > 0
    assert result["drive"] + result["pause"] == pytest.approx(result["minutes"])
    assert result["euros"] == pytest.approx(
        sum(result[k] for k in ("initial_eur", "tolls_eur", "charging_eur"))
    )
    assert result["euros"] + result["minutes"] * req.vot == pytest.approx(
        result["generalized"]
    )
    assert result["score"] > result["generalized"]
    assert result["p50"] <= result["p90"] <= result["p95"]
    assert result["reach"] == pytest.approx(req.reach)
    assert 0 < result["on_time"] <= result["arrival_probability"]
    assert result["purchased_remaining_kwh"] <= result["charge"]
    stop = result["legs"][1]["station"]
    assert stop["arrival_kwh"] + stop["added_kwh"] == pytest.approx(
        legs[1].target, abs=1e-6
    )
    assert sum(x["minutes"] for x in result["legs"]) == pytest.approx(result["drive"])


def test_analytic_range_includes_carry_and_unpriced_failures(simulate):
    from probabling.model import reliability

    req = Trip(capacity=25, battery=15, samples=1, deadline=10000)
    c = corridor(req, [25, 75], {1: station(1)})
    a, b = c.solve()[0]
    result = simulate(c.network, c.driving).run((a, replace(b, target=1)))
    # A low target must not throw away energy already on board.
    assert result["reach"] == pytest.approx(reliability(15, result["kwh"]))
    assert result["on_time"] == result["reach"]
    assert result["status"] == "range"
    assert result["charge"] == pytest.approx(0)
    with pytest.raises(ValueError):
        simulate(c.network, c.driving).run((a, replace(b, target=26)))


def test_simulation_respects_station_limits_and_connector(simulate):
    c = corridor(Trip(capacity=19, battery=8), [25, 45], {1: station(1)})
    a, b = c.solve()[0]
    sim = simulate(c.network, c.driving)
    normal = sim.run((a, b))
    slow = replace(b.station, kw=20)
    capped = sim.run((replace(a, destination=slow), replace(b, station=slow)))
    assert capped["pause"] > normal["pause"]
    assert capped["charge"] == pytest.approx(normal["charge"])
    bad = replace(slow, plug="nacs")
    with pytest.raises(ValueError):
        sim.run((replace(a, destination=bad), replace(b, station=bad)))


def test_deadline_inclusive_and_zero_distance(simulate):
    req = Trip(battery=0, deadline=0, mode="deadline")
    c = corridor(req, [], {})
    ev = simulate(c.network, c.driving).run(c.direct("normal"))
    assert ev["minutes"] == ev["euros"] == ev["km"] == 0
    assert ev["on_time"] == ev["reach"] == 1
    assert ev["status"] == "ok"
    req = replace(req, battery=50)
    c = corridor(req, [100], {})
    ev = simulate(c.network, c.driving).run(c.direct("normal"))
    assert ev["status"] == "late" and ev["on_time"] == 0


def test_pareto_examples_and_break_even(simulate):
    from probabling.continent.planner import explain, frontier

    def e(minutes, euros, status="ok"):
        return {
            "minutes": minutes,
            "euros": euros,
            "penalty": 0.0,
            "score": euros + 0.8 * minutes,
            "stops": 0,
            "status": status,
        }

    a, b = e(30, 12), e(40, 10)
    results = frontier([b, e(40, 11), a, e(30, 12), e(29, 1, "late")])
    assert results == [a, b]
    assert "below €0.20/min" in explain(b, a)
    assert "above €0.20/min" in explain(a, b)
    almost_a = e(30.01, 11.999)
    c = e(32, 11)
    assert frontier([a, b, almost_a, c], for_display=True) == [a, b, c]
    assert frontier([a, b, almost_a, c]) == [a, b, almost_a]
    assert "€0.00/min" not in explain(e(300, 11.99), a)


def test_one_stop_matches_enumeration(simulate):
    """Enumerate all station, speed and target choices on a short corridor."""
    from probabling.continent.planner import Planner
    from probabling.continent.search import Leg

    req = Trip(
        conditions=None,
        capacity=16,
        battery=11,
        max_stops=1,
        queue=0,
        traffic_scale=0,
        samples=1024,
    )
    c = corridor(req, [25, 20, 35], {1: station(1, 25), 2: station(2, 200)}, speed=120)
    sim = simulate(c.network, c.driving)
    options = []
    sites = [b.station for b in c.branches if b.station]
    for s in sites:
        left, right = c.path[: s.node], c.path[s.node :]
        for first in MODES:
            for second in MODES:
                summary = c.driving.summarize(c.network.arcs[right], second)
                needed = c.driving.required(
                    float(summary[:, 3].sum()), float(summary[:, 0].sum())
                )
                for target in [
                    needed,
                    *(req.capacity * x for x in (0.4, 0.65, 0.8, 1.0)),
                ]:
                    plan = (
                        Leg(None, req.battery, first, left, s),
                        Leg(s, target, second, right, None),
                    )
                    ev = sim.run(plan)
                    if ev["status"] == "ok":
                        options.append(ev["score"])
    result = Planner(c.network, sites).solve(0, 3, req)
    assert result.status == "ok"
    best = result.alternatives[0]
    assert best["score"] == pytest.approx(min(options))
    assert best["stops"] == 1
    assert best.legs[1].station.kw == 200
    assert best["score"] < result.baselines["full"]["score"]
    assert result.as_dict(c.network)["alternatives"][0]["legs"][0]["posted_kmh"] == [
        120,
        120,
    ]


def test_speed_can_avoid_a_stop_and_enforce_user_cap(simulate):
    from probabling.continent.planner import Planner

    d = Driving(Trip())
    battery = (
        100
        * d.factor
        * (d.energy["eco"][0, 120, 0, 0] + d.energy["steady"][0, 120, 0, 0])
        / 2
    )
    planner = Planner(Line([50, 50], speed=120), [station(1, 20)])
    req = Trip(battery=battery, connect=25)
    result = planner.solve(0, 2, req)
    assert result.baselines["fastest_road"]["status"] == "range"
    assert result.baselines["normal"]["stops"] == 1
    assert result.alternatives[0].legs[0].mode == "eco"
    assert result.alternatives[0]["stops"] == 0
    assert (
        planner.solve(0, 2, replace(req, battery=5, max_stops=0)).status
        == "range_without_charging"
    )
    assert (
        planner.solve(0, 2, replace(req, mode="deadline", deadline=10)).status
        == "deadline"
    )


def test_strict_outage_limits_and_restored_reserve(simulate):
    from probabling.continent.planner import Planner
    from probabling.continent.recovery import Incident, recover

    planner = Planner(
        Line([5, 5, 50]), [station(1), station(1, name="duplicate"), station(2)]
    )
    req = Trip(
        capacity=19,
        battery=10,
        max_stops=3,
        departure_hour=23,
        deadline=200,
        mode="deadline",
    )
    incident = Incident("1", 5, 0, 100, 5, 55, 90, 50, completed_stops=1, spent_km=1)
    strict = recover(planner, 0, 3, req, incident)
    assert strict.status == "alert" and not strict.alternatives
    assert strict.diagnostics["reason"] == "strict_fallback"
    assert strict.request.battery == incident.battery
    assert strict.diagnostics["failed_site"] == incident.failed_site
    with pytest.raises(ValueError, match="inventory"):
        recover(planner, 0, 3, req, replace(incident, battery=100))
    flex = replace(req, deviation_km=10, deviation_minutes=30, deviation_euros=5)
    outcome = recover(planner, 0, 3, flex, incident)
    assert outcome.status == "ok"
    assert outcome.request.departure_hour == pytest.approx(2 / 3)
    assert outcome.request.max_stops == 2 and outcome.request.deadline == 100
    for baseline in outcome.baselines.values():
        if baseline and baseline["status"] == "ok":
            assert incident.accepts(baseline, outcome.request)
    winner = outcome.alternatives[0]
    assert winner["legs"][1]["station"]["id"] == "2"
    assert winner["deviation"]["added_km"] == pytest.approx(6)
    assert winner["initial_eur"] == 0
    d = Driving(flex)
    assert winner["legs"][0]["deviation_kwh_at_q"] == pytest.approx(
        4 * d.deviation_rate * d.factor
    )
    assert winner["legs"][1]["deviation_kwh_at_q"] == pytest.approx(
        10 * d.deviation_rate * d.factor
    )
    for request in [
        replace(flex, deviation_km=5.9),
        replace(flex, deadline=99),
        replace(flex, max_stops=1),
    ]:
        result = recover(planner, 0, 3, request, incident)
        assert result.status == "alert" and not result.alternatives


def test_recovery_all_limits_inclusive(simulate):
    from probabling.continent.recovery import Incident

    incident = Incident("1", 5, 5, 0, 20, 100, 60, 10)
    req = Trip(deviation_km=15, deviation_minutes=10, deviation_euros=3)
    ev = {"stops": 1, "km": 115, "minutes": 70, "euros": 13, "legs": [{"km": 35}]}
    assert incident.accepts(ev, req)
    for key in ("km", "minutes", "euros"):
        assert not incident.accepts({**ev, key: ev[key] + 0.01}, req)
    assert not incident.accepts({**ev, "stops": 0}, req)
    assert not replace(incident, spent_minutes=1).accepts(ev, req)
    assert incident.accepts({**ev, "euros": 500}, replace(req, deviation_euros=None))


def test_local_aggregate_consent_age_and_replay(simulate):
    from datetime import date, timedelta

    from probabling.continent.aggregates import DeviceHistogram, Observations
    from probabling.continent.planner import Planner

    net = Line([10])
    collector = DeviceHistogram()
    monday = date(2026, 1, 5)
    collector.add(0, monday, 12, 4)
    assert not collector.export(net)["histograms"]
    collector.opt_in(True)
    for _ in range(4):
        collector.add(0, monday, 12, 4)
    assert not collector.export(net)["histograms"]
    for _ in range(296):
        collector.add(0, monday + timedelta(days=2), 12, 4)
    payload = collector.export(net)
    assert len(payload["histograms"]) == 1
    assert payload["histograms"][0]["week"] == monday.isoformat()
    collector.opt_in(False)
    assert not collector.export(net)["histograms"]
    fresh = Observations(net, payload, monday + timedelta(days=3))
    old = Observations(net, payload, monday + timedelta(days=365))
    req = Trip()
    prior = Planner(net, []).solve(0, 1, req)
    slow = Planner(net, [], fresh).solve(0, 1, req)
    stale = Planner(net, [], old).solve(0, 1, req)
    assert "local_traffic" in slow.diagnostics["settled"]
    assert slow.alternatives[0]["minutes"] > 2 * prior.alternatives[0]["minutes"]
    assert stale.alternatives[0]["minutes"] == pytest.approx(
        prior.alternatives[0]["minutes"], abs=0.1
    )
    assert slow.alternatives[0]["traffic_evidence"]["observations"] == 300
    assert slow.alternatives[0]["traffic_evidence"]["coverage"] == 1
    assert "stale_local_data" in stale.as_dict(net)["alternatives"][0]["warnings"]
    off_peak = Planner(net, [], fresh).solve(0, 1, replace(req, departure_hour=8))
    assert "cold_start" in off_peak.as_dict(net)["alternatives"][0]["warnings"]
    payload["histograms"][0]["head"] += 1
    with pytest.raises(ValueError):
        Observations(net, payload, monday)


def test_delayed_entry_after_charging_uses_next_hour(simulate):
    from datetime import date

    from probabling.continent.aggregates import DeviceHistogram, Observations
    from probabling.continent.planner import Planner

    net = Line([10, 30])
    capture = DeviceHistogram()
    capture.opt_in(True)
    day = date(2026, 1, 5)
    for _ in range(100):
        capture.add(1, day, 13, 2)
    observed = Observations(net, capture.export(net), day)
    planner = Planner(net, [station(1, 50)], observed)
    r = Trip(battery=3, capacity=15, departure_hour=12.65, connect=15, queue=0)
    late = planner.solve(0, 2, r).alternatives[0]
    early = planner.solve(0, 2, replace(r, departure_hour=12)).alternatives[0]
    assert late["stops"] == early["stops"] == 1
    assert late["traffic_evidence"]["coverage"] == pytest.approx(0.75)
    assert early["traffic_evidence"]["coverage"] == 0
    assert late["drive"] > early["drive"]


def test_html_and_json_can_be_exported_together(simulate, tmp_path, monkeypatch):
    import json

    from probabling.continent import report
    from probabling.continent.planner import Planner

    net = Line([10, 30])
    site = station(1, name="site</script><script>unexpected()")
    outcome = Planner(net, [site]).solve(0, 2, Trip(battery=3, capacity=15))
    before = json.dumps(outcome.as_dict(net), allow_nan=False)
    monkeypatch.setattr(report, "context", lambda bounds: {"cities": []})
    monkeypatch.setattr(report, "roads", lambda network, bounds: [])
    target = tmp_path / "journey.html"
    report.render(net, outcome, target)
    content = target.read_text()
    assert "__JOURNEY__" not in content
    assert "site</script>" not in content
    assert 'id="journey"' in content
    assert before == json.dumps(outcome.as_dict(net), allow_nan=False)


@pytest.mark.parametrize("curve", CURVES)
def test_gradient_energy_is_directional_and_bounded(curve):
    from probabling.continent.calibration import model
    from probabling.continent.graph import cost

    net = Line([1, 1, 1, 1])
    net.arcs["grade"] = [0, 10, -10, -127]
    drive = Driving(Trip(curve=curve))
    slope = cost(drive.energy["normal"], net.arcs)
    flat = Driving(Trip(curve=curve, use_terrain=False))
    flat_energy = cost(flat.energy["normal"], net.arcs)
    assert np.all(flat_energy == slope[0])
    potential = 10 * model()["energy"]["test_kg"][curve] * 9.80665 / 3_600_000
    assert slope[1] - slope[0] == pytest.approx(potential / 0.90)
    assert slope[0] - slope[2] == pytest.approx(potential * 0.60)
    assert slope[3] == pytest.approx(0.25 * slope[0])
    assert slope[1] + slope[2] > 2 * slope[0]
    # The road objective must use exactly the same grade penalty as the
    # inventory calculation without changing prices or the time metric.
    weights = drive.metrics()
    expected = cost(weights["time"], net.arcs) * drive.req.vot
    expected += slope * drive.req.home_price / 0.90
    np.testing.assert_allclose(cost(weights["generalized"], net.arcs), expected)


def test_energy_fit_applies_to_every_debit_and_tail(simulate):
    from probabling.model import reliability

    req = Trip(conditions=None, battery=15, deviation_km=5, deviation_minutes=10)
    fitted = replace(req, consumption_factor=1.2, energy_sigma=0.25)
    first, second = [corridor(r, [55], {}) for r in (req, fitted)]
    drive = second.driving
    np.testing.assert_allclose(
        drive.energy["steady"], 1.2 * first.driving.energy["steady"]
    )
    assert drive.approach(250)[3] == pytest.approx(1.2 * first.driving.approach(250)[3])
    assert drive.reserve(50) == pytest.approx(1.2 * first.driving.reserve(50))
    assert drive.factor > first.driving.factor
    result = simulate(second.network, drive).run(second.direct("normal"))
    assert result["reach"] == pytest.approx(
        reliability(fitted.battery, result["kwh"] + drive.reserve(55), 0.25)
    )
    assert result["status"] == "range"
    bound = drive.required(result["kwh"], 55)
    assert reliability(bound, result["kwh"] + drive.reserve(55), 0.25) == pytest.approx(
        req.reach
    )


def test_shift_charge_to_faster_station_without_losing_reach(simulate):
    from probabling.continent.refine import refine_targets
    from probabling.continent.search import Leg

    req = Trip(conditions=None, curve="ioniq5", queue=0, traffic_scale=0, samples=512)
    d = Driving(req)
    length = req.capacity / d.required(d.energy["normal"][0, 115, 0, 0], 1)
    net = Line(np.array([0.60, 0.62, 0.80]) * length, 115)
    fast, slow = station(1, 250), station(2, 35)
    sim = simulate(net, d)
    original = sim.run(
        (
            Leg(None, req.battery, "normal", np.array([0]), fast),
            Leg(fast, req.capacity * 0.8, "steady", np.array([1]), slow),
            Leg(slow, req.capacity * 0.8, "eco", np.array([2]), None),
        )
    )
    changed = sim.run(refine_targets(original, d))
    assert changed["stops"] == original["stops"] == 2
    assert changed["reach"] >= req.reach - 1e-12
    assert changed["pause"] < original["pause"]
    assert changed["score"] < original["score"]
    assert 0.80 < changed.legs[1].target / req.capacity < 1
    assert changed.legs[2].target < original.legs[2].target
    faster = sim.run(refine_targets(original, d, network=net, between="normal"))
    assert [leg.mode for leg in faster.legs] == ["normal", "normal", "eco"]
    assert faster["status"] == "ok"
    assert faster["kwh"] > changed["kwh"]
    assert faster["legs"][1]["minutes"] < changed["legs"][1]["minutes"]
    from probabling.continent.refine import adjacent_targets

    probes = list(adjacent_targets(changed, d))
    assert len(probes) == 2
    for trial, delta in zip(probes, [-0.01, 0.01], strict=True):
        assert trial[1].target == pytest.approx(
            changed.legs[1].target + delta * req.capacity
        )
        assert sim.run(trial)["status"] == "ok"


@pytest.mark.parametrize("curve", CURVES)
@pytest.mark.parametrize("hvac_kw", [0.0, 4.5])
def test_range_policy_takes_the_lowest_demand_on_every_arc(curve, hvac_kw):
    from probabling.continent.graph import cost

    d = Driving(Trip(curve=curve, hvac_kw=hvac_kw))
    rng = np.random.default_rng(16)
    arcs = np.zeros(4000, dtype=ARC)
    for name, low, high in [
        ("speed", 1, 151),
        ("road", 0, 11),
        ("flags", 0, 32),
        ("dm", 1, 100000),
        ("grade", -127, 128),
    ]:
        arcs[name] = rng.integers(low, high, size=len(arcs))
    values = np.array([cost(d.energy[m], arcs) for m in MODES])
    assert np.allclose(cost(d.range_metric(), arcs), values.min(axis=0))
    assert np.all(d.speed["range"][:, 1:, :] <= np.arange(1, 151)[None, :, None])


def test_range_check_preserves_shorter_driveways_and_failure_exclusions():
    from probabling.continent.stations import compatible

    fast = replace(station(1, 200, "fast"), meters=300)
    near = replace(station(1, 50, "near"), meters=10)
    sites = [fast, near]
    assert compatible(sites, "ccs", ())[1] == fast
    assert compatible(sites, "ccs", (), shortest_access=True)[1] == near
    assert not compatible(sites, "ccs", ("fast",), shortest_access=True)


@pytest.mark.parametrize("curve", CURVES)
@pytest.mark.parametrize("hvac_kw", [0.0, 4.5])
def test_landmark_cost_bounds_with_regeneration(curve, hvac_kw):
    from probabling.continent.graph import cost
    from probabling.continent.landmarks import lower_metrics, validate_weights

    tables = lower_metrics()
    driving = Driving(
        Trip(
            curve=curve, vot=0.1, consumption_factor=0.7, mode="averse", hvac_kw=hvac_kw
        )
    )
    arcs = np.zeros(3000, dtype=ARC)
    rng = np.random.default_rng(42)
    for name, lo, hi in [
        ("road", 0, 11),
        ("speed", 1, 151),
        ("flags", 0, 32),
        ("grade", -127, 128),
        ("dm", 1, 100000),
    ]:
        arcs[name] = rng.integers(lo, hi, len(arcs))
    for name, table in driving.metrics().items():
        t, e = driving.lower_weights(name)
        validate_weights(table, tables, (t, e))
        lower = t * cost(tables["time"], arcs) + e * cost(tables["energy"], arcs)
        assert np.all(cost(table, arcs) + 1e-12 >= lower)


def test_recovery_keeps_slow_nearby_charger_over_faster_distant_choices(simulate):
    from probabling.continent.planner import Planner
    from probabling.continent.recovery import Incident, recover

    planner = Planner(
        Line([1, 4, 1, 50]),
        [station(0, name="missed"), station(1, 20), station(2, 200), station(3, 250)],
    )
    req = Trip(battery=15, max_stops=1, deviation_km=3, deviation_minutes=50)
    incident = Incident("missed", 7, 7, 90, 0, 56, 60, 8, spent_km=1.5)
    plan = recover(planner, 0, 4, req, incident)
    assert plan.status == "ok"
    assert plan.alternatives[0].legs[1].station.node == 1
    assert plan.alternatives[0]["deviation"]["added_km"] == 2.5
    assert (
        recover(planner, 0, 4, req, replace(incident, spent_km=2.1)).status == "alert"
    )


def test_recovery_can_leave_the_corridor_immediately(simulate):
    from probabling.continent.planner import Planner
    from probabling.continent.recovery import Incident, recover

    class Detour(Line):
        # 0 -> 1 -> 2 is the main road. Entering site 3 from junction 1
        # takes 7 km in total. A slower street from 0 needs only 4 km.
        def __init__(self):
            super().__init__([3, 50, 4, 1, 4])
            self.arcs["head"] = [1, 2, 3, 1, 3]
            self.arcs["speed"][4] = 30

        def access(self, vertices, sites, table, budget):
            return [(3, 1, 1, 3, [2], [3])]

        def approaches(self, origin, sites, table, budget):
            from probabling.continent.graph import cost

            choices = [[0, 2], [4]]
            duration, path = min((cost(table, self.arcs[p]).sum(), p) for p in choices)
            return {3: path} if duration <= budget else {}

        def check_path(self, origin, destination, path):
            current = origin
            for arc in path:
                assert current == [0, 1, 1, 3, 0][arc]
                current = self.arcs[arc]["head"]
            assert current == destination

    planner = Planner(Detour(), [station(0, name="missed"), station(3)])
    req = Trip(battery=15, max_stops=1, deviation_km=4, deviation_minutes=20)
    incident = Incident("missed", 6, 6, 90, 0, 53, 60, 10)
    plan = recover(planner, 0, 2, req, incident)
    assert plan.status == "ok"
    assert plan.alternatives[0].legs[0].arcs.tolist() == [4]
    assert plan.alternatives[0].legs[1].arcs.tolist() == [3, 1]
    assert plan.alternatives[0]["deviation"]["added_km"] == 4
    short = replace(req, deviation_km=3.99)
    assert recover(planner, 0, 2, short, incident).status == "alert"


def test_range_recovery_can_split_a_deep_leaf_charge(simulate):
    from probabling.continent.feasibility import witness_plans
    from probabling.continent.graph import RangeResult

    road = Line([110, 85, 90])
    sites = {i: replace(station(i, 50), plug="chademo") for i in [1, 2]}
    segments = (np.array([0], dtype="u4"), np.array([1, 2], dtype="u4"))
    witness = RangeResult("ok", segments, (1,), 4)

    def options(limit):
        driving = Driving(
            Trip(conditions=None, curve="leaf", max_stops=limit, samples=512)
        )
        sim = simulate(road, driving)
        proposals = witness_plans(road, 0, 3, driving, sites, witness)
        for plan in proposals:
            assert np.array_equal(np.concatenate([l.arcs for l in plan]), [0, 1, 2])
        return [sim.run(plan) for plan in proposals]

    loose = options(None)
    limited = options(1)
    assert all(ev["status"] == "ok" for ev in loose + limited)
    assert all(ev["stops"] == 1 for ev in limited)
    best = min(loose, key=lambda ev: ev["score"])
    assert best["stops"] == 2
    assert best["pause"] + 30 < min(ev["pause"] for ev in limited)


def test_capped_refinement_preserves_initially_dominated_visit_counts(simulate):
    from probabling.continent.planner import _refinement_candidates

    options = [
        {
            "status": "ok",
            "stops": count,
            "minutes": cost,
            "euros": 0,
            "penalty": 0,
            "score": cost,
        }
        for count, cost in [(2, 20), (3, 21), (3, 22), (4, 25)]
    ]
    choices, leads = _refinement_candidates(options, Trip(max_stops=4))
    assert leads == choices == [options[i] for i in [0, 1, 3]]
    assert _refinement_candidates(options, Trip()) == (options[:1], options[:1])


def test_rejoin_can_skip_a_return_to_the_main_road(simulate):
    from probabling.continent.planner import Planner

    class SideRoad(Line):
        # The fastest road is 0 -> 1 -> 2. A charger (3) has short links
        # to and from 1. Its exit directly toward 2 saves a 3 km loop.
        def __init__(self):
            super().__init__([3, 18, 2, 2, 17])
            self.arcs["head"] = [1, 2, 3, 1, 2]

        def access(self, vertices, sites, table, budget):
            return [(3, 1, 1, 2.4, [2], [3])]

        def approaches(self, origin, sites, table, limit):
            return {3: [0, 2]}

        def departures(self, destination, sites, table, limit):
            return {3: [4]}

        def route(self, origin, destination, table, **kwargs):
            from probabling.continent.graph import PathResult, cost

            paths = {(0, 2): [0, 1], (0, 3): [0, 2], (3, 2): [4]}
            ids = np.asarray(paths[origin, destination], dtype=np.uint32)
            return PathResult(ids, float(cost(table, self.arcs[ids]).sum()), len(ids))

        def check_path(self, origin, destination, path):
            current = origin
            for arc in path:
                assert current == [0, 1, 1, 3, 3][arc]
                current = self.arcs[arc]["head"]
            assert current == destination

    planner = Planner(SideRoad(), [station(3)])
    req = Trip(battery=2, max_stops=1, samples=256)
    result = planner.solve(0, 2, req)
    assert result.diagnostics["one_stop"]["sites"] == 1
    best = result.alternatives[0]
    assert best.legs[1].arcs.tolist() == [4]
    assert best["km"] == 22
    assert best["reach"] >= req.reach
    assert best["score"] < result.baselines["normal"]["score"]
    no_charge = planner.solve(0, 2, replace(req, max_stops=0))
    assert no_charge.status == "range_without_charging"
    assert "one_stop" not in no_charge.diagnostics
    unavailable = planner.solve(0, 2, replace(req, unavailable=("3",)))
    assert not unavailable.alternatives


def test_conditional_charging_keeps_sites_outside_power_shortlist(simulate):
    from probabling.continent.connections import one_stop
    from probabling.continent.driving import ENERGY

    class AlongRoad(Line):
        def departures(self, destination, sites, table, limit):
            return {
                v: path.arcs.tolist()
                for v in sites
                if (path := self.route(v, destination, table)).weight <= limit
            }

    network = AlongRoad([90, 40])
    sites = {1: station(1, kw=50)}
    km = 130
    energy = float(
        Driving(Trip(conditions=None))
        .summarize(network.arcs, "normal")[:, ENERGY]
        .sum()
    )
    req = Trip(conditions=None, battery=1.15 * energy)
    d = Driving(req)
    assert req.battery < d.required(energy, km)
    baseline = {"kwh": energy, "drive": 80}
    plans, stats = one_stop(network, 0, 2, d, sites, baseline, [1])
    assert stats["sites"] == 1
    ev = simulate(network, d).run(plans[0])
    assert ev["status"] == "ok"
    assert ev["legs"][1]["station"]["probability_of_charging"] < 0.5
    assert not one_stop(network, 0, 2, d, sites, baseline, [])[0]


def test_reconnect_respects_energy_and_does_not_change_visit_count(simulate):
    from probabling.continent.connections import reconnect
    from probabling.continent.search import Leg

    # A slow direct access street is preferable to the motorway when the
    # latter's extra distance requires more than the available charge.
    req = Trip(conditions=None, battery=2, capacity=10, samples=128)
    drive = Driving(req)
    net = Line([60, 10, 5, 4, 14])
    net.arcs["head"][3:] = [1, 2]
    net.arcs["speed"][3:] = 5
    first, second = station(1), station(2)
    legs = (
        Leg(None, 2, "normal", np.array([3]), first),
        Leg(first, 6, "steady", np.array([4]), second),
        Leg(second, 6, "normal", np.array([2]), None),
    )
    variants = list(reconnect(net, 0, 3, drive, legs))
    assert variants
    for route in variants:
        assert route[0] is legs[0] and route[-1] is legs[-1]
        assert route[1].arcs.tolist() == [1]
        assert route[1].target < 6
        ev = simulate(net, drive).run(route)
        assert ev["status"] == "ok"
        assert ev["stops"] == 2


def test_ac_is_optional_and_respects_onboard_power_billing_and_connector(simulate):
    from probabling.continent.planner import Planner

    net = Line([25, 45])
    ac = replace(station(1, 11), plug="j1772")
    req = Trip(capacity=19, battery=8, ac_kw=6.6, queue=0, connect=0, max_stops=1)
    planner = Planner(net, [ac])
    assert not planner.solve(0, 2, replace(req, ac_kw=None)).alternatives
    result = planner.solve(0, 2, req)
    plan = result.alternatives[0]
    assert plan["stops"] == 1
    charge = plan["legs"][1]["station"]
    assert charge["connector"] == result.as_dict(net)["ac_connector"] == "j1772"
    assert charge["kw"] == 6.6
    assert charge["input_kwh"] == pytest.approx(charge["added_kwh"] / 0.9)
    assert charge["minutes"] == pytest.approx(charge["input_kwh"] * 60 / 6.6)
    assert plan["charging_eur"] == pytest.approx(
        charge["input_kwh"] * req.public_price + req.session_fee
    )
    assert req.power_limit(replace(ac, kw=3.6)) == 3.6
    assert not planner.solve(0, 2, replace(req, ac_plug="nacs-ac")).alternatives
    assert not planner.solve(0, 2, replace(req, unavailable=(ac.name,))).alternatives
    assert not planner.solve(0, 2, replace(req, max_stops=0)).alternatives
    assert not planner.solve(0, 2, replace(req, ac_kw=None)).alternatives
    with pytest.raises(ValueError, match="Mismatched"):
        simulate(net, Driving(replace(req, ac_kw=None))).run(plan.legs)


def test_combined_charging_counts_both_connector_types_and_respects_taper(simulate):
    from probabling.continent.planner import Planner

    req = Trip(capacity=15, battery=10, ac_kw=11, max_stops=2)
    dc = station(1, 50)
    ac = replace(station(2, 7.2), plug="j1772")
    planner = Planner(Line([28, 55, 55]), [dc, ac])
    trip = planner.solve(0, 3, req)
    best = trip.alternatives[0]
    assert [leg.station for leg in best.legs] == [None, dc, ac]
    assert not planner.solve(0, 3, replace(req, max_stops=1)).alternatives
    sessions = [leg["station"] for leg in best["legs"][1:]]
    for s, eff in zip(sessions, [0.95, 0.9], strict=True):
        assert s["input_kwh"] * eff == pytest.approx(s["added_kwh"])
    leaf = Trip(curve="leaf", ac_kw=6.6)
    curve = leaf.charging(ac)
    assert curve.minutes(35, 36, 36) > 60 / (6.6 * 0.90)
    tesla = Trip(curve="model3", ac_kw=10)
    assert tesla.ac_connector == "nacs-ac"
    with pytest.raises(ValueError, match="Incompatible"):
        tesla.charging(ac)


def test_ac_file_only_loaded_when_enabled(tmp_path, simulate):
    from probabling.continent.planner import Planner

    net = Line([25, 45])
    net.directory = tmp_path
    (tmp_path / "stations.json").write_text("[]")
    planner = Planner(net)
    req = Trip(capacity=19, battery=8)
    assert not planner.solve(0, 2, req).alternatives
    with pytest.raises(FileNotFoundError, match="--level2"):
        planner.solve(0, 2, replace(req, ac_kw=7.2))


@pytest.mark.parametrize("kw", [0, -1, 20, float("nan")])
def test_bad_onboard_limit(kw):
    with pytest.raises(ValueError):
        Trip(ac_kw=kw)
    with pytest.raises(ValueError):
        Trip(ac_plug="j1772")


def test_lower_eco_target_can_cross_a_gap_without_changing_normal_roads(simulate):
    from probabling.continent.planner import Planner

    net = Line([160], speed=130)
    req = Trip(curve="leaf", battery=36, max_stops=0)
    eco = replace(req, eco_kmh=80)
    normal, custom = Driving(req), Driving(eco)
    for mode in ("normal", "steady"):
        np.testing.assert_array_equal(normal.speed[mode], custom.speed[mode])
        np.testing.assert_array_equal(normal.energy[mode], custom.energy[mode])
    assert np.all(custom.speed["eco"][:, 1:, :] <= 80)
    assert np.all(custom.speed["eco"][:, 1:, :] <= np.arange(1, 151)[None, :, None])
    assert custom.lower_weights("energy") == (0, 0)
    assert custom.lower_weights("generalized") == normal.lower_weights("generalized")
    planner = Planner(net, [])
    assert not planner.solve(0, 1, req).alternatives
    result = planner.solve(0, 1, eco)
    option = result.as_dict(net)["alternatives"][0]
    assert option["stops"] == 0 and option["reach"] >= 0.999
    step = option["legs"][0]
    assert step["profile"] == "eco" and step["modeled_kmh"] == [80]
    assert step["posted_kmh"] == [130]
    for v in (0, 49, 151, float("nan")):
        with pytest.raises(ValueError):
            replace(req, eco_kmh=v)


def test_batched_roads_match_separate_sums_with_empty_and_missing_paths(simulate):
    from probabling.continent.connections import SPEEDS, _roads, _segments

    rng = np.random.default_rng(42)
    net = Line(rng.uniform(0.01, 1, 150))
    net.arcs["grade"] = rng.integers(-90, 90, len(net.arcs))
    net.arcs["speed"] = rng.integers(10, 140, len(net.arcs))
    net.arcs["flags"] = rng.integers(0, 32, len(net.arcs))
    drive = Driving(Trip(battery=2, deviation_minutes=5, deviation_km=1))
    drive.range_metric()
    paths = [[], None, [1, 7, 4], list(range(150)), [10] * 500, [], None]
    roads = _roads(net, drive, iter(paths))
    for (ids, totals), path in zip(roads, paths, strict=True):
        if path is None:
            assert ids is None
            continue
        assert ids.tolist() == path
        for mode, total in zip(SPEEDS, totals, strict=True):
            expected = drive.summarize(net.arcs[path], mode).sum(axis=0)
            np.testing.assert_array_equal(total, expected)
    site = replace(station(1), meters=200)
    feasible = list(_segments(drive, None, site, roads))
    assert len([leg for leg, _ in feasible if not len(leg.arcs)]) == 1
    assert all(len(leg.arcs) < 150 for leg, _ in feasible)
    assert feasible[0][0].mode == "normal"
    np.testing.assert_array_equal(feasible[0][1], drive.approach(site.meters))
    assert not list(_segments(drive, site, None, _roads(net, drive, [None, None])))


def test_corridor_batches_one_way_returns_in_candidate_order(simulate):
    from probabling.continent.search import _branches

    class SideRoads(Line):
        def access(self, vertices, sites, table, budget):
            return [
                (0, 1, 0, 2.0, [0], []),
                (1, 3, 0, 2.0, [0], []),  # at the destination
                (2, 1, 1, 0.0, [], [2]),  # return already on the path
                (3, 2, 1, 0.5, [3], []),
            ]

        def bounded_routes(self, pairs, table, limit):
            from probabling.continent.graph import PathResult

            assert pairs == [(0, 1), (3, 2)] and limit == 24
            return [
                PathResult(np.array([1, 2]), 3.0, 1),
                PathResult(np.array([]), np.inf, 1),
            ]

    network = SideRoads([1, 1, 1, 1])
    sites = {k: station(k) for k in range(4)}
    result = _branches(network, np.arange(4), sites, Driving(Trip()), 12.0)
    assert [(b.station.node, b.enter, b.leave, b.outbound) for _, b in result] == [
        (0, 1, 1, (1, 2)),
        (2, 1, 1, (2,)),
    ]


def test_screen_matches_interval_integration_for_mixed_connections(simulate):
    from probabling.continent.connections import _leaders, _roads, _screen, _segments
    from probabling.continent.driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, TOLLED

    net = Line([10, 5, 32, 63])
    net.arcs["flags"][2] = 2
    req = Trip(curve="leaf", plug="ccs", battery=10, ac_kw=6.6, power_factor=0.76)
    d = Driving(req)
    d.range_metric()
    options = []
    draws = np.linspace(0.82, 1.22, 32)
    expected, plans = [], []
    for i, kw in enumerate([25, 6.6, 50, 19.2, 25, 3.6], 1):
        site = replace(
            station(i, kw), meters=20 * i, plug="j1772" if kw <= 20 else "ccs"
        )
        roads = _roads(net, d, [[], [0, 1], [1, 2], [2, 3]])
        first = list(_segments(d, None, site, roads[:2]))
        last = list(_segments(d, site, None, roads[2:]))
        options.append((site, first, last))
        for leg, x in first:
            for onward, y in last:
                plans.append((leg, onward))
                arrival = np.maximum(0, req.battery - draws * x[ENERGY])
                departure = np.maximum(arrival, onward.target)
                buy = departure - arrival
                stops = (buy > 1e-8).mean()
                minutes = (
                    req.charging(site).minutes(arrival, departure, req.capacity).mean()
                )
                minutes += (req.connect + req.queue) * stops
                total = x + y
                minutes += (
                    total[BASE] + total[DELAY] * d.slowdown[int(req.departure_hour)]
                )
                home = np.minimum(req.battery, total[ENERGY] * draws).mean()
                price = home * req.home_price / AC_EFFICIENCY
                price += buy.mean() * req.public_price / req.efficiency(site)
                price += req.session_fee * stops + total[TOLLED] * req.toll_per_km
                expected.append([price + req.vot * minutes, minutes, price])
    values, pairs = _screen(d, options, draws)
    assert pairs == plans
    np.testing.assert_allclose(values, expected, rtol=2e-15)
    assert _leaders(values) == _leaders(np.asarray(expected))


def test_one_stop_keeps_stable_ties_and_late_batch_winners(simulate):
    from probabling.continent.connections import one_stop

    class Sites(Line):
        def approaches(self, origin, sites, table, limit):
            return dict.fromkeys(sites, (0,))

        def departures(self, destination, sites, table, limit):
            return dict.fromkeys(sites, (1,))

    net = Sites([1, 40], speed=45)
    d = Driving(Trip(battery=2, samples=128))
    sites = {k: station(k, kw=20) for k in range(130)}
    sites[128] = station(128, kw=150)
    baseline = {"kwh": 6, "drive": 55}
    plans, stats = one_stop(net, 0, 1, d, sites, baseline, [])
    assert stats == {"sites": 130, "options": 130}
    assert [b.station.node for _, b in plans] == [128, *range(11)]

    # Keep DC leaders in their original order even if the mixed batch
    # has enough faster AC options to fill the first twelve ranks.
    d = Driving(Trip(battery=2, samples=128, ac_kw=19.2))
    mixed = {
        k: replace(station(k, 19.2), plug="j1772")
        if k < 64 or k % 2
        else station(k, 10)
        for k in range(261)
    }
    mixed[258] = station(258, 12)
    dc = {k: v for k, v in mixed.items() if not v.is_ac}
    separate, _ = one_stop(net, 0, 1, d, dc, baseline, [])
    shared = []
    both, _ = one_stop(net, 0, 1, d, mixed, baseline, [], dc_finalists=shared)
    assert all(leg.station.is_ac for _, leg in both[:12])
    assert not both[-1][1].station.is_ac  # cheaper electricity after losses
    assert separate[0][1].station.node == 258
    assert [b.station for _, b in shared] == [b.station for _, b in separate]


def test_reuse_station_roads_only_for_the_same_request_and_index(simulate):
    from types import SimpleNamespace

    from probabling.continent.planner import Planner

    class Count(Line):
        searches = 0

        def access(self, *args):
            self.searches += 1
            return super().access(*args)

        def approaches(self, *args):
            self.searches += 1
            return super().approaches(*args)

        def departures(self, destination, sites, table, budget):
            self.searches += 1
            return {v: self.route(v, destination, table).arcs.tolist() for v in sites}

    request = Trip(ac_kw=6.6, battery=3, samples=128)
    net = Count([2, 4, 17], 50)
    ac = replace(station(1, 6.6), plug="j1772")
    sites = [ac, station(2)]
    planner = Planner(net, sites)
    result = planner.solve(0, 3, request)
    assert net.searches == 5  # one corridor and four one-stop sweeps
    assert result.diagnostics["dc_comparison"]["dc_score"] is not None
    assert planner.solve(0, 3, request).diagnostics == result.diagnostics
    assert net.searches == 10
    net.searches = 0
    net.shortcuts = SimpleNamespace(covers=lambda sites: False)
    separate = Planner(net, sites).solve(0, 3, request)
    assert net.searches == 10
    assert result.diagnostics == separate.diagnostics
    assert [ev["score"] for ev in result.alternatives] == [
        ev["score"] for ev in separate.alternatives
    ]


def test_deadline_bound_at_extremes_and_against_binomial_tail(simulate):
    from math import comb

    from probabling.continent.simulate import deadline_lower_bound

    assert deadline_lower_bound(0, 40, 0.95, 0.05) == 0
    assert deadline_lower_bound(40, 40, 0.99, 0.05) == pytest.approx(
        0.99 * 0.05 ** (1 / 40)
    )
    for k in (1, 25, 38):
        p = deadline_lower_bound(k, 40, 0.983, 0.05) / 0.983
        assert sum(
            comb(40, j) * p**j * (1 - p) ** (40 - j) for j in range(k, 41)
        ) == pytest.approx(0.05)
    for args in [(0, 0, 1, 0.05), (2, 1, 1, 0.05), (1, 1, 1.1, 0.05), (1, 1, 1, 0)]:
        with pytest.raises(ValueError):
            deadline_lower_bound(*args)


def test_separate_validation_draws_for_energy_traffic_and_queues(simulate):
    c = corridor(Trip(samples=256), [1], {})
    search = simulate(c.network, c.driving)
    first, second = [simulate(c.network, c.driving, validation=True) for _ in range(2)]
    for fn in (
        lambda s: s.energy,
        lambda s: s.shared,
        lambda s: s._draw("cell/1/2"),
        lambda s: s._draw("queue/station"),
    ):
        np.testing.assert_array_equal(fn(first), fn(second))
        assert not np.array_equal(fn(search), fn(first))


def test_deadline_validation_adjusts_for_proposals_and_rejects_small_samples(simulate):
    from probabling.continent.planner import Planner

    net = Line([10], speed=90)
    planner = Planner(net, [])
    req = Trip(samples=1, mode="deadline", deadline=90)
    assert planner.solve(0, 1, req).status == "ok"
    strict = replace(req, deadline_validation=0.95)
    limited = planner.solve(0, 1, strict)
    assert limited.status == "deadline_uncertain"
    assert not limited.alternatives
    report = limited.diagnostics["deadline_validation"]
    assert report["candidates"] == 3 and report["passed"] == 0
    assert report["best_lower"] == pytest.approx(0.05 / 3)
    assert limited.baselines["fastest_road"]["status"] == "deadline_uncertain"

    enough = replace(strict, samples=512)
    result = planner.solve(0, 1, enough)
    assert result.status == "ok"
    info = result.diagnostics["deadline_validation"]
    assert info["passed"] == info["candidates"] == 3
    for ev in result.alternatives:
        check = ev["deadline_check"]
        assert check["hits"] == 512
        assert check["estimate"] >= check["lower"] >= req.confidence
        assert check["lower"] == pytest.approx(
            ev["arrival_probability"] * (0.05 / 3) ** (1 / 512)
        )
    assert result.as_dict(net) == planner.solve(0, 1, enough).as_dict(net)
    late = planner.solve(0, 1, replace(strict, deadline=0))
    assert late.status == "deadline" and "deadline_validation" not in late.diagnostics
    here = planner.solve(0, 0, replace(strict, deadline=0, confidence=1.0))
    assert here.status == "ok" and here.alternatives[0]["deadline_check"]["lower"] == 1


def test_replacement_does_not_override_an_uncertain_deadline(simulate):
    from probabling.continent.planner import Planner
    from probabling.continent.recovery import Incident, recover

    planner = Planner(Line([1, 3, 5]), [station(0, name="missed"), station(1)])
    req = Trip(
        battery=2,
        deviation_km=1,
        deviation_minutes=80,
        samples=1,
        mode="deadline",
        deadline=180,
        deadline_validation=0.95,
    )
    event = Incident("missed", 1.5, 1.5, 10, 0, 9, 60, 10)
    result = recover(planner, 0, 3, req, event)
    assert result.status == "alert" and not result.alternatives
    assert result.diagnostics["reason"] == "deadline_uncertain"
    assert result.diagnostics["deadline_validation"]["passed"] == 0
    assert recover(planner, 0, 3, replace(req, samples=4096), event).status == "ok"


def test_deadline_check_in_cli_and_portable_report(
    simulate, capsys, tmp_path, monkeypatch
):
    import json

    from probabling.continent import report
    from probabling.continent.cli import show
    from probabling.continent.planner import Planner

    net = Line([10], speed=90)
    planner = Planner(net, [])
    req = Trip(samples=1, mode="deadline", deadline=90, deadline_validation=0.95)
    unavailable = planner.solve(0, 1, req)
    show(unavailable, 0.2)
    text = capsys.readouterr().out
    assert "0 of 3" in text and "Best lower bound 1.667%" in text
    assert "could not confirm" in text
    accepted = planner.solve(0, 1, replace(req, samples=512))
    show(accepted, 0.3)
    text = capsys.readouterr().out
    assert "3 of 3" in text and "A • replay" in text and "lower bound" in text
    assert "sampling error only" in text and "could not confirm" not in text

    monkeypatch.setattr(report, "context", lambda _: {"cities": []})
    monkeypatch.setattr(report, "roads", lambda *_: [])
    path = tmp_path / "deadline.html"
    report.render(net, accepted, path)
    content = path.read_text()
    payload = json.loads(content.split('id="journey">')[1].split("</script>")[0])
    assert payload["diagnostics"]["deadline_validation"]["passed"] == 3
    assert payload["alternatives"][0]["deadline_check"]["lower"] >= req.confidence
    assert "On-time lower bound" in content and "Deadline unconfirmed" in content


def test_energy_windows_keep_exact_fits_and_discard_distant_sites():
    from probabling.continent.driving import ENERGY

    base = Trip()
    data = corridor(base, [10] * 30, {})
    exact = min(data.prefix[mode][4, ENERGY] for mode in MODES) * data.driving.factor
    req = Trip(capacity=exact, battery=exact)
    stations = {i: station(i) for i in range(1, 30)}
    run = corridor(req, [10] * 30, stations)
    assert 0 in run.predecessors[4] and 0 not in run.predecessors[5]
    for j in range(1, 31):
        assert list(run.predecessors[j]) == list(range(max(0, j - 4), j))
    assert run.solve()


@pytest.mark.parametrize("limit", [None, 15])
def test_energy_windows_agree_with_unpruned_search_on_graded_corridors(limit):
    from probabling.continent.driving import ENERGY

    rng = np.random.default_rng(625)
    net = Line(rng.uniform(6, 12, size=48))
    net.arcs["grade"] = rng.integers(-80, 81, len(net.arcs))
    net.arcs["speed"] = rng.integers(30, 141, len(net.arcs))
    sites = {
        i: replace(
            station(i, float(rng.choice([50, 150, 300]))),
            meters=float(rng.uniform(5, 250)),
        )
        for i in range(1, 48)
    }
    req = Trip(
        capacity=24, battery=19, max_stops=limit, deviation_km=4, deviation_minutes=16
    )
    run = Corridor(net, 0, np.arange(48, dtype=np.uint32), Driving(req), sites)
    windows = run.predecessors
    assert sum(map(len, windows)) < 0.6 * sum(range(len(run.branches)))
    for j, b in enumerate(run.branches):
        for i in range(j):
            if i not in windows[j]:
                assert all(
                    run.leg_cost(i, j, mode)[ENERGY] * run.driving.factor > req.capacity
                    for mode in MODES
                )

    def signatures():
        return {
            policy: [
                [(leg.station, leg.target, leg.mode, leg.arcs.tolist()) for leg in legs]
                for legs in run.solve(policy)
            ]
            for policy in ("full", "fixed80", "normal", "eco", "mixed")
        }

    bounded = signatures()
    assert bounded["mixed"]
    run.predecessors = [range(i) for i in range(len(run.branches))]
    assert bounded == signatures()


def test_energy_windows_use_reentry_for_overlapping_and_incident_branches():
    from probabling.continent.search import Branch

    c = corridor(Trip(), [1] * 10, {})
    c.branches = [
        Branch(None, 0, 0),
        Branch(station(1), 2, 3),
        Branch(station(2), 0, 3, first_only=True),
        Branch(station(3), 1, 4),
        Branch(station(4), 3, 5),
        Branch(None, 10, 10),
    ]
    assert [list(options) for options in c._windows()] == [
        [],
        [0],
        [0],
        [0],
        [0, 1, 2],
        [0, 1, 2, 3, 4],
    ]


def test_per_arc_cruise_choices_match_energy_time_and_export(simulate):
    from probabling.continent.driving import BASE, ENERGY
    from probabling.continent.planner import Outcome
    from probabling.continent.search import Leg

    req = Trip(conditions=None, traffic_scale=0, samples=64)
    driving = Driving(req)
    net = Line([2, 4, 8], speed=120)
    net.arcs["grade"] = [10, -9, 4]
    arcs = np.arange(3)
    leg = Leg(None, req.battery, "adaptive", arcs, None, bytes([2, 0, 1]))
    sim = simulate(net, driving)
    result = sim.run((leg,))
    modes = ("eco", "normal", "steady")
    totals = sum(
        driving.summarize(net.arcs[i : i + 1], m)[0] for i, m in enumerate(modes)
    )
    assert result["kwh"] == pytest.approx(totals[ENERGY])
    assert result["minutes"] == pytest.approx(totals[BASE])
    payload = Outcome(req, 0, 3, alternatives=[result], status="ok").as_dict(net)
    segment = payload["alternatives"][0]["legs"][0]
    assert segment["modeled_kmh"] == pytest.approx([98.4, 120, 109.2])
    assert all(
        v <= cap
        for v, cap in zip(segment["modeled_kmh"], segment["posted_kmh"], strict=True)
    )
    for bad in (b"", bytes([0, 1]), bytes([0, 1, 3]), [0, 1, 2]):
        with pytest.raises(ValueError):
            replace(leg, cruise=bad)
    with pytest.raises(ValueError):
        replace(leg, mode="normal")


def test_cabin_load_uses_driving_time_and_driveway_and_diversion_distances():
    from probabling.continent.cli import parser, request
    from probabling.continent.driving import BASE, DELAY, ENERGY
    from probabling.continent.graph import SIGNAL

    opts = parser().parse_args(
        [
            "--from",
            "40,10",
            "--to",
            "41,11",
            "--hvac-kw",
            "2.2",
            "--deviation-km",
            "5",
            "--deviation-minutes",
            "10",
            "--consumption-factor",
            "1.1",
            "--departure-hour",
            "17",
        ]
    )
    req = request(opts)
    assert req.hvac_kw == 2.2
    cabin = Driving(req)
    original = Driving(replace(req, hvac_kw=0))
    net = Line([20, 50], speed=110)
    net.arcs["flags"][0] = SIGNAL
    kw = 2.2 * 1.1
    for mode in MODES:
        baseline = original.summarize(net.arcs, mode)
        trial = cabin.summarize(net.arcs, mode)
        minutes = baseline[:, BASE] + baseline[:, DELAY] * cabin.slowdown[17]
        np.testing.assert_allclose(
            trial[:, ENERGY] - baseline[:, ENERGY], minutes * kw / 60
        )
        np.testing.assert_array_equal(cabin.speed[mode], original.speed[mode])
    assert cabin.approach(250)[ENERGY] - original.approach(250)[
        ENERGY
    ] == pytest.approx(kw * 0.25 / 15)
    assert cabin.reserve(100) - original.reserve(100) == pytest.approx(kw * 5 / 125)
    assert cabin.reserve(0) == 0


def test_heating_changes_charge_decision_and_respects_user_limit(simulate):
    from probabling.continent.planner import Planner

    net = Line([50, 50], speed=100)
    planner = Planner(net, [station(1)])
    base = Trip(conditions=None, traffic_scale=0, samples=512, adaptive_speed=True)
    debit = Driving(base).required(
        Driving(base).range_metric()[0, 100, 0, 0] * 100, 100
    )
    req = replace(base, battery=debit + 1, max_stops=0)
    assert planner.solve(0, 2, req).alternatives[0]["stops"] == 0
    cold = replace(req, hvac_kw=4.5)
    assert planner.solve(0, 2, cold).status == "range_without_charging"
    route = planner.solve(0, 2, replace(cold, max_stops=1)).alternatives[0]
    assert route["stops"] == 1
    assert route["reach"] >= cold.reach - 1e-12


def test_level_two_search_keeps_dc_proposals_and_shared_deadline_check(simulate):
    from probabling.continent.planner import Planner

    # All three sites fall in one 4 km bucket. The two higher-ranked AC
    # sites lie just beyond the starting range. The DC site has a driveway.
    req = Trip(
        conditions=None,
        capacity=20,
        queue=0,
        traffic_scale=0,
        samples=512,
        max_stops=1,
        mode="deadline",
        deadline=300,
        deadline_validation=0.95,
    )
    driver = Driving(req)
    demand = driver.energy["normal"][0, 50, 0, 0] * 21 + driver.approach(1000)[3]
    req = replace(req, battery=driver.required(demand, 22) + 0.04)
    net = Line([21, 2.4, 0.4, 40], 50)
    dc = replace(station(1, 25), meters=1000)
    ac = [replace(station(n, 19.2), plug="j1772") for n in (2, 3)]
    planner = Planner(net, [dc, *ac])
    original = planner.solve(0, 4, req)
    extended = replace(req, ac_kw=19.2)
    result = planner.solve(0, 4, extended)
    check = result.diagnostics["dc_comparison"]
    assert check["mixed_score"] is None
    assert check["dc_score"] == original.alternatives[0]["score"]
    assert check["extra_evaluations"] > 0 and check["reused_evaluations"] == 3
    assert result.alternatives[0]["score"] == check["dc_score"]
    assert result.alternatives[0].legs[1].station == dc
    assert (
        result.diagnostics["deadline_validation"]
        == original.diagnostics["deadline_validation"]
    )
    assert result.diagnostics["evaluations"] == original.diagnostics["evaluations"]
    assert not planner.solve(0, 4, replace(extended, max_stops=0)).alternatives
    # A reported outage at another connector on the same premises must
    # not let the additional DC search reuse the failed location.
    other_port = replace(dc, name="same property", plug="j1772", kw=11)
    failed = replace(extended, unavailable=(other_port.name,))
    assert not Planner(net, [dc, *ac, other_port]).solve(0, 4, failed).alternatives


def test_first_outage_restarts_before_driveway_with_shared_budgets(
    simulate, monkeypatch
):
    import runpy

    from probabling.continent.planner import Outcome, Planner

    monkeypatch.syspath_prepend("scripts/continent")
    trial = runpy.run_path("scripts/continent/incident_trials.py")
    req = Trip(
        conditions=None,
        capacity=19,
        battery=10,
        samples=512,
        deviation_km=10,
        deviation_minutes=20,
        deviation_euros=5,
    )
    first = replace(station(1), meters=240.0)
    alternative = replace(station(2), meters=110.0)
    c = corridor(req, [5, 3, 50], {1: first})
    network = c.network
    winner = simulate(network, c.driving).run(c.solve()[0])
    assert winner["status"] == "ok" and winner["stops"] == 1
    original = Outcome(req, 0, 3, alternatives=[winner], status="ok")
    planner = Planner(network, [first, alternative, station(1, name="alias")])
    event, remaining = trial["conditions"](network, req, winner)
    assert event.to_stop_km == 0.24
    assert event.elapsed_minutes == pytest.approx(winner["legs"][0]["minutes"] - 0.96)
    assert event.remaining_km == pytest.approx(53.48)
    assert event.initial_stock == event.battery
    assert event.battery == pytest.approx(
        req.battery - winner["kwh"] + remaining["kwh"]
    )
    assert remaining.legs[1:] == winner.legs[1:]
    row = trial["replay"](planner, original, 6.6)
    assert row["strict"] == "alert" and row["dc"] == row["mixed"]
    assert row["dc"][0]["replacement"] == alternative.name
    assert row["dc"][0]["added_km"] == pytest.approx(3.11 - 0.24)
    assert row["dc"][0]["km"] == pytest.approx(53.22)
    blocked = trial["replay"](
        Planner(network, [first, station(1, name="alias")]), original, 6.6
    )
    assert blocked["dc"] == blocked["mixed"] == []
    summary = trial["summarize"](
        [
            row,
            blocked,
            {"status": "ok", "planned_stops": 0},
            {"status": "range_unreachable"},
        ]
    )
    assert summary["strict_alerts"] == 2 and summary["direct"] == 1
    assert summary["both"] == summary["within_cent"] == summary["neither"] == 1
    assert summary["mixed_higher"] == summary["mixed_lower"] == 0
    assert summary["checked_alternatives"]["dc"] == len(row["dc"])


def test_outage_study_keeps_cost_losses_and_unusable_continuations(
    simulate, monkeypatch
):
    import runpy

    monkeypatch.syspath_prepend("scripts/continent")
    summary = runpy.run_path("scripts/continent/incident_trials.py")["summarize"]
    rows = [
        {"status": "ok", "incident": {}, "strict": "alert", "continuation": "range"},
        {"status": "ok", "dc": [{"score": 1}], "mixed": [{"score": 1.02}]},
        {"status": "ok", "dc": [], "mixed": [{"score": 40}]},
        {"status": "ok", "dc": [{"score": 32}], "mixed": []},
    ]
    counts = summary(rows)
    assert counts["continuations"] == {"range": 1}
    assert counts["mixed_higher"] == counts["dc_only"] == counts["mixed_only"] == 1
    assert counts["within_cent"] == counts["neither"] == 0


def test_incident_replay_crosses_midnight_and_a_time_zone(simulate, monkeypatch):
    import runpy

    from probabling.continent.clock import instant

    monkeypatch.syspath_prepend("scripts/continent")
    trial = runpy.run_path("scripts/continent/incident_trials.py")
    vegas = Trip(departure="2026-06-17T22:30:00-07:00", departure_hour=22.5)
    salt_lake = (407608000, -1118910000)
    current = trial["at_junction"](vegas, salt_lake, 5, 6 * 60)
    assert current.departure_hour == 5.5
    assert current.departure == "2026-06-18T05:30:00-06:00"
    assert (
        instant(current.departure) - instant(vegas.departure)
    ).total_seconds() == 21600
