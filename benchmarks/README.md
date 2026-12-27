# Reference journeys

See the [North America results](north-america/README.md) for all road
and charger checks, geographical coverage, sample counts, latencies and
commands to repeat the experiments. This page describes the individual
comparisons and their limitations.

`trips.csv` fixes the endpoints (WGS84 latitude and longitude) for the car
and EV comparisons. IDs are join keys. These are selected examples across
countries, distances, borders and islands. They do not form a random sample
of driver behavior.

`osrm.csv` records the first route's distance, duration and endpoint snap
distances from [OSRM](https://project-osrm.org/) on
[FOSSGIS's routing service](https://routing.openstreetmap.de/). For each pair
the request used this pattern, with coordinates in longitude, latitude order.

```text
https://routing.openstreetmap.de/routed-car/route/v1/driving/{x1},{y1};{x2},{y2}?overview=false&steps=false
```

All 35 requests on 2026-12-26 returned `Ok`. Starts were at least 16.17 s
apart, with one connection at a time. Tests reuse this snapshot offline.
The public service and its underlying road extract can change. OSRM uses its
car profile and optimizes routability. Compare with driving alone. A route
estimate cannot validate real traffic, charging or the probability of arriving
on time. The EV planner does not use this sample for fitting.

Road data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under the Open Database License (ODbL).
[Report a map issue](https://www.openstreetmap.org/fixthemap).

## Charging measurements

`argonne.csv` transcribes selected numerical observations from P. D. Vartak
and S. Thurston, [EV Profile Capture 2025, Next-Gen Profiles Project Report](https://www.osti.gov/servlets/purl/3012171),
ANL/TAPS-25/5, [DOI 10.2172/3012171](https://doi.org/10.2172/3012171).
The source PDF used here has SHA-256
`03088d1e276792c5aaa31c004b610d41294486ebca42e43df08aa0cac4898859`.

Table 8 (p. 29) supplies all 18 light-duty rows for nominal, preconditioned
10–100% charging. It gives peak bands and approximate mean power. The
appendix supplies DC energy, reported time and approximate peak power for
the 12 light-duty records with an explicit 10–80% column and distinct data.
The first window is missing or ambiguously labelled for EV6, EV7, EV8,
EV19 and EV23. The EV11 appendix values repeat EV3 and conflict with Table 8.
These six records have empty appendix fields. Where the appendix and Table 8
disagree on peak power (for example EV16), the 10–80% comparison uses the
appendix value from the same row. Temperature comparisons use all seven of
the 12 that also give a cold soak result. Table 4 specifies 23 °C nominal
and −7 °C cold, with 2 °C tolerance and at least four hours for soaking.

Run `uv run --group continent python scripts/continent/laboratory.py` to
regenerate `laboratory.json`. The fleet is anonymous. A test of the median
ratio of average to peak DC power is possible without guessing identities.
Model-specific forecasts cannot be verified from these anonymized rows.

## Exhaustive charging comparisons

`enumeration.json` contains 20 development cases on a three-link motorway
with two candidate charging sites. The station order, road distance,
charging power, risk mode, value of time and stop ceiling vary. The tests
include a faster charger before a slower one, the reverse order, a low
value of time, stopping once, and a binding stop ceiling. The 32 cases in
`holdout.json` use a separate generator seeded with 20261227, frozen before
examining the results. It also varies queue time, power derating, prices,
session fees and departure hour.

The reference tries every subset of sites within the user cap, every
combination of leg speeds, 5% SOC increments from 5% to 100%, and the
exact minimum target for the following leg. Candidates that cannot cover a
leg with the scheduled departure target are discarded. The reference and
planner use the same simulator with 1,024 common draws. This isolates the
search decision on a single corridor. It does not check the stochastic
model or prove that the correct road corridor was chosen.

| Measure | Development | Independent |
| --- | ---: | ---: |
| Requests | 20 | 32 |
| Feasible combinations enumerated | 28,582 | 81,322 |
| Requests with a feasible choice | 16 | 29 |
| Missed feasible requests | 0 | 0 |
| Equal or lower score within 0.01% | 16 | 25 |
| Signed score gap, median | 0.00% | 0.00% |
| Signed score gap, p95 | 0.00% | 0.60% |
| Largest gap | 0.00% | 1.36% |

Gap is `100 × (chosen score / reference score − 1)` on jointly feasible
requests. The planner can have a negative gap because its refinement tries
1% steps. Four independent cases had a higher score. The largest difference
was for the ID.4 in `random-3`. Reproduce the two files after building the
native compiler and query engine. Neither command needs a continental map
or network service.

```sh
uv run --locked --group continent python scripts/continent/enumerate_plans.py --dense
uv run --locked --group continent python scripts/continent/enumerate_plans.py \
    --dense --holdout --output benchmarks/holdout.json
```

## Directed road search

[landmarks.csv](north-america/landmarks.csv) compares three searches on
the same in-memory graph. For every endpoint pair in the urban, named
and long suites, run one rotating vehicle preset across six static
weights. They cover time, energy, generalized cost, a tail-delay proxy,
a heavy toll penalty and one artificial one-minute origin-arc penalty.
Each row records the order of the three runs, a common path weight,
settled vertices and elapsed milliseconds. Order rotates both by weight
and trip. The script rechecks the arc sequence and cost and aborts on a
difference from bidirectional Dijkstra. Road cost equality allows different
paths of the same weight.

All 366 comparisons passed. The index was forced on even for nearby
points to measure its cost. These medians and totals are for road search
alone, with concurrent workloads on the same VM.

| Workload | Weights | Indexed median ms | Geographic A* median ms | Dijkstra median ms | Indexed total s | Geographic A* total s | Dijkstra total s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Urban | 120 | 8.79 | 3.65 | 3.19 | 1.93 | 0.63 | 0.57 |
| Named | 210 | 24.62 | 24.02 | 27.10 | 12.78 | 37.48 | 32.76 |
| Long | 36 | 634.79 | 2,955.81 | 2,740.46 | 224.41 | 711.07 | 571.27 |

Indexed A* settled 82,560,378 vertices across the three suites, geographic
A* settled 270,172,247 and Dijkstra settled 410,461,077. Table access has
a cost. On the 120 urban comparisons, the index was faster than geographic
A* only 21 times. On the 36 long-distance comparisons it was faster 34
times. See the [index setup](../docs/north-america.md#optional-landmark-index).
After building the tables, reproduce the measurements with

```sh
uv run --locked --group continent python scripts/continent/check_index.py \
    --out artifacts/landmarks.csv
```

## Sensitivity to modeling assumptions

[sensitivity.csv.gz](north-america/sensitivity.csv.gz) records 840
planner runs. The 35 named trips and four vehicles are the same in
each of six conditions, including the default. The
[summary](north-america/sensitivity.json) pairs rows by trip and vehicle.
The medians below use only trips that succeeded in both conditions.
The last column further restricts the comparison to those that included
a charging visit under the default. A positive change means more time.

| Condition | Feasible of 140 | With charging | Changed stop count | Median kWh change | Median minutes added on default charging trips |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default | 138 | 39 | 0 | 0% | 0 |
| Flat terrain | 138 | 36 | 5 | −6.31% | −2.30 |
| 62% charge acceptance | 138 | 39 | 7 | 0% | +7.64 |
| 17:00 departure | 138 | 39 | 4 | 0% | +3.03 |
| Risk averse | 138 | 39 | 1 | 0% | 0 |
| 20% higher demand and log SD of 0.12 | 134 | 53 | 40 | +20% | +20.07 |

The reduced-power case is a sensitivity test motivated by the
[Argonne cold-soak results](../docs/calibration.md). It omits heating,
extra driving demand, dynamic pack temperature and preconditioning.
Moving the start from local noon to 17:00 added a median 7.11 minutes
of expected time across all 138 paired successes. This reflects the old
California prior. It does not measure actual rush-hour delays in these
cities. Four extra Leaf journeys lost feasibility under higher demand.
The time medians exclude those failures. Combining higher mean demand
and dispersion tests their joint effect only.

After [building the graph and optional index](../docs/north-america.md),
run the experiment with

```sh
uv run --locked --group continent python scripts/continent/sensitivity.py \
    --landmarks data/processed/america/landmarks --resume
```

By default this writes per-run checkpoints, CSV files and summaries to
`artifacts/sensitivity`. Use `--collect-only` to repeat just the paired
analysis after all six runs finish.

## Road-aware EV references

[ev_reference.py](../scripts/continent/ev_reference.py) makes charging
decisions independently of the planner. The references share the road
engine, compatible station records, vehicle model and final simulator.
Neither uses a planner itinerary or candidate list. Each completed plan
goes through the same stochastic evaluation with 4,096 draws, €0.80/min
and the 99.9% energy threshold. The signed percentage gap is
`100 × (planner score / reference score − 1)`. The comparison counts a
difference of at most €0.01 in expected generalized cost as a tie. Missing
plans are reported separately.

### Battery-state Dijkstra

Use the 35 [named pairs](trips.csv) and 80% initial charge. Place evenly
spaced sample points on the fastest road at the nearest path vertices.
Divide road length in km by 35 and round up, then clamp the number of
intervals to 2–12. At each sample, take the two nearest compatible
junctions within 25 km by local equirectangular distance. Connect the
origin, these sites and the destination with directed fastest roads,
independently of the original path. Test each road at all three speeds.

Dijkstra's states are pairs of junction and departure battery percentage.
Round the starting inventory down and the requested quantile of each leg's
energy demand up to whole percentage points. At a stop, pay the session
overhead and buy the first percentage point. Further 1% transitions pay
only marginal plug time and energy cost. Use the actual tapered curve and
station cap. At the destination no charge is required. The search uses
a static departure-hour travel estimate, a mean queue, tolls and the
public charging bill. Starting electricity is sunk during this search.

This is exact for this finite graph and static surrogate. The common
simulator then recalculates conditional purchases, time-dependent delays
and the initial energy consumed. These two objectives differ. The
discretization and station filter also make it possible to miss a
feasible trip. Tests check the incremental search against NetworkX
graphs with explicit transitions to every permitted charge target.

The fixed-route charging decisions in [Huber and Bogenberger](https://doi.org/10.3141/2497-05)
and the review of discrete charging and bicriteria algorithms in
[Baum et al., pp. 2–3](https://arxiv.org/abs/1910.09812) motivate this
reference. It is our restricted benchmark. We do not reproduce the
papers' implementations or their performance claims.

### All reachable first stops

Use the 20 [urban pairs](urban.csv) and 3% initial charge. Find every
reachable compatible charging junction by an energy-weighted Dijkstra
search. Include the driveway energy when deciding whether it can be
reached. Enumerate driving directly and stopping once at each such
junction. For each leg, take the fastest and least-energy road paths and
independently try each cruising policy plus the arc-wise energy minimum.
The final charging target covers the remaining leg at the required
confidence. The simulator preserves excess battery on arrival. Choose
the lowest feasible simulated score. This enumeration is exhaustive over
those options only. It cannot certify the best possible route.

### Initial measurements

The [initial results](north-america/initial/) correspond to commit
`f444ab5`. On the 140 named requests, the two searches found 137 common
solutions. The planner scored lower on 55, tied 79 and scored higher on
three. The planner alone found one additional solution and neither found
two. The largest positive gap was 1.76%.

On the 80 low-battery urban requests, both methods succeeded 68 times.
Checking every reachable first stop scored better on **40** requests.
The planner scored better once and 27 tied. Its largest positive gap was
26.92%. This exposed the cost of returning to a preselected road after
charging. These workloads are development data for any later search changes.

### After connecting stations directly

The planner now tests departures toward the destination without forcing
a return to the original road. It also checks for shortcuts between
successive stops. All finalists still use the same simulator and energy
constraints. The original cases informed these changes. The additional
[40 pairs](holdout/README.md) were frozen before the change.

| Workload and independent reference | Lower score | Tied | Higher score | Planner alone | Reference alone | Neither |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Named trips, battery-state Dijkstra](north-america/battery-dijkstra.json) | 57 | 80 | 0 | 1 | 0 | 2 |
| [Held-out intercity, battery-state Dijkstra](north-america/holdout/battery-dijkstra.json) | 60 | 10 | 4 | 3 | 0 | 3 |
| [Urban at 3%, all first stops](north-america/one-stop.json) | 1 | 67 | 0 | 0 | 0 | 12 |
| [Held-out urban at 3%, all first stops](north-america/holdout/one-stop.json) | 3 | 71 | 0 | 0 | 0 | 6 |

The planner's gap on the 74 common intercity holdout solutions had
median −0.45%, p95 +0.14% and maximum +3.28%. No holdout request was
used to adjust the station search. A comparison with a finite reference
cannot establish optimality on the full road graph. The first-stop
comparison also permits the planner to win with a multi-stop plan.

## More charging sites and a slower cruise target

The [optional Level 2 overlay](../docs/north-america.md#optional-level-2-stops)
adds public AC sites where the source reports power. For these experiments
the onboard input was limited to 6.6 kW. An alternative experiment limits
the eco candidate to 80 km/h on faster roads. The normal and steady modes
stay available. Each intervention changes the search, which can retain
different roads and charging visits. Differences compare the winning
generalized cost to the same trip using the default profile, within €0.01.

| Leaf on the 35 named trips | Feasible | With AC visits | Lower | Tied | Higher | Newly feasible |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Allow AC](north-america/options/leaf-ac.csv) | 34 | 4 | 3 | 30 | 0 | 1 |
| [Lower eco target](north-america/options/leaf-eco.csv) | 33 | 0 | 4 | 24 | 5 | 0 |
| [Both](north-america/options/leaf-both.csv) | 34 | 3 | 5 | 24 | 4 | 1 |

The additional AC sites made Anchorage–Seward feasible in both trials
that allowed them. On Dallas–Houston the baseline's 682 minutes and
€36.75 cash became 456 minutes and €32.15 with both changes. Expected
generalized cost fell from €582.01 to €396.98. This includes a change of
road path and an extra charging visit. Lowering the eco target alone raised
the score on five other requests. It replaces the existing eco profile
and is not a universally better setting.

After preparing the optional AC data and landmark index, run these
commands from the project root.

```sh
run_leaf_trial() {
    trial=$1
    shift
    uv run --locked --group continent python scripts/continent/benchmark.py trips \
        --landmarks data/processed/america/landmarks --curves leaf \
        --skip-road-check --output "artifacts/options/$trial" "$@"
}
run_leaf_trial ac --ac-kw 6.6
run_leaf_trial eco --eco-kmh 80
run_leaf_trial both --ac-kw 6.6 --eco-kmh 80
```

Each output directory contains the benchmark's `trips.csv` and
`trips.json`. The checked-in files use the corresponding `leaf-*` names
to keep the variants distinct. The summaries include the checksums of the
station overlays used for each run.

### Starting urban trips at 3%

Each row below represents all four vehicles on 20 directed pairs. The
DC-only comparison is the same workload used for the independent
one-stop enumeration. Enabling Level 2 permits additional multi-stop
candidates, with the same power curves and energy confidence.

| Urban set | Feasible DC only | Feasible with AC enabled | Plans visiting AC | Lower score | Tied | Higher score | New solutions | p95 with AC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Original](north-america/options/urban-ac.csv) | 68 | 70 | 7 | 5 | 63 | 0 | 2 | 1.262 s |
| [Held out](north-america/options/holdout-urban-ac.csv) | 74 | 78 | 14 | 10 | 64 | 0 | 4 | 1.520 s |

A visit counts even when the policy would rarely need to plug in. For
example, checking the remaining charge at a site may be worthwhile when
most energy draws allow the trip to finish without making a purchase.
The original set gained two San Juan–Carolina plans. The four further
solutions in the holdout were Leaf trips originating in Albuquerque,
Charlotte, Houston and Tijuana. The AC record used by a cross-border
route may lie in another country.

The timings include unsuccessful queries and exclude startup and map
exports. Before batching station access and path summaries, the original
set took 7.879 s at p95. Different VM loads make these timings indicative.
The 80 recorded rows agreed on every field except elapsed time. Reproduce
both measurements on the current solver using

```sh
uv run --locked --group continent python scripts/continent/benchmark.py urban \
    --soc 0.03 --ac-kw 6.6 --output artifacts/options/urban-ac
uv run --locked --group continent python scripts/continent/benchmark.py urban \
    --holdout --soc 0.03 --ac-kw 6.6 --output artifacts/options/holdout-urban-ac
```

### Sharing the DC and Level 2 searches

The [paired timing run](north-america/options/inventory.json) at
`dba99ec` keeps both inventories' proposals in both methods. Only reuse
of station paths changes. On a loaded graph, run each of the 160 depleted
urban requests twice per method, alternating the first method and
reversing the order on repetition. No other routing or browser workload
ran during timing. Each panel includes 160 measurements per method.

| Urban panel | Separate p95 | Shared p95 | Separate directed sweeps | Shared directed sweeps |
| --- | ---: | ---: | ---: | ---: |
| Original | 906 ms | 669 ms | 1,772 | 990 |
| Held out | 1,629 ms | 1,257 ms | 2,488 | 1,298 |

Every alternative, including the road path, had the same JSON hash for
both methods and repetitions. The [observations](north-america/options/inventory.csv)
include failed requests and count bounded return paths separately.
Scores and outcomes matched the earlier urban AC results. In the
[standard 80% charge rerun](north-america/options/standard/urban.json)
immediately afterwards, p95 was 216 ms and all 80 outcomes and 20 road
comparisons matched the earlier run except for timing. These measurements
exclude geometry serialization, HTML, and the startup cost of loading
the graph and station indexes. The original and repeated tests used
the same virtual machine under different loads.

On the 80 intercity requests from the
[mixed multileg experiment](north-america/multileg/README.md#keeping-dc-candidates-when-adding-ac),
[sharing](north-america/multileg/shared/multileg.json) reduced indexed queries from 4,338 to 4,128. All other fields
except timings matched. Under concurrent workloads, p95 rose from 38.79
to 39.38 seconds. The urban timings do not generalize to long trips.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
uv run --locked --group continent python scripts/continent/inventory_trials.py
uv run --locked --group continent python scripts/continent/benchmark.py urban \
    --output artifacts/final-urban
```

### Long trips in the 36 kWh Leaf

[Ten extended cases](north-america/leaf-cases.json) test the effect of
station coverage and speed on a small pack. Start at 80% with the default
99.9% modeled energy threshold, €0.80/min and no deviation allowance.
“AC” adds J1772 at up to 6.6 kW. “Eco” caps one of the speed choices at
80 km/h. The other speed choices remain available. Charging visits count
even if a favorable energy draw lets the driver skip plugging in.

| Route and settings | Route km | Visits | AC visits | Driving min | Break min | Score € |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Las Vegas–Salt Lake City, DC | 3,122 | 36 | 0 | 2,557 | 1,232 | 3,372.66 |
| With AC | 779 | 9 | 4 | 704 | 616 | 1,141.59 |
| With eco | 2,590 | 23 | 0 | 2,636 | 1,342 | 3,430.85 |
| With both | 688 | 7 | 2 | 540 | 329 | 764.26 |
| San Francisco–New York, DC | 6,853 | 75 | 0 | 6,545 | 2,941 | 8,306.73 |
| With AC | 5,428 | 70 | 22 | 5,275 | 3,516 | 7,618.45 |
| With eco | 6,306 | 73 | 0 | 5,652 | 2,655 | 7,331.12 |
| With both | 5,288 | 66 | 15 | 4,759 | 2,898 | 6,693.58 |
| DC with at most 42 visits | 6,754 | 42 | 0 | 8,018 | 5,063 | 11,076.76 |
| DC with at most 41 visits | — | — | — | — | — | — |

The two driving-only reference distances are 676 and 4,677 km. The
CHAdeMO-only model made an extreme detour through areas with compatible
charging. This is a reason to check for missing station data, access and
connector options before considering a trip. A driver could also encounter
unavailable stations that this model assumes are working. Even the shortest
rows omit sleep, meal breaks, charging outages and changing battery temperature.

The coast-to-coast energy search found a minimum of 42 visits with the
original DC and speed settings, and failed at a ceiling of 41. Additional
visits can avoid charging deep into the taper. With AC and the eco change,
the minimum fell to 31 and the cost search selected 66. The algorithm
optimizes the score subject to the ceiling. Forcing the minimum number of
visits can increase the total duration.

Reproduce the ten cases after the [graph, landmark and Level 2 builds](../docs/north-america.md).
The run took about 25 minutes on the development VM. Open
`artifacts/extended-leaf/vegas-both.html` to inspect the seven visits.

```sh
uv run --locked --group continent python scripts/continent/scenarios.py \
    --leaf --reports --output artifacts/extended-leaf \
    --landmarks data/processed/america/landmarks
```
