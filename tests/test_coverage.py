"""Publish a grid map only when every tested pair has all requested profiles."""

import gzip
import json
import runpy

import pytest


def test_results_join_and_compressed_inputs(tmp_path):
    module = runpy.run_path("scripts/continent/coverage.py")
    summary = {"curves": ["id4", "leaf"], "samples": 512, "pairs": 1, "requests": 2}
    (tmp_path / "grid.json").write_text(json.dumps(summary))
    with gzip.open(tmp_path / "grid-roads.csv.gz", "wt") as roads:
        roads.write("id,road_check\n49/-120,equal\n")
    grid = tmp_path / "grid.csv"
    grid.write_text(
        "id,region,curve,status,ms,km,minutes,score,stops\n"
        "49/-120,pair,id4,ok,89.345,45,38,33.2,0\n"
    )
    with pytest.raises(ValueError, match="Incomplete"):
        module["collect"](tmp_path)
    with grid.open("a") as out:
        out.write("49/-120,pair,leaf,search_exhausted,96,,,,\n")
    (tmp_path / "limit-cells.csv").write_text(
        "id,arcs,train,test,unknown,capped_mae_kmh,capped_above_limit_rate\n"
        "49/-120,150,80,20,50,5.1,0.12\n"
    )
    data = module["collect"](tmp_path)
    assert data["limits"]["49/-120"] == [80, 20, 50, 5.1, 12.0]
    y, x, kind, check, rows = data["cells"][0]
    assert (y, x, kind, check) == (49, -120, "pair", "equal")
    assert rows["id4"][1:5] == [45, 38, 33.2, 0]
    assert rows["leaf"][1:5] == [None] * 4
    with grid.open("a") as out:
        out.write("49/-120,pair,leaf,ok,111,100,100,88,0\n")
    with pytest.raises(ValueError, match="Duplicate"):
        module["collect"](tmp_path)
