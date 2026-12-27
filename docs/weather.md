# Uncertainty in road demand and charging power

Both the Python continental planner and `probabling-na` apply weather and
charging scenarios by default. With the same vehicle, road, speed and
station, battery demand in kWh and accepted power in kW can vary. The
warm curves define reference shapes. Each session has a random power
curve, subject to the connector ceiling. The [smaller Leipzig demo](ev-demo.md)
and historical benchmarks have different assumptions.

**These distributions are research assumptions.** The field checks
below show large errors. No live forecast, charger availability feed
or pack telemetry is used. Treat the results as sensitivity estimates.

## Reading the numbers

Each ± means **one standard deviation** (SD) of a modeled physical
quantity. A leg that needs 24.44 ± 2.31 kWh and starts at 28.80 kWh
has 4.36 kWh of headroom, about 1.89 SD. For the [same road from
Tucson to Casa Grande](../benchmarks/north-america/cruise/), reducing
the ceiling from 70 to 60 mph produces 20.83 ± 1.98 kWh, or 4.02 SD
of headroom. The respective modeled reach probabilities are 96.3345%
and 99.9732%.

For a normal variable the one-sided 99.9th percentile lies 3.0902 SD
above the mean. Here, skew and weather mixtures put that percentile at
**3.51 SD** in the first case, or 32.54 kWh. We calculate reach from
the distribution. Applying a universal Gaussian cutoff or adding
independent per-road variances would misstate the risk.

Keep three distinct quantities in view.

| Quantity | Example | Interpretation |
| --- | --- | --- |
| Predictive SD | 2.31 kWh | Spread of the random energy required for this leg |
| Headroom in SD | (28.8 − 24.44) / 2.31 ≈ 1.89 | How far the planned floor sits above average demand |
| Monte Carlo standard error (SE) | 0.02854 percentage points | Numerical uncertainty in the 96.3345% estimate for a fixed model, with 32,768 independent weather realizations |

More scenarios can shrink SE. They cannot shrink actual traffic or
weather variability or eliminate errors in the model. The distribution
of costs and times can have a point mass from a skipped plug-in, and a
power cap can make the power SD exactly zero.

The CLI and HTML compare a **departure floor** with **needed alone** for
each recommended leg. The floor is the planned minimum departure energy.
Needed alone is the marginal quantile for the requested reach. Both
margins use the mean and SD of the leg's demand **including** the modeled
diversion allowance. They ignore earlier surplus, so compare them with
the conditional and cumulative probabilities before interpreting a
charging decision. Zero demand has no margin in SD units.

In the JSON, each recommended leg includes `energy_budget` with
`mean_kwh`, `sd_kwh`, `allowance_mean_kwh`, `floor_margin_sd`,
`standalone_required_kwh` and `standalone_required_sd`. Its
`energy_confidence` is conditional on previous successes,
`reach_mc_se` is the Monte Carlo SE of that conditional estimate and
`cumulative_reach` covers the trip up through this leg. The SE uses
the paired probabilities before and after the leg. One draw alone
cannot estimate this error.

For an optional numerical margin, set `--reach-margin-se 3` or
`Trip(reach_margin_se=3)`. The planner subtracts three estimated
Monte Carlo standard errors from the joint reach estimate before
checking the threshold. It applies the same rule to sizing adjustable
departure floors and to the final simulation with surplus. The example
uses three as a sensitivity setting. The default is zero. A positive
margin needs at least two weather draws. It can change the charge
targets, route or feasibility without changing the predicted demand
on a fixed road. It is a heuristic for simulation error. It provides
no confidence guarantee for a selected plan or for actual driving.

## Controls

Use the [built graph and continental environment](north-america.md).
This example specifies air temperature, pressure, eastward wind,
effective pack warming and the relative power SD explicitly.

~~~sh
probabling-na --from 37.7749,-122.4194 --to 34.0522,-118.2437 \
  --curve id4 --soc 0.8 --depart 2026-12-28T08:00:00-08:00 \
  --temperature-c 15 --temperature-sd-c 1 --pack-warming-c 0 \
  --pressure-kpa 101.325 --pressure-sd-kpa 0.6 \
  --wind-east-mps 0 --wind-north-mps 0 --wind-sd-mps 1.5 \
  --rolling-relative-sd 0.07 --power-relative-sd 0.03 \
  --energy-sigma 0.08 --samples 4096 --seed 42 \
  --json artifacts/weather.json --html artifacts/weather.html
~~~

To specify consumption uncertainty as a fraction of mean demand at
fixed road conditions, use `--energy-relative-sd 0.08` for exactly 8%.
This replaces `--energy-sigma`, which uses log units. The default log
SD of 0.08 implies an arithmetic relative SD of about 8.013%. In either
case, weather and surface variation add to the total spread.

Equivalent settings are available in Python. Use `--legacy-model` or
`Trip(conditions=None)` to reproduce the earlier shared consumption
noise and fixed charging curves. The CLI rejects mixing legacy mode
with weather controls. The historical benchmark script takes
`--weather` to opt in to the current model.

~~~python
from probabling.continent.driving import Trip
from probabling.continent.weather import Conditions, log_sd

baseline = Trip(curve="id4")
cool = Trip(curve="id4", energy_sigma=log_sd(0.08), conditions=Conditions(
    temperature_c=5, temperature_sd_c=2, pack_warming_c=10,
    wind_east_mps=-4, power_relative_sd=0.03,
))
~~~

## Shared inputs

[Weather](../src/probabling/continent/weather.py) assigns each road
to its head junction's 0.25° latitude/longitude cell. The station uses
its snapped junction. A stable key based on the request seed, variable,
cell and, where applicable, road class or station visit ensures that
alternatives see the same conditions regardless of search order.

| Input | Default mean | Dispersion | Within-trip dependence |
| --- | ---: | ---: | --- |
| Air temperature | 15 °C | 1 °C SD | 75% shared normal variance, remainder local |
| Pressure | 101.325 kPa | 0.6 kPa SD | Same spatial structure, independent innovation |
| Eastward and northward wind | 0 m/s each | 1.5 m/s SD each | Same spatial structure for each component |
| Effective rolling multiplier | 1 | 7% relative SD | 25% shared normal variance, remainder by cell and road class |
| Residual consumption multiplier | 1 | 0.08 log SD, about 8.01% relative SD | One latent value shared across all legs |
| Charging multiplier at known temperature | 1 | 3% relative SD | One innovation per site and visit, shared across the session |

For a shared fraction ρ use `sqrt(ρ) Ztrip + sqrt(1−ρ) Zlocal`,
with independent standard normal variables. The weather field is static
over the trip. For a positive, mean-one multiplier with arithmetic
relative SD r, set `s² = log(1+r²)` and use `exp(s Z − s²/2)`.
The residual energy input is already a **log** SD. Its earlier value
was retained when adding explicit weather. Overlapping sources of
variation can double-count some error. The spatial and residual
assumptions require new data for calibration.

## Road demand

Start from the [EPA road load and fitted offsets](calibration.md).
At fixed modeled flow speed v in mph, replace the nominal A and C
terms of `A + B v + C v²` using each draw. Convert wind components
from m/s to mph and project them onto the directed road heading from
the graph junctions, approximating curved arcs by their chord.

~~~text
u = v − wind along direction of motion
w = crosswind
density ratio = max(10, pressure_kPa) / 101.325 × 288.15 / max(173.15, 273.15 + air_°C)
aerodynamic term = C × density ratio × max(0, u) × sqrt(u² + w²)
road load in pounds-force = A × rolling multiplier + B v + aerodynamic term
traction kWh per km = road load × 4.448221615 / (3600 × 0.90)
~~~

This dry-air approximation ignores humidity and caps assistance from
a strong tailwind. The A term is an effective constant road load. It
does not identify a tire friction coefficient from measurements.
The model retains the city/highway fit, accessories, optional fixed
cabin load, grade, regeneration bound, intersection and station access
assumptions. The cabin load uses nominal duration. Speed is the
modeled road flow subject to the cruise ceiling and road limit. The
simulator adds traffic delays separately. Short access spurs and
the hypothetical diversion use nominal rates with the shared energy
residual. No heading or extra local wind is inferred for an unknown spur.

For weather W, let D(W) be the sum of the resulting conditional means
in kWh. Actual demand is D(W) × X, where log X is normal with mean
−σ²/2 and SD σ, independent of W. Integrating X analytically gives

~~~text
mean = E[D]
variance = Var(D) + E[D²] × (exp(σ²) − 1)
~~~

Compute trip demand from the sum in each scenario before taking
moments. This accounts for correlated variation across edges, including
opposite effects of wind on roads pointing in opposite directions.

## Charging curves

Each [vehicle preset](calibration.md#charging-duration) has a piecewise
linear warm charging curve P(s) at fractional state of charge s. For a
DC connector limit L and a draw of the session multiplier Y,

~~~text
pack proxy T = local air temperature + user warming offset
a(T) = (81 / 130) ^ (max(0, 23 − T) / 30)
connector power kW = min(L, P(s) × power_factor × a(T) × Y)
minutes = 60 × capacity_kWh × integral ds / (0.95 × connector power kW)
~~~

The temperature response uses the median ratio of cold-soak to nominal
10–80% average power in [seven paired Argonne observations](../benchmarks/argonne.csv),
0.623 at −7 °C relative to 23 °C. See Vartak and Thurston,
[EV Profile Capture 2025, Table 4 and appendix](https://doi.org/10.2172/3012171).
Ratios range from 0.376 to 1.327. The interpolating function, its
extrapolation below −7 °C and the 3% residual are assumptions. Ambient
temperature plus an offset is a coarse proxy for a pack's thermal history.
The model omits fast-charge heating, repeated-stop throttling, explicit
preconditioning dynamics, loss of available capacity and heat derating.

[SessionCurves](../src/probabling/charging.py) scales the complete curve
once per visit. It integrates reciprocal power, splitting at every
crossing of the cap in each scenario. AC limits are converted to
equivalent pack power at 90% efficiency. The results distinguish
power at a common 50% state of charge from mean power during actual
plug-ins. The latter is the mean of per-session grid energy divided
by that session's transfer time. Differences can be large in the taper.

At 70 mph, the Arizona Leaf's first stop has **34.39 ± 1.17 kW** at
50%, but the pack arrives at 72.7% and targets 81%. Its mean active
power is **9.43 ± 0.39 kW**. Charging, waiting and connection together
take **25.06 ± 2.40 min**. When no purchase is needed there is no
queue, connection, fee or transfer time. The site still counts as a
planned visit and incurs its road detour.

## Joint reach, arrival times and scores

The [energy integrator](../src/probabling/continent/energy.py) carries
surplus across stops. For departure targets bᵢ (the initial charge at
i = 0), conditional demands Dᵢ and diversion allowance Rⱼ in nominal
kWh, the largest residual multiplier compatible with arrival j is

~~~text
uⱼ(W) = max over i ≤ j of bᵢ / (sum of Dₖ(W) for i ≤ k ≤ j + Rⱼ)
u(W) = min over j of uⱼ(W)
p(W) = Φ((log u(W) + σ²/2) / σ)
trip reach = E[p(W)]
~~~

Zero demand has no upper bound. With strict fallback Rⱼ = 0.
The [deviation rule](resupply.md) reserves the remaining allowance at
each arrival without charging for unused diversion distance. Compute
physical completion separately using zero allowance. Leg reach given
success up to that leg is the ratio of adjacent prefix probabilities.
Their product equals joint reach. Averaging weather-specific conditional
ratios or multiplying independent marginal probabilities would give a
different result.

Nominal road weights generate proposals. For a multi-stop proposal,
raise adjustable targets using a common SD margin `mean + z × SD`
with capacity and existing target bounds. Solve for z against the
joint distribution with each target covering its own leg. Recheck
with actual surplus and the full simulation. The fixed 80% and full
charge reference policies keep their targets. A nominal range search
cannot prove weather-aware infeasibility or global optimality.
The controlled cruise study instead enumerates whole percentages
on a fixed set of paths.

The [simulator](../src/probabling/continent/simulate.py) draws X from
its truncated distribution conditional on physical completion within
each weather state. Weight completed durations and costs by that
state's completion probability. For a deadline, average completion
probability times the indicator for a timely draw. A failed trip cannot
count as on time. For paired savings, use the smaller of the two
physical completion probabilities in each state and the same residual
draw conditioned on both completing.

~~~text
Var(total time) = Var(drive) + Var(breaks) + 2 Cov(drive, breaks)
Var(time saved) = Var(faster-ceiling ETA) + Var(slower-ceiling ETA) − 2 Cov(the two ETAs)
~~~

The first identity is tested on every successful weather benchmark.
The second applies to the paired distribution, which conditions both
ETAs on the same successful draws. The reported time saved need not
equal the difference between separately conditioned means. Risk-averse
scores include half an SD of total generalized euros.

## What the field data show

[Chronological checks](../benchmarks/north-america/weather/field.json)
hold out later observations. All weather inputs were assumptions. We
excluded observed trip temperatures from the predictor. These checks
cannot establish a 99.9% real-world success probability.

* **Michigan Leaf energy.** The [Vehicle Energy Dataset](https://github.com/gsoh/VED)
  provided 228 earlier and 92 later routable fragments. The default
  model put 16/92 within one SD, 78/92 below its p95 and **84/92 below
  its 99.9th percentile**. Among 69 fragments with route distance within
  10% of observed distance, 66 were below that upper quantile. The source
  vehicle was a 2013 Leaf and the planner uses a newer 40 kWh profile.
  A fit to the earlier data increased mean absolute error from 0.305
  to 0.457 kWh. Short trips, different routes, vehicle mismatch and
  missing driving conditions limit interpretation.
* **US and Canadian ID.4 charging.** On [Carlson's published trip](https://doi.org/10.5281/zenodo.10373452),
  the assumed 3% conditional SD with default weather placed **0/12** later
  plug times within one SD and 1/12 below p95. Fitting the first 12
  sessions gave a power scale of 0.741 and **14.3% effective relative
  SD**, with 6/12 within one SD and 10/12 below p95 on the later half.
  Mean absolute error fell from 12.26 to 6.61 minutes. This estimate mixes
  equipment, thermal, operating and measurement differences. It cannot
  isolate power variation at a known temperature and charger. See the
  [data selection and timing limitations](calibration.md#id4-road-trip-across-the-us-and-canada).

Run `python scripts/continent/weather_field.py` in the continental
environment with the compiled road graph and calibration sources to
recreate the aggregate results. The fit matches log moments on earlier
cases, subtracting modeled within-case variance before estimating
residual variance. See the [original calibration procedures](calibration.md)
and [fixed-route ID.4 sensitivity](../benchmarks/north-america/sf-la/).
