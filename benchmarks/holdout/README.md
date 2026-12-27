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
