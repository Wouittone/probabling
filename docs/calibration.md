# What the EV model has been tested against

The checks below measure different things. Reconstructing a published curve
checks the integrator. Laboratory sessions test whether taper is important.
Vehicle labels test energy scale. Historical freeway observations test a
delay distribution. None measures current trip reliability at a named
charger. The planner is a research prototype.

The current [weather and power model](weather.md) adds uncertainty to
the nominal curves and effective road loads below. The [chronological
checks](weather.md#what-the-field-data-show) report standard deviations,
forecast errors and tail coverage for energy and charging together.
Earlier results on this page refer to the original model and its
controlled sensitivity tests unless specified otherwise.

## Charging duration

The four presets pair a usable pack with an approximate warm-pack DC
acceptance profile. The links go to the corresponding EVKX estimated
charging tables. The power knots in [charging.py](../src/probabling/charging.py)
approximate these tables. They represent particular model variants, so
software revisions, different cells, thermal conditions and regional trim
differences matter.

| Preset and reference | Usable kWh | Default connector | Peak kW | 10–80% min | 80–100% min |
| --- | ---: | --- | ---: | ---: | ---: |
| [ioniq5](https://evkx.net/models/hyundai/ioniq_5/ioniq_5_long_range_2wd/chargingcurve/) | 74 | CCS1 | 233 | 16.29 | 19.32 |
| [model3](https://evkx.net/models/tesla/model_3/model_3_long_range_my2024/chargingcurve/) | 75 | NACS | 249 | 32.49 | 32.52 |
| [id4](https://evkx.net/models/volkswagen/id.4/id.4_pro/chargingcurve/) | 77 | CCS1 | 140 | 27.71 | 30.99 |
| [leaf](https://evkx.net/models/nissan/leaf/leaf_40_kwh/chargingcurve/) | 36 | CHAdeMO | 46 | 55.78 | 185.07 |

At a fixed station, let s be fractional SOC, C usable kWh, P(s) linearly
interpolated connector kW, a the acceptance factor and L the smaller of the
station and user power limits. The charging minutes from x to y are

~~~text
60 C ∫[x,y] 1 / (0.95 × min(a P(s), L)) ds
~~~

Insert the intersections with L before integrating. Each linear piece uses
a logarithm or the constant-power limit. The elapsed time is a difference
of cumulative times. Splitting a session at any intermediate SOC therefore
gives the same plug time. The automated tests verify this property, both
directions of a crossing and monotonicity under station derating. This is
the charging-function shift property in Baum et al.,
[Shortest Feasible Paths with Charging Stops for Battery Electric Vehicles](https://doi.org/10.1287/trsc.2018.0889)
([full text, §2](https://arxiv.org/abs/1910.09812)). That paper also
motivates keeping labels with different remaining energy. Our bounded
search cannot inherit the optimality guarantee of exact CHArge.

At 350 kW all eight interval durations differ by less than 1% from the
EVKX table differences. This is a reconstruction check using the same
source. It is especially important to inspect taper near full SOC. For
example, the Leaf estimate at high SOC is very sensitive to a few kW.

### Independent laboratory comparison

Vartak and Thurston's [Argonne EV Profile Capture 2025](https://doi.org/10.2172/3012171)
reports anonymous preconditioned and soaked sessions. Table 8 gives 39.8
to 143.0 minutes for 10–100% across 18 light-duty vehicles. Our warm
estimates span 35.6 to 240.9 minutes. The Ioniq 5 and Leaf fall outside the
reported fleet range, at opposite ends. There is no confirmed identity
match to any preset.

For each of our curves, divide average DC input power during 10–80% by
peak power. The median of those four ratios is 0.7411. Transfer only this
number to the 12 usable nominal 10–80% lab records. Given DC energy E and
rounded peak power P from the appendix, compare 60 E / P with
60 E / (0.7411 P) against the reported duration. This conditions on knowing
the amount delivered, so it tests the charging shape independently of the
consumption model.

| Minutes of absolute error | Constant peak | Median taper |
| --- | ---: | ---: |
| Mean | 15.78 | 9.67 |
| Worst | 60.80 | 48.50 |
| Mean absolute percentage error | 35.35% | 19.55% |

The taper estimate was closer on 11 of 12 records. The remaining large
errors argue for vehicle-specific curves and direct measurement before
using a predicted stop duration for travel. The sample is too small to
infer a universal rate. [Data selection](../benchmarks/README.md) gives
the inclusion criteria and source details. See [results](../benchmarks/laboratory.json).

The seven paired cold-soak and nominal tests have a median 10–80%
average-power ratio of 0.623, ranging from 0.376 to 1.327. Use
`--legacy-model --power-factor 0.62` to reproduce a uniform derating.
The current model instead uses 23 °C and −7 °C as thermal anchors.
An explicit `--power-factor` multiplies the temperature response.
The factor multiplies pack acceptance before applying the station cap.
This sensitivity test does not model battery heating or automatically
predict a vehicle's response to −7 °C.

### El Prix charging tests by vehicle family

The Norwegian Automobile Federation (NAF) publishes summer and winter
charging tests with readings at specified SOC values. We compared the
four **unchanged** presets to the structured measurements on these model
pages through 2025. The comparison covers 15 sessions in Norway, including
14 with an elapsed time and 224 positive power readings. These cars are
from the same families. Model year, pack, thermal state, connector,
market, drivetrain and charging hardware can differ.

| NAF vehicle family | Timed tests | Constant peak MAE (min) | Preset MAE (min) | Preset bias (min) | Preset power MAE (kW) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Ioniq 5 LR](https://www.naf.no/bilguiden/bilmodell/hyundai-ioniq-5) | 4 | 9.31 | 7.03 | −7.03 | 56.44 |
| [Model 3 Long Range](https://www.naf.no/bilguiden/bilmodell/tesla-model-3) | 6 | 17.93 | 1.54 | +1.26 | 18.47 |
| [ID.4 77 kWh](https://www.naf.no/bilguiden/bilmodell/volkswagen-id-4) | 2 | 10.68 | 7.29 | −7.29 | 23.08 |
| [Leaf 40 kWh](https://www.naf.no/bilguiden/bilmodell/nissan-leaf) | 2 | 11.91 | 9.31 | +9.31 | 8.64 |
| All | 14 | 13.57 | 5.04 | −1.18 | 27.94 |

Use the starting SOC and final 80% in each structured record, the preset
capacity and a nonbinding 350 kW cap. Bias is predicted minus recorded
minutes. The curve gave a smaller absolute timing error in 13 of 14
sessions. On the eight with a reported 10–80% window, MAE was 5.40
minutes against 13.54 at constant peak. Over the common 5% SOC samples
from 10% through 80%, power MAE fell from 86.06 to 27.94 kW. One Model 3
test lacked elapsed minutes and had one zero reading. Its other 14
readings enter the power comparison.

The largest time error was the January 2020 Leaf test. The model
predicted 56.28 minutes against 41 for 9–80%. The page's prose also
describes 40 minutes from 9 to 79%. Some other pages round times
differently or describe different start levels. We consistently use the
structured fields. The January 2022 Ioniq 5 showed the largest
underestimate, 16.29 minutes against 29. A warm battery at high power
cannot be assumed.

Ten sessions had at least one earlier timed test from the same
family. For each of them we calculated the median predicted-to-observed
time ratio on strictly earlier dates, capped it at one and applied it
through `--power-factor`. On these ten, MAE fell from 4.01 to 2.48
minutes, with a worst error of 10.02 minutes. Only four predictions
used a factor below one. This exploratory result does not justify
changing the defaults. The Norwegian measurements cannot establish
accuracy at North American chargers.

See the [selection rules](../benchmarks/holdout/README.md#vehicle-specific-charging-cross-check),
[measurements and errors](../benchmarks/elprix.json) and
[calculation](../scripts/continent/elprix.py). The script verifies a
digest of the selected numerical records and identifiers. It caches
the four source pages locally. Changes to live pages may require a new
review.

### ID.4 road trip across the US and Canada

David Carlson's [2023 EV trip data](https://doi.org/10.5281/zenodo.10373452)
(CC BY 4.0) record a 2022 Volkswagen ID.4 with 77 kWh usable. On its
**24 complete charging sessions**, the warm-pack taper improved on a
constant 140 kW prediction every time. It still **underestimated every
duration**, by 14.37 minutes on average. The car, weather, thermal history
and charger mix may differ from other trips.

The [protocol](../benchmarks/holdout/README.md#us-and-canadian-id4-road-trip)
was fixed after checking the field formats and missing values. We excluded
nine private or unnamed records and 26 with incomplete session information.
The source describes maximum power and energy dispensed with their unit
labels reversed. We interpreted the maximum as kW and the delivered amount
as kWh. We treated the vendor target as the ending SOC and subtracted
95% of the dispensed kWh to infer the initial pack energy. The actual
SOC and losses were unobserved. These comparisons condition on energy
delivered. They exclude connection overhead and queues.

For the warm curve, the charger limit is 350 kW. The two rows using the
measured maximum additionally cap power at the peak **recorded during
that session**, a quantity unknown in advance. Bias is predicted minus
vendor minutes. The p95 is the 95th percentile of absolute errors.

| Model | Total minutes | Mean bias | MAE | p95 |
| --- | ---: | ---: | ---: | ---: |
| All 24 sessions, 958 min recorded | | | | |
| Constant peak | 445.89 | −21.34 | 21.34 | 29.41 |
| Warm curve | 613.11 | −14.37 | 14.37 | 22.58 |
| Constant peak capped at measured maximum | 765.90 | −8.00 | 8.00 | 15.57 |
| Warm curve capped at measured maximum | 836.49 | −5.06 | 5.06 | 8.45 |
| Later 12 sessions, 501 min recorded | | | | |
| Constant peak | 218.57 | −23.54 | 23.54 | 32.62 |
| Warm curve | 311.72 | −15.77 | 15.77 | 24.15 |
| Curve scaled from the earlier 12 | 497.88 | −0.26 | 6.81 | 16.20 |

On the first 12 sessions, the median ratio of warm to reported minutes
was 0.62609. Using `--power-factor 0.62609` improved 11 of the later
12 predictions against the warm curve, with one loss. Against the
constant peak it improved all 12. Capping both models using observed
peak power on all 24 sessions gave 18 improvements for the curve and
six ties. The fitted factor captures both car and station effects.
Applying it at an already limited charger can give different results.
This single-vehicle fit leaves the default curve unchanged.

#### Time and battery use between stops

We used only consecutive entries with identified public vendors. Of 58
adjacent pairs, 13 included private or unnamed sites, ten of the remainder
crossed dates, 13 lacked a required timestamp and one lacked an unambiguous
positive interval. Convert each vendor time in the site's own zone to UTC.
For the remaining **21 pairs** we routed 4,136.0 km on the continental graph.
The largest snap distance was 139.4 m. We used the nominal fastest road
at the first session's end, the normal cruise policy and a full pack to
isolate the modeled drive. This excludes charger driveways.

The gaps from one charge ending to the next beginning totaled 3,483 min.
Predicted drives totaled 2,824.29 min. MAE was 44.33 min and 13 of 21 gaps
fell within the simulated p95. The gaps can include unobserved stops and
waiting. The traveled paths are unknown, so a gap does not measure drive
time alone.

Ten pairs had sufficient charge data at both ends. Subtracting inferred
arrival kWh from the previous target gives 434.15 kWh used over 2,168.86
routed km. The driver's nominal range of 250 miles implied 415.08 kWh
(4.89 kWh MAE per leg). The planner predicted 461.03 (6.99 MAE), rising
to 508.81 (8.72 MAE) at an extra 2.2 kW of cabin power. All ten indirect
estimates fit the modeled 99.9% requirement. The small sample and inferred
SOC prevent drawing conclusions about the actual tail.

The [script](../scripts/continent/id4_field.py) checks source hashes
and writes only [aggregate results](../benchmarks/north-america/id4-field.json).
After building the [graph and landmarks](north-america.md#build-the-network),
run `uv run --locked --group continent python scripts/continent/id4_field.py`.
The original data stay in the ignored local cache.

## Speed and energy

For speed v in km/h and u = v / 1.609344 in mph, the flat-road model is

~~~text
force in N = 4.448221615 (A + B u + C u²)
battery kWh/km = force / (3600 × 0.90) + 0.7 / max(v,10) + offset
~~~

The force coefficients come from the US EPA's
[2024 test car workbook](https://www.epa.gov/system/files/documents/2025-05/24-testcar-2025-05.xlsx).
The inputs are the target road-load coefficients in configuration 0.
The model assumes 90% traction efficiency and 0.7 kW accessories. Fixed
junction delays add accessory energy. The choice of speed as an explicit
decision is motivated by the effect on highway range studied by
[Wager, Whale and Bräunl](https://doi.org/10.1016/j.rser.2016.05.060).
The flat-road model omits grade, wind, payload changes, cabin heating and
battery degradation. The continental graph can add gravitational work and
limited downhill regeneration as described below.

| Preset | EPA test vehicle ID | Canadian rating row, model year 2024 |
| --- | --- | --- |
| ioniq5 | NE-U267EA136R | IONIQ 5 Long Range |
| model3 | 3D224-649671 | Model 3 Long Range AWD |
| id4 | VW316640473 | ID.4 Pro |
| leaf | KWB115 | LEAF SV |

City and highway offsets match the mean difference from
[Natural Resources Canada battery-electric ratings](https://open.canada.ca/data/en/dataset/98f1a129-f628-4ce4-b24d-6f16bf24dd64),
using 40 and 100 km/h as proxies. We assume 90% grid-to-pack efficiency
to convert wall energy. With each vehicle withheld in turn, mean absolute
percentage errors were **5.14% city and 2.94% highway**, worst 7.41%.
These are four label comparisons, with related test procedures across
countries. They cannot establish accuracy on mountain passes, or support
a claim that the assumed 8% log-scale energy spread covers the true tail.
Contains information licensed under the
[Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada).

### Road-level comparison with RouteE

We applied the Leaf and Model 3 RouteE-Powertrain forests to
[every directed road link](../benchmarks/north-america/routee/README.md#whole-network-comparison).
The two models agree on aggregate savings from slower cruising, but the
planner predicts 19.11 versus 11.20 Wh/km saved for the Leaf and 12.34
versus 3.55 for the Model 3 on roads where speed changes. Differences
are especially large at low speeds. These families differ in model year
or trim. We retained the road-load coefficients and checked both models
against [observations in Michigan](#battery-and-trip-measurements-in-michigan).

### Constant-speed tests in Arizona

[Shirk and Wishart (2015)](https://doi.org/10.4271/2015-01-1190)
measured four 2012 Nissan Leafs on a closed track in Arizona, including
trials at 45, 60 and 70 mph after 50,000 miles of use. Two cars had
previously used AC Level 2 charging and two had used DC fast charging.
At 45 mph, dividing discharged energy by driven distance in
[Table 2 of the preprint](https://www.osti.gov/servlets/purl/1236824)
gives 201–208 Wh/mile when new and 187–206 Wh/mile after 50,000 miles.
The newer Leaf preset predicts 224 Wh/mile on a flat uninterrupted
highway at this speed.

To compare the **effect of changing speed**, start with each group's
measured 45 mph range in Figure 18. Multiply it by modeled consumption
at 45 mph divided by consumption at the test speed. This assumes equal
usable energy across speeds and cancels differences in pack size. The
constant-consumption comparison keeps the measured 45 mph range.

| Charging history | Observed 45 mph range | Observed / modeled at 60 mph | Observed / modeled at 70 mph |
| --- | ---: | ---: | ---: |
| AC Level 2 | 82 mi | 55 / 61.4 mi | 44 / 50.9 mi |
| DC fast charging | 70 mi | 51 / 52.4 mi | 41 / 43.5 mi |

Mean absolute error across the four higher-speed comparisons fell from
28.25 miles for constant consumption to 4.30 miles for the speed model.
All four predictions still overestimated remaining range. These are
rounded group means on older cars. They give little evidence about the
tails of individual trips or the effect of charging history. The tests
do not change the preset. Run `python scripts/continent/track.py` in the
activated environment to regenerate the [comparison](../benchmarks/track.json).

### Heating and cooling

[Seo et al. (2025)](https://doi.org/10.1016/j.enconman.2025.119493)
measured a Leaf and a Bolt in a thermal chamber. At −7 °C they report
steady cabin heating loads of 2.2 and 2.8 kW respectively. During initial
warm-up the load was about 3.8 kW. At −18 °C it reached 4–5 kW.
See [section 3.2 and Figure 9](https://www.osti.gov/servlets/purl/3017074).
Both vehicles differ from the presets. The experiments also found a
4–8% loss of usable battery energy at −18 °C. Cabin load alone cannot
explain the full reduction in range.

Use `--hvac-kw` for a constant battery-side heating or cooling load
above the ordinary 0.7 kW of accessories. Multiply the additional kW
by nominal driving hours, including fixed waits and the mean congestion
delay at the departure hour. The latter is held fixed to give the road
search and the probability calculation the same additive energy model.
Add this energy before the downhill credit limit, consumption multiplier
and energy uncertainty. Station driveways use 15 km/h and the distance
allowance uses the same 125 km/h assumption as the original model.

No extra load is applied while parked at a charger. Unexpected traffic
delays, slow diversions and queues with heating on can therefore lead
to underestimates. Choose `--capacity` and starting `--soc` for the
usable pack under the conditions being modeled. Battery preconditioning,
warm-up dynamics and automatic weather forecasts are outside this model.

### Transfer to 2025 and 2026 models

This check keeps the city and highway offsets from the four 2024 cars
fixed. It substitutes target road-load coefficients from the EPA
[2025](https://www.epa.gov/system/files/documents/2026-01/25-testcar-2026-01-21.xlsx)
and [2026](https://www.epa.gov/system/files/documents/2026-11/26-testcar-2026-11-24.xlsx)
test car workbooks. Use non-analytically derived, electric Multi-Cycle
Tests only. Match on model year, make and model, ignoring case and
punctuation except the trim marker `+`. Keep only one Canadian battery EV
rating and one distinct set of US coefficients per key. A name match
can still conceal different battery, wheel or equipment choices.

Of 304 US and 556 Canadian model-year keys, 71 matched and **44**
were unambiguous. For each, the road-load estimate uses the original
40 and 100 km/h proxies and 90% wall-to-pack efficiency. The constant
comparison uses the mean predictions of the four original presets,
16.225 and 20.000 grid kWh/100 km. Evaluate each retained model-year
equally.

| Metric on the 44 later labels | City | Highway |
| --- | ---: | ---: |
| Constant mean absolute percentage error | 22.10% | 16.33% |
| Road-load mean absolute percentage error | 13.48% | 4.09% |
| Labels closer with road load | 40 | 36 |
| Road-load mean signed error, kWh/100 km | −3.01 | −0.84 |
| Road-load worst absolute percentage error | 30.27% | 11.54% |

Keeping just the latest model year for each of the 36 distinct names
gave 13.14% and 4.30% mean absolute percentage errors. The model
systematically underestimated urban consumption on this panel. Constant
speed omits repeated acceleration and braking, and a single offset
cannot capture every trim. The labels are test-based estimates, with
no observations of trip-to-trip variability. These results do not
validate the energy tail or justify adding a vehicle by changing only
battery size.

[Inputs and predictions](../benchmarks/transfer.csv) and [aggregate
errors](../benchmarks/transfer.json) can be regenerated with
`uv run --locked --group continent python scripts/continent/transfer.py`.
Contains information licensed under the
[Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada).

### Acceleration and braking on EPA schedules

The city bias prompted an additional check of how well road load and
mass transfer to other vehicles. [Fiori, Ahn and Rakha (2016)](https://doi.org/10.1016/j.apenergy.2016.01.097)
motivate a power-based model that accounts for braking. We use a
simplified work balance with the EPA's one-second [urban and highway
speed traces](https://www.epa.gov/vehicle-and-fuel-emissions-testing/dynamometer-drive-schedules).
The UDDS covers 11.99 km in 1,369 seconds and the highway schedule
covers 16.51 km in 765 seconds.

On each interval interpolate speed linearly. Integrate road-load force
times speed with Simpson's rule, then add the change in kinetic energy
using the equivalent test weight. Divide positive wheel work by 0.90
and multiply negative work by 0.60. Add 700 J of auxiliary load for
every second, including stops. Convert pack energy to grid energy using
90% efficiency. These two schedules alone omit other test conditions
and adjustments used for published ratings.

For each schedule, estimate one correction by averaging the four 2024
ratios of published rating to calculated consumption. The multipliers
are 1.084 city and 1.322 highway. With each of those four cars withheld
in turn, mean absolute percentage error was 4.25% and 3.47% respectively.
The [calculation](../scripts/continent/drive_cycles.py) and the model
year 2027 comparison were fixed in commit `f2b011a` before computing
the additional results.

The new comparison requires an unambiguous test weight as well as a
single set of road-load coefficients. The 2027 workbook includes models
already present in earlier years. The unfamiliar-name subset excludes
the names in the four-car calibration and in the 2025–26 comparison.
The 2022–23 [EPA workbooks](https://www.epa.gov/compliance-and-fuel-economy-data/data-cars-used-testing-fuel-economy)
had no Multi-Cycle Test rows. A separate analysis required both electric
charge-depleting UDDS and highway records with the same coefficients and
weight, matched to a unique Canadian battery EV rating.

| Model years | Labels | Fixed-speed error, city / highway | Unadjusted cycle error | Adjusted cycle error |
| --- | ---: | ---: | ---: | ---: |
| 2025–26, previously inspected | 44 | 13.48% / 4.09% | 14.21% / 24.69% | 7.61% / 2.96% |
| 2027 | 26 | 15.40% / 5.60% | 15.62% / 25.07% | 9.66% / 3.23% |
| 2027, unfamiliar names only | 15 | 17.65% / 6.65% | 16.98% / 25.35% | 10.84% / 3.34% |
| 2022–23, paired tests | 69 | 16.14% / 7.92% | 17.95% / 25.97% | 12.26% / 7.16% |

Errors are mean absolute percentages across model years. The comparison
changes the correction method as well as the speed trace. It cannot
isolate the effect of braking. For 2027 the adjusted predictions were
closer on 24 of 26 city labels and 18 of 26 highway labels. Resampling
make/model names with replacement 10,000 times gave a 95% percentile
range for the city error change of −7.49 to −3.84 percentage points.
For the earlier paired tests, the highway range included zero
(−2.73 to +0.34 points). These ranges describe variability within the
matched panel. Selection and trim mismatches remain possible.

The planner retains speed-dependent road costs. A prescribed speed trace
cannot directly predict a driver's future acceleration on each road.
The test also does not establish real-world battery reliability. See
[per-vehicle results](../benchmarks/cycles.csv) and [grouped errors](../benchmarks/cycles.json).
Reproduce both with `uv run --locked --group continent python scripts/continent/drive_cycles.py`.

### Terrain sensitivity

The optional [NOAA ETOPO 2022 surface grid](https://doi.org/10.25921/fd45-gt74)
provides EGM2008 heights at 30 arc-second spacing. The importer bilinearly
interpolates grid centers at each junction, takes the height difference
and divides by road distance. It stores grades in m/km, rounded to the
nearest integer and clipped to ±127. The source includes the seafloor.
Clamping negative pixels to zero before interpolation reduces coastal
artifacts and also flattens below-sea-level land.

For test mass m in kg, gravity g = 9.80665 m/s² and signed rise h in m,
the change in battery kWh is

~~~text
uphill       m g h / (3,600,000 × 0.90)
downhill     max(−0.75 × moving flat-road kWh, 0.60 m g h / 3,600,000)
~~~

The masses from the EPA test configuration are 2,041 kg for the Ioniq 5,
1,928 kg for the Model 3, 2,268 kg for the ID.4 and 1,758 kg for the Leaf.
The 60% recovery and 75% credit bound are modeling choices. The bound
ensures a positive driving cost on every arc, so a standard additive
shortest-path lower bound remains valid. It understates regeneration on
long descents and cannot represent net battery gain. The grid can miss
short hills or assign ground elevation to a bridge or tunnel. Compare the
same request with `--flat` to quantify sensitivity. The grade model has no
terrain-matched vehicle observations in this release.

## Missing speed limits across North America

The compiler found numeric caps on 16,148,079 of 116,947,851 directed
links. The other 100,799,772 retain an explicit assumed-speed flag.
The [calibration](../scripts/continent/limits.py) groups links by
one-degree cell, road class and ramp status. It estimates a discrete
distribution of limits for each class and ramp status over the whole
network, adding one observation at the class default. Each local
histogram then receives 50 observations distributed according to that
prior. The planner uses the smaller of the class default and the local
10th percentile wherever the cap is missing. This favors lower estimates.
The [graph audit](../benchmarks/north-america/audit.json) checks that
the fit preserved every explicit cap and never raised an assumed cap.

The production of `fitted.bin` uses four training folds and one test fold,
organized by OSM way ID modulo five. The separate
[cross-validation](../scripts/continent/check_limits.py) rotated the test
fold through all five values, refitting both priors and local distributions
each time. Each label was predicted once, with all directions and turn
copies of the same way withheld. Fold zero reproduced the original fit.
The additional cold-start comparison also removed every training
observation from the test link's cell, then used the conservative cap
from the remaining class prior. The cross-validation leaves the graph
and its index untouched.

| Held-out prediction | MAE km/h | Above limit | More than 10 km/h above | 10th percentile loss km/h | Above limit by distance |
| --- | ---: | ---: | ---: | ---: | ---: |
| Class default | 12.32 | 31.62% | 9.81% | 3.72 | 14.88% |
| Local median | 7.78 | 24.69% | 12.91% | 3.79 | 12.61% |
| Local 10th percentile | 13.09 | 3.88% | 1.47% | 1.69 | 1.89% |
| Planner's conservative cap | 15.12 | 3.80% | 1.30% | 1.83 | 1.82% |
| Conservative cap without local labels | 18.08 | 6.00% | 1.53% | 2.24 | 2.94% |

The first four measures give equal weight to each directed link. The
last weights by directed length including turn copies. Following
[Gneiting (2011)](https://doi.org/10.1198/jasa.2011.r10138), the quantile
loss charges 0.9 per km/h above the label and 0.1 per km/h below it.
The median minimized absolute error here, but had the highest share of
overestimates greater than 10 km/h. The extra class ceiling reduced
large overestimates slightly at the cost of more underestimates.

The OSM tags are an imperfect reference. A recorded cap can be out of
date. A missing tag can follow a different pattern from tagged roads.
Only 1,881 of 2,539 occupied cells contain any numeric labels. A low
overestimate rate cannot establish legality on the other roads. The
results are available [by fold](../benchmarks/north-america/limit-folds.json)
and [by cell](../benchmarks/north-america/limit-folds.csv.gz). Reproduce
them after the [graph build](north-america.md#build-the-network) with

```sh
uv run --locked --group continent python scripts/continent/check_limits.py
```

## Travel-time uncertainty

Yu, Yin and Zhu describe the [PeMSD7 sensor panel](https://arxiv.org/abs/1709.04875)
in their 2018 STGCN paper. We use its large dataset of 1,026 Caltrans
District 7 freeway sensors, with 5-minute readings on 44 weekdays in May
and June 2012. The method here is a hierarchical histogram model. A sensor's
reference speed is its training-window 90th percentile. The observed ratio
is the larger of 1 and reference speed divided by observed speed.

1. Fit a point mass at free flow and 64 log-spaced bins up to 32. Use
   training means within bins. Smooth hourly counts towards a pooled prior
   with the equivalent of two days of data.
2. Fit local sensor-hour probabilities using the Dirichlet posterior
   predictive distribution `(counts + mass × prior) / (n + mass)`.
   Use the first 15 May weekdays to estimate the reference speeds and
   priors. Select the local prior mass on the other eight May weekdays by
   minimizing squared CDF errors, equivalent for model selection to the
   discrete ranked probability score. The best grid value was 24.
3. For each of those eight days' observations y, compute F(y−). Its
   empirical 95th percentile, 0.96407, becomes the unadjusted CDF cutoff
   mapped to 0.95. Use linear interpolation above 0.80 and preserve the
   lower CDF. Refit the histograms using all 23 May weekdays.
4. Evaluate on all 21 June weekdays. The event used for the Brier score
   is a ratio at most 1.5. Lower scores are better. For background see
   [Gneiting and Raftery on proper scoring rules](https://doi.org/10.1198/016214506000001437).

| Model | Ratio MAE at median | Brier | p95 coverage |
| --- | ---: | ---: | ---: |
| All hours pooled | 0.3233 | 0.1341 | — |
| Hour of day | 0.2993 | 0.1098 | 94.35% |
| Sensor and hour | 0.2044 | 0.0660 | 90.47% |
| Sensor and hour with tail adjustment | 0.2044 | 0.0660 | 93.09% |

The adjustment was explored after inspecting June undercoverage. Its
parameter is fitted entirely on May. A further untouched period would
strengthen the test. Training uses 6,796,224 windows and evaluation uses
6,205,248. Adjacent readings are correlated. The adjusted local p95 still
covers fewer observations than the intended 95%. The road planner uses the hourly prior where
there are no recent local aggregates. Scaling the freeway prior to other
roads and coupling regions by Gaussian draws are modeling assumptions.
No continent-wide trip observations were used to validate those assumptions.

A deadline is a probability constraint in the spirit of
[Samaranayake, Blandin and Bayen](https://doi.org/10.1016/j.trc.2011.05.009).
Here the decision is between precomputed plans with target-SOC charging.
An adaptive optimal routing policy over all future traffic states would be
a different optimization problem.

## Battery and trip measurements in Michigan

Oh, LeBlanc and Peng published [Vehicle Energy Dataset](https://doi.org/10.1109/TITS.2020.3035596)
([paper](https://arxiv.org/abs/1905.02081), [Apache 2.0 data](https://github.com/gsoh/VED)).
The three pure EVs were 2013 Nissan Leafs with 24 kWh packs. The measured
battery signals and speeds allow an independent check against the newer
40 kWh Leaf preset. The mismatch in model year, capacity, HVAC load and
operating conditions limits transfer.

[The field check](../scripts/continent/field.py) reads only the battery EV
rows. The original authors cropped trip ends and restricted the area around
Ann Arbor, Michigan. A fragment can cover only part of a journey. The
script integrates trapezoids over time at the reported cadence. Speed
gives km. Battery power is `−current × voltage / 1000` in kW, so
regeneration reduces net energy. It rejects nonpositive time increments,
gaps over 15 seconds, invalid sensor values, fragments shorter than 2 km
and nonpositive net draw. Of 504 fragments, 119 were too short and 64
failed cadence checks.

For the other 321 fragments, snap both endpoints within 250 m and route at
the nominal speed on the fastest modeled road path. The historical path
and the current map can differ. The primary comparison includes every
successfully routed pair. A second analysis retains only cases within 10%
of measured distance, as a sensitivity check. Device and trip keys and
coordinates are used in memory. Only aggregate comparisons are published.

Use observations before 1 July 2018 for fitting and evaluate on the later
period. Fit a normal distribution to log measured/predicted energy.
Transform its mean and standard deviation into `--consumption-factor` and
`--energy-sigma` for the local sensitivity case. Independently estimate the
mean and 95th percentile of the ratio of measured minutes to predicted
mean minutes. Compare with the default priors and a constant measured rate
per routed km. These local fits do not change defaults elsewhere. Even a
perfect result on this small panel would be insufficient evidence for the
99.9% reachability tail.

### What happened on the held-out drives

One fragment snapped to the same junction at both ends. The other 320
yielded directed paths, with 228 for calibration and 92 later fragments
covering 561.1 measured km for testing. The median temperature rose from
5.0 °C to 21.5 °C between periods. Median absolute distance error was
4.12%, and the p95 of the larger endpoint offset was 49.6 m.

| Forecast on the 92 later fragments | Time MAE (min) | Time p95 coverage | Battery MAE (kWh) | Battery p95 coverage | Battery 99.9% coverage |
| --- | ---: | ---: | ---: | ---: | ---: |
| Constant measured rate per km | 3.85 | — | 0.249 | — | — |
| Continental defaults | 2.93 | 65.2% | 0.303 | 84.8% | 90.2% |
| Local multiplicative fit | 7.80 | 96.7% | 0.457 | 98.9% | 98.9% |

Coverage counts fragments where observed minutes or kWh were at or
below the predicted quantile. The default mean travel time beat the
constant pace, and the constant energy rate beat the default energy
model. The default p95 time covered only 60 of 92 fragments. Nine
observations exceeded even the modeled 99.9% energy quantile.
**Do not interpret the requested reliability as a measured safety rate.**

Local scaling increased coverage at a substantial cost in mean accuracy.
The ratio fit is sensitive to small denominators, including trips for
which the shortest path poorly represents the drive. In the distance
sensitivity check, 173 earlier and 69 later fragments remained. The mean
time multiplier fell from 1.963 to 1.054. The default time and energy p95
covered 69.6% and 89.9% of those 69 cases. We retained the full comparison
and did not apply either local fit to other regions. See the
[aggregate measurements and fitted parameters](../benchmarks/field.json).

Temperature changes are one plausible source of distribution shift between
the two periods. [Yuksel and Michalek](https://doi.org/10.1021/es505621s)
found regional differences in EV efficiency and range associated with
temperature. These fragments cannot isolate that effect from trip selection,
different routes, historical sensor reporting or vehicle configuration.

### A second powertrain model on the same roads

We also applied the published RouteE-Powertrain Leaf forest to the
same 320 paths. On the 92 later fragments its mean absolute error was
0.292 kWh compared with 0.303 for the planner and 0.249 for a constant
local rate. The absolute p95 errors were 0.961, 0.935 and 0.708 kWh,
respectively. Both powertrain models overpredicted the total draw.
The Leaf years and battery sizes differ across all three sources.

Fitting a separate ratio of total measured to total predicted energy on
the 228 earlier drives increased both models' errors. This ratio differs
from the log-ratio fit above. The
[paired study](../benchmarks/north-america/routee/README.md#michigan-leaf-fragments)
also reports the subset within 10% of measured distance. It uses all 228
earlier drives for fitting in both comparisons.

### What a cabin load changes

The [cabin experiment](../scripts/continent/cabin.py) compares the same
320 road paths. It integrates heater and air-conditioning power in watts
over each drive. Observations from the drive itself are available only
after arrival and serve as a diagnostic. At departure, one estimate
interpolates steady power from [Seo et al.](https://doi.org/10.1016/j.enconman.2025.119493),
using the first outside temperature. A second averages the recorded
loads of **other** EVs in the same 5 °C band before July 2018, giving the
laboratory value the weight of ten drives. The
[protocol](../benchmarks/holdout/README.md) fixes the choices. The later
period holds out both time and vehicle for the local estimates. Earlier
drives can use later readings from other cars within the training period.
This is a follow-up on a previously examined dataset.

| Battery MAE in kWh | Drives | Default | Laboratory | Other vehicles | Measured after arrival |
| --- | ---: | ---: | ---: | ---: | ---: |
| All | 320 | 0.304 | 0.322 | 0.308 | 0.291 |
| At or below freezing | 54 | 0.494 | 0.327 | 0.320 | 0.320 |
| From July 2018 | 92 | 0.303 | 0.355 | 0.347 | 0.336 |
| Routed distance within 10% | 242 | 0.241 | 0.262 | 0.246 | 0.225 |

In the freezing group, two cars averaged 1.91 kW of cabin power. Both
estimates improved coverage at the nominal 99.9% energy quantile from
17 to 42 of 54 drives. Even measured cabin power covered just 43.
Across the 92 later drives, the estimated loads improved coverage from
83 to 89, while **increasing** average error. The model already
overestimated total battery draw in that period. These observations
support retaining `--hvac-kw` as a sensitivity control. They provide no
evidence for a universal temperature correction or a reliable 99.9%
tail. See [all four panels](../benchmarks/cabin.json) for power errors,
bias and quantile coverage.

### Can other vehicles improve local travel-time estimates?

We followed up the Michigan undercoverage with a separate traffic sample
from the same dataset. The three battery EVs were excluded from fitting
and quantile calibration. All other vehicles contribute only timing,
speed and endpoint data. The [experiment](../scripts/continent/local_traffic.py)
selects one quarter of trip keys by CRC32 and withholds a fifth of vehicle
IDs by another deterministic split. Each observation is a whole cropped
fragment. The time and distance checks are the same as for the EVs.

1. Use 2,088 routed fragments before May 2018 to estimate the median ratio
   of observed minutes to predicted minutes. Group predictions by modeled
   duration, modeled average speed and weekday commuting hours. Shrink
   each group median towards the overall median of 0.956 with the weight
   of 20 observations. Call this point correction f.
2. Score 580 May and June fragments by observed minutes divided by
   (f × predicted p95). Select the 552nd smallest score, where
   552 = ceil(0.95 × 581). The local upper estimate is
   1.898 × f × predicted p95. The point estimate is f × predicted minutes.
3. Test on later drives from the withheld vehicles and then on the same
   92 later Leaf fragments. Compare the mean absolute time error, the mean
   upper estimate, coverage and the 0.95 quantile loss. The loss charges
   0.95 minutes per minute late and 0.05 per minute early relative to the
   bound. A smaller value rewards useful bounds without favoring arbitrarily
   wide ones.

| Evaluation group | Model | MAE (min) | Mean p95 (min) | Coverage | Quantile loss (min) |
| --- | --- | ---: | ---: | ---: | ---: |
| 283 other drives | Continental | 2.63 | 10.22 | 77.0% | 1.38 |
| 283 other drives | Local | 2.56 | 18.82 | 94.7% | 1.30 |
| 92 EV drives | Continental | 2.93 | 10.52 | 65.2% | 1.94 |
| 92 EV drives | Local | 2.86 | 19.15 | 95.7% | 0.83 |

Coverage improved substantially at the price of wider allowances.
Average signed error on the EV panel worsened from −1.78 to −2.11
minutes. The EV outcomes had already been inspected before this follow-up.
The rank calculation follows the split conformal method of
[Lei et al.](https://doi.org/10.1080/01621459.2017.1307116) and
[Angelopoulos and Bates](https://doi.org/10.1561/2200000101).
Trips from the same vehicle or different seasons can violate exchangeability,
so no formal 95% coverage guarantee is asserted. This local correction is
an exploratory evaluation only. The shipped planner retains the original
hourly prior. [Full local results](../benchmarks/local-traffic.json)
include exclusions and both test populations.

## Transfer to Toronto streets and expressways

The [City of Toronto's Travel Times – Bluetooth dataset](https://open.toronto.ca/dataset/travel-times-bluetooth/)
provides five-minute windows on 60 directed segments. Each observation is
a **median travel time across detected vehicles**. A p95 here concerns
variation in these medians over time. Individual drivers can encounter a
wider range of delays. Contains information licensed under the
[Open Government Licence – Toronto](https://open.toronto.ca/open-data-licence/).

The [experiment](../scripts/continent/toronto.py) uses the City's four
2014–2017 archives and WGS84 route shapefile. The feed ends at the start
of February 2017. Exclude 600 nonpositive times and 3,392,308 windows with
fewer than five detections. Train on 1,859,680 windows before Monday
5 January 2015. Make one forecast per segment and local hour on each
subsequent Monday using only earlier weeks. Score 5,572,928 windows in
109 weeks. Each window has the same weight. Observations from the same
corridor or day are correlated.

The City's normal driving time, derived from its speed limits, supplies
the reference for converting seconds to ratios. The hourly prior uses
the California histogram directly. The local update uses the planner's
age-weighted Dirichlet model at segment resolution. Suppress groups with
fewer than five valid windows per segment, week and hour. Decay the rest
with a 28-day half-life. The adjusted version applies the California
upper-tail correction in proportion to the local evidence. No Toronto
measurements are included in the shipped traffic prior.

| Forecast | Median MAE, s | Mean p95, s | p95 coverage | Quantile loss, s | Brier score |
| --- | ---: | ---: | ---: | ---: | ---: |
| City normal time, treated as certain | 73.95 | 108.23 | 27.71% | 67.68 | 0.310 |
| California hourly prior | 70.29 | 274.48 | 83.37% | 26.12 | 0.213 |
| Recent Toronto history and prior | 42.67 | 281.77 | 94.65% | 10.66 | 0.0930 |
| Same with upper-tail correction | 42.67 | 305.97 | 96.02% | 10.95 | 0.0931 |

Median MAE is the mean absolute error of the median prediction. The
Brier event is a measured time no greater than 1.5 times the City's
normal time. The common scoring rules are described above. Local history
improved all three loss measures over the prior. The extra tail correction
increased coverage but also increased both quantile loss and Brier score.
For the 3,888,219 windows with implied normal speed at least 90 km/h the
uncorrected local p95 covered 94.91%. For the remaining 1,684,709 windows
it covered 94.05%.

### Checking the actual road model

The road check uses the same archived time windows and a much newer OSM
snapshot. For each end of the published line, try up to eight nearby
junctions within 150 m, including motorway nodes. Route at nominal noon
weights and reject paths with more than 20% length mismatch or 150 m
Hausdorff distance from the published line. Among qualifying paths,
minimize Hausdorff distance plus absolute length difference, both in
metres. No measured times enter the matching step.

On the 52 matched segments, freeze those paths and run the default
simulator with 4,096 draws at the start of each hour. Of 4,564,408
evaluation windows, only **80.21%** fell below the simulated p95. The
median prediction had 70.56 s MAE and the Brier score was 0.341. On
the same windows, the unadjusted local distribution using the City's
reference achieved 94.60% coverage and 35.49 s MAE. Different reference
speeds, map changes and possible parallel-road mismatches all matter.
This comparison does not establish how much improvement individual
OSM-arc observations would provide. See the [complete results](../benchmarks/toronto.json)
for both matched and unmatched populations combined, speed groups and
match distances.

## Reproduction

The data source URLs, checksums and commit IDs are in
[observations.py](../scripts/continent/observations.py),
[field.py](../scripts/continent/field.py) and [toronto.py](../scripts/continent/toronto.py). From the repository
root, run

```sh
uv run --group continent python scripts/continent/observations.py
uv run --group continent python scripts/continent/calibrate.py
uv run --group continent python scripts/continent/laboratory.py
uv run --group continent python scripts/continent/elprix.py
# The next check requires 7z and the compiled North America graph.
uv run --group continent python scripts/continent/field.py
uv run --group continent python scripts/continent/weather_field.py
uv run --group continent python scripts/continent/cabin.py
uv run --group continent python scripts/continent/local_traffic.py
uv run --group continent python scripts/continent/toronto.py
uv run --group continent pytest -q
```

[Component results](../benchmarks/calibration.json) include both the raw
and adjusted scores. The live station catalog may change independently of
the fitted coefficients. A source checksum mismatch requires reviewing the
new snapshot before refitting.
