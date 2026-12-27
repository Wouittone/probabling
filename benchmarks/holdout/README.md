# Held-out charging decisions

These 40 directed origin–destination pairs are fixed before changing how
the planner connects charging junctions. They are separate from the
synthetic charge-target holdout in `../holdout.json`. All endpoints are
approximate WGS84 city locations. The selection covers a range of city
sizes and distances in the US, Canada and Mexico. Several cities also
appear in the original workload. No directed pair is repeated.

Run each row with all four profiles, 4,096 draws, local noon, seed 42,
€0.80/min, neutral risk, 99.9% reachability and no stop cap. Start urban
trips at 3% charge and other trips at 80%. Compare to the all-first-stop
enumeration and battery-state Dijkstra respectively. Count failures on
both sides. For common feasible trajectories report signed score gaps
and counts of differences greater than €0.01. No tuning on these 160
cases. No external directions service is involved.

## Direct paths between charging stations

The [additional intercity panel](../intercity.csv) fixes 28 directed pairs
before adding direct comparisons between alternative charging sequences.
There are 18 US, seven Canadian and three Mexican trips, with approximate
city coordinates chosen to favor journeys of several hundred km. Exclude
repeats from the named, long and first held-out workloads. No planner
results for these new pairs were consulted. Like the preceding panel, this
is a purposive sample. It cannot represent the frequency of trips in the
population.

Use the same four vehicles, 80% initial charge and common settings above.
Use the precomputed shortcut weights and adaptive speeds on both sides of
the paired planner comparison. Freeze the station search before evaluating
these 112 trips. Report cost increases, decreases and ties to one cent,
changes in charging visits, failures and elapsed time. Rescore the selected
plans with the second simulation seed. Compare separately to the existing
battery-state Dijkstra benchmark with its own station sampling, retaining
its 100 SOC steps, direct fastest paths and three uniform speed choices.

## Cabin power cross-check in Michigan

This is an exploratory follow-up. The original Michigan battery results
and overall ranges of the heater and air conditioning fields are already
known. Fix these choices before testing a power estimate against the
battery records.

* Use the original pure-EV fragment rules and first reported outside
  temperature. Integrate the heater and A/C fields in watts over time.
  The alternative A/C field in kW is missing for the battery EVs.
* Compare zero additional load to interpolation through −18, −7, 22
  and 35 °C at 4.1, 2.2, 0 and 1.1 kW, respectively. Clamp at the
  endpoints. These are approximate steady values from the Leaf panel in
  Seo et al., Figure 9, with HVAC off at 22 °C. These tests used a newer
  car in a thermal chamber. No cabin setpoint is observed here.
* For a local estimate, group first temperatures into 5 °C bands with
  edges at multiples of five. Give the laboratory estimate the weight of
  ten trip averages. Use only fragments before July 2018 from the other
  two cars. Also compute a diagnostic using the observed average cabin
  power on the evaluated drive. This last number is unavailable to a trip
  planner at departure.
* Hold the road path fixed and compare cabin kW and total kWh errors,
  bias, p95 and 99.9% battery coverage. Report all usable drives, a
  cold subset at or below 0 °C, the previously inspected post-June test
  period and the subset within 10% of observed distance. Pre-July figures
  are cross-vehicle comparisons and can use observations later in time
  than the drive being evaluated. The post-June comparison holds out both
  time and vehicle. Keep existing defaults and all failures visible.

## Joint charge targets for several legs

The [multi-leg panel](../multileg.csv) fixes 20 more city pairs before
adding a dynamic program for all the charging targets of a candidate
itinerary. There are 12 US pairs including one in Alaska, five Canadian
and three Mexican pairs. The city coordinates are approximate. These
distances should encourage multiple charging stops. The panel includes
sparse areas and keeps failed attempts. It is separate from the named,
earlier held-out, intercity and long workloads.

Compare the same four vehicles, neutral risk, 80% initial charge,
€0.80/min, DC sites, 99.9% reach, local noon, seed 42, 4,096 draws and no
stop cap in both runs. Enable shortcuts, adaptive speed and direct station
links in both. The new pass should retain all earlier proposals and add
joint targets on a one-percentage-point grid, including exact minimum
targets. Freeze it before computing these pairs. Record changes in
feasibility and stop count, savings or losses over one cent, differences
on the second seed, and runtime. Compare the same 80 requests separately
to the existing 100-step battery-state Dijkstra benchmark with its own
site selection and static charging objective.

## Vehicle-specific charging cross-check

The preset curves were derived from EVKX and frozen before examining
Norwegian Automobile Federation (NAF) El Prix records. This is an
exploratory external comparison. The observations and some discrepancies
between prose and numerical fields were inspected before choosing the
following rules. No preset will be refitted on these observations.

* Use the NAF model pages through 2025 for Ioniq 5 LR, Model 3 Long
  Range, ID.4 77 kWh and Leaf 40 kWh. Keep both summer and winter tests
  and all listed model years and drivetrains in those families. Exclude
  the smaller Model 3 and the larger Leaf. Use the structured SOC
  endpoints and elapsed minutes even when prose differs. Compare the
  subset with exactly 10–80% separately.
* Apply the frozen default capacity, 95% connector-to-pack efficiency
  and a nonbinding 350 kW cap. Compare session minutes to the same pack
  charging at constant peak power. No plug-in or queuing time is added.
  Separately assess positive kW readings at 5% SOC increments from 10
  through 80%, including sessions with missing duration. Avoid inferring
  station capacity from observed peak power.
* For every timed session with a prior timed test in the same family,
  also try a uniform power adjustment. Use the median ratio of predicted
  minutes to observed minutes on strictly earlier dates, capped at one.
  Keep the comparison on the same eligible sessions for all models.
  Report power and duration errors and missing data. Compare against
  the measured family and annual variants with care. Pack sizes, trims,
  charger limits, markets and thermal conditions differ.

## Selection by driving time through a charger

The [via-site panel](../via.csv) fixes 24 new pairs before designing
the implementation. It includes ten US, six Canadian, five Mexican and
three Central American or Caribbean journeys. These city coordinates are
approximate. The choices deliberately include sparsely served regions.
No results on these pairs informed their selection.

Use the same settings as the multi-leg trial, with the one-percentage-point
joint charge pass in **both** runs. Compare that control with an additional
search that considers stations whose fastest directed drive from origin to
site to destination adds up to 60 nominal minutes to the fastest road
route. Include both driveway traversals. This allowance screens individual
candidate sites. It is independent of the user's fallback tolerances.
Retain all earlier proposals. Use shortcuts and landmarks for both
planner runs. Freeze the implementation before scoring the 96 requests.

Report changes in stops, failures, latency and generalized cost with
a one-cent tie threshold. Score the winners again with seed 17819.
Compare both runs separately against the existing independent 100-step
battery-state Dijkstra on its own list of charging sites using landmarks.
Report earlier losses, if revisited, as development examples only.

## Whole-network energy comparison with RouteE

Freeze the analysis before running the external powertrain models.
The Michigan field outcomes and the planner's previous errors are
already known. The external model metadata and validation report have
been inspected.

* Use RouteE-Powertrain 2.2.0 and library revision
  `4fcbf7ddacb80a4fa7c1407d37157859887a401f`. Choose the speed and
  grade random forests for the 2016 Leaf 24 kWh and 2022 Model 3 RWD.
  These are the two matching model families in the catalog. Both
  differ from the planner presets. Leave the published outputs intact,
  including the physical ceiling and the 1.3958 adjustment factor.
* Evaluate every directed arc including turn copies. Supply actual
  link distance in miles, signed grade in percent and nominal mean
  speed in mph from the planner's noon travel times, including fixed
  delays. Compare normal and eco cruise on the same roads. Reuse an
  output only for identical features. Keep negative net energy.
* Report network and road-class energy per km, absolute differences
  per km and the share of directed km where the external estimate
  exceeds the planner's nominal 99.9% energy quantile. Also report
  differences on the links whose cruise speed changes, their total
  kWh change and the share of those km with opposite signs of change.
  Keep separate counts of negative predictions. These compare two
  models. No predicted quantity serves as measured consumption.
* Evaluate both Leaf estimates on the same 320 Michigan fragments and
  the same paths as the earlier field check, using the local departure
  hour. Report mean absolute error, signed bias, p95 absolute error
  and aggregate kWh for the 92 later fragments. Repeat the test on
  trips within 10% of observed distance. Use all 228 earlier fragments
  to fit one additional scale per model by total observed kWh divided
  by total predicted kWh. Compare both scaled and unscaled models on
  both test subsets. Retain the constant measured rate per routed km
  from training as a reference. No refitting of the shipped presets.

## Distance to a replacement after a charging outage

The [survey of charging access](../north-america/charger-access.json) is
known. Freeze these rules before looking at replacement distances.
[Rempel et al.](https://doi.org/10.1177/00187208231215242) measured
individual port functionality. Their observation motivates checking
alternatives. A port failure rate cannot tell us whether every connector
at a North American site is unavailable.

* Consider every junction selected for public DC charging, once per DC
  connector. Simulate an outage of the preferred site there immediately
  before entering its driveway. Start at its road junction. Suppress the
  failed ID, records at that junction and nearby aliases under the same
  rule as the planner. Compare compatible DC alone with DC plus the
  selected vehicle's 6.6 kW Level 2 option. Keep the planner's existing
  site preference at shared junctions.
* Find the nearest replacement within 20 km by directed road distance
  plus the replacement driveway. Break distance ties by junction ID.
  Report counts within 2, 5, 10 and 20 km. Validate every selected
  path and compare the distances with full-inventory, bounded Dijkstra
  for the first junction and every 250th thereafter in increasing
  junction order per connector. Include origins without a replacement.
* At 10 km, ask whether the nearest route fits the planner's modeled
  diversion energy at 99.9% confidence, using the normal profile and
  the minimum-energy profile on the same roads for each vehicle.
  Start with precisely the 10 km allowance. Keep the unused portion
  reserved. No extra cabin load. A negative result leaves open the
  possibility of another route or different replacement.
* Use the same outage origins for both supplies. Publish counts by
  origin cell, connector, vehicle and inventory. Separate AC and DC
  replacements. This first-leg check excludes stop duration, remaining
  route, elapsed time, cost and any further failures. It does not measure
  successful reroutes or justify an automatic detour.

## Replanning after the first station fails

The replacement-distance survey cannot assess the onward trip.
We have seen the CCS distance counts and the earlier intercity results.
Before running a whole-trip incident test, fix these choices.

* Use the 20 [earlier intercity pairs](trips.csv) and all four profiles.
  Plan at 80% charge, local noon, neutral risk, €0.80/min, DC sites and
  no stop limit. Use the standard search with shortcuts and landmarks.
  Allow 10 additional km, 20 extra expected minutes and €5 extra cash.
  These are the example tolerances in the Kelso demonstration. Count
  unsuccessful requests and direct journeys separately.
* For each winning itinerary with charging, fail the first planned
  site at its mapped road junction, before the driveway. Set the observed
  battery to starting energy less nominal road demand so far. Use expected
  elapsed driving minutes to that junction. Re-evaluate the original
  remaining plan from the same state, including the first driveway
  and planned session, to establish the remaining time and cash budgets.
  Keep conditional visits and flag any infeasible original continuations.
* Strict mode must alert. In flexible mode call the same incident solver
  as the CLI. Check every returned route for road continuity, connector
  and outage exclusions, energy confidence, time, cost and distance
  overruns. Compare with a second flexible search allowing 6.6 kW Level 2
  sites at the time of the incident, using the same initial conditions
  and budgets. Report successes, alerts and losses on paired requests.
* This is a deterministic stress test under the simulator. No charger
  uptime, failure probability or real driver's battery state is inferred.

## US and Canadian ID.4 road trip

[David Carlson's 2023 EV trip data](https://doi.org/10.5281/zenodo.10373452)
describe one 2022 Volkswagen ID.4 with 77 kWh usable. We checked the
source notes, schema, examples of field formats, vendor counts and missing
values. Of 59 rows, 24 have duration, target, peak and energy fields.
The following choices precede any prediction or error calculation.

* Interpret the two switched unit labels by their definitions. The
  maximum charging **rate** is in kW and **energy dispensed** is in kWh.
  Use complete public sessions with positive durations, rates and energy.
  Treat the vendor target as the ending SOC and subtract 95% of the
  delivered energy to infer starting kWh. Reject targets outside (0, 100]
  or inferred starts outside the pack. No inferred start is a measurement.
* Compare the warm ID.4 curve at 350 kW to constant peak power (140 kW).
  Use the same energy for both. Repeat with the recorded maximum power as
  a ceiling on both models. This latter diagnostic uses information from
  after the stop. Do not include queue or connection time in predictions
  of vendor duration. Report mean absolute error, signed bias, p95 absolute
  error, sums and paired outcomes.
* In file order use the first half of accepted sessions, rounded down, to
  fit the median predicted-to-reported duration ratio capped at 1. Compare
  the resulting derating with the warm curve and constant peak on the
  later half, without observing maximum power at prediction time. Keep
  presets unchanged. These repeated sessions are from a single vehicle.
* Consider consecutive rows in the source with named public vendors, the
  same charge date, a vendor end time followed by a vendor start time
  and positive elapsed UTC time using the local zones. Route from one
  public charger to the next by nominal fastest driving time at departure
  using the same OSM network, terrain, calibrated limits and landmarks.
  Require both endpoint snaps within 600 m and at least 5 km routed.
  Compare time and p95 to the full inter-session gap, which can include
  parking, queues, errands or other stops. No GPS path is available.
* For pairs where both charging sessions also pass the energy filters,
  subtract the next inferred starting kWh from the previous ending kWh.
  Keep positive differences. Compare nominal road demand, a 2.2 kW added
  cabin load, and 77 kWh per 250 miles of road distance using the nominal
  range in the notes. Count how often the nominal 99.9% requirement covers
  that indirect estimate. Do not infer safety from this small sample.
* Exclude unnamed and private sites before any routing. Publish aggregates
  only. This study measures performance conditional on the specified
  decisions and cannot establish the optimality of the driver's route.

## Shortlisting stations by the vehicle's charging curve

The Leaf's Detroit–Louisville result was used in development. Its first
charger in Toledo had a shorter detour than a second site in the same
projected energy interval. The latter site required less energy on the
following leg, reducing time spent at high charge. Both chargers can
supply more than the Leaf accepts. An exploratory run kept both sites
and lowered the simulated cost. We fixed the following protocol before
running any of the [16 additional pairs](../taper.csv).

* Keep the original short access and high power choices. In each
  projected energy interval also try the two stations minimizing the
  detour plus time to add half a pack or 30 kWh, whichever is smaller,
  from 10% charge. Use the actual model curve and station limit. Retain
  the original candidates through refinement.
* Compare the preceding and enlarged searches on all 64 requests using
  the same four vehicle presets, 80% initial charge, unrestricted DC
  visits, 99.9% energy confidence, €0.80/min, neutral risk, local noon,
  terrain, calibrated limits, landmarks, shortcuts, adaptive speed,
  direct station links, 1% charging steps and 60 extra driving minutes
  per candidate site. Include both cross-border pairs. No border delay
  model applies.
* Compare against the independent 100-step battery-state Dijkstra, using
  landmarks on the same roads. Score all methods with 4,096 draws and
  seed 42. A difference within €0.01 is a tie. Count feasibility for
  both, either or neither. Also compare planner choices on the second
  seed 17819. Report time percentiles including failures.
* Revisit the 96 earlier requests and four development losses separately.
  Preserve the previous candidate scores and report remaining losses.
  These repeated cases are development evidence.

## Continental trips at 20% initial charge

The 80% geographical trial exercised comparatively few charging stops.
Repeat all 2,539 pairs and four vehicles at 20% initial charge with DC
alone and with compatible Level 2 at 6.6 kW. Keep the standard search,
terrain, calibrated limits, landmarks, local noon, 4,096 draws, both
simulation seeds, neutral risk, €0.80/min, 99.9% modeled energy confidence
and no stop limit. Use the same road pairs and skip repeating the road
Dijkstra benchmark. Report changes in feasibility, trips using AC, gains
in generalized cost, ties within one cent and losses. Include failures.
The comparison is conditional on the station inventories and simulator.

## Continuous versus discrete charging targets

Use the [16 taper pairs](../taper.csv) as a development set. Their
ordinary planner results are known. Before computing gradients, fix
the following comparison. The road solver, stations, speed choices and
visit count remain fixed during refinement. A differentiable relaxation
cannot substitute for choosing a legal road path.

* Take the highest ranked plan from the expanded 60 minute station
  search, with adaptive speeds, station links and joint 1% charging
  steps. Reproduce the saved scores before refinement. Include failures
  and count trips with fewer than two visits separately.
* For each eligible plan minimize a fixed-route estimate of expected
  charging cost and time, including session overhead. Use 64 equally
  weighted quantiles of the shared energy multiplier up to the requested
  confidence. Carry surplus energy across all visits. Keep each target
  between the leg's required energy and usable capacity. The last visit
  only needs the minimum. Compare projected gradient descent from the
  planned targets to the original plan and to the same proposal rounded
  to the nearest 1% of capacity and projected onto the feasible interval.
  The latter isolates how much a continuous target matters.
* Re-evaluate the exact target and rounded target separately through
  the full simulator on seed 42. Record raw scores even when a proposal
  loses. Compare the better of each proposal and the original with the
  original on seed 17819, without reranking. A difference within one
  cent is a tie. Report optimization time separately from planning,
  changes in generalized cost, charging minutes and any failures. This
  test measures local refinement of a discrete plan, with no claim of
  global optimality.
