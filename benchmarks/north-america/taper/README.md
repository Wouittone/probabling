# Choosing charging stations using the vehicle curve

A station with a high nameplate rating can offer little advantage when
the pack is already tapering. For each projected energy interval the
expanded search keeps the original candidates and adds up to two by
detour plus time to add half a pack or 30 kWh, whichever is smaller,
starting at 10%. The simulator then evaluates actual arrival levels,
targets, queues and road time. The shortlist remains a heuristic.

The [paired measurements](paired.json) compare the same 60-minute
search allowance before and after this change. A tie means at most
€0.01 difference in generalized cost. Replay changes the random seed
from 42 to 17819 and keeps the selected plans fixed.

| Panel | Feasible | Lower / tied / higher | Replay lower / tied / higher |
|---|---:|---:|---:|
| 16 new pairs × 4 EVs | 59/64 | 5 / 54 / 0 | 5 / 54 / 0 |
| 24 earlier pairs × 4 EVs | 84/96 | 8 / 76 / 0 | 7 / 76 / 1 |

The new panel added 436 candidate sites counted across requests. On
Santa Fe–Durango the Leaf still visits three stations. Moving the last
stop from Chama to Pagosa Springs reduces the final leg from 168 to
97 km and its departure target from 88.8% to 63.8%. Last-stop minutes
fall from 97.6 to 33.6. Total time falls from 590 to 433 minutes and
cash cost rises from €30.49 to €34.04. Road speeds are partly inferred
and actual station access is unknown.

On 53 new cases solved by both the expanded planner and the independent
100-step battery-state Dijkstra, the expanded plan scored lower on all
53. Six were solved only by the planner and five by neither. The
reference uses different discretization and candidate restrictions.
It provides a benchmark, not an optimality certificate. The four
[development cases](development.csv) selected for prior losses now
beat the reference. Keep these separate from new cases. Runtimes
include variable concurrent load.

## Reproduce

Use the [continental build](../../../docs/north-america.md). Run at
dba99ec for control and c8f1bfe for expanded. Give each run a fresh
output directory. Run the independent comparison with the control
results. For the repeat panel substitute via for taper at c8f1bfe
and compare to the saved [prior run](../via/wide).

```sh
graph=data/processed/america
python scripts/continent/benchmark.py taper --adaptive-speed --station-links \
  --charge-step 1 --via-minutes 60 --landmarks "$graph/landmarks" \
  --shortcuts "$graph/shortcuts" --output artifacts/taper
python scripts/continent/ev_reference.py taper --results artifacts/taper \
  --landmarks "$graph/landmarks" --output artifacts/reference
```

With the published CSV and JSON files, regenerate the paired summary
from the repository root with `python scripts/continent/taper_trials.py`.
