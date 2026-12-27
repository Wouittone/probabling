"""The offline comparison must build in a Python without project dependencies."""

import csv
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_standalone_preview_and_download_have_the_same_rows(tmp_path):
    output = tmp_path / "demo" / "cruise.html"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "scripts/preview.py",
            "--cruise",
            "--out",
            str(output),
        ],
        check=True,
    )
    page = output.read_text(encoding="utf-8")
    assert "__CRUISE__" not in page
    assert "<script src=" not in page and "fetch(" not in page
    data = json.loads(
        page.split('id="data" type="application/json">')[1].split("</script>")[0]
    )
    assert data["ca"]["request"]["capacity"] == 77
    assert set(data["ca"]["paths"]) == {"Probabling", "OSRM", "Valhalla"}
    assert data["csv"] == output.with_suffix(".csv").read_text(encoding="utf-8")
    rows = list(csv.DictReader(data["csv"].splitlines()))
    assert len(rows) == 334
    assert sum(r["replay_status"] == "range" for r in rows) == 6
    assert sum(r["selected"] == "True" for r in rows) == 22
    for row in rows:
        case = data[row["case"]]
        step = case["speeds"][row["ceiling_mph"]]["decisions"][int(row["leg"]) - 1]
        assert step["from"] == row["from_id"]
        o = next(o for o in step["options"] if o["id"] == row["to_id"])
        assert float(row["conditional_reach"]) == o["reach"]
        assert float(row["standalone_required_sd"]) == pytest.approx(
            (o["required_kwh"] - o["kwh"]) / o["kwh_sd"]
        )
    if node := shutil.which("node"):
        js = page.split("<script>")[-1].split("</script>")[0]
        subprocess.run([node, "--check", "-"], input=js, text=True, check=True)


def test_station_text_is_safe_for_spreadsheet_import(tmp_path):
    report = runpy.run_path("scripts/continent/cruise_report.py")
    csv_text = report["spreadsheet"]([{"site": " =SUM(A1:A5)", "delta": -0.2}])
    (row,) = csv.DictReader(csv_text.splitlines())
    assert row == {"site": "' =SUM(A1:A5)", "delta": "-0.2"}
    with pytest.raises(ValueError):
        report["render"](Path("benchmarks/north-america"), tmp_path / "discard.csv")
