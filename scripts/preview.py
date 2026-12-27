"""Rebuild the offline EV reports with just the Python standard library."""

import argparse
import gzip
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def preview(output):
    template = (ROOT / "src/probabling/continent/route.html").read_text(
        encoding="utf-8"
    )
    with gzip.open(
        ROOT / "benchmarks/north-america/demo.json.gz", "rt", encoding="utf-8"
    ) as file:
        raw = file.read().replace("<", "\\u003c")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(template.replace("__JOURNEY__", raw), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--coverage",
        action="store_true",
        help="explore North America instead of the California trip",
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.coverage:
        output = args.out or ROOT / "artifacts/coverage.html"
        render = runpy.run_path(str(ROOT / "scripts/continent/coverage.py"))["render"]
        render(ROOT / "benchmarks/north-america", output)
    else:
        output = args.out or ROOT / "artifacts/compare.html"
        preview(output)
    print("Open", output.resolve().as_uri())
