# Choosing charging levels across several stops

The [20 additional city pairs](../../multileg.csv) cover the US, including
Alaska, Canada and Mexico. We fixed the
[protocol](../../holdout/README.md#joint-charge-targets-for-several-legs)
before implementing the [charging recurrence](../../../docs/north-america.md#choosing-charge-targets-together).
Both planner runs and the reference used revision `d531bda`.

Each pair was tested with four EVs, 80% initial charge, local noon,
99.9% modeled energy reliability, €0.80/min, neutral risk, DC sites and
no stop limit. The [control](control/multileg.csv) includes per-link
speeds, direct roads between charging sites and the earlier local
charge adjustments. The [joint search](joint/multileg.csv) keeps those
plans and tries additional speeds and purchases on the best sequences
using a grid of one percentage point plus exact minimum charge targets.

## Results

All 20 road costs matched Dijkstra in each run. All 80 requests exceeded
the range of the fastest road at normal speed. The two searches found
the same 73 feasible journeys. All needed charging. The other seven
exhausted the reachable DC sites. These failures include five Leaf
trips and the Ioniq 5 and ID.4 from Monterrey to San Luis Potosí.

The added search proposed 133 distinct further evaluations. A win
requires a decrease of more than €0.01 in expected time value plus money.
The [paired results](paired.json) show nine wins, 64 ties and no losses.
The same counts held on a second set of 4,096 draws with seed 17819.
Median savings among wins were €0.22. The largest saving was €1.30 on
Windsor–Barrie in the Leaf. It spent an extra 1.24 minutes driving,
saved 2.08 minutes at chargers and used €0.62 less cash. No request
changed its number of planned stops.

Loaded p95 including failures was 11.30 seconds in the
[control](control/multileg.json) and 8.39 seconds with
[additional evaluations](joint/multileg.json). These were sequential
runs sharing a machine with varying background work. The second pass
adds computation and can benefit from cached data. The times alone do
not establish which configuration runs faster.

## Remaining errors

The independent [battery-state Dijkstra](../../README.md#battery-state-dijkstra)
compared direct fastest paths across its own site selection, using a
100-step battery grid. It ran 20,863 road searches. Both methods used
the common stochastic simulator to score their routes. Of 80 requests,
the joint search won 56 comparisons and lost two. It alone found 15
more routes, and both failed seven times. Neither control nor joint
search matched the following two [reference plans](reference/multileg-battery-dijkstra.csv).

| Journey | Joint score | Reference score | Visits, joint / reference | Gap |
| --- | ---: | ---: | ---: | ---: |
| Detroit–Louisville, Leaf | €617.33 | €609.82 | 5 / 5 | 1.23% |
| Puebla–Guadalajara, Model 3 | €641.26 | €571.67 | 1 / 3 | 12.17% |

Buying a different quantity at a stop cannot by itself recover a missing
sequence of chargers. On Puebla–Guadalajara only one direct leg survived
screening for the extra station search. The reference made three visits
and took 583.1 minutes against the planner's 702.2 minutes. The
[reference summary](reference/multileg-battery-dijkstra.json) measures
the control. The paired file compares both planners against the same
reference rows.

A feasible journey can also be impractical. On Tucson–Santa Fe the Leaf
covered 4,795 km and planned 53 visits against a 910 km driving-only
path. The energy search found a minimum of 33 visits under the DC-only
assumptions. On Amarillo–Tulsa the Leaf covered 1,484 km against
588 km. Missing station records and the constraints of the selected
connector matter in these cases. No outcome verifies actual chargers.

## Adding Level 2 sites

This follow-up uses the same 80 requests and joint search with
`--ac-kw 6.6`. The [mixed run](mixed/multileg.csv) used `253a9a0`, which
also cached repeated state transitions. The [DC control](joint/multileg.csv)
precedes that performance change. All 20 road weights again matched
Dijkstra. The extended inventory made one more trip feasible, from Casper
to Rapid City in the Leaf. It required seven visits and a modeled 36.4
hours. Six requests still exhausted the compatible charging network.

Among the 73 pairs that both solved, ten scores fell by over one cent,
57 tied and **six rose**. The second simulation seed gave the same
counts. Twelve changed stop count. In total 15 of 74 mixed plans called
for Level 2 charging, with 40 planned AC visits. Loaded p95 rose from
8.39 to 17.85 seconds. Other jobs shared the machine.

| Leaf example | DC distance | Mixed distance | Visits, DC / mixed | Expected minutes at AC sites | Total minutes, DC / mixed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tucson–Santa Fe | 4,795 km | 839 km | 53 / 9 | 135 | 7,005 / 1,060 |
| Amarillo–Tulsa | 1,484 km | 987 km | 13 / 11 | 736 | 2,517 / 1,966 |
| Cleveland–Philadelphia | 826 km | 721 km | 7 / 9 | 251 | 913 / 1,038 |

This version selected a limited number of charging proposals from the
combined inventory. Even a plan using only DC could change. The largest
loss was €74.12 in Cleveland. The other five were Raleigh–Pittsburgh
(Leaf, €54.46), Des Moines–Chicago (Ioniq 5, €3.96 and ID.4, €4.29),
Kelowna–Banff (Model 3, €1.54) and Edmonton–Regina (Ioniq 5, €1.50).
This experiment measures the combined effect of station availability
and search pruning. An exact minimizer could retain every feasible DC
route when adding more choices.

### Keeping DC candidates when adding AC

We repeated the same panel after seeing the six losses. This is a
regression check on known trips. In the
[revised search](preserved/multileg.csv) at `999319f`, the planner can
also generate proposals with only DC chargers and reuse identical
simulations. Every request reproduced both earlier scores or failures.
The best of the two scores matched the returned plan on all 74 feasible
requests, including its replay on seed 17819.

Against DC alone, **ten improved, 63 tied and none worsened** at the
one-cent threshold on both seeds. The additional Casper–Rapid City plan
remained feasible. Nine common trips changed visit count. Eleven plans
used AC, with 30 AC visits. Cleveland–Philadelphia returned to the
seven-stop DC plan. Six requests still failed.

The additional pass reused 3,113 evaluations and required 667 new ones.
The [timings](preserved/multileg.json) include failures. The loaded
median was 11.09 s, p95 38.79 s and maximum 127.97 s. Concurrent network
surveys and other benchmarks shared the VM, so a difference in wall time
cannot be attributed solely to the extra proposals. These are long
intercity requests. They do not measure the urban latency target.

## Reproduction

Build the graph and optional indexes in the [continental guide](../../../docs/north-america.md).
From the repository root with the continental environment active, run

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
landmarks=data/processed/america/landmarks
index=data/processed/america/shortcuts
runs=artifacts/multileg
charge_trial() {
    label=$1
    shift
    python scripts/continent/benchmark.py multileg --shortcuts "$index" \
        --landmarks "$landmarks" --output "$runs/$label" --resume \
        --adaptive-speed --station-links "$@"
}
charge_trial control
charge_trial joint --charge-step 1
# Use the optional AFDC Level 2 overlay.
charge_trial preserved --charge-step 1 --ac-kw 6.6
# Use revision 253a9a0 and the optional AFDC Level 2 overlay for this run.
charge_trial mixed --charge-step 1 --ac-kw 6.6
python scripts/continent/ev_reference.py multileg --landmarks "$landmarks" \
    --results "$runs/control" --output "$runs/reference" --resume
python scripts/continent/sequence_trials.py --runs "$runs" --panels multileg \
    --out "$runs/paired.json"
```

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Chargers from [AFDC](https://afdc.energy.gov/stations/),
[Open Charge Map](https://openchargemap.org/) under CC BY 4.0, and OSM.
