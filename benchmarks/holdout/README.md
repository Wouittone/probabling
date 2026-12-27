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
