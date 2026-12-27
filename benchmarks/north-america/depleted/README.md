# Starting the grid trips with 20% charge

Each column repeats the same 2,539 origin–destination pairs on the
[continental network](../README.md) for each vehicle. The first uses
the [original run](../grid.json). Both 20% runs used dba99ec, unlimited
stops, 4,096 draws, €0.80/min and the same DC inventory. The mixed
search adds compatible Level 2 stations with a 6.6 kW onboard limit.
This is a common sensitivity setting across vehicles. Actual onboard
limits, plug access, availability and opening hours may differ.

| Vehicle | 80% DC feasible | 20% DC feasible | 20% mixed feasible | Added | Trips using Level 2 |
|---|---:|---:|---:|---:|---:|
| Ioniq 5 | 2,529 | 2,258 | 2,294 | 36 | 90 |
| Model 3 | 2,528 | 2,195 | 2,222 | 27 | 46 |
| ID.4 | 2,529 | 2,274 | 2,305 | 31 | 82 |
| Leaf | 2,463 | 1,583 | 1,760 | 177 | 247 |
| All | 10,049 | 8,310 | 8,581 | 271 | 465 |

The [mixed search](ac/grid.json) retained every [DC solution](dc/grid.json)
and selected 508 Level 2 visits across 465 trips. The mixed search
exhausted reachable chargers on 1,555 requests. Five disconnected pairs
accounted for another 20 failures. Each cell has equal weight regardless
of population or road length. These counts describe the selected trips.
The separate all-junction access survey asks whether a compatible charger
can be reached from each junction.

For the 8,310 common successes, mixed search reduced generalized cost
by more than €0.01 on 194 requests and tied on the rest. Replaying the
chosen itineraries with seed 17819 gave 192 wins, 8,116 ties and two
losses. [Paired counts](paired.json) use the six-decimal CSV scores.
Wall-clock measurements include other simultaneous workloads.

## Reproduce

After [building the graph and landmarks](../../../docs/north-america.md),
run the two surveys. Road-only comparisons are identical for the same
endpoints and were already [recorded](../grid-roads.csv.gz).

```sh
python scripts/continent/benchmark.py grid --skip-road-check --soc 0.20 \
  --landmarks data/processed/america/landmarks --output artifacts/dc
python scripts/continent/benchmark.py grid --skip-road-check --soc 0.20 \
  --landmarks data/processed/america/landmarks --output artifacts/ac --ac-kw 6.6
```

Run `python scripts/continent/depleted_trials.py` against the published
files to reproduce the summary. Run `python scripts/preview.py --coverage`
to compare each journey offline in the map.
