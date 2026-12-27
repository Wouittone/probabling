"""Recompute the audit without fetching the EPA and Canadian inputs."""

import csv
import json
import runpy
from pathlib import Path

import numpy as np
import pytest

from probabling.continent.calibration import model


@pytest.fixture
def transfer(monkeypatch):
    pytest.importorskip("openpyxl")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/transfer.py")


def test_match_preserves_trim_and_excludes_ambiguous_names(transfer):
    key = transfer["key"]
    k = key(2025, "Automaker", "X+ AWD")
    assert k == key("2025", "AUTOMAKER", "X+ (AWD)")
    assert k != key(2025, "Automaker", "X AWD")
    assert k != key(2024, "Automaker", "X+ AWD")
    rating = ("Automaker", "X+ AWD", 15.0, 20.0)
    abc = (25, -0.02, 0.02)
    match = transfer["match"]
    assert len(match({k: {abc}}, {k: [rating]})) == 1
    assert match({k: {abc, (21, 0.1, 0.03)}}, {k: [rating]}) == []
    assert match({k: {abc}}, {k: [rating, rating]}) == []
    assert match({k: {(25, None, 0.01)}}, {k: [rating]}) == []


def test_published_energy_transfer_predictions_and_groups(transfer):
    report = json.loads(Path("benchmarks/transfer.json").read_text())
    with Path("benchmarks/transfer.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    fit = model()["energy"]
    predict = transfer["predict"]
    baseline = np.mean([predict(abc, fit) for abc in fit["abc"].values()], axis=0)
    np.testing.assert_allclose(baseline, report["baseline"])
    assert report["columns"] == ["city", "highway"]
    latest = {}
    seen = set()
    for r in rows:
        k = transfer["key"](r["year"], r["make"], r["model"])
        assert k not in seen and k[0] in (2025, 2026)
        seen.add(k)
        latest[k[1:]] = r
        for col in (
            "a",
            "b",
            "c",
            "city",
            "highway",
            "estimated_city",
            "estimated_highway",
        ):
            r[col] = float(r[col])
        expected = predict([r["a"], r["b"], r["c"]], fit)
        np.testing.assert_allclose(
            [r["estimated_city"], r["estimated_highway"]], expected, atol=5.1e-7, rtol=0
        )
    metrics = transfer["metrics"]
    assert metrics(rows, baseline) == report["all"]
    assert metrics(list(latest.values()), baseline) == report["latest_per_name"]
    for year, result in report["by_year"].items():
        assert metrics([r for r in rows if r["year"] == year], baseline) == result
