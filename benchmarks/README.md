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
