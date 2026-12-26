# Leipzig EV experiment

The experiment asks whether a small candidate search can lower expected trip
cost at a specified range confidence. It permits multiple charging stops,
a fixed speed policy per route and strict fallback with zero deviation.

## Map and routing

The [importer](../scripts/prepare.py) pins the
[GraphHopper Leipzig fixture](https://github.com/graphhopper/graphhopper/blob/772ddedf264eea2f11d046e94c88236af807ee1c/map-matching/files/leipzig_germany.osm.pbf)
and verifies SHA-256. Source and derived road data are © OpenStreetMap
contributors under [ODbL 1.0](https://www.openstreetmap.org/copyright).
Run the importer to reproduce the adapted database from the source.

The window spans 51.295–51.390° N and 12.270–12.480° E. There are 18,745
directed segments and four charging markers. Each segment is a search state.
Transitions preserve road direction and incoming way for simple via-node
turn restrictions. Parallel roads remain distinct. The graph excludes some
road classes, conditional ways and immediate U-turns. It lacks via-way
restrictions, complete local road rules and real driveway access checks.
Unresolved speed tags use assumed class limits. Distances use a fixed local
projection. Endpoints and stations snap to junctions in the main strongly
connected component within 500 m. Access walks or drives to snapped points
are excluded.

| Policy | How it chooses a path |
| --- | --- |
| Dijkstra | Minimum expected driving time at normal speed |
| A* | Same objective with straight-line time at the maximum modeled speed of 110 km/h as a lower bound |
| Eco Dijkstra | Minimum expected energy with the eco profile |
| Via Dijkstra | Compare fastest direct and fastest legs through chains of chargers at normal speed, prefer feasible plans then lowest simulated mean time |
| Probabling | Include the reference paths, shortest distance and a route penalizing expected delays. Try normal and eco profiles, plus time and energy paths via each charger. Filter by feasibility and minimize the selected score. |

## Charging search

The default has no user stop limit. A nonnegative `--max-stops` ceiling
applies to both charging-aware planners. Zero leaves only direct searches.
Each layer adds one distinct intermediate station. The search excludes
charging at the origin and destination and never schedules a second visit
to the same station. It caches legs by incoming segment, target and metric.
The first leg must fit the starting battery. Each subsequent leg must fit
the usable pack capacity at the chosen confidence.

For each arrival, try completing the journey by time and by energy. Extend
the chain if either completion fails the range or deadline test. At a given
depth, retain the fastest prefix per incoming segment, speed profile and
fastest-path baseline eligibility. This heuristic can miss useful detours
or different station histories. The search depth counts station waypoints.
A waypoint requiring no energy incurs no fee or delay and is absent from
the final charging itinerary.

The first three baselines never insert stops. Via Dijkstra is a charging-aware
heuristic built on Dijkstra. Arriving at a station fixes the incoming segment
for the next leg. Other approaches to that station may yield better
continuations. Bounded search can miss the optimum. The displayed frontier
covers only evaluated plans. The Python planner mutates temporary endpoints
and expects one request at a time per graph.

## Synthetic assumptions

- The normal profile uses the modeled limit capped at 110 km/h. Eco targets
  78% of it with a floor of 30 km/h where permitted. Delay adds a road-class
  component and a fixed junction allowance. Traffic varies through shared
  city and local lognormal factors across 4,096 scenarios, with seed 42.
- Expected consumption combines a distance term, quadratic speed effect
  and auxiliary load. One mean-one lognormal multiplier with log standard
  deviation 0.08 affects the whole trip. It is independent of traffic.
  Compute the probability of reaching every charger and the destination
  analytically from this same multiplier. A charge cannot rescue a plan
  that lacks energy to reach the station. At each leg boundary the inventory
  is the minimum over the starting battery and every possible subsequent
  full battery, plus purchases and minus consumption since that point.
  The tightest bound on the shared consumption multiplier gives the
  probability of completing all legs.
- At each station plan the minimum top-up for the next leg under the
  consumption quantile, carrying residual energy forward. Round purchases
  up to 0.01 kWh subject to capacity (default 60 kWh). The report shows
  planned amounts. Simulated purchases and durations account for the actual
  space left in the pack.
  Assume available compatible 50 kW chargers, three minutes of overhead and
  an exponential queue averaging two minutes. Charge €0.32 per kWh consumed,
  plus €0.18 per kWh purchased and a €1 session fee. No tolls.
- Minimize expected euros plus VOT times mean minutes. Averse mode adds half
  the simulated standard deviation of generalized cost. Deadline mode applies
  an inclusive on-time threshold, counting energy failures as late. Duration
  statistics assume completion. Rejected paths are shown for comparison.
- There is no fitted Bayesian model, real-time feed, departure-time effect,
  flexible fallback or mobile client yet. Reported probabilities depend on
  these priors and have no demonstrated real-world calibration.

## Reproducing the comparison

Run [the benchmark](../scripts/benchmark.py) after preparing the graph.
Four origin–destination pairs each use three starting battery levels.
All methods share the same graph, cost rules and energy constraint. Rank at
€0.80/min in neutral mode. Re-evaluate the selected paths on 16,384 fresh
draws with seed 2027. Compare with the cheapest feasible baseline per case.
Differences below half a cent count as ties.

On the multi-stop sandbox run (Python 3.14, virtual Intel Xeon), Probabling won
two cases and tied ten. In the west-to-east 2.95 kWh case the direct normal
route failed the 99.9% requirement. The selected eco route skipped charging
and scored €28.14 against €28.60 for Eco Dijkstra and €31.77 for Via Dijkstra.
The algorithm includes baseline candidates by design, so ties are expected.
Fresh draws test simulation variability under the same assumptions. They
provide no evidence of real-world driving performance.

Warm p50 was 797 ms and p95 was 940 ms over these twelve requests. Timing
includes snapping, all baseline searches, evaluation and frontier selection.
It excludes startup, graph loading, HTML generation and independent rescoring.
This small comparison does not establish a production latency guarantee or
a runtime advantage over Dijkstra or A*.
