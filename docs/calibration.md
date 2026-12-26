# What the EV model has been tested against

The checks below measure different things. Reconstructing a published curve
checks the integrator. Laboratory sessions test whether taper is important.
Vehicle labels test energy scale. Historical freeway observations test a
delay distribution. None measures current trip reliability at a named
charger. The planner is a research prototype.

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
`--power-factor 0.62` to stress a trip under uniformly reduced acceptance.
The factor multiplies pack acceptance before applying the station cap.
This sensitivity test does not model battery heating or automatically
predict a vehicle's response to −7 °C.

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
The model omits grade, wind, payload, regenerative braking, cabin heating
and battery degradation.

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

## Reproduction

The data source URLs, checksums and commit IDs are in
[observations.py](../scripts/continent/observations.py). From the repository
root, run

```sh
uv run --group continent python scripts/continent/observations.py
uv run --group continent python scripts/continent/calibrate.py
uv run --group continent python scripts/continent/laboratory.py
uv run --group continent pytest -q
```

[Component results](../benchmarks/calibration.json) include both the raw
and adjusted scores. The live station catalog may change independently of
the fitted coefficients. A source checksum mismatch requires reviewing the
new snapshot before refitting.
