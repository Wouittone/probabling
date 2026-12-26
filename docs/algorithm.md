# Probabling routing algorithm

**Status — proposed first Python version.** The product goal is Bayesian route
planning with adjustable risk tolerance. The model, risk scale and search limits
below are design proposals pending review against the original discussion.

Given a start, destination and departure instant, recommend a feasible route.
Show its typical duration, how bad a slow trip could be and the expected time
cost of choosing it over the fastest route on average.

## Planning contract

- Accept a versioned directed graph with stable edge IDs, endpoints, positive
  baseline traversal times in seconds, a region and an IANA time zone per edge.
  The graph provider applies mode, access and turn restrictions before search,
  expanding nodes into turn states where needed. Remove known closed edges.
  Assume this topology stays fixed throughout the trip.
- Accept start and end nodes, a timezone-aware departure instant, risk tolerance
  `r` in [0, 1], and an optional arrival deadline at or after departure.
  Reject unknown nodes, invalid times, nonfinite values and out-of-range inputs.
  A valid same-node request returns an empty route of zero duration. Return
  `no_route` if no eligible path connects the nodes.
- Pin a fitted model, graph snapshot, observation cutoff, scenario count and
  random seed per request. Exclude observations unavailable at planning time.
  Reject mismatched model and graph versions or a failed model fit.
- Return the selected ordered edge IDs and the ranked alternatives. For each,
  return the mean, median, 90th percentile, slowest-decile mean and score in
  seconds, median arrival instant, and probability of arrival by the deadline
  when supplied. Include the difference in mean duration from the lowest-mean
  candidate, flags for edges without observations, search limits and run metadata.

## Learning traversal times

Train offline in **PyMC**. Each observation records edge ID, entry instant,
elapsed seconds and trip ID. Reject duplicate traversal records, unknown edges
and nonpositive or nonfinite durations. Keep genuine long delays. Flag incomplete
trips separately since dropping interrupted journeys can bias the tail downward.
Use completed traversals for the first fit and report the exclusion rate.

For observation i on edge e in region g, let b be the local hour of week at
entry and j the trip. Model the natural log of duration relative to baseline.

```text
log(seconds_i / baseline_e) ~ Normal(mu + region_g + edge_e + hour_b + trip_j, sigma)
mu                          ~ Normal(0, 0.5)
region_g, edge_e, hour_b, trip_j ~ Normal(0, scale_for_effect)
scale_for_effect, sigma      ~ HalfNormal(0.5)
```

Normal parameters denote mean and standard deviation. Give each effect family
its own scale. These starting priors are dimensionless. Check prior predictive
durations against plausible trips before fitting. Pooling lets sparse edges
borrow information from their region. For an unseen edge in a known region,
draw its effect from the fitted edge population once per scenario. Apply the
same rule for unseen regions or hours. Never substitute zero travel time.

Fit with NUTS using four chains. Inspect divergences, rank-normalized R-hat,
bulk and tail effective sample sizes with **ArviZ**. As initial release gates,
require zero post-warmup divergences, R-hat below 1.01 and both effective sample
sizes at least 400 for monitored parameters. Persist posterior draws, feature
mapping, training cutoff, diagnostics and dependency versions. Keep inference
off the request path.

## Candidate search and simulation

1. Generate up to 10 shortest loopless paths by baseline duration and up to 10
   by posterior predictive median duration per edge at departure. Use Yen's
   algorithm with deterministic edge-ID tie breaks. Preserve parallel roads
   as distinct choices. Deduplicate identical edge sequences. Freeze this set
   across risk settings. A small exhaustive graph can bypass the cap in tests.
2. Generate 10,000 scenarios with **NumPy**. For each, sample one joint posterior
   draw with replacement and one new trip effect from its fitted population.
   Share both across candidates. The trip effect captures common slowdowns.
   Reuse a standard normal residual for the same edge and entry-hour bucket
   across alternatives within a scenario. Draw independent residuals for
   different edges. Key randomness by scenario and stable IDs so candidate
   iteration order cannot change results.
3. For each path start the clock at departure. At each edge, convert the current
   instant to local time to find b. Multiply the baseline by the exponential of
   the modeled log ratio including the residual. Advance the clock by that
   duration in UTC. Record total elapsed seconds. Reject nonfinite simulations.
4. Score whole-trip samples and rank the candidates. Cache samples for changes
   to risk tolerance or deadline alone. Invalidate them when any simulation
   input changes.

The result is the best **among generated candidates**. Both searches can miss
a reliable detour. The first version chooses a fixed path and does not model
mid-trip rerouting or scheduled departures.

## Risk and ranking

For N equally weighted total durations sorted from fastest to slowest, use
nearest-rank quantiles (one-based index ceil(pN)). Let M be the sample mean
and S the mean of the largest N/10 samples, also called empirical CVaR at 90%.
Require N to be a positive multiple of ten. Take exactly that many tail samples
even when durations tie at the cutoff.

```text
score(r) = r * M + (1 - r) * S
```

Minimize score. At r = 1 the traveler accepts delays to minimize average time.
At r = 0 the planner minimizes the average duration in the worst tenth of trips.
Break exact ties by lower M, then lexicographic edge-ID sequence. Round only
for display. Estimate on-time probability as the fraction of arrivals at or
before the deadline. The deadline is informational in this proposal.

### Worked decision

Suppose route A takes 10 minutes in nine scenarios and 50 in one. Route B
always takes 18 minutes. For a deadline 18 minutes after departure the results
are as follows, with times expressed in minutes for readability.

| Route | Mean | p90 | Slowest tenth | On time | Score at r = 0.5 | Score at r = 1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 14 | 10 | 50 | 90% | 32 | 14 |
| B | 18 | 18 | 18 | 100% | 18 | 18 |

B costs four extra minutes on average. A wins at or above r = 8/9, including
the crossover where the lower mean breaks the tie. The p90 alone would hide
A's 50-minute delay.

## Verification before release

### Deterministic acceptance cases

- Feed the worked example directly to the scorer. Check both endpoints, the
  crossover, deadline equality and the case where all ten samples tie.
- On a two-edge route departing at 08:59 UTC with UTC edges, force the first
  edge to take 120 seconds. Check that the second uses the 09:00 bucket.
  Repeat across a daylight-saving transition and verify UTC elapsed time.
- With identical inputs and a fixed seed, reverse candidate generation order.
  Require identical per-route samples and rankings. Identical prefixes must
  reach their common final node at identical times within each scenario.
- Exercise disconnected nodes, a same-node query, forbidden turns, parallel
  edges, missing observations, stale graph IDs and invalid risk values.
  Check the documented status or fallback for each.

### Predictive and search quality

Use rolling chronological splits with whole trips held out. At each cutoff,
fit on earlier observations and simulate the actual paths of later trips
using only information available at departure. Compare against baseline
durations and a historical resampling model by hour of week.

Report median absolute error, 90th-percentile pinball loss, observed coverage
of the predicted 90th percentile and Brier score for fixed deadlines.
Break down results by region, time of day and data sparsity. Use trip-level
bootstrap intervals to show uncertainty. Observations of one chosen route
cannot establish how an untraveled alternative would have performed.

On small graphs enumerate all loopless paths and score them using the same
scenarios. Report how often the capped search misses the winner and the
excess score in seconds. Repeat with independent seeds and doubled scenario
counts to measure ranking stability separately from search error. Record
request latency and peak memory by candidate count and path length. Set
deployment thresholds after benchmarking representative graphs.

## Decisions to confirm

- Does risk tolerance describe aversion to slow trips, or should the user
  specify a minimum probability of meeting a deadline?
- Are timestamped edge traversals with trip IDs available? End-to-end times
  alone would require a different observation model.
- Which transport modes and network sizes must the first release support?
  Timetables and transfer failures would require explicit waiting and
  connection logic.
