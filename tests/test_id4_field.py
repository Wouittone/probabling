"""Audit conditional charging times and the independent field log."""

import runpy
from dataclasses import replace
from datetime import UTC, datetime

import pytest


@pytest.fixture
def study(monkeypatch):
    pytest.importorskip("scipy")
    pytest.importorskip("tzfpy")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/id4_field.py")


def row():
    return {
        "Vendor / Source": "EA",
        "Vendor duration": "22",
        "Vendor target (%)": "80",
        "Max charge, kWh": "50",
        "Energy dispensed, kW": "38",
        "Date of charge": "2023-10-28",
        "Vendor start": "900",
        "Vendor finish": "924",
        "Address latitude": "40.76",
        "Address longitude": "-111.89",
    }


def test_vendor_fields_use_the_units_in_the_source_definitions(study):
    entry = row()
    parse = study["session"]
    stop = parse(entry)
    assert stop.maximum == 50 and stop.delivered == 38
    assert stop.target == pytest.approx(0.8 * 77)
    assert stop.initial == pytest.approx(stop.target - 38 * 0.95)
    assert stop.constant() == pytest.approx(38 * 60 / 140)
    assert stop.warm() > stop.constant()
    assert stop.warm(50) == pytest.approx(stop.constant(50))
    for k, value, reason in (
        ("Vendor target (%)", "101", "inventory"),
        ("Energy dispensed, kW", "70", "inventory"),
        ("Vendor duration", "0", "invalid"),
        ("Vendor duration", "", "incomplete"),
        ("Max charge, kWh", "nan", "invalid"),
    ):
        assert parse({**entry, k: value}) == reason
    for vendor in (" Private ", ""):
        hidden = {"Vendor / Source": vendor}
        assert parse(hidden) == "non_public"
        assert study["journey"](None, entry, hidden) == "non_public"


def test_fit_uses_only_the_first_half_and_caps_pack_power(study):
    stop = study["session"](row())
    training = replace(stop, minutes=2 * stop.warm())
    fit = study["charging"]
    parsed = [training, "incomplete", training, stop, stop, stop]
    result = fit(parsed)
    assert result["power_factor"] == pytest.approx(0.5)
    assert result["fit_sessions"] == 2 and result["later"]["sessions"] == 3
    assert result["excluded"] == {"incomplete": 1}
    parsed[-1] = replace(stop, minutes=1000)
    assert fit(parsed)["power_factor"] == result["power_factor"]
    assert fit([replace(stop, minutes=1), stop])["power_factor"] == 1


def test_vendor_clocks_use_timezone_at_each_site(study):
    stamp = study["timestamp"]
    entry = row()
    assert stamp(entry, "Vendor start") == datetime(2023, 10, 28, 15, tzinfo=UTC)
    vegas = {**entry, "Address latitude": "36.17", "Address longitude": "-115.14"}
    assert stamp(vegas, "Vendor start") == datetime(2023, 10, 28, 16, tzinfo=UTC)
    for day, t in (("2023-11-05", "130"), ("2023-03-12", "230")):
        assert (
            stamp({**entry, "Date of charge": day, "Vendor start": t}, "Vendor start")
            is None
        )
    assert study["journey"](None, vegas, entry) == "ambiguous_or_unordered_time"


def test_energy_never_bridges_an_excluded_stop(study, monkeypatch):
    compute = study["driving"]
    stop = study["session"](row())
    sample = {
        "gap": 20,
        "minutes": 18,
        "p95": 23,
        "km": 21,
        "max_snap_m": 15,
        "kwh": 4.2,
        "factor": 1.27,
        "heating_kwh": 4.8,
        "nominal_kwh": 4.0,
    }
    monkeypatch.setitem(compute.__globals__, "journey", lambda n, a, b: sample)
    result = compute(None, range(4), [stop, "incomplete", stop, stop])
    assert result["between_stops"]["pairs"] == 3
    assert result["energy"]["pairs"] == 1
    assert result["energy"]["implied_kwh"] == pytest.approx(38 * 0.95)
    assert result["energy"]["excluded"] == {"missing_session": 2}
    assert result["energy"]["within_q"] == 0
