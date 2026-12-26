# Routing algorithm

For a departure and destination, choose a route, speed profile and resupply
plan together. Compare feasible plans in euros using the driver's value of time
(VOT). A slower road or speed may win if it avoids a charging stop. The
[product scope](scope.md) defines release constraints and unresolved decisions.

## Inputs

| Input | Meaning |
| --- | --- |
| Journey | Origin, destination, departure instant with time zone |
| Vehicle | Fuel or electricity, current usable quantity, capacity, speed-dependent consumption, compatible stations and refill or charging characteristics |
| Value of time | Adjustable nonnegative €/min, personal default **0.80** (€48/h), professional **2.00** (€120/h) |
| Risk mode | Risk-neutral, risk-averse or deadline-constrained |
| Deadline | Arrival instant and minimum on-time probability, default **95%** when a deadline applies |
| Prices | Fuel or electricity unit prices, tolls, station tariffs and fees |
| Reachability | Per-leg confidence q, default **99.9%**, and strict or flexible fallback |
| Flexible limits | Maximum added distance and time, and optionally maximum added monetary cost |

Use km, km/h, minutes, euros and either kWh or liters consistently. Reject
incompatible units, unknown nodes, invalid times, negative limits, quantities
outside capacity and probabilities outside [0, 1]. Require a positive q,
an arrival instant for deadline mode and explicit flexible limits until
defaults are agreed. Never silently relax a constraint.

Each directed road edge supplies distance, applicable speed limits, a
conditional travel-time distribution, a consumption model, sample count and
sample age. Respect turn restrictions, closures and vehicle access. Station
records describe location, compatibility, prices, opening conditions, service
rates and available evidence about queues or outages.

## Estimating travel and energy use

Opted-in devices summarize observations locally by road segment, time period
and conditions. Upload only anonymized aggregates. The model must work without
raw traces or persistent trip identifiers. Preserve enough information about
dispersion to estimate tails. Counts and mean durations alone are insufficient.

The first implementation will use Python. A proposed baseline uses PyMC for
offline Bayesian fitting, ArviZ for diagnostics and NumPy for online sampling.
For example, fit histogram counts with a multinomial likelihood whose bin
probabilities come from a positive travel-time model. Partially pool related
roads and periods. For sparse or old observations, rely more on priors,
widen uncertainty and flag the evidence gap. Validate the choice of priors
and bins before adopting them.

For each simulated journey, sample shared conditions and model parameters
once, then edge-level variation conditional on them. Reuse scenarios across
plans for fair comparisons. Evaluate each edge at its simulated entry instant,
including any preceding stops. Use local time for traffic periods and elapsed
time for clock arithmetic. Never sum edge percentiles to obtain a trip percentile.

A target speed is a legal upper bound. Traffic may force slower progress.
For example, a prototype can use the greater of sampled traffic time and
60 × distance / target speed in minutes, provided the traffic model represents
unrestricted driver pace subject to road rules. Use the resulting driving
conditions for consumption. Account for uncertainty in consumption as well
as travel time. Recheck time-dependent limits and never advise exceeding them.

## Search and evaluation

1. Generate candidate paths that cover fast, inexpensive and reliable options.
   Extend partial paths with legal segment speeds and compatible station
   actions, including how much to buy. Include passing a station without
   stopping. Apply the same process to fuel and electric vehicles.
2. Track arrival time, remaining energy or fuel, expense and uncertainty at
   each extension. Enforce the [reachability rule](resupply.md) for every leg, including
   the first and last. A short low-charge path can be worse downstream than
   a longer path with more usable energy.
3. Simulate each complete plan. Advance the clock through driving, queuing,
   connecting or fueling, and service. Update inventory and tariffs at each
   stop. Track station availability separately from physical reachability.
4. Apply hard constraints, score survivors, then select alternatives. Return
   a distinct reason for disconnected roads, insufficient range or a missed
   probability threshold when known. Distinguish an exhausted search budget
   from proven infeasibility.

A proposed Python search uses multiple labels per node with discretized speed
and refill choices. Retain different time and inventory states. Prune only
when future feasibility and objective dominance are established, or label
the search approximate. Re-evaluate finalists without rounding inventory.
Report the best plans found within the search budget. Exact enumeration on
small graphs provides a reference.

## Cost and risk

Compute the following in each scenario, with VOT in €/min.

~~~text
T = driving minutes + resupply break minutes
C = energy or fuel cost + tolls + resupply cost
G = C + VOT × T
~~~

Count each expense once. One proposed convention values starting inventory
consumed at the supplied unit price, charges purchases at station tariffs,
and includes session fees once. Track inventory by source, consuming starting
stock first. Report purchased energy remaining at arrival so the user can
see the effect of this accounting choice.

| Mode | Selection among reachable plans |
| --- | --- |
| Risk-neutral | Minimize E[G]. |
| Risk-averse | Minimize E[G] plus a penalty for uncertainty. |
| Deadline-constrained | Require P(departure + T ≤ deadline) ≥ threshold, then minimize E[G]. |

For the first risk-averse experiment use E[G] + λ × SD(G), with dimensionless
λ > 0. The penalty and its calibration remain proposals. All modes enforce
resupply confidence. With a deadline, report the probability even outside
deadline mode. Estimate it from the fraction of complete scenarios arriving
on time, including equality. A failed journey cannot count as on time.
Do not score an incomplete trip as a cheap, short success.

## Alternatives and explanations

Return the selected plan and up to two other distinct Pareto choices. Aim
for two or three when available. Compare expected total time and monetary
cost, plus the active risk penalty in risk-averse mode. A plan dominates
another if it is no worse on every active dimension and strictly better on
at least one. Filter infeasible plans first. Preserve the selected optimum
when choosing a representative subset. Prefer useful extremes over near
duplicates. Show fewer options when the frontier is small.

For each plan expose the route, speed profile, stops and amounts, E[G], E[C],
E[T], expected driving and break minutes, trip-time percentiles (initially
p50 and p90), and on-time probability when applicable. Show risk penalties
separately. Report per-leg reachability, the weakest leg, sample counts and
ages, and stale, cold-start or low-coverage warnings. Distinguish model
confidence from the probability of reaching a station.

For two feasible plans, divide money saved by extra minutes to find the
risk-neutral break-even VOT. For example, “B saves €2 and adds 10 minutes.
It costs less overall if your time is worth less than €0.20/min.” At equality
the plans tie. For equal times compare money directly. Explain any risk
penalty or binding constraint separately.
