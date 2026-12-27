"""Chronological travel-time checks using synthetic sensor windows."""

import runpy

import numpy as np
import pytest


@pytest.fixture
def study(monkeypatch):
    pytest.importorskip("shapefile")
    pytest.importorskip("scipy")
    pytest.importorskip("shapely")
    monkeypatch.syspath_prepend("scripts/continent")
    return runpy.run_path("scripts/continent/toronto.py")


def test_only_completed_weeks_contribute_to_forecasts(study):
    segment = {"sample": (60, 1500, None)}
    week = (study["CUTOFF"] - study["EPOCH"]).days // 7
    values = np.array([[0, 17, 180]] * 200)
    graph = np.full((1, 24, 3), np.nan)
    first = study["evaluate"](segment, {week: values}, graph)
    score = first["scores"]["all"]
    assert score["hourly_prior"] == score["recent_local"]
    assert "matched" not in first["scores"]
    later = study["evaluate"](segment, {week - 1: values, week: values}, graph)
    scored = later["scores"]["all"]
    assert later["warmup_windows"] == 200
    assert later["evaluation_weeks"] == 1
    assert scored["hourly_prior"] == score["hourly_prior"]
    assert (
        scored["recent_local"]["median_mae_s"] < score["hourly_prior"]["median_mae_s"]
    )
    assert scored["recent_local"]["brier_1.5"] < score["hourly_prior"]["brier_1.5"]


def test_single_week_suppression_and_decay(study):
    norm = np.array([60.0])
    dense = np.zeros((1, 24, 65))
    values = np.array([[0, 4, 91]] * 5)
    update = study["update"]
    assert not update(dense, values[:4], norm).any()
    weighted = update(dense, values, norm)
    assert weighted[0, 4].sum() == pytest.approx(
        5 * 2 ** (-7 / study["HALF_LIFE_DAYS"])
    )
    for _ in range(3):
        weighted = update(weighted, values[:0], norm)
    assert weighted.sum() == pytest.approx(2.5)


def test_timing_and_brier_scores(study):
    rows = np.array([[0, 1, 25], [0, 2, 31]])
    forecast = np.tile([22, 30, 0.8], (1, 24, 1))
    output = study["summarize"](study["scores"](rows, np.array([20]), forecast))
    assert output["windows"] == 2
    assert output["median_mae_s"] == 6
    assert output["p95_coverage"] == 0.5
    assert output["p95_pinball_s"] == 0.6
    assert output["brier_1.5"] == 0.34
