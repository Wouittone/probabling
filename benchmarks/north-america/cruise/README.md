# When driving slower saves a charging stop

Run `python3 scripts/preview.py --cruise` from the repository root.
Open `artifacts/cruise.html` in a browser. It works offline and also
writes `artifacts/cruise.csv` with 334 next-waypoint decisions. Choose
Arizona or Oklahoma, then a ceiling, a departure and a possible next
charger. Move the charge slider to test that leg. The California tab
shows the [separate ID.4 comparison](../sf-la/).

These are selected examples on real OSM roads with **simulated** trips,
weather, prices, charging and queues. The modeled 99.9% energy target
has [poor field coverage](../../../docs/weather.md#what-the-field-data-show).
Station access, speed limits and availability are unverified. Do not
use this experiment for navigation or battery safety.

## Two trips in a Nissan Leaf 40

Depart at 08:00 local time on 28 December 2026 with 28.8 kWh (80% of
36 usable kWh). A ceiling limits cruise speed where local limits allow.
The car spends much of each trip below the ceiling. Each ± is one
standard deviation. A visit can have zero charge time if the car arrives
above the target. Times, costs and plug-in rates condition on completion.

| Trip | Ceiling | Visits | Distance, km | Drive, min | Breaks, min | Total, min | Trip reach |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Tucson to Phoenix](az.json) | 70 mph | 2 | 199.0 | 138.97 ± 10.17 | 59.11 ± 5.32 | 198.08 ± 11.45 | 99.9088% |
| Tucson to Phoenix | 60 mph | 1 | 198.2 | 149.46 ± 10.29 | 24.18 ± 3.74 | 173.64 ± 10.93 | 99.9071% |
| [Tulsa to Oklahoma City](ok.json) | 75 mph | 2 | 185.3 | 129.32 ± 9.09 | 48.01 ± 5.36 | 177.32 ± 10.49 | 99.9104% |
| Tulsa to Oklahoma City | 60 mph | 1 | 180.5 | 138.09 ± 8.49 | 23.65 ± 3.63 | 161.75 ± 9.23 | 99.9318% |

Comparing the two plans in the **same conditions**, when both finish,
gives the following distribution of time saved at 60 mph. This preserves
the correlation between the two ETAs.

| Trip | Mean ± SD, min | 5th–95th percentiles, min | Chance of saving time | Both finish |
| --- | ---: | ---: | ---: | ---: |
| Tucson to Phoenix | 24.43 ± 3.16 | 19.90–29.59 | 99.985% | 99.881% |
| Tulsa to Oklahoma City | 15.58 ± 3.79 | 9.83–21.92 | 99.893% | 99.910% |

Slowing down alone, leaving both charging amounts unchanged, takes
205.84 minutes in Arizona and 183.14 minutes in Oklahoma. Reducing the
departure targets while retaining both visits gives 177.84 and 171.66
minutes. Plugging in at the first site is then almost never necessary.
Finally, omitting the detour saves 4.19 and 9.92 minutes respectively.
**The full benefit depends on changing both speed and charging decisions.**

## Why the first stop disappears

Here the car drives straight from the origin to the second charger,
without the earlier top-up. The road is identical at each ceiling.
Headroom is (28.8 kWh − mean demand) / SD. The required battery column
gives the standalone 99.9th percentile and the next whole charge percent.

| Direct leg | Ceiling | Mean ± SD, kWh | Headroom | Required battery | Model reach |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tucson airport access road to the Promenade, 118.6 km | 70 mph | 24.44 ± 2.31 | 1.89 SD | 32.54 kWh / 91% | 96.3345% |
| Same road | 60 mph | 20.83 ± 1.98 | 4.02 SD | 27.80 kWh / 78% | 99.9732% |
| Downtown Tulsa to Williams Chandler, 105.3 km | 75 mph | 25.71 ± 2.34 | 1.32 SD | 33.91 kWh / 95% | 90.2218% |
| Same road | 60 mph | 20.48 ± 1.88 | 4.43 SD | 27.07 kWh / 76% | 99.9916% |

### Arizona

* At 70 mph the model reaches both ADOA Tucson FC (AFDC 322314,
  400 West Congress Street) and Uptown (461383) in essentially all
  scenarios. The best complete plans through them average 198.08 and
  207.45 minutes. ADOA wins. Mean arrival is 08:23 with 72.7% charge.
  Getting to 81% adds 2.99 ± 0.24 kWh and takes 25.06 ± 2.40 minutes
  including overhead. High battery charge reduces average power during
  this top-up to **9.43 ± 0.39 kW**. The same charger would deliver
  **34.39 ± 1.17 kW** at 50% charge under this vehicle model.
* Leaving ADOA at 81%, the Promenade at Casa Grande (228612,
  1005 N Promenade Pkwy) has 99.9122% conditional reach. Walmart Casa
  Grande (127226) has 99.8568%. The Walmart plan needs 82% at ADOA and
  averages 208.96 minutes. The selected trip reaches the Promenade
  around 09:52 at 20.6%, charges to 64% and finishes around 11:18.
* At 60 mph the Promenade and Walmart are both reachable from the start
  (99.9732% and 99.9534%). The Promenade plan averages 173.64 minutes
  against 182.19 via Walmart. Arrive there around 09:32 at 22.2%, charge
  to 54% and reach downtown around 10:54. Expected cash falls from
  €22.04 to €17.26. The 65 mph plan still visits ADOA. At 75 mph the
  first site changes to Uptown and modeled road limits cap peak cruise
  at 74.56 mph.

### Oklahoma

* At 75 mph both Walmart Bristow (190413, 105 W. Hwy 16) and Williams
  Bristow (156530) have essentially 100% first-leg reach. The respective
  trips average 177.32 and 179.67 minutes. The selected Walmart visit
  requires plugging in on 96.16% of successful trips. The mean arrival
  is 08:40 at 43.4%, with a 49% target.
* From there, Williams Chandler (156531, 1812 E 1st St) has 99.9471%
  conditional reach, versus 99.7545% for Love's (156602). Love's needs
  a 51% floor at Bristow and raises the trip mean to 188.27 minutes.
  Arrive at Williams around 09:26 with 12.6% and leave at 65%.
* At 60 mph Williams is directly reachable. Love's has 99.9837%
  first-leg reach but a mean trip of 171.50 minutes. Williams wins with
  a target of 54% and mean arrival in Oklahoma City at 10:42. At
  65 mph the selected plan still visits two sites, with a top-up needed
  on only 61.1% of successful trips at the first one.

## Online driving estimates

The [recorded queries](online.json) specify exactly the same ordered
endpoints and charging coordinates. The two public services chose their
own driving paths and speeds. They received no EV inputs, departure time
or cruise ceiling. These checks cover road distances and driving times
only. Service responses are estimates. No trip was driven for this study.

| Via | OSRM km | OSRM min | Valhalla km | Valhalla min |
| --- | ---: | ---: | ---: | ---: |
| ADOA and the Promenade | 198.3 | 143.58 | 205.7 | 131.11 |
| The Promenade only | 197.7 | 140.81 | 204.8 | 126.22 |
| Walmart Bristow and Williams Chandler | 183.5 | 133.70 | 183.6 | 114.79 |
| Williams Chandler only | 178.6 | 124.86 | 179.0 | 107.89 |

All 12 GETs here and four for California were spaced at least 16 seconds
apart, across both services. We recorded the URL, UTC request instant,
status, SHA-256 of the decompressed body, distance and time by leg. The
[offline map](paths.json.gz) includes the road shapes from those responses
and local directed OSM way sections. The small station access spurs added
to local travel estimates are approximated separately.

## Search and replay

1. Keep public, unrestricted US AFDC CHAdeMO records with a confirmation
   date and literal 24-hour listing. Retain one compatible site per
   junction, allowing up to 25 extra nominal driving minutes per site.
   There are 11 in the Arizona corridor and 29 in Oklahoma. Both corridors
   contain every directed inter-site path within the study, including
   backtracking. The path budget is twice the nominal direct duration
   plus twice the allowance. The experiment fixes the fastest directed
   road per ordered pair before imposing 60, 65, 70 and 75 mph ceilings.
2. Enumerate zero, one and two distinct charging visits. This study has a
   two-visit limit. The regular planner accepts any number unless given
   `--max-stops`. Require each target to cover its own leg, and the joint
   chance of reaching every waypoint to clear 99.9%. Strict fallback adds
   no deviation. Enumerate all whole-percent first targets for two visits.
   Use the smallest feasible whole-percent final target. Minimize expected
   money plus €0.80 per minute with 4,096 draws, seed 42. The search is
   exhaustive within these restrictions. Other roads, target policies,
   speeds, stations and extra visits can yield better plans.
3. Freeze the choices. Replay with 32,768 scenarios, seed 17819.
   Each decision compares every allowed next waypoint, including the
   destination. The conditional probability uses the selected departure
   floor, earlier decisions and surplus energy. The complete alternative
   can adjust the floor at the current charger, then optimize the remaining
   trip. Six unselected Oklahoma alternatives fall below the threshold
   on replay. All eight selected trips clear it. Monte Carlo error is
   separate from the much larger risk of model error.
4. The [charge sweep](sweep.json.gz) repeats the conditional reach
   calculation at every whole percentage point. Moving the slider never
   replans later stops. The [Arizona](az-sensitivity.json) and
   [Oklahoma](ok-sensitivity.json) sensitivity runs repeat the entire
   search for 1% and 5% relative charging-power SD, −7 °C and 23 °C air
   temperature and the original model. At −7 °C both Arizona ceilings
   lead to two visits. The temperature response is illustrative and cabin
   heating is set to zero.

## Reproduce

With the [indexed North American graph](../../../docs/north-america.md),
the original AFDC snapshot and the continental dependencies installed,
these commands require no online planner calls.

~~~sh
python scripts/continent/cruise_cases.py
python scripts/continent/cruise_cases.py --sensitivity
python scripts/continent/charge_sweep.py --folder artifacts/cruise
pytest -q tests/test_cruise*.py
~~~

The first two scripts write results and OSM way IDs under
`artifacts/cruise/`. To reconstruct map geometry with osmium-tool,
use `python scripts/continent/cruise_maps.py --way-ids`, extract those
ways with `osmium getid -r -t`, and export the lines with
`osmium export -a id`. Supply the GeoJSON via `--geojson`.
Rebuilding the online layers also requires the original response bodies
and request metadata in `--online`. Those raw responses stay outside Git.
The archived layers and metrics suffice to reproduce the report offline.

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Context from [Natural Earth](https://www.naturalearthdata.com/).
Stations from [AFDC](https://afdc.energy.gov/stations/). Online routing
by [OSRM](https://project-osrm.org/) and [FOSSGIS Valhalla](https://valhalla.openstreetmap.de/).
