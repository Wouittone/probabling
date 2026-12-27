"""Recompute the time check without fetching the NAF model pages."""

import json
import runpy
from pathlib import Path
from statistics import median

import numpy as np
import pytest

from probabling.charging import CURVES, EFFICIENCY


@pytest.fixture
def data(monkeypatch):
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/elprix.py")


def test_reading_window_variants_and_missing_values(data):
    sample = {
        "id": "test",
        "vehicleModelReference": {"name": "Nissan Leaf  40kWh"},
        "context": {"testDate": "2021-06-02", "season": "summer"},
        "startPercent": 10,
        "endPercent": 80,
        "measuredTimeTo80PercentMinutes": None,
        "readings": {
            "reading005": 15,
            "reading010": 30,
            "reading015": 0,
            "reading080": 8,
            "reading085": 4,
        },
    }
    other = {**sample, "vehicleModelReference": {"name": "Nissan Leaf 62kWh"}}
    future = {**sample, "context": {"testDate": "2026-07-01", "season": "summer"}}
    page = json.dumps({"chargeTests": [sample, other, future]})
    (row,) = data["sessions"](page, "leaf")
    assert row["variant"] == "Nissan Leaf 40kWh" and row["observed_minutes"] is None
    predicted = data["predict"](row)
    assert predicted["expected_points"] == 15
    np.testing.assert_array_equal(predicted["peak_errors"], [16, 38])
    np.testing.assert_array_equal(predicted["curve_errors"], [16, 0])
    with pytest.raises(ValueError, match="window"):
        list(
            data["sessions"](
                page.replace('"endPercent": 80', '"endPercent": 70'), "leaf"
            )
        )


def test_derating_never_uses_another_model_or_same_or_later_date(data):
    sample = {
        "curve": "id4",
        "date": "2025-01-02",
        "curve_minutes": 27,
        "observed_minutes": 50,
    }
    assert data["prior_factor"](sample, [sample]) is None
    earlier = dict(sample, date="2025-01-01")
    rows = [
        sample,
        earlier,
        dict(earlier, curve="leaf"),
        dict(earlier, observed_minutes=None),
        dict(earlier, date="2025-01-03"),
        dict(earlier, observed_minutes=30),
    ]
    assert data["prior_factor"](sample, rows) == pytest.approx((27 / 50 + 27 / 30) / 2)
    assert data["prior_factor"](sample, [dict(earlier, observed_minutes=20)]) == 1


def test_published_sessions_match_frozen_curves_and_earlier_observations(data):
    report = json.loads(Path("benchmarks/elprix.json").read_bytes())
    rows = report["sessions"]
    assert report["measurements_sha256"] == data["DIGEST"]
    assert set(report["families"]) == set(CURVES)
    assert len({r["id"] for r in rows}) == len(rows) == 15
    assert (
        sum(r["curve_kw"]["n"] for r in rows)
        == report["all"]["power_kw"]["curve"]["n"]
        == 224
    )
    timed = [r for r in rows if r["observed_minutes"] is not None]
    assert len(timed) == 14
    for r in rows:
        curve = CURVES[r["curve"]]
        a, b = [r[k] * curve.usable_kwh / 100 for k in ("from_pct", "to_pct")]
        peak = max(k for _, k in curve.knots)
        minutes = curve.at(350).minutes(a, b, curve.usable_kwh)
        assert r["peak_minutes"] == pytest.approx(
            60 * (b - a) / (peak * EFFICIENCY), abs=6e-6
        )
        assert r["curve_minutes"] == pytest.approx(minutes, abs=6e-6)
        prior = [
            u["curve_minutes"] / u["observed_minutes"]
            for u in timed
            if u["date"] < r["date"] and u["curve"] == r["curve"]
        ]
        if prior and r["observed_minutes"] is not None:
            factor = min(1, median(prior))
            assert r["prior_power_factor"] == pytest.approx(factor, abs=6e-6)
            assert r["adjusted_minutes"] == pytest.approx(minutes / factor, abs=2e-5)
        else:
            assert "prior_power_factor" not in r and "adjusted_minutes" not in r
    for group, records in [
        (report["all"]["minutes"], timed),
        (
            report["exact_10_to_80"]["minutes"],
            [r for r in timed if r["from_pct"] == 10],
        ),
        (report["with_prior_minutes"], [r for r in timed if "adjusted_minutes" in r]),
    ]:
        for model, result in group.items():
            ds = np.array(
                [r[model + "_minutes"] - r["observed_minutes"] for r in records]
            )
            assert result["n"] == len(records)
            assert result["mae"] == pytest.approx(abs(ds).mean(), abs=6e-5)
            assert result["bias"] == pytest.approx(ds.mean(), abs=6e-5)
            assert result["max_abs"] == pytest.approx(abs(ds).max(), abs=6e-5)
