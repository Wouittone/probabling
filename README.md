# Probabling

An experimental EV route planner that weighs travel time, energy, charging
and uncertainty. The Python demo covers part of Leipzig, Germany.

**Research only.** Roads come from a historical OpenStreetMap snapshot.
Traffic, vehicle behavior, service times and prices are synthetic. Do not
use this demo for navigation or battery safety decisions.

## Run the demo

From the repository root with Git, [uv](https://docs.astral.sh/uv/) and
Python 3.12 or later, run the following commands.

```sh
uv sync --locked
uv run python scripts/prepare.py
uv run probabling --battery 1.5 --risk deadline --deadline 55
```

Open `artifacts/leipzig.html` in a browser. Select a route or a baseline
planner to see its path. Drag to pan and use the zoom buttons to inspect
the street network. The HTML works offline.

The first run downloads a checksum-pinned OSM file from GraphHopper via Git.
The compiled network stays in `data/processed/`. Reuse it for further runs.

```sh
# Try a slower profile that skips the charging stop
uv run probabling --battery 2.95 --output artifacts/eco.html

# Two charging stops on a deliberately small test pack
uv run probabling --battery 1.15 --capacity 1.25 --to 51.343,12.42 --max-stops 2 --output artifacts/multistop.html

# Compare with a professional value of time and risk aversion
uv run probabling --from 51.381,12.37 --to 51.302,12.39 --battery 2 --risk averse --vot 2

# Check correctness and compare the fixed 12-case workload
uv run pytest -q
uv run python scripts/benchmark.py
```

Omit `--max-stops` to allow any number of distinct intermediate chargers.
Use `--max-stops 0` to disable charging or a positive integer to set a ceiling.
The two-stop example above has no feasible candidate with a limit of one.
The map numbers stops in travel order and shows planned kWh and expected
break minutes for each.

`--battery` is initial usable kWh and `--capacity` is maximum usable kWh
(default 60). Deadline is minutes from departure and VOT is €/min.
Use `--confidence 0.95` for the deadline threshold and `--reach 0.999` for
energy reliability. Run `uv run probabling --help` for all options.
An infeasible search exits with code 2 and leaves any previous report unchanged.

## Documentation

- [EV demo and benchmark](docs/ev-demo.md) describes the implemented subset.
- [Routing algorithm](docs/algorithm.md) describes the wider design.
- [Project scope](docs/scope.md), [resupply rules](docs/resupply.md) and
  [validation plan](docs/validation.md) cover future development.

Road data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under the ODbL. The repository's code license is separate.
