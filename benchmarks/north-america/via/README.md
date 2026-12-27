# Searching for chargers on other roads

The [24 new pairs](../../via.csv) span the US, Canada, Mexico, Costa Rica,
Panama and the Dominican Republic. We fixed the
[protocol](../../holdout/README.md#selection-by-driving-time-through-a-charger)
before implementing the search and froze the runs at `099c645`. All 96
requests used the full graph, calibrated speed caps, terrain, DC charging,
80% initial charge, no stop limit, 99.9% modeled energy confidence, local
noon and neutral risk at €0.80/min. Both planner runs use adaptive speeds,
direct station links and joint 1% charging targets with indexed roads.
The [expanded search](../../../docs/north-america.md#finding-chargers-on-other-roads)
also considers sites on routes adding up to 60 nominal driving minutes
through a single charger, including both driveway traversals. The screen
does not constrain the total time added by multiple visits.

## Results on the new pairs

The [control](control/via.csv) and [expanded planner](wide/via.csv) each
found 84 feasible trips. The [paired analysis](paired.json) uses the
same first-stage scores and declares a tie for differences up to €0.01
in expected generalized cost. Separate simulations of the winning
itineraries use 4,096 draws per seed. The second seed checks sensitivity
to the random draws in the same model.

| Expanded planner compared with | Lower cost | Tied | Higher cost | Expanded only | Other only | Neither |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Control, seed 42 | 11 | 73 | 0 | 0 | 0 | 12 |
| Control, seed 17819 | 11 | 73 | 0 | 0 | 0 | 12 |
| Battery-state Dijkstra, seed 42 | 64 | 6 | 0 | 14 | 0 | 12 |

The control also won 64 and tied six of its 70 paired comparisons with
[battery-state Dijkstra](reference/via-battery-dijkstra.csv). The largest
advantage over this reference grew from €35.52 to €99.12. This
[independent search](../../README.md#battery-state-dijkstra) uses its own
site selection, direct fastest roads and a static objective with 100
battery steps. All plans receive the same stochastic scoring. Agreement
with this restricted reference cannot prove optimality or establish
real-world accuracy.

The new search added 401 evaluations across the 96 requests. It changed
the number of visits on five trips. The median improvement among the 11
wins was €4.40. On **Green Bay–Duluth in the Leaf**, six visits instead of
four increased cash cost by €12.77 and distance by 48.32 km, but saved
181.02 minutes. At the specified time value this saved €132.04. A driver
valuing time below €0.071/min would prefer the cheaper of these two plans.

All 12 shared failures exhausted the modeled DC range search. The Leaf
failed on Fredericton–Sydney, Pachuca–Acapulco and Cancún–Chetumal.
The Ioniq 5, ID.4 and Leaf failed on Durango–Zacatecas and León–Puerto
Vallarta. The Model 3 failed on Liberia–Pérez Zeledón, Panama–David and
Puerto Plata–Punta Cana. Sparse charging records can produce long detours
or failures.

| Method | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| [Control](control/via.json) | 3.58 s | 12.39 s | 15.44 s |
| [Expanded](wide/via.json) | 5.70 s | 20.44 s | 43.98 s |
| [Battery-state Dijkstra](reference/via-battery-dijkstra.json) | 2.96 s | 66.12 s | 635.67 s |

Timings include failed requests on the loaded graph. Workloads ran
concurrently on a shared VM. The control and expanded searches used
shortcuts and landmarks. The independent reference used landmarks only.
Its four slowest requests were Philadelphia–Buffalo. Both planners
matched road Dijkstra on all 24 test pairs.

## Earlier losses used in development

These four [development examples](development.csv) were already known.
The first score is the best found immediately before the extra search.
The comparison uses the previous reference for each pair.

| Journey and preset | Before | Expanded | Dijkstra |
| --- | ---: | ---: | ---: |
| [Washington–Raleigh](../holdout/battery-dijkstra.csv), Ioniq 5 | €306.91 | €301.93 | €305.17 |
| [Mérida–Cancún](../sequences/reference/intercity-battery-dijkstra.csv), Ioniq 5 | €303.35 | €272.69 | €278.22 |
| [Detroit–Louisville](../multileg/reference/multileg-battery-dijkstra.csv), Leaf | €617.33 | €610.76 | €609.82 |
| [Puebla–Guadalajara](../multileg/reference/multileg-battery-dijkstra.csv), Model 3 | €641.26 | €567.71 | €571.67 |

The Leaf still lost by €0.94. A limited set of stations, paths and
charging decisions can miss a better combination.

## Reproduce

Prepare the [graph and indexes](../../../docs/north-america.md#build-the-network)
and run from the project root.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
. .venv/bin/activate
graph=data/processed/america
out=artifacts/via
trial() {
    python scripts/continent/benchmark.py "$@" --adaptive-speed --station-links \
        --charge-step 1 --shortcuts "$graph/shortcuts" --landmarks "$graph/landmarks" --resume
}
trial via --output "$out/control"
trial via --via-minutes 60 --output "$out/wide"
python scripts/continent/ev_reference.py via --results "$out/control" \
    --landmarks "$graph/landmarks" --output "$out/reference" --resume
python scripts/continent/sequence_trials.py --runs "$out" --panels via --out "$out/paired.json"

development() {
    panel=$1
    name=$2
    car=$3
    shift 3
    trial "$panel" --ids "$name" --curves "$car" --output "$out/earlier/$name" \
        --via-minutes 60 "$@"
}
development trips washington-raleigh ioniq5 --holdout
development intercity merida-cancun ioniq5
development multileg detroit-louisville leaf
development multileg puebla-guadalajara model3
```

The development CSV combines the four single-request outputs with their
panel names and previous reference scores. Match by journey ID and
vehicle. Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Chargers from [AFDC](https://afdc.energy.gov/stations/),
[Open Charge Map](https://openchargemap.org/) (CC BY 4.0) and OpenStreetMap.
