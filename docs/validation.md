# Routing acceptance and evaluation plan

These decision fixtures define expected behavior. See the [test suite](../tests/),
[continental results](../benchmarks/north-america/README.md) and
[calibration checks](calibration.md) for what has been measured. Use exact
discrete distributions for boundary cases so sampling error cannot change
the result.

## Decision tests

| Case | Expected outcome |
| --- | --- |
| A takes 30 min and costs €12. B takes 40 min and costs €10. | Both are Pareto choices. At €0.80/min A wins €36 to €42. At €2/min A wins €72 to €90. At €0.20/min both cost €18. |
| C takes 40 min and costs €11 with the same risk as B. | B dominates C. Omit C and keep only two choices. |
| Equal monetary cost, €1/min. A takes 10 or 30 min with equal probability. B always takes 22 min. | Neutral selects A. With λ = 0.5 the proposed risk scores are €25 and €22, so B wins. |
| Exactly 95 of 100 equally likely outcomes arrive by the deadline, including one exactly at it. | Accept at the default threshold. Moving the tied outcome one second later disqualifies this plan in deadline mode. Report 94% in other modes. |
| A 180 km road allows 120 km/h. At 120 km/h consumption is 0.25 kWh/km and a stop adds 30 min. At 100 km/h consumption is 0.20 kWh/km. Start with 40 kWh, strict mode, deterministic consumption, compatible station halfway. | Fast plan needs 45 kWh and takes 120 min including the stop. Slow plan needs 36 kWh and takes 108 min without stopping. At equal monetary cost and positive VOT choose the slow plan. |
| Range is 200 km at q, flexible deviation 15 km. | Accept 185 km, reject 185.01 km. Accept 200 km in strict mode. |
| Every feasible itinerary needs at least seven visits. | A six-stop ceiling excludes every plan. A ceiling of seven allows a seven-stop plan. Omitting the ceiling also permits more visits when they improve the score. |
| Range is 150 km in 0.2% of cases and 200 km otherwise. | At 99.9% confidence only 150 km is supported. |
| Missed stop with limits 10 min, 15 km and €3. | Accept a reachable, deadline-feasible replacement exactly at all limits. Exceed each limit separately and verify rejection. With no valid replacement or in strict mode, alert without rerouting. |

Also test a same-node trip, inaccessible roads, illegal speed candidates,
partial refills, queues crossing a price or traffic period, correlated delays,
stale station data and edge cold starts. Verify that energy purchases and
fees appear once and that fallback updates all onward legs. Inspect opt-in,
opt-out and deletion flows and ensure uploads contain no individual traces.

## Model and search evaluation

- Use rolling time splits. Fit only on aggregates available before departure.
  Compare held-out travel-time percentile coverage, deadline calibration and
  consumption errors across regions, sample ages and coverage levels. Validate
  end-to-end predictions with synthetic journeys and privacy-approved
  aggregate outcomes. Report tail uncertainty and evidence gaps explicitly.
- On tiny graphs enumerate all allowed paths, speed choices and station
  actions. Compare feasibility, Pareto membership and excess generalized cost
  against the bounded search. Repeat with fixed then independent seeds to
  separate approximation error from simulation noise.
- Benchmark a versioned typical urban graph and representative origin,
  destination, departure, vehicle and risk settings. Publish hardware, cache
  state, request count, model version, seeds and dependency lockfile. Measure
  from request to ranked alternatives including simulation and explanations.
  Report cold and warm runs, timeouts and failures. The release target is
  **p95 ≤ 2 seconds**. Select the reference network and device before claiming
  compliance.
