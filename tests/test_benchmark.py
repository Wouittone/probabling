"""A stopped multi-hour workload can be resumed under identical conditions."""

import runpy
import sqlite3
from contextlib import closing
from time import perf_counter

import pytest


def test_resume_preserves_completed_road_and_ev_queries(tmp_path):
    pytest.importorskip("scipy")
    checkpoint = runpy.run_path("scripts/continent/benchmark.py")["Checkpoint"]
    database = tmp_path / "long.sqlite"
    settings = {"vehicles": ["leaf"], "samples": 1024}
    old = {"status": "ok", "stops": 6, "ms": 300.0}

    def interrupt():
        raise InterruptedError

    with closing(sqlite3.connect(database)) as conn:
        first = checkpoint(conn, settings, False, perf_counter() - 3)
        first.run("a/leaf", lambda: (old, (12, 14)))
        first.run("a/roads", lambda: {"road_check": "equal"})
        with pytest.raises(InterruptedError):
            first.run("b/leaf", interrupt)
    with closing(sqlite3.connect(database)) as conn:
        with pytest.raises(ValueError, match="inputs changed"):
            checkpoint(conn, {**settings, "samples": 128}, True, perf_counter())
        second = checkpoint(conn, settings, True, perf_counter())
        assert second.elapsed() >= 3
        assert second.run("a/leaf", pytest.fail) == [old, [12, 14]]
        assert second.run("a/roads", pytest.fail) == {"road_check": "equal"}
        assert second.run("b/leaf", lambda: "new") == "new"
        assert second.reused == 2
        clean = checkpoint(conn, settings, False, perf_counter())
        assert clean.run("a/leaf", lambda: "fresh") == "fresh"
        assert clean.reused == 0
