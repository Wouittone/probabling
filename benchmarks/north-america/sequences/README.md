# Direct roads between alternative charging stops

The [intercity panel](../../intercity.csv) fixes 28 additional pairs
before the [station search](../../../docs/north-america.md#comparing-charging-sequences)
was implemented. It includes 18 US, seven Canadian and three Mexican
trips. Each pair uses the four EVs on the entire compiled graph. The
named and earlier held-out pairs are repeat comparisons. They were
already known when designing this experiment.

The [protocol](../../holdout/README.md#direct-paths-between-charging-stations)
uses neutral risk, €0.80/min, 80% initial SOC, 99.9% requested reach,
DC charging and no stop cap. Both runs use precomputed shortcuts,
landmarks and `--adaptive-speed`. The second adds `--station-links`
after saving the earlier score. The planner and road data were frozen
at `3b8de0f`. We corrected the independent reference CLI to accept
its optional index argument, as recorded in `8ab24b5`. The reference
itself used landmarks only.

## Paired results

Each [comparison](paired.json) checks that the original best score is
the same in both runs. A win or loss requires a difference over €0.01
in the expected monetary cost plus time value. The median saving
includes only wins. Runtime is p95 on the loaded graph, including
failures. Concurrent workloads varied.

| Panel | Control → expanded | Improved | Tied | Failed both | Changed visit count | Median saving | p95 seconds |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| New intercity | [Control](control/intercity.csv) → [Expanded](links/intercity.csv) | 38 | 65 | 9 | 27 | €1.47 | 14.73 → 21.87 |
| Named | [Control](named/trips.csv) → [Expanded](variant/trips.csv) | 12 | 126 | 2 | 10 | €1.55 | 3.88 → 6.60 |
| Earlier intercity | [Control](prior/trips.csv) → [Expanded](followup/trips.csv) | 23 | 54 | 3 | 15 | €1.94 | 4.77 → 7.02 |

No feasible plan was lost or gained. The new panel added 1,230
evaluations across the 112 requests. Direct connections were available
on 101 of those requests. All nine failures exhausted reachable DC
sites. The 4,096-draw replay with a different seed retained 37 of the
38 improvements and all improvements on the other panels. No case lost
by more than a cent on either seed.

## Comparison with battery-state Dijkstra

The [independent search](../../README.md#battery-state-dijkstra) uses
100 battery increments, its own shortlist of charging sites, direct
fastest roads and a static surrogate objective. The shared stochastic
simulator scores the resulting itineraries. The new panel used 34,642
road queries for the [reference](reference/intercity-battery-dijkstra.json).
The other comparisons reuse the previously published independent routes.

| Reference | Expanded planner won | Tied | Dijkstra won | Planner only | Dijkstra only | Neither |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [New intercity](reference/intercity-battery-dijkstra.csv) | 94 | 0 | 1 | 8 | 0 | 9 |
| [Named](../battery-dijkstra.csv) | 61 | 76 | 0 | 1 | 0 | 2 |
| [Earlier intercity](../holdout/battery-dijkstra.csv) | 65 | 8 | 1 | 3 | 0 | 3 |

On the new panel the earlier planner lost twice. The expanded search
still lost Mérida–Cancún in the Ioniq 5. It chose a no-stop route for
€303.35 in generalized cost while Dijkstra found a one-stop route
through OCM 481554 for €278.22, a 9.03% gap. No eligible direct station
legs survived screening on this request. On the earlier panel the
loss count fell from four to one. Washington–Raleigh in the Ioniq 5
cost €306.91 against €305.17, a 0.57% gap. These cases illustrate the
limits of road and charging-site selection. Neither solver establishes
a global optimum.

## Reproduction

Build the graph and optional indexes in the [continental guide](../../../docs/north-america.md).
From the repository root with the continental environment active, run

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
landmarks=data/processed/america/landmarks
index=data/processed/america/shortcuts
runs=artifacts/sequences
sequence_pair() {
    before=$1
    after=$2
    suite=$3
    shift 3
    python scripts/continent/benchmark.py "$suite" --resume --landmarks "$landmarks" \
        --shortcuts "$index" --adaptive-speed --output "$runs/$before" "$@"
    python scripts/continent/benchmark.py "$suite" --resume --landmarks "$landmarks" \
        --shortcuts "$index" --adaptive-speed --station-links --output "$runs/$after" "$@"
}
sequence_pair control links intercity
sequence_pair named variant trips
sequence_pair prior followup trips --holdout
python scripts/continent/ev_reference.py intercity --resume --landmarks "$landmarks" \
    --results "$runs/control" --output "$runs/reference"
python scripts/continent/sequence_trials.py --runs "$runs" --out "$runs/paired.json"
```

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Chargers from [AFDC](https://afdc.energy.gov/stations/),
[Open Charge Map](https://openchargemap.org/) under CC BY 4.0, and OSM.
