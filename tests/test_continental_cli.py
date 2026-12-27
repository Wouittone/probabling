"""Public EV planner argument handling independent of the large map."""

import pytest

from probabling.continent.cli import describe_charge, distance_context, parser, request


def test_distance_context_reports_long_detours_and_reference_feasibility():
    road = {"km": 680, "status": "range"}
    text = distance_context({"km": 3000}, road)
    assert "2,320.0 km longer" in text
    assert "exceeds" in text and "charger coverage" in text
    assert not distance_context({"km": 678}, road)
    assert not distance_context({"km": 680.001}, road)
    text = distance_context({"km": 700}, dict(road, status="ok"))
    assert "20.0 km" in text
    assert "exceeds" not in text and "charger coverage" not in text


def test_conditional_charges_are_reported_per_session():
    stop = {"probability_of_charging": 0.01, "added_kwh": 0.02, "minutes": 0.06}
    text = describe_charge(stop)
    assert "1.00%" in text and "2.0 kWh" in text and "6.0 min" in text
    assert "no plug-in" in describe_charge({"probability_of_charging": 0.0})
    stop.update(probability_of_charging=1, added_kwh=12, minutes=15)
    assert describe_charge(stop) == "+12.0 kWh • 15.0 min"


def test_defaults_and_overrides():
    p = parser()
    first = request(p.parse_args([]))
    assert first.battery == 0.8 * 77
    assert first.vot == 0.8
    assert first.max_stops is None
    assert first.deadline_validation is None
    assert not first.adaptive_speed
    assert request(p.parse_args(["--adaptive-speed"])).adaptive_speed
    assert not first.station_links
    assert first.via_minutes is None
    via = request(p.parse_args(["--via-minutes", "60"]))
    assert via.via_minutes == 60 and not via.flexible
    assert request(p.parse_args(["--via-minutes", "0"])).via_minutes == 0
    assert first.charge_step is None
    assert request(p.parse_args(["--charge-step", "1"])).charge_step == 1
    assert request(p.parse_args(["--station-links"])).station_links
    assert request(p.parse_args(["--shortcuts", "precomputed"])) == first
    changed = request(
        p.parse_args(
            [
                "--professional",
                "--soc",
                "0.5",
                "--curve",
                "leaf",
                "--max-stops",
                "0",
                "--deviation-km",
                "5",
                "--deviation-minutes",
                "20",
            ]
        )
    )
    assert changed.vot == 2 and changed.battery == 18 and changed.connector == "chademo"
    assert changed.max_stops == 0 and changed.flexible
    with pytest.raises(SystemExit):
        p.parse_args(["--battery", "1", "--soc", "0.2"])


@pytest.mark.parametrize(
    "opts",
    [
        "--max-stops -1",
        "--via-minutes -1",
        "--via-minutes nan",
        "--via-minutes inf",
        "--energy-sigma 0",
        "--energy-sigma nan",
        "--energy-relative-sd -0.02",
        "--energy-relative-sd 0",
        "--energy-relative-sd nan",
        "--energy-relative-sd inf",
        "--reach-margin-se -2",
        "--reach-margin-se nan",
        "--reach-margin-se inf",
        "--reach-margin-se 1 --samples 1",
        "--reach-margin-se 1 --legacy-model",
        "--consumption-factor inf",
        "--consumption-factor -1",
        "--deviation-km 2",
        "--deviation-minutes 5",
        "--soc 1.1",
        "--risk deadline",
        "--deadline-validation 0.95",
        "--risk deadline --deadline 10 --deadline-validation 0",
        "--risk deadline --deadline 10 --deadline-validation 1",
        "--risk deadline --deadline 10 --deadline-validation nan",
        "--reach 1",
        "--curve leaf --battery 40",
    ],
)
def test_invalid_requests(opts):
    with pytest.raises(ValueError):
        request(parser().parse_args(opts.split()))


def test_deadline_uses_elapsed_time_across_offsets():
    p = parser()
    req = request(
        p.parse_args(
            [
                "--depart",
                "2026-03-08T01:55:00-05:00",
                "--arrive-by",
                "2026-03-08T03:05:00-04:00",
                "--risk",
                "deadline",
                "--confidence",
                "0.91",
                "--deadline-validation",
                "0.99",
            ]
        )
    )
    assert req.deadline == 10
    assert req.confidence == 0.91 and req.deadline_validation == 0.99
    with pytest.raises(ValueError):
        request(p.parse_args(["--depart", "2026-03-08T01:55:00"]))


def test_relative_consumption_sd_is_in_arithmetic_units():
    import math

    p = parser()
    req = request(p.parse_args(["--energy-relative-sd", "0.35"]))
    assert math.sqrt(math.expm1(req.energy_sigma**2)) == pytest.approx(0.35)
    assert req == request(p.parse_args(["--energy-sigma", str(req.energy_sigma)]))
    with pytest.raises(SystemExit):
        p.parse_args(["--energy-sigma", "0.1", "--energy-relative-sd", "0.1"])


def test_local_traffic_hour_includes_clock_changes_and_zone_boundaries():
    pytest.importorskip("tzfpy")
    import numpy as np

    from probabling.continent.clock import Clock

    ny = (407128000, -740060000)
    la = (340522000, -1182437000)
    nf = (475617000, -527120000)
    spring = Clock("2026-03-08T06:55:00Z")
    assert spring.hours_at(ny, np.array([0, 5, 50])).tolist() == [1, 3, 3]
    assert spring.hours_at(la, np.array([0, 5, 50])).tolist() == [22, 23, 23]
    assert spring.arrival(ny, 10) == "2026-03-08T03:05:00-04:00"
    autumn = Clock("2026-11-01T05:55:00Z")
    assert autumn.hours_at(ny, np.array([0, 5, 65])).tolist() == [1, 1, 2]
    assert autumn.arrival(nf, 10) == "2026-11-01T02:35:00-03:30"


def test_level2_requires_explicit_onboard_limit():
    p = parser()
    assert request(p.parse_args([])).ac_connector is None
    leaf = request(p.parse_args(["--curve", "leaf", "--ac-kw", "6.6"]))
    assert leaf.ac_kw == 6.6 and leaf.ac_connector == "j1772"
    assert leaf.connector == "chademo"
    adapted = request(
        p.parse_args(["--curve", "model3", "--ac-kw", "9.6", "--ac-plug", "j1772"])
    )
    assert adapted.ac_connector == "j1772" and adapted.connector == "nacs"
    with pytest.raises(ValueError):
        request(p.parse_args(["--ac-plug", "j1772"]))


def test_probabilistic_conditions_are_the_cli_default_with_explicit_legacy_mode():
    from probabling.continent.weather import Conditions

    p = parser()
    assert request(p.parse_args([])).conditions == Conditions()
    assert request(p.parse_args(["--legacy-model"])).conditions is None
    changed = request(
        p.parse_args(
            [
                "--temperature-c",
                "-7",
                "--wind-east-mps",
                "4",
                "--power-relative-sd",
                "0.05",
            ]
        )
    )
    assert changed.conditions == Conditions(
        temperature_c=-7, wind_east_mps=4, power_relative_sd=0.05
    )
    for args in [
        "--legacy-model --temperature-c 10",
        "--power-relative-sd -0.5",
        "--temperature-sd-c nan",
        "--wind-sd-mps inf",
    ]:
        with pytest.raises(ValueError):
            request(p.parse_args(args.split()))
