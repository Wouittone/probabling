"""Plan through charging stations without retracing a preselected corridor."""

from itertools import batched, product

import numpy as np
from scipy.special import ndtri

from .driving import AC_EFFICIENCY, BASE, DELAY, ENERGY, KM, MODES, TOLLED
from .search import Leg

SPEEDS = (*MODES, "range")


def _roads(network, driving, paths):
    """Keep missing routes distinct from reaching a site with zero road arcs."""
    ids = [
        None if path is None else np.asarray(path, dtype=np.uint32) for path in paths
    ]
    empty = np.empty(0, dtype=np.uint32)
    rows = driving.path_totals(
        network, [p if p is not None else empty for p in ids], SPEEDS
    )
    return list(zip(ids, rows, strict=True))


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


def _screen(driving, options, draws):
    """Estimate time and money for every pair, sharing each charging integral.

    Input order is the tiebreaker even when several sites have identical
    hardware. Group only the charging calculation by effective curve.
    """
    req = driving.req
    pairs, groups = [], {}
    for site, inbound, outbound in options:
        start = len(pairs)
        pairs.extend(product(inbound, outbound))
        key = req.charging(site), req.efficiency(site)
        groups.setdefault(key, []).extend(range(start, len(pairs)))

    first = np.array([a[1] for a, _ in pairs])
    last = np.array([b[1] for _, b in pairs])
    target = np.array([b[0].target for _, b in pairs])
    arrival = np.maximum(0, req.battery - first[:, ENERGY, None] * draws)
    purchase = np.maximum(0, target[:, None] - arrival)
    visits = (purchase > 1e-8).mean(axis=-1)
    pause = (req.connect + req.queue) * visits
    charging = purchase.mean(axis=-1) * req.public_price
    for (curve, efficiency), indices in groups.items():
        # The integral increases with SOC. Arrivals above the target need
        # no charging. Integrate each target just once across all draws.
        start = curve.cumulative(arrival[indices] / req.capacity)
        end = curve.cumulative(target[indices, None] / req.capacity)
        pause[indices] += (req.capacity * np.maximum(0, end - start)).mean(axis=-1)
        charging[indices] /= efficiency

    summary = first + last
    initial = np.minimum(req.battery, summary[:, ENERGY, None] * draws).mean(axis=-1)
    money = (
        initial * req.home_price / AC_EFFICIENCY
        + charging
        + req.session_fee * visits
        + summary[:, TOLLED] * req.toll_per_km
    )
    times = (
        summary[:, BASE]
        + summary[:, DELAY] * driving.slowdown[int(req.departure_hour)]
        + pause
    )
    scores = np.column_stack((money + req.vot * times, times, money))
    return scores, [(a[0], b[0]) for a, b in pairs]


def _leaders(scores):
    """Preserve score ties in traversal order and avoid duplicate finalists."""
    indices = np.argsort(scores[:, 0], kind="stable")[:12].tolist()
    indices.extend(scores[:, 1:].argmin(axis=0))
    return list(dict.fromkeys(indices))


def one_stop(
    network, origin, destination, driving, sites, fastest, nearby, *, dc_finalists=None
):
    """Connect sites without requiring a return to the original road.

    A station off the fastest road can be reached from one direction and
    left in another. Four bounded sweeps avoid per-site shortest paths.
    Finalists are evaluated by the same simulator as all other candidates.
    For a short drive, a separate screening of just the DC options can
    share every road and score with the mixed-inventory search.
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

    def retain(pool, scores, pairs, indices=None):
        # Every global finalist is a finalist within its own batch.
        eligible = scores if indices is None else scores[indices]
        for i in sorted(_leaders(eligible)):
            j = i if indices is None else indices[i]
            pool.append((scores[j], pairs[j]))

    def select(pool):
        if not pool:
            return []
        scores = np.stack([row for row, _ in pool])
        return [pool[i][1] for i in _leaders(scores)]

    finalists, dc = [], []
    used = count = 0
    for nodes in batched(inbound, 64):
        paths = (
            found.get(v)
            for v in nodes
            for found in (quick_in, inbound, quick_out, outbound)
        )
        roads = _roads(network, driving, paths)
        options = []
        for i, v in enumerate(nodes):
            site = sites[v]
            group = roads[4 * i : 4 * (i + 1)]
            first = list(_segments(driving, None, site, group[:2]))
            if not first:
                continue
            last = list(_segments(driving, site, None, group[2:]))
            if last:
                options.append((site, first, last))
        if options:
            scores, pairs = _screen(driving, options, draws)
            retain(finalists, scores, pairs)
            if dc_finalists is not None:
                # Preserve the traversal order even across batch boundaries.
                keep = [i for i, (_, leg) in enumerate(pairs) if not leg.station.is_ac]
                if keep:
                    retain(dc, scores, pairs, keep)
            used += len(options)
            count += len(pairs)
    if dc_finalists is not None:
        dc_finalists.extend(select(dc))
    return select(finalists), {"sites": used, "options": count}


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
