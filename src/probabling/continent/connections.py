"""Plan through charging stations without retracing a preselected corridor."""

from heapq import nsmallest
from itertools import batched

import numpy as np
from scipy.special import ndtri

from .driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, KM, MODES, TOLLED
from .search import Leg

SPEEDS = (*MODES, "range")


def _roads(network, driving, paths):
    """Summarize directed paths in a batch, retaining empty and missing paths.

    Number each arc by path and accumulate in traversal order. Keeping a
    separate accumulator per path avoids subtracting two long prefix sums
    when checking a short leg right at the range threshold.
    """
    ids = [
        None if path is None else np.asarray(path, dtype=np.uint32) for path in paths
    ]
    valid = [path for path in ids if path is not None]
    totals = np.zeros((len(ids), len(SPEEDS), 6))
    if valid:
        groups = np.repeat(
            np.arange(len(ids)), [0 if path is None else len(path) for path in ids]
        )
        edges = network.arcs[np.concatenate(valid)]
        for col, mode in enumerate(SPEEDS):
            np.add.at(totals[:, col], groups, driving.summarize(edges, mode))
    return list(zip(ids, totals, strict=True))


def _segments(driving, start, end, roads):
    """Deduplicate equivalent speeds and discard over-budget legs."""
    req = driving.req
    supply = req.capacity if start else req.battery
    access = driving.approach(sum(s.meters for s in (start, end) if s))
    seen = set()
    for ids, rows in roads:
        if ids is None:
            continue
        for mode, row in zip(SPEEDS, rows + access, strict=True):
            key = row.tobytes()
            if key in seen:
                continue
            seen.add(key)
            needed = driving.required(row[ENERGY], row[KM])
            if needed > supply + 1e-10:
                continue
            target = float(min(supply, needed)) if start else supply
            yield Leg(start, target, mode, ids, end), row


def _screen(driving, site, inbound, outbound, draws):
    """Estimate plug probability and charging time for every pair of legs."""
    if not inbound or not outbound:
        return
    req = driving.req
    first = np.array([s for _, s in inbound])
    last = np.array([s for _, s in outbound])
    target = np.array([leg.target for leg, _ in outbound])
    # Leading axes select a speed and path on each side of the stop.
    # Integrate across common draws, keeping energy above the target.
    arrival = np.maximum(0, req.battery - first[:, None, None, ENERGY] * draws)
    departure = np.maximum(arrival, target[:, None])
    purchase = departure - arrival
    visits = (purchase > 1e-8).mean(axis=-1)
    pause = req.charging(site).minutes(arrival, departure, req.capacity).mean(axis=-1)
    pause += (req.connect + req.queue) * visits
    summary = first[:, None, :] + last
    initial = np.minimum(req.battery, summary[..., ENERGY, None] * draws).mean(axis=-1)
    money = (
        initial * req.home_price / AC_EFFICIENCY
        + purchase.mean(axis=-1) * req.public_price / req.efficiency(site)
        + req.session_fee * visits
        + summary[..., TOLLED] * req.toll_per_km
    )
    times = (
        summary[..., BASE]
        + summary[..., DELAY] * driving.slowdown[int(req.departure_hour)]
        + pause
    )
    scores = money + req.vot * times
    for i, (first_leg, _) in enumerate(inbound):
        for j, (last_leg, _) in enumerate(outbound):
            yield scores[i, j], times[i, j], money[i, j], (first_leg, last_leg)


def one_stop(network, origin, destination, driving, sites, fastest, nearby):
    """Connect sites without requiring a return to the original road.

    A station off the fastest road can be reached from one direction and
    left in another. Four bounded sweeps avoid per-site shortest paths.
    Finalists are evaluated by the same simulator as all other candidates.
    """
    req = driving.req
    metric = driving.range_metric()
    time_budget = fastest["drive"] + 30
    if fastest["drive"] <= 60:
        # Search around a short road route, without exploring a full
        # pack's range from the destination in a dense city.
        energy_budget = 1.5 * fastest["kwh"] + driving.deviation_rate * 10
        inbound = network.approaches(
            origin,
            sites,
            metric,
            min(req.battery / driving.factor, energy_budget) + 1e-10,
        )
        if not inbound:
            return [], {"sites": 0, "options": 0}
        quick_in = network.approaches(origin, inbound, driving.time, time_budget)
        outbound = network.departures(
            destination,
            inbound,
            metric,
            min(req.capacity / driving.factor, energy_budget) + 1e-10,
        )
    elif fastest["kwh"] <= req.battery and nearby:
        # The mean fits but the requested quantile does not. Reconsider
        # sites discarded before the SOC search. A small detour to check
        # the battery can matter more than charger power in this case.
        quick_in = network.approaches(origin, nearby, driving.time, time_budget)
        inbound = dict.fromkeys(quick_in)
        outbound = {}
    else:
        return [], {}
    quick_out = network.departures(destination, inbound, driving.time, time_budget)
    q = (np.arange(32) + 0.5) * (req.reach / 32)
    draws = np.exp(req.energy_sigma * ndtri(q) - req.energy_sigma**2 / 2)
    choices = []
    used = 0
    for nodes in batched(inbound, 64):
        paths = (
            found.get(v)
            for v in nodes
            for found in (quick_in, inbound, quick_out, outbound)
        )
        roads = _roads(network, driving, paths)
        for i, v in enumerate(nodes):
            site = sites[v]
            group = roads[4 * i : 4 * (i + 1)]
            first = list(_segments(driving, None, site, group[:2]))
            if not first:
                continue
            last = list(_segments(driving, site, None, group[2:]))
            if last:
                used += 1
                choices.extend(_screen(driving, site, first, last, draws))
    best = nsmallest(12, choices, key=lambda x: x[0])
    if choices:
        best.extend(
            [min(choices, key=lambda x: x[1]), min(choices, key=lambda x: x[2])]
        )
    return [item[-1] for item in best], {"sites": used, "options": len(choices)}


def reconnect(network, origin, destination, driving, legs):
    """Test direct connections between successive stops of a complete plan.

    Two individually short branches can combine into an expensive detour.
    Keep the sequence and try a fresh road search on each leg. The original
    plan stays in the scorer even when every shortcut is energy-feasible.
    """
    driving.range_metric()
    same, fast = [], []
    changed = False
    for leg in legs:
        start, end = leg.station, leg.destination
        u = start.node if start else origin
        v = end.node if end else destination
        road = network.route(u, v, driving.time, bounds=(1, 0))
        keep = quick = leg
        if np.isfinite(road.weight) and not np.array_equal(road.arcs, leg.arcs):
            roads = _roads(network, driving, [road.arcs])
            options = [leg for leg, _ in _segments(driving, start, end, roads)]
            if options:
                # Modes are ordered from fastest to most conservative.
                quick = options[0]
                keep = next((x for x in options if x.mode == leg.mode), quick)
                changed = True
        same.append(keep)
        fast.append(quick)
    if changed:
        yield tuple(same)
        if any(a is not b for a, b in zip(same, fast, strict=True)):
            yield tuple(fast)
