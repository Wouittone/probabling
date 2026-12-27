# Weather, charging and trip uncertainty

These are offline runs on the [North American OSM graph](../).
The settings use the [weather model](../../../docs/weather.md), all four
EVs, unlimited visits, no diversion allowance and €0.80/min. Energy
reliability is a joint 99.9% requirement under a simulated distribution.
The [field results](field.json) show that the predictive distributions
can be much too narrow. No count in this table measures physical safety.

## Baseline measurements

Plan once with 4,096 draws (seed 42). Freeze the winning roads, speeds,
stations and charge targets. Recompute the distribution with 4,096 new
draws (seed 17819). The last column counts routes whose estimated joint
energy reliability then fell below 99.9%. It does not count simulated
strandings. The p95 column includes unsuccessful searches. Graph loading,
exports and the independent replay are outside this timing.

| Workload | Plans / requests | p95, s | Median trip SD, min | Median demand SD, kWh | Below on replay |
| --- | ---: | ---: | ---: | ---: | ---: |
| [One pair per occupied cell](grid.json) | 10,044 / 10,156 | 0.294 | 4.26 | 0.72 | 18 |
| [Urban](urban.json) | 80 / 80 | 0.586 | 1.74 | 0.20 | 0 |
| [Other urban pairs](holdout/urban.json) | 80 / 80 | 0.596 | 1.77 | 0.24 | 0 |
| [Urban at 3%](low-soc/urban.json) | 67 / 80 | 2.044 | 2.74 | 0.19 | 5 |
| [Other urban at 3%](holdout/low-soc/urban.json) | 71 / 80 | 1.635 | 2.71 | 0.27 | 12 |
| [Named trips](trips.json) | 138 / 140 | 2.403 | 4.81 | 2.16 | 8 |
| [Other named trips](holdout/trips.json) | 76 / 80 | 3.851 | 17.28 | 7.28 | 5 |
| [Long distance](long.json) | 22 / 24 | 28.964 | 30.88 | 20.44 | 2 |

All panels start at 80% except where labeled. A geographical holdout
changes the origins and destinations. A simulation replay changes only
the random stream. The two serve different purposes. All benchmarks ran
in a shared Linux environment, with terrain, 16 landmarks and the
[shortcut index](../../../docs/north-america.md#optional-shortcut-index).
The low-battery tests deliberately force charging on short trips.
Their latency can exceed the two-second urban target.

The long-distance search failed twice with the Leaf. The nominal graph
found no path via Mexico's compatible DC stations between Mexico City and
Monterrey. For San Francisco to New York the nominal search found a
42-stop path, but no evaluated plan cleared the joint weather constraint.
The Model 3 found a 33-stop plan for that pair. Both replays that missed
the target were on Portland to San Diego.

For the grid, five disconnected road pairs account for 20 requests.
The other 92 failures are exhausted searches. Neither nominal energy
routing nor a corridor search can prove infeasibility in this weather
model. The indexed driving cost agreed with plain Dijkstra on all
2,534 connected cell pairs. On successful EV routes the fresh draws
put arrival within the original p95 time on average 95.04% of the time.
This tests numerical repeatability only. The errors on actual trips
are [much larger](../../../docs/weather.md#what-the-field-data-show).

Each summary has accompanying compressed CSVs for the EV and road
queries. The recorded pass flag uses full precision. Probabilities in the
planner CSV are rounded to six decimal places, so a displayed 0.999 can
fall on either side of the target.

## Independent charging search

The [battery-state Dijkstra](../../../scripts/continent/ev_reference.py)
baseline selects sites near the fastest road and optimizes a static
state-of-charge graph at one-percentage-point resolution. The reference
and planner both adapt adjustable charge floors to the joint energy
constraint and use the same weather, traffic, pricing and charging
evaluator. A reference path can be infeasible on evaluation. The static
optimum need not minimize the stochastic score. Each method freezes its
choice before the replay. A tie means at most one euro cent of difference
in expected generalized cost, including time.

| Workload | Planner cheaper | Tie | Reference cheaper | Planner only | Reference only | Neither |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Named trips](battery-dijkstra.json) | 43 | 83 | 3 | 9 | 0 | 2 |
| [Other named trips](holdout/battery-dijkstra.json) | 39 | 18 | 6 | 13 | 0 | 4 |
| [Urban at 3%, one-stop enumeration](one-stop.json) | 1 | 66 | 0 | 0 | 0 | 13 |

The urban reference enumerates at most one stop at reachable charging
junctions, comparing nominal fast and low-energy roads. The separate
urban reference run was interrupted before completion.

## Numerical margin experiment

The baseline often chooses the smallest feasible charge, putting the
estimate right at the cutoff. Before rerunning the benchmark, fix the
following comparison. Keep the requested probability, vehicle settings,
scenario counts and seeds unchanged. Require the estimated probability
minus **three Monte Carlo standard errors** to meet the same threshold.
Use that rule to size adjustable departure floors and to check plans.
Compare the same pairs and cars, counting losses of feasible routes,
changes in cost and charging stops, and how often the fresh point
estimate falls short. Check a third stream on the difficult cases.

Three SE is a sensitivity setting. This experiment makes no Gaussian
assumption about battery demand and gives no formal confidence guarantee
after searching over many plans. A numerical margin cannot fix biased
energy forecasts or missing observations.

### Completed comparisons

The [urban](guard/urban.json) and [other urban](guard/holdout/urban.json)
panels kept all 160 routes, with no replay misses in either treatment.
The [3% urban panel](guard/low-soc/urban.json) kept the same 67 feasible
requests and stop counts. Replay misses dropped from five to zero.
The median increase in generalized cost was €0.0054. All three used
`--weather --reach-margin-se 3` at commit `af22f45`. These results
predate the weather-adjusted retry in `996e00b`. The remaining margin
panels, third stream and full coast-to-coast retry are unfinished.
