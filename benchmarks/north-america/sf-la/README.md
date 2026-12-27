# San Francisco to Los Angeles with two charging stops

Depart **Monday 28 December 2026 at 08:00 Pacific time** in a VW ID.4 Pro
with 77 kWh usable and 80% charge. The [itinerary](journey.json) has a
mean arrival of **15:10** and a modeled 95th percentile of **15:46**.
The trip is 616.6 km (383.1 mi). The address records below come from the
US [Alternative Fuels Data Center](https://afdc.energy.gov/stations/).
Both sites listed public CCS and 24-hour access on 26 December. Confirm
operating status, vehicle eligibility, access and availability before travel.

| Stop | Distance from start | Arrival | Battery on arrival | Leave at | Departure |
|---|---:|---:|---:|---:|---:|
| San Francisco, Market Street | 0 km | — | 80% | 80% | 08:00 |
| Rivian Adventure Network, 46365 West Panoche Rd, Firebaugh, CA 93622 · AFDC 391134 | 241.1 km | 10:37 | 17% | 68% | 11:01 |
| Electrify America, Countryside Market / Shell, 9741 South Enos Ln, Bakersfield, CA 93311 · AFDC 164459 | 440.0 km | 12:55 | 15% | 66% | 13:19 |
| Los Angeles, near West 1st Street | 616.6 km | 15:10 | 15% | — | — |

[Open the same four coordinates in Google Maps](https://www.google.com/maps/dir/?api=1&origin=37.7749%2C-122.4194&destination=34.0522%2C-118.2437&waypoints=36.6374813%2C-120.6264482%7C35.26653%2C-119.25296&travelmode=driving).
Google recalculates its own roads. Estimates below come from two separate online services.

## Same stops, different road models

| Planner | Via both chargers | Driving | With the same breaks |
|---|---:|---:|---:|
| Probabling | 616.6 km | 6 h 22 min | 7 h 10 min |
| [Valhalla](https://valhalla.openstreetmap.de/) | 617.0 km | 6 h 20 min | 7 h 08 min |
| [OSRM](https://project-osrm.org/) | 615.4 km | 7 h 12 min | 8 h 00 min |

The [online measurements](online.json) include raw distances, seconds
per leg, request URLs, UTC times and SHA-256 digests of the decompressed
responses. We requested ordinary driving routes from the FOSSGIS Valhalla
and OSRM public servers on 27 December 2026, both direct and via the
two station coordinates. The four GETs were spaced at least 16 seconds
apart. All three routers use OSM and may snap coordinates to different
road points. Only Probabling chose chargers, modeled traffic by departure
time and simulated the EV. Neither online request specified a departure
time. These are estimates, without live traffic or measured arrival times.

For a common comparison the final column adds the **same 47.97 minutes**
to each driving estimate. It includes 37.89 minutes of energy transfer
and the balance in waiting and connecting. Online routes can differ
in energy demand. Their adjusted totals do not independently validate
the EV model. Using only the endpoints, Valhalla returned 614.6 km in
6 h 13 min and OSRM returned 612.9 km in 7 h 06 min. Probabling's
614.2 km driving reference required 130.7 kWh against 61.6 kWh available.
Skipping the chargers is infeasible on that road.

## Uncertainty and alternatives

We selected a two-stop cap for the comparison. With no cap the revised
search also keeps this option. It ranks a slightly cheaper route first
at €0.80/min, with a potential third top-up in Arleta. That route adds
1.3 minutes and saves €2.97 versus the original continuous two-stop
targets. The driver's time valuation and prices are example inputs.

* Rounding the two targets up to whole percentages added 17 seconds.
  The two-stop plan took 16.6 fewer minutes than the planner's two-stop
  policy of charging to 80% at each stop.
* Holding the itinerary fixed, the [power factor from a published ID.4 trip](../../../docs/calibration.md)
  of 0.62609 shifted the modeled mean arrival to 15:34. Separately, a
  mean queue of 12 minutes per stop in place of two shifted it to 15:32.
* An independent 32,768-scenario replay estimated 97.7% arrival by 16:00
  under the same model. Historical traffic priors are stale and 6.3 km
  have inferred speed ceilings. The [energy model has undercovered in field tests](../../../docs/calibration.md#battery-and-trip-measurements-in-michigan).
  Arrival percentages are means. Do not rely on modeled probabilities
  for battery safety.

## Reproduce

Use the [indexed road graph](../../../docs/north-america.md) with the updated station search
and the December snapshots. These commands do not call a web service.

```sh
python scripts/continent/california.py > artifacts/sf-la.json
probabling-na --from 37.7749,-122.4194 --to 34.0522,-118.2437 \
  --curve id4 --soc 0.80 --max-stops 2 --depart 2026-12-28T08:00:00-08:00 \
  --adaptive-speed --station-links --charge-step 1 --via-minutes 60 \
  --landmarks data/processed/america/landmarks \
  --shortcuts data/processed/america/shortcuts --html artifacts/id4.html
```

The Python script resimulates rounded targets and sensitivity cases.
The CLI shows unrounded targets. Omit `--max-stops 2` to see the
unrestricted choices. Run `pytest -q tests/test_california.py` to audit
the saved results and query coordinates offline.

Roads © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
under ODbL. Stations from AFDC. Routing by Probabling, Valhalla and OSRM.
