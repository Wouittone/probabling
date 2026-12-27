# Resupply reachability and fallback

The [planner](algorithm.md) applies one reachability constraint to every
leg from the origin or a resupply stop to the next stop or destination.

~~~text
planned leg distance + allowed deviation distance ≤ range(q)
~~~

Use the current usable battery energy for the first leg. For subsequent
legs use the quantity available after the planned purchase, including
remaining inventory and respecting capacity. Partial charging is allowed.
Recompute range when speed, load, conditions or the departure quantity changes.

## Confidence and minimum arrival energy

Let D be planned distance, Δ the allowed extra distance and E the usable
quantity at leg departure. In strict mode Δ = 0. In flexible mode Δ is the
user's maximum added distance. Time and cost caps also apply during recovery.

Range(q) is the greatest distance the vehicle can cover with probability
at least q under the modeled driving conditions. At **q = 0.999** use the
lower tail of achievable range. A high percentile of achievable distance
would overstate how far the vehicle can reliably go.

For varying terrain or speed, evaluate consumption on the actual leg and a
documented conservative deviation profile. In each joint scenario let A be
planned consumption and B consumption for the allowed deviation. The energy
form of the constraint is

~~~text
P(A + B ≤ E) ≥ q
P(E − A ≥ B) ≥ q
~~~

Thus the minimum arrival quantity is the energy needed for the
deviation under the same scenarios. Preserve dependence between A and B.
Do not add another fixed battery reserve. If no defensible deviation
profile is available, mark flexible reachability unverified.

For a constant uncertain consumption rate with q-quantile c in kWh/km,
range(q) = E / c and the corresponding minimum arrival energy is c × Δ.
With 40 kWh, c = 0.20 kWh/km and Δ = 15 km, the maximum planned leg is
185 km and its derived arrival allowance is 3 kWh. Strict mode permits
200 km under the same model.

Report the modeled success probability for each leg. A per-leg threshold
does not guarantee the same probability for the entire journey or the
availability of a charger. Carry uncertainty in remaining energy forward.
Do not infer 99.9% reliability from a handful of successful simulations.
The continental engine integrates a shared consumption multiplier
analytically within each [weather scenario](weather.md#joint-reach-arrival-times-and-scores).
It averages the resulting joint success probabilities across conditions
and reports each leg conditional on all earlier successes. An optional
[independent simulation](north-america.md#checking-an-arrival-deadline)
checks deadline probabilities. Flag insufficient precision separately
from insufficient physical range. Sampling precision cannot correct model bias.

## Missed or unavailable station

1. On a missed stop or outage, read the current location, time and usable
   energy. Alert immediately in strict mode and do not change the route.
2. In flexible mode, search compatible reachable alternatives from the
   current state. Compare the revised trip with the original remaining plan
   at the same progress point. Include waiting, service, prices and onward
   travel. Apply all supplied limits together. A saving in one dimension
   cannot offset a violation in another.
3. Treat the allowed deviation as a budget for this incident. Count extra
   distance already driven and other overruns against it. Check the actual
   diversion plus only the unused distance allowance so the same kilometers
   are never reserved twice. Restore the normal leg allowance after resupply.
4. Recompute inventory, reachability, ETA distribution, generalized cost,
   deadline feasibility and ranking. Automatically reroute only to a qualifying
   alternative. If none qualifies, alert the driver and do not silently
   increase limits or switch modes.

For the prototype, compare expected added time and monetary cost and actual
planned extra kilometers against inclusive caps. Confirm whether time and
cost caps should instead apply to conservative percentiles. If a simulated
outage has no permitted recovery, record a failed journey. Until a monetary
loss model for failures is agreed, label cost and duration summaries for
such plans as conditional on completion and exclude them from automatic
cost ranking when failure risk is unpriced.
