"""Rebuild the offline EV reports with just the Python standard library."""

import argparse
import gzip
import json
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def compare_searches(base, expanded):
    """Keep the saved rankings separate. The two runs share map context."""
    for field in ("places", "lab", "map"):
        if base[field] != expanded[field]:
            raise ValueError(f"Different {field} in the two demos")
    if len(base["variants"]) != len(expanded["variants"]):
        raise ValueError("Incomplete search comparison")
    defaults = {
        "eco_kmh": None,
        "ac_kw": None,
        "ac_plug": None,
        "hvac_kw": 0.0,
        "deadline_validation": None,
        "adaptive_speed": False,
        "station_links": False,
        "charge_step": None,
        "via_minutes": None,
    }
    for first, second in zip(base["variants"], expanded["variants"]):
        expected = dict(defaults, **first["request"])
        if (
            expected["adaptive_speed"]
            or expected["station_links"]
            or expected["charge_step"] is not None
            or expected["via_minutes"] is not None
        ):
            raise ValueError("Expected standard search as the first run")
        expected.update(adaptive_speed=True, station_links=True, charge_step=1)
        actual = {"via_minutes": None, **second["request"]}
        if expected != actual or any(
            first[k] != second[k] for k in ("origin", "destination", "connector")
        ):
            raise ValueError("Different trip settings in the two demos")
    return {
        **base,
        "expanded": {k: expanded[k] for k in ("paths", "variants")},
    }


def preview(output):
    template = (ROOT / "src/probabling/continent/route.html").read_text(
        encoding="utf-8"
    )

    def load(directory):
        path = ROOT / "benchmarks/north-america" / directory / "demo.json.gz"
        with gzip.open(path, "rt", encoding="utf-8") as file:
            return json.load(file)

    both = compare_searches(load(""), load("expanded"))
    raw = json.dumps(both, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    raw = raw.replace("<", "\\u003c")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(template.replace("__JOURNEY__", raw), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    reports = parser.add_mutually_exclusive_group()
    reports.add_argument(
        "--coverage",
        action="store_true",
        help="explore North America instead of the California trip",
    )
    reports.add_argument(
        "--cruise",
        action="store_true",
        help="compare EV speed ceilings, station reach and online routes offline",
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.cruise:
        output = args.out or ROOT / "artifacts/cruise.html"
        render = runpy.run_path(str(ROOT / "scripts/continent/cruise_report.py"))[
            "render"
        ]
        render(ROOT / "benchmarks/north-america", output)
    elif args.coverage:
        output = args.out or ROOT / "artifacts/coverage.html"
        render = runpy.run_path(str(ROOT / "scripts/continent/coverage.py"))["render"]
        render(ROOT / "benchmarks/north-america", output)
    else:
        output = args.out or ROOT / "artifacts/compare.html"
        preview(output)
    print("Open", output.resolve().as_uri())
