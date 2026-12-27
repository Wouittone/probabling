"""Recover an energy-feasible itinerary beyond the candidate road corridors."""

import math

from .driving import BASE, DELAY, ENERGY, KM, MODES
from .search import Leg


def find_witness(network, origin, destination, driving, sites):
    """Solve the energy and stop constraints independently of time or cost.

    At the requested quantile, divide the usable battery by the common
    energy factor. All weights, the starting shortfall and the deviation
    cost are now expressed in nominal kWh. Each charging session can
    reset inventory to capacity. Positive charging power makes full
    departure feasible regardless of arrival inventory.
    """
    if driving.diversion:
        raise ValueError("An active diversion has a separate first-leg allowance")
    req = driving.req
    debt = (req.capacity - req.battery) / driving.factor
    budget = req.capacity / driving.factor - req.deviation_km * driving.deviation_rate
    rate = float(driving.approach(1000)[ENERGY]) / 1000
    return network.energy_path(
        origin,
        destination,
        driving.range_metric(),
        max(0, budget),
        debt,
        {node: site.meters * rate for node, site in sites.items()},
        req.max_stops
        if req.max_stops is not None and req.max_stops < len(sites)
        else None,
    )


def witness_plans(network, origin, destination, driving, sites, witness):
    """Try minimum-demand and faster feasible versions of the witness.

    For each leg keep the path that proved reachability. Also try the
    fastest road path between those exact junctions. Targets cover the
    next leg including both access movements. The full simulator remains
    responsible for all constraints, timing and ranking.
    """
    if witness.status != "ok":
        return []
    req = driving.req
    driving.range_metric()
    stations = [None, *(sites[node] for node in witness.stations), None]
    nodes = [origin, *witness.stations, destination]
    efficient, fast = [], []
    for i, ids in enumerate(witness.legs):
        u, v = nodes[i : i + 2]
        start, end = stations[i : i + 2]
        approach = driving.approach(start.meters if start else 0)
        if end:
            approach += driving.approach(end.meters)
        candidates = []
        shortest = network.route(u, v, driving.time, bounds=(1, 0))
        if not math.isfinite(shortest.weight):
            raise ValueError("Energy path has no corresponding road path")
        for path in (ids, shortest.arcs):
            edges = network.arcs[path]
            for mode in ("range", *MODES):
                summary = driving.summarize(edges, mode).sum(axis=0) + approach
                needed = driving.required(float(summary[ENERGY]), float(summary[KM]))
                supply = req.capacity if i else req.battery
                if needed > supply + 1e-8:
                    continue
                target = min(req.capacity, needed) if i else req.battery
                minutes = (
                    summary[BASE]
                    + summary[DELAY] * driving.slowdown[int(req.departure_hour)]
                )
                candidates.append((minutes, Leg(start, target, mode, path, end)))
        if not candidates or candidates[0][1].mode != "range":
            raise ValueError("Range witness violates the leg energy constraint")
        efficient.append(candidates[0][1])
        fast.append(min(candidates, key=lambda v: v[0])[1])
    return [tuple(efficient), tuple(fast)]
