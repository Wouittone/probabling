"""Build the compatible-station overlay after compiling the road graph."""

import argparse
from collections import Counter
from pathlib import Path

from probabling.continent.graph import Network
from probabling.continent.stations import prepare

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument(
        "--level2",
        action="store_true",
        help="download and build a separate public AC overlay",
    )
    args = p.parse_args()
    network = Network(args.directory)
    if args.level2:
        from observations import afdc

        afdc(level2=True)
    sites, unmatched = prepare(network, level2=args.level2)
    print(
        "Distinct matched charging sites",
        len({s.name for s in sites}),
        "unmatched source records",
        unmatched,
    )
    print("Site / connector counts", Counter((s.region, s.plug) for s in sites))
    print("With imputed power", sum(s.estimated for s in sites))
