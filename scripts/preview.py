"""Rebuild the offline California comparison with just the Python standard library."""

import argparse
import gzip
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
    parser.add_argument("--out", type=Path, default=ROOT / "artifacts/compare.html")
    args = parser.parse_args()
    preview(args.out)
    print("Open", args.out.resolve().as_uri())
