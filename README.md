# Probabling

Probabling is an experimental EV route planner. It chooses roads, cruising
speeds, charging stations and partial charges together. It ranks the
feasible plans by expected monetary cost and the driver's value of time,
with optional risk and arrival-deadline constraints.

**Research only.** Traffic priors are historical. The model cannot verify
current limits, physical station access, outages or real battery reserves.
Do not use these estimates for navigation or battery safety decisions.

## Try the EV comparison offline

Compare speed and charging decisions with Python 3.10 or later.

```sh
python3 scripts/preview.py --cruise
```

Open `artifacts/cruise.html` to see why a Nissan Leaf driving from
Tucson to Phoenix under a 60 mph ceiling arrives **24.43 ± 3.16 min
earlier** in paired simulations than under a 70 mph ceiling. The lower
energy demand lets the car skip an early charge. Compare the
[station choices and modeled reach](benchmarks/north-america/cruise/),
change the departure battery, and overlay recorded OSRM and Valhalla
driving paths. The Oklahoma and California tabs show a second Leaf
example and a two-stop ID.4 trip. The accompanying CSV has 334
next-waypoint decisions. All ± values are one standard deviation.

### Earlier search and coverage studies

From a checkout, run this command with Python 3. No package installation
or map download is needed.

```sh
python3 scripts/preview.py
```

Open `artifacts/compare.html` in a browser. Switch vehicles, adjust the
value of time and try a charging-stop limit for San Francisco to Los
Angeles. The report compares two searches across the same 64 settings
and includes a charging-curve calculator. For example, on the ID.4 at
€0.80/min with unlimited stops, switch **Search** from **Standard** to
**Expanded**. The best saved route uses three visits instead of four,
saves €1.08 in cash and arrives about 1.5 minutes earlier.
[Reproduce the trips on the road network](docs/north-america.md#offline-settings-comparison)
to change the endpoints or try other settings.

To explore the continental tests, run `python3 scripts/preview.py --coverage`
and open `artifacts/coverage.html`. The map shows one local road test for
each of the four vehicles in all 2,539 occupied one-degree cells. Select a
cell to see the route outcome and the local speed-limit calibration.
Use **Start and chargers** to compare 80% and 20% starting charge.
At 20%, adding Level 2 made [271 more trips feasible](benchmarks/north-america/depleted/).
Choose a charging measure to explore how much of the network is within
reach of a compatible charger at 3%, 20%, 80% or full charge.
Switch between DC alone and DC plus Level 2, then try a 2.2 kW heating
load. At 3% initial charge, adding Level 2 nearly doubles the share of
junctions where the Leaf can reach a charger under the default model.
Select **Energy model comparison** to compare the Leaf and Model 3
presets against [RouteE-Powertrain](benchmarks/north-america/routee/README.md)
on the same roads at normal and eco speeds.
The [continental results](benchmarks/north-america/README.md) include
the whole-network checks, failed journeys, comparative scores and runtime.

## North America

[Build the road graph and run a trip](docs/north-america.md). The Python
planner uses a C++20 OpenStreetMap compiler and shortest-path engine for
continental graphs. It runs locally on Linux. No online route service or
API key is required to plan trips.

After preparing the graph, run

```sh
uv run --locked --group continent probabling-na \
    --from 37.7749,-122.4194 --to 34.0522,-118.2437 \
    --curve id4 --soc 0.8 --html artifacts/california.html \
    --json artifacts/california.json
```

Open the HTML file to explore charging sessions, alternatives and cost
breakdowns. Use `--curve ioniq5`, `model3`, `id4` or `leaf` to select the
vehicle. `--max-stops 0` excludes charging, a positive value sets a ceiling
and omission permits any number of planned stops. `--soc` is a fraction.
Distances use km, energy uses kWh and prices use euros.
Both the CLI and Python `Trip()` use [weather-dependent consumption
and charging distributions](docs/weather.md). Try `--temperature-c 5`,
`--wind-east-mps -4` or `--power-relative-sd 0.05`. Use `--legacy-model`
for earlier fixed-power results.

Use `--adaptive-speed` to try different speeds on individual links,
`--ac-kw 6.6` to allow compatible Level 2 stops with that onboard limit,
or `--risk deadline --deadline 420 --deadline-validation 0.95` to check a
seven-hour arrival budget with independent simulation draws.
For long trips, `--station-links` compares direct paths between
alternative chargers. [`--charge-step 1`](docs/north-america.md#choosing-charge-targets-together)
optimizes charging amounts across the trip in one-percentage-point
steps. [`--via-minutes 60`](docs/north-america.md#finding-chargers-on-other-roads)
adds a search for chargers on other roads, allowing an hour of extra
driving per candidate site. The [optional shortcut index](docs/north-america.md#optional-shortcut-index)
can speed up repeated searches with the same road weights.

- [Charging, consumption and traffic calibration](docs/calibration.md)
- [Benchmark data and comparison methods](benchmarks/README.md)
- [Search, probability model, outages and limitations](docs/north-america.md#how-a-request-works)

## Small Leipzig demo

This earlier pure Python experiment uses a historical German OSM fixture
and synthetic traffic, vehicle, station and price assumptions. It is a
quick way to try the objective and stop limits with a small download.
The continental planner has separate controls and data requirements.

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
