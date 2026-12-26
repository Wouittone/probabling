# Reference journeys

`trips.csv` fixes the endpoints (WGS84 latitude and longitude) for the car
and EV comparisons. IDs are join keys. These are selected examples across
countries, distances, borders and islands. They do not form a random sample
of driver behavior.

`osrm.csv` records the first route's distance, duration and endpoint snap
distances from [OSRM](https://project-osrm.org/) on
[FOSSGIS's routing service](https://routing.openstreetmap.de/). For each pair
the request used this pattern, with coordinates in longitude, latitude order.

```text
https://routing.openstreetmap.de/routed-car/route/v1/driving/{x1},{y1};{x2},{y2}?overview=false&steps=false
```

All 35 requests on 2026-12-26 returned `Ok`. Starts were at least 16.17 s
apart, with one connection at a time. Tests reuse this snapshot offline.
The public service and its underlying road extract can change. OSRM uses its
car profile and optimizes routability. Compare with driving alone. A route
estimate cannot validate real traffic, charging or the probability of arriving
on time. The EV planner does not use this sample for fitting.

Road data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under the Open Database License (ODbL).
[Report a map issue](https://www.openstreetmap.org/fixthemap).

## Charging measurements

`argonne.csv` transcribes selected numerical observations from P. D. Vartak
and S. Thurston, [EV Profile Capture 2025, Next-Gen Profiles Project Report](https://www.osti.gov/servlets/purl/3012171),
ANL/TAPS-25/5, [DOI 10.2172/3012171](https://doi.org/10.2172/3012171).
The source PDF used here has SHA-256
`03088d1e276792c5aaa31c004b610d41294486ebca42e43df08aa0cac4898859`.

Table 8 (p. 29) supplies all 18 light-duty rows for nominal, preconditioned
10–100% charging. It gives peak bands and approximate mean power. The
appendix supplies DC energy, reported time and approximate peak power for
the 12 light-duty records with an explicit 10–80% column and distinct data.
The first window is missing or ambiguously labelled for EV6, EV7, EV8,
EV19 and EV23. The EV11 appendix values repeat EV3 and conflict with Table 8.
These six records have empty appendix fields. Where the appendix and Table 8
disagree on peak power (for example EV16), the 10–80% comparison uses the
appendix value from the same row. Temperature comparisons use all seven of
the 12 that also give a cold soak result. Table 4 specifies 23 °C nominal
and −7 °C cold, with 2 °C tolerance and at least four hours for soaking.

Run `uv run --group continent python scripts/continent/laboratory.py` to
regenerate `laboratory.json`. The fleet is anonymous. A test of the median
ratio of average to peak DC power is possible without guessing identities.
Model-specific forecasts cannot be verified from these anonymized rows.

## Exhaustive charging comparisons

`enumeration.json` contains 20 development cases on a three-link motorway
with two candidate charging sites. The station order, road distance,
charging power, risk mode, value of time and stop ceiling vary. The tests
include a faster charger before a slower one, the reverse order, a low
value of time, stopping once, and a binding stop ceiling. The 32 cases in
`holdout.json` use a separate generator seeded with 20261227, frozen before
examining the results. It also varies queue time, power derating, prices,
session fees and departure hour.

The reference tries every subset of sites within the user cap, every
combination of leg speeds, 5% SOC increments from 5% to 100%, and the
exact minimum target for the following leg. Candidates that cannot cover a
leg with the scheduled departure target are discarded. The reference and
planner use the same simulator with 1,024 common draws. This isolates the
search decision on a single corridor. It does not check the stochastic
model or prove that the correct road corridor was chosen.

| Measure | Development | Independent |
| --- | ---: | ---: |
| Requests | 20 | 32 |
| Feasible combinations enumerated | 28,582 | 81,322 |
| Requests with a feasible choice | 16 | 29 |
| Missed feasible requests | 0 | 0 |
| Equal or lower score within 0.01% | 16 | 25 |
| Signed score gap, median | 0.00% | 0.00% |
| Signed score gap, p95 | 0.00% | 0.60% |
| Largest gap | 0.00% | 1.36% |

Gap is `100 × (chosen score / reference score − 1)` on jointly feasible
requests. The planner can have a negative gap because its refinement tries
1% steps. Four independent cases had a higher score. The largest difference
was for the ID.4 in `random-3`. Reproduce the two files after building the
native compiler and query engine. Neither command needs a continental map
or network service.

```sh
uv run --locked --group continent python scripts/continent/enumerate_plans.py --dense
uv run --locked --group continent python scripts/continent/enumerate_plans.py \
    --dense --holdout --output benchmarks/holdout.json
```
