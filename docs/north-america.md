# Plan an EV trip in North America

Use `probabling-na` for the continental planner. Both the command line and
the HTML report work offline once the data has been prepared. This is a
research tool. It cannot confirm legal access, current limits, charger
availability or a safe battery margin for a real trip.
The [continental benchmark](../benchmarks/north-america/README.md)
reports coverage, charger access, travel times and independent comparisons.

## Build the network

Use a little-endian Linux machine with a C++20 compiler, Python 3.12 or
later, [uv](https://docs.astral.sh/uv/), Git and curl. These commands start
in the repository root. The full import ran in a Linux VM with 23 GiB of
RAM. The compiler took 30 min 16 s and peaked at 7.66 GiB of resident
memory. It writes its scratch files to the **output graph directory**.
The downloader writes its temporary blocks to the specified cache directory.
Check the volume backing each path, especially if the checkout and
`/tmp` use different filesystems.

```sh
mkdir -p data/raw data/processed
df -h data/raw data/processed /tmp
```

| Files kept on disk for this build | Decimal GB |
| --- | ---: |
| North America OSM PBF | 19.61 |
| Central America OSM PBF | 0.80 |
| NOAA elevation raster | 1.59 |
| Directed graph, fitted speed and terrain copies, DC sites and audit | 7.54 |
| Optional A* landmark index | 12.53 |
| Optional Level 2 raw data and processed sites | 0.28 |
| Optional shortcut index for 14 weight tables, including Level 2 junctions | 2.54 |

The first four rows total about 29.54 GB. With all three options, the total
is about 44.89 GB. Leave extra room for the compiler's temporary files,
input observations, environment and local reports. Temporary files used
while compiling are removed before the terrain and index builds. The
19.61 GB North America file itself is 18.26 GiB. The import reads it in
passes without expanding it to XML or loading the entire extract in RAM.

```sh
# Debian packages for the compiler and input readers
sudo apt-get install -y g++ libosmium2-dev libprotozero-dev zlib1g-dev curl git
uv sync --locked --group continent
uv run --locked --group continent python scripts/continent/build.py

# Each download can resume in place. Omit an already completed command.
python3 scripts/continent/download.py north data/raw/continent \
    --assemble data/raw/north.osm.pbf --compact
python3 scripts/continent/download.py central data/raw/central \
    --assemble data/raw/central.osm.pbf --compact
artifacts/native/compile data/processed/america \
    data/raw/north.osm.pbf data/raw/central.osm.pbf

# Keep this order when rebuilding. Each step reads the preceding output.
uv run --locked --group continent python scripts/continent/limits.py data/processed/america
uv run --locked --group continent python scripts/continent/terrain.py data/processed/america
uv run --locked --group continent python scripts/continent/observations.py
uv run --locked --group continent python scripts/continent/stations.py data/processed/america
uv run --locked --group continent python scripts/continent/audit.py data/processed/america

# Optional offline map context
uv run --locked --group continent python scripts/continent/geography.py

# Optional index for longer road searches, built after fitting limits and terrain
uv run --locked --group continent python scripts/continent/landmarks.py \
    data/processed/america --workers 4
```

The downloaded files and processed graph are ignored by Git. Without
`--compact`, the downloader keeps a cache of 16 MiB blocks as well as the
assembled file. In either mode, it checks the exact byte ranges and the
publisher's MD5 before renaming the file. The pinned Geofabrik extracts
are dated 25 December 2026.

| Source | Bytes | MD5 |
| --- | ---: | --- |
| [North America](https://download.geofabrik.de/north-america/north-america-261225.osm.pbf) | 19,611,634,287 | `b90751df8ffacf653ef1b066cac576a3` |
| [Central America](https://download.geofabrik.de/central-america/central-america-261225.osm.pbf) | 798,347,793 | `791d3bc82acadc88efd7c98fd67771a4` |

If a dated download has expired, use a matching archived PBF. Another date
requires updating the URL, size and digest in
[download.py](../scripts/continent/download.py), recompiling into a fresh
directory and rerunning calibration. Arc IDs and station links belong to
one graph. Avoid mixing data between builds.

The native compiler also accepts one or more local OSM PBFs. For a smaller
regional run, supply just the Central America file, change the output
directory throughout, and pass `--graph` on queries. The speed prior pools
only the imported roads. The regional result therefore need not agree with
the continental one. The terrain step can be skipped for flat-road tests.
The fitted traffic and vehicle parameters ship with the Python package.

### Optional landmark index

The compiled road graph, fitted speed caps, station links and terrain
tables occupy about 7.54 GB together. The optional index adds 12.53 GB.
Its 64 tables took about 18½ minutes to compute with four workers on the
benchmark VM. Repeating the build reuses complete tables. Rebuild in a
fresh directory when the graph or lower-bound model changes. To activate
the index, pass `--landmarks data/processed/america/landmarks` on queries
and benchmarks. The planner skips it below 30 km straight-line distance,
where table lookups often cost more than the search work they save.

The implementation follows the directed landmark inequalities in
[Goldberg and Harrelson, *Computing the Shortest Path*](https://www.microsoft.com/en-us/research/publication/computing-the-shortest-path-a-search-meets-graph-theory/).
For each of 16 landmarks it computes distances both from and to the
landmark, for a lower bound on road minutes and a separate lower bound
on energy across the four vehicles. Arc costs are rounded down in units
of 0.00001 minute or kWh. At query time the index selects one landmark
per direction and metric. For a vertex v and target t, both
`d(L,t) − d(L,v)` and `d(v,M) − d(t,M)` bound the remaining cost below.
The maximum of these bounds and zero is valid on directed roads. The
corresponding bound from the start supplies the reverse potential.
The engine balances the two for bidirectional search. It checks that
the weighted base metrics are lower bounds on the supplied road weights.
Unusable landmark components drop out. This optimization concerns the
additive road search alone. Charger selection and probabilistic ranking
remain separate.

### Optional shortcut index

For repeated queries using the same vehicle and traffic models, prepare
shortest paths across local regions once. This option works independently
of landmarks. Build it after fitting terrain and processing the charging
sites. Include the [Level 2 data](#optional-level-2-stops) before this
step if you want to accelerate searches using those sites.

```sh
graph=data/processed/america
uv run --locked --group continent python scripts/continent/shortcuts.py \
    "$graph" --workers 3
uv run --locked --group continent probabling-na \
    --from 37.7749,-122.4194 --to 34.0522,-118.2437 --curve ioniq5 \
    --shortcuts "$graph/shortcuts" --adaptive-speed --station-links \
    --json artifacts/charging.json --html artifacts/charging.html
```

The [builder](../scripts/continent/shortcuts.py) separates the road
topology from vehicle and time costs, an idea also used by Delling,
Goldberg, Pajor and Werneck in
[*Customizable Route Planning in Road Networks*](https://doi.org/10.1287/trsc.2014.0579).
Our [implementation](../native/shortcuts.hpp) has a single reduced graph.
It repeatedly removes a junction of minimum degree up to degree 24, joining
its neighbors and retaining all charging junctions. Only this step ignores
direction. With the published DC and AC station snapshots, 715,152 vertices
remain with 21,832,932 directed entries. Each entry stores the least cost
between two retained vertices via removed vertices alone. Compute both
directions with local Dijkstra searches, retaining infinite costs for
unreachable directions. The topology takes about 93 MB and each table
about 175 MB, using double precision.

An optimal path either stays within the starting region or visits some
sequence of retained vertices. Short searches from the endpoints cover
the first case and connect to the reduced graph for the second. Run
bidirectional Dijkstra there and reconstruct the original OSM links on
the selected path. Every shortcut stands for a real directed path, and
every original path can be split at its retained vertices. This preserves
the minimum additive cost, including turn restrictions represented in the
graph. Equal-cost roads can differ, which can affect later charging choices.
The reduced graph also supports charger access searches and the minimum
number of stops under the nominal energy model. The subsequent EV ranking remains
heuristic.

The full build took 21 min 22 s with three workers and peaked at
7.28 GiB of resident memory on the benchmark VM.
Default tables cover noon driving time, a high penalty for tolls, and
three weights per vehicle (eco energy, minimum energy and generalized
cost at €0.80/min). Repeating the build reuses complete tables. Use
`--curves`, `--hour`, `--hvac-kw` and `--vot` to add specific combinations. Use a new
output directory after changing the topology, road files or the set of
retained charging junctions. The loader checks the graph file sizes and
modification times, then verifies SHA-256 digests of the topology and
each table when first used. The first request can take longer.

Unrecognized weights, per-link penalties, bounded point-to-point queries
and station searches with new unretained sites use the original graph.
Supplying `--landmarks` as well can help eligible fallback searches.
The JSON field `diagnostics.shortcut_queries` counts calls that used
the reduced graph.

## Query and inspect

```sh
# San Francisco to Los Angeles, charge as often as needed
uv run --locked --group continent probabling-na \
    --from 37.7749,-122.4194 --to 34.0522,-118.2437 \
    --curve id4 --soc 0.80 --html artifacts/california.html \
    --json artifacts/california.json

# A stop ceiling, a deadline with time zones, and the professional value of time
uv run --locked --group continent probabling-na \
    --from 43.6532,-79.3832 --to 45.5017,-73.5673 --curve model3 \
    --depart 2026-06-17T08:00:00-04:00 --arrive-by 2026-06-17T18:00:00-04:00 \
    --risk deadline --confidence 0.95 --deadline-validation 0.95 \
    --max-stops 3 --professional

# A willingness to deviate, with energy reserved on every leg
uv run --locked --group continent probabling-na \
    --from 47.6062,-122.3321 --to 45.5152,-122.6784 \
    --curve ioniq5 --risk averse --deviation-km 10 \
    --deviation-minutes 20 --deviation-euros 5
```

Select `ioniq5`, `model3`, `id4` or `leaf` with `--curve`. Each sets a
usable capacity, charging curve, consumption fit and connector. See the
[curves and calibration](calibration.md) before overriding `--plug`,
`--capacity` or `--charger-kw`. The start defaults to 80% of usable
capacity. Supply `--soc` as a fraction or `--battery` in kWh. Omit
`--max-stops` for an uncapped stop count. Zero excludes stops. The ceiling
counts planned charging visits even if a favorable energy draw might let
the vehicle skip plugging in. Charger power and expected session time are
shown per visit. A scheduled visit never requires buying energy when the
battery already exceeds the target. For a conditional session the report
shows how often plugging in was necessary and the mean duration and
purchase on those draws. Trip totals include the zero-purchase visits.

The [weather and charging model](weather.md) is enabled by default in
both `probabling-na` and Python `Trip()`. Set the mean and SD for each
weather input, for example `--temperature-c 5 --temperature-sd-c 2`,
and set the conditional charging uncertainty with
`--power-relative-sd 0.03`. Each ± in the CLI and route report means
one predictive standard deviation. Use `--legacy-model` or
`Trip(conditions=None)` to reproduce the original benchmark assumptions.
The [interactive speed study](../benchmarks/north-america/cruise/)
shows how these uncertainties affect charger choice.

The value of time defaults to €0.80/min. `--professional` sets €2/min.
All prices are user assumptions in euros. Only the exchange of money for
energy, tolls and session fees enters monetary cost. For other price,
uncertainty and deadline options run `probabling-na --help` in the
activated environment. Without a dated departure the planner uses local
noon on Wednesday 17 June 2026. `--departure-hour` changes the time of day.
Use explicit offsets with `--depart` and `--arrive-by`. Alternatively,
`--deadline` gives minutes from departure. In `--risk deadline` mode,
`--confidence` sets the required probability of arriving on time. Add
`--deadline-validation` to require an [independent simulation check](#checking-an-arrival-deadline).

For a slower candidate on high-speed roads try `--eco-kmh 80`. This
limits the eco target to 80 km/h wherever the ordinary eco policy would
go faster. Normal and steady candidates are still eligible on each leg.
The option changes the energy and driving-time tables together. It can
make a charging gap traversable at the cost of more driving time. The
stock landmark index may overestimate this new minimum energy, so these
energy searches use geographic A*. This is a sensitivity test. The model
does not check minimum speeds, safe merging or prevailing traffic.

For a cold-weather sensitivity test, add `--hvac-kw 2.2` to model a
steady 2.2 kW of cabin heating during driving. Keep it at zero (the
default) to use only the ordinary accessory assumption. The
[cabin load model](calibration.md#heating-and-cooling) is independent
of the charging acceptance factor, initial usable kWh and capacity.
All remain manual inputs. A heating load can make a slower trip consume
more energy even if the car uses less power for propulsion.

Use [`--adaptive-speed`](#choosing-speeds-on-individual-links) to explore
the trade-off between driving time and energy at finer resolution.
It works with the default speeds or with `--eco-kmh`, and keeps all of
the original proposals eligible for ranking.
Add [`--station-links`](#comparing-charging-sequences) for a wider search
over charging sequences and [`--charge-step 1`](#choosing-charge-targets-together)
to reconsider all purchases together on a 1% grid. Use
[`--via-minutes 60`](#finding-chargers-on-other-roads) to consider
chargers on other roads. Each option adds work to the request.
They can be used separately or together.

Exit code 2 signals an invalid request or that the search returned no
recommendation. JSON distinguishes `disconnected`, `range_without_charging`,
`range_unreachable`, `stop_limit`, `deadline`, `deadline_uncertain`, `search_exhausted` and
a fallback `alert`. The HTML report is
written only on success. A previous report can still exist after failure.
Road geometry connects junctions with straight lines. Distances use the
intervening OSM shape points. The report is unsuitable for turn-by-turn use.

### Optional Level 2 stops

The default search uses compatible DC sites. Where these are far apart,
try including slower public Level 2 stations. First prepare the separate
AFDC overlay. Specify the vehicle's maximum **AC input** in kW on each
request that should consider these sites.

```sh
uv run --locked --group continent python scripts/continent/stations.py \
    data/processed/america --level2
uv run --locked --group continent probabling-na \
    --from 36.1699,-115.1398 --to 40.7608,-111.8910 \
    --curve leaf --ac-kw 6.6 --html artifacts/level2.html
```

The 6.6 kW limit is an example. Check the car, cable and adapters before
choosing a value. The default AC connector is J1772 except on the Model 3,
which uses NACS AC. Override with `--ac-plug j1772` or `--ac-plug nacs-ac`.
The DC connector and `--charger-kw` are independent. Both types of stop
count against `--max-stops`. A reported outage suppresses all connectors
at the failed site. Normal station selection prefers DC if both types
map to one junction. The energy feasibility check prefers the shortest
access path.

Adding AC sites can crowd a reachable DC station out of a short list.
For charging searches with both types of stop, the planner now also
generates the DC-only proposals. It shares the initial road paths and
the results for identical plans. This costs extra search time. It can
skip the second search when the energy check has already ruled out the
larger set. Both passes respect reported outages and the remaining stop
budget. `diagnostics.dc_comparison` gives the best score from each pass,
plus the numbers of new and reused evaluations. The optional independent
deadline check applies to all distinct eligible candidates together.
Its simultaneous lower bounds can tighten when the candidate count grows.
See the [earlier combined search](../benchmarks/north-america/multileg/README.md#adding-level-2-sites)
for examples of missed DC routes.

For the same road path and search budget, the second pass can filter
the first pass's unpruned detours to DC sites. If the fastest road takes
at most an hour, the two inventories can also share the four directed
road sweeps used to evaluate a single stop. The planner ranks the DC
options separately **before** it discards slower candidates. These
results are local to the current request. It repeats searches when the
station order differs, an outage is active or the shortcut index covers
only part of the inventory. This preserves the handling of equal-cost
routes and site exclusions.

The [US Department of Energy's equipment guide](https://afdc.energy.gov/fuels/electricity-stations)
gives a Level 2 range of 2.9–19.2 kW. The importer keeps public,
in-service, unrestricted sites with a positive port count and a reported
power in that range. The snapshot contained 82,051 records. After
filtering and snapping, 74,612 distinct AFDC IDs remained, with 71,527
J1772 and 4,756 NACS AC records in the US and Canada. The optional
`stations-ac.json` has SHA-256
`7a5f190996aada100ccf56348ae62c7a235007028f065a68d952f310666f554b`.
Changes to the live feed can change results.

For AC, the pack receives the smaller of 90% of the AC input limit
(station or car) and the [modeled pack acceptance](calibration.md#charging-duration)
in kW. This approximates the taper using the same pack-side limit as DC.
For each stop, `added_kwh` is energy retained and `input_kwh` is the
purchase at the connector. The simulator applies the same public tariff
and session fee to either type. Long visits can take hours. The planner
does not check parking restrictions, opening hours or occupancy.

### Offline settings comparison

Generate one portable San Francisco to Los Angeles report with all four
vehicles, two values of time and eight settings for maximum stops.

```sh
uv run --locked --group continent python scripts/continent/demo.py \
    --landmarks data/processed/america/landmarks --resume
```

Open `artifacts/demo/compare.html` while parked. No server, map download
or browser network connection is needed to explore the generated file.
Use `--from`, `--to` and `--caps` to build a different set of examples.
`--report-only` regenerates the HTML, CSV and compressed report data from
the saved `cases.json`. Anyone with a checkout can rebuild the combined
page with `python3 scripts/preview.py`. That command needs only the Python
standard library and writes `artifacts/compare.html`.
The separate charging calculator only changes its own plug-time estimate.
Move **Acceptance** to scale the warm power curve before imposing the
station limit. The dashed curve shows warm power at the same charger.
For example, set 10–80% at 350 kW and select **ID.4 trip**. The estimate
changes from 27.7 to 44.3 minutes. The 62.6% setting comes from the
[first 12 eligible sessions on one US and Canadian trip](calibration.md#id4-road-trip-across-the-us-and-canada).
To rerun the route at that setting, pass `--curve id4 --power-factor 0.626`
to `probabling-na`. The unrounded fit is in
[id4-field.json](../benchmarks/north-america/id4-field.json).

To compare the same 64 requests using per-link speed choices, direct
roads between charging stations and joint charge targets, use a separate
output directory. With both optional indexes built, run

```sh
graph=data/processed/america
uv run --locked --group continent python scripts/continent/demo.py \
    --landmarks "$graph/landmarks" --shortcuts "$graph/shortcuts" \
    --adaptive-speed --station-links --charge-step 1 \
    --output artifacts/expanded --resume
```

The demo also accepts `--via-minutes`, `--hvac-kw`, `--eco-kmh` and `--ac-kw` with the
same meaning as on a single trip. One run applies these settings to every
vehicle. Set the AC limit only when the Level 2 overlay is available.
Resuming checks the planning settings, model, indexes and station files
against the saved run. Use a new directory when changing an input.
`--report-only` always displays the settings saved in `cases.json`.

To update the combined offline example, copy `demo.csv` and `demo.json.gz`
from each run to the corresponding directory. The standard example goes
in `benchmarks/north-america/` and the expanded example goes in
`benchmarks/north-america/expanded/`. The preview verifies the endpoints,
request settings, map and vehicle presets before combining them. Use
the **Search** selector to switch between the two runs. The difference
shown above the map compares the best route from each search, regardless
of which route is selected for inspection.

The [standard example](../benchmarks/north-america/demo.csv) and
[expanded example](../benchmarks/north-america/expanded/demo.csv) both
found feasible trips at 50 settings. The expanded run at `5ecbe73`
improved 27 best scores by more than €0.01 and tied the other 23 within
a cent. Eight settings changed their visit count. This comparison uses
the saved recommendations from two versions of the planner and includes
the optional shortcut index in the expanded run. It cannot attribute a
change to a particular feature.

The demo saves each independent plan, then ranks every saved alternative
eligible for the selected vehicle and stop ceiling. The driving time,
energy and cash distributions of a fixed itinerary stay the same when
only the value of time changes. For neutral risk the score can therefore
be recomputed exactly from mean minutes and euros. Pooling candidates
ensures that relaxing a ceiling never removes a previously available
option in this comparison. The CSV includes the original single-query
score because a standalone heuristic search can miss a good option that
a different setting discovers.

## Outages

Use repeatable `--unavailable ID` options when outages are known before
departure. For a stop missed en route, call the planner with current
coordinates as `--from`, the same destination, original trip settings and
`--incident path.json`. The JSON object contains observed battery state and
the remaining portion of the *original* plan, including the failed stop.
Here is an illustrative schema with invented measurements. Replace the ID
with one from the trip JSON.

```json
{
  "failed_site": "afdc-12345",
  "battery": 12,
  "initial_stock": 4,
  "elapsed_minutes": 132,
  "to_stop_km": 0,
  "remaining_km": 164,
  "remaining_minutes": 165,
  "remaining_euros": 36,
  "completed_stops": 1,
  "spent_km": 0,
  "spent_minutes": 0,
  "spent_euros": 0
}
```

`initial_stock` is the part of the current kWh that was in the pack at
the start. Previous purchases are already paid. The three `spent_*` values
are deviations already incurred. Provide the original offset-aware departure
when crossing time zones. Strict fallback issues an alert. Flexible fallback
requires explicit time and distance caps and optionally a cost cap. It
removes the failed station and nearby duplicate records, subtracts completed
stops, updates the clock and deadline, and checks a new plan against both
the first replacement leg and the remaining itinerary. Time and money caps
apply to expected increments. A search failure leaves the user in control.

The replacement search looks for both short and quick directed
approaches from the current position. It keeps eligible nearby sites
through the corridor's usual station pruning. The first leg uses only
the unspent distance allowance, including any extra distance to the
replacement. The planner reports the new ETA and cost and checks the
remainder against the original plan. The
[outage study](../benchmarks/north-america/outages.md) checks replacement
distances and tests the full policy on 65 simulated outages.

To replay a simulated failed
charger near Kelso, Washington, run

```sh
uv run --locked --group continent probabling-na \
    --from 46.13988,-122.90126 --to 45.5152,-122.6784 \
    --curve ioniq5 --risk averse --incident benchmarks/kelso.json \
    --deviation-km 10 --deviation-minutes 20 --deviation-euros 5 \
    --html artifacts/replacement.html
```

## Data and attribution

* Road database © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
  under the ODbL, distributed by [Geofabrik](https://download.geofabrik.de/).
  [Report a map issue](https://www.openstreetmap.org/fixthemap).
* Public DC chargers come from the US Department of Energy's
  [Alternative Fuels Data Center](https://afdc.energy.gov/stations/),
  [Open Charge Map](https://openchargemap.org/) community records
  ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) and OSM
  connector tags. The AFDC download is live and cached. Set `NLR_API_KEY`
  for a personal key, otherwise the public demo key is used. Retain the
  downloaded JSON to reproduce the exact station snapshot.
* NOAA National Centers for Environmental Information,
  [ETOPO 2022](https://doi.org/10.25921/fd45-gt74), 30 arc-second
  surface elevations, WGS84 and EGM2008. Optional background data from
  [Natural Earth](https://www.naturalearthdata.com/) are public domain.
* A compiled OSM database has separate licensing obligations from the
  application code. Review ODbL attribution and share-alike terms before
  publishing adapted databases. Keep the station and telemetry sources
  separate from the road data.

## How a request works

1. **Snap to the road network.** Find nearby junctions on a local road
   with both incoming and outgoing traffic, in a strongly connected component
   of at least 100 vertices. Use a 2 km radius for trip endpoints and 600 m
   for charging sites. Endpoint access is excluded and both distances are
   reported. A station adds a modeled approach and return at 15 km/h.
   Euclidean proximity does not prove a drivable driveway. Only one
   compatible station record is retained per junction, preferring known
   power, then higher capacity and shorter access.
2. **Generate corridors.** The compiler splits ways at junctions, retains
   parallel edges and adds routing states for supported via-node and via-way
   turn restrictions. It filters access, directional limits, conditional
   access and one-way streets. A numeric conditional speed cap always
   applies for this experiment. Ferry links, most private or local-only
   roads, some conditional restrictions and many legal details are missing.
   Bidirectional A* searches the compiled directed graph under fixed
   driving-time, energy and generalized-cost weights. Other candidates
   emphasize tail risk, congestion or avoiding tagged tolls. Distance to
   the target and distance from the source form a balanced potential.
   Straight-line distance times the minimum possible weight per km gives
   a lower bound even after downhill credits. A second run with zero
   potential supplies the Dijkstra reference.
3. **Find charging detours.** Forward and reverse multi-source Dijkstra
   searches start from junctions on each corridor. Connect a compatible
   station by directed access and re-entry paths. Begin with 12 minutes
   per direction and expand to 35 if necessary. Keep at most two sites
   per distance bucket, ranked by access time and a rough charge duration.
   The bucket spans one fifth of usable kWh expressed in km, clamped to
   0.5–12 km. This is a search heuristic. Large detours, better access
   points and entirely different corridors can be missed.
4. **Choose speed and charge jointly.** Between stops, try the modeled
   upper speed, 91% and 82%. The lower targets have a 50 km/h floor
   wherever the limit allows it. An optional `--eco-kmh` ceiling further
   limits the 82% target. All targets are bounded by the recorded
   or assumed cap and traffic can further slow progress. Each charging
   label records time, money, expected inventory, conservative inventory,
   remaining initial stock, stops and a predecessor. The first pass tries
   the minimum required kWh plus 40%, 65%, 80% and full. A fixed path also
   supports the normal-speed, 80%-target and full-recharge baselines.
   Retain labels in 5% energy bins. A positive stop cap adds a second
   pass stratified by visit count. Both passes keep at most eight labels
   per station, including low-stop and high-inventory options. Filter
   every complete proposal by the requested ceiling. There is no preset
   maximum number of stops.
   To skip impossible station pairs, sort branches by where they rejoin
   the road. Cumulative energy along the corridor increases at every
   modeled speed. For each exit, binary search for the earliest re-entry
   that a full pack could cover at any speed. Excluding access roads and
   deviation allowance from this check gives a lower bound. The full
   check on the remaining pairs includes both, along with actual starting
   charge and the selected speed.
   If the fastest road needs charging and takes up to an hour, also
   [connect sites directly](../src/probabling/continent/connections.py)
   from the origin and to the destination. Use one forward and one
   reverse Dijkstra search for each of time and energy. Search up to
   the fastest road's expected minutes plus 30, or 1.5 times its kWh
   plus the allowance for 10 km at the modeled deviation rate, subject
   to available energy. These bounds limit search work only. Try the
   three cruising policies and the minimum-energy profile on each leg.
   Screen combinations at 32 consumption quantiles, then fully simulate
   the 12 lowest estimated scores and the fastest and cheapest choices.
   This helps when returning to the original road would add a detour.
   On longer routes where the starting energy covers average demand but
   misses the requested confidence on the fastest road, check the sites
   along that road before station pruning. Compare direct fastest paths
   to and from each such site using the same speed and charge screening.
   A visit that seldom requires plugging in can be more attractive than
   an earlier high-power stop.
5. **Check off-corridor reachability.** If the preceding search has no
   admissible plan, check the whole directed graph for a feasible sequence
   of charging stops. This check is described below. An active diversion
   uses its own remaining budgets and skips this step.
6. **Simulate and refine.** Evaluate finalists and feasible reference
   policies on shared draws. On the best multi-stop sequences, compare
   purchasing now and at the next charger in 1% SOC steps using 32
   consumption quantiles. Reconsider speeds between chargers. Check
   adjacent values around the largest discretionary charge with the
   full simulator. On the leading itinerary with stops, search again
   for the fastest directed road between each pair of successive visits,
   including the first and last legs. A shortcut must fit the energy
   budget. Compare retaining the original cruising policies where
   feasible with using the fastest feasible policy on changed legs.
   Refine the resulting partial charges and score the entire trip.
   Active diversions keep their separate approach and tolerance checks.
   Keep earlier feasible candidates, including baselines.
   This construction limits regression against those baselines. It does
   not establish optimality against all possible routes.
7. **Return a frontier.** Rank by expected euros plus the value of time,
   with an extra half standard deviation of generalized cost in averse
   mode. The reported frontier uses time, money and active risk penalty.
   The best score is retained along with up to two representative
   nondominated alternatives. JSON also includes every leg's target,
   expected arrival battery, station information, confidence, elapsed
   minutes and modeled speeds. Predicted minutes include driving, modeled
   station access, queuing, connecting and charging.

### Comparing charging sequences

When the fastest road needs a charge, `--station-links` can change several
visits together. For example, an off-ramp may lead directly from a fast
charger to a second site. Returning to the original road between the two
can make both stops appear unattractive. The
[search](../src/probabling/continent/links.py) uses the fastest road to
order candidate stations and searches for direct driving paths between
them. It retains all earlier proposals.

Group the unpruned sites by cumulative eco demand along the road, in
steps of 10% of capacity divided by the confidence multiplier. Keep the
site with the shortest access and the one with the lowest estimated
access plus plug time for half a pack, capped at 30 kWh. For each
source, consider later sites within 1.5 times the nominal energy budget
along the original road. Search for direct fastest roads within their
span in minutes plus twice the current access budget. A single reverse
search finds paths from potential last stops to the destination.

Recompute energy and time on the actual roads and station approaches.
Use the same partial-charge and speed labels as for the original
corridors. Simulate finalists ending at up to eight distinct charging
sites per search pass. Refine charge targets and, when requested,
individual link speeds. The normal stop limit, energy and deadline checks
apply. A larger candidate set can tighten the simultaneous deadline check.
The JSON reports the pre-search best score, number of sites, road
searches, direct legs and additional simulations in
`diagnostics.station_links`. The search skips active diversions. Its
forward ordering and distance and time windows can miss a good route.

When there is no stop limit, the direct station search also groups
partial paths by visit count within each battery bucket. This second
pass uses the same road paths and keeps the original finalists. It can
recover a shorter list of visits that looks expensive until speed
refinement. The extra simulation count and prior best score appear in
`diagnostics.stop_counts`. This remains a bounded search. Applying a
specific cap can still change which plans survive.

### Finding chargers on other roads

A parallel road may have a fast charger but no short connection to the
original road. If the fastest road needs a charge, `--via-minutes M`
adds a separate search for stations anywhere on a competitive route.
It keeps the existing candidates, works without `--station-links` and
skips active diversions. Zero permits sites with no extra nominal drive.

Let T be the nominal fastest drive from origin to destination. A forward
and a reverse road search find the time a from origin to each compatible
charging junction and b from that junction to the destination. Both
respect direction and use the same static road weights as T. Let h be
the one-way driveway time in minutes. A station qualifies when

~~~text
a + b + 2h − T ≤ M
~~~

For example, a 1.2-minute detour on the road and two 0.4-minute driveway
traversals fit a two-minute allowance. Queue, plug and charging times
enter scoring separately. This limit applies to a single candidate
station in isolation. It places no limit on the combined detour of a
multi-stop plan and never changes the user's outage tolerances.

Order qualifying stations by (T + a − b) / 2, clipped to [0, T]. This
splits the detour evenly between the two directions. Interpolate the eco
energy along the fastest road at this position, group sites by projected
energy and keep the two rankings used by `--station-links`. Add the two
sites per interval with the lowest detour plus plug time for a reference
session. Start at 10% and add half the usable pack or 30 kWh, whichever
is smaller. Integrating the curve under the actual power limits avoids
giving a 350 kW charger a speed advantage over a 50 kW charger for a
Leaf that accepts at most 46 kW. Keeping a second location can shorten
the following leg and avoid slow charging near full.

The same 1.5× energy window limits which pairs are considered. For a batch of
later sites, search directed paths up to the largest projected time
difference plus M. Score the actual roads and recompute battery demand
including the driveways. Optional speed and charge refinements also
apply to these new sequences. Reuse the road searches to run the original
selection separately with its original time windows. Retain the finalists
from both rounds, since the bounded label search can prune a good plan
as it encounters more sites. Projection and pruning are heuristics.
The best multi-stop route can still be missed.

`diagnostics.via` reports eligible and retained sites, road searches,
feasible direct legs, additional simulations and the best score before
this pass. When the curve ranking adds sites, `initial_sites` and
`initial_score` give the earlier site count and best score before adding
the extra locations. The [96-request comparison](../benchmarks/north-america/via/README.md)
reports the added search cost, changes in charging visits and cases where
a reference algorithm found a better plan.

### Choosing speeds on individual links

The optional `--adaptive-speed` pass starts with every distinct direct
road path and the leading charging itineraries. Each leg retains its
road links, stops and access paths. For each link, compute the time and
energy of all three cruise choices. Begin at the least-energy choice,
breaking ties in favor of less driving time. Discard dominated choices.
The middle speed provides a distinct supported trade-off only if it lies
below the line connecting the two extreme points.

Sort the remaining speed increases by minutes saved per additional kWh.
For a fixed price λ in minutes per kWh, taking all increases with a ratio
above λ minimizes the sum of base minutes plus λ times kWh. Each link
can contribute up to two increases in decreasing ratio order. The
[implementation](../src/probabling/continent/pace.py) scans the prefixes
of this order. Tests compare these weighted sums to exhaustive enumeration
of all three speeds on five links. This is a fixed-road application of
the weighted-sum relaxation in [Handler and Zang](https://doi.org/10.1002/net.3230100403).
It can miss discrete choices that are useful at a particular battery limit.

One proposal maximizes the time saved among prefixes within the planned
charge. A second compares buying just enough energy for each prefix,
including taper, the station power cap, fees and mean arrival inventory.
Both allow for driveway energy and the distance reserved for a diversion.
For multiple visits, also try shifting the purchases between chargers.
Simulate each new plan from the beginning with the same draws as the
originals. The deadline confirmation, if enabled, happens after this pass.
Including more candidates can make its simultaneous bound stricter.

The JSON retains a modeled target for each link. The HTML marks a leg
as adaptive when its target sequence differs from all uniform policies.
Under **Driving legs**, select a single leg or the whole route to see
where slower cruising changed demand. Each leg's `speed_effect` compares
its selected speeds against normal targets on the **same road links**.
It reports the distance with lower targets, how much of that distance
uses an inferred limit, additional base driving minutes and nominal
kWh saved. A negative saving means extra consumption. The comparison
excludes station driveways, charging time and traffic changes from
arriving at a different hour. The normal targets could exhaust the
battery before the next stop. To compare feasible plans, use total
journey times, costs and charging sessions instead.

The calculation ignores the energy and comfort costs of switching speeds.
These targets are for comparing plans and should never guide driving.

### Choosing charge targets together

Buying more at a fast charger can reduce the time spent at several slower
stations later. Use `--charge-step N` to try joint charging decisions in
addition to the original proposals. An integer from 1 to 100 sets the
spacing, in percentage points of usable capacity. Smaller steps give more
options. A larger purchase may still cost time near the top of a charging
curve, even at a high-power station.

The [dynamic program](../src/probabling/continent/charge_grid.py) takes
leading itineraries with stops. For each one it fixes the roads and
order of visits. One layer per leg holds the possible departure targets
and speeds. The first leg starts with the actual battery. Subsequent
layers include full capacity, the specified grid, the original target
and the exact minimum required for each speed, subject to range. On the
last leg, buying more than the minimum cannot reduce any future purchase.
The speed menu includes the original speeds and each uniform policy.

For one transition let `x` be the previous target, `e` the nominal energy
on the preceding leg including driveways, and `y` the next target. Use
32 equally weighted consumption factors `z` at the midpoints of equal
probability intervals below the requested reach quantile. At each visit
the estimated arrival is `a = max(0, x − e z)`. The cumulative cost
`F(b)` combines the connector price for putting `b` kWh into the pack
and the time value of charging from empty to `b` on that curve.

~~~text
session cost = max(0, F(y) − F(a))
             + I(y − a > 10⁻⁸ kWh) × (session fee + VOT × (setup + mean queue))
~~~

The plug-in indicator is one when the purchase exceeds 10⁻⁸ kWh and
zero otherwise. Prefix sums over sorted arrival inventories give the
average cost for each pair of targets. For each new state retain the
cheapest predecessor including this average and the road cost at the
departure hour. Trace back from the cheapest terminal state. The
[tests](../tests/test_charge_grid.py) compare the transitions to direct
integration for each vehicle and the full recurrence to enumeration.

This solves a **finite approximation**. It treats initial energy as
already paid, holds the traffic hour fixed and can overprice a session
by ignoring surplus carried from an earlier stop. In the actual
simulation the pack retains that surplus. The simulator prices initial
energy consumed, advances the clock, draws queues, applies risk and
checks the constraints again. It ranks the new plans alongside all
the original options. When selected, the independent deadline check
covers the expanded set. The JSON field `diagnostics.charge_grid`
reports the original score, seed itineraries and extra evaluations.

### What a failed energy search means

The following guarantees apply to the **nominal additive search**.
Its preliminary energy weights omit the weather correction. The current
planner evaluates each complete proposal with correlated conditions and
random session power. The preliminary search may miss an itinerary that
would work with favorable winds, or find one that fails the joint check.
With weather enabled the planner reports `search_exhausted` when no
plan is found after this search. The nominal result and stop count remain
in `diagnostics.range_search`. The specific `range_unreachable` and
`stop_limit` conclusions below apply to the legacy model.

The [range search](../native/range.hpp) asks whether the vehicle can
reach the destination under the stop and energy constraints. The
algorithm uses the following properties of this particular model.

* Divide usable capacity by the energy multiplier at the requested
  quantile, then subtract nominal consumption for the allowed deviation.
  The remaining nominal kWh can cover a leg from a full pack. The first
  leg starts with a debit of `(capacity − initial kWh) / multiplier`.
  A charger at the exact origin needs no driving energy to reach.
* Select the least energy-intensive of the three speeds on each arc.
  Reducing speed sometimes increases accessory consumption per km.
  Uphill work is independent of the speed choice, and the bounded
  downhill credit preserves the ordering of flat energy costs.
* The charger with the shortest approach at a junction is sufficient
  for testing reachability. Include approach energy on arrival and again
  on departure. All included chargers have positive power and can fill
  the pack. A fuller battery cannot reduce the distance attainable.

Expand an energy-weighted Dijkstra search from the start up to the leg
budget. Each reachable charger becomes a source for the next sweep with
its outbound access cost. Alternate forward and reverse sweeps, following
incoming roads on the destination side. Stop when the two costs at the
same junction fit in a single leg budget. The sum of the two sides' sweep
depths counts charging stops. At each depth a lower energy cost from an
earlier depth dominates a higher one, so only improvements need to be
expanded. Each charger needs to be activated at most once per side.

The first successful depth gives a minimum-stop path for these modeled
roads, compatible sites, speed choices and the shared energy multiplier.
The [planner](../src/probabling/continent/feasibility.py) keeps this
minimum-stop path. It can involve long stretches on slow streets and
repeated charges to nearly 100%. The planner also tries the quickest
roads between stops. On a leg where those roads exceed the available
energy or require at least 80% charge, it samples four additional weights
`kWh + λ × minutes` with λ of 0.1, 0.03, 0.008 and 0.002 kWh/min.
This use of weighted sums is motivated by the constrained path relaxation
of [Handler and Zang (1980)](https://doi.org/10.1002/net.3230100403).
Sampling a few weights can miss feasible paths. The original feasible
sequence remains available throughout.

For each leg the search checks every allowed speed policy and estimates
the cost of charging to the required target. If the stop limit permits,
it then searches for extra chargers along the resulting path and tries
faster roads between the new stops. At most two such passes are used.
The complete simulator evaluates the candidates, including the actual
distribution of arrival energy and the deadline. The minimum-stop
property applies to the first successful energy search alone. The final
ranking may favor additional visits to avoid time spent in a slow taper.

`range_unreachable` means that one side exhausted all reachable charging
sites. `stop_limit` means that the configured number of stops was reached
before a solution. Incomplete station or road data can produce either
outcome in a region where a trip is possible in real life. An unavailable
charger, a disconnected ferry crossing and an unmodeled connector adapter
can all affect the result. The tests independently construct a graph of
every energy-feasible leg between charging sites on small directed networks
and compare the minimum number of stops with NetworkX.

### Probability model

[Road demand and charging power](weather.md) are random even with
fixed roads, speeds and station choices. The simulator samples weather,
surface effects, traffic, queues and charging curves on 4,096 shared
scenarios by default. Local temperature affects both air density and
battery acceptance. Set the mean road load with `--consumption-factor`
and scale the thermal response with `--power-factor`.

Within each scenario, one independent mean-one lognormal consumption
multiplier with log SD 0.08 (`--energy-sigma`) acts on all legs. The
planner integrates this multiplier analytically, accounting for surplus
carried between stops. It averages the resulting probabilities over the
weather field. The default `--reach 0.999` checks the **joint** event
of covering every leg and its [diversion allowance](resupply.md).
No fixed battery reserve is added. Energy reach assumes functioning
compatible stations and excludes queues and outages. The planner reports
conditional reach by leg and numerical Monte Carlo SE for the trip.

The road search still uses nominal proposal weights. For each variable
charge proposal, solve for a common margin in SD units to raise targets
when needed. Evaluate the entire itinerary again with surplus retained.
Travel times and monetary costs are conditional on physically completing
the trip. To estimate arrival by a deadline, weight a timely draw in each
weather state by its physical completion probability. Default deadline
and energy gates use point estimates that can change across random
seeds near the threshold. Increasing the sample count reduces sampling
noise. It cannot remove model error.

Traffic delays use the historical hourly prior with assumed scaling by road
class. The hour is recomputed at roughly ten-minute blocks, after stops and
at each locally observed arc. Region draws share a Gaussian component and
repeat within 0.2° cells. Queue draws are exponential with a user-supplied
mean. These assumptions can underestimate extreme congestion. A source
speed limit is a ceiling for simulation. Lack of a source cap is explicitly
flagged. Do not treat modeled speeds as instructions to drive at that speed.

### Checking an arrival deadline

For `--risk deadline --confidence 0.95 --deadline-validation 0.95`, the first
0.95 is the required arrival probability. The second controls uncertainty
from estimating that probability with a finite simulation. Once the search
and refinement finish, freeze the **m** distinct candidates that met all
constraints. Simulate each again on a new set of `--samples` draws for
consumption, regional congestion and queues. All candidates share the new
scenarios. The original seed reproduces both sets of draws.

For a validation level L, take α = (1 − L) / m. With weather enabled,
retain a timely draw as a hit only when a fresh independent uniform draw
falls below that weather state's completion probability. This counts
joint successes exactly once. With k hits in n draws, take the lower α
quantile of Beta(k, n − k + 1), or zero if k is zero. In legacy mode
the hit count is conditional on completion and the resulting bound is
multiplied by the analytical probability of completion. A zero-length trip with
no stops has known on-time probability one. The one-sided
[Clopper–Pearson interval](https://doi.org/10.1093/biomet/26.4.404)
and Bonferroni correction give at least L simultaneous coverage under the
simulator, even with shared scenarios. Rank the original scores only among
plans whose lower bound clears the requested probability.

The CLI, JSON and route report show the independent estimate and lower
bound. If none pass, the status is `deadline_uncertain`. A diversion then
issues an alert. If no proposal passed the original point estimate, the
usual `deadline` failure still applies. These bounds cover sampling error
within one request. They cannot correct traffic model error, missing
chargers or repeated selection across requests.

For a [worked example](../benchmarks/north-america/scenarios.json),
use `--legacy-model` with the Toronto–Montréal settings above and replace `--arrive-by` with
`--deadline 409`. With 256 draws, the top plan estimated 96.00% on time.
The best of four lower bounds was 91.34%, so no plan passed. With 4,096
draws, the leading plan estimated 95.29%. Its independent estimate was
96.22% with a 95.59% lower bound. Both eligible plans passed. The budget
was chosen near the simulated p95 to illustrate a borderline decision.
These are repeatable examples with the same base seed, not field trials.

### Opt-in local observations

[DeviceHistogram](../src/probabling/continent/aggregates.py) accepts
map-matched arc IDs, dates, local hours and time/free-flow ratios only
after explicit opt-in. It stores counts by week, hour, arc and delay bin.
It suppresses rows with fewer than five observations on export and clears
counts on opt-out. Pass an export with `--aggregates file.json` and an
optional `--as-of YYYY-MM-DD`. The loader checks graph keys and decays
evidence with a 28-day half-life. Stale data starts at 56 days. Unobserved
roads use the historical prior. Results report sample counts, observed
distance fraction and stale coverage. Count suppression alone cannot
guarantee anonymity. The prototype has no probe upload service.
