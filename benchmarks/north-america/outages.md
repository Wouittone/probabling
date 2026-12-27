# What if a charger is unavailable?

[Rempel et al.](https://doi.org/10.1177/00187208231215242) tested 655
ports at 182 public CCS stations across nine San Francisco Bay Area
counties. A two-minute charging test succeeded on 73.3% of ports.
A station can have multiple ports. We cannot infer a probability of a
whole-site failure here or extrapolate that rate across the continent.
These experiments simulate individual outages using a fixed station list.

## Distance to a replacement

For each DC connector we failed the preferred site at **every mapped DC
charging junction**, immediately before its driveway. That gives 27,151
junction and connector combinations across 1,108 one-degree cells. Some
locations occur under several connectors. The [protocol](../holdout/README.md#distance-to-a-replacement-after-a-charging-outage)
uses the same origins with DC alone and with 6.6 kW Level 2 enabled.
The latter adds J1772 for CCS and CHAdeMO vehicles, NACS AC for the
Model 3. DC retains priority at a shared junction.

The [search](../../scripts/continent/replacement_access.py) excludes the
failed ID, the failed junction and aliases within 100 m of the failed
site. It uses straight-line chord distance as a lower bound and chooses
the shortest directed drive plus the replacement driveway, breaking ties
by junction ID. The search stops at 20 km. Every chosen road path passed
continuity checks. Bounded Dijkstra over the full inventory agreed on the
nearest distance and junction or absence of an alternative for 111
origins per inventory. We checked the first and then every 250th origin
in junction order for each connector. The two CCS vehicles share that
search.

[Counts](replacements.json) are cumulative. The last column counts Level 2
sites among the nearest replacements within 10 km. Other replacements
use DC. [Cell counts](replacements.csv.gz) include origins with no
replacement.

| DC connector | Supply | Origins | ≤2 km | ≤5 km | ≤10 km | ≤20 km | Level 2 at ≤10 km |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CCS | DC | 14,055 | 6,023 | 9,877 | 11,609 (82.60%) | 12,598 | 0 |
| CCS | DC + AC | 14,055 | 9,222 | 11,841 | 12,684 (90.25%) | 13,240 | 7,314 |
| NACS | DC | 6,771 | 1,818 | 3,648 | 4,920 (72.66%) | 5,649 | 0 |
| NACS | DC + AC | 6,771 | 2,372 | 4,277 | 5,388 (79.57%) | 5,964 | 1,631 |
| CHAdeMO | DC | 6,325 | 1,770 | 3,238 | 4,257 (67.30%) | 5,011 | 0 |
| CHAdeMO | DC + AC | 6,325 | 3,939 | 5,081 | 5,437 (85.96%) | 5,751 | 4,152 |

### Is the diversion allowance enough?

Start with precisely the 10 km allowance. Take the nearest replacement
within 10 km and retain the unused distance allowance on arrival. Let
`d` include the driveway, `E` be nominal demand in kWh on that route,
`r` the vehicle's flat-road kWh/km at 125 km/h, and `q` the modeled 99.9%
energy multiplier (1.27637). The check is
`q × (E + (10 − d) × r) ≤ q × 10 × r`. The multiplier cancels here
because we derived the starting allowance from the same model. Uphill
or slow access roads can consume more per km than this assumed rate.

Each number below counts origins passing **both** the distance and energy
checks. Minimum-energy speed uses the same roads as the normal-speed run.

| Vehicle | DC normal | DC minimum energy | DC + AC normal | DC + AC minimum energy |
| --- | ---: | ---: | ---: | ---: |
| Ioniq 5 | 11,432 | 11,451 | 12,421 | 12,441 |
| Model 3 | 4,573 | 4,607 | 4,967 | 5,003 |
| ID.4 | 11,178 | 11,212 | 12,091 | 12,121 |
| Leaf | 4,201 | 4,207 | 5,325 | 5,334 |

For example, 103 of the 5,437 nearby mixed-supply replacements for the
Leaf exceed this budget even at the lowest-energy speed. Another route
or site could still work. A pass cannot establish the stop's availability,
a tolerable delay, or a feasible continuation to the destination.

## Reproduction

Build the [continental graph](../../docs/north-america.md#build-the-network)
and [Level 2 overlay](../../docs/north-america.md#optional-level-2-stops).
The distance study used commit `f36be1f`. Run from the repository root.

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
. .venv/bin/activate
python scripts/continent/replacement_access.py --output artifacts/outages --resume
```

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Chargers from [AFDC](https://afdc.energy.gov/stations/),
[Open Charge Map](https://openchargemap.org/) (CC BY 4.0) and OpenStreetMap.
