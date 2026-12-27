# North America EV routing results

The two [Geofabrik extracts](../../docs/north-america.md#build-the-network)
cover North America and Central America, including the Caribbean. The
import processed the entire files. The [driving profile](../../native/compile.cpp)
retained 30,869,935 OSM ways. It excludes ferries, private roads and several
classes of restricted access. The [audit](audit.json) counts 30,849
unsupported turn rules. This is a fixed research network as of 25 December
2026. Station status, traffic, weather, local regulations and travel costs
can differ from the model.
See the [curve-aware station search](taper/) for a paired comparison on 160 requests.
The [20% charge comparison](depleted/) repeats all 10,156 grid requests
with DC alone and again with Level 2 enabled.

**Try the results offline.** Run the following in the repository root with
Python 3. No network connection, external Python packages or road database
is needed for these commands.

```sh
python3 scripts/preview.py
python3 scripts/preview.py --coverage
python3 scripts/preview.py --cruise
```

Open `artifacts/cruise.html` for the [weather-aware Leaf speed study](cruise/)
and [ID.4 trip](sf-la/). The first two reports use the earlier
energy and charging model.

Open `artifacts/compare.html` to explore how vehicle, charging limits and
value of time affect San Francisco–Los Angeles. Open `artifacts/coverage.html`
to switch between trips, access to chargers and roads that fit within one
charge. Both pages use only the results checked into this directory.

## Whole-network checks

* [Graph integrity](audit.json) covers all 116,947,851 directed links,
  their reverse adjacency entries, geometry lower bounds, road attributes,
  energy models and [terrain](terrain.json). There are 24,130,827.7643
  directed km. Reverse directions and copies for turn restrictions count
  separately. This distance cannot be interpreted as physical road length.
* [Speed calibration](limit-folds.json) tests 16,148,079 links with
  numeric speed labels, holding out each entire OSM way in one of five
  folds. Conservative caps reduced overestimates from 31.62% to 3.80%
  compared with class defaults. Mean absolute error rose from 12.32 to
  15.12 km/h. Only 1,881 of 2,539 occupied cells contain numeric limits.
  See [errors by cell and fold](limit-folds.csv.gz) and the
  [speed assessment](../../docs/calibration.md). A modeled speed cannot
  establish what is legal on an untagged road.
* [RouteE-Powertrain](routee/README.md#whole-network-comparison) compared
  the two energy models at matching speeds and grades on every link for
  two vehicle families. The mean absolute gap was 82.9 Wh/km for the
  Leaf and 70.1 for the Model 3 at normal speed. The largest differences
  occurred on residential roads. Both models predict aggregate savings
  at eco speed, with very different magnitudes.
* [DC access](charger-access.json) covers every directed link and
  48,330,247 physical junctions with at least one incoming or outgoing
  road. It includes one-way sources, sinks and small disconnected islands.
  The compiler allocates 48,402,546 junction slots. Filtering leaves
  72,299 without incident roads. The audit separates these from 530,692
  turn states. The [cell results](charger-access.csv.gz) record unused
  slots by cell and the JSON accounts for the 4,366 unpopulated coordinates
  outside the road grid. None of the unused slots holds a charger.

### How much of the network has charging access?

Start with a specified percentage of the usable pack. Measure the share of
junctions from which a compatible DC charger is reachable. Separately, for
each directed road, ask whether one full charge suffices to leave a charger,
traverse that exact road and reach a charger. The two visits can use the
same site. The last three columns weight the result by directed length.

| Vehicle | Junctions at 3% | At 20% | At 80% | Roads at normal speed | Roads at least energy | Least energy with 10 km allowance |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ioniq 5 | 53.51% | 82.64% | 90.59% | 89.09% | 89.41% | 89.15% |
| Model 3 | 45.95% | 82.88% | 90.69% | 88.93% | 89.28% | 89.06% |
| ID.4 | 53.90% | 82.76% | 90.65% | 89.20% | 89.50% | 89.28% |
| Leaf | 22.45% | 65.07% | 82.78% | 74.93% | 75.96% | 73.80% |

Junction columns use the lowest-energy speed available on each link.
The [survey](../../scripts/continent/charger_access.py) runs multi-source
Dijkstra forward from all compatible sites and backwards from the same
sites. Both include station approach energy. For a directed link u → v
the minimum possible demand equals the forward label at u, plus the
link demand, plus the reverse label at v. For a junction only the reverse
label is needed. The script checks the triangle inequalities on every arc
and requires a tight edge or source for every finite label. It repeats
these checks for four vehicles under two speed policies.

The modeled 99.9% consumption multiplier is 1.27637. Multiply nominal
energy, including any diversion allowance, by this factor before testing
against available kWh. This assumes a compatible, working charger at
the chosen endpoint. Access can be overstated by an inaccurate driveway,
outage or missing restriction and understated by absent station records.
These percentages do not give the probability that a particular trip
will succeed.

### Heating while driving

An additional **2.2 kW** for cabin heating reduced access most sharply
for the Leaf. At 80% charge it could reach a DC site from 1,165,289 fewer
junctions. The [heated survey](heating/charger-access.json) repeats the
same test with the same chargers, default pack capacities and default
charging power. The [cell results](heating/charger-access.csv.gz) cover
the identical directed links and junctions. No cell gained access with
heating. The connected road lengths and junction counts were unchanged.
This is a [sensitivity case](../../docs/calibration.md#what-a-cabin-load-changes).
Temperature can also affect the pack and its charging rate.

| Vehicle | Junctions at 3% | At 20% | At 80% | Roads at normal speed | Roads at least energy | Least energy with 10 km allowance |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ioniq 5 | 45.46% | 79.99% | 89.35% | 87.09% | 87.51% | 87.09% |
| Model 3 | 36.32% | 79.12% | 89.83% | 86.65% | 87.10% | 86.68% |
| ID.4 | 46.16% | 80.31% | 89.53% | 87.39% | 87.75% | 87.41% |
| Leaf | 13.43% | 58.82% | 80.37% | 67.36% | 68.55% | 65.60% |

### Adding Level 2 to the DC network

The Leaf gains the most from including compatible Level 2 sites. At 3%
charge it can reach a charger from 44.50% of junctions, up from 22.45%.
At 80%, it gains 630,341 junctions. With heating, adding Level 2 raises
its 80% coverage from 80.37% to 82.48%. Heating still leaves it short of
the 82.78% measured with DC alone and no extra cabin load.

| Vehicle | Extra kW | Junctions at 3% | At 20% | At 80% | Roads at normal speed | Roads at least energy | Least energy with 10 km allowance |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ioniq 5 | 0 | 60.29% | 83.74% | 90.64% | 89.32% | 89.60% | 89.38% |
| Model 3 | 0 | 49.81% | 83.77% | 90.84% | 89.33% | 89.67% | 89.46% |
| ID.4 | 0 | 60.60% | 83.82% | 90.70% | 89.40% | 89.67% | 89.48% |
| Leaf | 0 | 44.50% | 74.72% | 84.09% | 81.26% | 81.88% | 80.62% |
| Ioniq 5 | 2.2 | 54.23% | 81.71% | 89.45% | 87.79% | 88.11% | 87.79% |
| Model 3 | 2.2 | 41.34% | 80.46% | 89.98% | 87.29% | 87.68% | 87.32% |
| ID.4 | 2.2 | 54.73% | 81.95% | 89.61% | 88.02% | 88.29% | 88.02% |
| Leaf | 2.2 | 35.45% | 70.51% | 82.48% | 76.62% | 77.36% | 75.49% |

Both surveys ran from `253a9a0` with the same US and Canadian Level 2
inventory, NACS AC for the Model 3 and J1772 for the others. See the
[default results](ac/charger-access.json) and [cells](ac/charger-access.csv.gz),
and [heated results](ac-heating/charger-access.json) and
[cells](ac-heating/charger-access.csv.gz). The 6.6 kW onboard limit enables
the AC inventory. Charging duration is outside this reachability test.
Recharging at a slow station can take hours.

### If the next charger fails

At the 27,151 DC junction and connector combinations, a
[replacement within 10 km](outages.md) existed at 82.60% of CCS,
72.66% of NACS and 67.30% of CHAdeMO origins using DC alone. Including
compatible Level 2 raised those shares to 90.25%, 79.57% and 85.96%.
Even some nearby stops exceeded the energy allowance.
In a separate [first-stop failure replay](outages.md#can-the-driver-still-finish-the-trip)
on intercity trips, 33 of 65 incidents had permitted replacement plans
with DC alone and 35 with Level 2 enabled. Strict mode always alerted.

## Trip workloads

Each pair runs with four vehicle presets, 4,096 draws, seed 42, departure
at local noon, neutral risk, €0.80/min, DC charging, no stop limit and a
99.9% modeled energy requirement. The initial charge is 80% except where
shown. The table counts every request, including failures.

| Workload | Feasible / tested | Plans with stops | Most visits | p95 on loaded graph |
| --- | ---: | ---: | ---: | ---: |
| [One local trip per grid cell](grid.json) | 10,049 / 10,156 | 166 | 10 | 0.190 s |
| [Urban](urban.json) | 80 / 80 | 0 | 0 | 0.115 s |
| [Urban at 3%](low-soc/urban.json) | 68 / 80 | 44 | 1 | 0.789 s |
| [Held-out urban at 3%](holdout/low-soc/urban.json) | 74 / 80 | 56 | 1 | 0.887 s |
| [Named trips](trips.json) | 138 / 140 | 39 | 7 | 6.062 s |
| [Held-out intercity](holdout/trips.json) | 77 / 80 | 64 | 36 | 8.863 s |
| [Long distance](long.json) | 23 / 24 | 23 | 75 | 147.997 s |

Measured in a Linux x86-64 VM with a virtual Intel Xeon CPU, 23 GiB RAM,
Python 3.14.11 and NumPy 2.5.5. Times include ranking and explanations and
exclude graph loading, geometry serialization and HTML generation. File
cache and concurrent workloads varied. The urban p95 results are under
two seconds on this machine. A phone requires its own measurements.
Long-distance calculations can take minutes.

The local grid, named and long workloads were repeated at commit
`5fff277` after adding the distance bound for skipping impossible
station pairs. All 10,320 EV results and 2,580 A* and Dijkstra
comparisons were unchanged except for timing. The preceding named and
long p95 values were 2.565 s and 376.076 s. The large changes in both
directions illustrate how much VM load and page caching can affect these
measurements.

[Grid pairs](pairs.csv) use the spatially ordered quartiles of junctions
belonging to the largest strongly connected component size represented in
each occupied degree cell. Equal sizes can represent different components.
There are 2,493 such pairs and 46 single-link tests where no pair could
be selected. [A* and Dijkstra](grid-roads.csv.gz) agreed on minimum weight
for the 2,534 connected pairs. Both reported five disconnects. That accounts
for 20 failures across four profiles. The other 87 grid failures exhausted
the reachable chargers. The full [EV results](grid.csv.gz) contain the
cost, time, energy and independent repeat under a different random seed.
The mean on-time probability at the first run's p95 was 95.02% in that
repeat. Both simulations use the same statistical model.

### Choosing speeds on individual links

The [10,560 comparisons](adaptive.csv.gz) at `dca766d` add
[`--adaptive-speed`](../../docs/north-america.md#choosing-speeds-on-individual-links)
to six earlier workloads. Each run recorded its winner immediately before
trying the additional speeds. All those scores matched the saved controls.
The [summary](adaptive.json) includes a replay of each selected itinerary
with seed 17819. A tie means the difference in generalized cost is at most
€0.01. The median saving is over improvements only.

| Workload | Improved | Tied | Infeasible in both | Changed visit count | Median saving | Loaded p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Grid | 134 | 9,915 | 107 | 11 | €2.17 | 0.285 s |
| Urban at 3% | 4 | 64 | 12 | 1 | €0.14 | 0.782 s |
| Held-out urban at 3% | 9 | 65 | 6 | 0 | €0.22 | 0.928 s |
| Named | 20 | 118 | 2 | 2 | €1.01 | 4.050 s |
| Earlier held-out intercity | 25 | 52 | 3 | 1 | €1.37 | 5.009 s |
| Long | 14 | 9 | 1 | 3 | €2.23 | 649.768 s |

Feasibility was unchanged. No result lost by over a cent on either seed.
On replay, 13 long trips improved and ten tied. The other five panels kept
the same win counts. The pass also adjusts charging targets, so it can
improve a route that ends up using uniform cruising on each leg. These are
paired cost comparisons. Concurrent full-network scans and cache pressure
varied between runs. The long-distance timings in particular cannot isolate
the cost of this option.

The largest improvement came on Dallas–Houston in the Leaf. Over the same
389.5 km and three planned visits, driving increased by 15.7 minutes while
breaks decreased by 97.8 minutes. Total time fell from 681.6 to 599.5
minutes and money spent fell from €36.75 to €33.40. The €69.00 reduction
in generalized cost includes the time saved at €0.80/min. In contrast,
the report's speed breakdown compares a single plan against normal
targets on its roads, before considering charge decisions.

Against battery-state Dijkstra, the adaptive planner won 61 and tied 76
of the jointly feasible named trips. It won 62, tied eight and lost four
on the earlier held-out intercity panel. Its largest loss was 2.79%.
Against first-stop enumeration, the urban panels had five and ten wins,
63 and 64 ties and no losses. The counts of trips found by only one
method or by neither were unchanged from the original comparisons.

### Shortcut checks

The [optional index](../../docs/north-america.md#optional-shortcut-index)
passed [488 checks](shortcuts/checks.csv) across the 20 urban, 35 named
and six long pairs. The [audit](../../scripts/continent/check_shortcuts.py)
requires the reduced graph to be used, verifies each directed movement
after reconstruction and sums the original arc weights. Each pair uses
the same vehicle as the [landmark tests](landmarks.csv).

* All 305 road costs matched Dijkstra. Time, eco energy, generalized
  cost and the toll-avoidance comparison use the earlier Dijkstra
  results rounded to eight decimals. The minimum-energy profile uses a
  fresh Dijkstra run. The largest absolute difference was below
  0.000000005 in the corresponding unit. Summed over the 30 long
  searches, Dijkstra settled 42.8 times as many vertices as the index,
  including the index's reconstruction work.
* The other 183 checks compared access to compatible DC sites within
  12 minutes in each direction. Both engines found the same 2,410
  corridor detours, 337 approaches from the origin and 216 departures
  to the destination, counting repeated sites across trips. They agreed
  on the travel cost of each direction, including both halves of a detour.
* Median access time across the six long corridors was 0.67 s with the
  index and 2.14 s with ordinary multi-source Dijkstra. On urban
  corridors it was 97 ms and 54 ms respectively. The 12-minute
  single-endpoint searches were also slower with the index. This run
  alternated the order of the station searches by trip and included
  on-demand loading and checksum verification. The earlier landmark
  timings came from a different run. VM load and cache state varied.

After building the index with the DC and Level 2 station snapshots,
run `python scripts/continent/check_shortcuts.py` from the repository
root. The output is `artifacts/shortcuts/checks.csv`.

The [indexed geographical workload](shortcuts/reduced/grid.json)
at `3b8de0f` also used the shortcuts for all 2,539
[road checks](shortcuts/reduced/grid-roads.csv.gz). It matched Dijkstra on
every pair. Across 10,156 EV requests there were 32,553 indexed searches.
The [published rows](shortcuts/reduced/grid.csv.gz) match all the original
winning plan metrics, repeat simulations and failure statuses. The
[comparison](shortcuts/paired.json) also tracks reference routes. At
56° N, 121° W and 64° N, 166° W, equal driving-time optima led to
different road energy estimates for all four vehicles. These changed
the costs of the normal, full and fixed-80% references by less than
€0.001. The final recommendations retained the earlier scores.

The loaded p95 was 0.547 s, compared with the earlier 0.190 s for the
same local pairs. The run shared the machine with long-distance queries
and network scans. It resumed from 5,268 completed individual road and
EV measurements after an interruption. Neither figure estimates
uncontended acceleration from the index.

We also repeated the urban, named and long-distance panels with the same
index and no changes to the charging search. All 81 road checks matched
Dijkstra, counting the two urban battery levels separately. Across 324 EV
requests, 309 were feasible in both runs and the same 15 failed. Stop
counts, distances and the three charging reference scores were unchanged.

| Indexed panel | Feasible / tested | p95 on loaded graph | Earlier p95 |
| --- | ---: | ---: | ---: |
| [Urban](shortcuts/reduced/urban.json) | 80 / 80 | 0.608 s | 0.115 s |
| [Urban at 3%](shortcuts/depleted/urban.json) | 68 / 80 | 1.040 s | 0.789 s |
| [Named trips](shortcuts/reduced/trips.json) | 138 / 140 | 2.201 s | 6.062 s |
| [Long distance](shortcuts/reduced/long.json) | 23 / 24 | 28.974 s | 147.997 s |

One winning score changed. At 3% charge on the San Francisco Sunset
trip, the ID.4 took a path with the same length and driving time and
slightly different elevation. Nominal energy rose by 0.000753 kWh and
the score rose by €0.000279. On the second seed the difference was
€0.000282. All other scores matched to six decimal places, including
the replay. The results are [paired by request](shortcuts/paired.json).
Timings include occasional index verification, and the two sets of
measurements ran under different loads. They do not measure an isolated
speedup. The slowest of the 24 indexed long trips took 55.4 seconds.

For the Leaf from San Francisco to New York, the indexed energy search
reported [no solution with 41 visits](shortcuts/ceiling41/long.csv) and
[a 42-visit minimum](shortcuts/ceiling42/long.csv). The accepted trip
matched the [full search](leaf-cases.json) to six decimals in distance,
time, money, p95 and score. With the ceiling of 42 the range check
settled 1,635,386 states, down from 72,427,973. This minimum applies
to the mapped DC sites and model defaults. A stop ceiling of 42 forces
a costly 6,754 km detour. The uncapped optimizer prefers 75 visits.

To recheck the published paths and scores with the activated environment
and both indexes built, run

```sh
index=data/processed/america/shortcuts
landmarks=data/processed/america/landmarks
out=artifacts/shortcuts
for suite in grid urban trips long
do
    python scripts/continent/benchmark.py "$suite" --shortcuts "$index" \
        --landmarks "$landmarks" --resume --output "$out/reduced"
done
python scripts/continent/benchmark.py urban --soc 0.03 --shortcuts "$index" \
    --landmarks "$landmarks" --resume --output "$out/depleted"
python scripts/continent/shortcut_trials.py --runs "$out"
for cap in 41 42
do
    python scripts/continent/benchmark.py long --ids sf-new-york --curves leaf \
        --max-stops "$cap" --shortcuts "$index" --landmarks "$landmarks" \
        --skip-road-check --resume --output "$out/ceiling$cap"
done
```

### Direct roads between charging sites

On a [new panel of 112 intercity requests](sequences/README.md),
`--station-links` improved 38 of 103 feasible plans compared with
adaptive speeds alone. Against battery-state Dijkstra it won 94 and
lost one, with eight additional feasible plans and nine failures shared
by both. The loss was 9.03%. The second search increased p95 from 14.73
to 21.87 seconds. The paired results include separate replays of the
named and earlier intercity workloads and the two remaining losses.

### Joint charge targets

On [80 additional requests](multileg/README.md) with adaptive speed and
direct station links, `--charge-step 1` improved nine scores, tied 64
within a cent and left seven failures. The same counts held on a second
simulation seed. Median improvement among wins was €0.22. Against
battery-state Dijkstra, the expanded planner won 56 comparisons, lost
two, found 15 additional plans and shared seven failures. The largest
loss was 12.17% for the Model 3 from Puebla to Guadalajara. Choosing
how much to charge cannot recover every missed stop sequence.

On the same panel, enabling Level 2 initially displaced six better DC
plans. [Preserving DC proposals](multileg/README.md#keeping-dc-candidates-when-adding-ac)
removed all six losses. Against DC alone, the revised search improved
ten scores, tied 63, added one feasible trip and left six failures.
Its intercity p95 was 38.79 seconds on a shared machine.

### Finding stations on other roads

On [96 new requests](via/README.md), adding `--via-minutes 60` improved
11 scores, tied 73 and left 12 shared failures under both seeds. P95 rose
from 12.39 to 20.44 seconds. Against battery-state Dijkstra the expanded
search won 64 and tied six, found 14 more plans and shared 12 failures.
The separate development examples include a remaining €0.94 loss on
Detroit–Louisville in the Leaf.

### Independent checks and limitations

* On the [35 named pairs](../trips.csv), the planner beat
  [battery-state Dijkstra](battery-dijkstra.json) by more than €0.01 in 57
  cases and tied within one cent in 80. The planner alone found one more
  solution and both failed twice. On the [separate pairs](../holdout/),
  it [won 60, tied 10 and lost four](holdout/battery-dijkstra.json), found
  three extra plans and shared three failures. The largest loss was 3.28%.
  Both methods use the same simulator. Station filtering, road candidates
  and charge discretization differ. The result gives no general guarantee
  of an optimal route.
* On the two urban tests at 3%, enumeration of every reachable first
  charging junction tied the planner on [67](one-stop.json) and
  [71](holdout/one-stop.json) requests. The planner won one and three
  respectively. The remaining 12 and six requests had no plan in either
  method. [Reference algorithms and recorded losses](../README.md#road-aware-ev-references)
  describe the comparison, including the earlier development runs.
* For [OSRM car routes](../osrm.csv), median absolute difference on the
  35 named trips was 0.61% in driving distance and 9.22% in driving time.
  The comparison excludes charging. The original requests were at least
  16.17 seconds apart. All benchmark replays are offline.
* [One ID.4 road trip](../../docs/calibration.md#id4-road-trip-across-the-us-and-canada)
  supplied 24 charging sessions and 21 gaps between sessions spanning
  4,136 routed km. On the second half of sessions, a power factor fitted
  on the first half cut timing MAE from 15.77 to 6.81 minutes. The
  [log comparison](id4-field.json) uses one car and inferred starting SOC.
* [Charging, energy and traffic observations](../../docs/calibration.md)
  test the simulator against published data. Default 99.9% energy forecasts
  covered only 90.2% of 92 historical held-out Michigan Leaf fragments.
  Model year, operating conditions, battery and path differed. Treat all
  confidence figures as conditional on model assumptions.
* [Scenarios](scenarios.json) exercise deadlines, stop limits and outages.
  [Sensitivity results](sensitivity.json) vary terrain, time, demand,
  charging power and risk. [Extended Leaf runs](../README.md#long-trips-in-the-36-kwh-leaf)
  include a 41-stop failure and 42-stop success from San Francisco to
  New York. The default score prefers 75 visits. Station gaps can cause
  severe detours.

## Reproduce the measurements

Follow the [build instructions](../../docs/north-america.md#build-the-network)
including speed calibration, terrain, public DC stations, audit and
landmarks. Use the same input snapshots. In particular, the AFDC feed
changes. Each workload records the SHA-256 of the station overlay. From
the repository root, run the following in a POSIX shell.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
. .venv/bin/activate
landmarks=data/processed/america/landmarks
out=artifacts/continental
python scripts/continent/check_limits.py
python scripts/continent/charger_access.py --workers 2 --output "$out"
python scripts/continent/charger_access.py --workers 2 --hvac-kw 2.2 --output "$out/heating" --resume
python scripts/continent/charger_access.py --workers 2 --ac-kw 6.6 --output "$out/ac" --resume
python scripts/continent/charger_access.py --workers 2 --ac-kw 6.6 --hvac-kw 2.2 --output "$out/ac-heating" --resume
python scripts/continent/benchmark.py grid --landmarks "$landmarks" --output "$out"
python scripts/continent/benchmark.py urban --output "$out"
python scripts/continent/benchmark.py urban --soc 0.03 --output "$out/low-soc"
python scripts/continent/benchmark.py urban --soc 0.03 --holdout --output "$out/holdout/low-soc"
python scripts/continent/benchmark.py trips --landmarks "$landmarks" --output "$out"
python scripts/continent/benchmark.py trips --landmarks "$landmarks" --holdout --output "$out/holdout"
python scripts/continent/benchmark.py long --landmarks "$landmarks" --output "$out"
for suite in trips urban
do
    python scripts/continent/ev_reference.py "$suite" --results "$out" --landmarks "$landmarks" --output "$out"
    python scripts/continent/ev_reference.py "$suite" --holdout --results "$out/holdout" --landmarks "$landmarks" --output "$out/holdout"
done
pytest -q
```

Use `--resume` on interrupted benchmark and reference runs. SQLite
checkpoints verify the inputs before reusing completed measurements.
The repository stores the largest CSV files compressed with gzip. The
[result tests](../../tests/test_results.py) also validate the checked-in
measurements without downloading the road database.

To reproduce the adaptive comparisons with the same graph and landmarks,
reuse the environment and `landmarks` variable above. The final command
checks the unrefined scores against the committed results.

```sh
speeds=artifacts/speeds
speed_trial() {
    name=$1
    suite=$2
    shift 2
    python scripts/continent/benchmark.py "$suite" --landmarks "$landmarks" \
        --adaptive-speed --resume --output "$speeds/$name" "$@"
}
speed_trial named trips
speed_trial check trips --holdout
speed_trial urban urban --soc 0.03
speed_trial check-urban urban --holdout --soc 0.03
speed_trial grid grid
speed_trial long long
python scripts/continent/speed_trials.py --runs "$speeds" --output "$speeds"
```

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Chargers from [AFDC](https://afdc.energy.gov/stations/),
[Open Charge Map](https://openchargemap.org/) under CC BY 4.0, and OSM.
[Data sources and usage limits](../../docs/north-america.md#data-and-attribution)
apply separately from the code license.
