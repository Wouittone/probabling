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

## Does gradient descent help?

The [protocol](../../holdout/README.md#continuous-versus-discrete-charging-targets)
was frozen at 1f65d5d before fitting. The [64 rows](gradient.csv)
reproduce every baseline status and score to six decimals. Five trips
were infeasible and nine had a single charging visit, leaving 50 for
local refinement. These are development trips. Independent draws test
sampling stability on those trips, without establishing generalization
to new journeys or measured road conditions.

| Compared with expanded search | Lower | Within €0.01 | Higher | Mean change |
|---|---:|---:|---:|---:|
| Continuous proposal | 4 | 45 | 1 | −€0.00373 |
| Rounded proposal | 2 | 23 | 25 | +€0.19070 |
| Select continuous or baseline, then replay | 5 | 45 | 0 | −€0.00472 |
| Select rounded or baseline, then replay | 2 | 48 | 0 | −€0.00275 |

All proposals passed the modeled range check. The largest raw continuous
saving was €0.072. Mean break time changed by +0.00024 minutes. Median
optimization took 18.9 ms plus simulation, compared with 1,713 ms to
plan the same requests under shared load. Full [statistics](gradient.json)
include both extremes. Continuous targets beat rounded proposals on
26 trips and tied on 24. Rounding can incur substantial taper time,
especially for the Leaf. The baseline already includes exact minimum
energy and partial targets alongside the 1% search. Rounding its replacement
is a sensitivity check, not a way to reproduce the original optimizer.

### Method

An edge can have a continuous travel-time distribution while a path
still has discrete turn, road and plug decisions. For a fixed itinerary,
we minimize expected public charging expense plus the time value of
charging. The marginal cost of another pack kWh is the connector price
divided by efficiency plus VOT times 60 divided by effective pack kW.
Subtract the marginal value of that energy at the next active charger.
Each of 64 shared consumption draws tracks the last target that actually
added energy, so surplus can bypass visits. The draws are midpoints of
equal probability bins through the requested consumption quantile.

For setup and queue costs we integrate activation probability analytically.
A visit buys energy when the consumption multiplier exceeds every
prior-to-current target difference divided by intervening demand, with
the simulator's tiny purchase tolerance. Differentiate the truncated
lognormal tail at the binding threshold. Branch changes can produce
kinks. Clip each descent step to capacity and minimum required energy,
fix the final target at its minimum, and backtrack until the estimated
cost decreases sufficiently. This local method has no global guarantee.

The surrogate leaves out traffic changes caused by delayed departures.
Full scoring restores them, random queue times and conditioning on actual
completion probability. Choose the lower feasible score on seed 42
before replaying on 17819, including sub-cent changes. The cent threshold
is for reporting only. Given the small gains we kept this outside the
default planner. Run `python scripts/continent/gradient_trials.py` from
the root at commit 2638c41 with the indexed network to regenerate both
files. Later station search changes can alter the frozen baselines.
